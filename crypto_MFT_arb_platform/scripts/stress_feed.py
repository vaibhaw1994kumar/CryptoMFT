"""A9 stress proof (owner 16 Nov, Order 3): a synthetic burst of book events through the LIVE path on wall time.

What it does: builds a `LivePaperSession` (the live service, its book gate, the shared `TradingSession`) on the perpetual research config, replaces only the network (a fake websocket connector whose frames are handed
over on a wall-clock schedule, a fake REST snapshot), and drives `--rate` book events per second on each venue for `--seconds`. The frames go through the real parse (`_process_websocket_frame`: capture, JSON, the
venue normaliser), the real book (sequencing, gap and staleness rules, the book gate) and the real session path (`_on_event` -> `TradingSession.on_event`, with the default strategy evaluating on every event).
Time is the HOST WALL CLOCK (`time.time_ns`, `time.perf_counter_ns`), never a replay clock. Nothing is simulated except the venue.

What it reports (aggregates only, JSON): frames sent and processed per venue; processing time per event (frame handed to the service until the session returned) p50 / p99 / max; harness lag (how far behind its
own schedule the frames were handed over: a service that cannot keep up shows here); book age p50 / p99 / max as the staleness gate measures it (sampled every 10 ms); stale-book transitions, gaps, out-of-order and
duplicate deltas, normalisation errors, book gate suspensions; dropped frames (sent minus processed); CPU seconds over the wall window (user + system, the share of one core); the machine. It does not tune anything:
if the run fails, `where_the_time_goes` (a cProfile of one second at the same rate, top 12 cumulative entries) says where.

Run (from crypto_MFT_arb_platform/):   PYTHONPATH=src python3.12 scripts/stress_feed.py --rate 10000 --seconds 5 --out ../out/integration/stress/stress_feed_report.json
EXPLORATORY: this Mac, one process, a synthetic top-of-book stream (a bid and an ask level updated per frame around a fixed mid), no strategy tuning. A pass here says the parse, book and session path keeps up on this
machine with this stream; it is not a statement about the venues' real traffic, whose per-message size and burst shape differ."""
from __future__ import annotations

import argparse
import asyncio
import cProfile
import gc
import io
import json
import os
import platform
import pstats
import re
import resource
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from crypto_stat_arb.live_feed import LiveFeedSettings
from crypto_stat_arb.paper_live import LivePaperSession

CONFIG = Path(__file__).resolve().parents[1] / "config" / "perp_research.json"
MID = 100.0
ARRIVAL_STAMP = True                       # --arrival-stamp on|off (A9 fix b); off reproduces the old blind spot
# RECORDER STALL step 3 (owner 4 Dec): --rotate-mb (part size), --health-block on (the per-part feed health block), --prefill-windows N (each latency window, three venues, filled to N first:
# the state of a recorder that has run for hours, in which the inline part close blocked ~0.75 s on rec3v), --close-worker on|off (the switch recorder_close_worker). The report then adds
# "rotation": each part close's time on the feed path, and the frames' end-to-end lag in the second after each rotation against the lag outside those seconds.
ROTATE_MB: float | None = None
HEALTH_BLOCK = False
PREFILL_WINDOWS = 0
CLOSE_WORKER = False
IO_THREAD = False                                                  # recorder_io_thread (owner 4 Dec: the in-process I/O thread)
# Design A step 1 (owner 4 Dec, recorder writer process): what a recorded row costs the loop in serialising and hashing (stays on the loop under design A) against writing, flushing and fsync
# (moves to the writer). --durable on: fsync at each bounded flush, as the live default (LiveFeedSettings.durable True); --sink null: the recorder's file handles take the text and drop it (writes
# and flushes cost nothing; the same lines are still built and hashed). Defaults (durable off, real files) leave the reports unchanged.
DURABLE = False
NULL_SINK = False
EVENTS_FROM_RECORDING = False                                      # paper's events_from_recording switch (owner 4 Dec: "fix the event retention first")
REBUILD_S: list = []
PHASE_NS: dict = {}                                                      # perf_counter_ns stamps: finalize start/end, rebuild start/end


class _NullSink:
    """A recorder file handle that keeps nothing: the text is still built by the caller, only the write and flush go."""

    def write(self, text):
        return len(text)

    def flush(self):
        return None

    def close(self):
        return None
# RECORDER STALL step 5 (owner 4 Dec: "unpark these and go ahead"): --trade-rate R adds a public-trade stream on each venue (Binance <symbol>@trade, Bybit publicTrade.<symbol>), R prints per second per venue,
# through the real trade path (arrival reader, _process_trade_frame: capture and hash chain, JSON, the normaliser, validation, the recorder's writes, the session); its lag and processing time are reported
# beside the books'. --profile runs the whole burst under cProfile and splits the own time into stages (where a recorder row's time goes). Both off by default: the reports without them are unchanged.
TRADE_RATE = 0.0
PROFILE_ALL = False


def percentile(values: list[int], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * p))] / 1e6      # ms


def binance_frames(symbol: str, n: int, base_u: int) -> list[str]:
    out = []
    for i in range(n):
        u = base_u + i
        k = 1 + (i % 20)
        side = (i % 2 == 0)
        px = f"{MID - 0.01 * k:.2f}" if side else f"{MID + 0.01 * k:.2f}"
        qty = f"{1 + (i * 7) % 50}"
        ms = 1_700_000_000_000 + i // 10
        out.append(json.dumps({"e": "depthUpdate", "E": ms, "T": ms, "s": symbol, "U": u, "u": u, "pu": u - 1, "b": [[px, qty]] if side else [], "a": [] if side else [[px, qty]]}))
    return out


def bybit_frames(symbol: str, n: int, depth: int) -> list[str]:
    ms = 1_700_000_000_000
    snap = json.dumps({"topic": f"orderbook.{depth}.{symbol}", "type": "snapshot", "ts": ms, "data": {"s": symbol, "u": 1, "seq": 1, "b": [[f"{MID - 0.01 * k:.2f}", "10"] for k in range(1, 21)], "a": [[f"{MID + 0.01 * k:.2f}", "10"] for k in range(1, 21)]}})
    out = [snap]
    for i in range(n - 1):
        u = 2 + i
        k = 1 + (i % 20)
        side = (i % 2 == 0)
        px = f"{MID - 0.01 * k:.2f}" if side else f"{MID + 0.01 * k:.2f}"
        qty = f"{1 + (i * 7) % 50}"
        out.append(json.dumps({"topic": f"orderbook.{depth}.{symbol}", "type": "delta", "ts": ms + i // 10, "data": {"s": symbol, "u": u, "seq": u, "b": [[px, qty]] if side else [], "a": [] if side else [[px, qty]]}}))
    return out


def binance_trade_frames(symbol: str, n: int) -> list[str]:
    out = []
    for i in range(n):
        ms = 1_700_000_000_000 + i // 10
        out.append(json.dumps({"e": "trade", "E": ms, "T": ms, "s": symbol, "t": 1_000_000 + i, "p": f"{MID + 0.01 * (1 + i % 3):.2f}" if i % 2 else f"{MID - 0.01 * (1 + i % 3):.2f}",
                               "q": f"{1 + (i * 3) % 20}", "X": "MARKET", "m": bool(i % 2 == 0)}))
    return out


def bybit_trade_frames(symbol: str, n: int) -> list[str]:
    out = []
    for i in range(n):
        ms = 1_700_000_000_000 + i // 10
        out.append(json.dumps({"topic": f"publicTrade.{symbol}", "type": "snapshot", "ts": ms, "data": [{"T": ms, "s": symbol, "S": "Buy" if i % 2 else "Sell", "v": f"{1 + (i * 3) % 20}",
                               "p": f"{MID + 0.01 * (1 + i % 3):.2f}" if i % 2 else f"{MID - 0.01 * (1 + i % 3):.2f}", "L": "PlusTick", "i": f"t-{i}", "BT": False, "seq": 1 + i}]}))
    return out


# Own time by stage (--profile): the first matching rule names a profiled function's stage; the stages partition the profiled time exactly (the rest is "other").
STAGES = (
    ("json_parse", lambda f, fn: "json/decoder" in f or ("json/__init__" in f and fn == "loads")),
    ("json_encode_for_writes", lambda f, fn: "json/encoder" in f or ("json/__init__" in f and fn == "dumps")),
    ("hashing", lambda f, fn: "hashlib" in fn.lower() or "sha256" in fn.lower() or "_hash" in fn.lower() or "HASH" in fn),
    ("file_write_flush", lambda f, fn: ("write" in fn or "flush" in fn) and ("_io." in fn or "TextIOWrapper" in fn or "BufferedWriter" in fn or "of 'file'" in fn)),
    ("normalise_adapters", lambda f, fn: "market_data_output" in f or "/adapters" in f or "adapters.py" in f or "canonical" in f),
    ("decimal", lambda f, fn: "decimal" in f.lower() or "Decimal" in fn),
    ("order_book_and_gate", lambda f, fn: "orderbook" in f or "book_gate" in f or "simulation/order_book" in f),
    ("recorder_capture_other", lambda f, fn: "raw_capture" in f or ("live_feed" in f and ("record" in fn or "capture" in fn or "_write" in fn or "_close_part" in fn or "rotate" in fn))),
    ("time_integrity", lambda f, fn: "time_integrity" in f),
    ("session_strategy_oms", lambda f, fn: any(s in f for s in ("session.py", "strategies/", "/ems/", "oms.py", "paper_live", "economics", "ledger", "risk", "simulation/", "fill_engine", "funding", "margin"))),
    ("live_feed_other", lambda f, fn: "live_feed" in f),
    ("uuid_ids", lambda f, fn: "uuid.py" in f),
    ("asyncio_and_event_loop", lambda f, fn: "asyncio" in f or "selectors" in f),
    ("harness", lambda f, fn: "stress_feed" in f),
)


def stage_split(profiler) -> dict:
    """cProfile own time (tottime) per stage: where the profiled time went. A function no rule names (built-ins such as max or getattr, dataclasses, uuid) has its time passed
    to its callers' stages, in proportion to the time cProfile records per caller. The event loop's wait in kqueue/select is idle, not work: reported apart, and the shares
    are of the busy time. Profiling inflates Python-call-heavy code against C calls: read the shares as an ordering, not as exact costs."""
    st = pstats.Stats(profiler).stats
    memo: dict = {}

    def direct(key):
        filename, _line, func = key
        if "of 'select." in func:
            return "idle_wait_in_select"
        return next((name for name, rule in STAGES if rule(filename, func)), None)

    def shares(key, depth: int = 0) -> dict:
        if key in memo:
            return memo[key]
        named = direct(key)
        memo[key] = {named or "other": 1.0}                       # also the guard against call cycles
        if named is not None or depth > 25:
            return memo[key]
        callers = {k: v for k, v in st[key][4].items() if k in st}
        weight = sum(v[2] for v in callers.values())
        if weight <= 0:
            return memo[key]
        out: dict = {}
        for caller, v in callers.items():
            for name, x in shares(caller, depth + 1).items():
                out[name] = out.get(name, 0.0) + x * v[2] / weight
        memo[key] = out
        return out

    totals: dict[str, float] = {}
    for key, (_cc, _nc, tt, _ct, _callers) in st.items():
        for name, x in shares(key).items():
            totals[name] = totals.get(name, 0.0) + tt * x
    top: dict[str, list] = {}
    for key, (_cc, _nc, tt, _ct, _callers) in st.items():
        named = direct(key)
        if named and named != "idle_wait_in_select":
            top.setdefault(named, []).append((tt, f"{key[0].rsplit('/', 1)[-1]}:{key[1]}({key[2]})"))
    idle = totals.pop("idle_wait_in_select", 0.0)
    busy = sum(totals.values())
    return {"profiled_own_time_s": round(busy + idle, 3), "idle_wait_in_select_s": round(idle, 3), "busy_s": round(busy, 3),
            "by_stage": {k: {"s": round(v, 3), "share_of_busy": round(v / busy, 3) if busy else None} for k, v in sorted(totals.items(), key=lambda kv: -kv[1])},
            "top_own_time_per_stage": {k: [f"{t:.3f}s {n}" for t, n in sorted(v, reverse=True)[:6]] for k, v in top.items()},
            "label": "cProfile own time per stage on the event-loop thread (the close worker's thread is not profiled); unnamed helpers charged to their callers; profiling overhead "
                     "inflates Python-call-heavy stages, so the shares are an ordering, not exact costs"}


class PacedSocket:
    """The n-th frame is handed over at t0 + n / rate on the wall clock (never earlier); when the consumer is behind, frames come back to back and the lag is recorded."""

    def __init__(self, frames: list[str], rate: float, clock_t0: list, handed: list, start_index: int = 0, prefix: int = 0, times: list[int] | None = None):
        self.frames, self.rate, self.t0, self.handed = frames, rate, clock_t0, handed
        self.times = times                                             # recorded burst (12 Dec): each frame's own offset from t0 in ns, in place of the fixed rate
        self.start_index, self.prefix = start_index, prefix            # a reconnect resumes at the schedule's current position, with `prefix` snapshot frames delivered at once
        self.i = 0
        self.sched: list[int] = []
        self.lag: list[int] = []
        self._never = asyncio.Event()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def send(self, message):
        return None

    async def recv(self):
        if self.i >= len(self.frames):
            await self._never.wait()
        if self.t0[0] is None:
            self.t0[0] = time.perf_counter_ns()
        now = time.perf_counter_ns()
        target = now if self.i < self.prefix else self.t0[0] + (self.times[self.i - self.prefix] if self.times is not None else int((self.start_index + self.i - self.prefix) * 1e9 / self.rate))
        if target > now:
            await asyncio.sleep((target - now) / 1e9)                 # the frame has not arrived yet
        # else: it has arrived and sat in the connection's buffer: it is handed over at once, without a pause, as a buffered websocket does
        handed_ts = time.perf_counter_ns()
        self.sched.append(target)                                     # the frame's scheduled arrival (step 5: a trade's end-to-end lag is measured from it)
        self.lag.append(max(0, handed_ts - target))
        frame = self.frames[self.i]
        self.i += 1
        self.handed.append(handed_ts)
        return frame

    def let_go(self) -> None:
        """A replaced connection keeps only what it handed over (the checks at the end of a burst read that); the rest of its stream belongs to the next one."""
        del self.frames[self.i:]
        if self.times is not None:
            del self.times[max(0, self.i - self.prefix):]


class BybitSocket:
    """Bybit serves the book and the ticker streams on one URL: the connection is the book's only if it subscribes to an orderbook topic. `make_book(k0)` builds the paced socket then, at the schedule's current position."""

    def __init__(self, make_book, make_trades=None, make_tickers=None):
        self.make_book, self.make_trades, self.make_tickers, self.book, self._never = make_book, make_trades, make_tickers, None, asyncio.Event()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def send(self, message):
        if self.book is None and "orderbook" in message:
            self.book = self.make_book()
        elif self.book is None and "publicTrade" in message and self.make_trades is not None:     # step 5: the trade connection (same URL, its own subscription)
            self.book = self.make_trades()
        elif self.book is None and "tickers" in message and self.make_tickers is not None:         # recorded burst: the derivatives connection (same URL, its own subscription)
            self.book = self.make_tickers()

    async def recv(self):
        if self.book is None:
            await self._never.wait()
        return await self.book.recv()


class IdleSocket:
    def __init__(self):
        self._never = asyncio.Event()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def send(self, message):
        return None

    async def recv(self):
        await self._never.wait()


async def one_run(rate: float, seconds: float, profile_seconds: float | None = None) -> dict:
    n = int(rate * seconds)
    with tempfile.TemporaryDirectory() as directory:
        settings = LiveFeedSettings(udp_enabled=False, durable=DURABLE, binance_market="linear", bybit_market="linear", trade_streams_enabled=TRADE_RATE > 0, reconnect_min_seconds=0.05, reconnect_max_seconds=0.1,
                                    monitor_interval_seconds=1.0, arrival_stamp=ARRIVAL_STAMP, feed_health_block=HEALTH_BLOCK, recorder_close_worker=CLOSE_WORKER, recorder_io_thread=IO_THREAD,
                                    **({"rotate_bytes": int(ROTATE_MB * 1024 * 1024)} if ROTATE_MB else {}),
                                    **({"trade_arrival_stamp": ARRIVAL_STAMP} if TRADE_RATE > 0 else {}))      # step 5: as the rec3v recorder (trade arrival stamps on)
        n_trades = int(TRADE_RATE * seconds)
        trade_sockets: dict[str, PacedSocket] = {}
        trade_end_ns: dict[str, list[int]] = {"BINANCE": [], "BYBIT": []}
        trade_proc_ns: dict[str, list[int]] = {"BINANCE": [], "BYBIT": []}
        t0, handed = [None], {"BINANCE": [], "BYBIT": []}
        sockets: dict[str, PacedSocket] = {}
        paper_holder: dict = {}

        async def http_getter(url, timeout):
            await asyncio.sleep(0.01)
            return json.dumps({"lastUpdateId": resume["binance_k0"] + 1, "bids": [[f"{MID - 0.01 * k:.2f}", "10"] for k in range(1, 21)], "asks": [[f"{MID + 0.01 * k:.2f}", "10"] for k in range(1, 21)]}), time.time_ns()

        all_frames: dict[str, list[str]] = {}
        connections = {"BINANCE": 0, "BYBIT": 0}
        resume = {"binance_k0": 0}
        socket_history: dict[str, list] = {"BINANCE": [], "BYBIT": []}

        def build_book_socket(venue):
            symbol = paper_holder["paper"].service.symbols[venue]
            if venue not in all_frames:
                all_frames[venue] = binance_frames(symbol, n, 2) if venue == "BINANCE" else bybit_frames(symbol, n, settings.bybit_depth)
            connections[venue] += 1
            k0 = min(n - 1, max(0, int((time.perf_counter_ns() - t0[0]) * rate / 1e9))) if t0[0] is not None and connections[venue] > 1 else 0
            if venue == "BINANCE":
                resume["binance_k0"] = k0
                sock = PacedSocket(all_frames[venue][k0:], rate, t0, handed[venue], start_index=k0)
            elif k0 == 0:
                sock = PacedSocket(all_frames[venue], rate, t0, handed[venue])
            else:                                                 # a reconnect: a fresh snapshot (the static levels, u = k0) first, then the deltas from the schedule's current position
                snap = json.loads(all_frames[venue][0])
                snap["data"]["u"] = k0
                sock = PacedSocket([json.dumps(snap)] + all_frames[venue][k0:], rate, t0, handed[venue], start_index=k0, prefix=1)
            sockets[venue] = sock
            socket_history[venue].append(sock)
            return sock

        def build_trade_socket(venue):
            symbol = paper_holder["paper"].service.symbols[venue]
            frames = binance_trade_frames(symbol, n_trades) if venue == "BINANCE" else bybit_trade_frames(symbol, n_trades)
            if venue in trade_sockets:                                # a reconnect would replay the schedule from the start: not expected; counted by the trade stats if it happens
                frames = []
            sock = PacedSocket(frames, TRADE_RATE, t0, [])
            trade_sockets.setdefault(venue, sock)
            return sock

        def connector(venue, url):
            if venue == "BINANCE" and "@trade" in url and TRADE_RATE > 0:
                return build_trade_socket("BINANCE")
            if venue == "BINANCE" and "depth" in url:
                return build_book_socket("BINANCE")
            if venue == "BYBIT":
                return BybitSocket(lambda: build_book_socket("BYBIT"), (lambda: build_trade_socket("BYBIT")) if TRADE_RATE > 0 else None)
            return IdleSocket()

        paper = LivePaperSession(CONFIG, Path(directory) / "live", "stress", settings, websocket_connector=connector, http_getter=http_getter, tick_seconds=0.05,
                                 events_from_recording=EVENTS_FROM_RECORDING)
        if EVENTS_FROM_RECORDING:                                          # the one-off end-of-session rebuild, off the trading path: timed for the report
            rebuild = paper._events_from_recording

            def timed_rebuild(*a, **k):
                start = time.perf_counter()
                PHASE_NS["rebuild_start"] = time.perf_counter_ns()
                try:
                    return rebuild(*a, **k)
                finally:
                    PHASE_NS["rebuild_end"] = time.perf_counter_ns()
                    REBUILD_S.append(round(time.perf_counter() - start, 3))
            paper._events_from_recording = timed_rebuild
        finalize = paper.finalize                                          # stamps only: which end-of-session step each collector pause falls in

        def stamped_finalize(*a, **k):
            PHASE_NS["finalize_start"] = time.perf_counter_ns()
            try:
                return finalize(*a, **k)
            finally:
                PHASE_NS["finalize_end"] = time.perf_counter_ns()
        paper.finalize = stamped_finalize
        paper_holder["paper"] = paper
        if PREFILL_WINDOWS:
            import random
            rnd, monitor = random.Random(7), paper.service.time_monitor
            for venue in ("BINANCE", "BYBIT", "OKX"):                     # three venues, as the rec3v recorder: OKX is a window only (no stream here)
                stats = monitor._venues.get(venue) or monitor._venues.setdefault(venue, monitor._new_stats())
                for _ in range(PREFILL_WINDOWS):
                    stats.latency_window_ns.append(rnd.randint(100_000, 900_000_000))
        rotations: list[tuple[int, int]] = []                              # (start, duration) of each part close on the feed path, perf_counter ns
        recorder = paper.service.recorder
        real_close = recorder._close_part

        def timed_close():
            start = time.perf_counter_ns()
            real_close()
            rotations.append((start, time.perf_counter_ns() - start))
        recorder._close_part = timed_close
        if NULL_SINK:
            if IO_THREAD:
                raise SystemExit("--sink null swaps the recorder's handles: not with --io-thread on")
            if DURABLE:
                raise SystemExit("--sink null needs --durable off (a null handle has no file to fsync)")
            real_open = recorder._open_part

            def null_open(now_ns):
                real_open(now_ns)
                for name in ("_wire_handle", "_canonical_handle", "_trade_handle", "_trace_handle", "_quarantine_handle"):
                    getattr(recorder, name).close()
                    setattr(recorder, name, _NullSink())
                recorder._raw_writer._handle.close()
                recorder._raw_writer._handle = _NullSink()
            recorder._open_part = null_open
            if recorder._raw_writer is not None:                           # a part already open: swap its handles too
                for name in ("_wire_handle", "_canonical_handle", "_trade_handle", "_trace_handle", "_quarantine_handle"):
                    getattr(recorder, name).close()
                    setattr(recorder, name, _NullSink())
                recorder._raw_writer._handle.close()
                recorder._raw_writer._handle = _NullSink()
        worker_phases: list[tuple[str, int, int]] = []                     # (phase, start ns, end ns) of the close worker's steps: which of them lines up with a lag after a close
        def phase_timer(name, fn):
            def timed(*a, **k):
                start = time.perf_counter_ns()
                try:
                    return fn(*a, **k)
                finally:
                    worker_phases.append((name, start, time.perf_counter_ns()))
            return timed
        if CLOSE_WORKER or IO_THREAD:
            for name in ("_finish_part", "_line_count_fast", "_file_sha256", "_write_part_manifest"):
                setattr(recorder, name, phase_timer(name, getattr(recorder, name)))
            if recorder.health_finish is not None:
                recorder.health_finish = phase_timer("health_finish", recorder.health_finish)
            if recorder._raw_writer is not None:
                raw_cls = type(recorder._raw_writer)
                if not getattr(raw_cls.finish_close, "_stress_timed", False):
                    raw_cls.finish_close = phase_timer("raw_finish_close", raw_cls.finish_close)
                    raw_cls.finish_close._stress_timed = True
        proc_ns: dict[str, list[int]] = {"BINANCE": [], "BYBIT": []}
        e2e_ns: dict[str, list[int]] = {"BINANCE": [], "BYBIT": []}      # ground truth: the frame's SCHEDULED arrival to the end of its processing, independent of the service's own stamps
        e2e_end: dict[str, list[int]] = {"BINANCE": [], "BYBIT": []}      # when each of those frames finished (perf_counter ns): the rotation windows are cut on it
        real_on_event = paper._on_event

        def timed_on_event(event, book, state, accepted):
            start = time.perf_counter_ns()
            real_on_event(event, book, state, accepted)
            end = time.perf_counter_ns()
            proc_ns[event.venue].append(end - start)
            index = event.sequence - (2 if event.venue == "BINANCE" else 1)       # the frame's index in the schedule (the REST snapshot and the Bybit snapshot sit at the start)
            if index >= 0 and t0[0] is not None:
                e2e_ns[event.venue].append(max(0, end - (t0[0] + int(index * 1e9 / rate))))
                e2e_end[event.venue].append(end)
        paper._on_event = timed_on_event                              # the service holds the bound method it was given at build time: re-point it
        paper.service.event_listener = timed_on_event
        if TRADE_RATE > 0:
            real_trade = paper.service._process_trade_frame

            def timed_trade(venue, url, frame, **kw):                 # one reader per venue, frames in order: the k-th processed frame is the k-th handed one
                start = time.perf_counter_ns()
                try:
                    return real_trade(venue, url, frame, **kw)
                finally:
                    end = time.perf_counter_ns()
                    trade_proc_ns[venue].append(end - start)
                    trade_end_ns[venue].append(end)
            paper.service._process_trade_frame = timed_trade
        ages: dict[str, list[int]] = {"BINANCE": [], "BYBIT": []}
        stale_seen = {"BINANCE": 0, "BYBIT": 0}

        async def sampler():
            while True:
                await asyncio.sleep(0.01)
                if len(sockets) < 2 or all(sk.i >= len(sk.frames) for sk in sockets.values()):
                    continue                                          # only while the burst is running: a stream that has ended is not a stale book
                now = time.time_ns()
                for venue, book in paper.service.books.items():
                    if book.last_receive_ts_ns is not None:
                        ages[venue].append(max(0, now - book.last_receive_ts_ns))
                    if book.state.value == "STALE":
                        stale_seen[venue] += 1

        async def stopper():
            while any(s.i < len(s.frames) for s in sockets.values()) or len(sockets) < 2:
                await asyncio.sleep(0.05)
            while TRADE_RATE > 0 and (len(trade_sockets) < 2 or any(s.i < len(s.frames) for s in trade_sockets.values())):
                await asyncio.sleep(0.05)
            deadline = time.perf_counter() + max(60.0, seconds * 10)          # a backlog is given time to drain: frames still unprocessed at the deadline are reported as dropped
            while time.perf_counter() < deadline and (any(paper.service.stats[v].book_stream_frames + paper.service.arrival_stats.get(v, {}).get("backlog_frames_discarded", 0) < sum(x.i for x in socket_history[v]) for v in sockets)
                                                      or any(len(trade_end_ns[v]) < s.i for v, s in trade_sockets.items())):
                await asyncio.sleep(0.05)
            if profiler is not None:
                profiler.disable()                                    # the profile covers the burst and its drain, not the shutdown summary
            paper.service.request_stop()                              # at once: after the last frame the feed is silent, and a silent feed is (rightly) a stale one

        gc_pauses, gc_timer = _collector_pauses()
        cpu0, wall0 = resource.getrusage(resource.RUSAGE_SELF), time.perf_counter()
        profiler = cProfile.Profile() if profile_seconds else None
        tasks = [asyncio.create_task(sampler()), asyncio.create_task(stopper())]
        if profiler is not None:
            profiler.enable()
        summary = await asyncio.wait_for(paper.run(), timeout=seconds * 10 + 120)
        wall = time.perf_counter() - wall0
        gc.callbacks.remove(gc_timer)
        cpu1 = resource.getrusage(resource.RUSAGE_SELF)
        for t in tasks:
            t.cancel()
        books = paper.service.books
        report = {"rate_per_s_per_venue": rate, "seconds": seconds, "frames_scheduled_per_venue": n, "wall_s": round(wall, 3), "venues": {}}
        for venue in ("BINANCE", "BYBIT"):
            stats, book, sock = paper.service.stats[venue], books[venue], sockets.get(venue)
            handed_total = sum(x.i for x in socket_history[venue])
            lag_all = [v for x in socket_history[venue] for v in x.lag]
            discarded = paper.service.arrival_stats.get(venue, {}).get("backlog_frames_discarded", 0)
            report["venues"][venue] = {
                "connections": connections[venue], "frames_handed": handed_total, "book_stream_frames": stats.book_stream_frames, "canonical_events": stats.canonical_events,
                "backlog_frames_discarded": discarded, "dropped_frames": handed_total - stats.book_stream_frames - discarded, "normalization_errors": stats.normalization_errors,
                "processing_ms": {"n": len(proc_ns[venue]), "p50": percentile(proc_ns[venue], 0.5), "p99": percentile(proc_ns[venue], 0.99), "max": percentile(proc_ns[venue], 1.0)},
                "end_to_end_lag_ms": {"n": len(e2e_ns[venue]), "p50": percentile(e2e_ns[venue], 0.5), "p99": percentile(e2e_ns[venue], 0.99), "max": percentile(e2e_ns[venue], 1.0)},
                "arrival_stats": dict(paper.service.arrival_stats.get(venue, {})),
                "harness_lag_ms": {"p50": percentile(lag_all, 0.5), "p99": percentile(lag_all, 0.99), "max": percentile(lag_all, 1.0)},
                "book_age_ms": {"n": len(ages[venue]), "p50": percentile(ages[venue], 0.5), "p99": percentile(ages[venue], 0.99), "max": percentile(ages[venue], 1.0)},
                "stale_book_transitions": book.stats.stale_transitions, "stale_samples": stale_seen[venue], "gaps": book.stats.gaps, "out_of_order": book.stats.out_of_order, "duplicates": book.stats.duplicates,
                "resyncs": book.stats.resyncs, "book_state_at_end": book.state.value, "reconnects": getattr(stats, "book_reconnects", None),
            }
        closes = rotations[:-1]                                           # the last close is the session's own end, after the burst
        inside, outside = [], []
        for venue in ("BINANCE", "BYBIT"):
            for lag, end in zip(e2e_ns[venue], e2e_end[venue]):
                (inside if any(start <= end <= start + 1_000_000_000 for start, _ in closes) else outside).append(lag)
        report["rotation"] = {"part_mb": ROTATE_MB, "health_block": HEALTH_BLOCK, "prefilled_windows": PREFILL_WINDOWS, "close_worker": CLOSE_WORKER, "io_thread": IO_THREAD, "part_closes_during_burst": len(closes),
                              "close_on_feed_path_ms": {"p50": percentile([d for _, d in closes], 0.5), "max": percentile([d for _, d in closes], 1.0)},
                              "end_to_end_lag_ms_in_the_second_after_a_close": {"n": len(inside), "p50": percentile(inside, 0.5), "p99": percentile(inside, 0.99), "max": percentile(inside, 1.0)},
                              "end_to_end_lag_ms_elsewhere": {"n": len(outside), "p50": percentile(outside, 0.5), "p99": percentile(outside, 0.99), "max": percentile(outside, 1.0)},
                              "parts_written": recorder.part_number}
        by_second: dict[int, int] = {}                                    # the worst book lag per second of the burst (when a lag builds, and whether it follows a close)
        for venue in ("BINANCE", "BYBIT"):
            for lag, end in zip(e2e_ns[venue], e2e_end[venue]):
                sec = int((end - t0[0]) // 1_000_000_000)
                by_second[sec] = max(by_second.get(sec, 0), lag)
        report["rotation"]["book_lag_max_ms_by_second"] = [round(by_second.get(k, 0) / 1e6, 1) for k in range(max(by_second) + 1)] if by_second else []
        report["gc_pauses"] = {f"gen{g}": {"n": len(v), "total_ms": round(sum(d for _, d in v) / 1e6, 1), "max_ms": round(max((d for _, d in v), default=0) / 1e6, 1),
                                           "at_second_ms": [[round((st - t0[0]) / 1e9, 2), round(d / 1e6, 1)] for st, d in v if d > 20_000_000]}
                               for g, v in gc_pauses.items()}

        def phase_of(st):
            if st < PHASE_NS.get("finalize_start", float("inf")):
                return "session"
            if "rebuild_start" in PHASE_NS and PHASE_NS["rebuild_start"] <= st < PHASE_NS["rebuild_end"]:
                return "rebuild"
            return "finalize_other" if st < PHASE_NS.get("finalize_end", float("inf")) else "after_finalize"
        by_phase: dict = {}
        for st, d in gc_pauses[2]:
            by_phase.setdefault(phase_of(st), []).append(d)
        report["gc_gen2_by_phase"] = {k: {"n": len(v), "total_ms": round(sum(v) / 1e6, 1), "max_ms": round(max(v) / 1e6, 1)} for k, v in by_phase.items()}
        report["phase_at_second"] = {k: round((v - t0[0]) / 1e9, 3) for k, v in sorted(PHASE_NS.items(), key=lambda kv: kv[1])}
        report["rotation"]["worker_phases_s"] = [[n, round((a - t0[0]) / 1e9, 3), round((b - a) / 1e6, 1)] for n, a, b in worker_phases if b - a > 5_000_000 or n == "_finish_part"]
        report["rotation"]["close_at_second"] = [round((start - t0[0]) / 1e9, 2) for start, _ in closes]
        if TRADE_RATE > 0:
            report["trades"] = {"rate_per_s_per_venue": TRADE_RATE, "frames_scheduled_per_venue": n_trades, "venues": {}}
            for venue in ("BINANCE", "BYBIT"):
                sock, stats = trade_sockets.get(venue), paper.service.stats[venue]
                sched = sock.sched if sock is not None else []
                lag = [max(0, end - target) for end, target in zip(trade_end_ns[venue], sched)]
                report["trades"]["venues"][venue] = {
                    "frames_handed": 0 if sock is None else sock.i, "frames_processed": len(trade_end_ns[venue]), "trade_connections": stats.trade_connections,
                    "trade_normalization_errors": stats.trade_normalization_errors, "invalid_trades": stats.invalid_trades,
                    "processing_ms": {"n": len(trade_proc_ns[venue]), "p50": percentile(trade_proc_ns[venue], 0.5), "p99": percentile(trade_proc_ns[venue], 0.99), "max": percentile(trade_proc_ns[venue], 1.0)},
                    "end_to_end_lag_ms": {"n": len(lag), "p50": percentile(lag, 0.5), "p99": percentile(lag, 0.99), "max": percentile(lag, 1.0)},
                    "arrival_stats": dict(paper.service.trade_arrival_stats.get(venue, {})),
                }
        report["book_gate_suspended_at_end"] = bool(paper.service.book_gate.suspended)
        report["session_events_processed"] = paper.session.events_processed
        cpu = (cpu1.ru_utime - cpu0.ru_utime) + (cpu1.ru_stime - cpu0.ru_stime)
        report["cpu"] = {"user_plus_system_s": round(cpu, 3), "share_of_one_core": round(cpu / wall, 3), "max_rss_mb": round(cpu1.ru_maxrss / (1024 * 1024 if sys.platform == "darwin" else 1024), 1)}
        if profiler is not None:
            buf = io.StringIO()
            stats = pstats.Stats(profiler, stream=buf)
            stats.sort_stats("tottime").print_stats(18)
            report["where_the_time_goes"] = {"by_own_time_top18": [l[:170] for l in buf.getvalue().splitlines() if l.strip()][:30]}
            buf2 = io.StringIO()
            pstats.Stats(profiler, stream=buf2).sort_stats("cumulative").print_stats("live_feed|session|orderbook|adapters|paper_live|book_gate|time_integrity|strategy", 14)
            report["where_the_time_goes"]["by_cumulative_time_core_modules"] = [l[:170] for l in buf2.getvalue().splitlines() if l.strip()][:24]
            report["where_the_time_goes"]["stage_split"] = stage_split(profiler)
        return report


# ---- Concurrency order of 12 Dec, C1: a recorded burst at real speed against a stand-in venue ------------------------------------------------------------------------------------------------------
# Nothing here leaves the host: the market frames come from a recording, the order requests go through the REAL testnet transports (so each request makes the round trips the live adapter makes) into
# `stand_in_venue`'s http function, which never opens a socket, and the private streams read that same function's messages. Fills are INJECTED: mechanics only, no profit or loss is read.
# Reply delays, ms, per exchange (p1, p50, p90, p99, max): the Tokyo host, kept-alive REST to the PUBLIC time endpoints, 424 requests each, 25 Nov
# (out/integration/k1_okx_live_check/vm1h_fetched/clock_probe_vm.json). NOT order-acknowledgement times: no mainnet order was ever sent, and the testnets (80 to 280 ms) are not representative.
REPLY_MS = {"BINANCE": (3.5, 3.906, 4.776, 14.467, 16.146), "BYBIT": (5.058, 7.28, 9.109, 18.31, 30.973), "OKX": (13.317, 18.686, 28.375, 37.531, 242.29)}
REPLY_Q = (0.01, 0.50, 0.90, 0.99, 1.0)


def draw_reply_ms(venue: str, u: float) -> float:
    """The reply delay at quantile `u` (0..1): straight lines between the measured quantiles; below p1 = p1."""
    values = REPLY_MS[venue]
    if u <= REPLY_Q[0]:
        return values[0]
    for k in range(1, len(REPLY_Q)):
        if u <= REPLY_Q[k]:
            return values[k - 1] + (values[k] - values[k - 1]) * (u - REPLY_Q[k - 1]) / (REPLY_Q[k] - REPLY_Q[k - 1])
    return values[-1]


def _fold(levels: dict, rows) -> None:
    for px, qty in rows:
        if float(qty) == 0.0:
            levels.pop(px, None)
        else:
            levels[px] = qty


def recorded_window(capture: Path, start_s: float, seconds: float) -> dict:
    """The recorded wire frames of [start_s, start_s + seconds) after the recording's first frame, per connection, with their offsets in ns, and both books as they stood at start_s (folded from the
    recording's own snapshots and deltas: recorded depth, nothing made up)."""
    import base64
    import gzip
    books = {"BINANCE": {"b": {}, "a": {}, "u": None, "last": None}, "BYBIT": {"b": {}, "a": {}, "u": None}}
    streams: dict[tuple[str, str], list[tuple[int, str]]] = {}
    origin, first = None, None
    for part in sorted(capture.glob("part-*")):
        path = part / "wire.jsonl"
        with (path.open(encoding="utf-8") if path.exists() else gzip.open(part / "wire.jsonl.gz", "rt", encoding="utf-8")) as handle:
            for line in handle:
                row = json.loads(line)
                ts, venue, channel, text = row["receive_ts_ns"], row["venue"], row["channel"], row["frame_data"]
                origin = ts if origin is None else origin
                offset = ts - origin - int(start_s * 1e9)
                if offset >= int(seconds * 1e9):
                    # the recording host's clock error: no frame can arrive before the exchange sent it, so the clock is moved until the fastest frame took 2 ms (ASSUMED floor); the arrival gaps are untouched
                    delays = [origin + int(start_s * 1e9) + at - int(m.group(1)) * 1_000_000 for (_, kind), rows in streams.items() if kind != "ticker_snapshot" for at, text in rows
                              if (m := re.search(r'"(?:E|ts)":(\d{13})', text))]
                    shift = max(0, 2_000_000 - min(delays))
                    return {"streams": streams, "books": books, "t0_ns": origin + int(start_s * 1e9) + shift, "clock_shift_ms": shift / 1e6}
                if str(row.get("frame_encoding", "")).upper().startswith("BASE64"):
                    text = base64.b64decode(text).decode("utf-8")
                kind = ("book" if channel.startswith(("orderbook.", "depth")) else "rest" if channel == "rest-depth-snapshot" else "trade" if channel.startswith(("trade", "publicTrade")) else "deriv")
                if offset >= 0:
                    if kind == "rest":
                        raise SystemExit(f"the recording reconnected inside the window (at {(ts - origin) / 1e9:.0f} s): choose another window")
                    if '"op":"subscribe"' not in text:
                        streams.setdefault((venue, kind), []).append((offset, text))
                    continue
                book = books[venue]
                if kind == "rest":
                    snap = json.loads(text)
                    book["b"], book["a"], book["u"] = dict(map(tuple, snap["bids"])), dict(map(tuple, snap["asks"])), snap["lastUpdateId"]
                elif kind == "book" and venue == "BINANCE":
                    msg = json.loads(text)
                    if book["u"] is not None and msg["u"] >= book["u"]:
                        _fold(book["b"], msg["b"]), _fold(book["a"], msg["a"])
                        book["u"], book["last"] = msg["u"], text
                elif kind == "book" and '"topic"' in text:
                    msg = json.loads(text)
                    if msg["type"] == "snapshot":
                        book["b"], book["a"] = {}, {}
                    _fold(book["b"], msg["data"]["b"]), _fold(book["a"], msg["data"]["a"])
                    book["u"], book["shape"] = msg["data"]["u"], msg
                elif kind == "deriv" and venue == "BYBIT" and '"snapshot"' in text[:90]:
                    streams[("BYBIT", "ticker_snapshot")] = [(0, text)]
    raise SystemExit("the recording ends before the window does")


MARK_NS = 60_000_000_000                                                   # one prepared book a minute: a reconnection folds at most a minute of frames


def book_at(window: dict, venue: str, offset: int, marks=()) -> tuple[dict, int]:
    """The recorded book at `offset` ns into the window and the index of the first frame after it, folded from the nearest of the `marks` (without them: from the window's start)."""
    rows = window["streams"][(venue, "book")]
    book, k = marks[min(offset // MARK_NS, len(marks) - 1)] if marks else (window["books"][venue], 0)
    book = {"b": dict(book["b"]), "a": dict(book["a"]), "u": book["u"], "last": book.get("last")}
    while offset and k < len(rows) and rows[k][0] <= offset:
        msg = json.loads(rows[k][1])
        data = msg.get("data") if venue == "BYBIT" else msg
        if data and "b" in data:                                           # else a control frame (subscription answer, pong)
            _fold(book["b"], data["b"]), _fold(book["a"], data["a"])
            book["u"], book["last"] = data["u"], rows[k][1]
        k += 1
    return book, k


def book_marks(window: dict, venue: str) -> list[tuple[dict, int]]:
    """F15 (31 Dec): the recorded books of a window, one a minute, prepared before the session starts. Folding from the beginning at a reconnection blocked the session's loop for over a second late in a long run."""
    marks: list[tuple[dict, int]] = []
    for at in range(0, window["streams"][(venue, "book")][-1][0] + 1, MARK_NS):
        marks.append(book_at(window, venue, at, marks))
    return marks


# The stand-in's own rule for a quote with --burst-fills prints (filled in full by the first recorded print at or through its price), as settings of the simulator: for the REPLAY half of C5 only (owner
# 14 Dec), so both halves fill by one rule and the check compares times, not fill models. Nothing ahead in the queue, no fill from the book alone, any print that reaches the price fills in full. Given
# with --set on a run; in no profile, and never for a profit figure: the number of fills is an upper bound.
SAME_FILL_RULE = {
    "maker.queue_stress_multiplier": 0.0, "maker.unknown_queue_model": "legacy", "maker.min_queue_ahead": 0.0, "maker.trade_fill_share": 1e6, "maker.fill_through_prints": True,
    "maker.participation_cap": False, "maker.opposite_cross_fills": False, "maker.opposite_cross_confirm_ms": 0.0, "maker.opposite_cross_cap_to_print": False,
}


def stand_in_venue(venue: str, *, rng, now_ns, touch: dict, log: list, plan: dict, settle_misses: int = 0, new_connection: bool = False):
    """One exchange as the platform sees it: `http` (an HttpCall for the real transports: sleeps half the reply delay, acts, sleeps the other half) and `connector` (for the real private stream client).
    Orders rest until the injected fills in `plan` end them. Every call is appended to `log` as {venue, method, path, id, start_ns, end_ns}. `settle_misses`: how many reads after a submit or amend do
    not show the order yet (each costs the transport its 0.2 s sleep); 0 = the venue shows it at once.
    `new_connection` (oms.persistent_http off): each request first opens its connection: the certificate store is loaded as the real client does it, then two more round trips (TCP, TLS 1.3), each drawn
    from the same reply delays. ASSUMED: no new-connection time was ever measured on the host; the exchange's own handshake work is not in it.
    `plan["prints"]` (instead of injected fills): [(venue time ns, "Buy" | "Sell" aggressor, price)], rising: a resting post-only order is filled in full by the first recorded print at or through its
    price (it is taken to be first in the queue: the times of the fills are real, their number is an upper bound). `plan["fill_share"]` under 1 (23 Dec): each such print fills it only with this chance, for a
    realistic number of fills with the same quoting."""
    import heapq
    import threading
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from urllib.parse import parse_qsl, urlparse

    orders: dict[str, dict] = {}
    due: list[tuple[int, int, str, float]] = []                # (venue time ns, n, order id, quantity): the injected fills not applied yet
    outbox: list[tuple[int, int, dict]] = []                   # (arrival at the host ns, n, message): the private stream
    lock, count, sent, wake = threading.Lock(), [0], [0], {"loop": None, "event": None}
    fills: list[dict] = []
    half = lambda: draw_reply_ms(venue, rng.random()) * 1e6 / 2

    def ring():
        if wake["loop"] is not None:
            wake["loop"].call_soon_threadsafe(wake["event"].set)

    def push(o: dict, t: int, last: float = 0.0):
        ms = str((t + touch["wall_minus_perf"]) // 1_000_000)
        if venue == "BYBIT":
            msg = {"topic": "order.linear", "creationTime": int(ms), "data": [{"category": "linear", "symbol": "SOLUSDT", "orderLinkId": o["id"], "orderId": o["venue_id"], "orderStatus": o["status"],
                   "rejectReason": "EC_NoError", "timeInForce": o["tif"], "cumExecQty": f"{o['cum']:g}", "avgPrice": o["avg"], "updatedTime": ms}]}
        else:
            msg = {"e": "ORDER_TRADE_UPDATE", "E": int(ms), "T": int(ms), "o": {"s": "SOLUSDT", "c": o["id"], "X": {"New": "NEW", "Filled": "FILLED", "PartiallyFilled": "PARTIALLY_FILLED",
                   "Cancelled": "EXPIRED" if o["tif"] == "IOC" else "CANCELED"}[o["status"]], "x": "TRADE" if last else "NEW", "f": o["tif"], "z": f"{o['cum']:g}", "l": f"{last:g}", "ap": o["avg"], "m": False,
                   "T": int(ms), "i": o["venue_id"]}}
        count[0] += 1
        arrival = t + int(half())
        heapq.heappush(outbox, (arrival, count[0], msg))
        return arrival

    def advance(t: int):
        prints = plan.get("prints") if plan["venue"] == venue else None
        while prints and plan["next_print"] < len(prints) and prints[plan["next_print"]][0] <= t:
            at, side, px = prints[plan["next_print"]]
            plan["next_print"] += 1
            for o in [o for o in orders.values() if o["status"] in ("New", "PartiallyFilled") and o["tif"] == "PostOnly"]:
                if side != o["side"] and (px <= float(o["px"]) if o["side"] == "Buy" else px >= float(o["px"])) and (plan.get("fill_share", 1.0) >= 1.0 or plan["fill_draw"].random() < plan["fill_share"]):
                    o["armed"] = "print"
                    fill(o, at, o["qty"] - o["cum"])
        while due and due[0][0] <= t:
            at, _, oid, qty = heapq.heappop(due)
            o = orders.get(oid)
            if o is None or o["status"] not in ("New", "PartiallyFilled"):
                plan["missed"] = plan.get("missed", 0) + 1         # the order had ended before the fill's time: no fill
                continue
            fill(o, at, min(qty, o["qty"] - o["cum"]))

    def fill(o: dict, at: int, qty: float):
        o["cum"], o["avg"] = o["cum"] + qty, o["px"]
        o["status"] = "Filled" if o["cum"] >= o["qty"] - 1e-9 else "PartiallyFilled"
        o["filled_at"] = at
        arrival = push(o, at, qty)
        fills.append({"venue": venue, "order_id": o["id"], "venue_fill_ns": at, "arrival_ns": arrival, "qty": qty, "kind": o.get("armed", "resting")})

    def inject(oid: str, at: int, qty: float, kind: str):
        count[0] += 1
        orders[oid]["armed"] = kind
        heapq.heappush(due, (int(at), count[0], oid, qty))
        ring()

    def arm(o: dict, t: int):
        """Which injected fill this new quote gets (drawn once, from the seeded generator): while the next request is in flight, or while it rests."""
        u = rng.random()
        o["plan"] = "in_flight" if u < plan["in_flight_share"] else "resting"
        if o["plan"] == "resting":
            inject(o["id"], t + int(rng.expovariate(1.0 / plan["resting_mean_s"]) * 1e9), o["qty"], "resting")

    def row(o: dict) -> dict:
        ms = str((o["t"] + touch["wall_minus_perf"]) // 1_000_000)
        return {"orderId": o["venue_id"], "orderLinkId": o["id"], "orderStatus": o["status"], "cumExecQty": f"{o['cum']:g}", "avgPrice": o["avg"], "price": o["px"], "updatedTime": ms, "rejectReason": "EC_NoError",
                "cancelType": "UNKNOWN", "qty": f"{o['qty']:g}"}

    def new_order(oid, side, qty, px, tif, t) -> dict:
        count[0] += 1
        o = orders[oid] = {"id": oid, "venue_id": str(1_000_000 + count[0]), "side": side, "qty": float(qty), "px": str(px), "tif": tif, "cum": 0.0, "avg": "0", "status": "New", "t": t, "born": t, "hidden": settle_misses}
        if tif == "IOC" or tif == "MARKET":
            best = touch.get((venue, "ask" if side.upper() == "BUY" else "bid"))
            o["cum"], o["avg"], o["status"] = o["qty"], str(best if best is not None else px), "Filled"
            push(o, t, o["qty"])
        else:
            push(o, t)
            if plan["venue"] == venue and "prints" not in plan:
                arm(o, t)
        return o

    def answer_bybit(method, path, q, t):
        ok = lambda result: (200, json.dumps({"retCode": 0, "retMsg": "OK", "result": result}))
        if path.endswith("/order/create"):
            o = new_order(q["orderLinkId"], q["side"], q["qty"], q.get("price", "0"), "IOC" if q.get("timeInForce") == "IOC" or q["orderType"] == "Market" else q["timeInForce"], t)
            return ok({"orderId": o["venue_id"], "orderLinkId": o["id"]})
        if path.endswith(("/order/amend", "/order/cancel")):
            o = orders.get(q["orderLinkId"])
            if o is None or o["status"] not in ("New", "PartiallyFilled"):
                return 200, json.dumps({"retCode": 110001, "retMsg": "order not exists or too late", "result": {}})
            o["t"] = t
            if path.endswith("cancel"):
                o["status"] = "Cancelled"
            else:
                o["px"], o["qty"], o["hidden"] = q["price"], float(q["qty"]), settle_misses
            push(o, t)
            return ok({"orderId": o["venue_id"], "orderLinkId": o["id"]})
        o = orders.get(q.get("orderLinkId"))
        if path.endswith("/execution/list"):
            return ok({"list": [{"isMaker": o["tif"] == "PostOnly", "execFee": "0", "feeCurrency": "USDT", "execQty": f"{o['cum']:g}", "execTime": "0"}] if o and o["cum"] else []})
        if path.endswith("/order/realtime"):
            if o is not None and o["hidden"] > 0:
                o["hidden"] -= 1
                return ok({"list": []})
            return ok({"list": [row(o)] if o else []})
        if path.endswith("/account/fee-rate"):
            return ok({"list": [{"symbol": "SOLUSDT", "makerFeeRate": touch["fees"][venue][0], "takerFeeRate": touch["fees"][venue][1]}]})
        return ok({"list": []})

    def answer_binance(method, path, q, t):
        back = lambda o: {"orderId": o["venue_id"], "clientOrderId": o["id"], "status": {"New": "NEW", "Filled": "FILLED", "PartiallyFilled": "PARTIALLY_FILLED", "Cancelled": "CANCELED"}[o["status"]],
                          "executedQty": f"{o['cum']:g}", "avgPrice": o["avg"], "price": o["px"], "timeInForce": o["tif"], "updateTime": (o["t"] + touch["wall_minus_perf"]) // 1_000_000}
        if path.endswith("listenKey"):
            return 200, json.dumps({"listenKey": "stand-in"})
        if path.endswith("commissionRate"):
            return 200, json.dumps({"symbol": "SOLUSDT", "makerCommissionRate": touch["fees"][venue][0], "takerCommissionRate": touch["fees"][venue][1]})
        if path.endswith("userTrades"):
            hit = next((o for o in orders.values() if o["venue_id"] == q.get("orderId")), None)
            return 200, json.dumps([{"maker": False, "commission": "0", "commissionAsset": "USDT", "qty": f"{hit['cum']:g}", "time": 0}] if hit else [])
        if path.endswith("/fapi/v1/order"):
            if method == "POST":
                return 200, json.dumps(back(new_order(q["newClientOrderId"], q["side"], q["quantity"], q.get("price", "0"), "MARKET" if q["type"] == "MARKET" else q["timeInForce"], t)))
            o = orders.get(q.get("origClientOrderId"))
            if o is None or (method != "GET" and o["status"] not in ("New", "PartiallyFilled")):
                return 400, json.dumps({"code": -2013 if method == "GET" else -2011, "msg": "Unknown order sent."})
            if method == "DELETE":
                o["status"], o["t"] = "Cancelled", t
                push(o, t)
            elif method == "PUT":
                o["px"], o["qty"], o["t"] = q["price"], float(q["quantity"]), t
                push(o, t)
            return 200, json.dumps(back(o))
        return 200, "[]"

    def http(method, url, headers, body, timeout):
        start = time.perf_counter_ns()
        parsed = urlparse(url)
        q = json.loads(body) if body else dict(parse_qsl(parsed.query))
        oid = q.get("orderLinkId") or q.get("newClientOrderId") or q.get("origClientOrderId") or ""
        opening = 0
        if new_connection:
            from crypto_stat_arb.testnet import verified_ssl_context
            verified_ssl_context()
            with lock:
                opening = int(sum(half() for _ in range(4)))
        with lock:
            out, back = int(half()), int(half())
            out += opening
            if method in ("POST", "PUT", "DELETE") and plan["venue"] == venue:
                o = orders.get(oid)
                if o is not None and o.get("plan") == "in_flight" and o["status"] == "New" and o.get("armed") is None:
                    inject(oid, start + int(rng.random() * 2 * (out + back)) - int(half()), o["qty"], "in_flight")          # the report lands while this request (and its read-back) is in flight
        time.sleep(out / 1e9)
        with lock:
            t = time.perf_counter_ns()
            advance(t)
            answer = (answer_bybit if venue == "BYBIT" else answer_binance)(method, parsed.path, q, t)
            ring()
        time.sleep(back / 1e9)
        log.append({"venue": venue, "method": method, "path": parsed.path.rsplit("/", 1)[-1], "id": oid, "tif": q.get("timeInForce"), "start_ns": start, "end_ns": time.perf_counter_ns()})
        return answer

    @asynccontextmanager
    async def connector(_venue, _url):
        replies: list[str] = []
        wake["loop"], wake["event"] = asyncio.get_running_loop(), asyncio.Event()

        async def send(message):
            op = json.loads(message).get("op")
            replies.append(json.dumps({"op": "pong" if op == "ping" else op, "success": True}))
            wake["event"].set()

        async def recv():
            while True:
                if replies:
                    return replies.pop(0)
                with lock:
                    now = time.perf_counter_ns()
                    advance(now)
                    if outbox and outbox[0][0] <= now:
                        sent[0] += 1
                        return json.dumps(heapq.heappop(outbox)[2])
                    ahead = plan["prints"][plan["next_print"]:plan["next_print"] + 1] if plan["venue"] == venue and "prints" in plan else ()
                    nxt = min([x[0][0] for x in (due, outbox, ahead) if x], default=None)
                    wake["event"].clear()
                try:
                    await asyncio.wait_for(wake["event"].wait(), None if nxt is None else max(0.0, (nxt - now) / 1e9))
                except asyncio.TimeoutError:
                    pass
        yield SimpleNamespace(send=send, recv=recv)
    return SimpleNamespace(http=http, connector=connector, orders=orders, fills=fills, plan=plan, sent=sent)


def _spread(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    o = sorted(values)
    at = lambda p: round(o[min(len(o) - 1, int(len(o) * p))] / 1e6, 3)
    return {"n": len(o), "p50": at(0.5), "p95": at(0.95), "p99": at(0.99), "max": round(o[-1] / 1e6, 3)}


async def burst_run(capture: Path, start_s: float, seconds: float, *, profile: str, overrides=(), seed: int = 12, in_flight_share: float = 0.5, resting_mean_s: float = 1.0, settle_misses: int = 0, fills: str = "injected", fill_share: float = 1.0) -> dict:
    """C1: the profile's own strategy in a real-order session (fake venues, in process), fed the recorded window at real speed."""
    import bisect
    import random
    from crypto_stat_arb.config import load_config
    from crypto_stat_arb.fees import Liquidity
    from crypto_stat_arb.private_stream import BinancePrivateStream, BybitPrivateStream
    from crypto_stat_arb.session import ExecutionMode
    from crypto_stat_arb.testnet import BinanceFuturesTestnetTransport, BybitV5LinearTestnetTransport, TestnetVenueAdapter
    from new_backtest.profiles import apply_overrides, apply_profile, load_profile
    from new_backtest.session_replay import SessionReplay, live_paper_setup

    window = recorded_window(capture, start_s, seconds)
    marks = {v: book_marks(window, v) for v in window["books"]}            # before the session and its clock: on a two-hour window this takes seconds
    columns = {key: ([x for _, x in stream], [at for at, _ in stream]) for key, stream in window["streams"].items()}        # split once: a new connection copies two plain lists
    doc = apply_overrides(load_profile(profile), list(overrides), "concurrency_12dec")
    day = time.strftime("%Y-%m-%d", time.gmtime(window["t0_ns"] / 1e9))
    bt_cfg = apply_profile(doc, pair="SOLUSDT", start_date=day, end_date=day, data_root="", output_dir="")
    bt_cfg.arb.max_position_base = 1.0
    setup = live_paper_setup(profile, list(overrides), "concurrency_12dec")
    with tempfile.TemporaryDirectory() as directory:
        cfg_file = Path(directory) / "cfg.json"
        cfg_file.write_text(json.dumps(SessionReplay(bt_cfg, doc).raw_config))
        cfg, _ = load_config(cfg_file)
        t0: list = [None]
        base = [time.perf_counter_ns() + 3_000_000_000]                    # the window starts 3 s after the session is built
        clock_ns = lambda: window["t0_ns"] + time.perf_counter_ns() - base[0]
        touch: dict = {"wall_minus_perf": window["t0_ns"] - base[0], "fees": {v: tuple(str(cfg.instruments.fee_schedule.raw_rate_bps(v, cfg.instrument_id, liq, None) / 10_000) for liq in (Liquidity.MAKER, Liquidity.TAKER))
                                                                              for v in cfg.venues}}
        log: list[dict] = []
        rng = {v: random.Random(f"{seed}:{v}") for v in cfg.venues}
        plan = {"venue": "BYBIT", "in_flight_share": in_flight_share, "resting_mean_s": resting_mean_s}
        venues = {v: stand_in_venue(v, rng=rng[v], now_ns=clock_ns, touch=touch, log=log, plan=plan, settle_misses=settle_misses, new_connection=not setup["persistent_http"]) for v in cfg.venues}
        symbols = {cfg.instrument_id: "SOLUSDT"}
        secret = memoryview(b"stand-in:stand-in")                          # not a key: the stand-in never checks it and nothing is sent anywhere
        adapters = {}
        for v, cls in (("BYBIT", BybitV5LinearTestnetTransport), ("BINANCE", BinanceFuturesTestnetTransport)):
            real = cls(symbols=symbols, http=venues[v].http, clock_ms=lambda: clock_ns() // 1_000_000)
            if v == "BINANCE":
                real.skip_ioc_fee_read = bool(cfg.operations.get("skip_ioc_fee_read"))
            adapters[v] = TestnetVenueAdapter(v, lambda request, real=real: real(request, secret), clock_ns=clock_ns)
        streams = [BybitPrivateStream(credentials=lambda: b"stand-in:stand-in", connector=venues["BYBIT"].connector, clock_ns=clock_ns),
                   BinancePrivateStream(credentials=lambda: b"stand-in:stand-in", connector=venues["BINANCE"].connector, http=lambda *a: (200, '{"listenKey": "stand-in"}'), clock_ns=clock_ns)]
        sockets: dict[tuple[str, str], list[PacedSocket]] = {}

        def position() -> int:
            return max(0, time.perf_counter_ns() - t0[0])

        snapshots: dict[str, dict] = {}
        done = {"BINANCE": 0, "BYBIT": 0}

        def paced(venue: str, kind: str, prefix: list[str], first: int) -> PacedSocket:
            texts, times = columns.get((venue, kind), ([], []))
            if (venue, kind) in sockets:
                sockets[(venue, kind)][-1].let_go()
            sock = PacedSocket(prefix + texts[first:], 0.0, t0, [], prefix=len(prefix), times=times[first:])
            if kind == "book":
                done[venue] = 0                                                  # frames processed from THIS connection
            sockets.setdefault((venue, kind), []).append(sock)
            return sock

        def build_book(venue: str) -> PacedSocket:
            book, first = book_at(window, venue, position() if (venue, "book") in sockets else 0, marks[venue])
            if venue == "BINANCE":
                snapshots[venue] = book
                return paced(venue, "book", [book["last"]], first)                  # the last recorded update before the snapshot: the venue's own continuity rule needs it
            shape = window["books"]["BYBIT"]["shape"]
            snap = {**shape, "type": "snapshot", "data": {**shape["data"], "u": book["u"], "b": sorted(book["b"].items(), key=lambda x: -float(x[0])), "a": sorted(book["a"].items(), key=lambda x: float(x[0]))}}
            return paced(venue, "book", [json.dumps(snap)], first)

        def build(venue: str, kind: str, prefix=()) -> PacedSocket:
            at = position() if (venue, kind) in sockets else 0
            return paced(venue, kind, list(prefix), bisect.bisect_left(columns.get((venue, kind), ([], []))[1], at))

        async def http_getter(url, timeout):
            await asyncio.sleep(0.01)
            while "BINANCE" not in snapshots:
                await asyncio.sleep(0.01)
            book = snapshots["BINANCE"]
            return json.dumps({"lastUpdateId": json.loads(book["last"])["U"], "bids": sorted(book["b"].items(), key=lambda x: -float(x[0]))[:1000], "asks": sorted(book["a"].items(), key=lambda x: float(x[0]))[:1000]}), clock_ns()

        def connector(venue, url):
            if venue == "BINANCE":
                return build("BINANCE", "trade") if "@trade" in url else build_book("BINANCE") if "depth" in url else build("BINANCE", "deriv")
            return BybitSocket(lambda: build_book("BYBIT"), lambda: build("BYBIT", "trade"), lambda: build("BYBIT", "deriv", [x for _, x in window["streams"].get(("BYBIT", "ticker_snapshot"), [])]))

        kwargs = dict(setup["session_kwargs"])
        limits = {k: v for k, v in (kwargs.get("session_limits") or {}).items() if k not in ("clock_offset", "verify_account", "tier_table", "account_tier_check", "margin_warning")}       # start-up account reads and the chrony gate: no account and no chrony here
        kwargs["session_limits"] = limits
        settings = LiveFeedSettings(udp_enabled=False, durable=True, trade_streams_enabled=True, binance_market="linear", bybit_market="linear", arrival_stamp=True, trade_arrival_stamp=True, derivative_streams_enabled=True)          # as the live command: trades on, fsync on
        paper = LivePaperSession(cfg_file, Path(directory) / "live", "burst", settings, websocket_connector=connector, http_getter=http_getter, clock_ns=clock_ns, execution_mode=ExecutionMode.VENUE_TESTNET,
                                 adapters=adapters, session_kwargs=kwargs, strategy_builder=setup["strategy_builder"], real_order_strategy=True, real_order_problems=setup["real_order_problems"],
                                 private_streams=streams, order_gateway=setup["order_gateway"], private_first=setup["private_first"], hedge_lag_cap=setup["hedge_lag_cap"])
        rows: dict[str, list[dict]] = {"HEDGE_CONTENTION": [], "ORDER_REQUEST_TIMING": []}
        sink = paper.session.timestamp_sink

        def keep(row):
            if row.get("record_type") in rows:
                if row["record_type"] == "HEDGE_CONTENTION":               # ground truth beside the process's own reading: frames due on the hedge venue's connection and not applied
                    socks, now = sockets.get((row["venue"], "book"), []), time.perf_counter_ns()
                    if socks:
                        sock = socks[-1]
                        due = bisect.bisect_right(sock.times, now - t0[0])
                        behind = [x for x in sock.times[max(0, done[row["venue"]] - sock.prefix):due]]
                        row = {**row, "true_queued_frames": len(behind), "true_lag_ns": now - t0[0] - behind[0] if behind else 0}
                rows[row["record_type"]].append(row)
            sink(row)
        paper.session.timestamp_sink = keep
        real_frame = paper.service._process_websocket_frame

        def counted(venue, *a, **k):
            try:
                return real_frame(venue, *a, **k)
            finally:
                done[venue] += 1
                finished.append((venue, len(sockets[(venue, "book")]) - 1, time.perf_counter_ns()))        # the connection by its number: plain values, which a memory clean-up does not walk
                book = paper.service.books[venue]
                sock = sockets[(venue, "book")][-1]
                if done[venue] % 250 == 0 and book.state.value == "VALID":      # burst_checks: the platform's book after exactly this many frames of this connection
                    top = lambda levels, back: tuple((float(p), float(q)) for p, q in sorted(levels.items(), reverse=back)[:50])
                    checkpoints.append((venue, done[venue], sock.frames, snapshots[venue] if venue == "BINANCE" else {"b": {}, "a": {}}, (top(book.bids, True), top(book.asks, False))))
                try:
                    touch[(venue, "bid")], touch[(venue, "ask")] = book.best_bid, book.best_ask
                except (ValueError, KeyError, IndexError):
                    pass
        paper.service._process_websocket_frame = counted
        real_decide, decisions = paper.session.on_event, []                # owner 12 Dec (additions, 1): each decision step: its time, and the book frames of the same venue / of any venue that already wait behind it

        def decide(event, *a, **k):
            waiting, seen, quotes, began = {v: len(b.queue) for v, b in paper.service._arrival.items()}, paper.service.book_feed_lag(hedge)["lag_ns"], len(paper.session.oms.plans), time.perf_counter_ns()
            try:
                return real_decide(event, *a, **k)
            finally:
                decisions.append((time.perf_counter_ns() - began, waiting.get(event.venue, 0), sum(waiting.values())))
                lags.append((began, seen or 0, len(paper.session.oms.plans) > quotes))
                flag = paper.session.feed_health.own_lag_active
                if flag != (flags[-1][1] if flags else False):
                    flags.append((began, flag))
        paper.session.on_event = decide
        checkpoints: list[tuple] = []
        hedge, lags, flags, finished = next(v for v in cfg.venues if v != plan["venue"]), [], [], []        # C2: per decision step the hedge venue's lag as the process reads it and whether it made a quote; today's own-lag flag; when each book frame was done
        handled: list[tuple[str, int, int]] = []                           # C5's inputs: each message's handling on the loop (kind, start, end); a handler inside another one is part of it
        inside = [False]

        def timed_handler(owner, name, kind):
            real_handler = getattr(owner, name)

            def timed(*a, **k):
                if inside[0]:
                    return real_handler(*a, **k)
                inside[0], began = True, time.perf_counter_ns()
                try:
                    return real_handler(*a, **k)
                finally:
                    handled.append((kind, began, time.perf_counter_ns()))
                    inside[0] = False
            setattr(owner, name, timed)
        for owner, name, kind in ((paper.service, "_process_websocket_frame", "book"), (paper.service, "_process_trade_frame", "trade"), (paper.service, "_process_derivative_frame", "derivative"),
                                  (paper.session, "on_private_stream_message", "report"), (paper.session, "tick", "timer"), (paper.session, "on_gateway_reply", "reply")):
            timed_handler(owner, name, kind)
        wall_start = time.perf_counter_ns()
        base[0] = wall_start + 500_000_000
        t0[0], touch["wall_minus_perf"] = base[0], window["t0_ns"] - base[0]
        if fills == "prints":                                              # C5's like-for-like run: a fill comes when a recorded Bybit print goes through the quote, its report about when the print itself arrives
            one_way = int(draw_reply_ms("BYBIT", 0.5) * 1e6 / 2)
            plan.update(fill_share=fill_share, fill_draw=random.Random(f"{seed}:fills"), next_print=0, prints=[(t0[0] + at - one_way, x["S"], float(x["p"])) for at, text in window["streams"].get(("BYBIT", "trade"), []) for x in json.loads(text).get("data", ()) if isinstance(x, dict) and "S" in x])

        async def stopper():
            await asyncio.sleep((t0[0] - time.perf_counter_ns()) / 1e9 + seconds)
            paper.request_graceful_stop() if hasattr(paper, "request_graceful_stop") else paper.service.request_stop()
        stop_task = asyncio.create_task(stopper())
        cpu0 = resource.getrusage(resource.RUSAGE_SELF)
        gc_pauses, gc_timer = _collector_pauses()
        summary = await asyncio.wait_for(paper.run(), timeout=seconds + 180)
        gc.callbacks.remove(gc_timer)
        cpu1 = resource.getrusage(resource.RUSAGE_SELF)
        stop_task.cancel()
        report = burst_report(paper, window, venues, log, rows, t0[0], seconds)
        report["host_ms"] = host_times([x for x in handled if x[1] >= t0[0]], log, rows["ORDER_REQUEST_TIMING"], gc_pauses[2])
        report["session"] = {"status": summary.get("status"), "restart": paper.restart_summary(), "book_connections": {v: len(sockets.get((v, "book"), [])) for v in ("BINANCE", "BYBIT")},
                             "missed_fill_plans": plan.get("missed", 0), "limit_blocks": dict(paper.session.limit_blocks), "kill_switch": str(getattr(paper.session, "kill_reason", None))}
        report["checks"] = burst_checks(paper, venues, checkpoints, {v: x.sent[0] for v, x in venues.items()})
        total = sum(d for d, _, _ in decisions)
        report["decision_steps"] = {"n": len(decisions), "total_ms": round(total / 1e6, 1), "stage_ns": {k: v for k, v in (paper.session.stage_timer.report() if hasattr(paper.session.stage_timer, "report") else {}).items() if k in ("feed_to_strategy_ns", "strategy_eval_ns")},
                                    **{name: {"n": len(x), "share_of_steps": round(len(x) / max(1, len(decisions)), 5), "ms": round(sum(x) / 1e6, 1), "share_of_time": round(sum(x) / max(1, total), 5)}
                                       for name, x in (("a frame of the same book waits", [d for d, same, _ in decisions if same]), ("a frame of any book waits", [d for d, _, anyb in decisions if anyb]))}}
        report["arrival"] = {"book": {v: dict(x) for v, x in paper.service.arrival_stats.items()}, "trade": {v: dict(x) for v, x in paper.service.trade_arrival_stats.items()}}
        report["hedge_lag_cap"] = summary.get("hedge_lag_cap")
        report["own_lag"] = own_lag_table(paper, venues[plan["venue"]].orders, venues[plan["venue"]].fills, lags, flags, [(sockets[(v, "book")][n], at) for v, n, at in finished if v == hedge], t0[0], hedge)
        report["quote_withdrawals"] = dict(Counter(str(e.get("reason")) for e in paper.session.ledger.events if e["event_type"] in ("QUOTE_WITHDRAWN", "QUOTE_URGENT_CANCEL")))
        report["cpu_share_of_one_core"] = round(((cpu1.ru_utime - cpu0.ru_utime) + (cpu1.ru_stime - cpu0.ru_stime)) / ((time.perf_counter_ns() - wall_start) / 1e9), 3)
        report["run"] = {"profile": profile, "overrides": list(overrides), "seed": seed, "capture": str(capture), "start_s": start_s, "seconds": seconds, "in_flight_share": in_flight_share,
                         "resting_mean_s": resting_mean_s, "settle_misses": settle_misses, "fills": fills, "fill_share": fill_share, "recording_clock_shift_ms": window["clock_shift_ms"], "reply_ms_p1_p50_p90_p99_max": REPLY_MS, "switch_interval_s": sys.getswitchinterval()}
        report["events"] = {k: sum(1 for e in paper.session.ledger.events if e["event_type"] == k) for k in sorted({e["event_type"] for e in paper.session.ledger.events})}
        return report


OWN_LAG_MS = (1, 2, 5, 10, 20, 50, 100)                                    # the owner's values for feed_health.own_lag_ms (12 Dec, C2 b); 100 is v1_20's. All ASSUMED


def own_lag_table(paper, orders: dict, fills: list, lags: list, flags: list, finished: list, t0: int, hedge: str) -> dict:
    """C2 (revised 12 Dec): what today's own-lag flag saw in this run, and for each value of own_lag_ms what the rule on the hedge venue's lag would have touched. A COUNT over a run in which the rule did not act
    (a rule that acts changes what follows: the runs with the action on show that). The lag at a fill is the harness's own: how long the oldest frame due on the hedge venue's connection and not done had waited."""
    import bisect
    done: dict[int, tuple] = {}
    for sock, at in finished:
        done.setdefault(id(sock), (sock, []))[1].append(at)

    def behind(at: int) -> int:
        """The hedge venue's true lag at `at`."""
        worst = 0
        for sock, ends in done.values():
            n = bisect.bisect_right(ends, at) - sock.prefix                # frames of this connection done by then
            if 0 <= n < len(sock.times) and t0 + sock.times[n] <= at and (n < len(ends) - sock.prefix):
                worst = max(worst, at - t0 - sock.times[n])
        return worst
    reach = int(REPLY_MS["BYBIT"][1] * 1e6 / 2)                            # a withdrawal sent this long before the fill still reaches the exchange first (half the median reply)
    at_fill = [(f["venue_fill_ns"], behind(f["venue_fill_ns"]), behind(f["venue_fill_ns"] - reach)) for f in fills]
    steps = [x for x in lags if x[0] >= t0]
    quotes = [(o["born"], o["filled_at"] if o["status"] == "Filled" else o["t"] if o["status"] == "Cancelled" else 2 ** 62) for o in orders.values() if o["tif"] == "PostOnly"]
    flagged = lambda at: bool(flags) and (k := bisect.bisect_right([x[0] for x in flags], at)) > 0 and flags[k - 1][1]
    report, table = paper.session.feed_health.report(), {}
    for ms in OWN_LAG_MS:
        over = [x for x in steps if x[1] > ms * 1e6]
        when = [x[0] for x in over]
        table[ms] = {"decision_steps_held": len(over), "share_of_steps": round(len(over) / max(1, len(steps)), 4), "new_quotes_missed_that_passed_every_check": sum(x[2] for x in over),
                     "resting_quotes_withdrawn": sum(bisect.bisect_left(when, a) < bisect.bisect_left(when, b) for a, b in quotes),
                     "fills_while_behind": sum(x[1] > ms * 1e6 for x in at_fill), "of_those_a_withdrawal_could_have_been_in_time": sum(x[1] > ms * 1e6 and x[2] > ms * 1e6 for x in at_fill)}
    return {"hedge_venue": hedge, "decision_steps": len(steps), "new_quotes": sum(x[2] for x in steps), "resting_quotes": len(quotes), "fills": len(fills), "limits_status": "ASSUMED", "by_own_lag_ms": table,
            "hedge_venue_lag_at_the_fill_ms": _spread([x[1] for x in at_fill]), "hedge_venue_lag_read_at_decisions_ms": _spread([x[1] for x in steps]),
            "flag_of_this_run": {"own_lag_ms": paper.session.feed_health.policy.own_lag_ns / 1e6, "action": paper.session._feed_health_cfg["actions"]["own_lag"], "episodes": report["own_lag_episodes"],
                                 "messages_over": sum(f["own_lag_events"] for f in report["feeds"].values()), "max_ms": {k: f["own_lag_max_ms"] for k, f in report["feeds"].items()},
                                 "fills_arrived_while_the_flag_was_up": sum(flagged(f["arrival_ns"]) for f in fills), "counters": dict(paper.session.feed_health_counters)}}


def _collector_pauses() -> tuple[dict, object]:
    """From now on every collector pause (start ns, duration ns) per generation: the spikes that follow no close; and the callback, to take out of gc.callbacks at the end."""
    pauses: dict[int, list] = {0: [], 1: [], 2: []}
    began = [0]

    def timer(phase, info):
        if phase == "start":
            began[0] = time.perf_counter_ns()
        else:
            pauses[info["generation"]].append((began[0], time.perf_counter_ns() - began[0]))
    gc.callbacks.append(timer)
    return pauses, timer


def host_times(handled: list, log: list, requests: list, pauses: list = ()) -> dict:
    """The numbers timing.host_queue takes, from one burst: per message kind the handling time of one that sends no order; per sort of request, from the messages that sent one
    request and no other, [the time before it, the time after it] (requests' own time taken out of each; a hedge after a question: from the question's answer); per venue and action how long a request took. Sorted values each (every one, or 1001 quantiles at equal steps). `stages`: the first
    three again for five equal shares of the quotes the run sent (14 Dec: handling an order grows with the session)."""
    import bisect
    pauses = sorted(pauses)                                                # 14 Dec: the long memory clean-ups (start, took): rows of their own, taken out of the time they fell in
    fell = [p[0] for p in pauses]
    paused = lambda a, b: sum(p[1] for p in pauses[bisect.bisect_left(fell, a):bisect.bisect_left(fell, b)])

    def grid(v):                                                           # 13 Dec: 21 points stretched the top 5% in a line up to the largest value and doubled the mean; every value, or 1001 points
        n = min(len(v), 1001)
        return None if n < 2 else [round(v[round((len(v) - 1) * k / (n - 1))] / 1e6, 4) for k in range(n)]
    made = lambda r: r["start_ns"] - (r.get("queue_wait_ns", 0) + r.get("worker_start_wait_ns", 0) if not r["blocked_ns"] else 0)            # 14 Dec: through the gateway it may leave while a later message is in hand
    requests = sorted(requests, key=made)
    starts = [made(r) for r in requests]
    quotes = sorted(r["start_ns"] for r in requests if r["venue"] == "BYBIT" and r["action"] == "SUBMIT")                # this harness quotes on Bybit only: one per plan

    asked = sorted((r["end_ns"] + r["reply_to_loop_ns"], r["action"] if r["action"] != "SUBMIT" else "QUOTE" if r["lane"] == "quote" else "HEDGE", r["end_ns"]) for r in requests if "reply_to_loop_ns" in r)
    at, back_at = [x[0] for x in asked], [x[2] for x in asked]

    def named(row: tuple) -> tuple:                                        # 14 Dec: an answer that came through the gateway, by what was asked: booking a hedge takes far longer than noting a quote
        i = bisect.bisect_right(at, row[1]) - 1
        return row if row[0] != "reply" or i < 0 else ("reply_" + {"REPLACE": "amend"}.get(asked[i][1], asked[i][1].lower()), *row[1:])
    began = [row[1] for row in handled]
    turns = []                                                             # (answer handled at, the time of the other messages taken up after the one in hand when it came); in hand at all, or it did not wait
    for row in handled:
        i = bisect.bisect_right(at, row[1]) - 1
        if row[0] == "reply" and i >= 0:
            back = back_at[i]
            j = bisect.bisect_right(began, back) - 1
            turns.append((row[1], sum(x[2] - x[1] for x in handled[j + 1:bisect.bisect_left(began, row[1])] if x[0] != "reply") if j >= 0 and handled[j][2] > back else 0))
    handled = [named(row) for row in handled]

    def lists(part: list) -> dict:
        service: dict[str, list] = {}
        pairs: dict[str, list] = {}
        several = 0
        for kind, began, ended in part:
            mine = requests[bisect.bisect_left(starts, began):bisect.bisect_right(starts, ended)]
            own = ended - began - sum(r["blocked_ns"] for r in mine) - paused(began, ended) + sum(paused(r["start_ns"], r["end_ns"]) for r in mine if r["blocked_ns"])
            orders = [r for r in mine if r["action"] != "QUERY"]
            if not mine:
                service.setdefault(kind, []).append(own)
                continue
            if not orders:                                                  # questions only (one made while an answer is handled: that answer's handling is in it, so it is not listed)
                if len(mine) == 1 and not kind.startswith("reply"):
                    before = made(mine[0]) - began - paused(began, made(mine[0]))
                    pairs.setdefault("ask", []).append([round(before / 1e6, 4), round((own - before) / 1e6, 4)])
                continue
            if len(orders) > 1 or mine[-1] is not orders[0]:
                several += 1
                continue
            r, asked_first = orders[0], mine[:-1]
            sort = {"CANCEL": "cancel", "REPLACE": "amend"}.get(r["action"], "quote" if r["venue"] == "BYBIT" else "hedge_asked" if asked_first or kind.startswith("reply") else "hedge")
            if asked_first and sort != "hedge_asked":
                several += 1
                continue
            before = made(r) - began - sum(x["blocked_ns"] for x in asked_first) - paused(began, made(r)) + sum(paused(x["start_ns"], x["end_ns"]) for x in asked_first if x["blocked_ns"])
            skipped = made(asked_first[0]) - began - paused(began, made(asked_first[0])) if asked_first else 0             # the message's own time up to the question belongs to the question
            pairs.setdefault(sort, []).append([round((before - skipped) / 1e6, 4), round((own - before) / 1e6, 4)])
        waits = [took for t, took in turns if part and part[0][1] <= t <= part[-1][1]]
        if waits:
            service["reply_turn"] = waits
        return {"service_ms": {k: {"n": len(v), "mean": round(sum(v) / len(v) / 1e6, 4), "quantiles": grid(sorted(v))} for k, v in sorted(service.items())},
                "request_ms": dict(sorted(pairs.items())), "messages_with_more_than_one_request": several}
    reply: dict[str, dict] = {}
    fills_read = {v: sorted(x["start_ns"] for x in log if x["venue"] == v and x["path"] in ("list", "userTrades")) for v in ("BYBIT", "BINANCE")}              # 14 Dec: a question that finds a fill also reads the trade list
    for r in requests:
        fill = r["action"] == "QUERY" and any(r["start_ns"] <= t <= r["end_ns"] for t in fills_read.get(r["venue"], ())[bisect.bisect_left(fills_read.get(r["venue"], ()), r["start_ns"]):][:1])
        reply.setdefault(r["venue"], {}).setdefault("QUERY_FILL" if fill else r["action"], []).append(r["end_ns"] - r["start_ns"] - paused(r["start_ns"], r["end_ns"]))
    edges, sent = [round(len(quotes) * k / 5) for k in range(6)], [bisect.bisect_left(quotes, began) for _, began, _ in handled]
    return {**lists(handled), "pauses": [[round((a - starts[0]) / 1e9, 3), round(took / 1e6, 4)] for a, took in pauses if starts and a >= starts[0]], "reply_ms": {v: {a: {"n": len(x), "quantiles": grid(sorted(x))} for a, x in sorted(row.items())} for v, row in sorted(reply.items())},
            "stages": [{"quotes_from": a, "quotes_to": b, **lists([x for x, n in zip(handled, sent) if a <= n < b or (b == edges[-1] and n == b)])} for a, b in zip(edges, edges[1:]) if b > a]}


def burst_checks(paper, venues: dict, checkpoints: list, delivered: dict) -> dict:
    """Owner 12 Dec (concurrency additions, 3): the pass checks of a burst, each against something the platform did not compute. Books: at every checkpoint the platform's best 50 levels a side against a
    plain in-order fold of the raw frames that connection had handed over. Hedges: per plan, what the stand-in exchanges filled on the quote against what they filled on the hedge (a doubled hedge
    shows as too much). Order reports: per plan and venue, the stand-in's filled quantity against the platform's own orders at the end (a lost report shows as a difference)."""
    plans = paper.session.oms.plans
    plan_of = {o.order_id: p.parent_id for p in plans.values() for o in p.children}
    role = {o.order_id: o.order_role for p in plans.values() for o in p.children}
    bad_books = []
    for venue, n, frames, start, seen in checkpoints:
        book = {side: dict(start[side]) for side in ("b", "a")}
        for text in frames[:n]:
            msg = json.loads(text)
            data = msg.get("data") if venue == "BYBIT" else msg
            if not isinstance(data, dict) or "b" not in data:
                continue
            if msg.get("type") == "snapshot":
                book = {"b": {}, "a": {}}
            _fold(book["b"], data["b"]), _fold(book["a"], data["a"])
        want = tuple(tuple(sorted(((float(p), float(q)) for p, q in book[side].items()), reverse=side == "b")[:50]) for side in ("b", "a"))
        if want != seen:
            bad_books.append((venue, n))
    filled: dict[tuple, float] = {}
    unknown = 0
    for venue, v in venues.items():
        for o in v.orders.values():
            if o["cum"]:
                pid = plan_of.get(o["id"])
                unknown += pid is None
                filled[(pid, venue, role.get(o["id"]) == "PRIMARY")] = filled.get((pid, venue, role.get(o["id"]) == "PRIMARY"), 0.0) + o["cum"]
    ours: dict[tuple, float] = {}
    for p in plans.values():
        for o in p.children:
            if o.filled_quantity:
                ours[(p.parent_id, o.venue, o.order_role == "PRIMARY")] = ours.get((p.parent_id, o.venue, o.order_role == "PRIMARY"), 0.0) + float(o.filled_quantity)
    differ = [k for k in set(filled) | set(ours) if abs(filled.get(k, 0.0) - ours.get(k, 0.0)) > 1e-9]
    quote = {k[0]: v for k, v in filled.items() if k[2]}
    hedge: dict[str, float] = {}
    for k, v in filled.items():
        if not k[2]:
            hedge[k[0]] = hedge.get(k[0], 0.0) + v
    over = [p for p, v in hedge.items() if v > quote.get(p, 0.0) + 1e-9]
    under = [p for p, v in quote.items() if hedge.get(p, 0.0) < v - 1e-9]
    ok = not (bad_books or over or under or differ or unknown) and bool(checkpoints)
    return {"pass": ok, "books": {"checkpoints": len(checkpoints), "different": bad_books[:10], "different_n": len(bad_books)},
            "hedges": {"plans_filled": len(quote), "hedged_exactly": len(quote) - len(under) - len([p for p in over if p in quote]), "hedged_too_much": len(over), "hedged_too_little": len(under)},
            "order_reports": {"messages_sent": delivered, "plan_venue_quantities_compared": len(set(filled) | set(ours)), "different": len(differ), "venue_orders_the_platform_does_not_know": unknown,
                              "repeated_updates_ignored": sum(e["event_type"] == "ORDER_UPDATE_DUPLICATE_SUPPRESSED" for e in paper.session.ledger.events)}}


def burst_report(paper, window: dict, venues: dict, log: list, rows: dict, t0: int, seconds: float) -> dict:
    """Per hedge and per request, from the harness's own clock (scheduled arrivals and the stand-in's log), with the platform's own records beside them; aggregates by message-rate tercile."""
    import bisect
    at = sorted(x for (_, kind), v in window["streams"].items() if kind != "ticker_snapshot" for x, _ in v)
    per_second = sorted(bisect.bisect_left(at, (s + 1) * 1_000_000_000) - bisect.bisect_left(at, s * 1_000_000_000) for s in range(int(seconds)))
    cuts = (per_second[len(per_second) // 3], per_second[2 * len(per_second) // 3])
    tercile = lambda n: "low" if n < cuts[0] else "middle" if n < cuts[1] else "high"
    rate = lambda ns: bisect.bisect_right(at, ns - t0) - bisect.bisect_left(at, ns - t0 - 1_000_000_000)
    plan_of = {o.order_id: p.parent_id for p in paper.session.oms.plans.values() for o in p.children}
    sent = {x["id"]: x for x in log if x["method"] == "POST" and x["id"]}
    submits: dict[str, list[dict]] = {}
    for e in paper.session.ledger.events:
        if e["event_type"] == "HEDGE_SUBMIT" and e["client_order_id"] in sent:
            submits.setdefault(e["parent_id"], []).append(sent[e["client_order_id"]])
    contention = {r["order_id"]: r for r in rows["HEDGE_CONTENTION"]}
    requests = rows["ORDER_REQUEST_TIMING"]
    hedges, unhedged = [], []

    def trail_of(fill: dict) -> dict:
        pid, ids = plan_of.get(fill["order_id"]), {o.order_id for p in paper.session.oms.plans.values() if p.parent_id == plan_of.get(fill["order_id"]) for o in p.children}
        at_fill = window["t0_ns"] + fill["arrival_ns"] - t0
        return {"trail": [{"ms": round((e["ts_ns"] - at_fill) / 1e6, 1), **{k: str(v)[:160] for k, v in e.items() if k in ("event_type", "reason", "why", "state", "to_state", "venue", "order_id", "callback_type",
                           "request_action", "native_status", "attempt", "action", "outcome", "chain_state", "fill_quantity")}}
                          for e in paper.session.ledger.events if abs(e["ts_ns"] - at_fill) < 2_000_000_000 and (e.get("parent_id") == pid or e.get("order_id") in ids or e["event_type"].startswith("BREAKER"))],
                "trail_requests": [{k: r.get(k) for k in ("venue", "action", "order_id", "lane")} | {"start_ms": round((r["start_ns"] - fill["arrival_ns"]) / 1e6, 1),
                                    "end_ms": round((r["end_ns"] - fill["arrival_ns"]) / 1e6, 1)} for r in requests if r["order_id"] in ids]}

    for fill in venues["BYBIT"].fills:
        after = sorted((x for x in submits.get(plan_of.get(fill["order_id"]), ()) if x["start_ns"] >= fill["arrival_ns"] and not x.get("used")), key=lambda x: x["start_ns"])
        if not after:
            unhedged.append({"second": round((fill["arrival_ns"] - t0) / 1e9, 3), "kind": fill["kind"], **trail_of(fill)})
            continue
        hedge = after[0]
        hedge["used"] = True
        busy = next((r for r in requests if r["start_ns"] <= fill["arrival_ns"] < r["end_ns"]), None)
        row = contention.get(hedge["id"], {})
        family = [o for p in paper.session.oms.plans.values() if p.parent_id == plan_of.get(fill["order_id"]) for o in p.children if o.order_role == "PRIMARY"]
        own = next((r["action"] for r in requests if r["order_id"] in {o.order_id for o in family} and r["start_ns"] <= fill["arrival_ns"] < r["end_ns"]), None)
        path = "quote was amended: its fill is asked from the venue" if any(o.replaces_order_id for o in family) else "quote never amended, own cancel in flight" if busy is not None and busy["action"] == "CANCEL" else \
            "quote never amended, a request in flight" if busy is not None else "quote never amended, no request in flight"
        hedges.append({"path": path, "own_request_in_flight": own, "second": round((fill["arrival_ns"] - t0) / 1e9, 3), "kind": fill["kind"], "venue": hedge["venue"], "fill_to_submit_ns": hedge["start_ns"] - fill["arrival_ns"], "rate": rate(fill["arrival_ns"]),
                       "request_in_flight": None if busy is None else f"{busy['venue']}:{busy['action']}", "request_left_ns": 0 if busy is None else busy["end_ns"] - fill["arrival_ns"],
                       "lag_ns": row.get("true_lag_ns"), "queued": row.get("true_queued_frames"), "lag_seen_ns": row.get("hedge_feed_lag_ns"), "queued_seen": row.get("hedge_feed_queued_frames")})
        if hedges[-1]["fill_to_submit_ns"] > 500_000_000:                   # a hedge this late is a fault, not load: its plan's records around the fill are kept
            hedges[-1].update(trail_of(fill))
    for h in hedges:
        h["tercile"] = tercile(h["rate"])
    groups = {"all": hedges, "request in flight at the fill": [h for h in hedges if h["request_in_flight"]], "no request in flight": [h for h in hedges if not h["request_in_flight"]],
              **{k: [h for h in hedges if h["path"] == k] for k in sorted({h["path"] for h in hedges})},
              **{f"rate {k}": [h for h in hedges if h["tercile"] == k] for k in ("low", "middle", "high")}}
    out = {"fills_injected": len(venues["BYBIT"].fills), "hedged": len(hedges), "fills_without_a_hedge_submit": len(unhedged), "not_hedged": unhedged, "rate_terciles_msgs_per_s": cuts, "window_msgs_per_s": {"p50": per_second[len(per_second) // 2], "max": per_second[-1]},
           "fill_arrival_to_hedge_submit_ms": {k: _spread([h["fill_to_submit_ns"] for h in v]) for k, v in groups.items()},
           "hedge_venue_lag_at_cap_ms": {k: _spread([h["lag_ns"] for h in v if h["lag_ns"] is not None]) for k, v in groups.items()},
           "hedge_venue_lag_at_cap_ms_as_the_process_sees_it": _spread([h["lag_seen_ns"] for h in hedges if h["lag_seen_ns"] is not None]),
           "queued_frames_at_cap": {k: {"n": len(q), "p50": q[len(q) // 2], "max": q[-1]} if (q := sorted(h["queued"] for h in v if h["queued"] is not None)) else {"n": 0} for k, v in groups.items()},
           "in_flight_request_time_left_ms": _spread([h["request_left_ns"] for h in hedges if h["request_in_flight"]]),
           "request_blocked_the_loop_ms": {}, "round_trips": {}, "hedges": hedges}
    for key in sorted({(r["venue"], r["action"]) for r in requests}):
        mine = [r for r in requests if (r["venue"], r["action"]) == key]
        out["request_blocked_the_loop_ms"][":".join(key)] = {**_spread([r["blocked_ns"] for r in mine]), "by_tercile": {k: _spread([r["blocked_ns"] for r in mine if tercile(rate(r["start_ns"])) == k]) for k in ("low", "middle", "high")}}
    out["gateway_ms"] = {f"{lane}:{what}": {**_spread([r[what] for r in requests if r.get("lane") == lane]), "by_tercile": {k: _spread([r[what] for r in requests if r.get("lane") == lane and tercile(rate(r["start_ns"])) == k]) for k in ("low", "middle", "high")}}
                         for lane in ("reserved", "quote") for what in ("queue_wait_ns", "worker_start_wait_ns", "reply_to_loop_ns")} if any("lane" in r for r in requests) else None
    out["order_gateway"] = paper.order_gateway_summary
    blocked = sum(r["blocked_ns"] for r in requests)
    out["loop_blocked_share"] = round(blocked / 1e9 / seconds, 4)
    for key in sorted({(x["venue"], x["method"], x["path"]) for x in log}):
        out["round_trips"][":".join(key)] = _spread([x["end_ns"] - x["start_ns"] for x in log if (x["venue"], x["method"], x["path"]) == key])
    return out


def verdict(report: dict) -> dict:
    v = report["venues"]
    stale = sum(x["stale_book_transitions"] + x["stale_samples"] for x in v.values())
    dropped = sum(max(0, x["dropped_frames"]) for x in v.values())
    disorder = sum(x["gaps"] + x["out_of_order"] + x["duplicates"] + x["normalization_errors"] for x in v.values())
    resynced = sum(x["connections"] - 1 + x["arrival_stats"].get("backlog_resyncs", 0) for x in v.values())
    behind = max((x["end_to_end_lag_ms"]["p99"] or 0) for x in v.values())            # ground truth: scheduled arrival to the end of processing (the handoff lag no longer shows a backlog once frames are taken at arrival)
    if "trades" in report:                                                             # step 5: the trade stream must keep up too, and every handed print be processed
        behind = max([behind] + [(x["end_to_end_lag_ms"]["p99"] or 0) for x in report["trades"]["venues"].values()])
        dropped += sum(max(0, x["frames_handed"] - x["frames_processed"]) for x in report["trades"]["venues"].values())
        disorder += sum(x["trade_normalization_errors"] + x["invalid_trades"] for x in report["trades"]["venues"].values())
    checks = {"stale_book_events_zero": stale == 0, "no_dropped_frames": dropped == 0, "no_gaps_out_of_order_or_errors": disorder == 0, "no_reconnect_or_backlog_resync": resynced == 0, "kept_up_with_the_schedule_end_to_end_p99_lag_under_100ms": behind < 100.0,
              "book_gate_open_at_end": not report["book_gate_suspended_at_end"]}
    return {"checks": checks, "pass": all(checks.values()), "stale_book_events": stale, "dropped_frames": dropped, "gaps_out_of_order_duplicates_errors": disorder}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rate", type=float, default=10_000.0, help="book events per second per venue")
    ap.add_argument("--seconds", type=float, default=5.0)
    ap.add_argument("--out", default=None)
    ap.add_argument("--arrival-stamp", choices=("on", "off"), default="on")
    ap.add_argument("--rotate-mb", type=float, default=None, help="part size in MB (default: the settings' 256 MB)")
    ap.add_argument("--health-block", choices=("on", "off"), default="off")
    ap.add_argument("--prefill-windows", type=int, default=0, help="fill each latency window (three venues) to N first")
    ap.add_argument("--close-worker", choices=("on", "off"), default="off")
    ap.add_argument("--durable", choices=("on", "off"), default="off", help="fsync at each bounded flush (the live default is on)")
    ap.add_argument("--io-thread", choices=("on", "off"), default="off", help="recorder_io_thread: file writes, flushes, fsyncs and part closes in one I/O thread")
    ap.add_argument("--events-from-recording", choices=("on", "off"), default="off", help="paper keeps row numbers and rebuilds its events from the recorder's canonical files at the end")
    ap.add_argument("--sink", choices=("files", "null"), default="files", help="null: the recorder builds and hashes every line but writes nothing (design A step 1)")
    ap.add_argument("--profile-on-fail", action="store_true", help="when the run fails, repeat 2 s at the same rate under cProfile and report where the time goes")
    ap.add_argument("--trade-rate", type=float, default=0.0, help="public-trade frames per second per venue (0 = no trade stream, as before)")
    ap.add_argument("--profile", action="store_true", help="run the whole burst under cProfile and report the own time per stage (slows the run: its lag figures are not comparable)")
    ap.add_argument("--burst", default=None, help="concurrency order of 12 Dec, C1: a recorded session folder (part-*/wire.jsonl[.gz]) replayed at real speed against stand-in venues; then only the --burst-* options apply")
    ap.add_argument("--burst-start", type=float, default=2630.0, help="seconds after the recording's first frame")
    ap.add_argument("--burst-seconds", type=float, default=150.0)
    ap.add_argument("--burst-profile", default="perp_perp_maker_taker_v1_20")
    ap.add_argument("--burst-set", action="append", default=[], help="a.b=value, repeatable: a profile override of this run (the profile file is never edited)")
    ap.add_argument("--burst-seed", type=int, default=12)
    ap.add_argument("--burst-in-flight-share", type=float, default=0.5, help="share of quotes whose injected fill lands while the next request is in flight (ASSUMED)")
    ap.add_argument("--burst-resting-mean-s", type=float, default=1.0, help="mean time a quote rests before its injected fill, the others (ASSUMED)")
    ap.add_argument("--burst-fills", choices=("injected", "prints"), default="injected", help="injected: at random times, half of them while a request is out (C1); prints: when a recorded Bybit print goes through the quote (C5)")
    ap.add_argument("--burst-fill-share", type=float, default=1.0, help="with prints: the chance that a print through the quote fills it (1 = always, an upper bound; under 1 for a realistic fill rate)")
    ap.add_argument("--burst-settle-misses", type=int, default=0, help="reads after a submit or amend that do not show the order yet (each costs a 0.2 s sleep)")
    ap.add_argument("--switch-interval-ms", type=float, default=None, help="the interpreter's thread switch interval (default 5 ms)")
    args = ap.parse_args()
    if args.burst:
        if args.switch_interval_ms is not None:
            sys.setswitchinterval(args.switch_interval_ms / 1000.0)
        report = asyncio.run(burst_run(Path(args.burst), args.burst_start, args.burst_seconds, profile=args.burst_profile, overrides=["operations.hedge_contention_record=true", "operations.monitor_session_state=false", *args.burst_set], seed=args.burst_seed,
                                       in_flight_share=args.burst_in_flight_share, resting_mean_s=args.burst_resting_mean_s, settle_misses=args.burst_settle_misses, fills=args.burst_fills, fill_share=args.burst_fill_share))
        report["label"] = "EXPLORATORY, mechanics only: recorded market, stand-in venues, INJECTED fills, no order left the host; no profit or loss is read"
        report["machine"] = {"platform": platform.platform(), "python": platform.python_version(), "load_average": os.getloadavg()}
        if args.out:
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(json.dumps(report, indent=1, default=str))
        print(json.dumps({k: v for k, v in report.items() if k != "hedges"}, indent=1, default=str))
        return 0
    global IO_THREAD, ARRIVAL_STAMP, ROTATE_MB, HEALTH_BLOCK, PREFILL_WINDOWS, CLOSE_WORKER, TRADE_RATE, PROFILE_ALL, DURABLE, NULL_SINK, EVENTS_FROM_RECORDING
    ARRIVAL_STAMP = args.arrival_stamp == "on"
    ROTATE_MB, HEALTH_BLOCK, PREFILL_WINDOWS, CLOSE_WORKER = args.rotate_mb, args.health_block == "on", args.prefill_windows, args.close_worker == "on"
    TRADE_RATE, PROFILE_ALL = args.trade_rate, args.profile
    DURABLE, NULL_SINK = args.durable == "on", args.sink == "null"
    EVENTS_FROM_RECORDING = args.events_from_recording == "on"
    IO_THREAD = args.io_thread == "on"
    report = asyncio.run(one_run(args.rate, args.seconds, profile_seconds=args.seconds if args.profile else None))
    report["profiled"] = bool(args.profile)
    report["durable"], report["sink"] = args.durable == "on", args.sink
    report["events_from_recording"] = EVENTS_FROM_RECORDING
    report["events_rebuild_s"] = REBUILD_S[0] if REBUILD_S else None
    report["verdict"] = verdict(report)
    report["arrival_stamp"] = args.arrival_stamp
    report["label"] = "EXPLORATORY: this Mac, one process, a synthetic top-of-book stream through the live parse, book and session path on the wall clock"
    report["machine"] = {"platform": platform.platform(), "python": platform.python_version(), "processor": platform.processor()}
    if not report["verdict"]["pass"] and args.profile_on_fail:
        report["profile_run"] = asyncio.run(one_run(args.rate, 2.0, profile_seconds=2.0)).get("where_the_time_goes")
    text = json.dumps(report, indent=1, default=str)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text)
    print(text)
    return 0 if report["verdict"]["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
