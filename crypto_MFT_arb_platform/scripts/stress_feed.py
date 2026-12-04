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
import platform
import pstats
import resource
import sys
import tempfile
import time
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

    def __init__(self, frames: list[str], rate: float, clock_t0: list, handed: list, start_index: int = 0, prefix: int = 0):
        self.frames, self.rate, self.t0, self.handed = frames, rate, clock_t0, handed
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
        target = now if self.i < self.prefix else self.t0[0] + int((self.start_index + self.i - self.prefix) * 1e9 / self.rate)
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


class BybitSocket:
    """Bybit serves the book and the ticker streams on one URL: the connection is the book's only if it subscribes to an orderbook topic. `make_book(k0)` builds the paced socket then, at the schedule's current position."""

    def __init__(self, make_book, make_trades=None):
        self.make_book, self.make_trades, self.book, self._never = make_book, make_trades, None, asyncio.Event()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def send(self, message):
        if self.book is None and "orderbook" in message:
            self.book = self.make_book()
        elif self.book is None and "publicTrade" in message and self.make_trades is not None:     # step 5: the trade connection (same URL, its own subscription)
            self.book = self.make_trades()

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

        gc_pauses: dict[int, list] = {0: [], 1: [], 2: []}                 # every collector pause during the run (start ns, duration ns) per generation: the spikes that follow no close
        gc_start: list = [0]
        def gc_timer(phase, info):
            if phase == "start":
                gc_start[0] = time.perf_counter_ns()
            else:
                gc_pauses[info["generation"]].append((gc_start[0], time.perf_counter_ns() - gc_start[0]))
        gc.callbacks.append(gc_timer)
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
    args = ap.parse_args()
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
