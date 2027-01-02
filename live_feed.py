from __future__ import annotations

from decimal import Decimal

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, nullcontext, suppress
from functools import wraps
from dataclasses import asdict, dataclass, fields, is_dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
import logging
import os
import sqlite3
from pathlib import Path
import time
from typing import Any, Protocol
from urllib.request import Request, urlopen

from .adapters import normalize_binance_depth, normalize_bybit_depth, normalize_okx_books
from .book_gate import BookIntegrityGate, CancelCallback, VenueControlCallback
from .config import load_config
from .canonical import validate_canonical_event
from .models import BookState, EventType, MarketEvent, json_default
from .time_integrity import OKX_SERVER_TIME_HOSTS, PersistentServerTimeProbe, TimeIntegrityMonitor
from . import rest_reconcile
from .cross_venue import CrossVenueMonitor, cross_venue_monitors
from .market_data_output import (
    LtpOhlcBar,
    LtpOhlcCsvWriter,
    LtpOhlcResampler,
    MarketDataPublisher,
    OhlcBar,
    OhlcCsvWriter,
    OrderBookOhlcResampler,
    TradeTick,
    UdpMulticastPublisher,
    UdpPublisherSettings,
    normalize_binance_trade,
    normalize_bybit_trades,
    normalize_okx_trades,
)
from .derivatives import (
    OKX_DERIVATIVE_CHANNELS, BybitTickerMerger, OkxDerivativeMerger, normalize_binance_mark_price, okx_index_inst_id, validate_derivative_ticker, with_arrival,
)
from .orderbook import OrderBook
from .raw_capture import GENESIS_HASH, RawCaptureWriter, RawFrame, fsync_handle
from .monitoring import PipelineMonitor
from .structured_logging import StructuredLogLevel, StructuredLogStore


LOGGER = logging.getLogger(__name__)
WIRE_SCHEMA_VERSION = "1.0.0"


class WebSocketLike(Protocol):
    async def recv(self) -> str | bytes: ...

    async def send(self, message: str | bytes) -> None: ...


WebSocketConnector = Callable[
    [str, str], AbstractAsyncContextManager[WebSocketLike]
]
HttpGetter = Callable[[str, float], Awaitable[tuple[str | bytes, int]]]


class ResyncRequired(RuntimeError):
    """The connection must restart so a clean snapshot can be acquired."""


class PersistenceFailure(RuntimeError):
    """Recording failed (disk full, I/O error): stop fail-closed, never reconnect into it.

    Distinct from network errors on purpose: ``ConnectionError`` and
    ``TimeoutError`` are ``OSError`` subclasses, so only the recorder's own
    writes (and the structured log) are translated into this exception.
    """


class SubscriptionRejected(RuntimeError):
    """The venue refused a subscription (unknown symbol or topic): not a transient drop."""


_BLANK_LINE = re.compile(rb"(?:^|\n)[ \t\r\x0b\x0c]*(?:\n|$)")     # an empty or whitespace-only line in a block of complete lines (the close worker's line count)
_LINE_START_WS = tuple(b"\n" + c for c in (b"\n", b" ", b"\t", b"\r", b"\x0b", b"\x0c"))   # a line that starts with whitespace or is empty, after a newline
_WORKER_YIELD_SECONDS = 0.0002     # the close worker sleeps this long after each block, so the feed loop always gets the interpreter lock back (RECORDER STALL step 3 recheck)


def _maybe_blank_line(body: bytes) -> bool:
    """False only when no line of `body` (complete lines, without the final newline) can be empty or whitespace-only: none is empty and none starts with a whitespace byte. A whitespace-only
    line is one or the other, so False is exact; True sends the block to the exact path. C-level substring searches, several times faster than the `_BLANK_LINE` regex."""
    return not body or body[:1] in (b" ", b"\t", b"\r", b"\x0b", b"\x0c", b"\n") or body.endswith(b"\n") or any(pair in body for pair in _LINE_START_WS)


# ---- RECORDER I/O THREAD (owner 4 Dec: "fix the event retention first, then the I/O thread"; switch LiveFeedSettings.recorder_io_thread, OFF) ------------------------------------------
# It replaces design A's writer process (out/integration/designs/RECORDER_PROCESS_SPLIT_DESIGN.md): the same bounds, the same fail-closed rule, the same acceptance (a)-(f).
#   The feed loop keeps everything that decides an identity (each line's text, wire_ref, the record_hash chain, raw_ref, part numbers, the rotation decision, closed_ts_ns) and the flush
#   CADENCE: a line is only collected (`_QueuedFile.write`), and at each existing bounded flush point the collected lines are handed to ONE I/O thread, which writes, flushes and fsyncs
#   them in hand-over order. Part closes are handed over the same way; the thread hands a closed part to the close worker (`_finish_part`) once every byte of it is written.
#   Bounds: writer lag over `soft_lag_ns` (500 ms) holds NEW quotes through the session's new-risk gates (hedges, unwinds and cancels never); over `hard_bytes` (64 MB) handed over and not
#   written, or `hard_lag_ns` (30 s), the recorder fails closed (PersistenceFailure), as does any exception in the thread (a disk error included). Never a silent gap: the failure names
#   what was not written (lines per file, the first and last wire_ref).
class _QueuedFile:
    """A recorder file under the I/O thread. `write` only collects the line (no I/O on the feed loop); `flush` hands the collected lines to the thread; `queue_fsync` asks it to fsync after
    them; `close` hands over the rest and closes. The loop never touches the real handle after opening it. `logical_bytes` is the file's size once the thread has caught up (the lines are
    ASCII), which the incident marks read instead of a stat."""

    __slots__ = ("_real", "_path", "_io", "_lines", "_size", "logical_bytes", "stream", "closed")

    def __init__(self, real: Any, io: "_RecorderIo", stream: str, path: Path | None = None) -> None:
        self._real, self._path, self._io, self.stream = real, path, io, stream
        self._lines: list[str] = []
        self._size = 0
        self.logical_bytes = 0
        self.closed = False
        if real is None:                                     # the thread creates the file (its directory too), exclusively, before anything else of it: no disk call on the loop at a rotation
            io.put("open", self, None, stream, 0)

    def write(self, text: str) -> int:
        self._lines.append(text)
        size = len(text)
        self._size += size
        self.logical_bytes += size
        return size

    def flush(self) -> None:
        if self._lines:
            lines, size = self._lines, self._size
            self._lines, self._size = [], 0
            self._io.put("write", self, lines, self.stream, size)

    def queue_fsync(self) -> None:
        self.flush()
        self._io.put("fsync", self, None, self.stream, 0)

    def close(self) -> None:
        if not self.closed:
            self.flush()
            self.closed = True
            self._io.put("close", self, None, self.stream, 0)

    def unhanded_lines(self) -> list[str]:
        return list(self._lines)


class _RecorderIo:
    """The I/O thread: one FIFO of operations, done in order. `put` is the feed loop's only cost (a deque append and an event set). Any exception in the thread stops it and calls
    `on_error(message)` with what was not written; the recorder then fails closed at its next write."""

    def __init__(self, on_error: Callable[[str], None]) -> None:
        import threading

        self._ops: deque = deque()
        self._wake = threading.Event()
        self._stop = False
        self._on_error = on_error
        self.queued_bytes = 0            # written by the feed loop only
        self.done_bytes = 0              # written by the thread only
        self.max_lag_ns = 0
        self.max_backlog_bytes = 0
        self.ops_done = 0
        self.error = ""
        self.thread = threading.Thread(target=self._run, name="recorder-io", daemon=True)
        self.thread.start()

    def put(self, kind: str, target: Any, lines: list[str] | None, stream: str, size: int) -> None:
        self.queued_bytes += size
        backlog = self.queued_bytes - self.done_bytes
        if backlog > self.max_backlog_bytes:
            self.max_backlog_bytes = backlog
        self._ops.append((time.monotonic_ns(), kind, target, lines, stream, size))
        self._wake.set()

    def call_after_writes(self, fn: Callable[[], Any]) -> None:
        """Run `fn` in the thread once every operation handed over before it is done."""
        self.put("call", fn, None, "call", 0)

    def backlog_bytes(self) -> int:
        return self.queued_bytes - self.done_bytes

    def lag_ns(self, now_mono_ns: int | None = None) -> int:
        """How long the oldest operation not yet done has waited (0 when the thread has caught up)."""
        try:
            oldest = self._ops[0][0]
        except IndexError:
            return 0
        return max(0, (time.monotonic_ns() if now_mono_ns is None else now_mono_ns) - oldest)

    def alive(self) -> bool:
        return self.thread.is_alive() and not self.error

    def _run(self) -> None:
        try:
            while True:
                self._wake.wait()
                self._wake.clear()
                while self._ops:
                    queued_ns, kind, target, lines, _stream, size = self._ops[0]
                    if kind == "write":
                        real = target._real
                        real.write("".join(lines))
                        real.flush()
                    elif kind == "fsync":
                        os.fsync(target._real.fileno())
                    elif kind == "close":
                        target._real.flush()
                        target._real.close()
                    elif kind == "open":
                        target._path.parent.mkdir(parents=True, exist_ok=True)
                        target._real = target._path.open("x", encoding="utf-8")
                    else:
                        target()
                    self._ops.popleft()
                    self.done_bytes += size
                    self.ops_done += 1
                    lag = time.monotonic_ns() - queued_ns
                    if lag > self.max_lag_ns:
                        self.max_lag_ns = lag
                if self._stop and not self._ops:
                    return
        except BaseException as exc:  # noqa: BLE001 - every failure is made loud: the recorder fails closed
            self.error = f"{type(exc).__name__}: {exc}"
            self._on_error(self.error)

    def unwritten(self, extra: dict[str, list[str]] | None = None) -> dict[str, Any]:
        """What was handed over and never written (the failed operation included), plus `extra` (lines still collected on the loop side): lines per file and the first and last wire_ref."""
        per: dict[str, int] = {}
        wire: list[str] = []
        for _queued, kind, _target, lines, stream, _size in list(self._ops):
            if kind == "write" and lines:
                per[stream] = per.get(stream, 0) + len(lines)
                if stream == "wire":
                    wire += [lines[0], lines[-1]]
        for stream, lines in (extra or {}).items():
            if lines:
                per[stream] = per.get(stream, 0) + len(lines)
                if stream == "wire":
                    wire += [lines[0], lines[-1]]

        def ref(line: str) -> str | None:
            try:
                return json.loads(line).get("wire_ref")
            except ValueError:
                return None
        return {"lines": dict(sorted(per.items())), "first_wire_ref": ref(wire[0]) if wire else None, "last_wire_ref": ref(wire[-1]) if wire else None}

    def stop(self, timeout: float | None = None) -> None:
        """Finish every operation handed over, then end the thread (`timeout`: give up waiting; abort never hangs)."""
        self._stop = True
        self._wake.set()
        self.thread.join(timeout)

    def wait_for_writes(self, timeout: float = 30.0) -> bool:
        """Block until every operation handed over so far is done (tests and the non-background incident cut only)."""
        import threading

        done = threading.Event()
        self.call_after_writes(done.set)
        return done.wait(timeout) if self.alive() else False

    def report(self) -> dict[str, Any]:
        return {"max_lag_ms": round(self.max_lag_ns / 1e6, 3), "max_backlog_bytes": self.max_backlog_bytes, "operations": self.ops_done, "bytes_written": self.done_bytes,
                "error": self.error or None}


def _persisting(method):
    """Translate a recorder write's ``OSError`` into ``PersistenceFailure``; stay failed after."""

    @wraps(method)
    def wrapper(self, *args, **kwargs):
        if self.persistence_error and not self.let_go and not self._goes_on():
            raise PersistenceFailure(f"recorder unusable after an earlier failure: {self.persistence_error}")
        try:
            return method(self, *args, **kwargs)
        except OSError as exc:
            self.persistence_error = f"{method.__name__}: {type(exc).__name__}: {exc}"
            if not self._goes_on():
                raise PersistenceFailure(self.persistence_error) from exc
        except PersistenceFailure:
            if not self._goes_on():
                raise
        return method(self, *args, **kwargs)                 # 31 Dec (order F17): the frame is still needed for the book, its record goes nowhere

    return wrapper


@dataclass(frozen=True, slots=True)
class WireFrame:
    wire_ref: str
    wire_schema_version: str
    venue: str
    channel: str
    host: str
    transport: str
    receive_ts_ns: int
    frame_encoding: str
    frame_data: str
    frame_sha256: str
    previous_record_hash: str
    record_hash: str
    receive_mono_ns: int | None = None       # W1 (0.2b): the monotonic stamp taken at the frame's ARRIVAL; present only with arrival stamping on (the record then carries wire_schema_version 1.1.0)


WIRE_SCHEMA_VERSION_MONO = "1.1.0"           # W1: 1.0.0 plus the optional receive_mono_ns field


class _ArrivalBox:
    """One book connection's arrival queue (A9 fix b): frames stamped when the reader task took them from the connection, in arrival order."""

    __slots__ = ("queue", "event", "error", "task", "last_arrival_mono_ns", "full")

    def __init__(self) -> None:
        self.queue: deque = deque()
        self.event = asyncio.Event()
        self.error: BaseException | None = None
        self.task: asyncio.Task | None = None
        self.last_arrival_mono_ns: int | None = None
        self.full = False                                     # settings.arrival_buffer_frames: the book reader stopped at the limit; the processor discards the queue and resynchronises


@dataclass(slots=True)
class VenueLiveStats:
    book_syncs: int = 0                  # times the book became VALID
    book_stream_frames: int = 0          # frames received on the book connection of this venue (any kind); the liveness evidence, never fed by the trade connection
    book_stream_silences: int = 0        # book connection silent past the book age limit (stale_disconnects counts the resulting reconnects)
    reconciles_ok: int = 0               # REST cross-checks: exact match
    reconcile_deep_diffs: int = 0        # touch agrees, deeper levels differ
    reconcile_mismatches: int = 0        # best bid/ask disagree: resync forced
    reconcile_skipped: int = 0           # snapshot not comparable (book already past it, no seq)
    reconcile_fetch_errors: int = 0
    feed_delayed_events: int = 0         # FEED_DELAYED (config time.max_feed_delay_ms)
    validation_errors: int = 0           # book events rejected by validate_canonical_event
    subscription_acks: int = 0
    subscription_rejections: int = 0
    derivative_connections: int = 0
    derivative_ticks: int = 0
    derivative_errors: int = 0
    connection_attempts: int = 0
    connections: int = 0
    disconnects: int = 0
    reconnects: int = 0
    resyncs: int = 0
    stale_disconnects: int = 0
    raw_frames: int = 0
    canonical_events: int = 0
    control_frames: int = 0
    parse_errors: int = 0
    normalization_errors: int = 0
    trade_connection_attempts: int = 0
    trade_connections: int = 0
    trade_disconnects: int = 0
    trade_reconnects: int = 0
    trade_raw_frames: int = 0
    trade_ticks: int = 0
    trade_parse_errors: int = 0
    trade_normalization_errors: int = 0
    trade_stale_disconnects: int = 0
    invalid_trades: int = 0
    exchange_ts_substituted: int = 0      # W1 (0.2b): book frames with no exchange time of their own (the adapter used the receive time): counted, the event is unchanged
    reconnect_storms: int = 0             # episodes of >= reconnect_alarm_count in the window
    reconnect_storm_active: bool = False  # until the book is VALID again
    last_error: str = ""


# K1 (owner 25 Nov): OKX public market data only (no keys; K3 trading stays off). Hosts named in OKX's v5 docs (read 25 Nov); port 8443 is being retired, so 443.
OKX_PUBLIC_WS_HOSTS = frozenset({"ws.okx.com", "wseea.okx.com", "wsus.okx.com"})
OKX_DEFAULT_PUBLIC_WS = "wss://ws.okx.com/ws/v5/public"
OKX_REST_BOOK_URL = "https://www.okx.com/api/v5/market/books"     # BOOK SANITY item 1: 40 requests per 2 s per IP (OKX v5 docs, 3 Dec); sz up to 400, 50 used
OKX_REST_BOOK_MIN_INTERVAL_S = 1.0


# K3 (owner 27 Nov, global region): the OKX DEMO public feed. Demo orders execute on the demo book, so a demo-trading session must read demo prices (as the Bybit and Binance testnet sessions read
# their testnet public feeds): a split piece's planned price and its touch cap would otherwise come from another market. UNVERIFIED host (the global docs could not be read from this host; the EEA
# copy names wseeapap.okx.com for EEA demo): the global demo host wspap.okx.com (port 8443) is from earlier OKX docs as remembered. Allowed only with LiveFeedSettings.okx_demo.
OKX_DEMO_PUBLIC_WS_HOSTS = frozenset({"wspap.okx.com"})
OKX_DEMO_PUBLIC_WS = "wss://wspap.okx.com:8443/ws/v5/public"


def check_okx_public_url(url: str, *, demo: bool = False) -> str:
    """Only wss, only an OKX public host (the demo hosts when `demo`, the mainnet ones otherwise: never mixed), only the public path. Anything else raises before a connection is made."""
    from urllib.parse import urlparse
    parsed = urlparse(url)
    hosts = OKX_DEMO_PUBLIC_WS_HOSTS if demo else OKX_PUBLIC_WS_HOSTS
    if parsed.scheme != "wss" or parsed.hostname not in hosts or parsed.path != "/ws/v5/public":
        raise ValueError(f"refusing OKX endpoint {parsed.scheme}://{parsed.hostname}{parsed.path}: only the {'demo' if demo else 'mainnet'} public market-data hosts")
    return url


@dataclass(frozen=True, slots=True)
class LiveFeedSettings:
    venues: tuple[str, ...] = ("BINANCE", "BYBIT")
    binance_market: str = "spot"
    bybit_market: str = "spot"
    binance_ws_base: str | None = None
    binance_rest_base: str | None = None
    bybit_ws_url: str | None = None
    bybit_depth: int = 50
    # K1: OKX public books + trades. Listed in `venues` only when a config asks for it; nothing changes otherwise. okx_contract_value is ctVal from OKX's public instruments
    # endpoint (contract_master.normalize_okx / okx_base_units), never typed in; 1 for spot. The text ping keeps the connection alive (OKX closes it after 30 s without data).
    okx_market: str = "linear"
    okx_ws_url: str | None = None
    okx_contract_value: str | None = None
    okx_ping_seconds: float = 20.0
    # 25 Nov: OKX server-time probe (time_integrity.PersistentServerTimeProbe: one kept HTTPS connection, first call after every connect discarded). None (the default): OFF, no task, no
    # connection, the report unchanged. A number: every that many seconds, one measurement (5 probes, then the connection is closed) goes to time_monitor.record_venue_clock("OKX"),
    # REPORT-ONLY: it never feeds the host clock monitor, the clock gate or any blocking rule. Needs OKX in `venues`.
    okx_clock_probe_seconds: float | None = None
    okx_time_host: str = "www.okx.com"
    # K3 (owner 27 Nov): True = OKX book and trades from the DEMO public host (a demo-trading session); False (the default) = mainnet public, as K1. Nothing else changes.
    okx_demo: bool = False
    # 2 Dec work order: OKX mark / index / funding. False (the default): OFF, nothing changes, and derivative streams with OKX listed stay refused. True: with derivative_streams_enabled,
    # one more OKX public connection subscribes okx_derivative_channels (mark-price and funding-rate on the SWAP instId, index-tickers on the index instId) and records the merged
    # DerivativeTicker rows in derivatives.jsonl beside Binance's and Bybit's. Mainnet public host only. The channel set is a setting so a channel OKX refuses can be dropped without code.
    okx_derivatives: bool = False
    okx_derivative_channels: tuple[str, ...] = OKX_DERIVATIVE_CHANNELS
    http_timeout_seconds: float = 10.0
    initial_sync_timeout_seconds: float = 15.0
    # Book-stream liveness (Phase D, D7, owner 8 Nov, Q-P2): a book is trusted only while its own stream is known to be alive, whatever the trade stream does. Every frame on the book
    # connection (data, control, acknowledgement, pong) is the evidence; a quiet book on a live stream stays valid. When above 0 the Bybit book connection sends an application ping
    # at this interval, so a quiet book still produces frames inside the age limit (Binance has no application ping: its liveness is its data frames and the transport's own pings).
    book_heartbeat_seconds: float = 0.0
    reconnect_min_seconds: float = 1.0
    reconnect_max_seconds: float = 30.0
    rotate_seconds: float = 3600.0
    rotate_bytes: int = 256 * 1024 * 1024
    durable: bool = True
    max_runtime_seconds: float | None = None
    max_events: int | None = None
    ohlc_interval_seconds: int = 60
    trade_streams_enabled: bool = False
    trade_stale_seconds: float = 30.0
    # Perpetuals only: Binance markPrice / Bybit linear tickers (mark, index,
    # current funding). Refused for spot markets.
    derivative_streams_enabled: bool = False
    derivative_stale_seconds: float = 30.0
    udp_enabled: bool = False
    udp_group: str = "239.255.77.77"
    udp_port: int = 19_001
    udp_interface: str = "0.0.0.0"
    udp_ttl: int = 1
    udp_depth: int = 20
    udp_max_datagram_bytes: int = 60_000
    monitor_interval_seconds: float = 1.0
    # Owner 17 Nov (A9 fix a): the recorder flushes (and fsyncs when durable) at a bounded interval instead of per record: after `recorder_flush_writes` write calls (two per recorded frame) or
    # `recorder_flush_interval_seconds` since the last flush, at the next write; a quiet feed is flushed by the monitor tick at the latest (monitor_interval_seconds later); always at part rotation and at
    # shutdown. A hard crash can lose at most that window of the newest records. recorder_flush_writes 1 with interval 0 restores the old per-record flush. What is written is byte-identical either way.
    recorder_flush_writes: int = 200
    # RECORDER STALL step 2 (owner 4 Dec; OFF): a part close no longer blocks the feed loop: the feed path flushes, closes and swaps the handles and copies what the manifests need (the time
    # monitor's percentile windows become numpy rings, copied in one memcpy); one worker thread does the fsync, line counts, sha256 passes, percentiles and manifest writes, in part order.
    # Same files and manifests; a worker failure fails the recorder loudly. On rec3v the inline close blocked ~0.75 s at every part (out/integration/client_proof/recorder_stall).
    recorder_close_worker: bool = False
    # RECORDER I/O THREAD (owner 4 Dec; OFF): the recorder's file writes, flushes, fsyncs and part closes go to one I/O thread (see _RecorderIo); the part close is the close worker's split
    # (on whenever this is on). Writer lag over recorder_io_soft_lag_ms holds new quotes (hedges, unwinds, cancels never); over recorder_io_hard_mb handed over and not written, or
    # recorder_io_hard_lag_seconds, the recorder fails closed. Owner's bounds (design A decision 1): 500 ms, 64 MB, 30 s. Off: today's path, byte for byte.
    recorder_io_thread: bool = False
    recorder_io_soft_lag_ms: float = 500.0
    recorder_io_hard_mb: float = 64.0
    recorder_io_hard_lag_seconds: float = 30.0
    recorder_flush_interval_seconds: float = 0.25
    # Owner 17 Nov (A9 fix b): stamp each BOOK frame at ARRIVAL, before it waits for processing. Off (the default, the old behaviour): the receive time is taken when the frame is processed, so a backlog in front of the
    # processor is invisible to book age and the staleness gate. On: a reader task per book connection drains the connection as fast as frames arrive and stamps wall and monotonic time on each; the frame's
    # receive_ts_ns, the book's last receive time and the stream-liveness evidence are the ARRIVAL stamps, so a processor that falls behind shows as book age and the gate marks the book STALE. The processing time is
    # kept as well (arrival_stats: backlog frames and arrival-to-processing time). Book frames only (trade and derivative streams keep their processing stamps).
    arrival_stamp: bool = False
    # Owner 22 Nov (A1 follow-up): stamp each TRADE frame at arrival too, OBSERVE-ONLY. Off (the default): trade frames are stamped when processed, as before. On: a reader task per trade connection takes
    # frames off the socket as they arrive and stamps wall and monotonic time; the stamps are RECORDED (the wire record's receive_mono_ns, the trace row's arrival_ts_ns) and counted (trade_arrival_stats),
    # while the trade's receive_ts_ns, which every decision and replay reads, stays the processing stamp. So the trade delay can be split into the venue's part and our queueing, and nothing else changes.
    trade_arrival_stamp: bool = False
    # Owner 12 Dec (concurrency additions, 2): the most frames an arrival queue may hold (oms.session_limits.arrival_buffer_frames). None (the default): no count limit, only the age rule. Book queue at
    # the limit: the age rule's own path (discard, count, FEED_BACKLOG, book stale, resync from a fresh snapshot); never a silent drop. Trade queue at the limit: the reader stops taking, so the rest
    # waits in the connection as it does with trade_arrival_stamp off: no trade is dropped, the pauses are counted (trade_arrival_stats), and frames taken after a pause carry a late arrival stamp.
    arrival_buffer_frames: int | None = None
    # W1 (owner 17 Nov): the recorder writes a `feed_health` block into each part manifest (per venue: frames, canonical events, delay statistics, silences, reconnects, backlog, exchange-time substitutions).
    # Off (the default): the part manifest is exactly as before.
    feed_health_block: bool = False
    # W2b (owner 17 Nov): incident capture (see IncidentCapture). None (the default): nothing is built, no mark is taken, no directory is made. A dict = the validated `incident_capture` block
    # (incident_policy): a trigger cuts the last pre_seconds and the next post_seconds of the recording into <session>/incidents/<id>/ as a small recording of its own.
    incident_capture: dict | None = None
    # Periodic REST cross-check of each VALID book (None: off). A best bid/ask
    # disagreement forces a resync; deeper-level differences are reported.
    rest_reconcile_seconds: float | None = None
    # Cross-venue mid divergence (two venues): classified and reported, never blocking.
    # 25 bps is ~2x the largest BTC spot divergence in the recorded 2026-09-14 cycles
    # (p50 0.39, p99 1.3-7, max 13 bps).
    cross_venue_divergence_bps: float = 25.0
    cross_venue_stall_seconds: float = 5.0
    # K3B phase 2 step 4 (owner 2 Dec, OFF): with three or more venues, one cross-venue monitor per venue pair (False: none with three venues, as before). Observe-only.
    cross_venue_every_pair: bool = False
    max_trade_deviation_bps: float = 500.0
    # Reconnect-storm alarm: this many book reconnects of one venue within the
    # window raise RECONNECT_STORM (once per episode, cleared by a VALID book).
    # The book is already untradeable while it reconnects; the alarm tells people.
    reconnect_alarm_count: int = 5
    reconnect_alarm_window_seconds: float = 300.0

    def validate(self) -> None:
        if self.reconnect_alarm_count < 2:
            raise ValueError("reconnect_alarm_count must be at least 2")
        if self.reconnect_alarm_window_seconds <= 0:
            raise ValueError("reconnect_alarm_window_seconds must be positive")
        if self.rest_reconcile_seconds is not None and self.rest_reconcile_seconds <= 0:
            raise ValueError("rest_reconcile_seconds must be positive")
        if not self.venues:
            raise ValueError("at least one venue is required")
        if any(x not in ("BINANCE", "BYBIT", "OKX") for x in self.venues):
            raise ValueError("venues must be BINANCE and/or BYBIT (or OKX, market data only)")
        if self.okx_clock_probe_seconds is not None:
            if "OKX" not in self.venues:
                raise ValueError("okx_clock_probe_seconds needs OKX in venues")
            if self.okx_clock_probe_seconds < 10:
                raise ValueError("okx_clock_probe_seconds must be at least 10")
            if self.okx_time_host not in OKX_SERVER_TIME_HOSTS:
                raise ValueError(f"okx_time_host must be one of {sorted(OKX_SERVER_TIME_HOSTS)}")
        if "OKX" in self.venues:
            if self.okx_market not in ("spot", "linear"):
                raise ValueError("okx_market must be spot or linear")
            if not self.okx_contract_value or Decimal(self.okx_contract_value) <= 0:
                raise ValueError("OKX needs okx_contract_value (ctVal from the public instruments endpoint; 1 for spot)")
            if self.okx_market == "spot" and Decimal(self.okx_contract_value) != 1:
                raise ValueError("OKX spot sizes are base-asset quantities: okx_contract_value must be 1")
            if not 0 < self.okx_ping_seconds < 30:
                raise ValueError("okx_ping_seconds must be above 0 and below 30 (OKX closes a connection after 30 s without data)")
            check_okx_public_url(self.okx_ws_url or (OKX_DEMO_PUBLIC_WS if self.okx_demo else OKX_DEFAULT_PUBLIC_WS), demo=self.okx_demo)
            if self.rest_reconcile_seconds is not None:            # BOOK SANITY item 1 (owner 3 Dec): the OKX REST cross-check
                if self.okx_demo:
                    raise ValueError("rest_reconcile_seconds: the OKX cross-check reads the production public book; it is not built for OKX demo")
                if self.rest_reconcile_seconds < OKX_REST_BOOK_MIN_INTERVAL_S:
                    raise ValueError(f"rest_reconcile_seconds with OKX must be at least {OKX_REST_BOOK_MIN_INTERVAL_S:g} s: GET /api/v5/market/books allows 40 requests per 2 seconds "
                                     "per IP (OKX v5 docs, read 3 Dec; public data, the same at every account tier); one request per interval stays at 5% of it or less")
            if self.derivative_streams_enabled and not self.okx_derivatives:
                raise ValueError("derivative streams with OKX listed need okx_derivatives=True (OKX mark-price / funding-rate / index-tickers; off by default)")
        if self.okx_derivatives:
            if "OKX" not in self.venues or not self.derivative_streams_enabled:
                raise ValueError("okx_derivatives needs OKX in venues and derivative_streams_enabled")
            if self.okx_market != "linear":
                raise ValueError("okx_derivatives needs okx_market linear (a perpetual swap)")
            if self.okx_demo:
                raise ValueError("okx_derivatives: the demo host is not known to carry the mark / funding / index channels; mainnet public only")
            channels = tuple(self.okx_derivative_channels)
            if not channels or len(set(channels)) != len(channels) or any(c not in OKX_DERIVATIVE_CHANNELS for c in channels):
                raise ValueError(f"okx_derivative_channels must be distinct names from {OKX_DERIVATIVE_CHANNELS}")
            if "mark-price" not in channels and "funding-rate" not in channels:
                raise ValueError("okx_derivative_channels needs mark-price or funding-rate (a ticker carries a mark or a funding rate)")
        if self.binance_market not in ("spot", "linear"):
            raise ValueError("binance_market must be spot or linear")
        if self.bybit_market not in ("spot", "linear"):
            raise ValueError("bybit_market must be spot or linear")
        if self.derivative_streams_enabled and any(
            market != "linear" for venue, market in (
                ("BINANCE", self.binance_market), ("BYBIT", self.bybit_market)
            ) if venue in self.venues
        ):
            raise ValueError("derivative streams need linear (perpetual) markets on every venue")
        if self.bybit_depth not in (1, 50, 200, 1000):
            raise ValueError("Bybit depth must be one of 1, 50, 200 or 1000")
        if self.http_timeout_seconds <= 0:
            raise ValueError("http_timeout_seconds must be positive")
        if self.initial_sync_timeout_seconds <= 0:
            raise ValueError("initial_sync_timeout_seconds must be positive")
        if self.book_heartbeat_seconds < 0:
            raise ValueError("book_heartbeat_seconds must not be negative")
        if self.reconnect_min_seconds <= 0:
            raise ValueError("reconnect_min_seconds must be positive")
        if self.reconnect_max_seconds < self.reconnect_min_seconds:
            raise ValueError("reconnect_max_seconds must be >= reconnect_min_seconds")
        if self.rotate_seconds <= 0 or self.rotate_bytes <= 0:
            raise ValueError("rotation thresholds must be positive")
        if self.max_runtime_seconds is not None and self.max_runtime_seconds <= 0:
            raise ValueError("max_runtime_seconds must be positive")
        if self.max_events is not None and self.max_events <= 0:
            raise ValueError("max_events must be positive")
        if self.ohlc_interval_seconds <= 0:
            raise ValueError("ohlc_interval_seconds must be positive")
        if self.trade_stale_seconds <= 0:
            raise ValueError("trade_stale_seconds must be positive")
        if self.arrival_buffer_frames is not None and (not isinstance(self.arrival_buffer_frames, int) or isinstance(self.arrival_buffer_frames, bool) or self.arrival_buffer_frames < 1):
            raise ValueError("arrival_buffer_frames must be a whole number of frames, at least 1")
        if self.monitor_interval_seconds <= 0:
            raise ValueError("monitor_interval_seconds must be positive")
        if self.recorder_flush_writes < 1 or self.recorder_flush_interval_seconds < 0:
            raise ValueError("recorder_flush_writes must be at least 1 and recorder_flush_interval_seconds not negative")
        if not (0 < self.recorder_io_soft_lag_ms <= self.recorder_io_hard_lag_seconds * 1000) or self.recorder_io_hard_mb <= 0:
            raise ValueError("recorder_io bounds: the soft lag must be positive and not above the hard lag, and the hard size positive")
        if self.udp_enabled:
            UdpPublisherSettings(
                group=self.udp_group,
                port=self.udp_port,
                interface=self.udp_interface,
                ttl=self.udp_ttl,
                depth=self.udp_depth,
                max_datagram_bytes=self.udp_max_datagram_bytes,
            ).validate()


def _event_fields(event: Any) -> dict[str, Any]:
    """The event's fields as one flat dict, NOT deep-copied: nested dataclasses (the book levels) are turned into dicts by `_event_default` while json.dumps writes them, so the text equals json.dumps(asdict(event))."""
    row = {f.name: getattr(event, f.name) for f in fields(event)}
    if row.get("connection_epoch", None) == 0 and row.get("reference_data_version", None) == "":
        del row["connection_epoch"], row["reference_data_version"]      # B5 follow-up (3 Dec): an unstamped event is written byte-identical to before B5; only stamped rows carry the two fields
    return row


def _event_default(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    return json_default(value)


class RotatingLiveRecorder:
    """Raw-first rotating wire/raw/canonical recorder for a live session."""

    def __init__(
        self,
        output_dir: Path,
        session_id: str,
        *,
        rotate_seconds: float,
        rotate_bytes: int,
        durable: bool,
        clock_ns: Callable[[], int] = time.time_ns,
        flush_every: int = 1,
        flush_interval_ns: int = 0,
        close_worker: bool = False,
        io_thread: bool = False,
        io_soft_lag_ns: int = 500_000_000,
        io_hard_bytes: int = 64 << 20,
        io_hard_lag_ns: int = 30_000_000_000,
    ) -> None:
        self.output_dir = output_dir
        self.session_id = session_id
        # RECORDER I/O THREAD (switch recorder_io_thread, OFF; see _RecorderIo): file I/O in one thread; the part close is always the close worker's split under it (the inline close
        # counts lines and hashes the files from disk, which the thread may not have written yet).
        self.io_thread = bool(io_thread)
        self.io_soft_lag_ns, self.io_hard_bytes, self.io_hard_lag_ns = int(io_soft_lag_ns), int(io_hard_bytes), int(io_hard_lag_ns)
        self._io: _RecorderIo | None = None
        self.on_io_failure: Callable[[str], None] | None = None     # set by the live service: the event loop learns of a dead I/O thread at once, not at the next write
        close_worker = close_worker or self.io_thread
        # RECORDER STALL step 2 (owner 4 Dec; switch recorder_close_worker, OFF): a part close only flushes, closes and swaps the handles on the feed path; one worker thread does the rest
        # (fsync, line counts, sha256 passes, the health block's percentiles, the manifests), in part order. Off: the inline close, unchanged.
        self.close_worker = bool(close_worker)
        self.health_finish: Callable[[dict], dict | None] | None = None   # with close_worker: completes a captured health block in the worker (the service's finish_feed_health)
        self._close_pool: Any = None
        self.session_dir = output_dir / session_id
        if self.session_dir.exists() and any(self.session_dir.iterdir()):
            raise FileExistsError(
                f"live session already exists and will not be overwritten: {self.session_dir}"
            )
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.rotate_ns = int(rotate_seconds * 1_000_000_000)
        self.rotate_bytes = rotate_bytes
        self.durable = durable
        self.clock_ns = clock_ns
        self.part_number = 0
        self.part_started_ns = 0
        self.wire_count = 0
        self.canonical_count = 0
        self.trade_count = 0
        self.derivative_count = 0
        self._derivative_handle: Any = None
        self.rejected_count = 0
        self.control_count = 0
        # Frame accounting: every captured wire frame stays open until one disposition
        # (canonical, trade, derivative, control, rejected) resolves it.
        self._open_frames: dict[str, None] = {}
        self.frame_dispositions: dict[str, int] = {}
        self._part_start_counts: dict[str, int] = {}
        self.last_persisted_receive_ts_ns: int | None = None
        self.max_persistence_lag_ns = 0
        self.parts: list[dict[str, Any]] = []
        self._wire_previous_hash = GENESIS_HASH
        self._wire_ordinal = 0
        self._raw_writer: RawCaptureWriter | None = None
        self._wire_handle: Any = None
        self._canonical_handle: Any = None
        self._trade_handle: Any = None
        self._trace_handle: Any = None
        self._quarantine_handle: Any = None
        self._part_dir: Path | None = None
        self._closed = False
        self.persistence_error = ""
        # 31 Dec (order F17): asked once when the recording fails. True = something is open (a fill without its hedge, an order at a venue): market data must go on, unrecorded, until it is closed.
        self.keep_going: Callable[[str], bool] | None = None
        self.let_go = False
        self.health_provider: Callable[[], dict | None] | None = None      # W1: set by the service when settings.feed_health_block is on
        # Owner 17 Nov (A9 fix a): buffered writes flushed at a BOUNDED interval instead of per record. With flush_every 1 and flush_interval_ns 0 (the old behaviour, still the default of this class) every write is
        # flushed (and fsynced when durable) at once. Otherwise a flush happens when `flush_every` write calls have gathered, or `flush_interval_ns` has passed since the last flush at the next write, or the service's
        # monitor tick finds the data older than that (`flush_if_due`), and always when a part is closed and at shutdown. What is written is unchanged: only WHEN it reaches the disk. A hard crash can lose at most that window.
        self.flush_every = max(1, int(flush_every))
        self.flush_interval_ns = max(0, int(flush_interval_ns))
        self._deferred = self.flush_every > 1 or self.flush_interval_ns > 0
        self._dirty: dict[int, Any] = {}
        self._unflushed = 0
        self._last_flush_mono_ns = time.monotonic_ns()
        self.flush_count = 0
        self._part_bytes = 0                                 # bytes written to wire + canonical + trades of the open part (the raw file is counted by its writer): the rotation test needs no stat per frame

    @staticmethod
    def _canonical_json(value: Any) -> str:
        return json.dumps(
            value, default=json_default, sort_keys=True, separators=(",", ":")
        )

    @staticmethod
    def _file_sha256(path: Path) -> str:
        digest = sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()

    def _goes_on(self) -> bool:
        return not self.let_go and self.keep_going is not None and self.keep_going(self.persistence_error) and self.let_go

    def give_up(self, reason: str) -> None:
        """31 Dec (order F17): write nothing any more, without an error at each frame. The files stay as they are; close() still refuses, so nothing claims a whole recording."""
        if self.let_go:
            return
        self.persistence_error = self.persistence_error or reason
        self.let_go = True
        for handle in (self._wire_handle, self._canonical_handle, self._trade_handle, self._trace_handle, self._quarantine_handle, self._derivative_handle, getattr(self._raw_writer, "_handle", None)):
            if handle is not None and not isinstance(handle, _QueuedFile):
                with suppress(OSError, ValueError):
                    handle.close()
        nowhere = open(os.devnull, "w", encoding="utf-8")
        self._raw_writer = RawCaptureWriter(self.output_dir, f"{self.session_id}/nowhere", durable=False, open_file=False)
        self._raw_writer.autoflush = False
        self._raw_writer._handle = nowhere
        self._wire_handle = self._canonical_handle = self._trade_handle = self._trace_handle = self._quarantine_handle = self._derivative_handle = nowhere
        self._part_dir, self.durable = None, False
        self._dirty.clear()

    def _flush(self, handle: Any) -> None:
        if self.let_go:
            return
        if not self._deferred:
            handle.flush()
            if self.durable:
                fsync_handle(handle)
            if self._io is not None:
                self._io_check()
            return
        self._dirty[id(handle)] = handle
        self._unflushed += 1
        if self._unflushed >= self.flush_every or time.monotonic_ns() - self._last_flush_mono_ns >= self.flush_interval_ns:
            self.flush_now()

    def _flush_immediate(self, handle: Any) -> None:
        handle.flush()
        if self.durable:
            fsync_handle(handle)

    def flush_now(self) -> None:
        """Flush every handle with unflushed data (fsync when durable), including the raw writer's."""
        if self.let_go:
            return
        for handle in self._dirty.values():
            handle.flush()
            if self.durable:
                fsync_handle(handle)
        self._dirty.clear()
        if self._raw_writer is not None:
            self._raw_writer.flush()
        self._unflushed = 0
        self._last_flush_mono_ns = time.monotonic_ns()
        self.flush_count += 1
        if self._io is not None:
            self._io_check()

    @_persisting
    def flush_if_due(self) -> None:
        """The monitor tick's call: data that sat longer than the interval with no write after it (a quiet feed) is flushed now."""
        if self.let_go:
            return
        if self._deferred and not self._closed and (self._unflushed or self._raw_writer is not None) and time.monotonic_ns() - self._last_flush_mono_ns >= self.flush_interval_ns:
            self.flush_now()
        if self._io is not None and not self._closed:
            self._io_check()                                  # a quiet feed still fails closed when the writer is stuck

    def open_files(self) -> dict[str, Path]:
        """The open part's files by stream (W2b: the incident ring measures them at each mark). Empty before the first frame."""
        if self._part_dir is None or self._raw_writer is None:
            return {}
        out = {name: self._part_dir / f"{name}.jsonl" for name in ("wire", "raw", "canonical", "trades", "trace", "quarantine")}
        if self._derivative_handle is not None:
            out["derivatives"] = self._part_dir / "derivatives.jsonl"
        return out

    def _open_part(self, now_ns: int) -> None:
        self.part_number += 1
        part_name = f"part-{self.part_number:06d}"
        relative_session = f"{self.session_id}/{part_name}"
        if self.io_thread:                                   # RECORDER I/O THREAD: the part's directory and files are created by the thread, in order, before any write to them; the loop makes no disk call
            if self._io is None:
                self._io = _RecorderIo(self._io_failed)
            self._raw_writer = RawCaptureWriter(self.output_dir, relative_session, durable=self.durable, open_file=False)
            if self._deferred:
                self._raw_writer.autoflush = False
            self._part_bytes = 0
            self._part_dir = part_dir = self.session_dir / part_name
            self._raw_writer._handle = _QueuedFile(None, self._io, "raw", part_dir / "raw.jsonl")
            self._wire_handle = _QueuedFile(None, self._io, "wire", part_dir / "wire.jsonl")
            self._canonical_handle = _QueuedFile(None, self._io, "canonical", part_dir / "canonical.jsonl")
            self._trade_handle = _QueuedFile(None, self._io, "trades", part_dir / "trades.jsonl")
            self._trace_handle = _QueuedFile(None, self._io, "trace", part_dir / "trace.jsonl")
            self._quarantine_handle = _QueuedFile(None, self._io, "quarantine", part_dir / "quarantine.jsonl")
        else:
            self._raw_writer = RawCaptureWriter(
                self.output_dir, relative_session, durable=self.durable
            )
            if self._deferred:
                self._raw_writer.autoflush = False
            self._part_bytes = 0
            self._part_dir = self.session_dir / part_name
            self._wire_handle = (self._part_dir / "wire.jsonl").open("x", encoding="utf-8")
            self._canonical_handle = (self._part_dir / "canonical.jsonl").open(
                "x", encoding="utf-8"
            )
            self._trade_handle = (self._part_dir / "trades.jsonl").open(
                "x", encoding="utf-8"
            )
            self._trace_handle = (self._part_dir / "trace.jsonl").open("x", encoding="utf-8")
            self._quarantine_handle = (self._part_dir / "quarantine.jsonl").open(
                "x", encoding="utf-8"
            )
        self.part_started_ns = now_ns
        self._wire_previous_hash = GENESIS_HASH
        self._wire_ordinal = 0
        self._part_start_counts = {"canonical": self.canonical_count, "trades": self.trade_count,
                                   "derivatives": self.derivative_count}

    def _should_rotate(self, now_ns: int) -> bool:
        if self._raw_writer is None:
            return False
        elapsed = now_ns - self.part_started_ns >= self.rotate_ns
        size = self._raw_writer.bytes_written + self._part_bytes          # the bytes of raw + wire + canonical + trades written so far (the lines are ASCII), counted as they are written: the same number the four file sizes gave
        return elapsed or size >= self.rotate_bytes

    def _ensure_part(self, now_ns: int) -> None:
        if self._raw_writer is None:
            self._open_part(now_ns)
        elif not self.let_go and self._should_rotate(now_ns):
            self._close_part()
            self._open_part(now_ns)

    @_persisting
    def capture_wire(
        self,
        *,
        venue: str,
        channel: str,
        host: str,
        transport: str,
        receive_ts_ns: int,
        original_frame: str | bytes,
        receive_mono_ns: int | None = None,
    ) -> WireFrame:
        if self._closed:
            raise RuntimeError("live recorder is closed")
        self._ensure_part(receive_ts_ns)
        if isinstance(original_frame, bytes):
            import base64

            frame_bytes = original_frame
            frame_data = base64.b64encode(original_frame).decode("ascii")
            encoding = "BASE64"
        else:
            frame_bytes = original_frame.encode("utf-8")
            frame_data = original_frame
            encoding = "UTF8"
        frame_sha256 = sha256(frame_bytes).hexdigest()
        self._wire_ordinal += 1
        unsigned = {
            "wire_ref": sha256(
                f"{self.session_id}|{self.part_number}|{self._wire_ordinal}|{venue}|"
                f"{channel}|{receive_ts_ns}|{frame_sha256}".encode()
            ).hexdigest(),
            "wire_schema_version": WIRE_SCHEMA_VERSION,
            "venue": venue,
            "channel": channel,
            "host": host,
            "transport": transport,
            "receive_ts_ns": receive_ts_ns,
            "frame_encoding": encoding,
            "frame_data": frame_data,
            "frame_sha256": frame_sha256,
            "previous_record_hash": self._wire_previous_hash,
        }
        if receive_mono_ns is not None:                       # W1: additive, only with arrival stamping on; a record without it is byte-identical to before
            unsigned["wire_schema_version"] = WIRE_SCHEMA_VERSION_MONO
            unsigned["receive_mono_ns"] = int(receive_mono_ns)
        record_hash = sha256(self._canonical_json(unsigned).encode()).hexdigest()
        wire = WireFrame(record_hash=record_hash, **unsigned)
        line = self._canonical_json({**unsigned, "record_hash": record_hash}) + "\n"           # the record's fields are exactly unsigned + record_hash: the same line as asdict(wire), without the copy
        self._wire_handle.write(line)
        self._part_bytes += len(line)
        self._flush(self._wire_handle)
        self._wire_previous_hash = record_hash
        self.wire_count += 1
        self._open_frames[wire.wire_ref] = None
        return wire

    def _resolve_frame(self, wire: WireFrame, disposition: str) -> None:
        """The frame's first disposition counts once (a trade frame may carry several ticks)."""
        if self._open_frames.pop(wire.wire_ref, "resolved") is None:
            self.frame_dispositions[disposition] = self.frame_dispositions.get(disposition, 0) + 1

    def frame_accounting(self) -> dict[str, Any]:
        """Received = sum of dispositions, nothing left open: no frame silently dropped."""
        resolved = sum(self.frame_dispositions.values())
        unresolved = list(self._open_frames)
        return {
            "captured": self.wire_count,
            "dispositions": dict(sorted(self.frame_dispositions.items())),
            "unresolved": len(unresolved),
            "unresolved_wire_refs": unresolved[:20],
            "consistent": not unresolved and resolved == self.wire_count,
        }

    @staticmethod
    def _line_count(path: Path) -> int:
        if not path.exists():
            return 0
        with path.open("rb") as handle:
            return sum(1 for line in handle if line.strip())

    @_persisting
    def append_payload(
        self,
        wire: WireFrame,
        *,
        payload: dict[str, Any],
        vendor: str,
        adapter_version: str,
    ) -> RawFrame:
        if self._raw_writer is None:
            raise RuntimeError("wire frame has no active part")
        if wire.frame_encoding == "BASE64":
            import base64

            original_frame: str | bytes = base64.b64decode(wire.frame_data)
        else:
            original_frame = wire.frame_data
        return self._raw_writer.append(
            venue=wire.venue,
            vendor=vendor,
            channel=wire.channel,
            host=wire.host,
            receive_ts_ns=wire.receive_ts_ns,
            payload=payload,
            adapter_version=adapter_version,
            original_frame=original_frame,
            transport=wire.transport,
            wire_ref=wire.wire_ref,
        )

    @_persisting
    def record_event(
        self, wire: WireFrame, raw: RawFrame, event: MarketEvent, arrival_ordinal: int = 0
    ) -> None:
        line = json.dumps(_event_fields(event), default=_event_default, sort_keys=True) + "\n"       # the same text as json.dumps(asdict(event), default=json_default, sort_keys=True), without asdict's deep copy
        self._canonical_handle.write(line)
        self._part_bytes += len(line)
        self._trace_handle.write(self._canonical_json({
            "wire_ref": wire.wire_ref,
            "raw_ref": raw.raw_ref,
            "canonical_event_id": event.event_id,
            "venue": event.venue,
            "instrument_id": event.instrument_id,
            "sequence_start": event.sequence_start,
            "sequence": event.sequence,
            "receive_ts_ns": event.receive_ts_ns,
            "arrival_ordinal": arrival_ordinal,
            "disposition": "CANONICAL",
            **({"receive_mono_ns": wire.receive_mono_ns} if wire.receive_mono_ns is not None else {}),      # W1: the canonical event's monotonic receive stamp, linked through the trace row (the event dataclass is unchanged)
        }) + "\n")
        self._flush(self._canonical_handle)
        self._flush(self._trace_handle)
        persisted_ns = self.clock_ns()
        self.last_persisted_receive_ts_ns = event.receive_ts_ns
        self.max_persistence_lag_ns = max(
            self.max_persistence_lag_ns, max(0, persisted_ns - event.receive_ts_ns)
        )
        self.canonical_count += 1
        self._resolve_frame(wire, "CANONICAL")

    @_persisting
    def record_trade(self, wire: WireFrame, raw: RawFrame, tick: TradeTick, arrival_ts_ns: int | None = None) -> None:
        line = self._canonical_json(tick.to_dict()) + "\n"
        self._trade_handle.write(line)
        self._part_bytes += len(line)
        self._trace_handle.write(self._canonical_json({
            "wire_ref": wire.wire_ref,
            "raw_ref": raw.raw_ref,
            "canonical_event_id": tick.event_id,
            "venue": tick.venue,
            "instrument_id": tick.instrument_id,
            "trade_id": tick.trade_id,
            "receive_ts_ns": tick.receive_ts_ns,
            "arrival_ordinal": tick.arrival_ordinal,
            "disposition": "TRADE",
            **({"arrival_ts_ns": int(arrival_ts_ns), "receive_mono_ns": wire.receive_mono_ns} if arrival_ts_ns is not None else {}),     # owner 22 Nov: trade arrival stamps, only when on
        }) + "\n")
        self._flush(self._trade_handle)
        self._flush(self._trace_handle)
        persisted_ns = self.clock_ns()
        self.last_persisted_receive_ts_ns = tick.receive_ts_ns
        self.max_persistence_lag_ns = max(
            self.max_persistence_lag_ns, max(0, persisted_ns - tick.receive_ts_ns)
        )
        self.trade_count += 1
        self._resolve_frame(wire, "TRADE")

    @_persisting
    def record_derivative(self, wire: WireFrame, raw: RawFrame, ticker: Any) -> None:
        """Mark/index/funding ticker; ``derivatives.jsonl`` exists only in parts that have one."""
        if self._derivative_handle is None:
            if self._io is not None:
                self._derivative_handle = _QueuedFile(None, self._io, "derivatives", self._part_dir / "derivatives.jsonl")
            else:
                self._derivative_handle = (self._part_dir / "derivatives.jsonl").open("x", encoding="utf-8")
        self._derivative_handle.write(self._canonical_json(ticker.to_dict()) + "\n")
        self._trace_handle.write(self._canonical_json({
            "wire_ref": wire.wire_ref, "raw_ref": raw.raw_ref,
            "canonical_event_id": ticker.event_id, "venue": ticker.venue,
            "instrument_id": ticker.instrument_id, "receive_ts_ns": ticker.receive_ts_ns,
            "arrival_ordinal": ticker.arrival_ordinal, "disposition": "DERIVATIVE",
        }) + "\n")
        self._flush(self._derivative_handle)
        self._flush(self._trace_handle)
        persisted_ns = self.clock_ns()
        self.last_persisted_receive_ts_ns = ticker.receive_ts_ns
        self.max_persistence_lag_ns = max(
            self.max_persistence_lag_ns, max(0, persisted_ns - ticker.receive_ts_ns)
        )
        self.derivative_count += 1
        self._resolve_frame(wire, "DERIVATIVE")

    @_persisting
    def record_control(self, wire: WireFrame, raw: RawFrame) -> None:
        self._trace_handle.write(self._canonical_json({
            "wire_ref": wire.wire_ref,
            "raw_ref": raw.raw_ref,
            "canonical_event_id": None,
            "venue": raw.venue,
            "receive_ts_ns": raw.receive_ts_ns,
            "disposition": "CONTROL",
        }) + "\n")
        self._flush(self._trace_handle)
        self.control_count += 1
        self._resolve_frame(wire, "CONTROL")

    @_persisting
    def record_rejection(
        self,
        wire: WireFrame,
        error: Exception,
        *,
        raw_ref: str = "",
        stage: str,
    ) -> None:
        self._quarantine_handle.write(self._canonical_json({
            "wire_ref": wire.wire_ref,
            "raw_ref": raw_ref,
            "venue": wire.venue,
            "receive_ts_ns": wire.receive_ts_ns,
            "stage": stage,
            "error_type": type(error).__name__,
            "error": str(error),
        }) + "\n")
        self._flush(self._quarantine_handle)
        self.rejected_count += 1
        self._resolve_frame(wire, "REJECTED")

    @staticmethod
    def _line_count_fast(path: Path) -> int:
        """`_line_count`'s value (lines that are not whitespace-only) by C-level byte operations on 64 KB blocks (a substring pre-filter, not the regex, and a short sleep after each block), for the close worker: the interpreter lock is held for one block at a time,
        not for a Python loop over every line. A block holding an empty or whitespace-only line is counted the exact way. 64 KB, not 1 MB: the concatenation, slices and regex scan of a
        block hold the lock without a switch point, and the feed loop gives the lock up at every file write, so with 1 MB blocks each of its writes could wait for a whole block (a
        256 MB part at 1,000 events/s per venue: book lag 911 ms in the second after the close, stress_feed step 3 recheck, 4 Dec); the worker's own reads also release it more often."""
        if not path.exists():
            return 0
        count, tail = 0, b""
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(64 * 1024), b""):
                data = tail + block
                cut = data.rfind(b"\n")
                if cut < 0:
                    tail = data
                    continue
                body, tail = data[:cut], data[cut + 1:]
                if not _maybe_blank_line(body):
                    count += body.count(b"\n") + 1
                else:
                    count += sum(1 for line in body.split(b"\n") if line.strip())
                time.sleep(_WORKER_YIELD_SECONDS)
        if tail.strip():
            count += 1
        return count

    def _write_part_manifest(self, part_dir: Path, part: dict[str, Any]) -> None:
        (part_dir / "live_part_manifest.json").write_text(json.dumps(part, indent=2, sort_keys=True), encoding="utf-8")

    def _close_part_deferred(self) -> None:
        """The close worker's split of `_close_part` (switch recorder_close_worker). On the feed path: flush, close and swap the handles, the raw writer's deferred close, and the values the
        manifests stamp (closed_ts_ns, the health capture) in the inline order; the rest goes to `_finish_part` in the worker."""
        if self.persistence_error:
            raise PersistenceFailure(f"recorder unusable after an earlier failure: {self.persistence_error}")
        if self._deferred:
            self.flush_now()
        for handle in (self._wire_handle, self._canonical_handle, self._trade_handle, self._trace_handle, self._quarantine_handle):
            handle.flush()
            handle.close()
        if self._derivative_handle is not None:
            self._derivative_handle.flush()
            self._derivative_handle.close()
        raw = self._raw_writer
        raw_manifest = raw.close(defer=True)
        part_dir = self._part_dir
        paths = {name: part_dir / f"{name}.jsonl" for name in ("wire", "raw", "canonical", "trades", "trace", "quarantine")}
        if self._derivative_handle is not None:
            paths["derivatives"] = part_dir / "derivatives.jsonl"
            self._derivative_handle = None
        recorded = {"canonical": self.canonical_count, "trades": self.trade_count, "derivatives": self.derivative_count}
        job = {"part": self.part_number, "part_dir": part_dir, "started_ts_ns": self.part_started_ns, "closed_ts_ns": self.clock_ns(), "raw": raw, "raw_manifest": raw_manifest,
               "paths": paths, "terminal": self._wire_previous_hash,
               "recorded": {name: recorded[name] - self._part_start_counts.get(name, 0) for name in recorded}}
        job["health"] = self.health_provider() if self.health_provider is not None else None
        if self._close_pool is None:
            from concurrent.futures import ThreadPoolExecutor
            self._close_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="recorder-close")
        if self._io is not None:
            pool = self._close_pool
            self._io.call_after_writes(lambda: pool.submit(self._finish_part, job))      # the I/O thread passes the part to the close worker once every byte of it is written and closed
            self._io_check()
        else:
            self._close_pool.submit(self._finish_part, job)
        self._raw_writer = None
        self._part_dir = None

    def _finish_part(self, job: dict[str, Any]) -> None:
        """In the close worker: what the inline close does after the handles are closed, producing the same manifest. Any failure marks the recorder failed (persistence_error): its next
        write raises PersistenceFailure, and close() raises it; never a silent gap."""
        try:
            if self.durable:
                for path in job["paths"].values():
                    if path.name != "raw.jsonl" and path.exists():
                        fd = os.open(path, os.O_RDONLY)
                        try:
                            os.fsync(fd)
                        finally:
                            os.close(fd)
            raw_manifest = job["raw"].finish_close(job["raw_manifest"])
            part_dir = job["part_dir"]
            stage_counts = {name: {"recorded": job["recorded"][name], "on_disk": self._line_count_fast(part_dir / f"{name}.jsonl")} for name in job["recorded"]}
            consistent = all(row["recorded"] == row["on_disk"] for row in stage_counts.values())
            part = {
                "part": job["part"],
                "directory": str(part_dir),
                "started_ts_ns": job["started_ts_ns"],
                "closed_ts_ns": job["closed_ts_ns"],
                "raw_manifest": raw_manifest,
                "files": {name: {"path": str(path), "sha256": self._file_sha256(path)} for name, path in job["paths"].items()},
                "terminal_wire_record_hash": job["terminal"],
                "stage_counts": {**stage_counts, "consistent": consistent},
            }
            if job["health"] is not None:
                block = self.health_finish(job["health"]) if self.health_finish is not None else job["health"]
                if block is not None:
                    part["feed_health"] = block
            if not consistent:
                LOGGER.error("STAGE_COUNT_MISMATCH part %s: %s", job["part"], stage_counts)
            self._write_part_manifest(part_dir, part)
            self.parts.append(part)
        except Exception as exc:  # noqa: BLE001 - every failure is made loud
            self.persistence_error = self.persistence_error or f"close worker, part {job['part']}: {type(exc).__name__}: {exc}"
            LOGGER.error("RECORDER_CLOSE_WORKER_FAILED part %s: %s", job["part"], exc)

    # ---- the I/O thread's bounds and hooks (switch recorder_io_thread)
    def _unhanded_lines(self) -> dict[str, list[str]]:
        handles = {"wire": self._wire_handle, "canonical": self._canonical_handle, "trades": self._trade_handle, "trace": self._trace_handle, "quarantine": self._quarantine_handle,
                   "derivatives": self._derivative_handle, "raw": getattr(self._raw_writer, "_handle", None)}
        return {name: h.unhanded_lines() for name, h in handles.items() if isinstance(h, _QueuedFile)}

    def _io_failed(self, error: str) -> None:
        """Called in the I/O thread when it stops on an exception: the recorder fails closed at its next write (the existing PersistenceFailure path), and the event loop is told at
        once (on_io_failure). The message names what will not reach the disk: handed over and not written, and still collected on the loop side."""
        message = f"recorder I/O thread: {error}; not written: {self._io.unwritten(self._unhanded_lines())}"
        self.persistence_error = self.persistence_error or message
        LOGGER.error("RECORDER_IO_THREAD_FAILED: %s", message)
        if self.on_io_failure is not None:
            with suppress(Exception):
                self.on_io_failure(message)

    def _io_check(self) -> None:
        """At each hand-over point: a dead thread, or a writer past the hard bound, fails the recorder closed."""
        io = self._io
        if self.persistence_error:
            raise PersistenceFailure(f"recorder unusable after an earlier failure: {self.persistence_error}")
        if not io.thread.is_alive() and not io._stop:
            self.persistence_error = f"recorder I/O thread is not running; not written: {io.unwritten()}"
        elif io.backlog_bytes() > self.io_hard_bytes or io.lag_ns() > self.io_hard_lag_ns:
            self.persistence_error = (f"recorder I/O thread behind the hard bound: {io.backlog_bytes()} bytes not written (limit {self.io_hard_bytes}), lag {io.lag_ns() / 1e6:.0f} ms "
                                      f"(limit {self.io_hard_lag_ns / 1e6:.0f} ms)")
        if self.persistence_error:
            LOGGER.error("RECORDER_IO_FAIL_CLOSED: %s", self.persistence_error)
            raise PersistenceFailure(self.persistence_error)

    def io_backlogged(self) -> bool:
        """The soft bound: the writer is more than io_soft_lag_ns behind. The session holds NEW quotes while this is true (hedges, unwinds and cancels never)."""
        return self._io is not None and not self.let_go and self._io.lag_ns() > self.io_soft_lag_ns

    def open_sizes(self) -> dict[str, tuple[Path, int]]:
        """The open part's files and their sizes once the I/O thread has caught up (what a stat would show after it): the incident marks under the I/O thread."""
        if self._part_dir is None or self._raw_writer is None:
            return {}
        handles = {"wire": self._wire_handle, "raw": self._raw_writer._handle, "canonical": self._canonical_handle, "trades": self._trade_handle, "trace": self._trace_handle,
                   "quarantine": self._quarantine_handle, "derivatives": self._derivative_handle}
        return {name: (self._part_dir / f"{name}.jsonl", handle.logical_bytes) for name, handle in handles.items() if handle is not None}

    def after_writes(self, fn: Callable[[], Any]) -> None:
        """Run `fn` (in the I/O thread) once everything handed over so far is written; at once without the thread."""
        if self._io is None or self.let_go:
            fn()
        else:
            self._io.call_after_writes(fn)

    def wait_for_writes(self, timeout: float = 30.0) -> bool:
        return True if self._io is None or self.let_go else self._io.wait_for_writes(timeout)

    def io_report(self) -> dict[str, Any] | None:
        if not self.io_thread:
            return None
        return {"switch": "recorder_io_thread", "soft_lag_ms": self.io_soft_lag_ns / 1e6, "hard_mb": self.io_hard_bytes / (1 << 20), "hard_lag_s": self.io_hard_lag_ns / 1e9,
                **(self._io.report() if self._io is not None else {}),
                "persistence_lag_note": "max_persistence_lag_ns counts to the hand-over to the I/O thread; the writer's own lag is max_lag_ms here"}

    def _drain_close_worker(self) -> None:
        if self._close_pool is not None:
            self._close_pool.shutdown(wait=True)
            self._close_pool = None

    def _close_part(self) -> None:
        if self._raw_writer is None or self._part_dir is None:
            return
        if self.close_worker:
            self._close_part_deferred()
            return
        if self._deferred:
            self.flush_now()
        for handle in (
            self._wire_handle,
            self._canonical_handle,
            self._trade_handle,
            self._trace_handle,
            self._quarantine_handle,
        ):
            self._flush_immediate(handle)
            handle.close()
        if self._derivative_handle is not None:
            self._flush_immediate(self._derivative_handle)
            self._derivative_handle.close()
        raw_manifest = self._raw_writer.close()
        paths = {
            "wire": self._part_dir / "wire.jsonl",
            "raw": self._part_dir / "raw.jsonl",
            "canonical": self._part_dir / "canonical.jsonl",
            "trades": self._part_dir / "trades.jsonl",
            "trace": self._part_dir / "trace.jsonl",
            "quarantine": self._part_dir / "quarantine.jsonl",
        }
        if self._derivative_handle is not None:
            paths["derivatives"] = self._part_dir / "derivatives.jsonl"
            self._derivative_handle = None
        # Persisted = recorded: the part's files hold exactly the events counted into them.
        recorded = {"canonical": self.canonical_count, "trades": self.trade_count,
                    "derivatives": self.derivative_count}
        stage_counts = {
            name: {"recorded": recorded[name] - self._part_start_counts.get(name, 0),
                   "on_disk": self._line_count(self._part_dir / f"{name}.jsonl")}
            for name in recorded
        }
        stage_counts_consistent = all(row["recorded"] == row["on_disk"] for row in stage_counts.values())
        part = {
            "part": self.part_number,
            "directory": str(self._part_dir),
            "started_ts_ns": self.part_started_ns,
            "closed_ts_ns": self.clock_ns(),
            "raw_manifest": raw_manifest,
            "files": {
                name: {"path": str(path), "sha256": self._file_sha256(path)}
                for name, path in paths.items()
            },
            "terminal_wire_record_hash": self._wire_previous_hash,
            "stage_counts": {**stage_counts, "consistent": stage_counts_consistent},
        }
        if self.health_provider is not None:                  # W1: per-part feed health (cumulative since the session start; the previous part's block is the baseline to subtract)
            block = self.health_provider()
            if block is not None:
                part["feed_health"] = block
        if not stage_counts_consistent:
            LOGGER.error("STAGE_COUNT_MISMATCH part %s: %s", self.part_number, stage_counts)
        (self._part_dir / "live_part_manifest.json").write_text(
            json.dumps(part, indent=2, sort_keys=True), encoding="utf-8"
        )
        self.parts.append(part)
        self._raw_writer = None
        self._part_dir = None

    def abort(self) -> None:
        """Release every open file without sealing the part (after a recording failure).

        The part keeps whatever was written; no manifest claims it is complete.
        """
        for handle in (self._wire_handle, self._canonical_handle, self._trade_handle,
                       self._trace_handle, self._quarantine_handle, self._derivative_handle,
                       getattr(self._raw_writer, "_handle", None)):
            if handle is not None:
                with suppress(OSError, ValueError):
                    handle.close()
        self._closed = True
        if self._io is not None:
            with suppress(Exception):
                self._io.stop(timeout=5.0)                      # what was handed over is written if the thread still can; never hangs
        with suppress(Exception):
            self._drain_close_worker()

    def close(self, service_summary: dict[str, Any]) -> dict[str, Any]:
        if self._closed:
            raise RuntimeError("live recorder already closed")
        if self.let_go:
            raise PersistenceFailure(self.persistence_error)
        self._close_part()
        if self._io is not None:
            self._io.stop()                                      # every byte written and every part handed to the close worker before it is drained
            if self._io.error and not self.persistence_error:
                self.persistence_error = f"recorder I/O thread: {self._io.error}"
        if self.close_worker:
            self._drain_close_worker()                           # every part's manifest is written before the session manifest reads self.parts
            if self.persistence_error:
                raise PersistenceFailure(f"recorder close worker failed: {self.persistence_error}")
        self._closed = True
        stable = {
            "session_id": self.session_id,
            "wire_records": self.wire_count,
            "canonical_events": self.canonical_count,
            "trade_ticks": self.trade_count,
            **({"derivative_ticks": self.derivative_count} if self.derivative_count else {}),
            "control_frames": self.control_count,
            "rejected_frames": self.rejected_count,
            "frame_accounting": self.frame_accounting(),
            "parts": [
                {
                    "part": x["part"],
                    "files": x["files"],
                    "terminal_wire_record_hash": x["terminal_wire_record_hash"],
                    "terminal_raw_record_hash": x["raw_manifest"]["terminal_record_hash"],
                }
                for x in self.parts
            ],
            "service": service_summary,
        }
        manifest = {
            "schema_version": "1.0.0",
            "closed_at_utc": datetime.now(timezone.utc).isoformat(),
            **stable,
            "session_sha256": sha256(self._canonical_json(stable).encode()).hexdigest(),
        }
        manifest_path = self.session_dir / "live_manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
        )
        manifest["manifest_path"] = str(manifest_path)
        return manifest


# ---- W2b (owner 17 Nov; audit A2 2.1-2.3, Q3): incident capture ------------------------------------------------------------------------------------------------------------------
# The recorder writes the whole session. An INCIDENT is a short window of it, cut on a trigger and kept as its own small recording: a normal `part-000001` directory (the same files, the same rows) that
# `iter_recorded_events` and the session replay open with no change, plus `incident_manifest.json` (rule, symbol, window, frame counts, hashes, completeness).
#   Ring: one MARK every `mark_seconds` (5 s): the size of every recorder file at that moment and a copy of each venue's real book. Nothing is buffered in memory per frame; the rows are already on disk.
#   Trigger: `trigger(rule, ts)` from the trigger table (INCIDENT_RULES). The window runs from the newest mark at least `pre_seconds` (90 s) before the trigger to `post_seconds` (5 s) after it.
#   Cut: the byte ranges between the two marks are copied (in a worker thread: the event loop is never blocked by the copy), each venue's book at the window start is written as the first rows,
#        labelled SEEDED_AT_WINDOW_START (a COPY of the real book at that mark, never built), so the window's deltas chain onto it.
#   Never silent: a window shorter than asked, a gap between marks (a stalled loop), disk pressure, a write error or a recorder error make the capture INCOMPLETE with the reason; a trigger that is
#        suppressed (cooldown, the capture limit, a disabled rule) is counted.
# OFF unless `LiveFeedSettings.incident_capture` is given (a profile block from the version after v1_11). It records; it changes no decision, no order and no file of the session recording.
INCIDENT_SCHEMA = "1.0.0"
SEED_LABEL = "SEEDED_AT_WINDOW_START"
INCIDENT_PART_STREAMS = ("wire", "raw", "canonical", "trades", "derivatives", "trace", "quarantine")
INCIDENT_INCOMPLETE = ("PRE_WINDOW_SHORT", "POST_WINDOW_SHORT", "MARK_GAP", "DISK_PRESSURE", "WRITE_ERROR", "RECORDER_ERROR", "SOURCE_MISSING")
# The trigger table. `ledger`: a ledger event of that type (and, with `where`, those field values) raises the rule; `service`: raised by the feed service itself; `source: NOT_BUILT` rows are named so the
# table is complete, and nothing raises them yet. Every rule can be switched off in the profile block (`rules: {name: false}`).
INCIDENT_RULES: dict[str, dict[str, Any]] = {
    "feed_unsafe": {"ledger": [{"event_type": "FEED_HEALTH_STATE", "where": {"state": "UNSAFE"}}], "service": ["BOOK_STREAM_SILENCE"]},
    "book_invalid": {"service": ["BOOK_STATE:GAP_DETECTED", "BOOK_STATE:INVALID_DATA", "BOOK_STATE:PRICE_ANOMALY", "BOOK_STATE:CHECKSUM_FAILED"]},
    "breaker_trip": {"ledger": [{"event_type": "BREAKER_TRIP"}]},
    "kill_switch": {"ledger": [{"event_type": "KILL_SWITCH_STATE_TRANSITION", "where": {"state": "ACTIVE"}}]},
    "hedge_unfilled": {"ledger": [{"event_type": "HEDGE_ALARM"}, {"event_type": "UNWIND_EXHAUSTED_ALARM"}, {"event_type": "HEDGE_LOT_RESIDUAL_ALARM"}]},
    "unwind_no_venue": {"ledger": [{"event_type": "UNWIND_NO_VENUE_ALARM"}]},          # P10 fix 8 (owner 3 Dec): OFF unless incident_capture.rules names it (INCIDENT_RULES_DEFAULT_OFF)
    "ghost_hedge": {"ledger": [{"event_type": "HEDGE_LATE_FILL"}, {"event_type": "LATE_REPORT_FOR_CLOSED_PLAN"}]},
    "unknown_order_state": {"ledger": [{"event_type": "NEW_RISK_HELD_HEDGE_UNKNOWN"}, {"event_type": "HEDGE_CHAINS_ESCALATED"}, {"event_type": "AMEND_TIMEOUT"}]},
    "reconciliation_mismatch": {"ledger": [{"event_type": "RECONCILIATION_DISAGREEMENT"}]},
    "limit_stop": {"ledger": [{"event_type": "LIMIT_STATE", "where": {"state": "ACTIVE"}}]},
    "manual": {"service": ["MANUAL"]},
    "markout_worse_than": {"source": "NOT_BUILT (W7: needs the markout trigger)"},
    "venue_dislocation": {"source": "NOT_BUILT (W6: needs the dislocation episode record)"},
}
INCIDENT_RULES_DEFAULT_OFF = frozenset({"unwind_no_venue"})
INCIDENT_DEFAULTS: dict[str, Any] = {"pre_seconds": 90.0, "post_seconds": 5.0, "mark_seconds": 5.0, "cooldown_seconds": 30.0, "max_captures": 50, "min_free_bytes": 1 << 30, "background": True,
                                     "risk_state": False}      # user 7 Dec: true = each mark and each trigger also keep the session's risk state (IncidentCapture.risk_state), written to the manifest


def incident_policy(block: dict | None) -> dict | None:
    """The `incident_capture` block, validated and filled with the defaults; None when the block is absent or `enabled` is false (nothing is built)."""
    if not block or not block.get("enabled", True):
        return None
    unknown = sorted(set(block) - set(INCIDENT_DEFAULTS) - {"enabled", "rules"})
    if unknown:
        raise ValueError(f"incident_capture: unknown key(s) {unknown}")
    rules = dict(block.get("rules") or {})
    bad = sorted(set(rules) - set(INCIDENT_RULES))
    if bad:
        raise ValueError(f"incident_capture.rules: unknown rule(s) {bad}")
    out = {k: type(v)(block.get(k, v)) for k, v in INCIDENT_DEFAULTS.items()}
    if out["pre_seconds"] <= 0 or out["post_seconds"] < 0 or out["mark_seconds"] <= 0 or out["mark_seconds"] > out["pre_seconds"]:
        raise ValueError("incident_capture: pre_seconds and mark_seconds must be positive, mark_seconds at most pre_seconds, post_seconds not negative")
    out["rules"] = {name: bool(rules.get(name, name not in INCIDENT_RULES_DEFAULT_OFF)) and "source" not in spec for name, spec in INCIDENT_RULES.items()}
    return out


def book_copy(book: OrderBook, ts_ns: int) -> tuple | None:
    """The cheap part of a seed, taken on the event loop at each mark: the book's levels, sequence and state COPIED as they stand. None when the book has no usable state (syncing, a gap, an empty
    side): a window is never given a book that did not exist."""
    if book.sequence is None or not book.bids or not book.asks or book.state not in (BookState.VALID, BookState.STALE):
        return None
    return (book.venue, book.instrument_id, int(book.sequence), dict(book.bids), dict(book.asks), book.state, ts_ns)


def seed_row(copy: tuple | None) -> dict[str, Any] | None:
    """A book copy as one BOOK_SNAPSHOT row labelled SEEDED_AT_WINDOW_START (sorting, text and the book hash: done at the cut, off the event loop)."""
    if copy is None:
        return None
    venue, instrument_id, sequence, bids, asks, state, ts_ns = copy
    shadow = OrderBook(venue, instrument_id)
    shadow.bids, shadow.asks, shadow.sequence, shadow.state = bids, asks, sequence, state
    return {"event_id": f"seed-{venue}-{sequence}-{ts_ns}", "event_type": "BOOK_SNAPSHOT", "venue": venue, "instrument_id": instrument_id,
            "exchange_ts_ns": ts_ns, "source_ts_ns": ts_ns, "receive_ts_ns": ts_ns, "sequence": sequence, "sequence_start": sequence,
            "adapter_version": "incident-seed-v1", "quality_flags": [SEED_LABEL],
            "bids": [{"price": str(p), "quantity": str(q)} for p, q in sorted(bids.items(), reverse=True)],
            "asks": [{"price": str(p), "quantity": str(q)} for p, q in sorted(asks.items())],
            "native": {"seed": SEED_LABEL, "book_sequence": sequence, "book_state": state.value, "snapshot_hash": shadow.snapshot_hash()}}


def book_seed_row(book: OrderBook, ts_ns: int) -> dict[str, Any] | None:
    """The book as it stands, as one labelled seed row (a COPY of the real levels and the real sequence), or None when it has no usable state."""
    return seed_row(book_copy(book, ts_ns))


def _bridge_seed(seed: dict[str, Any], canonical_lines: list[bytes]) -> dict[str, Any]:
    """Binance USD-M deltas chain by `pu` (the previous delta's last id), and their first id is not last + 1. A seed taken at sequence S is followed by a delta with pu == S: the seed's sequence is then
    written as that delta's first id minus one, so the ordinary snapshot rule accepts it (the true sequence stays in native.book_sequence). A delta that does NOT follow the seed is left alone: the gap is real."""
    for line in canonical_lines:
        if seed["venue"].encode() not in line:
            continue
        row = json.loads(line)
        if row.get("venue") != seed["venue"]:
            continue
        native = row.get("native") if isinstance(row.get("native"), dict) else {}
        if row.get("event_type") == "BOOK_DELTA" and native.get("pu") is not None and int(native["pu"]) == seed["native"]["book_sequence"] and int(row["sequence_start"]) > seed["sequence"] + 1:
            seed = {**seed, "sequence": int(row["sequence_start"]) - 1, "sequence_start": int(row["sequence_start"]) - 1, "native": {**seed["native"], "sequence_bridged_to": int(row["sequence_start"]) - 1}}
        break
    return seed


def write_incident(out_dir: Path, *, incident_id: str, rule: str, triggers: list[dict], instrument_id: str, venues: tuple[str, ...], window: dict[str, Any], lines: dict[str, list[bytes]],
                   seeds: dict[str, dict | None], flags: list[str], source: dict[str, Any], extra: dict[str, list[bytes]] | None = None, seed_source: str = "copied from the live book at the window's first mark",
                   risk_state: dict[str, Any] | None = None) -> dict[str, Any]:
    """Write one incident: `out_dir/part-000001/` in the recorder's own layout (the window's rows, with each venue's seed snapshot first in canonical.jsonl and trace.jsonl), the paper journals of the
    window under `out_dir/paper/` when given, and `incident_manifest.json`. Returns the manifest. `lines` = the window's rows per recorder stream, as they are on disk."""
    part = out_dir / "part-000001"
    part.mkdir(parents=True, exist_ok=False)
    canonical = list(lines.get("canonical", []))
    seed_rows, seed_report = [], {}
    for venue in venues:
        seed = seeds.get(venue)
        if seed is None:
            seed_report[venue] = {"status": "NO_VALID_BOOK_AT_WINDOW_START", "note": "the venue's book was not usable at the first mark; the window's own snapshot rebuilds it, if it holds one"}
            continue
        seed = _bridge_seed(seed, canonical)
        seed_rows.append(seed)
        seed_report[venue] = {"status": SEED_LABEL, "source": seed_source, "book_sequence": seed["native"]["book_sequence"], "sequence_written": seed["sequence"], "levels": [len(seed["bids"]), len(seed["asks"])],
                              "snapshot_hash": seed["native"].get("snapshot_hash"), "ts_ns": seed["receive_ts_ns"]}
    seed_canonical = [(json.dumps(row, sort_keys=True) + "\n").encode() for row in seed_rows]
    seed_trace = [(json.dumps({"canonical_event_id": row["event_id"], "disposition": "CANONICAL", "instrument_id": row["instrument_id"], "receive_ts_ns": row["receive_ts_ns"], "sequence": row["sequence"],
                               "sequence_start": row["sequence_start"], "venue": row["venue"], "seed": SEED_LABEL}, sort_keys=True, separators=(",", ":")) + "\n").encode() for row in seed_rows]
    files, counts = {}, {}
    for name in INCIDENT_PART_STREAMS:
        body = list(lines.get(name, []))
        if name not in lines and name not in ("canonical", "trades", "trace"):
            continue                                                  # a stream the session never opened (no derivatives file) is not invented
        prefix = seed_canonical if name == "canonical" else seed_trace if name == "trace" else []
        path = part / f"{name}.jsonl"
        copied = sha256()
        with path.open("wb") as handle:
            for line in prefix:
                handle.write(line)
            for line in body:
                handle.write(line)
                copied.update(line)
        digest = sha256()
        for line in prefix:
            digest.update(line)
        for line in body:
            digest.update(line)
        files[name] = {"path": str(path), "sha256": digest.hexdigest(), "bytes": path.stat().st_size, "copied_sha256": copied.hexdigest(), "copied_rows": len(body), "seed_rows": len(prefix)}
        counts[name] = len(body)
    paper = {}
    for name, body in (extra or {}).items():
        (out_dir / "paper").mkdir(exist_ok=True)
        path = out_dir / "paper" / name
        with path.open("wb") as handle:
            handle.writelines(body)
        paper[name] = {"path": str(path), "sha256": sha256(b"".join(body)).hexdigest(), "rows": len(body)}
    incomplete = [f for f in flags if f.split(":")[0] in INCIDENT_INCOMPLETE]
    first_wire = json.loads(lines["wire"][0]) if lines.get("wire") else None
    manifest = {"schema_version": INCIDENT_SCHEMA, "incident_id": incident_id, "rule": rule, "triggers": triggers, "instrument_id": instrument_id, "venues": list(venues), "window": window,
                "completeness": "INCOMPLETE" if incomplete else "COMPLETE", "incomplete_reasons": incomplete, "flags": flags, "frame_counts": counts, "files": files, "paper": paper,
                "seeds": seed_report, "source": source,
                "wire_chain": None if first_wire is None else {"note": "a window is a CUT of the session's hash chain: its first record's previous hash is not the genesis hash; each record's own hash still verifies",
                                                                "first_previous_record_hash": first_wire.get("previous_record_hash")},
                "label": "an incident window of a live recording; the seed books are constructed state (a copy of the real book): never use a window for a profit figure"}
    (part / "live_part_manifest.json").write_text(json.dumps({"part": 1, "directory": str(part), "started_ts_ns": window["start_ns"], "closed_ts_ns": window["end_ns"], "incident_id": incident_id,
                                                              "files": {n: {"path": f["path"], "sha256": f["sha256"]} for n, f in files.items()}, "seeds": seed_report,
                                                              "stage_counts": {n: {"recorded": counts[n], "on_disk": counts[n] + files[n]["seed_rows"]} for n in ("canonical", "trades") if n in counts}}, indent=2, sort_keys=True), encoding="utf-8")
    if risk_state is not None:                                 # user 7 Dec (incident_capture.risk_state): the session's risk state at the window's marks and at the trigger; absent = the manifest as before
        manifest["risk_state"] = risk_state
        (out_dir / "risk_state.json").write_text(json.dumps(risk_state, indent=2, sort_keys=True, default=json_default), encoding="utf-8")
    (out_dir / "incident_manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True, default=json_default), encoding="utf-8")
    return manifest


class IncidentCapture:
    """The live ring and the trigger handling (see the block comment above). `files()` returns the recorder's open files {stream: path}; `books()` the live books {venue: OrderBook}; `flush()` puts
    everything written so far on disk. `extra_files()` (a paper session's journals) are cut by the same marks into `paper/`."""

    def __init__(self, session_dir: Path, policy: dict[str, Any], *, instrument_id: str, venues: tuple[str, ...], files: Callable[[], dict[str, Path]], books: Callable[[], dict[str, OrderBook]],
                 flush: Callable[[], None], clock_ns: Callable[[], int] = time.time_ns, monotonic_ns: Callable[[], int] = time.monotonic_ns, session_id: str = "",
                 writes: Any = None) -> None:
        self.dir = session_dir / "incidents"
        # Under the recorder's I/O thread (`writes` is the recorder): a mark reads the sizes the files will have once the thread has caught up (`open_sizes`), not a stat, and a cut's copy
        # starts only after the thread has written past the end mark (`after_writes`). None (no I/O thread): stat and start at once, unchanged.
        self._writes = writes
        self.policy = policy
        self.instrument_id, self.venues, self.session_id = instrument_id, tuple(venues), session_id
        self._files, self._books, self._flush = files, books, flush
        self.extra_files: Callable[[], dict[str, Path]] | None = None
        self.extra_flush: Callable[[], None] | None = None
        self.risk_state: Callable[[int], dict[str, Any]] | None = None      # user 7 Dec: the session's risk state at a time (a paper session sets TradingSession.incident_risk_state); read only with policy risk_state
        self.clock_ns, self.monotonic_ns = clock_ns, monotonic_ns
        self.pre_ns, self.post_ns, self.mark_ns = (int(policy[k] * 1_000_000_000) for k in ("pre_seconds", "post_seconds", "mark_seconds"))
        self.cooldown_ns = int(policy["cooldown_seconds"] * 1_000_000_000)
        self.marks: deque[dict[str, Any]] = deque()
        self.pending: dict[str, Any] | None = None
        self.last_cut_ns: int | None = None
        self.captures: list[dict[str, Any]] = []
        self.counts: dict[str, int] = {"triggers": 0, "captures": 0, "joined_pending": 0, "suppressed_cooldown": 0, "suppressed_limit": 0, "suppressed_disabled": 0, "marks": 0, "mark_errors": 0, "unknown_rule": 0,
                                       "risk_state_errors": 0}
        self.by_rule: dict[str, int] = {}
        self._threads: list[Any] = []
        self._ledger_rules = [(name, spec) for name, rule in INCIDENT_RULES.items() for spec in rule.get("ledger", ())]
        self.max_mark_gap_ns = 0

    # ---- the ring
    def tick(self, now_ns: int) -> None:
        """Called after a book frame and on the monitor tick: take a mark when one is due, and cut the pending capture when its post window has passed."""
        if not self.marks or now_ns - self.marks[-1]["ts_ns"] >= self.mark_ns:
            self._mark(now_ns)
        if self.pending is not None and now_ns >= self.pending["cut_at_ns"]:
            self._cut(now_ns)

    def _sizes(self) -> dict[str, tuple[Path, int]]:
        if self._writes is not None:
            out = dict(self._writes.open_sizes())
        else:
            out = {name: (path, path.stat().st_size) for name, path in self._files().items() if path.exists()}
        if self.extra_files is not None:
            out.update({f"paper/{name}": (path, path.stat().st_size) for name, path in self.extra_files().items() if path.exists()})
        return out

    def _risk(self, now_ns: int) -> dict[str, Any] | None:
        """User 7 Dec (status item 15): the session's risk state for a mark or a trigger. None when incident_capture.risk_state is off or no provider is set. A provider error is recorded in the
        sample and counted; it never stops a mark or a trigger."""
        if not self.policy.get("risk_state") or self.risk_state is None:
            return None
        try:
            return self.risk_state(now_ns)
        except Exception as exc:                                      # the session's own state must never break the recording
            self.counts["risk_state_errors"] += 1
            return {"error": f"{type(exc).__name__}: {exc}"}

    def _risk_block(self, pending: dict[str, Any], start: dict | None, end: dict | None) -> dict[str, Any] | None:
        """The manifest's risk_state: the samples at the window start, at the last mark at or before the trigger, at the trigger and at the window end. None when the key is off."""
        if not self.policy.get("risk_state"):
            return None
        if self.risk_state is None:
            return {"status": "NO_PROVIDER", "label": "incident_capture.risk_state is on but no session gave a provider (a feed-only recorder)"}
        at = lambda mark: None if mark is None else {"ts_ns": mark["ts_ns"], "state": mark.get("risk")}
        return {"status": "CAPTURED", "sampled_every_s": self.mark_ns / 1e9, "at_window_start": at(start), "before_trigger": at(pending.get("before_trigger")),
                "at_trigger": {"ts_ns": pending["trigger_ns"], "state": pending.get("risk_at_trigger")}, "at_window_end": at(end),
                "label": "the session's risk state (aggregates, no order ids) at the ring's marks and at the trigger: samples, not a continuous record; a replay of the window does not read it"}

    def _mark(self, now_ns: int) -> None:
        try:
            self._flush()
            if self.extra_flush is not None:
                self.extra_flush()
            sizes = self._sizes()
        except (OSError, PersistenceFailure) as exc:
            self.counts["mark_errors"] += 1
            self.marks.append({"ts_ns": now_ns, "error": f"{type(exc).__name__}: {exc}"})
            return
        if self.marks and "error" not in self.marks[-1]:
            self.max_mark_gap_ns = max(self.max_mark_gap_ns, now_ns - self.marks[-1]["ts_ns"])
        self.marks.append({"ts_ns": now_ns, "files": sizes, "books": {venue: book_copy(book, now_ns) for venue, book in self._books().items()}})      # levels copied here; the seed rows are built at the cut
        risk = self._risk(now_ns)
        if risk is not None:
            self.marks[-1]["risk"] = risk
        self.counts["marks"] += 1
        keep_from = now_ns - self.pre_ns - 2 * self.mark_ns - (self.post_ns if self.pending is None else now_ns - self.pending["trigger_ns"] + self.post_ns)
        while len(self.marks) > 2 and self.marks[1]["ts_ns"] <= keep_from:        # keep one mark at or before the earliest window start that can still be asked for
            self.marks.popleft()

    # ---- triggers
    def on_ledger_event(self, row: dict[str, Any]) -> None:
        kind = row.get("event_type")
        for name, spec in self._ledger_rules:
            if spec["event_type"] == kind and all(str(row.get(k)) == str(v) for k, v in (spec.get("where") or {}).items()):
                self.trigger(name, int(row.get("ts_ns") or self.clock_ns()), detail=kind, source="ledger")
                return

    def trigger(self, rule: str, ts_ns: int, detail: str = "", source: str = "service") -> str | None:
        """Raise a rule. Returns the incident id the trigger belongs to, or None when it was suppressed (counted)."""
        self.counts["triggers"] += 1
        self.by_rule[rule] = self.by_rule.get(rule, 0) + 1
        if rule not in self.policy["rules"]:
            self.counts["unknown_rule"] += 1
            return None
        if not self.policy["rules"][rule]:
            self.counts["suppressed_disabled"] += 1
            return None
        row = {"rule": rule, "ts_ns": ts_ns, "detail": detail, "source": source}
        if self.pending is not None:
            self.pending["triggers"].append(row)                      # a second trigger inside an open window belongs to the same incident
            self.counts["joined_pending"] += 1
            return self.pending["incident_id"]
        if self.last_cut_ns is not None and ts_ns - self.last_cut_ns < self.cooldown_ns:
            self.counts["suppressed_cooldown"] += 1
            return None
        if self.counts["captures"] >= self.policy["max_captures"]:
            self.counts["suppressed_limit"] += 1
            return None
        self.counts["captures"] += 1
        incident_id = f"inc-{self.counts['captures']:04d}-{rule}-{ts_ns}"
        self.pending = {"incident_id": incident_id, "rule": rule, "trigger_ns": ts_ns, "cut_at_ns": ts_ns + self.post_ns, "triggers": [row]}
        risk = self._risk(ts_ns)                                       # the state when the trigger was raised (the marks give the state before and after it)
        if risk is not None:
            self.pending["risk_at_trigger"] = risk
        return incident_id

    def check_trigger_file(self, now_ns: int) -> None:
        """MANUAL: a file named TRIGGER in the incidents directory raises the `manual` rule once; it is renamed, not deleted, so the request stays on record."""
        path = self.dir / "TRIGGER"
        if path.exists():
            with suppress(OSError):
                detail = path.read_text(encoding="utf-8", errors="replace").strip()[:200]
                path.rename(self.dir / f"TRIGGER.taken-{now_ns}")
                self.trigger("manual", now_ns, detail=detail or "trigger file", source="trigger_file")

    # ---- the cut
    def _cut(self, now_ns: int, *, closing: bool = False) -> None:
        pending, self.pending = self.pending, None
        self.last_cut_ns = now_ns
        flags: list[str] = []
        if closing and now_ns < pending["cut_at_ns"]:
            flags.append(f"POST_WINDOW_SHORT:the session ended {(now_ns - pending['trigger_ns']) / 1e9:.3f} s after the trigger")
        self._mark(now_ns)                                             # the end of the window: everything written so far is on disk and measured
        end = self.marks[-1]
        good = [m for m in self.marks if "error" not in m]
        if "error" in end or not good:
            flags.append(f"RECORDER_ERROR:{end.get('error', 'no usable mark')}")
            self._record(pending, None, None, {}, {}, flags, now_ns)
            return
        wanted = pending["trigger_ns"] - self.pre_ns
        pending["before_trigger"] = next((m for m in reversed(good) if m["ts_ns"] <= pending["trigger_ns"]), None)      # read by _risk_block only
        start = next((m for m in reversed(good) if m["ts_ns"] <= wanted), None)
        if start is None:
            start = good[0]
            flags.append(f"PRE_WINDOW_SHORT:the ring starts {(pending['trigger_ns'] - start['ts_ns']) / 1e9:.3f} s before the trigger (asked {self.pre_ns / 1e9:.0f} s)")
        inside = [m for m in self.marks if start["ts_ns"] <= m["ts_ns"] <= end["ts_ns"]]
        if any("error" in m for m in inside):
            flags.append("RECORDER_ERROR:a mark inside the window failed")
        usable = [m for m in inside if "error" not in m]
        gap = max((b["ts_ns"] - a["ts_ns"] for a, b in zip(usable, usable[1:])), default=0)
        if gap > 2 * self.mark_ns + self.post_ns:
            flags.append(f"MARK_GAP:{gap / 1e9:.3f} s between two marks inside the window (a stalled loop or an overload; the rows are still whole)")
        ranges: dict[str, list[tuple[Path, int, int | None]]] = {}
        for name in sorted({n for m in usable for n in m["files"]}):
            segments: list[tuple[Path, int, int | None]] = []
            current: tuple[Path, int] | None = start["files"].get(name)
            for m in usable[1:]:
                seen = m["files"].get(name)
                if seen is None:
                    continue
                if current is None:
                    current = (seen[0], 0)                             # a file that first appears inside the window (derivatives, a new part)
                elif seen[0] != current[0]:
                    segments.append((current[0], current[1], None))    # the part was rotated inside the window: the old file to its end, the new one from its start
                    current = (seen[0], 0)
            if current is not None:
                segments.append((current[0], current[1], end["files"][name][1] if name in end["files"] and end["files"][name][0] == current[0] else None))
            ranges[name] = segments
        try:
            import shutil
            free = shutil.disk_usage(self.dir.parent).free
        except OSError:
            free = None
        if free is not None and free < self.policy["min_free_bytes"]:
            flags.append(f"DISK_PRESSURE:{free} bytes free, below {self.policy['min_free_bytes']}; the window was not copied")
            self._record(pending, start, end, {}, {}, flags, now_ns)
            return
        job = (pending, start, end, ranges, flags, now_ns)
        if self.policy["background"]:
            import threading
            thread = threading.Thread(target=self._copy, args=job, name=f"incident-{pending['incident_id']}", daemon=True)
            self._threads.append(thread)
            if self._writes is not None:
                self._writes.after_writes(thread.start)
            else:
                thread.start()
        else:
            if self._writes is not None and not self._writes.wait_for_writes():
                flags.append("WRITE_ERROR:the recorder's I/O thread did not reach the end of the window")
            self._copy(*job)

    def _copy(self, pending, start, end, ranges, flags, now_ns) -> None:
        started = time.monotonic_ns()
        lines: dict[str, list[bytes]] = {}
        extra: dict[str, list[bytes]] = {}
        try:
            for name, segments in ranges.items():
                body: list[bytes] = []
                for path, begin, stop in segments:
                    if not path.exists():
                        flags.append(f"SOURCE_MISSING:{path.name}")
                        continue
                    with path.open("rb") as handle:
                        handle.seek(begin)
                        body.extend((handle.read() if stop is None else handle.read(stop - begin)).splitlines(keepends=True))
                (extra if name.startswith("paper/") else lines)[name.split("/", 1)[-1] if name.startswith("paper/") else name] = body
            self._record(pending, start, end, lines, extra, flags, now_ns, ranges=ranges, copy_ns=time.monotonic_ns() - started)
        except OSError as exc:
            flags.append(f"WRITE_ERROR:{type(exc).__name__}: {exc}")
            with suppress(OSError):
                self._record(pending, start, end, {}, {}, flags, now_ns)

    def _record(self, pending, start, end, lines, extra, flags, now_ns, *, ranges=None, copy_ns: int | None = None) -> None:
        out = self.dir / pending["incident_id"]
        window = {"start_ns": None if start is None else start["ts_ns"], "trigger_ns": pending["trigger_ns"], "end_ns": None if end is None else end["ts_ns"],
                  "pre_seconds": None if start is None else (pending["trigger_ns"] - start["ts_ns"]) / 1e9, "post_seconds": None if end is None else (end["ts_ns"] - pending["trigger_ns"]) / 1e9,
                  "requested_pre_seconds": self.pre_ns / 1e9, "requested_post_seconds": self.post_ns / 1e9, "mark_seconds": self.mark_ns / 1e9}
        risk = self._risk_block(pending, start, end)
        source = {"session_id": self.session_id, "cut_at_ns": now_ns, "copy_ms": None if copy_ns is None else copy_ns / 1e6,
                  "ranges": {name: [{"file": f"{path.parent.name}/{path.name}", "from": begin, "to": stop} for path, begin, stop in segments] for name, segments in (ranges or {}).items()}}
        if not lines:
            out.mkdir(parents=True, exist_ok=True)
            manifest = {"schema_version": INCIDENT_SCHEMA, "incident_id": pending["incident_id"], "rule": pending["rule"], "triggers": pending["triggers"], "instrument_id": self.instrument_id,
                        "venues": list(self.venues), "window": window, "completeness": "INCOMPLETE", "incomplete_reasons": [f for f in flags if f.split(":")[0] in INCIDENT_INCOMPLETE], "flags": flags,
                        "frame_counts": {}, "files": {}, "paper": {}, "seeds": {}, "source": source, "label": "no window was copied: see incomplete_reasons",
                        **({"risk_state": risk} if risk is not None else {})}
            (out / "incident_manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True, default=json_default), encoding="utf-8")
        else:
            manifest = write_incident(out, incident_id=pending["incident_id"], rule=pending["rule"], triggers=pending["triggers"], instrument_id=self.instrument_id, venues=self.venues, window=window,
                                      lines=lines, seeds={venue: seed_row(copy) for venue, copy in start["books"].items()}, flags=flags, source=source, extra=extra, risk_state=risk)
        self.captures.append({"incident_id": manifest["incident_id"], "rule": manifest["rule"], "completeness": manifest["completeness"], "incomplete_reasons": manifest["incomplete_reasons"],
                              "window": manifest["window"], "frame_counts": manifest["frame_counts"], "triggers": len(manifest["triggers"]), "directory": str(out)})

    def wait(self, timeout: float = 30.0) -> None:
        """Join the copy threads (tests, and the session's close)."""
        if self._writes is not None:
            self._writes.wait_for_writes(timeout)              # every copy thread handed to the I/O thread has been started
        for thread in self._threads:
            if thread.ident is not None:
                thread.join(timeout)
        self._threads = [t for t in self._threads if t.is_alive()]

    def close(self, now_ns: int) -> None:
        """The session is ending: a pending capture is cut now (flagged when its post window is short), and every copy is finished before the recorder is sealed."""
        if self.pending is not None:
            self._cut(now_ns, closing=True)
        self.wait()

    def report(self) -> dict[str, Any]:
        return {"policy": {k: v for k, v in self.policy.items()}, "rules": {name: {"enabled": self.policy["rules"].get(name, False), **({"source": spec["source"]} if "source" in spec else {})} for name, spec in INCIDENT_RULES.items()},
                "counts": dict(self.counts), "triggers_by_rule": dict(self.by_rule), "captures": list(self.captures), "marks_in_ring": len(self.marks), "max_mark_gap_s": self.max_mark_gap_ns / 1e9,
                "pending": None if self.pending is None else self.pending["incident_id"]}


_RECEIVE_TS = None


def _line_receive_ts(line: bytes) -> int | None:
    """The row's receive_ts_ns read from the line's text (every recorder row has one); None when it has none."""
    global _RECEIVE_TS
    if _RECEIVE_TS is None:
        import re
        _RECEIVE_TS = re.compile(rb'"receive_ts_ns": ?(\d+)')
    found = _RECEIVE_TS.search(line)
    return int(found.group(1)) if found else None


def _open_recorded(path: Path):
    """A recorder file for reading as bytes: `name.jsonl`, or `name.jsonl.gz` when the plain file is not there. None when neither exists."""
    import gzip
    if path.exists():
        return path.open("rb")
    packed = path.with_name(path.name + ".gz")
    return gzip.open(packed, "rb") if packed.exists() else None


def cut_recording_window(session_dir: Path, out_dir: Path, trigger_ns: int, *, pre_seconds: float = 90.0, post_seconds: float = 5.0, rule: str = "manual", detail: str = "",
                         instrument_id: str = "", venues: tuple[str, ...] = ()) -> dict[str, Any]:
    """The OFFLINE cut (W2b, Q3 dry run): the same incident layout from a recording that already exists (plain or gzip parts), read-only on it. The window is every row whose receive time lies in
    [trigger - pre_seconds, trigger + post_seconds]. Each venue's seed is the book REBUILT by applying the recording's own canonical events up to the window start (the stored events rebuild the live
    book: session_audit.orderbook_replay checks exactly that), labelled SEEDED_AT_WINDOW_START with that source. A window that reaches before the recording's first row or after its last is flagged."""
    session_dir, out_dir = Path(session_dir), Path(out_dir)
    start_ns, end_ns = trigger_ns - int(pre_seconds * 1_000_000_000), trigger_ns + int(post_seconds * 1_000_000_000)
    parts = sorted(p for p in session_dir.glob("part-*") if p.is_dir())
    if not parts:
        raise FileNotFoundError(f"no part-* directory in {session_dir}")
    lines: dict[str, list[bytes]] = {}
    books: dict[str, OrderBook] = {}
    first_ts = last_ts = None
    used_parts = []
    for part in parts:
        took = False
        part_first = part_last = None
        for name in ("trace",) + tuple(n for n in INCIDENT_PART_STREAMS if n != "trace"):       # the trace first: it gives the part's time range, so a part outside the window is not read further
            if name != "trace" and part_first is not None and (part_first > end_ns or (part_last < start_ns and name != "canonical")):
                continue
            handle = _open_recorded(part / f"{name}.jsonl")
            if handle is None:
                continue
            with handle:
                for line in handle:
                    ts = _line_receive_ts(line)
                    if ts is None:
                        continue
                    if name == "trace":
                        part_first = ts if part_first is None else min(part_first, ts)
                        part_last = ts if part_last is None else max(part_last, ts)
                    if ts < start_ns:
                        if name == "canonical":                    # before the window: the events that build the book the window starts from
                            event = MarketEvent.from_dict(json.loads(line))
                            book = books.get(event.venue)
                            if book is None:
                                book = books[event.venue] = OrderBook(event.venue, event.instrument_id, max_mid_jump_bps=None, max_spread_bps=None)
                            book.apply(event)
                        continue
                    if ts > end_ns:
                        if name != "trace":
                            break                                  # rows are in arrival order: nothing later in this file is inside the window
                        continue
                    lines.setdefault(name, []).append(line if line.endswith(b"\n") else line + b"\n")
                    took = True
        if part_first is not None:
            first_ts = part_first if first_ts is None else min(first_ts, part_first)
            last_ts = part_last if last_ts is None else max(last_ts, part_last)
        if took:
            used_parts.append(part.name)
        if part_first is not None and part_first > end_ns:
            break
    flags: list[str] = []
    if first_ts is None or first_ts > start_ns:
        flags.append(f"PRE_WINDOW_SHORT:the recording starts {'after the window start' if first_ts is not None else 'with no rows'}")
    if last_ts is None or last_ts < end_ns:
        flags.append("POST_WINDOW_SHORT:the recording ends before the window end")
    if not lines.get("canonical") and not lines.get("trades"):
        flags.append("SOURCE_MISSING:no book or trade row in the window")
    venues = tuple(venues) or tuple(sorted(books) or sorted({json.loads(l).get("venue") for l in lines.get("canonical", [])[:2000]}))
    if not instrument_id:
        instrument_id = next((b.instrument_id for b in books.values()), "")
    seeds = {venue: (book_seed_row(books[venue], start_ns) if venue in books else None) for venue in venues}
    window = {"start_ns": start_ns, "trigger_ns": trigger_ns, "end_ns": end_ns, "pre_seconds": pre_seconds, "post_seconds": post_seconds, "requested_pre_seconds": pre_seconds, "requested_post_seconds": post_seconds}
    incident_id = f"cut-{rule}-{trigger_ns}"
    return write_incident(out_dir, incident_id=incident_id, rule=rule, triggers=[{"rule": rule, "ts_ns": trigger_ns, "detail": detail, "source": "offline_cut"}], instrument_id=instrument_id, venues=venues,
                          window=window, lines=lines, seeds=seeds, flags=flags, source={"session_dir": str(session_dir), "parts": used_parts, "mode": "OFFLINE_CUT of an existing recording (read-only)"},
                          seed_source="rebuilt from the recording's own canonical events up to the window start")


async def public_http_get(url: str, timeout_seconds: float) -> tuple[str | bytes, int]:
    def fetch() -> tuple[bytes, int]:
        from .testnet import verified_ssl_context

        request = Request(url, headers={"User-Agent": "crypto-stat-arb-platform/0.1"})
        with urlopen(request, timeout=timeout_seconds, context=verified_ssl_context()) as response:
            body = response.read()
        return body, time.time_ns()

    body, receive_ts_ns = await asyncio.to_thread(fetch)
    return body, receive_ts_ns


def public_websocket_connector(
    venue: str, url: str
) -> AbstractAsyncContextManager[WebSocketLike]:
    del venue
    try:
        from websockets.asyncio.client import connect
    except ImportError:
        from websockets import connect  # type: ignore[no-redef]
    from .testnet import verified_ssl_context

    tls = {"ssl": verified_ssl_context()} if url.startswith("wss://") else {}
    return connect(
        url,
        **tls,
        ping_interval=20,
        ping_timeout=20,
        # Short on purpose: during shutdown we do not need a clean close
        # handshake to complete, only to stop waiting for one quickly. A
        # long close_timeout was one contributor to cycles taking far
        # longer than --max-runtime-seconds to actually exit under
        # sustained reconnect/DNS-outage conditions.
        close_timeout=2,
        max_queue=4096,
        open_timeout=10,
        # Race every resolved address (RFC 8305) instead of trying them one by
        # one: on hosts without an IPv6 route, or when some CDN edges
        # black-hole, sequential attempts burn the whole open timeout.
        happy_eyeballs_delay=0.25,
        interleave=1,
    )


class LiveOrderBookService:
    """Continuously capture and reconstruct one configured instrument per venue."""
    monitor_state_provider = None        # P10 fix 4 (owner 3 Dec): a callable returning the session's state for the 1 s monitor; None (default) = the monitor as before

    def __init__(
        self,
        config_path: Path,
        output_dir: Path,
        session_id: str,
        settings: LiveFeedSettings | None = None,
        *,
        websocket_connector: WebSocketConnector = public_websocket_connector,
        http_getter: HttpGetter = public_http_get,
        clock_ns: Callable[[], int] = time.time_ns,
        monotonic_ns: Callable[[], int] = time.monotonic_ns,
        cancel_callback: CancelCallback | None = None,
        venue_control_callback: VenueControlCallback | None = None,
        publisher: MarketDataPublisher | None = None,
        event_listener: Callable[[MarketEvent, OrderBook, BookState, bool], None] | None = None,
        trade_listener: Callable[[TradeTick], None] | None = None,
        derivative_listener: Callable[[Any], None] | None = None,
        pre_event_listener: Callable[[MarketEvent], None] | None = None,
        server_time_connection_factory: Callable[[str, float], Any] | None = None,
        min_valid_books: int | None = None,
    ) -> None:
        self.pre_event_listener = pre_event_listener
        self._min_valid_books = min_valid_books              # owner 6 Dec (EMS order step 1): the session's book_gate_rule valid_pair on this gate (2); None = every venue must be valid, as before
        self.server_time_connection_factory = server_time_connection_factory      # tests pass a fake; None = a real HTTPS connection (only used with okx_clock_probe_seconds)
        self.config, _ = load_config(config_path)
        self.event_listener = event_listener
        self.trade_listener = trade_listener
        self.derivative_listener = derivative_listener
        self.bybit_ticker_merger = BybitTickerMerger()
        self.settings = settings or LiveFeedSettings()
        self.settings.validate()
        configured = set(self.config.venues)
        # K1: OKX is market data only (K3 trading off), so it is never one of the strategy's trading venues; it needs only its instrument row (checked when its symbol is read below).
        if not (set(self.settings.venues) - {"OKX"}).issubset(configured):
            raise ValueError(
                f"requested venues must be configured; configured={sorted(configured)}"
            )
        self.websocket_connector = websocket_connector
        self.http_getter = http_getter
        self.clock_ns = clock_ns
        # Freshness runs on a monotonic clock; clock_ns (wall) stamps records.
        self.monotonic_ns = monotonic_ns
        self._last_book_mono_ns: dict[str, int | None] = {}
        # Last frame of any kind on each venue's BOOK connection (monotonic). Together with the last applied update it is the book stream's liveness; trade frames never touch it.
        self._last_book_frame_mono_ns: dict[str, int | None] = {}
        self.private_first = False                          # 12 Dec C4a (session.private_first, OFF): the paper session sets it; see _private_turn
        self._market_turn = asyncio.Lock()
        self._book_url: dict[str, tuple[str, str | None]] = {}
        self._frame_in_hand: str | None = None
        self._deferred_listener: list[tuple] = []           # 12 Dec C4b (oms.hedge_lag_cap, OFF): events applied to the book inside a hedge, their listener call still owed; see apply_queued_book_frames
        self._deferring = False
        self.lag_cap_stats = {"calls": 0, "frames_applied": 0, "calls_with_lag_left": 0, "max_spent_ns": 0}
        self._loop_blocks: deque[int] = deque()              # 12 Dec C2: monotonic start of each loop block the readers have not caught up with (note_loop_block); empty unless the session reports its requests
        self._arrival: dict[str, _ArrivalBox] = {}           # A9 fix b: the arrival queue per book connection (only with settings.arrival_stamp)
        self._arrival_in_flight: tuple[int, int] | None = None       # (wall, monotonic) arrival stamps of the frame being processed
        self.arrival_stats: dict[str, dict[str, int]] = {}
        self._trade_arrival: dict[str, _ArrivalBox] = {}     # owner 22 Nov: the arrival queue per TRADE connection (only with settings.trade_arrival_stamp; observe-only)
        self.trade_arrival_stats: dict[str, dict[str, int]] = {}
        # Owner 22 Nov (A1 follow-up): how long the recorder's write of each canonical book event and trade takes (monotonic, per venue and stream; measurement only). last_record_write_ns is the
        # write of the book event being processed now, so the paper row of that event can give "our processing" with and without it.
        self.recorder_write_stats: dict[str, dict[str, dict[str, int]]] = {}
        self.last_record_write_ns: int | None = None
        # Venue-to-host delay (backlog) and host-clock offset, for alerts and the summary.
        # Decisions are blocked by the trading session's own monitor (same policy).
        self.time_monitor = TimeIntegrityMonitor(self.config.time_policy, tuple(self.settings.venues), ring_windows=self.settings.recorder_close_worker or self.settings.recorder_io_thread)
        self._feed_delayed: dict[str, bool] = {}
        self._host_clock_state = ""
        self._pending_rest: dict[str, rest_reconcile.RestBook] = {}
        self._history: dict[str, rest_reconcile.BookHistory] = {}
        self._book_cross_seq: dict[str, int | None] = {}
        venues = tuple(self.settings.venues)
        monitors = cross_venue_monitors(venues, self.settings.cross_venue_divergence_bps, self.settings.cross_venue_stall_seconds, every_pair=self.settings.cross_venue_every_pair)
        self.cross_venue = monitors[0] if len(venues) == 2 else None                   # two venues: the one monitor, as before
        self.cross_venue_pairs = monitors if len(venues) > 2 else ()                    # step 4: three or more venues with the setting on
        self.stop_event = asyncio.Event()
        self.started_ts_ns: int | None = None
        self.stopped_ts_ns: int | None = None
        self.events_seen = 0
        self.persistence_failure = ""
        self.something_open: Callable[[], bool] | None = None         # 31 Dec (order F17), set by a paper or order session: see _recording_goes_on
        self.on_recording_lost: Callable[[str], None] | None = None
        self.recording_lost = ""
        self.save_timer: Callable[[str], Any] | None = None           # order F17d, set by the same session
        # One processing order across book and trade streams (both run on this
        # event loop), so replay can reproduce the live interleaving exactly.
        self.arrival_ordinal = 0
        self.books = {
            venue: self.config.book_sanity.new_book(venue, self.config.instrument_id)
            for venue in self.settings.venues
        }
        self.stats = {venue: VenueLiveStats() for venue in self.settings.venues}
        self._reconnect_times: dict[str, deque[int]] = {venue: deque() for venue in self.settings.venues}
        self.book_gate = BookIntegrityGate(
            self.config.max_book_age_ns,
            cancel_callback or (lambda _reason, _now_ns: 0),
            venue_control_callback=venue_control_callback,
            **({"min_valid_books": self._min_valid_books} if self._min_valid_books is not None else {}),
        )
        self.symbols = {
            venue: self.config.instruments.get(venue, self.config.instrument_id).symbol
            for venue in self.settings.venues
        }
        self.recorder = RotatingLiveRecorder(
            output_dir,
            session_id,
            rotate_seconds=self.settings.rotate_seconds,
            rotate_bytes=self.settings.rotate_bytes,
            durable=self.settings.durable,
            clock_ns=clock_ns,
            flush_every=self.settings.recorder_flush_writes,
            flush_interval_ns=int(self.settings.recorder_flush_interval_seconds * 1_000_000_000),
            close_worker=self.settings.recorder_close_worker,
            io_thread=self.settings.recorder_io_thread,
            io_soft_lag_ns=int(self.settings.recorder_io_soft_lag_ms * 1_000_000),
            io_hard_bytes=int(self.settings.recorder_io_hard_mb * (1 << 20)),
            io_hard_lag_ns=int(self.settings.recorder_io_hard_lag_seconds * 1_000_000_000),
        )
        self.recorder.keep_going = self._recording_goes_on
        if self.settings.feed_health_block:
            if self.recorder.close_worker:                                         # the percentile windows are copied on the feed path, sorted in the close worker (also under the I/O thread)
                self.recorder.health_provider = lambda: self.feed_health_snapshot(capture=True)
                self.recorder.health_finish = self.finish_feed_health
            else:
                self.recorder.health_provider = self.feed_health_snapshot
        self.incidents: IncidentCapture | None = None            # W2b: off unless the settings carry the block
        policy = incident_policy(self.settings.incident_capture)
        if policy is not None:
            self.incidents = IncidentCapture(self.recorder.session_dir, policy, instrument_id=self.config.instrument_id, venues=tuple(self.settings.venues), files=self.recorder.open_files,
                                             books=lambda: self.books, flush=self.recorder.flush_now, clock_ns=self.clock_ns, session_id=session_id,
                                             writes=self.recorder if self.recorder.io_thread else None)
            self.incidents.dir.mkdir(parents=True, exist_ok=True)
        self.structured_logs = StructuredLogStore(
            self.recorder.session_dir / "structured_logs.jsonl",
            self.recorder.session_dir / "structured_logs.sqlite",
        )
        self.ohlc_resampler = OrderBookOhlcResampler(
            self.settings.ohlc_interval_seconds
        )
        self.ohlc_writer = OhlcCsvWriter(
            self.recorder.session_dir / "ohlc_1m.csv",
            durable=self.settings.durable,
        )
        self.ohlc_artifact: dict[str, Any] | None = None
        self.ltp_resampler = LtpOhlcResampler(self.settings.ohlc_interval_seconds)
        self.ltp_writer = LtpOhlcCsvWriter(
            self.recorder.session_dir / "ltp_ohlc_1m.csv",
            durable=self.settings.durable,
        )
        self.ltp_artifact: dict[str, Any] | None = None
        self.publisher = publisher
        if self.publisher is None and self.settings.udp_enabled:
            self.publisher = UdpMulticastPublisher(UdpPublisherSettings(
                group=self.settings.udp_group,
                port=self.settings.udp_port,
                interface=self.settings.udp_interface,
                ttl=self.settings.udp_ttl,
                depth=self.settings.udp_depth,
                max_datagram_bytes=self.settings.udp_max_datagram_bytes,
            ))

    def request_stop(self) -> None:
        self.stop_event.set()

    def _connector_log(
        self, event_type: str, level: StructuredLogLevel, message: str,
        *, venue: str = "", host: str = "", ts_ns: int | None = None,
        source_event_id: str = "", raw_ref: str = "",
        payload: dict[str, Any] | None = None,
    ) -> None:
        try:
            with self.save_timer("service log") if self.save_timer is not None else nullcontext():
                self.structured_logs.append(StructuredLogStore.connector_record(
                    session_id=self.recorder.session_id,
                    ts_ns=(self.clock_ns() if ts_ns is None else ts_ns),
                    event_type=event_type, level=level, message=message,
                    venue=venue, host=host, instrument_id=self.config.instrument_id,
                    source_event_id=source_event_id, raw_ref=raw_ref, payload=payload,
                ))
        except (OSError, sqlite3.Error) as exc:
            self._write_failed(f"structured log: {type(exc).__name__}: {exc}", exc)

    def _write_failed(self, reason: str, exc: BaseException) -> None:
        """One of the service's own files (log, bars, monitor). Nothing open: PersistenceFailure, which stops the session, as before."""
        if not self._recording_goes_on(reason):
            raise PersistenceFailure(reason) from exc

    def _recording_goes_on(self, reason: str) -> bool:
        """31 Dec (order F17). The recording failed. A session that stops at once leaves a fill without its hedge and quotes at the venues, so while something is open the market data goes on, unrecorded;
        stop_when_closed() does the stop later. False (also without a session, and once the stop has begun): stop now."""
        if self.stop_event.is_set() or self.something_open is None:
            return False
        if not self.recording_lost:
            if not self.something_open():
                return False
            self.recording_lost = reason
            LOGGER.critical("recording failed with something open, going on without it until it is closed: %s", reason)
            self.recorder.give_up(reason)
            if self.on_recording_lost is not None:
                self.on_recording_lost(reason)
        return True

    def stop_when_closed(self) -> None:
        if self.recording_lost and not self.stop_event.is_set() and not self.something_open():
            self._fail_closed_on_persistence("", PersistenceFailure(self.recording_lost))

    def _recorder_thread_failed(self, message: str) -> None:
        if not self._recording_goes_on(message):
            self._fail_closed_on_persistence("", PersistenceFailure(message))

    def _fail_closed_on_persistence(self, venue: str, exc: BaseException) -> None:
        """Recording is broken: invalidate every book (gate suspends, cancels) and stop."""
        if not self.persistence_failure:
            self.persistence_failure = str(exc)
            LOGGER.critical("recording failed, stopping fail-closed: %s", exc)
            if self.on_recording_lost is not None and not self.recording_lost:
                self.recording_lost = self.persistence_failure
                self.on_recording_lost(self.persistence_failure)      # 31 Dec (order F17): the session's alarm, also when nothing is open
            for book in self.books.values():
                book.start_resync("persistence_failure")
            self.book_gate.allow(tuple(self.books.values()), self.clock_ns(), self._book_ages())
            for book in self.books.values():
                self._publish_book(book, None)
            with suppress(PersistenceFailure):
                self._connector_log("PERSISTENCE_FAILURE", StructuredLogLevel.ERROR,
                                    self.persistence_failure, venue=venue)
        self.request_stop()

    async def _fail_closed(self, task: Awaitable[None], venue: str = "", *, io_errors: bool = False) -> None:
        """Run a feed task; a recording failure anywhere in it stops the session.

        ``io_errors`` also treats a bare ``OSError`` as a recording failure, for
        tasks that only write files (no network), such as the OHLC and monitoring clocks.
        """
        try:
            await task
        except PersistenceFailure as exc:
            self._fail_closed_on_persistence(venue, exc)
        except OSError as exc:
            if not io_errors:
                raise
            self._fail_closed_on_persistence(venue, exc)

    def _binance_urls(self) -> tuple[str, str]:
        if self.settings.binance_market == "linear":
            ws_base = self.settings.binance_ws_base or "wss://fstream.binance.com/ws"
            rest_base = self.settings.binance_rest_base or "https://fapi.binance.com/fapi/v1"
        else:
            ws_base = self.settings.binance_ws_base or "wss://stream.binance.com:9443/ws"
            rest_base = self.settings.binance_rest_base or "https://api.binance.com/api/v3"
        symbol = self.symbols["BINANCE"]
        return (
            f"{ws_base.rstrip('/')}/{symbol.lower()}@depth@100ms",
            f"{rest_base.rstrip('/')}/depth?symbol={symbol}&limit=1000",
        )

    def _binance_trade_url(self) -> str:
        depth_url, _ = self._binance_urls()
        return depth_url.rsplit("@depth@100ms", 1)[0] + "@trade"

    def _bybit_url(self) -> str:
        return self.settings.bybit_ws_url or (
            "wss://stream.bybit.com/v5/public/"
            + ("linear" if self.settings.bybit_market == "linear" else "spot")
        )

    @staticmethod
    def _host(url: str) -> str:
        return url.split("//", 1)[-1].split("/", 1)[0]

    async def run(self) -> dict[str, Any]:
        self.started_ts_ns = self.clock_ns()
        if self.recorder.io_thread:                              # a dead I/O thread fails the session closed on the loop at once (quiet feed included), not at the next write
            loop = asyncio.get_running_loop()
            self.recorder.on_io_failure = lambda message: loop.call_soon_threadsafe(self._recorder_thread_failed, message)
        self._connector_log(
            "SESSION_STARTED", StructuredLogLevel.INFO,
            "live market-data session started", ts_ns=self.started_ts_ns,
            payload={"venues": list(self.settings.venues)},
        )
        tasks = [
            asyncio.create_task(
                self._fail_closed(self._venue_forever(venue), venue), name=f"live-{venue.lower()}"
            )
            for venue in self.settings.venues
        ]
        if self.settings.trade_streams_enabled:
            tasks.extend(
                asyncio.create_task(
                    self._fail_closed(self._trade_forever(venue), venue), name=f"trades-{venue.lower()}"
                )
                for venue in self.settings.venues
            )
        if self.settings.rest_reconcile_seconds is not None:
            tasks.extend(
                asyncio.create_task(
                    self._fail_closed(self._reconcile_forever(venue), venue),
                    name=f"reconcile-{venue.lower()}",
                )
                for venue in self.settings.venues
            )
        if self.settings.derivative_streams_enabled:
            tasks.extend(
                asyncio.create_task(
                    self._fail_closed(self._derivative_forever(venue), venue),
                    name=f"derivatives-{venue.lower()}",
                )
                for venue in self.settings.venues
            )
        if self.settings.okx_clock_probe_seconds is not None:
            tasks.append(asyncio.create_task(self._okx_clock_forever(), name="clock-okx"))
        tasks.append(asyncio.create_task(
            self._fail_closed(self._ohlc_clock(), io_errors=True), name="ohlc-clock"
        ))
        tasks.append(asyncio.create_task(
            self._fail_closed(self._monitoring_clock(), io_errors=True), name="pipeline-monitor"
        ))
        timer: asyncio.Task[None] | None = None
        if self.settings.max_runtime_seconds is not None:
            timer = asyncio.create_task(self._stop_after(self.settings.max_runtime_seconds))
        cancelled = False
        try:
            await self.stop_event.wait()
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            self.stop_event.set()
            for task in tasks:
                task.cancel()
            try:
                # Bounded on purpose: a task's own cancellation can be slow
                # to complete under sustained reconnect/DNS-outage
                # conditions (observed: the websockets library's connection
                # close handshake stalling well past its own close_timeout
                # while a reconnect attempt is in flight). Shutdown must not
                # wait on that indefinitely; an unfinished task here is
                # abandoned with the process exit that follows shortly
                # after, not left running.
                await asyncio.wait_for(
                    asyncio.gather(*tasks, return_exceptions=True), timeout=15,
                )
            except TimeoutError:
                unfinished = [task.get_name() for task in tasks if not task.done()]
                LOGGER.error(
                    "session shutdown: %d task(s) did not finish cancelling "
                    "within 15s and were abandoned: %s",
                    len(unfinished), unfinished,
                )
                self._connector_log(
                    "SHUTDOWN_TASK_ABANDONED", StructuredLogLevel.ERROR,
                    "one or more tasks did not finish cancelling before shutdown",
                    payload={"unfinished_tasks": unfinished},
                )
            if timer is not None:
                timer.cancel()
                with suppress(asyncio.CancelledError):
                    await timer
            self.stopped_ts_ns = self.clock_ns()
            try:
                self._connector_log(
                    "SESSION_STOPPED", StructuredLogLevel.INFO,
                    "live market-data session stopped", ts_ns=self.stopped_ts_ns,
                )
                for bar in self.ohlc_resampler.flush_partial():
                    self._emit_ohlc(bar)
                for bar in self.ltp_resampler.flush_partial():
                    self._emit_ltp_ohlc(bar)
                self.ohlc_artifact = self.ohlc_writer.close()
                self.ltp_artifact = self.ltp_writer.close()
                if self.publisher is not None:
                    self.publisher.close()
                self._write_monitoring(self.stopped_ts_ns or self.clock_ns(), final=True)
            except (OSError, PersistenceFailure) as exc:
                self._fail_closed_on_persistence("", exc)
            if cancelled:
                # run() itself was cancelled (e.g. a caller's timeout): the return below is
                # skipped, so seal here; otherwise every part file stays open, unsealed.
                self._seal_recorder()
        return self._seal_recorder()

    def _seal_recorder(self) -> dict[str, Any]:
        if self.incidents is not None:
            with suppress(OSError, PersistenceFailure):
                self.incidents.close(self.clock_ns())          # a pending window is cut and every copy finished while the part files are still open and whole
        try:
            self._check_stage_counts()
            return self.recorder.close(self._service_summary())
        except (OSError, PersistenceFailure) as exc:
            self._fail_closed_on_persistence("", exc)
            self.recorder.abort()
            # The manifest could not be written: return what is known, unsealed.
            return {"session_id": self.recorder.session_id, "manifest_path": None,
                    "persistence_failure": self.persistence_failure,
                    "service": self._service_summary()}

    async def _stop_after(self, seconds: float) -> None:
        """Stop the session at ``seconds`` past start.

        Polls a deadline in short increments (the same pattern the OHLC and
        monitoring clocks use, both of which have run reliably for hours in
        this process) rather than a single long ``asyncio.sleep``. A cycle
        that ran for hours instead of its configured 30 minutes was traced
        to exactly that single-shot timer never firing under sustained
        connection churn; short, repeated waits are the defensive fix, and
        the loop below also self-heals if one iteration is ever skipped.
        """
        deadline_ns = self.clock_ns() + int(seconds * 1_000_000_000)
        poll_seconds = min(30.0, max(1.0, seconds / 20))
        while not self.stop_event.is_set():
            remaining_s = (deadline_ns - self.clock_ns()) / 1_000_000_000
            if remaining_s <= 0:
                break
            try:
                await asyncio.wait_for(
                    self.stop_event.wait(), timeout=min(poll_seconds, remaining_s)
                )
            except TimeoutError:
                continue
        if not self.stop_event.is_set():
            self.request_stop()

    async def _ohlc_clock(self) -> None:
        while not self.stop_event.is_set():
            now_ns = self.clock_ns()
            boundary_ns = self.ohlc_resampler.next_boundary_ns(now_ns)
            delay_seconds = max(0.001, (boundary_ns - now_ns) / 1_000_000_000)
            try:
                await asyncio.wait_for(self.stop_event.wait(), timeout=delay_seconds)
            except TimeoutError:
                for bar in self.ohlc_resampler.finalize_until(self.clock_ns()):
                    self._emit_ohlc(bar)
                for bar in self.ltp_resampler.finalize_until(self.clock_ns()):
                    self._emit_ltp_ohlc(bar)

    async def _monitoring_clock(self) -> None:
        while not self.stop_event.is_set():
            try:
                self._write_monitoring(self.clock_ns(), final=False)
            except OSError as exc:
                self._write_failed(f"monitor: {type(exc).__name__}: {exc}", exc)
            self._check_runtime_watchdog()
            if self.incidents is not None:              # W2b: a quiet feed still gets its marks and its pending cut, and the manual trigger file is looked for
                now = self.clock_ns()
                self.incidents.check_trigger_file(now)
                self.incidents.tick(now)
            with suppress(PersistenceFailure):
                self.recorder.flush_if_due()            # owner 17 Nov (A9 fix a): data older than the flush interval on a quiet feed; a failure here is raised again by the next write
            try:
                await asyncio.wait_for(
                    self.stop_event.wait(),
                    timeout=self.settings.monitor_interval_seconds,
                )
            except TimeoutError:
                pass

    def _check_runtime_watchdog(self) -> None:
        """Independent backstop for ``_stop_after``.

        Runs on the monitoring clock's own timer (a separate task, polling
        every ``monitor_interval_seconds``) so a failure specific to the
        shutdown timer's task does not leave the session unbounded.
        """
        if (
            self.settings.max_runtime_seconds is None
            or self.started_ts_ns is None
            or self.stop_event.is_set()
        ):
            return
        elapsed_s = (self.clock_ns() - self.started_ts_ns) / 1_000_000_000
        overrun_s = elapsed_s - self.settings.max_runtime_seconds
        if overrun_s > 5.0:
            self._connector_log(
                "RUNTIME_WATCHDOG_FORCED_STOP", StructuredLogLevel.ERROR,
                "max_runtime_seconds elapsed without the shutdown timer firing; "
                "the monitoring clock's watchdog is forcing the stop",
                payload={
                    "max_runtime_seconds": self.settings.max_runtime_seconds,
                    "elapsed_seconds": elapsed_s, "overrun_seconds": overrun_s,
                },
            )
            LOGGER.error(
                "runtime watchdog forced stop after %.0fs (configured %.0fs)",
                elapsed_s, self.settings.max_runtime_seconds,
            )
            self.request_stop()

    def _write_monitoring(self, now_ns: int, *, final: bool) -> dict[str, Any]:
        reconnects = sum(
            row.reconnects + row.trade_reconnects for row in self.stats.values()
        )
        stale_disconnects = sum(
            row.stale_disconnects + row.trade_stale_disconnects
            for row in self.stats.values()
        )
        total_parts = max(1, self.recorder.part_number)
        session_state = self.monitor_state_provider() if self.monitor_state_provider is not None else None
        report = PipelineMonitor(self.config.monitoring_thresholds).build(
            mode="LIVE", generated_ts_ns=now_ns, **({"strategy_execution": session_state} if session_state is not None else {}),
            correlation_id=self.recorder.session_id,
            job={
                "state": "COMPLETE" if final else "RUNNING",
                "mode": "CONTINUOUS",
            },
            data={
                "event_count": self.events_seen,
                "wire_records": self.recorder.wire_count,
                "canonical_events": self.recorder.canonical_count,
                "trade_ticks": self.recorder.trade_count,
                "latest_persisted_receive_ts_ns": (
                    self.recorder.last_persisted_receive_ts_ns
                ),
                "clock": "LOCAL_RECEIVE_TIME",
            },
            partitions={
                "total": total_parts,
                "complete": total_parts if final else len(self.recorder.parts),
                "active": 0 if final else int(self.recorder.part_number > len(self.recorder.parts)),
                "completeness": 1.0,
                "rejected": self.recorder.rejected_count,
            },
            books={
                venue: {
                    "instrument_id": book.instrument_id,
                    "state": book.state.value,
                    "age_ns": max(0, now_ns - (book.last_receive_ts_ns or now_ns)),
                    "sequence": book.sequence,
                    "gaps": book.stats.gaps,
                    "duplicates": book.stats.duplicates,
                    "out_of_order": book.stats.out_of_order,
                    "checksum_failures": book.stats.checksum_failures,
                }
                for venue, book in self.books.items()
            },
            versions={
                "canonical_schema_expected": "1.3.0",          # B5 (3 Dec): the live recorder stamps the epoch and reference-data version (book 1.3.0, trade 1.2.0)
                "canonical_schema_observed": ["1.3.0"],
                "wire_schema_version": WIRE_SCHEMA_VERSION,
                "schema_mismatches": 0,
                "instrument_master": self.config.instruments.version_snapshot(),
            },
            performance={"replay_events_per_second": 0},
            live={
                "reconnects": reconnects,
                "stale_disconnects": stale_disconnects,
                "active_reconnect_storms": sum(row.reconnect_storm_active for row in self.stats.values()),
                "persistence_lag_ns": self.recorder.max_persistence_lag_ns,
                "durable_fsync": self.settings.durable,
            },
            structured_logs=self.structured_logs.stats(),
        )
        PipelineMonitor.write(
            report,
            self.recorder.session_dir / "pipeline_monitoring.json",
            self.recorder.session_dir / "pipeline_metrics.prom",
        )
        return report

    async def _venue_forever(self, venue: str) -> None:
        stats = self.stats[venue]
        backoff = self.settings.reconnect_min_seconds
        while not self.stop_event.is_set():
            syncs_before = stats.book_syncs
            stats.connection_attempts += 1
            self._connector_log(
                "CONNECTION_ATTEMPT", StructuredLogLevel.INFO,
                "order-book connector attempt", venue=venue,
                payload={"attempt": stats.connection_attempts},
            )
            try:
                if venue == "BINANCE":
                    await self._run_binance_connection()
                elif venue == "BYBIT":
                    await self._run_bybit_connection()
                elif venue == "OKX":
                    await self._run_okx_connection()
                else:
                    raise ValueError(f"no book connector for {venue}")
                if not self.stop_event.is_set():
                    raise ConnectionError("public feed connection closed")
            except asyncio.CancelledError:
                raise
            except PersistenceFailure:
                raise
            except SubscriptionRejected as exc:
                stats.last_error = str(exc)
                LOGGER.error("%s", exc)
                self._connector_log("SUBSCRIPTION_REJECTED", StructuredLogLevel.ERROR,
                                    str(exc), venue=venue)
            except ResyncRequired as exc:
                stats.resyncs += 1
                stats.last_error = str(exc)
                LOGGER.warning("%s resynchronization required: %s", venue, exc)
                self._connector_log(
                    "RESYNC_REQUIRED", StructuredLogLevel.WARNING,
                    str(exc), venue=venue,
                )
            except Exception as exc:
                stats.last_error = f"{type(exc).__name__}: {exc}"
                LOGGER.warning("%s feed disconnected: %s", venue, stats.last_error)
                self._connector_log(
                    "CONNECTOR_ERROR", StructuredLogLevel.ERROR,
                    stats.last_error, venue=venue,
                )
            if not self.stop_event.is_set():
                self._invalidate_connection(venue)
            stats.disconnects += 1
            if self.stop_event.is_set():
                break
            stats.reconnects += 1
            self._note_reconnect(venue)
            # Progress is a valid book, not a connect: a connection whose subscription
            # was refused or whose snapshot failed must not reset the backoff
            # (each Binance attempt costs REST snapshot weight).
            if stats.book_syncs > syncs_before:
                backoff = self.settings.reconnect_min_seconds
            self._connector_log(
                "RECONNECT_SCHEDULED", StructuredLogLevel.WARNING,
                "order-book reconnect scheduled", venue=venue,
                payload={"backoff_seconds": backoff},
            )
            try:
                await asyncio.wait_for(self.stop_event.wait(), timeout=backoff)
            except TimeoutError:
                pass
            backoff = min(self.settings.reconnect_max_seconds, backoff * 2)

    def _note_reconnect(self, venue: str) -> None:
        """Raise RECONNECT_STORM once when reconnects crowd into the alarm window."""
        stats = self.stats[venue]
        now = self.monotonic_ns()
        window_ns = int(self.settings.reconnect_alarm_window_seconds * 1_000_000_000)
        times = self._reconnect_times[venue]
        times.append(now)
        while times and now - times[0] > window_ns:
            times.popleft()
        if stats.reconnect_storm_active or len(times) < self.settings.reconnect_alarm_count:
            return
        stats.reconnect_storm_active = True
        stats.reconnect_storms += 1
        message = (f"{venue} reconnected {len(times)} times in "
                   f"{self.settings.reconnect_alarm_window_seconds:g}s without a valid book: {stats.last_error}")
        LOGGER.error("RECONNECT_STORM %s", message)
        self._connector_log("RECONNECT_STORM", StructuredLogLevel.ERROR, message, venue=venue,
                            payload={"reconnects_in_window": len(times),
                                     "window_seconds": self.settings.reconnect_alarm_window_seconds,
                                     "last_error": stats.last_error})

    def _clear_reconnect_storm(self, venue: str) -> None:
        stats = self.stats[venue]
        self._reconnect_times[venue].clear()
        if stats.reconnect_storm_active:
            stats.reconnect_storm_active = False
            self._connector_log("RECONNECT_STORM_CLEARED", StructuredLogLevel.INFO,
                                f"{venue} order book valid again after a reconnect storm", venue=venue)

    async def _trade_forever(self, venue: str) -> None:
        stats = self.stats[venue]
        backoff = self.settings.reconnect_min_seconds
        while not self.stop_event.is_set():
            connections_before = stats.trade_connections
            rejected = False
            stats.trade_connection_attempts += 1
            self._connector_log(
                "TRADE_CONNECTION_ATTEMPT", StructuredLogLevel.INFO,
                "trade connector attempt", venue=venue,
                payload={"attempt": stats.trade_connection_attempts},
            )
            try:
                if venue == "BINANCE":
                    await self._run_binance_trade_connection()
                elif venue == "BYBIT":
                    await self._run_bybit_trade_connection()
                elif venue == "OKX":
                    await self._run_okx_trade_connection()
                else:
                    raise ValueError(f"no trade connector for {venue}")
                if not self.stop_event.is_set():
                    raise ConnectionError("public trade feed connection closed")
            except asyncio.CancelledError:
                raise
            except PersistenceFailure:
                raise
            except SubscriptionRejected as exc:
                rejected = True
                stats.last_error = str(exc)
                LOGGER.error("%s", exc)
                self._connector_log("SUBSCRIPTION_REJECTED", StructuredLogLevel.ERROR,
                                    str(exc), venue=venue, payload={"stream": "trades"})
            except TimeoutError:
                stats.trade_stale_disconnects += 1
                stats.last_error = "public trade feed stale"
                self._connector_log(
                    "TRADE_FEED_STALE", StructuredLogLevel.WARNING,
                    stats.last_error, venue=venue,
                )
            except Exception as exc:
                stats.last_error = f"{type(exc).__name__}: {exc}"
                LOGGER.warning("%s trade feed disconnected: %s", venue, stats.last_error)
                self._connector_log(
                    "TRADE_CONNECTOR_ERROR", StructuredLogLevel.ERROR,
                    stats.last_error, venue=venue,
                )
            stats.trade_disconnects += 1
            if self.stop_event.is_set():
                break
            stats.trade_reconnects += 1
            if stats.trade_connections > connections_before and not rejected:
                backoff = self.settings.reconnect_min_seconds
            try:
                await asyncio.wait_for(self.stop_event.wait(), timeout=backoff)
            except TimeoutError:
                pass
            backoff = min(self.settings.reconnect_max_seconds, backoff * 2)

    # -- derivatives (mark / index / funding) -------------------------------------
    def _binance_mark_price_url(self) -> str:
        if not self.settings.binance_ws_base:
            # USDⓈ-M routes markPrice only on /market (nothing arrives on /ws).
            return f"wss://fstream.binance.com/market/ws/{self.symbols['BINANCE'].lower()}@markPrice@1s"
        depth_url, _ = self._binance_urls()
        return depth_url.rsplit("@depth@100ms", 1)[0] + "@markPrice@1s"

    async def _derivative_forever(self, venue: str) -> None:
        stats = self.stats[venue]
        backoff = self.settings.reconnect_min_seconds
        while not self.stop_event.is_set():
            backoff_before = backoff
            try:
                if venue == "BINANCE":
                    url = self._binance_mark_price_url()
                    async with self.websocket_connector(venue, url) as websocket:
                        stats.derivative_connections += 1
                        self._connector_log("DERIVATIVE_CONNECTED", StructuredLogLevel.INFO,
                                            "derivatives connector established", venue=venue, host=self._host(url))
                        backoff = self.settings.reconnect_min_seconds
                        while not self.stop_event.is_set():
                            frame = await asyncio.wait_for(
                                websocket.recv(), timeout=self.settings.derivative_stale_seconds)
                            if self.private_first:
                                await self._private_turn()
                            self._process_derivative_frame(venue, url, frame, channel="markPrice")
                elif venue == "OKX":
                    url = self._okx_url()
                    merger = self._okx_derivative_merger()
                    async with self.websocket_connector(venue, url) as websocket:
                        stats.derivative_connections += 1
                        merger.reset()                                  # rebuilt from this connection's rows
                        self._connector_log("DERIVATIVE_CONNECTED", StructuredLogLevel.INFO,
                                            "derivatives connector established", venue=venue, host=self._host(url))
                        await websocket.send(self._okx_derivative_subscribe())
                        ping = asyncio.create_task(self._okx_ping(websocket))
                        backoff = self.settings.reconnect_min_seconds
                        try:
                            while not self.stop_event.is_set():
                                frame = await asyncio.wait_for(
                                    websocket.recv(), timeout=self.settings.derivative_stale_seconds)
                                if self.private_first:
                                    await self._private_turn()
                                self._process_derivative_frame(venue, url, frame, channel="okx-derivatives")
                        finally:
                            ping.cancel()
                            with suppress(asyncio.CancelledError):
                                await ping
                elif venue == "BYBIT":
                    url = self._bybit_url()
                    topic = f"tickers.{self.symbols[venue]}"
                    async with self.websocket_connector(venue, url) as websocket:
                        stats.derivative_connections += 1
                        self.bybit_ticker_merger.reset()          # deltas only after a new snapshot
                        self._connector_log("DERIVATIVE_CONNECTED", StructuredLogLevel.INFO,
                                            "derivatives connector established", venue=venue, host=self._host(url))
                        await websocket.send(json.dumps({"op": "subscribe", "args": [topic]}))
                        backoff = self.settings.reconnect_min_seconds
                        while not self.stop_event.is_set():
                            frame = await asyncio.wait_for(
                                websocket.recv(), timeout=self.settings.derivative_stale_seconds)
                            if self.private_first:
                                await self._private_turn()
                            self._process_derivative_frame(venue, url, frame, channel=topic)
                else:
                    raise ValueError(f"no derivatives connector for {venue}")
                if not self.stop_event.is_set():
                    raise ConnectionError("derivatives feed connection closed")
            except asyncio.CancelledError:
                raise
            except PersistenceFailure:
                raise
            except SubscriptionRejected as exc:
                backoff = backoff_before
                stats.last_error = str(exc)
                LOGGER.error("%s", exc)
                self._connector_log("SUBSCRIPTION_REJECTED", StructuredLogLevel.ERROR,
                                    str(exc), venue=venue, payload={"stream": "derivatives"})
            except Exception as exc:
                stats.last_error = f"{type(exc).__name__}: {exc}"
                self._connector_log("DERIVATIVE_CONNECTOR_ERROR", StructuredLogLevel.ERROR,
                                    stats.last_error, venue=venue)
            if self.stop_event.is_set():
                break
            try:
                await asyncio.wait_for(self.stop_event.wait(), timeout=backoff)
            except TimeoutError:
                pass
            backoff = min(self.settings.reconnect_max_seconds, backoff * 2)

    def _okx_derivative_merger(self) -> OkxDerivativeMerger:
        if getattr(self, "okx_derivative_merger", None) is None:
            self.okx_derivative_merger = OkxDerivativeMerger(self.symbols["OKX"])
        return self.okx_derivative_merger

    def _okx_derivative_subscribe(self) -> str:
        swap = self.symbols["OKX"]
        return json.dumps({"op": "subscribe", "args": [
            {"channel": ch, "instId": okx_index_inst_id(swap) if ch == "index-tickers" else swap} for ch in self.settings.okx_derivative_channels]})

    def _process_derivative_frame(
        self, venue: str, url: str, original_frame: str | bytes, *, channel: str,
    ) -> int:
        receive_ts_ns = self.clock_ns()
        if self._is_okx_pong(venue, original_frame):
            self.stats[venue].control_frames += 1               # OKX's text pong: liveness only (not JSON, not recorded), as on the book and trade connections
            return 0
        adapter_version = {"BINANCE": "binance-mark-price-v1", "BYBIT": "bybit-linear-ticker-v1", "OKX": "okx-swap-derivatives-v1"}[venue]
        captured = self._capture_and_parse(
            venue, url, channel, "WEBSOCKET", original_frame, receive_ts_ns, adapter_version,
            trade_stream=True,
        )
        if captured is None:
            return 0
        wire, raw, payload = captured
        if venue == "BINANCE":
            is_ticker = payload.get("e") == "markPriceUpdate"
        elif venue == "BYBIT":
            is_ticker = str(payload.get("topic", "")).startswith("tickers.")
        else:
            is_ticker = ("event" not in payload and (payload.get("arg") or {}).get("channel") in OKX_DERIVATIVE_CHANNELS
                         and isinstance(payload.get("data"), list))
        if not is_ticker:
            self.stats[venue].control_frames += 1
            self.recorder.record_control(wire, raw)
            self._check_subscription_reply(venue, payload)
            return 0
        try:
            if venue == "BINANCE":
                tickers = [normalize_binance_mark_price(payload, receive_ts_ns, self.config.instrument_id, raw.raw_ref)]
            elif venue == "BYBIT":
                tickers = [self.bybit_ticker_merger.normalize(
                    payload, receive_ts_ns, self.config.instrument_id, raw.raw_ref)]
            else:
                tickers = self._okx_derivative_merger().normalize(payload, receive_ts_ns, self.config.instrument_id, raw.raw_ref)
            for ticker in tickers:
                self._resolve(venue, ticker.symbol)
                validate_derivative_ticker(ticker)
        except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
            self.stats[venue].derivative_errors += 1
            self.recorder.record_rejection(wire, exc, raw_ref=raw.raw_ref, stage="DERIVATIVE_NORMALIZE")
            return 0
        if not tickers:                                          # OKX: an index row before any mark or funding is known (nothing to emit yet); the frame is kept as control
            self.stats[venue].control_frames += 1
            self.recorder.record_control(wire, raw)
            return 0
        for ticker in tickers:
            self.arrival_ordinal += 1
            ticker = with_arrival(ticker, self.arrival_ordinal)
            if self.derivative_listener is not None:
                self.derivative_listener(ticker)
            self.recorder.record_derivative(wire, raw, ticker)
            self.stats[venue].derivative_ticks += 1
        return len(tickers)

    async def _run_binance_trade_connection(self) -> None:
        venue = "BINANCE"
        url = self._binance_trade_url()
        async with self.websocket_connector(venue, url) as websocket:
            self.stats[venue].trade_connections += 1
            LOGGER.info("BINANCE trades connected: %s", self._host(url))
            self._connector_log(
                "TRADE_CONNECTED", StructuredLogLevel.INFO,
                "trade connector established", venue=venue, host=self._host(url),
            )
            try:
                while not self.stop_event.is_set():
                    frame, arrival = await self._next_trade_frame(venue, websocket)
                    self._process_trade_frame(venue, url, frame, channel="trade", arrival=arrival)
            finally:
                await self._stop_trade_arrival_reader(venue)

    async def _run_bybit_trade_connection(self) -> None:
        venue = "BYBIT"
        url = self._bybit_url()
        topic = f"publicTrade.{self.symbols[venue]}"
        async with self.websocket_connector(venue, url) as websocket:
            self.stats[venue].trade_connections += 1
            LOGGER.info("BYBIT trades connected: %s", self._host(url))
            self._connector_log(
                "TRADE_CONNECTED", StructuredLogLevel.INFO,
                "trade connector established", venue=venue, host=self._host(url),
            )
            await websocket.send(json.dumps({"op": "subscribe", "args": [topic]}))
            try:
                while not self.stop_event.is_set():
                    frame, arrival = await self._next_trade_frame(venue, websocket)
                    self._process_trade_frame(venue, url, frame, channel=topic, arrival=arrival)
            finally:
                await self._stop_trade_arrival_reader(venue)

    async def _run_binance_connection(self) -> None:
        venue = "BINANCE"
        ws_url, snapshot_url = self._binance_urls()
        stats = self.stats[venue]
        async with self.websocket_connector(venue, ws_url) as websocket:
            stats.connections += 1
            self._begin_connection(venue)
            LOGGER.info("BINANCE connected: %s", self._host(ws_url))
            self._connector_log(
                "CONNECTED", StructuredLogLevel.INFO,
                "order-book connector established", venue=venue,
                host=self._host(ws_url),
            )
            snapshot_task = asyncio.create_task(
                self.http_getter(snapshot_url, self.settings.http_timeout_seconds)
            )
            try:
                await self._drain_binance_until_snapshot(
                    websocket, snapshot_task, ws_url, snapshot_url
                )
                while not self.stop_event.is_set():
                    frame, arrival = await self._next_book_frame(venue, websocket)
                    state = self._process_websocket_frame(venue, ws_url, frame, arrival=arrival)
                    if state in (
                        BookState.GAP_DETECTED, BookState.CHECKSUM_FAILED,
                        BookState.INVALID_DATA,
                    ):
                        raise ResyncRequired(self.books[venue].invalid_reason)
            finally:
                await self._stop_arrival_reader(venue)
                if not snapshot_task.done():
                    snapshot_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await snapshot_task

    async def _drain_binance_until_snapshot(
        self,
        websocket: WebSocketLike,
        snapshot_task: asyncio.Task[tuple[str | bytes, int]],
        websocket_url: str,
        snapshot_url: str,
    ) -> None:
        venue = "BINANCE"
        while not snapshot_task.done():
            recv_task = asyncio.create_task(websocket.recv())
            timeout = self._remaining_fresh_seconds(venue)
            done, _ = await asyncio.wait(
                {recv_task, snapshot_task},
                timeout=timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if not done:
                recv_task.cancel()
                with suppress(asyncio.CancelledError):
                    await recv_task
                self._mark_stale(venue)
                raise ResyncRequired("market_data_stale_while_fetching_snapshot")
            if recv_task in done:
                frame = recv_task.result()
                self._process_websocket_frame(
                    venue, websocket_url, frame, channel="depth@100ms"
                )
            else:
                recv_task.cancel()
                with suppress(asyncio.CancelledError):
                    await recv_task
        original, receive_ts_ns = snapshot_task.result()
        state = self._process_binance_snapshot(snapshot_url, original, receive_ts_ns)
        if state != BookState.VALID:
            raise ResyncRequired(self.books[venue].invalid_reason)

    async def _run_bybit_connection(self) -> None:
        venue = "BYBIT"
        url = self._bybit_url()
        stats = self.stats[venue]
        topic = f"orderbook.{self.settings.bybit_depth}.{self.symbols[venue]}"
        async with self.websocket_connector(venue, url) as websocket:
            stats.connections += 1
            self._begin_connection(venue)
            LOGGER.info("BYBIT connected: %s", self._host(url))
            self._connector_log(
                "CONNECTED", StructuredLogLevel.INFO,
                "order-book connector established", venue=venue,
                host=self._host(url),
            )
            await websocket.send(json.dumps({"op": "subscribe", "args": [topic]}))
            heartbeat = (
                asyncio.create_task(self._book_heartbeat(websocket))
                if self.settings.book_heartbeat_seconds > 0 else None
            )
            try:
                while not self.stop_event.is_set():
                    frame, arrival = await self._next_book_frame(venue, websocket)
                    state = self._process_websocket_frame(venue, url, frame, channel=topic, arrival=arrival)
                    if state in (
                            BookState.GAP_DETECTED, BookState.CHECKSUM_FAILED,
                            BookState.INVALID_DATA,
                        ):
                        raise ResyncRequired(self.books[venue].invalid_reason)
            finally:
                await self._stop_arrival_reader(venue)
                if heartbeat is not None:
                    heartbeat.cancel()
                    with suppress(asyncio.CancelledError):
                        await heartbeat

    def _okx_url(self) -> str:
        demo = self.settings.okx_demo
        return check_okx_public_url(self.settings.okx_ws_url or (OKX_DEMO_PUBLIC_WS if demo else OKX_DEFAULT_PUBLIC_WS), demo=demo)

    def _okx_subscribe(self, channel: str) -> str:
        return json.dumps({"op": "subscribe", "args": [{"channel": channel, "instId": self.symbols["OKX"]}]})

    async def _okx_ping(self, websocket: WebSocketLike) -> None:
        """OKX's documented keepalive: the text 'ping' at an interval below 30 s; the venue answers with the text 'pong'."""
        while not self.stop_event.is_set():
            await asyncio.sleep(self.settings.okx_ping_seconds)
            await websocket.send("ping")

    async def _run_okx_connection(self) -> None:
        venue = "OKX"
        url = self._okx_url()
        stats = self.stats[venue]
        channel = "books"
        async with self.websocket_connector(venue, url) as websocket:
            stats.connections += 1
            self._begin_connection(venue)
            LOGGER.info("OKX connected: %s", self._host(url))
            self._connector_log(
                "CONNECTED", StructuredLogLevel.INFO,
                "order-book connector established", venue=venue,
                host=self._host(url),
            )
            await websocket.send(self._okx_subscribe(channel))
            ping = asyncio.create_task(self._okx_ping(websocket))
            try:
                while not self.stop_event.is_set():
                    frame, arrival = await self._next_book_frame(venue, websocket)
                    state = self._process_websocket_frame(venue, url, frame, channel=channel, arrival=arrival)
                    if state in (
                            BookState.GAP_DETECTED, BookState.CHECKSUM_FAILED,
                            BookState.INVALID_DATA,
                        ):
                        raise ResyncRequired(self.books[venue].invalid_reason)
            finally:
                await self._stop_arrival_reader(venue)
                ping.cancel()
                with suppress(asyncio.CancelledError):
                    await ping

    async def _run_okx_trade_connection(self) -> None:
        venue = "OKX"
        url = self._okx_url()
        async with self.websocket_connector(venue, url) as websocket:
            self.stats[venue].trade_connections += 1
            LOGGER.info("OKX trades connected: %s", self._host(url))
            self._connector_log(
                "TRADE_CONNECTED", StructuredLogLevel.INFO,
                "trade connector established", venue=venue, host=self._host(url),
            )
            await websocket.send(self._okx_subscribe("trades"))
            ping = asyncio.create_task(self._okx_ping(websocket))
            try:
                while not self.stop_event.is_set():
                    frame, arrival = await self._next_trade_frame(venue, websocket)
                    self._process_trade_frame(venue, url, frame, channel="trades", arrival=arrival)
            finally:
                await self._stop_trade_arrival_reader(venue)
                ping.cancel()
                with suppress(asyncio.CancelledError):
                    await ping

    @staticmethod
    def _is_okx_pong(venue: str, frame: str | bytes) -> bool:
        return venue == "OKX" and (frame == "pong" or frame == b"pong")

    async def _book_heartbeat(self, websocket: WebSocketLike) -> None:
        """Application ping on the Bybit book connection: its pong is a book-stream frame, so a quiet book on a live stream keeps producing liveness evidence."""
        while not self.stop_event.is_set():
            await asyncio.sleep(self.settings.book_heartbeat_seconds)
            await websocket.send(json.dumps({"op": "ping"}))

    def _observe_timing(self, event: MarketEvent) -> None:
        # W1 (audit A1 1.4 f4): this monitor used to be called with now = the event's own receive time, so its feed age was always 0 and STALE_FEED could never fire. With arrival stamping on the
        # receive time is the ARRIVAL and "now" is the arrival plus the time the frame waited for processing (monotonic), so the age is real. Without arrival stamps the old call is kept (LEGACY: age 0).
        now_ns = event.receive_ts_ns
        if self._arrival_in_flight is not None:
            now_ns = self._arrival_in_flight[0] + max(0, self.monotonic_ns() - self._arrival_in_flight[1])
        assessment = self.time_monitor.observe(event, now_ns=now_ns)
        delayed = "FEED_DELAYED" in assessment.flags
        if delayed:
            self.stats[event.venue].feed_delayed_events += 1
        if delayed != self._feed_delayed.get(event.venue, False):
            self._feed_delayed[event.venue] = delayed
            offset = self.time_monitor.clock_offset_estimate_ns or 0
            self._connector_log(
                "FEED_DELAYED" if delayed else "FEED_CAUGHT_UP",
                StructuredLogLevel.WARNING if delayed else StructuredLogLevel.INFO,
                ("venue-to-host delay above max_feed_delay_ms: decisions blocked"
                 if delayed else "venue-to-host delay back within max_feed_delay_ms"),
                venue=event.venue, ts_ns=event.receive_ts_ns, source_event_id=event.event_id,
                payload={"corrected_delay_ns": assessment.latency_ns - offset,
                         "clock_offset_estimate_ns": offset},
            )
        state = self.time_monitor.host_clock.state
        if state != self._host_clock_state:
            if self._host_clock_state or state != "UNKNOWN":
                offset = self.time_monitor.clock_offset_estimate_ns
                self._connector_log(
                    "HOST_CLOCK_OFFSET" if state == "UNSYNCED" else "HOST_CLOCK_STATE",
                    StructuredLogLevel.WARNING if state == "UNSYNCED" else StructuredLogLevel.INFO,
                    f"host clock {state}: offset estimate {None if offset is None else offset / 1e6} ms "
                    f"vs max_host_offset_ms {self.config.time_policy.max_host_offset_ns / 1e6}",
                    venue=event.venue, ts_ns=event.receive_ts_ns,
                    payload={"state": state, "clock_offset_estimate_ns": offset},
                )
            self._host_clock_state = state

    # -- REST cross-check ---------------------------------------------------------
    def _reconcile_url(self, venue: str) -> str:
        symbol = self.symbols[venue]
        if venue == "OKX":
            return f"{OKX_REST_BOOK_URL}?instId={symbol}&sz=50"
        if venue == "BINANCE":
            _, snapshot_url = self._binance_urls()
            return snapshot_url.replace("&limit=1000", "&limit=100")
        category = "linear" if self.settings.bybit_market == "linear" else "spot"
        return f"https://api.bybit.com/v5/market/orderbook?category={category}&symbol={symbol}&limit=50"

    async def _okx_clock_forever(self) -> None:
        """25 Nov (switch okx_clock_probe_seconds): OKX's clock against the host, REPORT-ONLY. Each measurement opens one connection, discards its first call, keeps the best of five probes
        and closes it (OKX may drop an idle kept connection between measurements). A failure is counted (record_venue_clock(None)) and never stops the session."""
        probe = PersistentServerTimeProbe("OKX", self.settings.okx_time_host, timeout_s=min(self.settings.http_timeout_seconds, 5.0),
                                          connection_factory=self.server_time_connection_factory, clock_ns=self.clock_ns)
        try:
            while not self.stop_event.is_set():
                try:
                    measurement = await asyncio.to_thread(probe.measure, 5)
                except Exception:
                    measurement = None
                finally:
                    probe.close()
                self.time_monitor.record_venue_clock("OKX", measurement)
                try:
                    await asyncio.wait_for(self.stop_event.wait(), timeout=self.settings.okx_clock_probe_seconds)
                    return
                except TimeoutError:
                    pass
        finally:
            probe.close()
            self.okx_clock_probe_stats = dict(probe.stats)

    async def _reconcile_forever(self, venue: str) -> None:
        while not self.stop_event.is_set():
            try:
                await asyncio.wait_for(self.stop_event.wait(), timeout=self.settings.rest_reconcile_seconds)
                return
            except TimeoutError:
                pass
            book = self.books[venue]
            if book.state != BookState.VALID or venue in self._pending_rest:
                continue
            url = self._reconcile_url(venue)
            self._start_history(venue)
            try:
                original, receive_ts_ns = await self.http_getter(url, self.settings.http_timeout_seconds)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._history.pop(venue, None)
                self.stats[venue].reconcile_fetch_errors += 1
                self._connector_log("RECONCILE_FETCH_FAILED", StructuredLogLevel.WARNING,
                                    f"{type(exc).__name__}: {exc}", venue=venue)
                continue
            self.on_reconcile_snapshot(venue, url, original, receive_ts_ns)

    def _start_history(self, venue: str) -> None:
        """Keep the book's top levels after every update until the REST book arrives."""
        book = self.books[venue]
        history = rest_reconcile.BookHistory(depth=200 if venue == "BINANCE" else 100)
        history.record(self._cross_seq_of_book(venue), book)
        self._history[venue] = history

    def _cross_seq_of_book(self, venue: str) -> int | None:
        return self._book_cross_seq.get(venue)

    def on_reconcile_snapshot(self, venue: str, url: str, original: str | bytes, receive_ts_ns: int) -> None:
        """A fetched REST book: recorded raw, then compared when the feed reaches its sequence."""
        captured = self._capture_and_parse(
            venue, url, "rest-reconcile", "HTTPS", original, receive_ts_ns,
            "binance-rest-depth-v1" if venue == "BINANCE" else "okx-rest-books-v1" if venue == "OKX" else "bybit-rest-orderbook-v1",
        )
        if captured is None:
            self.stats[venue].reconcile_fetch_errors += 1
            return
        wire, raw, payload = captured
        self.recorder.record_control(wire, raw)
        try:
            rest = rest_reconcile.parse_rest_book(venue, payload, receive_ts_ns, raw.raw_ref,
                                                  contract_value=self.settings.okx_contract_value if venue == "OKX" else None)
        except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
            self.stats[venue].reconcile_fetch_errors += 1
            self._connector_log("RECONCILE_FETCH_FAILED", StructuredLogLevel.WARNING,
                                f"unusable REST book: {exc}", venue=venue, raw_ref=raw.raw_ref)
            return
        history = self._history.get(venue)
        if history is None:
            history = rest_reconcile.BookHistory(depth=200 if venue == "BINANCE" else 100)
            history.record(self._cross_seq_of_book(venue), self.books[venue])
        before, after = history.around(rest.cross_sequence)
        if history.overflowed:
            self._history.pop(venue, None)
            self._reconcile_skip(venue, rest, "history_overflow")
        elif before is None:
            self._history.pop(venue, None)
            self._reconcile_skip(venue, rest, "snapshot_older_than_history" if history.states else "no_cross_sequence")
        elif after is not None:                       # the feed already crossed it: compare now
            self._history.pop(venue, None)
            self._finish_reconcile(venue, rest, before, after)
        else:                                         # feed not there yet: finish on the crossing delta
            self._history[venue] = history
            self._pending_rest[venue] = rest

    def _reconcile_skip(self, venue: str, rest: rest_reconcile.RestBook, reason: str) -> None:
        self.stats[venue].reconcile_skipped += 1
        self._connector_log("RECONCILE_SKIPPED", StructuredLogLevel.INFO, reason, venue=venue,
                            raw_ref=rest.raw_ref, payload={"rest_cross_sequence": rest.cross_sequence,
                                                           "book_cross_sequence": self._cross_seq_of_book(venue)})

    def _reconcile_before(self, event: MarketEvent, book: OrderBook) -> None:
        if event.event_type == EventType.BOOK_SNAPSHOT or book.state != BookState.VALID:
            # A snapshot or resync breaks continuity with any recorded history.
            if event.venue in self._history or event.venue in self._pending_rest:
                self._history.pop(event.venue, None)
                rest = self._pending_rest.pop(event.venue, None)
                if rest is not None:
                    self._reconcile_skip(event.venue, rest, "book_resynchronised")

    def _reconcile_after(self, event: MarketEvent, book: OrderBook, state: BookState) -> BookState:
        venue = event.venue
        if book.last_event_id == event.event_id:
            self._book_cross_seq[venue] = rest_reconcile.cross_sequence(event)
        history = self._history.get(venue)
        if history is None or state != BookState.VALID or book.last_event_id != event.event_id:
            return state
        history.record(self._book_cross_seq.get(venue), book)
        rest = self._pending_rest.get(venue)
        if rest is None:
            return state
        before, after = history.around(rest.cross_sequence)
        if after is None and not history.overflowed:
            return state
        self._pending_rest.pop(venue)
        self._history.pop(venue)
        if history.overflowed or before is None:
            self._reconcile_skip(venue, rest, "history_overflow" if history.overflowed else "no_cross_sequence")
            return state
        return self._finish_reconcile(venue, rest, before, after) or state

    def _finish_reconcile(self, venue, rest, before, after) -> BookState | None:
        result = rest_reconcile.reconcile(
            rest, rest_reconcile.compare(before[1], before[2], rest),
            rest_reconcile.compare(after[1], after[2], rest))
        stats = self.stats[venue]
        closer = result.before if result.before.differences <= result.after.differences else result.after
        payload = {"rest_cross_sequence": rest.cross_sequence, "before_sequence": before[0],
                   "after_sequence": after[0], "differences": result.differences,
                   "levels_compared": closer.levels_compared,
                   "differing_prices": [str(p) for p in closer.differing_prices[:10]]}
        if result.status == "OK":
            stats.reconciles_ok += 1
            self._connector_log("RECONCILE_OK", StructuredLogLevel.INFO, "REST book matches the live book",
                                venue=venue, raw_ref=rest.raw_ref, payload=payload)
            return None
        if result.status == "DEEP_DIFF":
            stats.reconcile_deep_diffs += 1
            self._connector_log("RECONCILE_DEEP_DIFF", StructuredLogLevel.WARNING,
                                f"{result.differences} level(s) differ below the touch",
                                venue=venue, raw_ref=rest.raw_ref, payload=payload)
            return None
        stats.reconcile_mismatches += 1
        self._connector_log("RECONCILE_MISMATCH", StructuredLogLevel.ERROR,
                            "best bid/ask disagree with the REST book: resync",
                            venue=venue, raw_ref=rest.raw_ref, payload=payload)
        book = self.books[venue]
        book.state = BookState.GAP_DETECTED
        book.invalid_reason = "rest_reconcile_touch_mismatch"
        return book.state

    def _observe_cross_venue(self, event: MarketEvent) -> None:
        for pair_monitor in getattr(self, "cross_venue_pairs", ()):           # step 4: each pair's monitor, logged the same way
            self._observe_one_cross_venue(pair_monitor, event)
        if self.cross_venue is not None:
            self._observe_one_cross_venue(self.cross_venue, event)

    def _observe_one_cross_venue(self, monitor, event: MarketEvent) -> None:
        delayed = [venue for venue, flag in self._feed_delayed.items() if flag]
        divergence = monitor.observe(self.books, self.monotonic_ns(), delayed)
        if divergence is None or divergence.classification == monitor.state:
            return
        previous, monitor.state = monitor.state, divergence.classification
        within = divergence.classification == "WITHIN_THRESHOLD"
        level = (StructuredLogLevel.INFO if within or divergence.classification == "MARKET_DIVERGENCE"
                 else StructuredLogLevel.WARNING)
        self._connector_log(
            "CROSS_VENUE_CONVERGED" if within else "CROSS_VENUE_DIVERGENCE", level,
            f"{previous} -> {divergence.classification}: {float(divergence.bps):.2f} bps"
            + (f" ({divergence.venue})" if divergence.venue else ""),
            venue=divergence.venue, ts_ns=event.receive_ts_ns, source_event_id=event.event_id,
            raw_ref=event.raw_ref,
            payload={"bps": str(divergence.bps), "classification": divergence.classification,
                     "threshold_bps": str(monitor.threshold_bps)},
        )

    def _book_alive_mono_ns(self, venue: str) -> int | None:
        """When the venue's book stream was last known alive: its last applied update or its last frame of any kind, whichever is later (None before the first)."""
        marks = [m for m in (self._last_book_mono_ns.get(venue), self._last_book_frame_mono_ns.get(venue)) if m is not None]
        return max(marks) if marks else None

    def _book_ages(self) -> dict[str, int | None]:
        now = self.monotonic_ns()
        return {venue: (None if (last := self._book_alive_mono_ns(venue)) is None else now - last)
                for venue in self.settings.venues}

    def _remaining_fresh_seconds(self, venue: str) -> float:
        book = self.books[venue]
        last = self._book_alive_mono_ns(venue)
        if book.state != BookState.VALID or last is None:
            return self.settings.initial_sync_timeout_seconds
        remaining_ns = self.config.max_book_age_ns - (self.monotonic_ns() - last)
        return max(0.001, remaining_ns / 1_000_000_000)

    def finish_feed_health(self, block: dict[str, Any]) -> dict[str, Any]:
        """RECORDER STALL step 2: the block a `feed_health_snapshot(capture=True)` stands for (each venue's copied latency window replaced by its p50 and p95). In the close worker."""
        venues = {}
        for venue, row in block["venues"].items():
            timing = row.get("timing")
            if timing is not None and "_latency_window_copy" in timing:
                timing = self.time_monitor.finish_report({"venues": {venue: timing}})["venues"][venue]
            venues[venue] = {**row, "timing": timing}
        return {**block, "venues": venues}

    def feed_health_snapshot(self, capture: bool = False) -> dict[str, Any]:
        """W1 (audit A1 1.8): the recorder's health block for a part manifest: per venue, what the service counted and timed since the session start (frames, canonical events, the time monitor's
        latency and delay statistics, silences, reconnects, backlog, exchange-time substitutions) and the book gate. Aggregates only; cumulative, so two consecutive parts are subtracted to get one part."""
        timing = self.time_monitor.report(capture=capture)                # capture (switch recorder_close_worker): the windows copied, percentiles left to finish_feed_health
        venues = {}
        for venue in self.settings.venues:
            st = self.stats[venue]
            venues[venue] = {
                "book_stream_frames": st.book_stream_frames, "canonical_events": st.canonical_events, "control_frames": st.control_frames, "parse_errors": st.parse_errors,
                "normalization_errors": st.normalization_errors, "validation_errors": st.validation_errors, "exchange_ts_substituted": st.exchange_ts_substituted,
                "book_stream_silences": st.book_stream_silences, "stale_disconnects": st.stale_disconnects, "reconnects": st.reconnects, "resyncs": st.resyncs, "feed_delayed_events": st.feed_delayed_events,
                "trade_ticks": st.trade_ticks, "book_state": self.books[venue].state.value, "book_gaps": self.books[venue].stats.gaps, "book_stale_transitions": self.books[venue].stats.stale_transitions,
                "timing": (timing.get("venues") or {}).get(venue), "arrival": dict(self.arrival_stats.get(venue, {})) or None,
                **({"trade_arrival": dict(self.trade_arrival_stats.get(venue, {})) or None} if self.settings.trade_arrival_stamp else {}),
                "recorder_write": self.recorder_write_report()["venues"].get(venue),
            }
        return {"label": "cumulative since the session start", "arrival_stamp": self.settings.arrival_stamp, "venues": venues,
                "host_clock": timing.get("host_clock"), "host_offset_correction": {k: v for k, v in (timing.get("host_offset_correction") or {}).items() if k != "aligner"},
                "strategy_gate": {"suspended": self.book_gate.suspended, "suspend_count": self.book_gate.suspend_count, "resume_count": self.book_gate.resume_count}}

    # ---- A9 fix b: arrival stamping --------------------------------------------------------------------------------------------------------------------------------------------------------------------
    async def _next_book_frame(self, venue: str, websocket: WebSocketLike) -> tuple[str | bytes, tuple[int, int] | None]:
        """The next book frame and its ARRIVAL stamps (wall, monotonic), or (frame, None) with arrival_stamp off (then the frame is stamped when processed, as before)."""
        if not self.settings.arrival_stamp:
            return await self._recv_fresh(venue, websocket), None
        box = self._arrival.get(venue)
        if box is None or box.task is None:
            box = self._arrival[venue] = _ArrivalBox()
            self.arrival_stats.setdefault(venue, {"frames": 0, "max_backlog_frames": 0, "max_arrival_to_processing_ns": 0, "backlog_resyncs": 0, "backlog_frames_discarded": 0})
            box.task = asyncio.create_task(self._arrival_reader(venue, websocket, box))
        while True:                                            # 13 Dec (C4): once, unless a hedge takes the frame for its own book refresh while this one waits its turn (apply_queued_book_frames)
            while not box.queue and not box.full:
                if box.error is not None:
                    raise box.error
                box.event.clear()
                await box.event.wait()
            self._refuse_backlog(venue, box)
            stats, behind = self.arrival_stats[venue], len(box.queue)
            await asyncio.sleep(0)                            # let the reader take what has arrived meanwhile before this frame is processed: the stamps of the frames behind it are then true arrival times
            if self.private_first:
                await self._private_turn()
            if box.queue:                                     # it stays in the queue until here: nobody can apply the frame behind it first
                break
        frame, wall, mono = box.queue.popleft()[:3]
        stats["frames"] += 1
        stats["max_backlog_frames"] = max(stats["max_backlog_frames"], behind)
        return frame, (wall, mono)

    def _refuse_backlog(self, venue: str, box: _ArrivalBox) -> None:
        """Part of _next_book_frame: raises ResyncRequired when the queue is too old or full."""
        stats = self.arrival_stats[venue]
        waited_ns = self.monotonic_ns() - box.queue[0][2] if box.queue else 0
        if waited_ns > self.config.max_book_age_ns or box.full:
            # The processor is more than the book age limit behind the connection. Applying a backlog frame by frame would flip the book between STALE and VALID on every frame (and log each flip): the queue is
            # discarded, the book marked stale and the connection resynchronised from a fresh snapshot, exactly as a silent stream is. Counted (backlog_resyncs, backlog_frames_discarded) and logged as FEED_BACKLOG.
            discarded = len(box.queue)
            box.queue.clear()
            stats["backlog_resyncs"] += 1
            if box.full:                                      # owner 12 Dec: the count limit, not the age
                stats["limit_resyncs"] = stats.get("limit_resyncs", 0) + 1
            stats["backlog_frames_discarded"] += discarded
            book = self.books[venue]
            self._connector_log(
                "FEED_BACKLOG", StructuredLogLevel.WARNING, ("the book's arrival queue reached its limit" if box.full else "book frames waited longer than the book age limit for processing") + ": backlog discarded, connection resynchronised", venue=venue,
                payload={"waited_ms": waited_ns / 1e6, "age_limit_ms": self.config.max_book_age_ns / 1e6, "frames_discarded": discarded, **({"frame_limit": self.settings.arrival_buffer_frames} if box.full else {})},
            )
            book.mark_stale_age(max(waited_ns, self.config.max_book_age_ns + 1) if box.full else waited_ns, self.config.max_book_age_ns)
            self.stats[venue].stale_disconnects += 1
            self.book_gate.allow(tuple(self.books.values()), self.clock_ns(), self._book_ages())
            self._publish_book(book, None)
            raise ResyncRequired("feed_backlog")

    def book_feed_lag(self, venue: str) -> dict[str, int | None]:
        """Concurrency order of 12 Dec, C1 (read only): how far this process is behind the venue's BOOK connection right now. `queued_frames` = frames taken from the connection and not applied yet;
        `lag_ns` = how long the oldest of them has waited (0 with an empty queue). A frame that arrived while the loop was blocked is stamped only when the reader runs again: for those (and before
        the reader has run) the wait is counted from the start of the block (`note_loop_block`), an UPPER bound. With arrival stamps off the lag cannot be read (None)."""
        box = self._arrival.get(venue)
        if box is None or not self.settings.arrival_stamp:
            return {"lag_ns": None, "queued_frames": None}
        since = [box.queue[0][-1]] if box.queue else []
        if self._loop_blocks:
            since.append(self._loop_blocks[0])
        return {"lag_ns": max(0, self.monotonic_ns() - min(since)) if since else 0, "queued_frames": len(box.queue)}

    async def _private_turn(self) -> None:
        """12 Dec C4a (session.private_first): one market frame at a time, and between two of them the event loop turns twice: a private message already received from the venue when the turn starts
        (socket read: one turn; its task: the next) is applied before the frame that waits here. A market frame processed meanwhile by another stream is impossible: it needs this lock."""
        async with self._market_turn:
            for _ in range(self.PRIVATE_FIRST_TURNS):
                await asyncio.sleep(0)

    PRIVATE_FIRST_TURNS = 2

    def apply_queued_book_frames(self, venue: str, budget_ns: int) -> dict[str, int]:
        """12 Dec C4b (oms.hedge_lag_cap), called from inside a hedge's dispatch: the frames of this venue's book that have arrived and wait are recorded and applied to the book now, in order, for at most
        `budget_ns` (the frame under way is finished). Book only: the session's listener (the decision step) is called for them afterwards, on the loop, before any later frame. It stops before a
        frame that would break the book (_keeps_the_book). Should one break it all the same, the rest of the queue is dropped and the connection resynchronises, as the normal path does. Returns the
        frames applied, the lag left and the time spent."""
        start = time.perf_counter_ns()
        box, applied = self._arrival.get(venue), 0
        in_hand, outer = self._frame_in_hand, self._arrival_in_flight
        if box is not None and not self._deferring and in_hand != venue:          # a frame of this venue taken up and not applied yet (a timer fired first): a later one may not pass it
            self._deferring = True
            try:
                while box.queue and time.perf_counter_ns() - start < budget_ns:
                    frame, wall, mono = box.queue[0][:3]
                    if self.monotonic_ns() - mono > self.config.max_book_age_ns or self.books[venue].state != BookState.VALID:
                        break                                                     # the normal path discards a backlog that old and resynchronises
                    if not self._keeps_the_book(venue, frame):
                        break                                                     # 13 Dec: that frame is left to the normal path: the hedge goes out on the newest good book
                    box.queue.popleft()
                    self.arrival_stats[venue]["frames"] += 1
                    state = self._process_websocket_frame(venue, self._book_url[venue][0], frame, channel=self._book_url[venue][1], arrival=(wall, mono))
                    applied += 1
                    if state in (BookState.GAP_DETECTED, BookState.CHECKSUM_FAILED, BookState.INVALID_DATA):
                        box.queue.clear()
                        box.error = ResyncRequired(self.books[venue].invalid_reason)
                        box.event.set()
                        break
            finally:
                self._deferring, self._arrival_in_flight, self._frame_in_hand = False, outer, in_hand
            if self._deferred_listener:
                asyncio.get_running_loop().call_soon(self._flush_deferred_listener)
        left = self.book_feed_lag(venue)["lag_ns"] or 0
        if in_hand == venue and outer is not None:
            left = max(left, self.monotonic_ns() - outer[1])
        spent = time.perf_counter_ns() - start
        st = self.lag_cap_stats
        st["calls"], st["frames_applied"], st["calls_with_lag_left"], st["max_spent_ns"] = st["calls"] + 1, st["frames_applied"] + applied, st["calls_with_lag_left"] + bool(left), max(st["max_spent_ns"], spent)
        return {"applied": applied, "lag_ns": left, "spent_ns": spent}

    def _keeps_the_book(self, venue: str, frame: str | bytes) -> bool:
        """13 Dec (C4b): would the book still be VALID (no gap, not crossed) after this frame? The book's own rules, run on a copy; nothing is recorded or changed. A frame that cannot be read: no."""
        try:
            payload = json.loads(frame)
            if not self._is_book_payload(venue, payload):
                return True                                       # a control message: it does not touch the book
            event = self._normalize(venue, payload, self.clock_ns(), "look_ahead")
        except (KeyError, TypeError, ValueError, ArithmeticError):              # a number that is none raises decimal.InvalidOperation, an ArithmeticError
            return self._is_okx_pong(venue, frame)
        book = self.books[venue]
        ahead = replace(book, bids=dict(book.bids), asks=dict(book.asks), pending_deltas=dict(book.pending_deltas), stats=replace(book.stats))
        return ahead.apply(event) == BookState.VALID

    def _flush_deferred_listener(self) -> None:
        """The listener calls owed by apply_queued_book_frames, in order: the decision step of each event runs on the book as it is now (the newest), never inside the hedge."""
        while self._deferred_listener:
            event, book, state, accepted, row = self._deferred_listener.pop(0)
            self.deferred_canonical_row = row
            try:
                if self.pre_event_listener is not None:
                    self.pre_event_listener(event)
                if self.event_listener is not None:
                    self.event_listener(event, book, state, accepted)
            finally:
                self.deferred_canonical_row = None

    deferred_canonical_row: int | None = None               # the recorder's row of the event being delivered late (the paper session's row list), or None

    LOOP_TURNS_TO_CATCH_UP = 3                              # socket read, reader wake-up, frames taken: after this many turns of the loop everything that arrived during a block is in the arrival queue

    def note_loop_block(self, blocked_ns: int) -> None:
        """12 Dec C2: an order request has just held the event loop for `blocked_ns`. Read only by book_feed_lag; nothing on the book path changes."""
        self._loop_blocks.append(self.monotonic_ns() - blocked_ns)
        loop = asyncio.get_running_loop()

        def turn(left: int) -> None:
            if left:
                loop.call_soon(turn, left - 1)
            elif self._loop_blocks:
                self._loop_blocks.popleft()
        loop.call_soon(turn, self.LOOP_TURNS_TO_CATCH_UP)

    async def _arrival_reader(self, venue: str, websocket: WebSocketLike, box: _ArrivalBox) -> None:
        """Takes frames from the connection as they arrive and stamps them. A frame already buffered by the connection is taken without a pause, so one turn drains everything that has arrived; the reader yields to the
        processor every 64 frames. The stale rule is the book stream's own: no frame within the book age limit since the LAST ARRIVAL (not since the last processed frame)."""
        taken = 0
        try:
            while True:
                if self.settings.arrival_buffer_frames is not None and len(box.queue) >= self.settings.arrival_buffer_frames:
                    box.full = True
                    box.event.set()
                    return                                    # the processor discards what waits and resynchronises; nothing is dropped out of the middle
                last = box.last_arrival_mono_ns
                book = self.books[venue]
                if book.state != BookState.VALID or last is None:
                    timeout = self.settings.initial_sync_timeout_seconds
                else:
                    timeout = max(0.001, (self.config.max_book_age_ns - (self.monotonic_ns() - last)) / 1_000_000_000)
                armed_state = book.state.value
                try:
                    frame = await asyncio.wait_for(websocket.recv(), timeout=timeout)
                except TimeoutError as exc:
                    self._mark_stale(venue, armed_s=timeout, armed_state=armed_state)
                    raise ResyncRequired("market_data_stale") from exc
                wall, mono = self.clock_ns(), self.monotonic_ns()
                box.last_arrival_mono_ns = mono
                box.queue.append((frame, wall, mono, self._loop_blocks[0]) if self._loop_blocks else (frame, wall, mono))      # the 4th value: it may have waited since the block began
                box.event.set()
                taken += 1
                if taken % 64 == 0:
                    await asyncio.sleep(0)
        except asyncio.CancelledError:
            raise
        except BaseException as exc:                          # a stale feed, a closed connection: handed to the processor after the frames already queued
            box.error = exc
            box.event.set()

    # ---- Owner 22 Nov (A1 follow-up): the recorder write timer and trade arrival stamps, measurement only -------------------------------------------------------------------------------------------------
    RECORD_WRITE_LIMITS_NS = (1_000_000, 10_000_000, 100_000_000)

    def _note_record_write(self, venue: str, stream: str, ns: int) -> None:
        row = self.recorder_write_stats.setdefault(venue, {}).setdefault(stream, {"writes": 0, "total_ns": 0, "max_ns": 0, "over_1ms": 0, "over_10ms": 0, "over_100ms": 0})
        row["writes"] += 1
        row["total_ns"] += ns
        row["max_ns"] = max(row["max_ns"], ns)
        for limit, key in zip(self.RECORD_WRITE_LIMITS_NS, ("over_1ms", "over_10ms", "over_100ms")):
            if ns > limit:
                row[key] += 1

    def recorder_write_report(self) -> dict[str, Any]:
        """The recorder's write time per venue and stream (book: canonical event, trade: canonical trade), cumulative. A write that triggers the bounded flush includes the flush."""
        return {"label": "monotonic time of recorder.record_event / record_trade per record; includes the bounded flush when one falls on that write",
                "venues": {venue: {stream: {**row, "mean_ns": row["total_ns"] // row["writes"] if row["writes"] else None} for stream, row in sorted(streams.items())}
                           for venue, streams in sorted(self.recorder_write_stats.items())}}

    async def _next_trade_frame(self, venue: str, websocket: WebSocketLike) -> tuple[str | bytes, tuple[int, int] | None]:
        """The next trade frame and its ARRIVAL stamps (wall, monotonic); with trade_arrival_stamp off, (frame, None) exactly as before (one recv with the trade stale timeout). A stale trade feed raises
        TimeoutError either way, so the trade connector's handling is unchanged."""
        if not self.settings.trade_arrival_stamp:
            return await asyncio.wait_for(websocket.recv(), timeout=self.settings.trade_stale_seconds), None
        box = self._trade_arrival.get(venue)
        if box is None or box.task is None:
            box = self._trade_arrival[venue] = _ArrivalBox()
            self.trade_arrival_stats.setdefault(venue, {"frames": 0, "max_backlog_frames": 0, "max_arrival_to_processing_ns": 0})
            box.task = asyncio.create_task(self._trade_arrival_reader(venue, websocket, box))
        while not box.queue:
            if box.error is not None:
                raise box.error
            box.event.clear()
            await box.event.wait()
        frame, wall, mono = box.queue.popleft()
        stats = self.trade_arrival_stats[venue]
        stats["frames"] += 1
        stats["max_backlog_frames"] = max(stats["max_backlog_frames"], len(box.queue) + 1)
        stats["max_arrival_to_processing_ns"] = max(stats["max_arrival_to_processing_ns"], self.monotonic_ns() - mono)
        await asyncio.sleep(0)                                # as for book frames: let the reader stamp what has arrived meanwhile before this frame is processed
        if self.private_first:
            await self._private_turn()
        return frame, (wall, mono)

    async def _trade_queue_full(self, venue: str, box: _ArrivalBox) -> None:
        """The trade queue is at its limit: take nothing more until half of it is processed. Nothing is dropped: what arrives meanwhile waits in the connection. Counted, and logged once per pause."""
        stats, started = self.trade_arrival_stats[venue], self.monotonic_ns()
        stats["limit_pauses"] = stats.get("limit_pauses", 0) + 1
        self._connector_log("TRADE_BACKLOG", StructuredLogLevel.WARNING, "the trade arrival queue reached its limit: frames wait in the connection, none is dropped", venue=venue,
                            payload={"frame_limit": self.settings.arrival_buffer_frames, "frames_waiting": len(box.queue)})
        while len(box.queue) > self.settings.arrival_buffer_frames // 2:
            await asyncio.sleep(0.001)
        stats["limit_paused_ns"] = stats.get("limit_paused_ns", 0) + self.monotonic_ns() - started

    async def _trade_arrival_reader(self, venue: str, websocket: WebSocketLike, box: _ArrivalBox) -> None:
        """Takes trade frames off the connection as they arrive and stamps them; the trade stream's own stale rule (trade_stale_seconds since the last frame). No book rule applies to trades."""
        taken = 0
        try:
            while True:
                if self.settings.arrival_buffer_frames is not None and len(box.queue) >= self.settings.arrival_buffer_frames:
                    await self._trade_queue_full(venue, box)
                frame = await asyncio.wait_for(websocket.recv(), timeout=self.settings.trade_stale_seconds)
                wall, mono = self.clock_ns(), self.monotonic_ns()
                box.last_arrival_mono_ns = mono
                box.queue.append((frame, wall, mono))
                box.event.set()
                taken += 1
                if taken % 64 == 0:
                    await asyncio.sleep(0)
        except asyncio.CancelledError:
            raise
        except BaseException as exc:                          # a stale feed (TimeoutError), a closed connection: handed to the processor after the frames already queued
            box.error = exc
            box.event.set()

    async def _stop_trade_arrival_reader(self, venue: str) -> None:
        box = self._trade_arrival.pop(venue, None)
        if box is not None and box.task is not None:
            box.task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await box.task

    async def _stop_arrival_reader(self, venue: str) -> None:
        box = self._arrival.pop(venue, None)
        if box is not None and box.task is not None:
            box.task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await box.task

    async def _recv_fresh(
        self, venue: str, websocket: WebSocketLike
    ) -> str | bytes:
        timeout = self._remaining_fresh_seconds(venue)
        armed_state = self.books[venue].state.value
        try:
            frame = await asyncio.wait_for(websocket.recv(), timeout=timeout)
        except TimeoutError as exc:
            self._mark_stale(venue, armed_s=timeout, armed_state=armed_state)
            raise ResyncRequired("market_data_stale") from exc
        return frame

    def _mark_stale(self, venue: str, *, armed_s: float | None = None, armed_state: str = "") -> None:
        book = self.books[venue]
        age = self._book_ages().get(venue)
        # D7d live check: the silences were detected 1.3 to 4.3 s after the stream went quiet, not at the 0.5 s limit. This record says how long the receive timeout was armed for (a book that is not VALID when
        # it is armed gets the 15 s initial-sync timeout), in which book state, and how old the stream was when it fired.
        self._connector_log(
            "BOOK_STREAM_SILENCE", StructuredLogLevel.WARNING, "book stream silent: receive timeout fired", venue=venue,
            payload={"armed_timeout_s": armed_s, "book_state_when_armed": armed_state, "book_state_at_fire": book.state.value,
                     "stream_age_ms_at_fire": None if age is None else age / 1e6, "age_limit_ms": self.config.max_book_age_ns / 1e6},
        )
        if age is not None:
            book.mark_stale_age(age, self.config.max_book_age_ns)
        self.stats[venue].book_stream_silences += 1
        self.stats[venue].stale_disconnects += 1
        if self.incidents is not None:
            self.incidents.trigger("feed_unsafe", self.clock_ns(), detail=f"BOOK_STREAM_SILENCE:{venue}")
        self.book_gate.allow(tuple(self.books.values()), self.clock_ns(), self._book_ages())
        self._publish_book(book, None)

    def _begin_connection(self, venue: str) -> None:
        self._last_book_mono_ns[venue] = None
        self._last_book_frame_mono_ns[venue] = None
        self._pending_rest.pop(venue, None)
        self._history.pop(venue, None)
        self._book_cross_seq[venue] = None
        self.books[venue].start_resync("connection_snapshot_required")
        self.book_gate.allow(tuple(self.books.values()), self.clock_ns(), self._book_ages())
        self._publish_book(self.books[venue], None)

    def _invalidate_connection(self, venue: str) -> None:
        self._last_book_mono_ns[venue] = None
        self._last_book_frame_mono_ns[venue] = None
        self._pending_rest.pop(venue, None)
        self._history.pop(venue, None)
        self._book_cross_seq[venue] = None
        self.books[venue].start_resync("connection_lost")
        self.book_gate.allow(tuple(self.books.values()), self.clock_ns(), self._book_ages())
        self._publish_book(self.books[venue], None)

    def _capture_and_parse(
        self,
        venue: str,
        source_url: str,
        channel: str,
        transport: str,
        original_frame: str | bytes,
        receive_ts_ns: int,
        adapter_version: str,
        *,
        trade_stream: bool = False,
        receive_mono_ns: int | None = None,
    ) -> tuple[WireFrame, RawFrame, dict[str, Any]] | None:
        stats = self.stats[venue]
        wire = self.recorder.capture_wire(
            venue=venue,
            channel=channel,
            host=self._host(source_url),
            transport=transport,
            receive_ts_ns=receive_ts_ns,
            original_frame=original_frame,
            **({"receive_mono_ns": receive_mono_ns} if receive_mono_ns is not None
               else {"receive_mono_ns": self._arrival_in_flight[1]} if self._arrival_in_flight is not None and not trade_stream else {}),
        )
        if trade_stream:
            stats.trade_raw_frames += 1
        else:
            stats.raw_frames += 1
        try:
            if isinstance(original_frame, bytes):
                payload = json.loads(original_frame.decode("utf-8"))
            else:
                payload = json.loads(original_frame)
            if not isinstance(payload, dict):
                raise ValueError("exchange frame must decode to a JSON object")
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            if trade_stream:
                stats.trade_parse_errors += 1
            else:
                stats.parse_errors += 1
            self.recorder.record_rejection(wire, exc, stage="PARSE")
            self._connector_log(
                "FRAME_PARSE_REJECTED", StructuredLogLevel.ERROR,
                str(exc), venue=venue, host=self._host(source_url),
                ts_ns=receive_ts_ns, payload={"wire_ref": wire.wire_ref, "channel": channel},
            )
            return None
        raw = self.recorder.append_payload(
            wire,
            payload=payload,
            vendor=venue,
            adapter_version=adapter_version,
        )
        return wire, raw, payload

    def _process_trade_frame(
        self,
        venue: str,
        url: str,
        original_frame: str | bytes,
        *,
        channel: str,
        arrival: tuple[int, int] | None = None,
    ) -> int:
        receive_ts_ns = self.clock_ns()                       # the processing stamp: what every decision and replay reads (owner 22 Nov: unchanged by trade_arrival_stamp)
        if self._is_okx_pong(venue, original_frame):
            self.stats[venue].control_frames += 1           # K1: OKX's text pong is liveness only (not JSON, not recorded)
            return 0
        adapter_version = {
            "BINANCE": "binance-trade-v1", "BYBIT": "bybit-public-trade-v1", "OKX": "okx-public-trade-v1",
        }[venue]
        captured = self._capture_and_parse(
            venue,
            url,
            channel,
            "WEBSOCKET",
            original_frame,
            receive_ts_ns,
            adapter_version,
            trade_stream=True,
            receive_mono_ns=None if arrival is None else arrival[1],
        )
        if captured is None:
            return 0
        wire, raw, payload = captured
        is_trade = (
            # USDⓈ-M futures also send non-market rows (X="NA", p=q=0): not trades.
            payload.get("e") == "trade" and "p" in payload and payload.get("X", "MARKET") == "MARKET"
            if venue == "BINANCE"
            else str(payload.get("topic", "")).startswith("publicTrade.")
            and isinstance(payload.get("data"), list)
            if venue == "BYBIT"
            else (payload.get("arg") or {}).get("channel") == "trades" and isinstance(payload.get("data"), list)
            and "event" not in payload
        )
        if not is_trade:
            self.stats[venue].control_frames += 1
            self.recorder.record_control(wire, raw)
            self._check_subscription_reply(venue, payload)
            return 0
        try:
            if venue == "BINANCE":
                ticks = (normalize_binance_trade(
                    payload, receive_ts_ns, self.config.instrument_id, raw.raw_ref
                ),)
            elif venue == "BYBIT":
                ticks = normalize_bybit_trades(
                    payload, receive_ts_ns, self.config.instrument_id, raw.raw_ref
                )
            elif venue == "OKX":
                ticks = normalize_okx_trades(
                    payload, receive_ts_ns, self.config.instrument_id, raw.raw_ref,
                    contract_value=Decimal(str(self.settings.okx_contract_value)),
                )
            else:
                raise ValueError(f"no trade adapter for {venue}")
            for tick in ticks:
                self._resolve(venue, tick.symbol)
            ticks = tuple(self._stamp_envelope(venue, tick, self.stats[venue].trade_connections) for tick in ticks)      # B5 (DAT03)
        except (KeyError, TypeError, ValueError) as exc:
            self.stats[venue].trade_normalization_errors += 1
            self.recorder.record_rejection(
                wire, exc, raw_ref=raw.raw_ref, stage="TRADE_NORMALIZE"
            )
            return 0
        if not ticks:
            # A trade message with no prints (empty data list) carries no market data.
            self.stats[venue].control_frames += 1
            self.recorder.record_control(wire, raw)
            return 0
        valid_ticks = []
        for tick in ticks:
            reason = self._trade_rejection(venue, tick)
            if not reason:
                try:
                    validate_canonical_event(tick)
                except ValueError as exc:
                    reason = f"canonical_envelope: {exc}"
            if reason:
                self.stats[venue].invalid_trades += 1
                self.recorder.record_rejection(
                    wire, ValueError(reason), raw_ref=raw.raw_ref, stage="TRADE_VALIDATE"
                )
                continue
            valid_ticks.append(tick)
        ticks = tuple(valid_ticks)
        for tick in ticks:
            self.arrival_ordinal += 1
            tick = replace(tick, arrival_ordinal=self.arrival_ordinal)
            if self.trade_listener is not None:
                self.trade_listener(tick)
            started = time.perf_counter_ns()
            self.recorder.record_trade(wire, raw, tick, arrival_ts_ns=None if arrival is None else arrival[0])
            self._note_record_write(venue, "trade", time.perf_counter_ns() - started)
            self.stats[venue].trade_ticks += 1
            if self.publisher is not None:
                self.publisher.publish_trade(tick, self.clock_ns())
            for bar in self.ltp_resampler.update(tick):
                self._emit_ltp_ohlc(bar)
        return len(ticks)

    def _trade_rejection(self, venue: str, tick: TradeTick) -> str:
        """Reject malformed prints and prints far from a valid book (MR-02)."""
        if not (tick.price.is_finite() and tick.quantity.is_finite()):
            return "non_finite_trade"
        if tick.price <= 0:
            return "non_positive_trade_price"
        if tick.quantity <= 0:
            return "non_positive_trade_quantity"
        if tick.aggressor_side not in {"BUY", "SELL"}:
            return "unknown_aggressor_side"
        book = self.books.get(venue)
        if book is not None and book.state == BookState.VALID:
            mid = (book.best_bid + book.best_ask) / Decimal("2")
            deviation = abs(tick.price - mid) / mid * Decimal("10000")
            if deviation > Decimal(str(self.settings.max_trade_deviation_bps)):
                return "trade_outside_book_band"
        return ""

    def _process_websocket_frame(
        self,
        venue: str,
        url: str,
        original_frame: str | bytes,
        *,
        channel: str | None = None,
        arrival: tuple[int, int] | None = None,
    ) -> BookState | None:
        if self._deferred_listener and not self._deferring:
            self._flush_deferred_listener()                   # 12 Dec C4b: owed decision steps come before a later frame
        self._book_url[venue], self._frame_in_hand = (url, channel), venue
        try:
            return self._process_websocket_frame_body(venue, url, original_frame, channel=channel, arrival=arrival)
        finally:
            self._arrival_in_flight = None                    # the arrival stamps belong to this frame only
            self._frame_in_hand = None

    def _process_websocket_frame_body(
        self,
        venue: str,
        url: str,
        original_frame: str | bytes,
        *,
        channel: str | None = None,
        arrival: tuple[int, int] | None = None,
    ) -> BookState | None:
        if arrival is None:
            receive_ts_ns = self.clock_ns()
            self._arrival_in_flight = None
            self._last_book_frame_mono_ns[venue] = self.monotonic_ns()           # any frame on the book connection proves the stream alive, before it is parsed or judged
        else:
            # A9 fix b: the ARRIVAL stamps are the frame's receive time and its liveness evidence; the time it was taken up for processing is kept beside them
            receive_ts_ns = arrival[0]
            self._arrival_in_flight = arrival
            self._last_book_frame_mono_ns[venue] = arrival[1]
            stats = self.arrival_stats.get(venue)
            if stats is not None:
                stats["max_arrival_to_processing_ns"] = max(stats["max_arrival_to_processing_ns"], self.monotonic_ns() - arrival[1])
        self.books[venue].note_venue_message(receive_ts_ns)                  # and so is the book's age for the session's eligibility rule, which reads last_receive_ts_ns (D7d finding: without this a quiet book was marked stale by it)
        self.stats[venue].book_stream_frames += 1
        if self._is_okx_pong(venue, original_frame):
            self.stats[venue].control_frames += 1           # K1: OKX's text pong: stream liveness (counted above), not JSON, not recorded
            return None
        adapter_version = {"BINANCE": "binance-depth-v1", "BYBIT": "bybit-depth-v1", "OKX": "okx-books-v1"}[venue]
        captured = self._capture_and_parse(
            venue,
            url,
            channel or "depth@100ms",
            "WEBSOCKET",
            original_frame,
            receive_ts_ns,
            adapter_version,
        )
        if captured is None:
            return None
        wire, raw, payload = captured
        if not self._is_book_payload(venue, payload):
            self.stats[venue].control_frames += 1
            self.recorder.record_control(wire, raw)
            self._check_subscription_reply(venue, payload)
            return None
        try:
            event = self._normalize(venue, payload, receive_ts_ns, raw.raw_ref)
            if venue == "OKX":
                substituted = "EXCHANGE_TS_SUBSTITUTED" in event.quality_flags          # OKX's ts sits inside data[0]
            else:
                substituted = not any(k in payload for k in (("E", "T") if venue == "BINANCE" else ("ts", "cts")))
            if substituted:
                self.stats[venue].exchange_ts_substituted += 1      # W1 (0.2b): the venue sent no time of its own: the adapter used the receive time. Counted here; the event itself is unchanged
        except (KeyError, TypeError, ValueError) as exc:
            self.stats[venue].normalization_errors += 1
            self.recorder.record_rejection(
                wire, exc, raw_ref=raw.raw_ref, stage="NORMALIZE"
            )
            return None
        if not self._validated(venue, wire, raw, event):
            return None
        return self._apply_and_record(wire, raw, event)

    def _process_binance_snapshot(
        self, url: str, original_frame: str | bytes, receive_ts_ns: int
    ) -> BookState | None:
        venue = "BINANCE"
        captured = self._capture_and_parse(
            venue,
            url,
            "rest-depth-snapshot",
            "HTTPS",
            original_frame,
            receive_ts_ns,
            "binance-rest-depth-v1",
        )
        if captured is None:
            return None
        wire, raw, payload = captured
        try:
            if not any(k in payload for k in ("E", "T")):
                self.stats[venue].exchange_ts_substituted += 1      # W1 (0.2b): a REST depth snapshot carries no exchange time: the adapter uses the receive time (counted; the event is unchanged)
            event = normalize_binance_depth(
                payload,
                receive_ts_ns,
                self._resolve,
                raw_ref=raw.raw_ref,
                adapter_version="binance-rest-depth-v1",
                symbol_override=self.symbols[venue],
            )
        except (KeyError, TypeError, ValueError) as exc:
            self.stats[venue].normalization_errors += 1
            self.recorder.record_rejection(
                wire, exc, raw_ref=raw.raw_ref, stage="NORMALIZE"
            )
            return None
        if not self._validated(venue, wire, raw, event):
            return None
        return self._apply_and_record(wire, raw, event)

    def _validated(self, venue: str, wire: WireFrame, raw: RawFrame, event: MarketEvent) -> bool:
        """The envelope checks every consumer relies on. A rejected book event is never
        applied, so the next delta exposes the hole as a sequence gap (resync)."""
        try:
            validate_canonical_event(event, require_raw_ref=True)
        except ValueError as exc:
            self.stats[venue].validation_errors += 1
            self.recorder.record_rejection(wire, exc, raw_ref=raw.raw_ref, stage="VALIDATE")
            return False
        return True

    def _check_subscription_reply(self, venue: str, payload: dict[str, Any]) -> None:
        """Bybit answers ``subscribe`` with ``success``; a refusal must not look like silence."""
        if venue == "OKX":
            # K1: OKX answers {"event": "subscribe", ...} or {"event": "error", "code", "msg"} (v5 docs)
            if payload.get("event") == "subscribe":
                self.stats[venue].subscription_acks += 1
            elif payload.get("event") == "error":
                self.stats[venue].subscription_rejections += 1
                raise SubscriptionRejected(f"OKX subscription rejected: {payload.get('code', '')} {payload.get('msg') or 'no msg'}")
            return
        if venue != "BYBIT" or payload.get("op") != "subscribe":
            return
        if payload.get("success") is True:
            self.stats[venue].subscription_acks += 1
            return
        self.stats[venue].subscription_rejections += 1
        raise SubscriptionRejected(
            f"BYBIT subscription rejected: {payload.get('ret_msg') or 'no ret_msg'} "
            f"(req_id={payload.get('req_id', '')!r})"
        )

    @staticmethod
    def _is_book_payload(venue: str, payload: dict[str, Any]) -> bool:
        if venue == "BINANCE":
            return "u" in payload and ("b" in payload or "a" in payload)
        if venue == "OKX":
            return (
                "event" not in payload and (payload.get("arg") or {}).get("channel") == "books"
                and payload.get("action") in ("snapshot", "update") and isinstance(payload.get("data"), list)
            )
        if venue != "BYBIT":
            raise ValueError(f"no book payload rule for {venue}")
        return (
            str(payload.get("topic", "")).startswith("orderbook.")
            and payload.get("type") in ("snapshot", "delta")
            and isinstance(payload.get("data"), dict)
        )

    def _stamp_envelope(self, venue: str, event: Any, epoch: int) -> Any:
        """B5 (15 Oct gap order, DAT03, 3 Dec): the event as normalized, plus the connection epoch it arrived on and the reference-data version in force at its receive
        time ("instruments@<effective_from_ns of the instrument revision>"), with the envelope schema bumped (book 1.3.0, trade 1.2.0). Additive: the id, prices and
        times are untouched; a row without the fields (an older recording) loads with 0 and ""."""
        from dataclasses import replace as _replace
        from .models import ENVELOPE_SCHEMA_VERSION, TradeEvent

        try:
            revision = self.config.instruments.get(venue, self.config.instrument_id, event.receive_ts_ns).effective_from_ns
        except ValueError:
            revision = None
        return _replace(event, connection_epoch=int(epoch), reference_data_version="" if revision is None else f"instruments@{revision}",
                        schema_version=ENVELOPE_SCHEMA_VERSION["trade" if isinstance(event, TradeEvent) else "book"])

    def _resolve(self, venue: str, symbol: str) -> str:
        expected = self.symbols[venue]
        if symbol != expected:
            raise ValueError(f"unexpected symbol {venue}/{symbol}; expected {expected}")
        return self.config.instrument_id

    def _normalize(
        self, venue: str, payload: dict[str, Any], receive_ts_ns: int, raw_ref: str
    ) -> MarketEvent:
        if venue == "BINANCE":
            return normalize_binance_depth(
                payload, receive_ts_ns, self._resolve, raw_ref=raw_ref
            )
        if venue == "OKX":
            return normalize_okx_books(
                payload, receive_ts_ns, self._resolve, raw_ref=raw_ref,
                contract_value=Decimal(str(self.settings.okx_contract_value)),
            )
        if venue != "BYBIT":
            raise ValueError(f"no book adapter for {venue}")
        return normalize_bybit_depth(
            payload, receive_ts_ns, self._resolve, raw_ref=raw_ref
        )

    def _apply_and_record(
        self, wire: WireFrame, raw: RawFrame, event: MarketEvent
    ) -> BookState:
        event = self._stamp_envelope(event.venue, event, self.stats[event.venue].connections)      # B5 (DAT03): every book event, websocket and REST snapshot alike, at its one recording point
        self.arrival_ordinal += 1
        started = time.perf_counter_ns()
        self.recorder.record_event(wire, raw, event, self.arrival_ordinal)
        self.last_record_write_ns = time.perf_counter_ns() - started
        self._note_record_write(event.venue, "book", self.last_record_write_ns)
        if self.pre_event_listener is not None and not self._deferring:
            # Timers (in-flight arrivals) run against the book *before* this update.
            self.pre_event_listener(event)
        book = self.books[event.venue]
        previous_event_id = book.last_event_id
        previous_state = book.state
        # Buffered deltas are applied only when a snapshot drains them, so the id map that
        # finds the last one applied is needed only then. Built on every event it was
        # O(buffered) per delta: quadratic while a slow snapshot is awaited (12,000
        # buffered updates ran at ~280/s, exactly when the feed is behind).
        pending_events = (
            {pending.event_id: pending for pending in book.pending_deltas.values()}
            if event.event_type == EventType.BOOK_SNAPSHOT and book.pending_deltas else {}
        )
        self._reconcile_before(event, book)
        state = book.apply(event)
        state = self._reconcile_after(event, book, state)
        self._frame_in_hand = None
        if state == BookState.VALID and previous_state != BookState.VALID:
            self.stats[event.venue].book_syncs += 1
            self._clear_reconnect_storm(event.venue)
        accepted = book.last_event_id is not None and book.last_event_id != previous_event_id
        if accepted:
            self._last_book_mono_ns[event.venue] = self._arrival_in_flight[1] if self._arrival_in_flight is not None else self.monotonic_ns()      # A9 fix b: with arrival stamping the book is as old as its newest APPLIED frame's arrival
        self._observe_timing(event)
        source_event = (
            event
            if book.last_event_id == event.event_id
            else pending_events.get(book.last_event_id or "", event)
        )
        self.book_gate.allow(tuple(self.books.values()), event.receive_ts_ns, self._book_ages())
        if accepted:
            self._observe_cross_venue(event)
        if accepted or state != previous_state:
            self._publish_book(book, source_event)
        if accepted:
            for bar in self.ohlc_resampler.update(
                book, source_event, availability_ts_ns=event.receive_ts_ns
            ):
                self._emit_ohlc(bar)
        self.stats[event.venue].canonical_events += 1
        # State *transitions* only: every applied update is already in canonical.jsonl and
        # trace.jsonl with its raw_ref; a log row per update cost ~45% of frame processing.
        if state != previous_state:
            self._connector_log(
                "BOOK_STATE", (
                    StructuredLogLevel.INFO if state == BookState.VALID
                    else StructuredLogLevel.WARNING
                ),
                f"book state {state.value}", venue=event.venue,
                host=wire.host, ts_ns=event.receive_ts_ns,
                source_event_id=event.event_id, raw_ref=event.raw_ref,
                payload={"state": state.value, "sequence": book.sequence},
            )
        if self.event_listener is not None and self._deferring:
            self._deferred_listener.append((event, book, state, accepted, self.recorder.canonical_count))         # 12 Dec C4b: inside a hedge: owed, see _flush_deferred_listener
        elif self.event_listener is not None:
            self.event_listener(event, book, state, accepted)
        if self.incidents is not None:                         # W2b: after the frame is recorded, applied and seen by the session: the files and the books agree at this point
            if state != previous_state and state in (BookState.GAP_DETECTED, BookState.INVALID_DATA, BookState.PRICE_ANOMALY, BookState.CHECKSUM_FAILED):
                self.incidents.trigger("book_invalid", event.receive_ts_ns, detail=f"BOOK_STATE:{state.value}:{event.venue}")
            self.incidents.tick(event.receive_ts_ns)
        self.events_seen += 1
        if (
            self.settings.max_events is not None
            and self.events_seen >= self.settings.max_events
        ):
            self.request_stop()
        return state

    def _publish_book(self, book: OrderBook, event: MarketEvent | None) -> None:
        if self.publisher is not None:
            self.publisher.publish_orderbook(book, event, self.clock_ns())

    def _emit_ohlc(self, bar: OhlcBar) -> None:
        try:
            self.ohlc_writer.append(bar)
        except OSError as exc:
            self._write_failed(f"bars: {type(exc).__name__}: {exc}", exc)
        if self.publisher is not None:
            self.publisher.publish_ohlc(bar, self.clock_ns())

    def _emit_ltp_ohlc(self, bar: LtpOhlcBar) -> None:
        try:
            self.ltp_writer.append(bar)
        except OSError as exc:
            self._write_failed(f"bars: {type(exc).__name__}: {exc}", exc)
        if self.publisher is not None:
            self.publisher.publish_ltp_ohlc(bar, self.clock_ns())

    def stage_counts(self) -> dict[str, Any]:
        """Received / applied / persisted agree (requirement 3c).

        Every captured frame has exactly one disposition, and every event the feed
        applied (book) or accepted (trade, derivative) was written by the recorder.
        """
        frames = self.recorder.frame_accounting()
        applied = {
            "canonical": (sum(s.canonical_events for s in self.stats.values()), self.recorder.canonical_count),
            "trades": (sum(s.trade_ticks for s in self.stats.values()), self.recorder.trade_count),
            "derivatives": (sum(s.derivative_ticks for s in self.stats.values()), self.recorder.derivative_count),
        }
        persisted = {name: {"applied": a, "persisted": p} for name, (a, p) in applied.items()}
        return {"frames": frames, "applied_vs_persisted": persisted,
                "consistent": frames["consistent"] and all(a == p for a, p in applied.values())}

    def _check_stage_counts(self) -> None:
        counts = self.stage_counts()
        if not counts["consistent"]:
            LOGGER.error("STAGE_COUNT_MISMATCH %s", counts)
            self._connector_log("STAGE_COUNT_MISMATCH", StructuredLogLevel.ERROR,
                                "received, applied and persisted counts disagree", payload=counts)

    def _service_summary(self) -> dict[str, Any]:
        return {
            "mode": "PUBLIC_MARKET_DATA_ONLY",
            "live_order_routing": False,
            "started_ts_ns": self.started_ts_ns,
            "stopped_ts_ns": self.stopped_ts_ns,
            "duration_ns": (
                (self.stopped_ts_ns or 0) - (self.started_ts_ns or 0)
            ),
            "instrument_id": self.config.instrument_id,
            **({"incident_capture": self.incidents.report()} if self.incidents is not None else {}),
            "symbols": self.symbols,
            "max_book_age_ns": self.config.max_book_age_ns,
            "events_seen": self.events_seen,
            "persistence_failure": self.persistence_failure or None,
            **({"recorder_io": self.recorder.io_report()} if self.recorder.io_thread else {}),
            "stage_counts": self.stage_counts(),
            "cross_venue": None if self.cross_venue is None else self.cross_venue.report(),
            **({"cross_venue_pairs": [m.report() for m in self.cross_venue_pairs]} if getattr(self, "cross_venue_pairs", ()) else {}),
            "time_integrity": {
                "clock_offset_estimate_ns": self.time_monitor.clock_offset_estimate_ns,
                "host_clock_state": self.time_monitor.host_clock.state,
                "max_feed_delay_ns": self.config.time_policy.max_feed_delay_ns,
                "feed_delayed_events": {v: s.feed_delayed_events for v, s in self.stats.items()},
            },
            "pipeline_monitoring": {
                "report": "pipeline_monitoring.json",
                "prometheus_metrics": "pipeline_metrics.prom",
                "refresh_interval_seconds": self.settings.monitor_interval_seconds,
                "max_persistence_lag_ns": self.recorder.max_persistence_lag_ns,
            },
            "structured_logs": self.structured_logs.stats(),
            "ohlc": {
                **self.ohlc_resampler.stats_snapshot(),
                "artifact": self.ohlc_artifact,
            },
            "ltp_ohlc": {
                **self.ltp_resampler.stats_snapshot(),
                "artifact": self.ltp_artifact,
                "clock": "LOCAL_RECEIVE_TIME",
                "price_source": "PUBLIC_TRADE_LTP",
            },
            "udp": (
                self.publisher.stats_snapshot()
                if self.publisher is not None
                else {"enabled": False}
            ),
            "venues": {venue: asdict(stats) for venue, stats in self.stats.items()},
            "recorder_write": self.recorder_write_report(),
            **({"trade_arrival": {"stamp": True, "label": "observe-only: trade receive_ts_ns stays the processing stamp", "venues": {v: dict(r) for v, r in sorted(self.trade_arrival_stats.items())}}}
               if self.settings.trade_arrival_stamp else {}),
            "strategy_gate": {
                "suspended": self.book_gate.suspended,
                "reason": self.book_gate.reason,
                "suspend_count": self.book_gate.suspend_count,
                "resume_count": self.book_gate.resume_count,
                "cancel_requests": self.book_gate.cancel_requests,
                "cancelled_orders": self.book_gate.cancelled_orders,
                "venue_transitions": self.book_gate.venue_transitions,
                "venues": {
                    venue: self.book_gate.venue_state(venue)
                    for venue in self.settings.venues
                },
            },
            "books": {
                venue: {
                    "state": book.state.value,
                    "invalid_reason": book.invalid_reason,
                    "sequence": book.sequence,
                    "last_event_id": book.last_event_id,
                    "last_receive_ts_ns": book.last_receive_ts_ns,
                    "snapshot_sha256": book.snapshot_hash(),
                    "stats": asdict(book.stats),
                }
                for venue, book in self.books.items()
            },
        }


def default_live_session_id() -> str:
    return datetime.now(timezone.utc).strftime("live-%Y%m%dT%H%M%SZ")


def verify_wire_file(path: Path, *, window: bool = False) -> dict[str, Any]:
    """`window` (W2b): the file is a CUT of a session's wire file (an incident window): the chain starts at the first record's own previous hash, and may restart at the genesis hash where the
    session rotated a part inside the window (counted). Every record's own hash and frame checksum are verified exactly as for a whole file. Default: a whole part, chained from the genesis hash."""
    import base64

    previous = GENESIS_HASH
    restarts = 0
    count = 0
    first_ref = None
    last_ref = None
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            record = json.loads(line)
            recorded_hash = record.pop("record_hash")
            if window and line_number == 1:
                previous = record.get("previous_record_hash")
            elif window and record.get("previous_record_hash") == GENESIS_HASH and previous != GENESIS_HASH:
                previous = GENESIS_HASH
                restarts += 1
            if record.get("previous_record_hash") != previous:
                raise ValueError(f"wire hash-chain break at line {line_number}")
            if record.get("frame_encoding") == "BASE64":
                frame_bytes = base64.b64decode(record.get("frame_data", ""), validate=True)
            else:
                frame_bytes = record.get("frame_data", "").encode("utf-8")
            if sha256(frame_bytes).hexdigest() != record.get("frame_sha256"):
                raise ValueError(f"wire frame checksum mismatch at line {line_number}")
            calculated = sha256(
                RotatingLiveRecorder._canonical_json(record).encode()
            ).hexdigest()
            if calculated != recorded_hash:
                raise ValueError(f"wire record checksum mismatch at line {line_number}")
            previous = recorded_hash
            count += 1
            first_ref = first_ref or record["wire_ref"]
            last_ref = record["wire_ref"]
    return {
        "valid": True,
        "record_count": count,
        "first_wire_ref": first_ref,
        "last_wire_ref": last_ref,
        "terminal_record_hash": previous,
        "wire_file_sha256": RotatingLiveRecorder._file_sha256(path),
        **({"window": True, "chain_restarts_at_part_rotation": restarts} if window else {}),
    }
