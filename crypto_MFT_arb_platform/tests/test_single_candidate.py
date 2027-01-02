"""Single-candidate order, PART 2 (owner 21 Nov): the profile lifecycle registry (item 2), the CANDIDATE-only rule for every session that sends orders (item 3), the run overrides with their
case label and the effective-settings hash (item 4), the session replay's economics switch (item 5) and guard test A (item 5: every on/off and mode field registered, every numeric parameter labelled)."""
from __future__ import annotations

import dataclasses
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from crypto_stat_arb import config as core  # noqa: E402
from new_backtest import profiles as P  # noqa: E402
from new_backtest import session_replay as sr  # noqa: E402

CANDIDATE = "perp_perp_maker_taker_v1_20"
RUN = dict(dataset="mar2024", data_root="", pair="SOLUSDT", start_date="2026-10-29", end_date="2026-10-29", output_dir="")
NESTED_BLOCKS = ("arb", "maker", "venue_state", "agent_flow", "ack_latency")


class LifecycleRegistry(unittest.TestCase):
    def test_every_profile_file_is_in_the_registry_and_nothing_else_is(self):
        """Item 3: no new numbered or case profile files. A new file fails here until the owner gives it a lifecycle."""
        names = {p.stem for p in P.PROFILES_DIR.glob("*.yaml")}
        self.assertEqual(names, set(core.PROFILE_LIFECYCLE))

    def test_one_candidate_the_frozen_baselines_are_the_freeze_files_and_reference_control_keep_their_meaning(self):
        life = core.PROFILE_LIFECYCLE
        self.assertEqual([n for n, v in life.items() if v == core.CANDIDATE], [CANDIDATE])
        frozen = {p.name[: -len(".freeze.json")] for p in P.PROFILES_DIR.glob("*.freeze.json")}
        self.assertEqual({n for n, v in life.items() if v == core.FROZEN_BASELINE}, frozen)
        self.assertEqual({n for n, v in life.items() if v == core.OUT_OF_SCOPE}, {"legacy_v0", "spot_perp_basis_v1", "spot_spot_maker_taker_v1"})
        self.assertEqual(P.CONTROL_PROFILES, frozenset({"perp_perp_maker_taker_v1_1"}))                      # v1_1 stays the CONTROL
        self.assertEqual(P.profile_status("perp_perp_maker_taker_v1_1"), "CONTROL")
        self.assertEqual(life["perp_perp_maker_taker_v1_1"], core.ARCHIVED)                                 # its lifecycle is a separate field
        self.assertEqual(life["perp_perp_maker_taker_v1_18_case_exit_triggers"], core.ARCHIVED)

    def test_an_archived_profile_says_archived_profile_and_the_candidate_does_not(self):
        archived = P.apply_profile(P.load_profile("perp_perp_maker_taker_v1_17"), **RUN).release_identity
        self.assertEqual((archived["profile_lifecycle"], archived["lifecycle_flag"]), ("ARCHIVED", "ARCHIVED_PROFILE"))
        cand = P.apply_profile(P.load_profile(CANDIDATE), **RUN).release_identity
        self.assertEqual(cand["profile_lifecycle"], "CANDIDATE")
        self.assertNotIn("lifecycle_flag", cand)


class OnlyTheCandidateSendsOrders(unittest.TestCase):
    ARGS = dict(pair="SOLUSDT", venues=("bybit", "binance"), ticks={"bybit": 0.001, "binance": 0.001}, quantity_steps={"bybit": 0.1, "binance": 0.01}, size_base=1.0)

    def _cfg(self, name):
        raw, _ = core.raw_config_from_profile(P.load_profile(name), **self.ARGS)
        return core.config_from_raw(raw)[0]

    def test_venue_testnet_refuses_every_profile_but_the_candidate(self):
        from crypto_stat_arb.testnet import TestnetVenueAdapter
        from crypto_stat_arb.session import ExecutionMode, TradingSession
        for name in ("perp_perp_maker_taker_v1_17", "perp_perp_maker_taker_v1_9", "perp_perp_maker_taker_v1_18_case_exit_triggers"):
            cfg = self._cfg(name)
            with self.assertRaisesRegex(ValueError, "CANDIDATE", msg=name):
                TradingSession(cfg, execution_mode=ExecutionMode.VENUE_TESTNET, live_data=True, adapters={v: TestnetVenueAdapter(v, lambda request, secret: []) for v in cfg.venues})
        cfg = self._cfg(CANDIDATE)
        TradingSession(cfg, execution_mode=ExecutionMode.VENUE_TESTNET, live_data=True, adapters={v: TestnetVenueAdapter(v, lambda request, secret: []) for v in cfg.venues})

    def test_paper_without_sends_runs_any_profile_and_its_setup_says_which_lifecycle(self):
        from crypto_stat_arb.session import ExecutionMode, TradingSession
        cfg = self._cfg("perp_perp_maker_taker_v1_17")
        TradingSession(cfg, execution_mode=ExecutionMode.INTERNAL_PAPER, live_data=True)          # no refusal: nothing is sent
        setup = sr.live_paper_setup("perp_perp_maker_taker_v1_17")
        self.assertEqual({k: setup["profile_lifecycle"][k] for k in ("lifecycle", "candidate_evidence")}, {"lifecycle": "ARCHIVED", "candidate_evidence": False})
        self.assertTrue(sr.live_paper_setup(CANDIDATE)["profile_lifecycle"]["candidate_evidence"])


class OverridesAndTheEffectiveHash(unittest.TestCase):
    def test_an_override_needs_a_case_label(self):
        with self.assertRaisesRegex(P.ProfileError, "case label"):
            P.apply_overrides(P.load_profile(CANDIDATE), ["arb.close_pairs=off"])

    def test_the_file_hash_stays_the_effective_hash_moves_and_both_are_recorded(self):
        plain = P.apply_profile(P.apply_overrides(P.load_profile(CANDIDATE), []), **RUN).release_identity
        case = P.apply_profile(P.apply_overrides(P.load_profile(CANDIDATE), ["arb.close_unfilled_after_s=0.0", "decision_status.case2i_passed=false"], "item test"), **RUN).release_identity
        self.assertEqual(plain["profile_sha256"], case["profile_sha256"])                         # the FILE hash is the file on disk
        self.assertNotEqual(plain["effective_settings_sha256"], case["effective_settings_sha256"])
        self.assertEqual((case["overrides"], case["case_label"]), (["arb.close_unfilled_after_s=0.0", "decision_status.case2i_passed=false"], "item test"))
        self.assertEqual((plain["overrides"], plain["case_label"]), ([], None))
        self.assertEqual(plain["effective_settings_sha256"], P.effective_settings_sha256(P.load_profile(CANDIDATE)))        # stable across loads

    def test_compare_sessions_tells_an_override_run_from_a_plain_run_and_skips_runs_without_the_hash(self):
        def manifest(d: Path, h):
            d.mkdir()
            (d / "session_manifest.json").write_text(json.dumps({"manifest": {"release_identity": {} if h is None else {"effective_settings_sha256": h}}, "run": {}}))
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            manifest(t / "a", "1" * 64); manifest(t / "b", "2" * 64); manifest(t / "c", None); manifest(t / "d", "1" * 64)
            self.assertFalse(sr.compare_sessions(t / "a", t / "b")["equal"])
            self.assertTrue(sr.compare_sessions(t / "a", t / "c")["equal"])                     # a run from before 21 Nov carries no hash: not compared
            self.assertTrue(sr.compare_sessions(t / "a", t / "d")["equal"])

    def test_the_command_refuses_a_profile_whose_runtime_is_another_engine(self):
        cfg = P.apply_profile(P.load_profile("perp_perp_maker_taker_v1_4"), **RUN)                # runtime: backtester
        with self.assertRaisesRegex(P.ProfileError, "this command runs the 'session' engine"):
            P.require_runtime(cfg, "perp_perp_maker_taker_v1_4", engine="session")
        P.require_runtime(cfg, "perp_perp_maker_taker_v1_4")                                     # every existing caller: unchanged
        P.require_runtime(P.apply_profile(P.load_profile(CANDIDATE), **RUN), CANDIDATE, engine="session")


class GuardA(unittest.TestCase):
    """Item 5, guard test A: every field of the profile's nested blocks is a registered switch (an on/off or mode field) or a numeric parameter with a label (ASSUMED, MEASURED or APPROVED)."""

    def test_every_field_is_registered_or_labelled_for_the_candidate(self):
        cfg = P.apply_profile(P.load_profile(CANDIDATE), **RUN)
        registered = {s.key for s in P.SWITCHES}
        missing = [f"{b}.{f.name}" for b in NESTED_BLOCKS for f in dataclasses.fields(getattr(cfg, b))
                   if f"{b}.{f.name}" not in registered and f"{b}.{f.name}" not in P.PARAMETER_LABELS]
        self.assertEqual(missing, [], "register the switch in profiles.SWITCHES or label the parameter in profiles.PARAMETER_LABELS")
        self.assertEqual(set(P.PARAMETER_LABELS) & registered, set())                            # a key is one or the other
        bad = {k: v[0] for k, v in P.PARAMETER_LABELS.items() if v[0] not in P.PARAMETER_LABEL_VALUES or not v[1]}
        self.assertEqual(bad, {})

    def test_the_named_fields_are_registered_and_the_do_not_quote_note_matches_the_files(self):
        keys = {s.key: s for s in P.SWITCHES}
        for k in ("maker.postonly_amend_cross", "arb.block_on_toxic", "maker.exclude_rpi_trades", "maker.captured_depth_action", "agent_flow.enabled", "maker.queue_model", "venue_state.depth_quality"):
            self.assertIn(k, keys)
        self.assertFalse(any("do_not_quote" in P.load_profile(p) for p in P.PROFILES_DIR.glob("*.yaml")))
        self.assertIn("absent in EVERY profile file", keys["do_not_quote"].note)


class SwitchDecisions(unittest.TestCase):
    def test_the_eight_owner_decisions_are_recorded_on_registered_switches_and_change_no_value(self):
        """Owner 21 Nov (item 5, pilot): four OFF BY DECISION, two inert, two scenario numbers; v1_18's values are the ones PART 1 reported."""
        keys = {s.key for s in P.SWITCHES}
        self.assertEqual(set(P.SWITCH_DECISIONS) - keys, set())
        self.assertEqual({k for k, v in P.SWITCH_DECISIONS.items() if v[0] == "OFF_BY_DECISION"}, {"do_not_quote", "trace_rejects", "maker.level_creator_trade_only", "arb.end_of_session_utc_s"})
        cfg = P.apply_profile(P.load_profile(CANDIDATE), **RUN)
        self.assertNotIn("do_not_quote", P.load_profile(CANDIDATE))
        self.assertFalse(cfg.trace_rejects)
        self.assertFalse(cfg.maker.level_creator_trade_only)
        self.assertEqual(cfg.arb.end_of_session_utc_s, -1.0)
        self.assertNotIn("time_stop", cfg.arb.close_triggers)
        self.assertNotIn("funding", cfg.arb.close_triggers)


class SessionEconomicsSwitch(unittest.TestCase):
    def _run(self, out: Path, economics: bool):
        from test_session_replay import RecordedReplayAndDecomposedMarkouts as R, RunRecordInterlockAndCompare as W
        cap = out.parent / "capture"
        if not cap.exists():
            W._record(cap)
        replay = R()._replay()
        replay.config.session_economics = economics
        result = replay.run_recorded(sr.iter_recorded_events(cap))
        sr.write_result(result, out)
        sr.write_evidence(replay, result, out)
        return {p.name for p in out.iterdir()}

    def test_off_writes_nothing_new_and_on_writes_the_core_economics_and_the_gate(self):
        self.assertFalse(P.apply_profile(P.load_profile("perp_perp_maker_taker_v1_17"), **RUN).session_economics)
        with tempfile.TemporaryDirectory() as tmp:
            off = self._run(Path(tmp) / "off", False)
            on = self._run(Path(tmp) / "on", True)
            self.assertEqual(off & set(sr.ECONOMICS_FILES), set())
            self.assertEqual(on - off, set(sr.ECONOMICS_FILES))                                   # additive: nothing renamed or removed
            self.assertFalse(any(n.startswith("session_") for n in sr.ECONOMICS_FILES))
            rec = json.loads((Path(tmp) / "on" / "economic_reconciliation.json").read_text())
            gate = json.loads((Path(tmp) / "on" / "economics_gate.json").read_text())
            self.assertTrue(rec["status"])                                                         # the core reconciliation status (e.g. RECONCILED, INCOMPLETE, FAIL)
            self.assertEqual(gate["reconciliation"], rec["status"])
            cmp = sr.compare_sessions(Path(tmp) / "off", Path(tmp) / "on", skip=(sr.RUN_RECORD, *sr.ECONOMICS_FILES))
            self.assertTrue(cmp["equal"], cmp["different"])                                     # the switch changes no other output


class PaperTakesTheDatedTickGrid(unittest.TestCase):
    """Owner 3 Dec (v1_18 re-pin with arb_ticks_from_dataset on): a paper session no longer refuses the switch. On, its strategy rounds with the instruments' tick (the venue's dated grid, the one
    the replay takes from the run's dataset), not the profile's arb.venue_ticks. Off: the profile's ticks, as before."""

    def _strategy(self, tmp: Path, overrides):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_paper_queue_sim import LivePaperRunsTheProfileStrategy as L
        from crypto_stat_arb.live_feed import LiveFeedSettings
        from crypto_stat_arb.paper_live import LivePaperSession
        (tmp / "cfg").mkdir(parents=True)
        cfg_file = L().build_config(tmp / "cfg", "perp_perp_maker_taker_v1_17")
        setup = sr.live_paper_setup("perp_perp_maker_taker_v1_17", overrides=overrides, case_label="tick_grid" if overrides else None)
        paper = LivePaperSession(cfg_file, tmp / "paper", "tick-grid", LiveFeedSettings(udp_enabled=False, binance_market="linear", bybit_market="linear", durable=False),
                                 queue_simulation=setup["queue_simulation"], session_kwargs=setup["session_kwargs"], strategy_builder=setup["strategy_builder"], tick_seconds=3600)
        return paper, paper.session.strategy.strategy

    def test_on_the_paper_strategy_rounds_with_the_instruments_tick(self):
        with tempfile.TemporaryDirectory() as tmp:
            paper, off = self._strategy(Path(tmp) / "off", None)
            self.assertEqual(dict(off.config.venue_ticks), {"bybit": 0.001, "binance": 0.001})           # v1_17's profile grid (the March-2024 one)
            grid = ["arb.venue_ticks.bybit=0.05", "arb.venue_ticks.binance=0.05"]                         # a profile grid unlike the instruments' (this config's dated grid is March 2024's)
            paper, kept = self._strategy(Path(tmp) / "kept", grid)
            self.assertEqual(dict(kept.config.venue_ticks), {"bybit": 0.05, "binance": 0.05})
            paper, on = self._strategy(Path(tmp) / "on", grid + ["arb_ticks_from_dataset=true"])
            want = {v: float(paper.cfg.instruments.get(v.upper(), paper.cfg.instrument_id).tick_size) for v in ("bybit", "binance")}
            self.assertEqual(dict(on.config.venue_ticks), want)
            self.assertNotEqual(want, {"bybit": 0.05, "binance": 0.05})


class GuardB(unittest.TestCase):
    """Owner 21 Nov (items 4 and 6 b): guard B, the common set of files every session runtime writes. The replay (economics and latency_report on, as in v1_18) and a paper session (the paper writer
    handed in by live_paper_setup) both write it; session_decision_events.jsonl absent means none."""

    def _replay(self, out: Path, **switches):
        from test_phase3 import _replay_run
        return _replay_run(out, **switches)

    def _paper(self, tmp: Path, **setup_kw):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_paper_queue_sim import LivePaperRunsTheProfileStrategy as L
        from crypto_stat_arb.live_feed import LiveFeedSettings
        from crypto_stat_arb.paper_live import LivePaperSession
        helper = L()
        (tmp / "cfg").mkdir(parents=True)
        cfg_file = helper.build_config(tmp / "cfg", CANDIDATE)
        setup = sr.live_paper_setup(CANDIDATE, **setup_kw)
        paper = LivePaperSession(cfg_file, tmp / "paper", "guard-b", LiveFeedSettings(udp_enabled=False, binance_market="linear", bybit_market="linear", durable=False),
                                 queue_simulation=setup["queue_simulation"], session_kwargs=setup["session_kwargs"], strategy_builder=setup["strategy_builder"], tick_seconds=3600,
                                 profile_lifecycle=setup["profile_lifecycle"], session_writer=setup["session_writer"])
        return helper, paper

    def test_the_rule_absent_means_none_and_a_missing_file_is_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for name in sr.COMMON_SESSION_SET:
                (d / name).write_text("{}\n")
            self.assertEqual(sr.common_set_problems(d), [])                                       # no session_decision_events.jsonl: not a gap
            (d / "session_decision_events.jsonl").write_text("not json\n")
            self.assertEqual(sr.common_set_problems(d), ["session_decision_events.jsonl: line 1 is not JSON"])
            (d / "session_decision_events.jsonl").unlink()
            (d / "latency_report.json").unlink()
            self.assertEqual(sr.common_set_problems(d), ["missing latency_report.json"])

    def test_the_replay_writes_the_common_set_with_the_candidates_switches_and_latency_report_is_observe_only(self):
        self.assertTrue(P.apply_profile(P.load_profile(CANDIDATE), **RUN).latency_report)
        self.assertFalse(P.apply_profile(P.load_profile("perp_perp_maker_taker_v1_17"), **RUN).latency_report)
        with tempfile.TemporaryDirectory() as tmp:
            self._replay(Path(tmp) / "off", session_economics=True)
            self._replay(Path(tmp) / "on", session_economics=True, latency_report=True)
            self.assertEqual(sr.common_set_problems(Path(tmp) / "off"), ["missing latency_report.json"])
            self.assertEqual(sr.common_set_problems(Path(tmp) / "on"), [])
            off = {p.name for p in (Path(tmp) / "off").iterdir()}
            on = {p.name for p in (Path(tmp) / "on").iterdir()}
            self.assertEqual(on - off, {"latency_report.json"})
            cmp = sr.compare_sessions(Path(tmp) / "off", Path(tmp) / "on", skip=(sr.RUN_RECORD, "latency_report.json"))
            self.assertTrue(cmp["equal"], cmp["different"])                                       # observe-only
            doc = json.loads((Path(tmp) / "on" / "latency_report.json").read_text())
            self.assertTrue(doc["clock"].startswith("MODEL_DERIVED"))
            self.assertTrue(all(isinstance(v, int) for v in doc["wall_clock_stages"]["counts"].values()))
            self.assertNotIn("p50_ns", json.dumps(doc["wall_clock_stages"]))                       # host timings are not in a replay file
            self._replay(Path(tmp) / "on2", session_economics=True, latency_report=True)
            self.assertEqual((Path(tmp) / "on" / "latency_report.json").read_bytes(), (Path(tmp) / "on2" / "latency_report.json").read_bytes())     # repeats byte for byte

    def test_a_paper_session_writes_the_common_set_through_the_shared_writer(self):
        with tempfile.TemporaryDirectory() as tmp:
            helper, paper = self._paper(Path(tmp))
            try:
                helper.feed(paper, 5)
                paper.service.recorder.close({})                                                         # as in a real session: the recording is closed before the end reads it back
                summary = paper.finalize({"venues": {}})
                self.assertNotIn("end_of_session_incomplete", summary)
                self.assertEqual(summary["events_from_recording"], {"missing_after_persistence_failure": 0})
                self.assertEqual(summary["canonical_events_delivered"], 10)
                self.assertNotEqual(summary.get("status"), "NO_MARKET_DATA")
                self.assertEqual(sr.common_set_problems(paper.output_dir), [])
                manifest = json.loads((paper.output_dir / "session_manifest.json").read_text())
                self.assertEqual((manifest["runtime"], manifest["profile"], manifest["intent_journal"]), ("paper", CANDIDATE, "streamed per record (W2a)"))
                self.assertEqual(set(manifest) & {"manifest", "events", "grid_snaps", "fills_by_source"}, set())     # no replay-only section
                self.assertEqual((manifest["markout_decomposed"]["rows"], manifest["markout_decomposed"]["messages"]), (0, 10))                # owner 2 Jan 2027: operations.paper_markouts; no fill here
                self.assertEqual(summary["session_common_set"]["orders"], len((paper.output_dir / "session_orders.jsonl").read_text().splitlines()))
                self.assertIn("session_orders.jsonl", summary["session_common_set"]["files"])
            finally:
                helper.close(paper)

    ROWS = "session_markouts_decomposed.jsonl"

    def _price_moves(self, tmp, on=True, patch=None, missing=0):
        """A paper session of twenty messages, 1 ms apart, and one fill after the fifth; (its manifest, its files, its summary)."""
        from unittest import mock
        helper, paper = self._paper(Path(tmp), overrides=["markout_horizons_s=[0.002, 30.0]"] + ([] if on else ["operations.paper_markouts=false"]), case_label="paper_markouts")
        try:
            self.assertEqual(paper.session.markouts is None, on)
            helper.feed(paper, 10)
            at = 1_700_000_000_005_500_000
            paper.session.ledger.record("FILL", at, fill_id="f1", venue="BYBIT", instrument_id=paper.cfg.instrument_id, parent_id="p", opportunity_id="o", fee="0", fill_notional="100", average_price="100", side="BUY", fill_price="100.000", fill_quantity="1", fee_delta="0", cumulative_filled_quantity="1", order_id="x",
                                        order={"post_only": True, "state_updates": [{"cumulative_filled_quantity": "1", "event_ts_ns": at - 4_000_000}]})
            paper.service.recorder.close({})
            if missing:
                path = sorted(paper.service.recorder.session_dir.glob("part-*/canonical.jsonl"))[0]
                path.write_text("".join(path.read_text().splitlines(True)[:-missing]))
            with (patch or mock.patch.object(sr, "REPLAY_HEDGE_PRICE_BASIS", sr.REPLAY_HEDGE_PRICE_BASIS)):
                summary = paper.finalize({"venues": {}})
            return json.loads((paper.output_dir / "session_manifest.json").read_text()), {p.name: p.read_text(errors="replace") for p in paper.output_dir.iterdir() if p.is_file()}, summary
        finally:
            helper.close(paper)

    def test_a_paper_session_writes_the_price_moves_only_with_the_switch(self):
        """2 Jan 2027 (operations.paper_markouts, on in v1_20)."""
        with tempfile.TemporaryDirectory() as tmp:
            off, files_off, summary_off = self._price_moves(Path(tmp) / "off", on=False)
            on, files, summary = self._price_moves(Path(tmp) / "on")
        self.assertNotIn(self.ROWS, files_off)
        self.assertNotIn("markout_decomposed", off)
        self.assertIn("markout decomposition", off["not_in_a_paper_manifest"])
        self.assertNotIn("markout decomposition", on["not_in_a_paper_manifest"])
        self.assertEqual(set(files) - set(files_off), {self.ROWS})
        rows = [json.loads(x) for x in files[self.ROWS].splitlines()]
        self.assertEqual([(r["horizon_s"], r["at_end"], r["role"]) for r in rows], [(0.002, False, "maker"), (30.0, True, "maker")])
        section = on["markout_decomposed"]
        self.assertEqual(section["by_venue_role"]["BYBIT|maker"]["0.002s"]["n"], 1)
        self.assertEqual((section["messages"], section["messages_missing"], section["fills_skipped_no_mid_before"]), (20, 0, 0))
        self.assertIn("our clock", section["clock"])                                                         # simulated venues: the same clock as the replay
        self.assertEqual(summary["session_common_set"]["markout_rows"], 2)
        self.assertNotIn("markout_rows", summary_off["session_common_set"])

    def test_price_moves_that_fail_or_miss_messages_say_so_and_cost_nothing_else(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            good, files, _ = self._price_moves(Path(tmp) / "good")
            bad, files_bad, summary = self._price_moves(Path(tmp) / "bad", patch=mock.patch.object(sr, "walk_markouts", side_effect=KeyError("x")))
            self.assertEqual(bad["markout_decomposed"], {"status": "NOT_WORKED_OUT", "reason": "KeyError: 'x'"})
            self.assertEqual(set(files) - set(files_bad), {self.ROWS})
            self.assertEqual(summary["session_common_set"]["markout_rows"], 0)
            self.assertNotIn("end_of_session_incomplete", summary)

            dump, real = [], json.dumps

            def second_row_fails(row, *a, **k):
                if isinstance(row, dict) and "horizon_s" in row:
                    dump.append(1)
                    if len(dump) == 2:
                        raise OSError(28, "No space left on device")
                return real(row, *a, **k)
            torn, files_torn, _ = self._price_moves(Path(tmp) / "torn", patch=mock.patch.object(json, "dumps", second_row_fails))
            self.assertIn("No space left", torn["markout_decomposed"]["reason"])
            self.assertNotIn(self.ROWS, files_torn)                                                          # half a file would look whole

            cut, files_cut, summary = self._price_moves(Path(tmp) / "cut", missing=4)
            self.assertEqual((cut["markout_decomposed"]["messages"], cut["markout_decomposed"]["messages_missing"]), (16, 4))      # up to where they can be read, and the gap is named
            self.assertIn(self.ROWS, files_cut)

    def test_both_runtimes_build_their_rows_with_one_function(self):
        import inspect
        self.assertIn("session_records(s, self.shim)", inspect.getsource(sr.SessionReplay.result))
        self.assertIn("session_records(s, shim)", inspect.getsource(sr.paper_session_writer))
        self.assertIn("write_session_common(result, out_dir)", inspect.getsource(sr.write_result))
        self.assertIn("write_session_common(rec, paper.output_dir", inspect.getsource(sr.paper_session_writer))


if __name__ == "__main__":
    unittest.main()


class TestLifecycleState(unittest.TestCase):
    """Owner 3 Dec (client proof 5a, decision (a)): a TEST lifecycle for profiles that exist only to exercise mechanics (the routing modes dynamic_role and split on a replay). A TEST profile
    replays with every output labelled "mechanics only, inputs ASSUMED", is never the candidate and never sends orders."""

    def test_the_state_exists_and_is_the_one_the_replay_reads(self):
        self.assertEqual(core.TEST, "TEST")
        self.assertEqual(sr.ROUTING_TEST_LIFECYCLE, core.TEST)
        self.assertIn("TEST", core.profile_lifecycle.__doc__)

    def test_a_test_profile_never_sends_orders_and_is_never_the_candidate(self):
        from unittest import mock
        with mock.patch.dict(core.PROFILE_LIFECYCLE, {"perp_perp_test_routing_example": core.TEST}):
            self.assertEqual(core.profile_lifecycle("perp_perp_test_routing_example"), core.TEST)
            self.assertIn("is TEST", core.order_sending_lifecycle_problem("perp_perp_test_routing_example"))
            self.assertEqual([k for k, v in core.PROFILE_LIFECYCLE.items() if v == core.CANDIDATE], ["perp_perp_maker_taker_v1_20"])


class PaperAcceptsReplayFidelitySwitches(unittest.TestCase):
    """Sprint 2b (owner 4 Dec, "go ahead with your recommendations": option A): the replay-fidelity switches recorded_truth_books, session_cancel_time_basis, session_equal_time_policy and
    markout_resolve exact are replay rules. A paper session ACCEPTS a profile that sets them and says in its setup summary that it does not apply them (as for the Phase 4 outputs, 3 Dec), so the
    candidate can carry them and still start paper or testnet. equity_curve and equity_curve_exclude_unsafe stay refused in paper (not asked)."""

    SWITCHES = ["recorded_truth_books=true", "session_cancel_time_basis=true", "session_equal_time_policy=true", "markout_resolve=exact"]
    NAMES = ["markout_resolve", "recorded_truth_books", "session_cancel_time_basis", "session_equal_time_policy"]

    def test_paper_accepts_the_four_and_lists_them_as_not_applied(self):
        setup = sr.live_paper_setup("perp_perp_maker_taker_v1_18", overrides=self.SWITCHES, case_label="paper_accepts_2b")
        self.assertEqual(setup["profile_lifecycle"]["replay_only_settings_not_applied_in_paper"], self.NAMES)

    def test_one_switch_is_listed_alone_and_none_lists_nothing(self):
        setup = sr.live_paper_setup("perp_perp_maker_taker_v1_18", overrides=["session_equal_time_policy=true"], case_label="paper_accepts_2b_one")
        self.assertEqual(setup["profile_lifecycle"]["replay_only_settings_not_applied_in_paper"], ["session_equal_time_policy"])
        self.assertNotIn("replay_only_settings_not_applied_in_paper", sr.live_paper_setup("perp_perp_maker_taker_v1_18")["profile_lifecycle"])

    def test_the_candidate_carries_the_2b_set_and_paper_still_starts_it(self):
        cfg = P.apply_profile(P.load_profile(CANDIDATE), **RUN)
        self.assertEqual([getattr(cfg, n) for n in ("recorded_truth_books", "session_cancel_time_basis", "session_equal_time_policy", "rpi_flag_any_case", "markout_resolve", "markout_mid_max_age_s")],
                         [True, True, True, True, "exact", 2.0])
        # owner 7 Dec ("Turn it on"): v1_20 also carries session_monotonic_clock, a replay-only clock; paper still starts the candidate and lists it as not applied
        # owner 9 Dec ("yes put measured processing time in v1_20"): also timing.processing_ms, replay only (a paper session's own processing time is real)
        self.assertEqual(sr.live_paper_setup(CANDIDATE)["profile_lifecycle"]["replay_only_settings_not_applied_in_paper"], [n for n in self.NAMES if n != "markout_resolve"] + ["session_monotonic_clock", "timing.processing_ms"])     # owner 2 Jan 2027: operations.paper_markouts applies it at the session's end
        self.assertIs(cfg.session_monotonic_clock, True)

    def test_the_candidates_four_observe_switches_reach_a_paper_session(self):
        """Owner 7 Dec ("Yes, all four"): v1_20 sets incident_capture.risk_state, incident_capture.rules.unwind_no_venue, operations.monitor_session_state and
        operations.economics_open_basis. A paper session built from the candidate's own setup has the two providers set (the session's own methods), the rule on,
        and the open-basis key in its config; a session built from v1_19's setup has none of them. No feed is started: wiring only."""
        import json
        import tempfile
        from pathlib import Path
        from crypto_stat_arb.live_feed import LiveFeedSettings
        from crypto_stat_arb.paper_live import LivePaperSession
        from new_backtest.session_replay import SessionReplay

        def build(name, tmp):
            profile = P.load_profile(name)
            rep = SessionReplay(P.apply_profile(profile, pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", data_root="", output_dir=""), profile)
            cfg_file = Path(tmp) / f"{name}.json"
            cfg_file.write_text(json.dumps(rep.raw_config))
            setup = sr.live_paper_setup(name)
            return LivePaperSession(cfg_file, Path(tmp) / name, "observe-switches", LiveFeedSettings(udp_enabled=False, binance_market="linear", bybit_market="linear", durable=False),
                                    queue_simulation=setup["queue_simulation"], session_kwargs=setup["session_kwargs"], strategy_builder=setup["strategy_builder"], tick_seconds=3600,
                                    incident_capture=setup["incident_capture"], profile_lifecycle=setup["profile_lifecycle"], session_writer=setup["session_writer"])
        with tempfile.TemporaryDirectory() as tmp:
            on, off = build(CANDIDATE, tmp), build("perp_perp_maker_taker_v1_19", tmp)
            self.assertEqual(on.service.monitor_state_provider, on.session.monitor_state)
            self.assertIsNone(off.service.monitor_state_provider)
            self.assertEqual(on.service.incidents.risk_state, on.session.incident_risk_state)
            self.assertIsNone(off.service.incidents.risk_state)
            self.assertIs(on.service.incidents.policy["rules"]["unwind_no_venue"], True)
            self.assertIs(off.service.incidents.policy["rules"]["unwind_no_venue"], False)
            self.assertIs(on.session.cfg.operations.get("economics_open_basis"), True)
            self.assertFalse((off.session.cfg.operations or {}).get("economics_open_basis"))
            state = on.session.incident_risk_state(1)                       # the provider answers on a session that has not traded
            self.assertEqual(state["open_orders"]["total"], 0)
            self.assertEqual(set(state["positions_base"]), set(on.session.cfg.venues))

    def test_equity_curve_stays_refused_in_paper(self):
        with self.assertRaisesRegex(ValueError, "equity_curve is not wired for paper sessions"):
            sr.live_paper_setup("perp_perp_maker_taker_v1_18", overrides=["equity_curve=true"], case_label="paper_equity_curve")
