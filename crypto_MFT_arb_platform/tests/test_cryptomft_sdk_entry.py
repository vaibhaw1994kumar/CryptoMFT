"""NEW SDK BUILD: the SDK's own functions (cryptomft_sdk/_entry.py, _cli.py) and its safety rules.

- U10: a recording without part manifests, or with an unfinished raw hash, is refused before a replay; the refusal can be waived only with a reason.
- T4 / SDK01: no SDK name sends an order around the session's risk checks; there is no mainnet adapter.
- T7: `backtest.run_session` is `batch_backtest session` (same arguments), and T7c (the v1_18 3-hour identity through the SDK equals the
  command line, hash for hash) runs when CRYPTOMFT_SDK_IDENTITY=1 (a 3-hour replay; the build's gates run it).
- U14: `reports.release_evidence` reads the five section-18 items from a real run folder.
- T9d / U19: the command line has one subcommand per SDK module.
"""
from __future__ import annotations

import ast
import importlib
import inspect
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cryptomft_sdk
from cryptomft_sdk import _cli, _entry as E
from cryptomft_sdk import _layout as L

PLATFORM = Path(__file__).resolve().parents[1]
NP = PLATFORM.parent
BASELINE_RUN = NP / "out" / "integration" / "identity_baselines_3dec" / "v118_off_3h"
# the labels out/integration/day1/run_day.py passes (the pinned command-line run); a label is part of the manifest, so they must match
RUN_DAY_LABELS = ["EXPLORATORY", "recorder quality REJECTED; host clock UNKNOWN", "funding not included (no derivatives files locally); mark = mid",
                  "S1 table out-of-period (SOL, fitted March 2024)", "no own orders on the venues: simulated fills show mechanics only"]
# T7c passes the SAME path strings as the command-line run it is compared with (a gate export sets both variables to the checkout's paths)
SESSION_29OCT = Path(os.environ.get("CRYPTOMFT_SDK_RECORDING", str(NP / "data" / "live_sessions" / "solusdt" / "2026-10-29" / "SOLUSDT" / "e9b81728a3054812a48035a1b3e02d42")))
REGIME_BOUNDARIES = Path(os.environ.get("CRYPTOMFT_SDK_REGIME_BOUNDARIES", str(PLATFORM / "config" / "regime_boundaries_day1_2026-10-29_insample.json")))


def _part(root: Path, name: str, manifest: dict | None) -> Path:
    p = root / name
    p.mkdir(parents=True)
    if manifest is not None:
        (p / "live_part_manifest.json").write_text(json.dumps(manifest))
    return p


class RecordingRefusal(unittest.TestCase):
    def test_no_parts_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            r = E.verify_recording(d)
            self.assertTrue(r["refused"])
            self.assertIn("NO_PARTS", " ".join(r["reasons"]))

    def test_a_part_without_manifest_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            _part(Path(d), "part-000001", None)
            r = E.verify_recording(d)
            self.assertTrue(r["refused"])
            self.assertIn("PART_WITHOUT_MANIFEST", " ".join(r["reasons"]))

    def test_an_unfinished_raw_hash_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            p = _part(Path(d), "part-000001", {"files": {}})
            (p / E.RAW_MANIFEST).write_text(json.dumps({"raw_file_sha256": None}))      # a deferred close that never finished
            r = E.verify_recording(d)
            self.assertTrue(r["refused"])
            self.assertIn("RAW_SHA256_NONE", " ".join(r["reasons"]))

    def test_identity_is_deterministic_and_changes_with_a_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            _part(Path(d), "part-000001", {"files": {"raw": {"path": "raw.jsonl", "sha256": "ab" * 32}}})
            a = E.recording_identity(d)
            self.assertEqual(a, E.recording_identity(d))
            (Path(d) / "part-000001" / "live_part_manifest.json").write_text(json.dumps({"files": {"raw": {"path": "raw.jsonl", "sha256": "cd" * 32}}}))
            self.assertNotEqual(a["parts_manifest_sha256"], E.recording_identity(d)["parts_manifest_sha256"])

    def test_run_session_refuses_before_the_replay_starts(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("new_backtest.batch_backtest.main") as batch:
            with self.assertRaises(E.RecordingRefused):
                E.run_session("perp_perp_maker_taker_v1_18", Path(d) / "out", "10")          # no --recording
            with self.assertRaises(E.RecordingRefused):
                E.run_session("perp_perp_maker_taker_v1_18", Path(d) / "out", "10", "--recording", d)   # no parts
            batch.assert_not_called()

    def test_a_waiver_runs_and_is_recorded(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("new_backtest.batch_backtest.main", return_value=0) as batch:
            out = Path(d) / "out"
            res = E.run_session("perp_perp_maker_taker_v1_18", out, "10", recording_waiver="unit test")
            batch.assert_called_once_with(["session", "perp_perp_maker_taker_v1_18", str(out), "10"])
            rec = json.loads((out / "sdk" / "sdk_run_record.json").read_text())
            self.assertEqual(rec["recording_waiver"], "unit test")
            self.assertTrue(rec["recording_check"]["refused"])
            self.assertEqual(res.exit_code, 0)

    @unittest.skipUnless(SESSION_29OCT.exists(), "29 Oct recording not present")
    def test_the_29_oct_recording_passes(self):
        r = E.verify_recording(SESSION_29OCT, max_parts=50)
        self.assertFalse(r["refused"], r["reasons"])


class NoPathAroundRisk(unittest.TestCase):
    """SDK01 / T4: the SDK's own code never sends an order; orders go only through the session (risk, OMS) of the core commands."""

    SEND_WORDS = ("place_order", "submit_order", "send_order", "create_order", "post_order", "new_order")

    def test_sdk_own_code_calls_no_order_sending_method(self):
        pkg = Path(cryptomft_sdk.__file__).parent
        for path in pkg.glob("_*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Attribute):
                    with self.subTest(file=path.name, attr=node.attr):
                        self.assertNotIn(node.attr, self.SEND_WORDS)

    def test_no_mainnet_adapter_is_exposed(self):
        for sdk in L.SDK_MODULES:
            mod = importlib.import_module("cryptomft_sdk." + sdk)
            for n in mod.__all__:
                with self.subTest(module=sdk, name=n):
                    self.assertNotIn("mainnet", n.lower())

    def test_forward_starts_sessions_only_through_the_core_commands(self):
        src = inspect.getsource(E.start_paper)
        self.assertIn('core_cli("live-paper"', src)


class BuildOverride(unittest.TestCase):
    """The override is checked by the session command's own path (profiles.load_profile / apply_overrides / apply_profile)."""
    P = "perp_perp_maker_taker_v1_18"

    def test_a_known_key_gives_set_and_case(self):
        self.assertEqual(E.build_override(self.P, {"arb.net_ceiling_multiple": 1.0}, case="unit"),
                         ["--set", "arb.net_ceiling_multiple=1.0", "--case", "unit"])

    def test_an_unknown_key_is_refused(self):
        from new_backtest.profiles import ProfileError
        with self.assertRaises(ProfileError):
            E.build_override(self.P, {"arb.no_such_key": 1}, case="unit")
        with self.assertRaises(ProfileError):
            E.build_override(self.P, {"no_such_block.x": 1}, case="unit")

    def test_impact_level_three_is_refused(self):
        with self.assertRaises(ValueError):
            E.build_override(self.P, {"impact.level": 3}, case="unit")

    def test_a_case_label_is_required(self):
        from new_backtest.profiles import ProfileError
        with self.assertRaises(ProfileError):
            E.build_override(self.P, {"arb.net_ceiling_multiple": 1.0}, case="")


class CommandLine(unittest.TestCase):
    def test_one_subcommand_per_sdk_module(self):
        ap = _cli.build_parser()
        sub = [a for a in ap._actions if a.dest == "module"][0]
        self.assertEqual(set(sub.choices), {"version", *L.SDK_MODULES})

    def test_names_and_version(self):
        with mock.patch("builtins.print") as out:
            self.assertEqual(_cli.main(["books", "names"]), 0)
            self.assertEqual(_cli.main(["version"]), 0)
        self.assertIn("OrderBook", out.call_args_list[0].args[0])

    def test_backtest_session_passes_options_unchanged(self):
        with mock.patch.object(E, "run_session") as run:
            run.return_value = E.RunResult(Path("x"), 0, {}, {}, {}, {}, {})
            with mock.patch("builtins.print"):
                _cli.main(["backtest", "session", "--recording-waiver", "why", "P", "OUT", "180", "--recording", "R", "--size", "1"])
            run.assert_called_once_with("P", "OUT", "180", "--recording", "R", "--size", "1", recording_waiver="why")


class EndToEndExample(unittest.TestCase):
    """T11: examples/sdk_end_to_end.py part 1 runs offline on the tracked fixtures."""

    def test_part_one(self):
        import contextlib
        import io
        import runpy
        ns = runpy.run_path(str(PLATFORM / "examples" / "sdk_end_to_end.py"), run_name="sdk_example")
        buf = io.StringIO()
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(buf):
            ns["part1"](Path(d))
        text = buf.getvalue()
        self.assertIn("normalize: 2 canonical records, 0 rejected", text)
        self.assertIn("books: BINANCE BTC-USDT-SPOT state=VALID", text)
        self.assertIn("books: BYBIT BTC-USDT-SPOT state=VALID", text)


@unittest.skipUnless(BASELINE_RUN.exists(), "v1_18 3-hour baseline not present")
class ReleaseEvidence(unittest.TestCase):
    def test_five_items_from_a_real_run(self):
        ev = E.release_evidence(BASELINE_RUN)
        self.assertEqual(len(ev["items"]), 5)

    def test_load_run_reads_the_run_record(self):
        res = E.load_run(BASELINE_RUN)                 # the 3 Dec pin predates replay_hashes; decision_sha256 is None there, not an error
        self.assertIn("inputs", res.run_record)
        self.assertIsNone(res.exit_code)


@unittest.skipUnless(os.environ.get("CRYPTOMFT_SDK_IDENTITY") == "1" and SESSION_29OCT.exists(), "set CRYPTOMFT_SDK_IDENTITY=1 (3-hour replay)")
class IdentityThroughTheSdk(unittest.TestCase):
    """T7c: the v1_18 3-hour identity through cryptomft_sdk.backtest.run_session equals the pinned command-line run, file for file."""

    def test_v1_18_three_hours(self):
        from cryptomft_sdk import backtest
        from new_backtest.session_replay import compare_sessions
        rb = REGIME_BOUNDARIES
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "v118_off_3h"
            res = backtest.run_session("perp_perp_maker_taker_v1_18", out, "180", "--size", "1", "--hedge-min-notional", "5",
                                       "--regime-boundaries", str(rb), "--s0-audit", "--recording", str(SESSION_29OCT), "--date", "2026-10-29",
                                       "--dataset", "mar2024", *[x for lab in RUN_DAY_LABELS for x in ("--label", lab)])
            cmp = compare_sessions(str(BASELINE_RUN), str(out))
            self.assertTrue(cmp.get("equal"), cmp)
            cli_run = os.environ.get("CRYPTOMFT_SDK_CLI_RUN")       # a command-line run of the same code (the gates' run_day.py output)
            if cli_run:
                cli = E.load_run(cli_run)
                self.assertEqual((res.decision_sha256, res.accounting_sha256), (cli.decision_sha256, cli.accounting_sha256))


if __name__ == "__main__":
    unittest.main()
