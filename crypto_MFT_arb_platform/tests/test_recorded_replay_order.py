"""A recorded session replays in the order it applied its events, not re-sorted by receive time."""

import asyncio
import json
from pathlib import Path
import gc
import tempfile
import unittest
from unittest import mock

from crypto_stat_arb.live_feed import LiveFeedSettings
from crypto_stat_arb.paper_live import LivePaperSession
from crypto_stat_arb.replay import RECEIVE_TIME_ORDER, RECORDED_ORDER, deterministic_order, replay_order
from crypto_stat_arb.runner import run_backtest
from test_live_feed import FakeConnector, FakeWebSocket, StepClock
from test_replay_order import book_event

ROOT = Path(__file__).parents[1]
CONFIG = ROOT / "config/research.json"


class ReplayOrderRuleTests(unittest.TestCase):
    def events(self):
        # A REST snapshot stamped at 19 applied after a delta of another venue stamped at 20.
        return [book_event("BINANCE", 101, 11), book_event("BYBIT", 10, 15, snapshot=True),
                book_event("BYBIT", 11, 20), book_event("BINANCE", 100, 19, snapshot=True)]

    def test_complete_ordinals_reproduce_the_recorded_order(self):
        events = self.events()
        shuffled = [events[2], events[0], events[3], events[1]]
        ordered, rule = replay_order(shuffled, [3, 1, 4, 2])
        self.assertEqual(rule, RECORDED_ORDER)
        self.assertEqual(ordered, events)                    # 20 before 19, as applied live

    def test_missing_or_repeated_ordinals_fall_back_to_receive_time(self):
        events = self.events()
        for ordinals in (None, [1, 2, None, 4], [1, 2, 2, 3], [1, 2, 3]):
            ordered, rule = replay_order(events, ordinals)
            self.assertEqual(rule, RECEIVE_TIME_ORDER, ordinals)
            self.assertEqual(ordered, deterministic_order(events))


class LivePaperReplayTests(unittest.TestCase):
    def run_paper(self, base: Path, yields_before_snapshot: int, *, stamp_before_waiting: bool = False, feed: dict | None = None, **paper_kwargs):
        """The live session from test_forward_testnet_calibration, with the REST snapshot
        returning after a set number of event-loop turns instead of a wall-clock sleep.

        ``stamp_before_waiting`` stamps the response before the frames drain, as a slow
        REST round trip does: the snapshot is then always applied after frames stamped
        later, whatever the event loop's scheduling."""
        binance = FakeWebSocket([json.dumps({"e": "depthUpdate", "E": 1000, "T": 1000, "s": "BTCUSDT",
                                             "U": 101, "u": 101, "b": [["59999.90", "2"]], "a": []})])
        bybit = FakeWebSocket([
            json.dumps({"topic": "orderbook.50.BTCUSDT", "type": "snapshot", "ts": 1000,
                        "data": {"s": "BTCUSDT", "u": 10, "b": [["60060.00", "1"]], "a": [["60060.10", "1"]]}}),
            json.dumps({"topic": "orderbook.50.BTCUSDT", "type": "delta", "ts": 1001,
                        "data": {"s": "BTCUSDT", "u": 11, "b": [["60060.00", "2"]], "a": []}}),
        ])
        clock = StepClock()

        async def http_getter(url, timeout):
            stamp = clock() if stamp_before_waiting else None
            for _ in range(yields_before_snapshot):
                await asyncio.sleep(0)
            return json.dumps({"lastUpdateId": 100, "bids": [["59999.90", "1"]],
                               "asks": [["60000.00", "1"]]}), stamp if stamp is not None else clock()

        paper = LivePaperSession(
            CONFIG, base / "live", "paper", LiveFeedSettings(
                max_events=4, reconnect_min_seconds=0.001, reconnect_max_seconds=0.002, durable=False,
                udp_enabled=False, trade_streams_enabled=False, **(feed or {})),
            websocket_connector=FakeConnector({"BINANCE": [binance], "BYBIT": [bybit]}),
            http_getter=http_getter, clock_ns=clock, tick_seconds=10, **paper_kwargs)
        return asyncio.run(asyncio.wait_for(paper.run(), timeout=5)), paper.output_dir

    def test_events_rebuilt_from_the_recording_give_the_same_session_files(self):
        # Owner 4 Dec (recorder-stall rethink): with events_from_recording the session keeps row numbers, not MarketEvents, and rebuilds the list from the recorder's canonical files
        # at the end. Same deterministic feed and clock: every file the paper session writes is the same as the in-memory path's, for each interleaving and with the memory cap hit.
        # Wall-clock fields differ between two runs of the SAME path (measured: OFF vs OFF differs in exactly these keys, and OFF vs ON in no other), so they are dropped; the
        # rest is compared exactly, and the files without them byte for byte.
        wall_clock = {"created_at", "approval_attestation_sha256", "closed_at_utc", "session_sha256", "wall_clock_stages", "recorder_write", "record_write_ns",
                      "events_from_recording", "recorder_io_hold", "recorder_io"}          # the switches' own summary entries (ON only), checked below

        def stable(text: str):
            def strip(value):
                if isinstance(value, dict):
                    return {k: strip(v) for k, v in value.items() if k not in wall_clock}
                if isinstance(value, list):
                    return [strip(v) for v in value]
                return value
            try:
                return strip(json.loads(text))
            except json.JSONDecodeError:
                return [strip(json.loads(line)) for line in text.splitlines() if line.strip()]

        # The last case turns the recorder's I/O thread on as well (owner 4 Dec, the thread after the retention fix): the rebuild reads files the thread has finished, since the recorder
        # is closed (thread drained) before the session ends.
        for yields, cap, io in ((0, None, False), (3, None, False), (0, 2, False), (3, None, True)):
            kwargs = {} if cap is None else {"max_events_in_memory": cap}
            with self.subTest(yields=yields, cap=cap, io_thread=io), tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
                off_summary, off_dir = self.run_paper(Path(a), yields, **kwargs)
                on_summary, on_dir = self.run_paper(Path(b), yields, events_from_recording=True, feed={"recorder_io_thread": io}, **kwargs)
                if io:
                    self.assertEqual(on_summary["recorder_io_hold"], {"signals_blocked_by_recorder_lag": 0})
                    self.assertIsNone(on_summary["live_feed"]["service"]["recorder_io"]["error"])
                names = sorted(p.name for p in off_dir.iterdir() if p.is_file())
                self.assertIn("canonical_events.jsonl", names)
                self.assertEqual(names, sorted(p.name for p in on_dir.iterdir() if p.is_file()))
                self.assertEqual(off_summary["events_dropped_from_memory"], on_summary["events_dropped_from_memory"])
                if cap is not None:
                    self.assertGreater(on_summary["events_dropped_from_memory"], 0)
                self.assertNotIn("events_from_recording", off_summary)
                self.assertEqual(on_summary["events_from_recording"], {"missing_after_persistence_failure": 0})
                for name in names:
                    left = (off_dir / name).read_bytes().replace(a.encode(), b"<base>")
                    right = (on_dir / name).read_bytes().replace(b.encode(), b"<base>")
                    if name.endswith((".json", ".jsonl")) and any(key.encode() in left for key in wall_clock):
                        left, right = left.decode("utf-8"), right.decode("utf-8")
                        self.assertEqual(stable(left), stable(right), f"{name} (yields {yields}, cap {cap})")
                    else:
                        self.assertEqual(left, right, f"{name} (yields {yields}, cap {cap})")

    def test_a_row_number_the_recording_does_not_hold_is_an_error(self):
        with tempfile.TemporaryDirectory() as a:
            _, _ = self.run_paper(Path(a), 0, events_from_recording=True)
        paper = LivePaperSession.__new__(LivePaperSession)
        from array import array

        class _Rec:
            session_dir = Path(tempfile.mkdtemp())
        paper._delivered_rows = array("q", [1])
        paper.service = type("S", (), {"recorder": _Rec()})()
        with self.assertRaises(RuntimeError):
            paper._events_from_recording()
        # After a persistence failure the session reports that failure: the rebuild returns what the files hold and counts the rest, never raising over it.
        self.assertEqual(paper._events_from_recording(strict=False), [])
        self.assertEqual(paper.events_missing_from_recording, 1)

    def test_the_rebuild_runs_with_the_session_heap_frozen_only_with_the_switch(self):
        # Owner 5 Dec: "freeze garbage collection during the rebuild, unfreeze after. Nothing else." The rebuild's full collections rescanned the whole session heap (Singapore VM:
        # 12 pauses up to 688 ms). With the switch on the heap is frozen for the rebuild only and thawed after, also when the strict rebuild raises; the collector itself stays on.
        # With the switch off nothing is frozen.
        frozen_before = gc.get_freeze_count()
        seen, rebuild = [], LivePaperSession._events_from_recording

        def spy_rebuild(paper_self, *a, **k):
            seen.append((gc.get_freeze_count() > frozen_before, gc.isenabled()))
            return rebuild(paper_self, *a, **k)
        with mock.patch.object(LivePaperSession, "_events_from_recording", spy_rebuild), tempfile.TemporaryDirectory() as a:
            self.run_paper(Path(a), 0, events_from_recording=True)
        self.assertEqual(seen, [(True, True)])
        self.assertEqual(gc.get_freeze_count(), frozen_before)
        freezes = []
        real_freeze = gc.freeze
        with mock.patch.object(gc, "freeze", lambda: (freezes.append(1), real_freeze())), tempfile.TemporaryDirectory() as a:
            self.run_paper(Path(a), 0)                                    # switch off: no freeze
        self.assertEqual(freezes, [])

        def raises(paper_self, *a, **k):
            raise RuntimeError("rebuild failed")
        with mock.patch.object(LivePaperSession, "_events_from_recording", raises), tempfile.TemporaryDirectory() as a, self.assertRaises(RuntimeError):
            self.run_paper(Path(a), 0, events_from_recording=True)
        self.assertEqual(gc.get_freeze_count(), frozen_before)            # thawed when the rebuild raises
        self.assertTrue(gc.isenabled())

    def test_replay_matches_the_session_for_every_interleaving(self):
        # Stamped early, the snapshot is applied after Bybit frames stamped later: the
        # interleaving windows-latest hit (paper 1 opportunity, receive-time replay 2).
        cases = [(turns, False) for turns in (0, 2, 4, 5, 6, 8, 20)] + [(turns, True) for turns in (5, 20)]
        for turns, early in cases:
            with self.subTest(turns=turns, stamp_before_waiting=early), tempfile.TemporaryDirectory() as directory:
                base = Path(directory)
                summary, paper_dir = self.run_paper(base, turns, stamp_before_waiting=early)
                rows = [json.loads(line) for line in (paper_dir / "canonical_events.jsonl").read_text().splitlines()]
                self.assertEqual([row["processing_ordinal"] for row in rows], list(range(1, len(rows) + 1)))
                replay = run_backtest(CONFIG, paper_dir / "canonical_events.jsonl", base / "replay")
                manifest = json.loads((base / "replay" / "manifest.json").read_text())
                self.assertEqual(manifest["replay_ordering"], RECORDED_ORDER)
                self.assertEqual(replay["opportunities"], summary["opportunities"])
                self.assertEqual(replay["net_pnl"], summary["net_pnl"])

    def test_the_diverging_interleaving_is_out_of_receive_time_order(self):
        with tempfile.TemporaryDirectory() as directory:
            _, paper_dir = self.run_paper(Path(directory), 20, stamp_before_waiting=True)
            stamps = [json.loads(line)["receive_ts_ns"]
                      for line in (paper_dir / "canonical_events.jsonl").read_text().splitlines()]
            self.assertNotEqual(stamps, sorted(stamps))      # the case receive-time replay got wrong


if __name__ == "__main__":
    unittest.main()
