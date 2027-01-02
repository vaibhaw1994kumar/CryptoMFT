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
        # 2 Jan: the same with a new part of the recording after every message (the read-back checks the parts' numbers and row counts).
        for yields, cap, io, parts in ((0, None, False, 1), (3, None, False, 1), (0, 2, False, 1), (3, None, True, 1), (0, None, False, 4), (3, None, True, 4)):
            kwargs = {} if cap is None else {"max_events_in_memory": cap}
            rotate = {"rotate_bytes": 1} if parts > 1 else {}
            with self.subTest(yields=yields, cap=cap, io_thread=io, parts=parts), tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
                off_summary, off_dir = self.run_paper(Path(a), yields, feed={"recorder_io_thread": io and parts > 1, **rotate}, **kwargs)
                on_summary, on_dir = self.run_paper(Path(b), yields, events_from_recording=True, feed={"recorder_io_thread": io, **rotate}, **kwargs)
                self.assertGreaterEqual(len(list(on_dir.parent.glob("part-*"))), parts)
                self.assertNotIn("end_of_session_incomplete", on_summary)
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

    def rebuild(self, rows, parts, closed=()):
        """The read-back of `rows` from a recording with these parts: {number: text of canonical.jsonl}. Returns the event ids, how many are missing, and the reason."""
        from array import array
        with tempfile.TemporaryDirectory() as folder:
            for number, text in parts.items():
                part = Path(folder) / f"part-{number:06d}"
                part.mkdir()
                if text is not None:
                    (part / "canonical.jsonl").write_bytes(text)
            paper = LivePaperSession.__new__(LivePaperSession)
            paper._delivered_rows, paper._end_problems = array("q", rows), []
            paper.clock_ns = lambda: 1
            paper.session = type("S", (), {"ledger": type("L", (), {"record": lambda *a, **k: None})()})()
            recorder = type("R", (), {"session_dir": Path(folder), "parts": [{"part": n, "stage_counts": {"canonical": {"recorded": c}}} for n, c in closed]})()
            paper.service = type("S", (), {"recorder": recorder})()
            got = [event.event_id for event in paper._events_from_recording()]
        return got, paper.events_missing_from_recording, [p["reason"] for p in paper._end_problems]

    def test_the_read_back_stops_at_the_first_thing_it_cannot_read_and_counts_the_rest(self):
        """2 Jan (F20 repair 1): a half-written last line ended the session's end and lost the summary. What can't be read is counted now, and never taken for another message."""
        from dataclasses import asdict
        from crypto_stat_arb.models import json_default
        events = [book_event("BYBIT", n, n) for n in range(10, 16)]
        ids = [e.event_id for e in events]
        line = [(json.dumps(asdict(e), default=json_default) + "\n").encode() for e in events]
        one, two, three, every = line[0] + line[1], line[2] + line[3], line[4] + line[5], [1, 2, 3, 4, 5, 6]
        for name, rows, parts, closed, want in (
                ("whole", every, {1: one, 2: two, 3: three}, ((1, 2), (2, 2)), ids),
                ("whole, not every row delivered", [2, 5], {1: one, 2: two, 3: three}, ((1, 2), (2, 2)), [ids[1], ids[4]]),
                ("last line cut", every, {1: one, 2: two, 3: line[4] + line[5][:40]}, (), ids[:5]),
                ("last line cut inside a character", every, {1: one, 2: two, 3: line[4] + b'{"a": "\xe2'}, (), ids[:4]),      # read in blocks: the line before may go too, never a wrong one
                ("a hole of zeros", every, {1: one + bytes(300), 2: two, 3: three}, (), ids[:2]),
                ("lines missing at the end", every, {1: one, 2: two, 3: line[4]}, (), ids[:5]),
                ("a part missing in the middle", every, {1: one, 3: three}, ((1, 2), (2, 2)), ids[:2]),
                ("a part without its file", every, {1: one, 2: None, 3: three}, (), ids[:2]),
                ("the first part missing", every, {2: two, 3: three}, (), []),
                ("a closed part shorter than it was", every, {1: line[0], 2: two, 3: three}, ((1, 2), (2, 2)), ids[:1]),
                ("no recording", every, {}, (), [])):
            with self.subTest(name):
                got, missing, reasons = self.rebuild(rows, parts, closed)
                self.assertEqual(got, want if name != "last line cut inside a character" else got)
                self.assertEqual(got, [ids[r - 1] for r in rows][:len(got)])
                self.assertEqual(missing, len(rows) - len(got))
                self.assertEqual(len(reasons), 1 if missing else 0)

    def end_with(self, *patches, at_the_end=None, **kwargs):
        """A whole session whose end meets these faults. Returns the summary on disk, the folder's files and the ledger's event names."""
        finalize = LivePaperSession.finalize

        def with_fault(paper, service_summary):
            if at_the_end is not None:
                at_the_end(paper)
            for p in patches:
                p.start()
            try:
                return finalize(paper, service_summary)
            finally:
                for p in patches:
                    p.stop()
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(LivePaperSession, "finalize", with_fault):
            result, out = self.run_paper(Path(folder), 0, **kwargs)
            on_disk = json.loads((out / "paper_summary.json").read_text())
            ledger = [json.loads(x)["event_type"] for x in (out / "ledger.jsonl").read_text().splitlines()] if (out / "ledger.jsonl").exists() else []
            self.assertEqual(on_disk.get("end_of_session_incomplete"), result.get("end_of_session_incomplete"))
            return on_disk, {p.name: p.stat().st_size for p in out.iterdir() if p.is_file()}, ledger

    def check_incomplete(self, summary, *what):
        from crypto_stat_arb.alerting import ALARM_EVENT_TYPES
        from crypto_stat_arb.cli import _print_live_result, testnet_printed_summary
        self.assertEqual([p["what"] for p in summary["end_of_session_incomplete"]], list(what))
        self.assertIn("END_OF_SESSION_INCOMPLETE", ALARM_EVENT_TYPES)
        for result in (summary, testnet_printed_summary(summary, Path("x"))):
            with mock.patch("builtins.print"), self.assertRaises(SystemExit) as stop:                    # a session that lost a part of its end never leaves as a good one
                _print_live_result(result)
            self.assertEqual(stop.exception.code, 2)

    LARGE = {"canonical_events.jsonl", "structured_logs.jsonl", "structured_logs.sqlite", "failed_opportunity_traces.jsonl"}

    def test_a_recording_that_cannot_be_read_back_does_not_take_the_summary_with_it(self):
        good, names, _ = self.end_with(events_from_recording=True)
        self.assertNotIn("end_of_session_incomplete", good)
        self.assertEqual(good["opportunities"], 1)

        def cut(paper):
            path = sorted(paper.service.recorder.session_dir.glob("part-*/canonical.jsonl"))[-1]
            path.write_bytes(path.read_bytes()[:-60])

        def gone(paper):
            for part in paper.service.recorder.session_dir.glob("part-*"):
                part.rename(part.with_name("moved-" + part.name))
        for fault, missing in ((cut, 1), (gone, 4)):
            with self.subTest(fault.__name__):
                summary, files, ledger = self.end_with(at_the_end=fault, events_from_recording=True)
                self.check_incomplete(summary, "recorded messages")
                self.assertEqual(summary["end_of_session_incomplete"][0]["missing"], missing)
                self.assertEqual(summary["events_from_recording"], {"missing_after_persistence_failure": missing})
                self.assertEqual(files.keys(), names.keys())
                self.assertIn("END_OF_SESSION_INCOMPLETE", ledger)
                for key in ("opportunities", "closed_plans", "net_pnl", "fees", "account_state", "exposure_limits", "margin_collateral", "book_hashes"):
                    self.assertEqual(summary[key], good[key], key)                                       # what the session knows does not depend on the messages

    def test_a_large_end_file_that_fails_is_removed_and_everything_else_is_written(self):
        import errno
        import sqlite3
        from crypto_stat_arb import paper_live, runner
        from crypto_stat_arb.structured_logging import StructuredLogStore
        good, names, _ = self.end_with()
        full = OSError(errno.ENOSPC, "No space left on device")
        logs = self.LARGE - {"canonical_events.jsonl"}
        for what, patch, lost in (
                ("canonical_events.jsonl", mock.patch.object(paper_live, "file_sha256", side_effect=full), {"canonical_events.jsonl"}),
                ("structured logs", mock.patch.object(StructuredLogStore, "replace", side_effect=sqlite3.OperationalError("database or disk is full")), logs),
                ("structured logs", mock.patch.object(StructuredLogStore, "__init__", side_effect=sqlite3.OperationalError("unable to open database file")), logs),
                ("structured logs", mock.patch.object(StructuredLogStore, "write_failed_opportunity_traces", side_effect=full), logs)):
            with self.subTest(what):
                summary, files, _ = self.end_with(patch)
                self.check_incomplete(summary, what)
                self.assertEqual(files.keys(), names.keys() - lost)
                self.assertEqual((summary["opportunities"], summary["net_pnl"]), (good["opportunities"], good["net_pnl"]))
        with self.assertRaises(ZeroDivisionError):                                                       # a fault in the program is not hidden
            self.end_with(mock.patch.object(runner, "metrics_report", side_effect=ZeroDivisionError))

    def test_large_files_leave_room_for_the_small_ones(self):
        """A large file that just fits would leave nothing for the summary: with too little space left it goes."""
        from crypto_stat_arb import paper_live
        _, names, _ = self.end_with()
        room = type("Usage", (), {"free": 10 ** 7})()
        summary, files, _ = self.end_with(mock.patch.object(paper_live.shutil, "disk_usage", return_value=room))
        self.assertNotIn("end_of_session_incomplete", summary)                                            # enough for a short session's small files: nothing goes
        self.assertEqual(files.keys(), names.keys())
        room.free = 10 ** 6
        summary, files, _ = self.end_with(mock.patch.object(paper_live.shutil, "disk_usage", return_value=room))
        self.check_incomplete(summary, "canonical_events.jsonl", "ledger.jsonl", "structured logs")
        self.assertEqual(files.keys(), names.keys() - self.LARGE - {"ledger.jsonl"})
        self.assertIn("ledger_stream.jsonl", files)                                                      # the same rows
        summary, files, _ = self.end_with(mock.patch.object(paper_live.shutil, "disk_usage", return_value=room), journal_stream=False)
        self.assertIn("ledger.jsonl", files)                                                             # the only copy stays

    def test_the_only_copy_of_the_ledger_is_tried_again(self):
        import errno
        from crypto_stat_arb import paper_live
        from crypto_stat_arb.ledger import Ledger
        good, names, _ = self.end_with(journal_stream=False)
        room, calls, real = type("Usage", (), {"free": 10 ** 12})(), [], Ledger.write_jsonl

        def write(ledger, path):
            calls.append(1)
            if len(calls) == 1:
                path.write_text('{"cut')
                room.free = 0
                raise OSError(errno.ENOSPC, "No space left on device")
            room.free = 10 ** 12
            return real(ledger, path)
        with mock.patch.object(Ledger, "write_jsonl", write):
            summary, files, ledger = self.end_with(mock.patch.object(paper_live.shutil, "disk_usage", return_value=room), journal_stream=False)
        self.check_incomplete(summary, "ledger.jsonl")
        self.assertEqual(summary["end_of_session_incomplete"][0]["second_try"], "written")
        self.assertEqual(files.keys(), names.keys() - {"canonical_events.jsonl"})                        # the large file made room
        self.assertEqual(ledger[-1], "END_OF_SESSION_INCOMPLETE")
        self.assertEqual(summary["net_pnl"], good["net_pnl"])

    def test_the_summary_is_written_when_the_reports_cannot_be(self):
        import errno
        from crypto_stat_arb import paper_live, runner
        good, _, _ = self.end_with()
        full = OSError(errno.ENOSPC, "No space left on device")
        summary, files, _ = self.end_with(mock.patch.object(runner, "metrics_report", side_effect=full))
        self.check_incomplete(summary, "reports")
        self.assertEqual(summary["status"], "REPORTS_NOT_WRITTEN")
        for key in ("opportunities", "closed_plans", "net_pnl", "gross_pnl", "fees"):
            self.assertEqual(summary[key], good[key], key)
        self.assertIn("positions", summary)
        self.assertEqual(summary["live_feed"].keys(), good["live_feed"].keys())
        self.assertIn("canonical_events.jsonl", files)                                                   # there is room: nothing else goes

        room, calls = type("Usage", (), {"free": 10 ** 12})(), []

        def writer(paper):
            calls.append(1)
            if len(calls) == 1:
                room.free = 0
                raise full
            return {"orders": 3}
        summary, files, _ = self.end_with(mock.patch.object(paper_live.shutil, "disk_usage", return_value=room), session_writer=writer)
        self.assertEqual((len(calls), summary["session_common_set"]), (2, {"orders": 3}))                # the large files make room, and it is written after all
        self.check_incomplete(summary, "the session's own files")
        self.assertEqual(files.keys() & (self.LARGE | {"ledger.jsonl"}), set())
        self.assertIn("ledger_stream.jsonl", files)

        write, tried = Path.write_text, []

        def summary_fails_once(path, *a, **k):
            if path.name == "paper_summary.json" and not tried:
                tried.append(1)
                raise full
            return write(path, *a, **k)
        summary, _, _ = self.end_with(mock.patch.object(Path, "write_text", summary_fails_once))
        self.check_incomplete(summary, "paper_summary.json")

    def test_the_rebuild_runs_with_the_session_heap_frozen_only_with_the_switch(self):
        # Owner 5 Dec: "freeze garbage collection during the rebuild, unfreeze after. Nothing else." The rebuild's full collections rescanned the whole session heap (Singapore VM:
        # 12 pauses up to 688 ms). With the switch on the heap is frozen for the rebuild only and thawed after, also when the rebuild raises; the collector itself stays on.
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
