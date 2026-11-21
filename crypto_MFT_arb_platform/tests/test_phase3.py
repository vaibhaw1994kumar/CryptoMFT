"""Phase 3 (W12, W8, W9; owner 21 Nov): tests per part. A1: per-chain causal intervals (observe-only, off by default)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from new_backtest import session_replay as sr  # noqa: E402


def _replay_run(out: Path, **switches):
    from test_session_replay import RecordedReplayAndDecomposedMarkouts as R, RunRecordInterlockAndCompare as W
    cap = out.parent / "capture"
    if not cap.exists():
        W._record(cap)
    replay = R()._replay()
    for k, v in switches.items():
        setattr(replay.config, k, v)
    result = replay.run_recorded(sr.iter_recorded_events(cap))
    sr.write_result(result, out)
    sr.write_evidence(replay, result, out)
    return replay, result


class A1CausalIntervals(unittest.TestCase):
    def test_off_writes_nothing_and_on_adds_only_the_intervals_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            _replay_run(Path(tmp) / "off")
            replay, result = _replay_run(Path(tmp) / "on", causal_intervals=True)
            off = {p.name for p in (Path(tmp) / "off").iterdir()}
            on = {p.name for p in (Path(tmp) / "on").iterdir()}
            self.assertNotIn("causal_intervals.json", off)
            self.assertEqual(on - off, {"causal_intervals.json"})
            cmp = sr.compare_sessions(Path(tmp) / "off", Path(tmp) / "on", skip=(sr.RUN_RECORD, "causal_intervals.json"))
            self.assertTrue(cmp["equal"], cmp["different"])                       # observe-only: every other output equal
            doc = json.loads((Path(tmp) / "on" / "causal_intervals.json").read_text())
            chains = sum(len(c) for c in replay.session.oms.hedge_chains.values())
            self.assertGreater(len(result["fills"]), 0)
            self.assertEqual(doc["chains"], chains)
            self.assertTrue(doc["clock"].startswith("MODEL_DERIVED"))                # a replay never claims a measurement
            self.assertEqual((doc["host"], doc["network_path"]), ("NOT_RECORDED", "NOT_RECORDED"))
            self.assertEqual({n: s["kind"] for n, s in doc["intervals"].items()}["maker_send_to_venue_match"], "CROSS")
            for name, s in doc["intervals"].items():
                self.assertEqual(s["count"] + s["missing"], chains, name)
                if s["count"]:
                    self.assertGreaterEqual(s["min_ms"], 0.0, name)                    # causal order: no negative interval
                    self.assertLessEqual(s["p50_ms"], s["p99_ms"], name)
            self.assertGreater(doc["intervals"]["maker_fill_to_hedge_send"]["count"], 0)

    def test_the_intervals_are_the_stamps_of_the_router_trace(self):
        with tempfile.TemporaryDirectory() as tmp:
            replay, _ = _replay_run(Path(tmp) / "on", causal_intervals=True)
            doc = replay.session.causal_intervals()
            ts = {r["order_id"]: r for r in replay.session.order_timestamps()}
            row = next(r for r in doc["rows"] if r["maker_order_id"] and r["intervals_ns"]["maker_send_to_ack"] is not None)
            m = ts[row["maker_order_id"]]
            self.assertEqual(row["intervals_ns"]["maker_send_to_ack"], m["ack_observed_ts_ns"] - m["order_send_ts_ns"])



def _state(venue, role, **kw):
    from crypto_stat_arb.ems.venue_selector import ELIGIBILITY_CHECKS, VenueRoleState
    base = {name: True for name, _ in ELIGIBILITY_CHECKS}
    base.update(kw)
    return VenueRoleState(venue, role, **base, sources=(("feed_healthy", "feed_health"),))


def _cost(rest, hedge, total):
    from crypto_stat_arb.ems.venue_selector import RouteCost
    return RouteCost(rest, hedge, {"maker_bps": total, "hedge_taker_bps": 0.0, "funding_bps": None}, {"maker_bps": "fees"})


class BRoutingEvidence(unittest.TestCase):
    """Phase 3 Part B (W8): eligibility (B1), cost score (B2), record with a hash chain (B3), pure; N venues; the fixed route is what trades."""
    VENUES = ("BINANCE", "BYBIT", "OKX")

    def _all(self, override=None):
        override = override or {}
        states = [_state(v, r, **override.get((v, r), {})) for v in self.VENUES for r in ("rest", "hedge")]
        costs = [_cost(a, b, {"BYBIT": 1.0, "BINANCE": 2.0, "OKX": 0.5}[a]) for a in self.VENUES for b in self.VENUES if a != b]
        return states, costs

    def test_every_failed_check_has_its_reason_code_and_not_evaluable_never_passes_silently(self):
        from crypto_stat_arb.ems.venue_selector import ELIGIBILITY_CHECKS, eligible
        for name, code in ELIGIBILITY_CHECKS:
            ok, why = eligible(_state("BYBIT", "rest", **{name: False}))
            self.assertEqual((ok, why), (False, (code,)), name)
            ok, why = eligible(_state("BYBIT", "rest", **{name: None}))
            self.assertEqual((ok, why), (False, (f"{code}:NOT_EVALUABLE",)), name)
            self.assertTrue(eligible(_state("BYBIT", "rest", **{name: None}), not_evaluable_passes=(name,))[0])

    def test_an_unhealthy_venue_is_never_chosen_and_no_route_rests_and_hedges_on_one_venue(self):
        from crypto_stat_arb.ems.venue_selector import rank_routes
        states, costs = self._all({("OKX", "rest"): {"feed_healthy": False}})
        d = rank_routes(states, costs, fixed=("BYBIT", "BINANCE"))
        self.assertEqual(len(d["routes"]), 6)                                         # 3 x 2 ordered pairs, never rest == hedge
        self.assertFalse(any(r["rest"] == r["hedge"] for r in d["routes"]))
        self.assertNotEqual(d["best"]["rest"], "OKX")                                  # the cheapest (0.5) is unhealthy
        self.assertEqual(d["best"], {"rest": "BYBIT", "hedge": "BINANCE"})
        okx = [r for r in d["routes"] if r["rest"] == "OKX"]
        self.assertTrue(all("rest:OKX:FEED_NOT_HEALTHY" in r["reasons"] for r in okx))
        self.assertEqual(d["fixed_route"]["rest"], "BYBIT")
        self.assertTrue(d["label"].startswith("COUNTERFACTUAL"))

    def test_the_score_rejects_terms_with_no_stated_home_and_lists_not_evaluable_terms(self):
        from crypto_stat_arb.ems.venue_selector import RouteCost, route_score
        s = route_score(_cost("BYBIT", "BINANCE", 1.0))
        self.assertEqual((s["total_bps"], s["not_evaluable"][:1]), (1.0, ["hedge_slippage_bps"]))
        self.assertIn("funding_bps", s["not_evaluable"])
        with self.assertRaisesRegex(ValueError, "unknown cost terms"):
            route_score(RouteCost("BYBIT", "BINANCE", {"impact_bps": 1.0}))

    def test_the_record_reproduces_its_decision_and_a_changed_removed_or_reordered_record_breaks_the_chain(self):
        import dataclasses
        from crypto_stat_arb.ems.venue_selector import ROUTE_CHAIN_GENESIS, rank_routes, reproduce_route_decision, route_record, verify_route_chain
        recs, prev = [], ROUTE_CHAIN_GENESIS
        for i in range(3):
            states, costs = self._all({("BINANCE", "hedge"): {"message_budget_ok": False}} if i == 1 else None)
            d = rank_routes(states, costs, fixed=("BYBIT", "BINANCE"))
            inputs = {"states": [dataclasses.asdict(s) for s in states], "costs": [dataclasses.asdict(c) for c in costs], "fixed": ["BYBIT", "BINANCE"]}
            r = route_record(i, 1000 + i, d, inputs, {"model": "test"}, prev)
            recs.append(json.loads(json.dumps(r)))                                     # as written to and read from the file
            prev = r["hash"]
        self.assertTrue(verify_route_chain(recs)["ok"])
        for r in recs:
            self.assertEqual(reproduce_route_decision(r), r["decision"])               # from the record alone
        changed = json.loads(json.dumps(recs)); changed[1]["decision"]["best"] = {"rest": "BYBIT", "hedge": "OKX"}
        self.assertEqual(verify_route_chain(changed)["first_bad_seq"], 1)
        self.assertFalse(verify_route_chain([recs[0], recs[2]])["ok"])                 # removed
        self.assertFalse(verify_route_chain([recs[1], recs[0], recs[2]])["ok"])        # reordered
        self.assertTrue(verify_route_chain(recs + [{"truncated": True}])["ok"])
        self.assertFalse(verify_route_chain([recs[0], {"truncated": True}, recs[1]])["ok"])


def _shadow_run(out: Path, mode=None, provider_error=False):
    """The recorded test replay (v1_5 fixture) with execution.routing.mode set BEFORE the session is built."""
    import dataclasses
    from test_session_replay import RunRecordInterlockAndCompare as W, SLICES
    from new_backtest.profiles import apply_profile, load_profile
    cap = out.parent / "capture"
    if not cap.exists():
        W._record(cap)
    profile = load_profile("perp_perp_maker_taker_v1_5")
    cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_shadow")
    cfg.arb.max_position_base = 1.0
    cfg.arb.participation_max = 0.0
    if mode:
        cfg.execution = dataclasses.replace(cfg.execution, routing={"mode": mode})
    replay = sr.SessionReplay(cfg, profile, recorded=True)
    if provider_error:
        replay.session.intent_observer.layer.set_route_inputs_provider(lambda **kw: 1 / 0)
    result = replay.run_recorded(sr.iter_recorded_events(cap))
    sr.write_result(result, out)
    sr.write_evidence(replay, result, out)
    return replay, result


class B4B5ShadowRouting(unittest.TestCase):
    """Phase 3 B4 / B5 (owner 21 Nov): execution.routing.mode shadow records one route record per passive primary and hedge decision and changes nothing that trades."""

    def test_the_mode_key(self):
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        off = ExecutionConfig()
        self.assertEqual((off.routing_mode, "routing" in off.as_dict()), ("fixed", False))
        self.assertEqual(ExecutionConfig(routing={"mode": "fixed"}).sha256(), off.sha256())          # fixed written = absent: the hash does not move
        self.assertEqual(ExecutionConfig(routing={"mode": "shadow"}).as_dict()["routing"], {"mode": "shadow"})
        with self.assertRaisesRegex(ExecutionConfigError, "MAKER_MODEL_NOT_PERP_CALIBRATED"):
            ExecutionConfig(routing={"mode": "dynamic_role"})
        with self.assertRaisesRegex(ExecutionConfigError, "split.*refused"):
            ExecutionConfig(routing={"mode": "split"})
        with self.assertRaises(ExecutionConfigError):
            ExecutionConfig(routing={"mode": "best"})
        with self.assertRaisesRegex(ExecutionConfigError, "unknown key"):
            ExecutionConfig(routing={"mode": "shadow", "record": True})

    def test_shadow_changes_nothing_that_trades_and_every_record_verifies_and_reproduces(self):
        from crypto_stat_arb.ems.venue_selector import reproduce_route_decision, verify_route_chain
        with tempfile.TemporaryDirectory() as tmp:
            _shadow_run(Path(tmp) / "off")
            replay, result = _shadow_run(Path(tmp) / "on", "shadow")
            cmp = sr.compare_sessions(Path(tmp) / "off", Path(tmp) / "on", skip=(sr.RUN_RECORD, "session_manifest.json"))
            self.assertTrue(cmp["equal"], cmp["different"])                                       # orders, fills, positions, ledger, every other file
            off_m = json.loads((Path(tmp) / "off" / "session_manifest.json").read_text())
            on_m = json.loads((Path(tmp) / "on" / "session_manifest.json").read_text())
            self.assertEqual({k for k in set(on_m) | set(off_m) if on_m.get(k) != off_m.get(k)}, {"execution_layer"})
            lay_on, lay_off = on_m["execution_layer"]["layer"], off_m["execution_layer"]["layer"]
            self.assertLessEqual({k for k in set(lay_on) | set(lay_off) if lay_on.get(k) != lay_off.get(k)}, {"config", "config_sha256", "routing", "counts"})
            self.assertIn("routing", lay_on)
            self.assertEqual({k for k in set(lay_on["counts"]) | set(lay_off["counts"]) if lay_on["counts"].get(k) != lay_off["counts"].get(k)}, set(lay_on["counts"]) - set(lay_off["counts"]))      # only new counters
            self.assertEqual({k: v for k, v in on_m["execution_layer"].items() if k != "layer"}, {k: v for k, v in off_m["execution_layer"].items() if k != "layer"})
            layer = replay.session.intent_observer.layer
            recs = json.loads(json.dumps(layer.route_records, default=str))                       # as written to and read from a file
            self.assertGreater(len(recs), 0)
            self.assertEqual(layer.route_record_errors, 0)
            self.assertEqual(len(recs), layer.counts["route_decisions"] - layer.counts.get("route_shadow_skipped_own_venue", 0))
            self.assertTrue(verify_route_chain(recs)["ok"])
            self.assertEqual(lay_on["routing"]["route_chain_head"], recs[-1]["hash"])
            for r in recs:
                self.assertEqual(reproduce_route_decision(r), r["decision"])
                self.assertEqual(r["decision"]["fixed"], ["BYBIT", "BINANCE"])
                self.assertEqual(r["inputs"]["order"]["decided_venue"], "BYBIT" if r["inputs"]["order"]["leg"] == "rest" else "BINANCE")      # the fixed route trades
                self.assertEqual(r["inputs"]["not_evaluable_passes"], ["account_confirmed", "position_mode_ok", "margin_reserved"])
                fixed = r["decision"]["fixed_route"]
                self.assertEqual(set(fixed["score"]["parts"]), {"maker_bps", "hedge_taker_bps", "hedge_slippage_bps"})
                self.assertGreaterEqual(fixed["score"]["parts"]["hedge_slippage_bps"], 0.0)

    def test_a_provider_error_is_counted_and_never_stops_the_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            _shadow_run(Path(tmp) / "off")
            replay, _ = _shadow_run(Path(tmp) / "on", "shadow", provider_error=True)
            layer = replay.session.intent_observer.layer
            self.assertGreater(layer.route_record_errors, 0)
            self.assertIn("ZeroDivisionError", layer.route_record_first_error)
            cmp = sr.compare_sessions(Path(tmp) / "off", Path(tmp) / "on", skip=(sr.RUN_RECORD, "session_manifest.json"))
            self.assertTrue(cmp["equal"], cmp["different"])

    def test_route_inputs_fail_an_invalid_book_and_list_what_has_no_reader(self):
        from crypto_stat_arb.models import BookState
        from crypto_stat_arb.ems.venue_selector import eligible
        with tempfile.TemporaryDirectory() as tmp:
            replay, _ = _shadow_run(Path(tmp) / "on", "shadow")
            s = replay.session
            got = s.route_inputs(role="rest", side="sell", qty=1.0, now_ns=s.last_event_ts_ns)          # the run ends +1 on BYBIT: a resting sell reduces it (a buy would pass the 1.25 venue cap)
            self.assertEqual(len(got["states"]), 4)                                             # 2 venues x 2 roles
            self.assertEqual(len(got["costs"]), 2)                                              # ordered pairs, rest != hedge
            book = s.books[("BINANCE", s.cfg.instrument_id)]
            saved, book.state = book.state, BookState.GAP_DETECTED
            try:
                got = s.route_inputs(role="rest", side="sell", qty=1.0, now_ns=s.last_event_ts_ns)
            finally:
                book.state = saved
            st = {(x.venue, x.role): x for x in got["states"]}
            self.assertFalse(st[("BINANCE", "hedge")].feed_healthy)
            self.assertIn("FEED_NOT_HEALTHY", eligible(st[("BINANCE", "hedge")], not_evaluable_passes=got["not_evaluable_passes"])[1])
            self.assertTrue(eligible(st[("BYBIT", "rest")], not_evaluable_passes=got["not_evaluable_passes"])[0])
            self.assertIsNone(st[("BYBIT", "rest")].account_confirmed)                         # no reader: NOT_EVALUABLE, passed only because it is listed


if __name__ == "__main__":
    unittest.main()
