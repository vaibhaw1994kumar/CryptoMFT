"""Owner 17 Nov, A9 fixes: (a) the live recorder's bounded-interval flush writes byte-identical files, and (b) frames stamped at ARRIVAL make a backlog show up as book age and a resync.
The golden hashes in RecorderBytes are of the files the recorder wrote BEFORE the change (per-record flush, per-frame stat, asdict copies) for the same synthetic input."""
import asyncio
import hashlib
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from crypto_stat_arb.adapters import normalize_binance_depth, normalize_bybit_depth
from crypto_stat_arb.live_feed import LiveFeedSettings, LiveOrderBookService, RotatingLiveRecorder

ROOT = Path(__file__).resolve().parents[1]
GOLDEN_SINGLE_PART = {
    "canonical.jsonl": "2e893809cd0dd41ecda3559c24adc6abc3c6343dc51024062a89439c301fb990",
    "quarantine.jsonl": "6cdeb30d64be76602d33ec413aa47314983ecf946014ea6c3f1634c7b7421c3a",
    "raw.jsonl": "edd9151c833bdc04535ec3527db2be24d070e614527c998a8196818ee53464fe",
    "trace.jsonl": "529e20ac409f04c62e5f6ac2575503117332e821346ab450416b3e66743ea665",
    "trades.jsonl": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "wire.jsonl": "0f4491092c406361e418664c6248dcb391a579ccd858a5e788d94ef20643546d",
}
GOLDEN_ROTATED = (13, "7dc2d59f5da0dc9952df62be61c269dbc5263d6cc87e5713699820feace2809c")        # parts, sha256 of "name:hash" lines for rotate_bytes 60000


def drive(out: Path, **kw) -> RotatingLiveRecorder:
    """The fixed synthetic input: 300 frames on two venues (some binary, one control and one rejected every so often) through capture, raw append and the canonical record."""
    clock = iter(range(1_700_000_000_000_000_000, 1_700_000_000_000_000_000 + 10 ** 9, 1000))
    prepare = kw.pop("prepare", None)
    rec = RotatingLiveRecorder(out, "golden", rotate_seconds=3600.0, rotate_bytes=kw.pop("rotate_bytes", 256 * 1024 * 1024), durable=kw.pop("durable", False), clock_ns=lambda: next(clock), **kw)
    if prepare is not None:
        prepare(rec)
    resolve = lambda venue, symbol: "SOL-USDT-PERP"
    for i in range(300):
        ts = 1_700_000_000_000_000_000 + i * 1_000_000
        if i % 2 == 0:
            frame = json.dumps({"e": "depthUpdate", "E": 1_700_000_000_000 + i, "T": 1_700_000_000_000 + i, "s": "SOLUSDT", "U": 10 + i, "u": 10 + i, "pu": 9 + i,
                                "b": [[f"{100 - 0.01 * (i % 7):.2f}", str(1 + i % 5)]], "a": [[f"{100.1 + 0.01 * (i % 7):.2f}", "3.5"]]})
            wire = rec.capture_wire(venue="BINANCE", channel="depth@100ms", host="fstream.binance.com", transport="WEBSOCKET", receive_ts_ns=ts, original_frame=frame)
            payload = json.loads(frame)
            raw = rec.append_payload(wire, payload=payload, vendor="binance", adapter_version="binance-depth-v1")
            ev = normalize_binance_depth(payload, ts, resolve, raw_ref=raw.raw_ref)
        else:
            frame = json.dumps({"topic": "orderbook.50.SOLUSDT", "type": "delta", "ts": 1_700_000_000_000 + i, "data": {"s": "SOLUSDT", "u": i, "seq": i, "b": [["99.9", "2"]], "a": [["100.2", "1.25"]]}})
            wire = rec.capture_wire(venue="BYBIT", channel="orderbook.50.SOLUSDT", host="stream.bybit.com", transport="WEBSOCKET", receive_ts_ns=ts, original_frame=frame.encode() if i % 11 == 1 else frame)
            payload = json.loads(frame)
            raw = rec.append_payload(wire, payload=payload, vendor="bybit", adapter_version="bybit-depth-v1")
            ev = normalize_bybit_depth(payload, ts, resolve, raw_ref=raw.raw_ref)
        if i % 17 == 5:
            rec.record_control(wire, raw)
        elif i % 23 == 7:
            rec.record_rejection(wire, ValueError("bad"), raw_ref=raw.raw_ref, stage="normalize")
        else:
            rec.record_event(wire, raw, ev, i)
    rec.close({"x": 1})
    return rec


def file_hashes(out: Path) -> dict[str, str]:
    return {str(p.relative_to(out / "golden")): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((out / "golden").rglob("*"))
            if p.is_file() and p.name not in ("live_manifest.json", "live_part_manifest.json", "raw_manifest.json")}


class RecorderBytes(unittest.TestCase):
    def check(self, **kw):
        with tempfile.TemporaryDirectory() as d:
            drive(Path(d), **kw)
            got = file_hashes(Path(d))
        return {k.split("/")[-1]: v for k, v in got.items() if k.startswith("part-000001/")}, got

    def test_the_bounded_flush_writes_the_same_bytes_as_the_per_record_flush(self):
        for kw in ({}, {"flush_every": 200, "flush_interval_ns": 250_000_000}, {"flush_every": 7, "flush_interval_ns": 1}):
            single, _ = self.check(**kw)
            self.assertEqual(single, GOLDEN_SINGLE_PART, kw)

    def test_rotation_points_and_every_part_are_the_same_with_the_byte_counters(self):
        for kw in ({"rotate_bytes": 60000}, {"rotate_bytes": 60000, "flush_every": 200, "flush_interval_ns": 250_000_000}):
            with tempfile.TemporaryDirectory() as d:
                rec = drive(Path(d), **kw)
                got = file_hashes(Path(d))
            self.assertEqual(len(rec.parts), GOLDEN_ROTATED[0], kw)
            self.assertEqual(hashlib.sha256("\n".join(f"golden/{k}:{v}" for k, v in sorted(got.items())).encode()).hexdigest(), GOLDEN_ROTATED[1], kw)

    def test_buffered_writes_reach_the_disk_on_the_count_the_interval_the_monitor_tick_and_close(self):
        with tempfile.TemporaryDirectory() as d:
            clock = iter(range(1, 10 ** 9))
            rec = RotatingLiveRecorder(Path(d), "s", rotate_seconds=3600.0, rotate_bytes=10 ** 9, durable=False, clock_ns=lambda: next(clock), flush_every=1000, flush_interval_ns=10 ** 12)
            wire = rec.capture_wire(venue="BINANCE", channel="c", host="h", transport="WEBSOCKET", receive_ts_ns=1, original_frame="{}")
            path = rec.session_dir / "part-000001" / "wire.jsonl"
            self.assertEqual(path.stat().st_size, 0)                      # buffered: nothing flushed yet
            rec.flush_now()
            self.assertGreater(path.stat().st_size, 0)                    # the explicit flush (and part close, and shutdown) writes it
            self.assertEqual(rec.flush_count, 1)
            rec.close({})
            self.assertEqual(rec.parts[0]["stage_counts"]["consistent"], True)
        with tempfile.TemporaryDirectory() as d:                          # the count bound
            rec = RotatingLiveRecorder(Path(d), "s", rotate_seconds=3600.0, rotate_bytes=10 ** 9, durable=False, flush_every=4, flush_interval_ns=10 ** 12)
            path = None
            for i in range(3):
                rec.capture_wire(venue="B", channel="c", host="h", transport="W", receive_ts_ns=i + 1, original_frame="{}")
            path = rec.session_dir / "part-000001" / "wire.jsonl"
            self.assertEqual(path.stat().st_size, 0)
            rec.capture_wire(venue="B", channel="c", host="h", transport="W", receive_ts_ns=9, original_frame="{}")        # the fourth write call reaches the bound
            self.assertGreater(path.stat().st_size, 0)
            rec.close({})
        with tempfile.TemporaryDirectory() as d:                          # the time bound, found by the monitor tick on a quiet feed
            rec = RotatingLiveRecorder(Path(d), "s", rotate_seconds=3600.0, rotate_bytes=10 ** 9, durable=False, flush_every=1000, flush_interval_ns=20_000_000)
            rec.capture_wire(venue="B", channel="c", host="h", transport="W", receive_ts_ns=1, original_frame="{}")
            path = rec.session_dir / "part-000001" / "wire.jsonl"
            self.assertEqual(path.stat().st_size, 0)
            rec.flush_if_due()                                            # not yet due
            self.assertEqual(path.stat().st_size, 0)
            time.sleep(0.03)
            rec.flush_if_due()
            self.assertGreater(path.stat().st_size, 0)
            rec.close({})

    def test_the_default_of_the_class_is_the_old_per_record_flush(self):
        with tempfile.TemporaryDirectory() as d:
            rec = RotatingLiveRecorder(Path(d), "s", rotate_seconds=3600.0, rotate_bytes=10 ** 9, durable=False)
            rec.capture_wire(venue="B", channel="c", host="h", transport="W", receive_ts_ns=1, original_frame="{}")
            self.assertGreater((rec.session_dir / "part-000001" / "wire.jsonl").stat().st_size, 0)
            rec.close({})


class TimedBybitSocket:
    """A Bybit book connection that hands frame i over at start + i / rate (wall clock) and, once a frame has arrived, hands it over at once, as a buffered websocket does."""

    def __init__(self, n, rate):
        self.n, self.rate, self.i, self.start = n, rate, 0, None
        self._never = asyncio.Event()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def send(self, message):
        return None

    async def recv(self):
        if self.i >= self.n:
            await self._never.wait()
        if self.start is None:
            self.start = time.perf_counter()
        wait = self.start + self.i / self.rate - time.perf_counter()
        if wait > 0:
            await asyncio.sleep(wait)
        i, self.i = self.i, self.i + 1
        if i == 0:
            return json.dumps({"topic": "orderbook.50.BTCUSDT", "type": "snapshot", "ts": 1000, "data": {"s": "BTCUSDT", "u": 1, "seq": 1, "b": [["100.0", "1"]], "a": [["101.0", "1"]]}})
        return json.dumps({"topic": "orderbook.50.BTCUSDT", "type": "delta", "ts": 1000 + i, "data": {"s": "BTCUSDT", "u": 1 + i, "seq": 1 + i, "b": [["100.0", str(1 + i % 9)]], "a": []}})


class ArrivalStamp(unittest.IsolatedAsyncioTestCase):
    """A processor that falls behind must show it: with arrival stamping the book ages, and the backlog beyond the age limit resynchronises the connection; without it the same run looks perfectly healthy."""

    async def run_service(self, arrival_stamp: bool, per_frame_cost_s: float, health_block: bool = False, keep: dict | None = None, close_worker: bool = False, buffer_frames: int | None = None):
        ages = []
        with tempfile.TemporaryDirectory() as d:
            service = LiveOrderBookService(ROOT / "config" / "research.json", Path(d), "a9", LiveFeedSettings(venues=("BYBIT",), durable=False, reconnect_min_seconds=0.01, reconnect_max_seconds=0.02,
                                                                                                           arrival_stamp=arrival_stamp, trade_streams_enabled=False, udp_enabled=False, feed_health_block=health_block,
                                                                                                           recorder_close_worker=close_worker, arrival_buffer_frames=buffer_frames))
            sockets = []

            def connector(venue, url):
                sockets.append(TimedBybitSocket(1700, 1000.0))
                return sockets[-1]
            service.websocket_connector = connector
            real = service._apply_and_record

            def slow(wire, raw, event):
                ages.append((time.time_ns() - event.receive_ts_ns) / 1e6)         # how old the frame is, by the stamp the service gave it, when its turn comes
                end = time.perf_counter() + per_frame_cost_s
                while time.perf_counter() < end:
                    pass                                                  # a processor that costs per_frame_cost_s of CPU per frame
                return real(wire, raw, event)
            service._apply_and_record = slow

            runner = asyncio.create_task(service.run())
            await asyncio.sleep(2.6)
            service.request_stop()
            await asyncio.wait_for(runner, timeout=10)
            if keep is not None:                                          # the recorded files of the first part and the service's own time report, read before the folder goes
                part = Path(d) / "a9" / "part-000001"
                keep["wire"] = [json.loads(line) for line in (part / "wire.jsonl").read_text().splitlines()]
                keep["trace"] = [json.loads(line) for line in (part / "trace.jsonl").read_text().splitlines()]
                keep["manifest"] = json.loads((part / "live_part_manifest.json").read_text())
                keep["timing"] = service.time_monitor.report()
                keep["stats"] = service.stats["BYBIT"]
            return {"max_age_ms": max(ages) if ages else None, "arrival": dict(service.arrival_stats.get("BYBIT", {})), "stale": service.books["BYBIT"].stats.stale_transitions,
                    "stale_disconnects": service.stats["BYBIT"].stale_disconnects, "frames": service.stats["BYBIT"].book_stream_frames, "connections": len(sockets)}

    async def test_a_backlog_is_invisible_without_arrival_stamps_and_visible_with_them(self):
        off = await self.run_service(False, 0.003)                        # frames arrive at 1000/s, the processor handles about 330/s
        on = await self.run_service(True, 0.003)
        self.assertLess(off["max_age_ms"], 200.0, off)                    # the old stamp is taken at processing: the book always looks fresh
        self.assertEqual(off["arrival"], {})
        self.assertGreater(on["max_age_ms"], 500.0, on)                   # arrival stamps: the book age grows with the backlog
        self.assertGreaterEqual(on["arrival"]["backlog_resyncs"], 1, on)  # and past the book age limit (1 s) the backlog is discarded and the connection resynchronised
        self.assertGreater(on["arrival"]["backlog_frames_discarded"], 0, on)
        self.assertGreaterEqual(on["stale_disconnects"], 1, on)
        self.assertGreater(on["connections"], 1, on)

    async def test_a_processor_that_keeps_up_changes_nothing(self):
        on = await self.run_service(True, 0.0)
        self.assertEqual(on["arrival"].get("backlog_resyncs"), 0, on)
        self.assertEqual(on["connections"], 1, on)
        self.assertLess(on["max_age_ms"], 200.0, on)


class W1LiveRecords(unittest.IsolatedAsyncioTestCase):
    """W1 (owner 17 Nov), the live side: the monotonic receive stamp on the wire and trace records (additive, only with arrival stamping on), the recorder's health block in the part manifest
    (off by default), and the service-side time monitor whose feed age was always zero."""

    async def test_with_arrival_stamps_every_book_wire_record_and_its_trace_row_carry_the_monotonic_stamp_and_the_chain_still_verifies(self):
        keep = {}
        await ArrivalStamp.run_service(self, True, 0.0, keep=keep)
        wire = keep["wire"]
        self.assertGreater(len(wire), 100)
        self.assertTrue(all(isinstance(r.get("receive_mono_ns"), int) and r["wire_schema_version"] == "1.1.0" for r in wire))
        monos = [r["receive_mono_ns"] for r in wire]
        self.assertEqual(monos, sorted(monos))                                           # arrival order
        previous = wire[0]["previous_record_hash"]
        for r in wire:                                                                   # the hash chain covers the new field
            self.assertEqual(r["previous_record_hash"], previous)
            body = {k: v for k, v in r.items() if k != "record_hash"}
            self.assertEqual(hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest(), r["record_hash"])
            previous = r["record_hash"]
        by_ref = {r["wire_ref"]: r["receive_mono_ns"] for r in wire}
        canonical = [t for t in keep["trace"] if t["disposition"] == "CANONICAL"]
        self.assertTrue(canonical and all(t["receive_mono_ns"] == by_ref[t["wire_ref"]] for t in canonical))

    async def test_without_arrival_stamps_the_records_have_no_such_field_and_the_old_schema_version(self):
        keep = {}
        await ArrivalStamp.run_service(self, False, 0.0, keep=keep)
        self.assertTrue(all("receive_mono_ns" not in r and r["wire_schema_version"] == "1.0.0" for r in keep["wire"]))
        self.assertTrue(all("receive_mono_ns" not in t for t in keep["trace"]))
        self.assertNotIn("feed_health", keep["manifest"])

    async def test_the_part_manifest_carries_the_feed_health_block_only_when_asked(self):
        keep = {}
        await ArrivalStamp.run_service(self, True, 0.0, health_block=True, keep=keep)
        block = keep["manifest"]["feed_health"]
        venue = block["venues"]["BYBIT"]
        self.assertEqual((venue["book_stream_frames"], venue["canonical_events"]), (keep["stats"].book_stream_frames, keep["stats"].canonical_events))
        self.assertEqual(venue["timing"]["events"], keep["timing"]["venues"]["BYBIT"]["events"])
        self.assertEqual(venue["arrival"]["backlog_resyncs"], 0)
        self.assertTrue(block["arrival_stamp"])
        self.assertIn("suspend_count", block["strategy_gate"])

    async def test_with_the_close_worker_the_part_manifest_carries_the_same_health_block(self):
        """RECORDER STALL step 2 (switch recorder_close_worker): the live service copies the percentile windows at the close and the worker finishes them; the part manifest's block is the
        service's own time report (no copied window left in it)."""
        keep = {}
        await ArrivalStamp.run_service(self, True, 0.0, health_block=True, keep=keep, close_worker=True)
        timing = keep["manifest"]["feed_health"]["venues"]["BYBIT"]["timing"]
        self.assertNotIn("_latency_window_copy", timing)
        for key in ("events", "latency_ns_p50", "latency_ns_p95", "latency_percentile_window"):
            self.assertEqual(timing[key], keep["timing"]["venues"]["BYBIT"][key], key)
        self.assertIsInstance(timing["latency_ns_p95"], int)

    async def test_the_service_side_feed_age_is_real_with_arrival_stamps_and_zero_without(self):
        """Audit A1 1.4 f4: the service called its time monitor with now = the event's receive time, so the feed age was always 0 and STALE_FEED could not fire."""
        on, off = {}, {}
        await ArrivalStamp.run_service(self, True, 0.003, keep=on)                       # a processor three times too slow: frames wait
        await ArrivalStamp.run_service(self, False, 0.003, keep=off)
        self.assertGreater(on["timing"]["venues"]["BYBIT"]["feed_age_ns_max"], 300_000_000)
        self.assertEqual(off["timing"]["venues"]["BYBIT"]["feed_age_ns_max"], 0)           # LEGACY without arrival stamps: unchanged



class TimedBybitBookAndTradeSocket(TimedBybitSocket):
    """One fake Bybit connection that becomes a book stream or a trade stream by what it is subscribed to (both use the same URL): trade frame i is a publicTrade message handed over at start + i / rate."""

    def __init__(self, n, rate, trade_n, trade_rate):
        super().__init__(n, rate)
        self.trade_n, self.trade_rate, self.mode, self._mode_set = trade_n, trade_rate, None, asyncio.Event()

    async def send(self, message):
        self.mode = "trade" if "publicTrade" in str(message) else "book"
        self._mode_set.set()

    async def recv(self):
        if self.mode is None:
            await self._mode_set.wait()
        if self.mode == "book":
            return await super().recv()
        if self.i >= self.trade_n:
            await self._never.wait()
        if self.start is None:
            self.start = time.perf_counter()
        wait = self.start + self.i / self.trade_rate - time.perf_counter()
        if wait > 0:
            await asyncio.sleep(wait)
        i, self.i = self.i, self.i + 1
        return json.dumps({"topic": "publicTrade.BTCUSDT", "type": "snapshot", "ts": 1000 + i,
                           "data": [{"T": int(time.time() * 1000), "s": "BTCUSDT", "S": "Buy" if i % 2 else "Sell", "v": "0.1", "p": "100.5", "i": f"t{i}", "BT": False, "seq": 10 + i}]})


class RecorderWriteTimerAndTradeArrival(unittest.IsolatedAsyncioTestCase):
    """Owner 22 Nov (A1 follow-up): the recorder's write time is measured for every canonical book event and trade (measurement only), and trade frames can be stamped at arrival (trade_arrival_stamp,
    OBSERVE-ONLY, off by default): the stamps are recorded beside the trade, while the trade's receive_ts_ns (what decisions and replays read) stays the processing stamp."""

    async def run_service(self, trade_arrival: bool, trade_cost_s: float = 0.0, buffer_frames: int | None = None):
        with tempfile.TemporaryDirectory() as d:
            service = LiveOrderBookService(ROOT / "config" / "research.json", Path(d), "a1f", LiveFeedSettings(
                venues=("BYBIT",), durable=False, reconnect_min_seconds=0.01, reconnect_max_seconds=0.02, arrival_stamp=True, trade_streams_enabled=True, udp_enabled=False,
                trade_arrival_stamp=trade_arrival, arrival_buffer_frames=buffer_frames))
            service.websocket_connector = lambda venue, url: TimedBybitBookAndTradeSocket(1500, 1000.0, 400, 400.0)
            if trade_cost_s:
                real = service._process_trade_frame

                def slow(*args, **kwargs):
                    end = time.perf_counter() + trade_cost_s
                    while time.perf_counter() < end:
                        pass                                                  # a trade processor slower than the trade stream: frames wait
                    return real(*args, **kwargs)
                service._process_trade_frame = slow
            runner = asyncio.create_task(service.run())
            await asyncio.sleep(1.6)
            service.request_stop()
            summary = (await asyncio.wait_for(runner, timeout=10))["service"]          # the recorder's close returns the manifest; the service summary is under "service"
            part = Path(d) / "a1f" / "part-000001"
            read = lambda name: [json.loads(line) for line in (part / name).read_text().splitlines()]
            return {"summary": summary, "wire": read("wire.jsonl"), "trace": read("trace.jsonl"), "trades": read("trades.jsonl"), "stats": service.stats["BYBIT"],
                    "writes": service.recorder_write_stats.get("BYBIT", {}), "trade_arrival": dict(service.trade_arrival_stats.get("BYBIT", {})), "last": service.last_record_write_ns}

    async def test_off_by_default_nothing_changes_for_trades_and_every_write_is_timed(self):
        self.assertFalse(LiveFeedSettings().trade_arrival_stamp)
        r = await self.run_service(False)
        trade_rows = [t for t in r["trace"] if t["disposition"] == "TRADE"]
        self.assertGreater(len(trade_rows), 50)
        self.assertTrue(all("arrival_ts_ns" not in t and "receive_mono_ns" not in t for t in trade_rows))
        trade_wire = {t["wire_ref"] for t in trade_rows}
        self.assertTrue(all("receive_mono_ns" not in w for w in r["wire"] if w["wire_ref"] in trade_wire))
        self.assertNotIn("trade_arrival", r["summary"])
        self.assertEqual(r["writes"]["book"]["writes"], r["stats"].canonical_events)               # one timed write per canonical book event
        self.assertEqual(r["writes"]["trade"]["writes"], r["stats"].trade_ticks)                   # and per trade
        self.assertTrue(isinstance(r["last"], int) and r["last"] >= 0)
        self.assertEqual(r["summary"]["recorder_write"]["venues"]["BYBIT"]["book"]["writes"], r["stats"].canonical_events)

    async def test_on_the_trade_stamps_are_recorded_beside_the_trade_and_its_receive_time_is_unchanged(self):
        r = await self.run_service(True)
        trade_rows = [t for t in r["trace"] if t["disposition"] == "TRADE"]
        self.assertGreater(len(trade_rows), 50)
        mono = {w["wire_ref"]: w.get("receive_mono_ns") for w in r["wire"]}
        for t in trade_rows:
            self.assertIsInstance(t["arrival_ts_ns"], int)
            self.assertLessEqual(t["arrival_ts_ns"], t["receive_ts_ns"])                             # arrival comes first; receive_ts_ns is still the processing stamp
            self.assertEqual(t["receive_mono_ns"], mono[t["wire_ref"]])                              # the wire record carries the same monotonic arrival stamp
        self.assertTrue(all("arrival_ts_ns" not in row for row in r["trades"]))                     # the canonical trade row is unchanged (replays read it)
        self.assertGreater(r["trade_arrival"]["frames"], 50)
        self.assertTrue(r["summary"]["trade_arrival"]["stamp"])

    async def test_a_slow_trade_processor_shows_as_arrival_to_processing_time_only_with_the_stamps(self):
        r = await self.run_service(True, trade_cost_s=0.006)                                       # 400 trades/s arriving, ~160/s processed
        gaps_ms = [(t["receive_ts_ns"] - t["arrival_ts_ns"]) / 1e6 for t in r["trace"] if t["disposition"] == "TRADE"]
        self.assertGreater(max(gaps_ms), 200.0)                                                     # our own queueing, now separable from the venue's delay
        self.assertGreater(r["trade_arrival"]["max_backlog_frames"], 10)

    def test_the_paper_row_carries_the_write_time_of_its_event(self):
        from types import SimpleNamespace
        from crypto_stat_arb.paper_live import LivePaperSession
        rows = []
        fake = SimpleNamespace(events=[], max_events_in_memory=10, dropped_from_memory=0, feeder=None, maker_simulator=None, clock_ns=lambda: 2_000, restart_reconcile=False,
                               session=SimpleNamespace(on_event=lambda *a, **k: None, stage_timer=SimpleNamespace(add=lambda *a: None)),
                               service=SimpleNamespace(book_gate=SimpleNamespace(suspended=False), last_record_write_ns=1234), _write_row=rows.append)
        event = SimpleNamespace(event_id="e1", venue="BYBIT", exchange_ts_ns=1_000, receive_ts_ns=1_500)
        LivePaperSession._on_event(fake, event, None, SimpleNamespace(value="VALID"), True)
        self.assertEqual(rows[-1]["record_write_ns"], 1234)
        fake.service.last_record_write_ns = None
        LivePaperSession._on_event(fake, event, None, SimpleNamespace(value="VALID"), True)
        self.assertNotIn("record_write_ns", rows[-1])

    def test_the_profile_key_is_parsed_and_absent_from_every_profile(self):
        from crypto_stat_arb.config import session_limits_from_profile
        from new_backtest.profiles import load_profile
        base = load_profile("perp_perp_maker_taker_v1_18")
        block = dict(base["oms"]["session_limits"], trade_arrival_stamp=True)
        self.assertTrue(session_limits_from_profile({"oms": {"session_limits": block}}, 1.0)["trade_arrival_stamp"])
        self.assertNotIn("trade_arrival_stamp", session_limits_from_profile(base, 1.0))
        for f in sorted((ROOT / "profiles").glob("*.yaml")):
            self.assertNotIn("trade_arrival_stamp", f.read_text(), f.name)


if __name__ == "__main__":
    unittest.main()


def _without_wall_times(value):
    """A manifest with its wall-clock fields removed (the raw writer's closed_at_utc, the session manifest's own times): what must match byte for byte is everything else."""
    if isinstance(value, dict):
        return {k: _without_wall_times(v) for k, v in value.items() if k not in ("closed_at_utc", "created_at", "created_at_utc", "finished_at_utc", "started_at_utc",
                                                                                 "session_sha256")}   # session_sha256 hashes the absolute paths: it differs between ANY two runs in two folders, OFF too
    if isinstance(value, list):
        return [_without_wall_times(v) for v in value]
    return value


def _manifests(out: Path) -> dict[str, object]:
    return {str(p.relative_to(out / "golden")): _without_wall_times(json.loads(p.read_text().replace(str(out), "<out>"))) for p in sorted((out / "golden").rglob("*"))
            if p.is_file() and p.name in ("live_manifest.json", "live_part_manifest.json", "raw_manifest.json")}


def _full_windows(venues=("BINANCE", "BYBIT", "OKX"), n=200_000, seed=7, ring_windows=False):
    """A time monitor whose percentile windows are FULL (200k per venue), as on a recorder that has run for hours: the state in which the inline close blocked the feed ~0.75 s (rec3v)."""
    import random
    from crypto_stat_arb.time_integrity import TimeIntegrityMonitor, TimePolicy
    monitor = TimeIntegrityMonitor(TimePolicy(), venues, ring_windows=ring_windows)
    rnd = random.Random(seed)
    for venue in venues:
        stats = monitor._venues[venue]
        for _ in range(n):
            stats.latency_window_ns.append(rnd.randint(100_000, 900_000_000))
        stats.events = n
    return monitor


class RecorderCloseWorker(unittest.TestCase):
    """RECORDER STALL step 2-3 (owner 4 Dec, "Yes, split it"): every part close blocked the feed loop ~0.75 s on rec3v (p50 748 ms): flush, close, line counts, a sha256 re-read of every
    file and the health block, whose time report sorts three 200k latency windows twice each, all before the next frame. Switch `recorder_close_worker` (OFF): the feed path only flushes, closes
    and swaps the handles and copies what the manifests need (the health block's windows included, its times stamped on the loop); one worker thread does the fsync, the line counts, the sha256
    passes, the percentiles and the manifest writes, in part order. Same files and manifests as the inline close; a worker failure makes the recorder fail loudly, never a silent gap."""

    def test_the_same_files_and_manifests_as_the_inline_close(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            off = drive(Path(a), rotate_bytes=60000)
            on = drive(Path(b), rotate_bytes=60000, close_worker=True)
            self.assertEqual(file_hashes(Path(a)), file_hashes(Path(b)))
            self.assertEqual(_manifests(Path(a)), _manifests(Path(b)))
            self.assertEqual(len(off.parts), len(on.parts))
            self.assertEqual([p["part"] for p in on.parts], list(range(1, len(on.parts) + 1)))

    def test_the_workers_line_count_equals_the_inline_count_on_blank_and_whitespace_lines(self):
        # step 3 recheck (4 Dec): the worker's count uses a substring pre-filter on 64 KB blocks and yields after each block (a 1 MB regex pass held the interpreter lock long enough to
        # stall the feed loop ~1 s after a 256 MB part close); the value must stay the inline `_line_count`'s, whatever empty or whitespace-only lines the file holds, across block edges
        import random
        rnd = random.Random(1)
        odd = [b"", b" ", b"\t", b"\r", b" x", b"\x0b", b"\x0c \t", b'  {"b":2}', b"z" * 70000]
        with tempfile.TemporaryDirectory() as d:
            for case in range(120):
                body = b"\n".join(rnd.choice(odd) if rnd.random() < 0.3 else b'{"k":%d}' % i for i in range(rnd.randint(0, 3000)))
                body += rnd.choice([b"", b"\n", b" \n\n", b"\n\n"])
                path = Path(d) / f"f{case}.jsonl"
                path.write_bytes(body)
                self.assertEqual(RotatingLiveRecorder._line_count_fast(path), RotatingLiveRecorder._line_count(path), case)

    def test_the_rotated_golden_still_holds(self):
        with tempfile.TemporaryDirectory() as d:
            rec = drive(Path(d), rotate_bytes=60000, close_worker=True, flush_every=200, flush_interval_ns=250_000_000)
            got = file_hashes(Path(d))
        self.assertEqual(len(rec.parts), GOLDEN_ROTATED[0])
        self.assertEqual(hashlib.sha256("\n".join(f"golden/{k}:{v}" for k, v in sorted(got.items())).encode()).hexdigest(), GOLDEN_ROTATED[1])

    def test_the_deferred_percentiles_equal_the_inline_report(self):
        from unittest import mock
        reference = _full_windows(n=250_000)                              # more than the window: the ring has wrapped
        ring = _full_windows(n=250_000, ring_windows=True)
        with mock.patch("crypto_stat_arb.time_integrity.utc_now_iso", return_value="2026-12-04T00:00:00Z"):
            inline = reference.report()
            self.assertEqual(reference.finish_report(reference.report(capture=True)), inline)
            self.assertEqual(ring.report(), inline)                       # the ring holds the same values as the deque
            self.assertEqual(ring.finish_report(ring.report(capture=True)), inline)

    def _rotation_stalls(self, close_worker, io_thread=False):
        monitor = _full_windows(ring_windows=close_worker)
        stalls = []

        def prepare(rec):
            rec.health_provider = (lambda: {"timing": monitor.report(capture=True)}) if close_worker else (lambda: {"timing": monitor.report()})
            if close_worker:
                rec.health_finish = lambda block: {**block, "timing": monitor.finish_report(block["timing"])}
            inner = rec._ensure_part

            def timed(now_ns):
                before = rec.part_number
                if rec._should_rotate(now_ns) and io_thread:
                    rec.wait_for_writes()                              # under the I/O thread: its writes and the previous part's hand-over done first
                if rec._should_rotate(now_ns) and rec._close_pool is not None:
                    rec._close_pool.submit(lambda: None).result()      # the previous part's work done first, as between real 8 MB parts (minutes apart): this times the feed path alone
                t0 = time.perf_counter()
                inner(now_ns)
                if rec.part_number != before and before:
                    stalls.append((time.perf_counter() - t0) * 1e3)
            rec._ensure_part = timed
        with tempfile.TemporaryDirectory() as d:
            rec = drive(Path(d), rotate_bytes=60000, close_worker=close_worker, io_thread=io_thread, prepare=prepare)
            percentiles = [p["feed_health"]["timing"]["venues"]["BYBIT"]["latency_ns_p95"] for p in rec.parts]
        return stalls, percentiles

    def test_a_rotation_no_longer_blocks_the_feed_path_with_full_windows(self):
        off, p_off = self._rotation_stalls(False)
        on, p_on = self._rotation_stalls(True)
        self.assertEqual(p_off, p_on)                                   # the same health block values
        self.assertGreater(min(off), 20.0)                              # today: the inline close sorts 3 x 200k twice (tens of ms on this Mac, ~540 ms on the Tokyo VM)
        self.assertLessEqual(max(on), 5.0, on)                          # the owner's bound: 5 ms at a rotation

    def test_a_worker_failure_is_loud(self):
        from crypto_stat_arb.live_feed import PersistenceFailure

        def prepare(rec):
            def broken(*a, **k):
                raise OSError("disk full (injected)")
            rec._write_part_manifest = broken
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(PersistenceFailure):
                drive(Path(d), rotate_bytes=60000, close_worker=True, prepare=prepare)


class _Broken:
    """A real file handle that fails on its first write: `exc` is what the I/O thread meets (an injected disk error, or an unexpected exception that ends the thread)."""

    def __init__(self, real, exc):
        self.real, self.exc = real, exc

    def write(self, text):
        raise self.exc

    def flush(self):
        self.real.flush()

    def close(self):
        self.real.close()

    def fileno(self):
        return self.real.fileno()


class _Slow:
    """A real file handle whose every write takes `seconds` (a throttled disk)."""

    def __init__(self, real, seconds):
        self.real, self.seconds = real, seconds

    def write(self, text):
        time.sleep(self.seconds)
        return self.real.write(text)

    def flush(self):
        self.real.flush()

    def close(self):
        self.real.close()

    def fileno(self):
        return self.real.fileno()


class RecorderIoThread(unittest.TestCase):
    """RECORDER I/O THREAD (owner 4 Dec: "fix the event retention first, then the I/O thread"; switch recorder_io_thread, OFF). It replaces design A's writer process with the same
    acceptance: (a) every file, the hash chains and every manifest byte-identical to the inline path; (b) a rotation blocks the feed path under 5 ms with full windows; (c) a writer that
    dies fails the recorder closed at once and names what was not written; (d) a disk error is a PersistenceFailure, never a silent gap; (e) a throttled writer holds new quotes at the soft
    bound and fails closed at the hard bound. (f) is the standard gates with the switch off."""

    def _same(self, **kw):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            off = drive(Path(a), rotate_bytes=60000, **kw)
            on = drive(Path(b), rotate_bytes=60000, io_thread=True, **kw)
            self.assertEqual(file_hashes(Path(a)), file_hashes(Path(b)), kw)
            self.assertEqual(_manifests(Path(a)), _manifests(Path(b)), kw)
            self.assertEqual(len(off.parts), len(on.parts))
            self.assertGreater(len(on.parts), 5)
            self.assertFalse(on._io.thread.is_alive())                   # close() finished every write and ended the thread
            return on

    def test_a_the_same_files_and_manifests_per_record_flush(self):
        self._same()

    def test_a_the_same_files_and_manifests_bounded_flush_and_durable(self):
        for durable in (False, True):
            on = self._same(durable=durable, flush_every=200, flush_interval_ns=250_000_000)
            report = on.io_report()
            self.assertEqual((report["error"], report["switch"]), (None, "recorder_io_thread"))
            self.assertGreater(report["operations"], 0)

    def test_a_the_rotated_golden_holds_under_the_thread(self):
        with tempfile.TemporaryDirectory() as d:
            rec = drive(Path(d), rotate_bytes=60000, io_thread=True, flush_every=200, flush_interval_ns=250_000_000)
            got = file_hashes(Path(d))
        self.assertEqual(len(rec.parts), GOLDEN_ROTATED[0])
        self.assertEqual(hashlib.sha256("\n".join(f"golden/{k}:{v}" for k, v in sorted(got.items())).encode()).hexdigest(), GOLDEN_ROTATED[1])

    def test_a_and_b_the_health_block_is_the_same_and_a_rotation_stays_under_5_ms(self):
        off, p_off = RecorderCloseWorker._rotation_stalls(self, False)
        on, p_on = RecorderCloseWorker._rotation_stalls(self, True, io_thread=True)
        self.assertEqual(p_off, p_on)
        self.assertLessEqual(max(on), 5.0, on)

    def _fails(self, exc, after_part=1, **kw):
        from crypto_stat_arb.live_feed import PersistenceFailure
        seen = {}

        def prepare(rec):
            inner = rec._open_part

            def opened(now_ns):
                inner(now_ns)
                if rec.part_number == after_part:
                    rec.wait_for_writes()                                  # the thread has created the part's files
                    rec._canonical_handle._real = _Broken(rec._canonical_handle._real, exc)
            rec._open_part = opened
            rec.on_io_failure = lambda message: seen.setdefault("failed_at", time.perf_counter())
            seen["rec"] = rec
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(PersistenceFailure) as raised:
                drive(Path(d), rotate_bytes=60000, io_thread=True, prepare=prepare, **kw)
            seen["raised_at"] = time.perf_counter()
        return seen, str(raised.exception)

    def test_c_a_writer_that_dies_fails_closed_at_once_and_names_what_was_not_written(self):
        seen, message = self._fails(RuntimeError("writer killed (injected)"))
        self.assertIn("recorder I/O thread: RuntimeError: writer killed (injected)", message)
        self.assertIn("'canonical':", message)                             # the lines handed over and not written, per file
        self.assertIn("first_wire_ref", message)
        self.assertLess(seen["raised_at"] - seen["failed_at"], 0.010)     # the session's loop is told at once (on_io_failure); here the next write raised within 10 ms
        rec = seen["rec"]
        self.assertTrue(rec.persistence_error)
        self.assertFalse(rec._io.thread.is_alive())

    def test_d_a_disk_error_in_the_writer_is_a_persistence_failure(self):
        seen, message = self._fails(OSError(28, "No space left on device (injected)"), after_part=3, flush_every=200, flush_interval_ns=250_000_000)
        self.assertIn("OSError", message)
        self.assertIn("No space left on device (injected)", message)

    def test_d_a_close_worker_failure_under_the_thread_is_loud(self):
        from crypto_stat_arb.live_feed import PersistenceFailure

        def prepare(rec):
            def broken(*a, **k):
                raise OSError("disk full (injected)")
            rec._write_part_manifest = broken
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(PersistenceFailure):
                drive(Path(d), rotate_bytes=60000, io_thread=True, prepare=prepare)

    def _throttled(self, **bounds):
        from crypto_stat_arb.live_feed import PersistenceFailure
        held = []

        def prepare(rec):
            inner_open, inner_capture = rec._open_part, rec.capture_wire

            def opened(now_ns):
                inner_open(now_ns)
                rec.wait_for_writes()                                      # the thread has created the part's files
                rec._wire_handle._real = _Slow(rec._wire_handle._real, 0.004)

            def capture(**kw):
                held.append(rec.io_backlogged())
                time.sleep(0.0005)                                       # frames 0.5 ms apart (the synthetic feed has no pause of its own)
                return inner_capture(**kw)
            rec._open_part, rec.capture_wire = opened, capture
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(PersistenceFailure) as raised:
                drive(Path(d), rotate_bytes=10 ** 9, io_thread=True, prepare=prepare, **bounds)
        return held, str(raised.exception)

    def test_e_a_throttled_writer_holds_new_quotes_at_the_soft_bound_and_fails_closed_at_the_hard_lag(self):
        held, message = self._throttled(io_soft_lag_ns=20_000_000, io_hard_lag_ns=150_000_000)
        self.assertFalse(held[0])                                         # nothing held while the writer keeps up
        first = held.index(True)                                         # then the soft bound holds new quotes ...
        self.assertTrue(all(held[first:]))
        self.assertIn("hard bound", message)                             # ... and the hard bound fails the recorder closed
        self.assertIn("limit 150 ms", message)

    def test_e_the_hard_size_bound_fails_closed_too(self):
        held, message = self._throttled(io_soft_lag_ns=20_000_000, io_hard_lag_ns=60_000_000_000, io_hard_bytes=20_000)
        self.assertIn("bytes not written (limit 20000)", message)

    def test_the_switch_is_off_by_default_and_its_bounds_are_the_owners(self):
        settings = LiveFeedSettings()
        self.assertFalse(settings.recorder_io_thread)
        self.assertEqual((settings.recorder_io_soft_lag_ms, settings.recorder_io_hard_mb, settings.recorder_io_hard_lag_seconds), (500.0, 64.0, 30.0))
        with tempfile.TemporaryDirectory() as d:
            rec = drive(Path(d))
        self.assertIsNone(rec._io)
        self.assertIsNone(rec.io_report())


try:
    from test_session_replay import SLICES as _SLICES, stream as _hedge_stream
    from new_backtest.profiles import apply_profile as _apply_profile, load_profile as _load_profile
    from new_backtest.session_replay import SessionReplay as _SessionReplay
    _HAVE_SLICES = _SLICES.is_dir()
except Exception:                                    # pragma: no cover
    _HAVE_SLICES = False


@unittest.skipUnless(_HAVE_SLICES, "March slices not available (the profile needs a data root)")
class RecorderLagHoldInTheSession(unittest.TestCase):
    """(e), the session side: the recorder's soft bound holds NEW quotes only. The same maker-fill stream as SessionReplayEndToEnd: the hold is on from the moment the first quote is placed,
    so the resting bid still fills on the print and its hedge still goes out, while no further quote does."""

    def test_the_hedge_goes_out_while_new_quotes_are_held(self):
        profile = _load_profile("perp_perp_maker_taker_v1_5")
        cfg = _apply_profile(profile, dataset="mar2024", data_root=str(_SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_io_hold")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        rep = _SessionReplay(cfg, profile, stream=_hedge_stream())
        rep.session.recorder_lag_hold = lambda: bool(rep.session.oms.plans)        # the writer falls behind once the first quote is out, and never catches up
        r = rep.run()
        by_venue = {o["venue"]: o for o in r["orders"] if o["state"] == "FILLED"}
        self.assertEqual((by_venue["BYBIT"]["side"], by_venue["BYBIT"]["post_only"]), ("BUY", True))
        self.assertEqual((by_venue["BINANCE"]["side"], by_venue["BINANCE"]["post_only"]), ("SELL", False))      # the hedge is never held
        self.assertEqual(r["positions"], {"BYBIT:SOL-USDT-PERP": "1.0", "BINANCE:SOL-USDT-PERP": "-1.0"})
        self.assertEqual(len(rep.session.oms.plans), 1)                                # no second quote while held
        self.assertGreater(rep.session.signals_blocked_by_recorder_lag, 0)


class ConcurrencyC4Feed(unittest.IsolatedAsyncioTestCase):
    """12 Dec C4 (concurrency order): session.private_first and the feed half of oms.hedge_lag_cap, on the real live service. Both OFF by default."""

    def service(self, d):
        s = LiveOrderBookService(ROOT / "config" / "research.json", Path(d), "c4", LiveFeedSettings(venues=("BYBIT",), durable=False, arrival_stamp=True, trade_streams_enabled=False, udp_enabled=False))
        self.assertFalse(s.private_first)
        s._begin_connection("BYBIT")
        self.seen = []
        s.event_listener = lambda event, book, state, accepted: self.seen.append((event.sequence, book.sequence, s.deferred_canonical_row))
        return s

    @staticmethod
    def frame(u, px="100.0", qty="1", kind="delta"):
        return json.dumps({"topic": "orderbook.50.BTCUSDT", "type": kind, "ts": 1000 + u, "data": {"s": "BTCUSDT", "u": u, "seq": u, "b": [[px, qty]], "a": [["101.0", "1"]] if kind == "snapshot" else []}})

    def put(self, s, us, gap=False):
        from crypto_stat_arb.live_feed import _ArrivalBox
        box = s._arrival.setdefault("BYBIT", _ArrivalBox())
        s.arrival_stats.setdefault("BYBIT", {"frames": 0, "max_backlog_frames": 0, "max_arrival_to_processing_ns": 0, "backlog_resyncs": 0, "backlog_frames_discarded": 0})
        for u in us:
            box.queue.append((self.frame(u, px=f"{100 + u / 100:.2f}"), time.time_ns(), time.monotonic_ns()))
        return box

    async def test_queued_frames_are_applied_to_the_book_at_once_and_their_decision_steps_run_later_in_order(self):
        with tempfile.TemporaryDirectory() as d:
            s = self.service(d)
            s._process_websocket_frame("BYBIT", "wss://x", self.frame(1, kind="snapshot"), channel="orderbook.50.BTCUSDT", arrival=(time.time_ns(), time.monotonic_ns()))
            self.assertEqual(self.seen, [(1, 1, None)])
            box = self.put(s, range(2, 7))
            got = s.apply_queued_book_frames("BYBIT", 1_000_000_000)
            self.assertEqual((got["applied"], got["lag_ns"], len(box.queue), str(s.books["BYBIT"].best_bid)), (5, 0, 0, "100.06"))
            self.assertEqual(len(self.seen), 1)                                                  # no decision step inside the hedge
            await asyncio.sleep(0)
            self.assertEqual(self.seen[1:], [(u, 6, u) for u in range(2, 7)])                     # owed steps, in order, on the newest book, each with its own recorder row
            self.assertIsNone(s.deferred_canonical_row)
            self.assertTrue(s.stage_counts()["consistent"])
            # a later frame never overtakes an owed step
            self.put(s, [7])
            s.apply_queued_book_frames("BYBIT", 1_000_000_000)
            s._process_websocket_frame("BYBIT", "wss://x", self.frame(8), channel="orderbook.50.BTCUSDT", arrival=(time.time_ns(), time.monotonic_ns()))
            self.assertEqual([x[0] for x in self.seen[-2:]], [7, 8])
            s.recorder.close({})

    async def test_the_budget_bounds_it_and_the_lag_left_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            s = self.service(d)
            s._process_websocket_frame("BYBIT", "wss://x", self.frame(1, kind="snapshot"), channel="orderbook.50.BTCUSDT", arrival=(time.time_ns(), time.monotonic_ns()))
            box = self.put(s, range(2, 5))
            real = s._apply_and_record
            s._apply_and_record = lambda *a: (time.sleep(0.01), real(*a))[1]
            got = s.apply_queued_book_frames("BYBIT", 5_000_000)
            self.assertEqual((got["applied"], len(box.queue)), (1, 2))                           # the frame under way is finished, no other is started
            self.assertGreater(got["lag_ns"], 5_000_000)
            self.assertEqual(s.apply_queued_book_frames("BYBIT", 0)["applied"], 0)
            self.assertEqual(s.apply_queued_book_frames("BINANCE", 5_000_000)["applied"], 0)      # no connection: nothing to apply
            s.recorder.close({})

    async def test_a_frame_in_hand_is_never_passed_and_a_gap_ends_it_with_a_resync(self):
        with tempfile.TemporaryDirectory() as d:
            s = self.service(d)
            arrival = lambda: (time.time_ns(), time.monotonic_ns())
            s._process_websocket_frame("BYBIT", "wss://x", self.frame(1, kind="snapshot"), channel="orderbook.50.BTCUSDT", arrival=arrival())
            box = self.put(s, [3])
            inside = []
            s.pre_event_listener = lambda event: inside.append(s.apply_queued_book_frames("BYBIT", 1_000_000_000)["applied"])      # a timer's hedge, before frame 2 is applied
            s._process_websocket_frame("BYBIT", "wss://x", self.frame(2), channel="orderbook.50.BTCUSDT", arrival=arrival())
            self.assertEqual((inside, s.books["BYBIT"].state.value, len(box.queue)), ([0], "VALID", 1))
            s.pre_event_listener = None
            box.queue.clear()
            self.put(s, [3, 9, 10])                                                             # 4 to 8 are missing
            got = s.apply_queued_book_frames("BYBIT", 1_000_000_000)
            # 13 Dec: the refresh stops before the frame that would break the book: the hedge goes out on the newest good book, and the frame meets its fate on the normal path
            self.assertEqual((got["applied"], len(box.queue), s.books["BYBIT"].state.value, s.books["BYBIT"].sequence, s.books["BYBIT"].stats.gaps, box.error), (1, 2, "VALID", 3, 0, None))
            self.assertGreater(got["lag_ns"], 0)                                                # what is left is told to the cap
            await asyncio.sleep(0)
            s._process_websocket_frame("BYBIT", "wss://x", box.queue.popleft()[0], channel="orderbook.50.BTCUSDT", arrival=arrival())
            self.assertEqual((s.books["BYBIT"].state.value, s.books["BYBIT"].stats.gaps), ("GAP_DETECTED", 1))
            s.recorder.close({})

    async def test_the_refresh_stops_before_a_frame_that_crosses_the_book_or_cannot_be_read(self):
        with tempfile.TemporaryDirectory() as d:
            for k, bad in enumerate((self.frame(3, px="102.0"), self.frame(3).replace('"1"', '"x"'), "not json")):
                s = self.service(str(Path(d) / str(k)))
                s._process_websocket_frame("BYBIT", "wss://x", self.frame(1, kind="snapshot"), channel="orderbook.50.BTCUSDT", arrival=(time.time_ns(), time.monotonic_ns()))
                box = self.put(s, [2])
                box.queue.append((bad, time.time_ns(), time.monotonic_ns()))
                got = s.apply_queued_book_frames("BYBIT", 1_000_000_000)
                self.assertEqual((got["applied"], len(box.queue), s.books["BYBIT"].state.value, s.books["BYBIT"].sequence), (1, 1, "VALID", 2), bad)
            s.recorder.close({})

    async def test_a_hedge_while_the_next_frame_waits_its_turn_never_puts_a_later_frame_first(self):
        """Found 13 Dec in the Tokyo bursts (two sequence gaps, one hedge 1.2 s late, one never sent): the feed had taken a frame off the queue and waited for the private messages' turn; the fill that came
        in that turn refreshed the book from the queue, and the frame behind it went first."""
        for private_first in (True, False):
            for more in ((2, 3), (2,)):                                                          # a frame behind the one taken up, and none (the hedge takes the only one: the feed waits for the next)
                with self.subTest(private_first=private_first, frames=more), tempfile.TemporaryDirectory() as d:
                    s = self.service(d)
                    s.private_first = private_first
                    s._process_websocket_frame("BYBIT", "wss://x", self.frame(1, kind="snapshot"), channel="orderbook.50.BTCUSDT", arrival=(time.time_ns(), time.monotonic_ns()))
                    box = self.put(s, more)
                    box.task = asyncio.current_task()                                            # the reader is played by this test
                    applied = []

                    async def feed():
                        while s.books["BYBIT"].sequence < 4:
                            frame, arrival = await s._next_book_frame("BYBIT", None)
                            s._process_websocket_frame("BYBIT", "wss://x", frame, channel="orderbook.50.BTCUSDT", arrival=arrival)

                    async def fill():
                        applied.append(s.apply_queued_book_frames("BYBIT", 1_000_000_000)["applied"])
                        await asyncio.sleep(0.005)                                               # the feed finds its queue empty after the turn, and waits
                        self.put(s, range(max(more) + 1, 5))
                        box.event.set()
                    await asyncio.wait_for(asyncio.gather(feed(), fill()), 5)
                    self.assertEqual((s.books["BYBIT"].state.value, s.books["BYBIT"].sequence, [x[0] for x in self.seen]), ("VALID", 4, [1, 2, 3, 4]))
                    self.assertEqual((applied, s.arrival_stats["BYBIT"]["frames"]), ([len(more)], 3))
                    s.recorder.close({})

    async def test_private_first_a_private_message_in_the_socket_is_applied_before_the_next_market_frame(self):
        import socket

        async def run(on):
            with tempfile.TemporaryDirectory() as d:
                s = self.service(d)
                s.private_first = on
                a, b = socket.socketpair()
                a.setblocking(False)
                reader, _writer = await asyncio.open_connection(sock=a)
                order = []

                async def private():
                    await reader.readline()
                    order.append("private")

                async def market(name):
                    for i in range(12):
                        if on:
                            await s._private_turn()
                        else:
                            await asyncio.sleep(0)                      # today: one turn per frame
                        order.append(f"{name}{i}")
                        if name == "x" and i == 4:
                            b.send(b"fill\n")
                await asyncio.gather(private(), *(market(n) for n in "xyzuvw"))
                _writer.close()
                b.close()
                s.recorder.close({})
                return order.index("private") - order.index("x4")
        self.assertEqual(await run(True), 1)
        self.assertGreater(await run(False), 1)

    # The arrival buffer limit (additions, 2). Here at the end: placed earlier, they made a garbage collection land more often on the 5 ms RecorderCloseWorker times.
    async def test_the_buffer_limit_reloads_the_book_before_the_age_rule_and_the_book_is_rebuilt_in_order(self):
        """Owner 12 Dec (concurrency additions, 2): at the limit the queue is discarded as a whole, counted, the book marked stale and the connection resynchronised; no frame is taken out of the middle."""
        keep = {}
        on = await ArrivalStamp.run_service(self, True, 0.003, buffer_frames=100, keep=keep)          # 1,000 frames a second in, about 330 out: 100 waiting after about 0.15 s, long before the 1 s age limit
        self.assertGreaterEqual(on["arrival"]["limit_resyncs"], 2, on)
        self.assertEqual(on["arrival"]["backlog_resyncs"], on["arrival"]["limit_resyncs"], on)         # never the age rule here
        n = on["arrival"]["limit_resyncs"]
        self.assertTrue(99 * n <= on["arrival"]["backlog_frames_discarded"] <= 100 * n, on)           # 100 held: the one whose turn it is may still be applied
        self.assertLessEqual(on["arrival"]["max_backlog_frames"], 100, on)
        self.assertGreater(on["connections"], 2, on)
        self.assertGreaterEqual(on["stale"], on["arrival"]["limit_resyncs"], on)
        seen = [json.loads(r["original_frame"] if "original_frame" in r else r["frame_data"])["data"]["u"] for r in keep["wire"] if '"orderbook' in json.dumps(r)]
        self.assertTrue(seen and all(b == a + 1 or b == 1 for a, b in zip(seen, seen[1:])), seen[:50])             # each update follows the one before it, or a fresh snapshot starts again
        self.assertEqual(sum(u == 1 for u in seen), on["connections"])

    async def test_a_limit_that_is_not_reached_changes_nothing(self):
        on = await ArrivalStamp.run_service(self, True, 0.0, buffer_frames=500)
        self.assertEqual((on["arrival"]["backlog_resyncs"], on["connections"]), (0, 1), on)
        self.assertNotIn("limit_resyncs", on["arrival"])

    async def test_a_full_trade_queue_waits_in_the_connection_and_loses_no_trade(self):
        """Owner 12 Dec (concurrency additions, 2): a lost trade must never be silent. At the limit the reader stops taking: every trade is processed, once and in order, and the pauses are counted."""
        r = await RecorderWriteTimerAndTradeArrival.run_service(self, True, 0.004, buffer_frames=8)
        ids = [int(t["trade_id"][1:]) for t in r["trades"]]
        self.assertGreater(len(ids), 100)
        self.assertEqual(ids, list(range(len(ids))))
        self.assertGreater(r["trade_arrival"]["limit_pauses"], 1)
        self.assertGreater(r["trade_arrival"]["limit_paused_ns"], 0)
        self.assertLessEqual(r["trade_arrival"]["max_backlog_frames"], 8)

    def test_the_buffer_limit_key_is_checked_and_absent_from_every_profile(self):
        from crypto_stat_arb.config import session_limits_from_profile
        from new_backtest.profiles import SWITCHES, load_profile
        base = load_profile("perp_perp_maker_taker_v1_20")["oms"]["session_limits"]
        read = lambda **kw: session_limits_from_profile({"oms": {"session_limits": {**base, **kw}}}, 1.0)
        self.assertEqual(read(arrival_buffer_frames=2000)["arrival_buffer_frames"], 2000)
        self.assertNotIn("arrival_buffer_frames", read())
        for bad in (0, -1, 2.5, True, "2000"):
            with self.assertRaises(ValueError, msg=bad):
                read(arrival_buffer_frames=bad)
        with self.assertRaisesRegex(ValueError, "no arrival queue"):
            read(arrival_buffer_frames=2000, feed_arrival_stamp=False)
        with self.assertRaises(ValueError):
            LiveFeedSettings(arrival_buffer_frames=0).validate()
        self.assertIn("arrival_buffer_frames", next(s.note for s in SWITCHES if s.key == "oms.session_limits"))
        for f in sorted((ROOT / "profiles").glob("*.yaml")):
            self.assertNotIn("arrival_buffer_frames", f.read_text(), f.name)
