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
    rec = RotatingLiveRecorder(out, "golden", rotate_seconds=3600.0, rotate_bytes=kw.pop("rotate_bytes", 256 * 1024 * 1024), durable=False, clock_ns=lambda: next(clock), **kw)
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

    async def run_service(self, arrival_stamp: bool, per_frame_cost_s: float, health_block: bool = False, keep: dict | None = None, close_worker: bool = False):
        ages = []
        with tempfile.TemporaryDirectory() as d:
            service = LiveOrderBookService(ROOT / "config" / "research.json", Path(d), "a9", LiveFeedSettings(venues=("BYBIT",), durable=False, reconnect_min_seconds=0.01, reconnect_max_seconds=0.02,
                                                                                                           arrival_stamp=arrival_stamp, trade_streams_enabled=False, udp_enabled=False, feed_health_block=health_block,
                                                                                                           recorder_close_worker=close_worker))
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

    async def run_service(self, trade_arrival: bool, trade_cost_s: float = 0.0):
        with tempfile.TemporaryDirectory() as d:
            service = LiveOrderBookService(ROOT / "config" / "research.json", Path(d), "a1f", LiveFeedSettings(
                venues=("BYBIT",), durable=False, reconnect_min_seconds=0.01, reconnect_max_seconds=0.02, arrival_stamp=True, trade_streams_enabled=True, udp_enabled=False,
                trade_arrival_stamp=trade_arrival))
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

    def _rotation_stalls(self, close_worker):
        monitor = _full_windows(ring_windows=close_worker)
        stalls = []

        def prepare(rec):
            rec.health_provider = (lambda: {"timing": monitor.report(capture=True)}) if close_worker else (lambda: {"timing": monitor.report()})
            if close_worker:
                rec.health_finish = lambda block: {**block, "timing": monitor.finish_report(block["timing"])}
            inner = rec._ensure_part

            def timed(now_ns):
                before = rec.part_number
                if rec._should_rotate(now_ns) and rec._close_pool is not None:
                    rec._close_pool.submit(lambda: None).result()      # the previous part's work done first, as between real 8 MB parts (minutes apart): this times the feed path alone
                t0 = time.perf_counter()
                inner(now_ns)
                if rec.part_number != before and before:
                    stalls.append((time.perf_counter() - t0) * 1e3)
            rec._ensure_part = timed
        with tempfile.TemporaryDirectory() as d:
            rec = drive(Path(d), rotate_bytes=60000, close_worker=close_worker, prepare=prepare)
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
