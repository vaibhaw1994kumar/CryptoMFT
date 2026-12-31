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


def _shadow_run(out: Path, mode=None, provider_error=False, hedge=None, oms=None):
    """The recorded test replay (v1_5 fixture) with execution.routing.mode set BEFORE the session is built."""
    import dataclasses
    from test_session_replay import RunRecordInterlockAndCompare as W, SLICES
    from new_backtest.profiles import apply_profile, load_profile
    cap = out.parent / "capture"
    if not cap.exists():
        W._record(cap)
    profile = load_profile("perp_perp_maker_taker_v1_5")
    if oms:                                                       # 31 Dec (F16a): keys added to the profile's oms block for this run
        profile = {**profile, "oms": {**(profile.get("oms") or {}), **oms}}
    cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_shadow")
    cfg.arb.max_position_base = 1.0
    cfg.arb.participation_max = 0.0
    if mode:
        cfg.execution = dataclasses.replace(cfg.execution, routing={"mode": mode})
    if hedge:                                                     # Step 7 (7 Dec): keys added to the profile's execution.hedge block for this run
        cfg.execution = dataclasses.replace(cfg.execution, hedge={**cfg.execution.hedge, **hedge})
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
        with self.assertRaisesRegex(ExecutionConfigError, "split needs an explicit execution.routing.split block"):       # D4 (26 Nov): split is accepted only with its explicit block
            ExecutionConfig(routing={"mode": "split"})
        with self.assertRaises(ExecutionConfigError):
            ExecutionConfig(routing={"mode": "best"})
        with self.assertRaisesRegex(ExecutionConfigError, "unknown key"):
            ExecutionConfig(routing={"mode": "shadow", "record": True})

    def test_records_after_the_send_are_the_same_route_and_cost_records_and_nothing_that_trades_changes(self):
        """31 Dec (order F16a; oms.hedge_records_after_send, OFF): the hedge's route record is made after the hand-over from the room in the rate limit kept before it: the same records, hash for hash."""
        cost = {"full_book_cost": "record", "cost_estimate": "record"}
        with tempfile.TemporaryDirectory() as tmp:
            off, _ = _shadow_run(Path(tmp) / "off", "shadow", hedge=cost)
            calls = []
            from unittest import mock
            from crypto_stat_arb.session import TradingSession
            real = TradingSession.route_inputs

            def seen(self, **kw):
                calls.append((kw["role"], "rooms" in kw))
                return real(self, **kw)

            with mock.patch.object(TradingSession, "route_inputs", seen):
                on, _ = _shadow_run(Path(tmp) / "on", "shadow", hedge=cost, oms={"hedge_records_after_send": True})
            self.assertEqual({c for c in calls}, {("rest", False), ("hedge", True)})                     # a hedge's record reads the kept room, a quote's is made as before
            a, b = off.session.intent_observer.layer, on.session.intent_observer.layer
            self.assertGreater(len([r for r in a.route_records if r["inputs"]["order"]["leg"] == "hedge"]), 0)
            self.assertEqual(json.dumps(b.route_records, default=str), json.dumps(a.route_records, default=str))
            self.assertEqual((b.route_record_errors, b.counts), (0, a.counts))
            rows = lambda r, cost_rows: [{k: v for k, v in e.items() if k != "ledger_event_id"} for e in r.session.ledger.events if (e["event_type"] == "HEDGE_CHAIN_BOOK_COST") is cost_rows]
            self.assertGreater(len(rows(off, True)), 0)
            for cost_rows in (True, False):
                self.assertEqual(rows(on, cost_rows), rows(off, cost_rows))
            self.assertNotEqual([e["event_type"] for e in on.session.ledger.events], [e["event_type"] for e in off.session.ledger.events])      # the place in the list is what moved
            for name in ("session_orders.jsonl", "session_fills.jsonl", sr.ROUTE_RECORD_FILE):
                self.assertEqual((Path(tmp) / "on" / name).read_bytes(), (Path(tmp) / "off" / name).read_bytes(), name)

    def test_an_error_in_the_room_kept_for_a_hedges_route_record_is_counted_and_the_hedge_leaves_the_same(self):
        from unittest import mock
        from crypto_stat_arb.execution import StrategyDirectedRouter
        real = StrategyDirectedRouter.quote_has_room

        def broken(self, *a, **kw):
            import sys
            f, names = sys._getframe(1), set()
            while f is not None:
                names.add(f.f_code.co_name)
                f = f.f_back
            if "_shadow_route" in names:                                              # only the route record's own question; the quotes ask the same function
                raise RuntimeError("room unknown")
            return real(self, *a, **kw)

        with tempfile.TemporaryDirectory() as tmp:
            files = []
            for name, oms in (("off", None), ("on", {"hedge_records_after_send": True})):
                with mock.patch.object(StrategyDirectedRouter, "quote_has_room", broken):
                    r, _ = _shadow_run(Path(tmp) / name, "shadow", oms=oms)
                layer = r.session.intent_observer.layer
                self.assertGreater(layer.route_record_errors, 0)
                self.assertIn("room unknown", layer.route_record_first_error)
                files.append([(Path(tmp) / name / f).read_bytes() for f in ("session_orders.jsonl", "session_fills.jsonl")])
            self.assertTrue(any(files[0]))
            self.assertEqual(files[0], files[1])

    def test_shadow_changes_nothing_that_trades_and_every_record_verifies_and_reproduces(self):
        from crypto_stat_arb.ems.venue_selector import reproduce_route_decision, verify_route_chain
        with tempfile.TemporaryDirectory() as tmp:
            _shadow_run(Path(tmp) / "off")
            replay, result = _shadow_run(Path(tmp) / "on", "shadow")
            cmp = sr.compare_sessions(Path(tmp) / "off", Path(tmp) / "on", skip=(sr.RUN_RECORD, "session_manifest.json", sr.ROUTE_RECORD_FILE))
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
            cmp = sr.compare_sessions(Path(tmp) / "off", Path(tmp) / "on", skip=(sr.RUN_RECORD, "session_manifest.json", sr.ROUTE_RECORD_FILE))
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

    def test_step5c_the_route_record_carries_the_hedge_cost_estimate_outside_the_cost_terms(self):
        """Build instructions of 7 Dec, Step 5c (switch execution.hedge.cost_estimate record). The estimate sits beside the cost terms, never in them: no route total changes."""
        from dataclasses import replace
        from crypto_stat_arb.ems.layer import dynamic_cap_table_from_doc
        from crypto_stat_arb.ems.venue_selector import _route_inputs_from_record, rank_routes, route_inputs_record
        with tempfile.TemporaryDirectory() as tmp:
            replay, _ = _shadow_run(Path(tmp) / "on", "shadow")
            s = replay.session
            ask = lambda: s.route_inputs(role="rest", side="sell", qty=1.0, now_ns=s.last_event_ts_ns)
            off = ask()
            self.assertNotIn("hedge_cost_estimate", off)
            self.assertNotIn("hedge_cost_estimate", route_inputs_record(off))
            s.oms.hedge_policy = replace(s.oms.hedge_policy, cost_estimate="record", cost_table=dynamic_cap_table_from_doc(C1FitProcedure.ARRIVAL_DOC, "h", arrival_only=True))
            on = ask()
            self.assertEqual([c.terms for c in on["costs"]], [c.terms for c in off["costs"]])     # the terms, and so every total and the ranking, are untouched
            rec = route_inputs_record(on)
            est = rec["hedge_cost_estimate"]
            self.assertEqual(set(est), {"BYBIT", "BINANCE"})
            walk = {c.hedge: c.terms["hedge_slippage_bps"] for c in on["costs"]}
            self.assertEqual(est["BINANCE"]["static_walk_bps"], walk["BINANCE"])                  # the same walk the route's own slippage term reads
            self.assertEqual((est["BINANCE"]["arrival_bps"], est["BINANCE"]["confidence"]), ({"p50": 0.4, "p75": 0.9, "p95": 2.1}, "fitted"))      # 1.0 on BINANCE: the 1-lot band
            self.assertEqual((est["BYBIT"]["confidence"], set(est["BYBIT"]["arrival_bps"])), ("insufficient", {"missing"}))                       # no cell for BYBIT
            self.assertEqual(set(est["BINANCE"]["impact_bps"]), {"missing"})
            st, co, nep = _route_inputs_from_record(rec)                                          # the record still rebuilds the ranking
            self.assertEqual(rank_routes(st, co, fixed=("BYBIT", "BINANCE"), not_evaluable_passes=nep)["routes"],
                             rank_routes(off["states"], off["costs"], fixed=("BYBIT", "BINANCE"), not_evaluable_passes=off["not_evaluable_passes"])["routes"])

    def test_step1b_the_three_passed_checks_and_the_pair_owner_are_evaluated_and_a_missing_input_refuses(self):
        """Build instructions of 7 Dec, Step 1b (switch sor.route_checks). The replay ends +1.0 on BYBIT and -1.0 on BINANCE, held by one open pair; touches BYBIT 100.0 / 100.3,
        BINANCE 100.3 / 100.31; initial margin 2% (the ASSUMED tier table of the test profile)."""
        from dataclasses import replace
        from decimal import Decimal
        from types import SimpleNamespace
        from crypto_stat_arb.ems.venue_selector import eligible
        with tempfile.TemporaryDirectory() as tmp:
            replay, _ = _shadow_run(Path(tmp) / "on", "shadow")
            s = replay.session
            ask = lambda side, qty=1.0: {(x.venue, x.role): x for x in s.route_inputs(role="rest", side=side, qty=qty, now_ns=s.last_event_ts_ns)["states"]}
            off = s.route_inputs(role="rest", side="sell", qty=1.0, now_ns=s.last_event_ts_ns)
            self.assertEqual(off["not_evaluable_passes"], ("account_confirmed", "position_mode_ok", "margin_reserved"))      # off: as before
            self.assertTrue(all(x.pair_owner_ok is True and x.margin_reserved is None for x in off["states"]))
            s.cfg = replace(s.cfg, sor={**(s.cfg.sor or {}), "route_checks": True})
            got = s.route_inputs(role="rest", side="sell", qty=1.0, now_ns=s.last_event_ts_ns)
            self.assertEqual(got["not_evaluable_passes"], ())
            st = {(x.venue, x.role): x for x in got["states"]}
            # a replay has no account and (here) no kept margin report: three checks have no value, and each refuses the venue
            x = st[("BYBIT", "rest")]
            self.assertEqual((x.account_confirmed, x.position_mode_ok, x.margin_reserved), (None, None, True))      # a resting sell of 1.0 only reduces the +1.0 on BYBIT: no new margin
            self.assertEqual(eligible(x, not_evaluable_passes=())[1], ("ACCOUNT_NOT_CONFIRMED:NOT_EVALUABLE", "POSITION_MODE_MISMATCH:NOT_EVALUABLE"))
            self.assertIsNone(ask("buy", 0.25)[("BYBIT", "rest")].margin_reserved)                # a buy adds to the +1.0 (1.25 = the venue cap): margin is needed and no report is kept yet
            # the account rows handed in by a paper or testnet session
            s.account_facts = {"BYBIT": {"venue": "BYBIT", "position_mode": "ONE_WAY"}, "BINANCE": {"venue": "BINANCE", "position_mode": "HEDGE"}}
            st = ask("sell")
            self.assertEqual((st[("BYBIT", "rest")].account_confirmed, st[("BYBIT", "rest")].position_mode_ok), (True, True))
            self.assertEqual((st[("BINANCE", "hedge")].account_confirmed, st[("BINANCE", "hedge")].position_mode_ok), (True, False))
            self.assertIn("POSITION_MODE_MISMATCH", eligible(st[("BINANCE", "hedge")], not_evaluable_passes=())[1])
            self.assertEqual(eligible(st[("BYBIT", "rest")], not_evaluable_passes=()), (True, ()))
            s.account_facts = {"BYBIT": {"venue": "BYBIT"}}                                       # a row without the field, and no row for BINANCE
            st = ask("sell")
            self.assertEqual((st[("BYBIT", "rest")].account_confirmed, st[("BYBIT", "rest")].position_mode_ok, st[("BINANCE", "hedge")].account_confirmed), (True, None, None))
            # margin: a resting buy of 0.25 on BYBIT at the 100.3 ask adds 25.075 of notional: 2% = 0.5015 of initial margin
            row = lambda venue, free: SimpleNamespace(venue=venue, margin_enabled=True, available_margin=Decimal(free), gross_notional=Decimal("100.15"))
            s._margin_last = SimpleNamespace(venues=[row("BYBIT", "0.5015"), row("BINANCE", "0.50")])
            self.assertIs(ask("buy", 0.25)[("BYBIT", "rest")].margin_reserved, True)              # exactly enough
            s._margin_last = SimpleNamespace(venues=[row("BYBIT", "0.5014"), row("BINANCE", "0.50")])
            x = ask("buy", 0.25)[("BYBIT", "rest")]
            self.assertIs(x.margin_reserved, False)
            self.assertIn("MARGIN_NOT_RESERVABLE", eligible(x, not_evaluable_passes=())[1])
            s._margin_last = SimpleNamespace(venues=[SimpleNamespace(venue="BYBIT", margin_enabled=False, available_margin=None, gross_notional=Decimal("0"))])
            self.assertIsNone(ask("buy", 0.25)[("BYBIT", "rest")].margin_reserved)                # margin not enabled on the venue: no value
            # pair owner: the sell of 1.0 on BYBIT reduces a position the open pair holds there
            self.assertIs(ask("sell")[("BYBIT", "rest")].pair_owner_ok, True)
            self.assertIs(ask("buy", 0.25)[("BYBIT", "rest")].pair_owner_ok, True)                # an order that adds is nobody else's
            pairs, s.oms.pair_positions = s.oms.pair_positions, (lambda inst: {})
            try:
                x = ask("sell")[("BYBIT", "rest")]                                                # the same +1.0, but no pair holds it (dust, a flatten, a manual trade)
            finally:
                s.oms.pair_positions = pairs
            self.assertIs(x.pair_owner_ok, False)
            self.assertIn("PAIR_OWNED_ELSEWHERE", eligible(x, not_evaluable_passes=())[1])
            s.oms.pair_positions = lambda inst: {"p": {"BYBIT": Decimal("0.6"), "BINANCE": Decimal("-0.6")}}
            try:
                self.assertIs(ask("sell")[("BYBIT", "rest")].pair_owner_ok, False)                # the pairs hold 0.6 here; the order would reduce 1.0
                self.assertIs(ask("sell", 0.5)[("BYBIT", "rest")].pair_owner_ok, True)            # 0.5 is inside the 0.6
            finally:
                s.oms.pair_positions = pairs


MAPPED = {"hedge": {"retries": 2, "max_slippage_bps": 15.0}, "emergency": {"unwind_attempts": 3, "max_slippage_bps": 15.0}}       # v1_18's own old-key values


def _budget_profile(name="perp_perp_maker_taker_v1_18", budgets=None, drop_old=(), **top):
    import copy
    from new_backtest.profiles import load_profile
    doc = copy.deepcopy(load_profile(name))
    if budgets is not None:
        doc["execution"]["budgets"] = copy.deepcopy(budgets)
    for path in drop_old:
        cur = doc
        for k in path[:-1]:
            cur = cur[k]
        cur.pop(path[-1], None)
    for k, v in top.items():
        doc[k] = v
    return doc


def _budget_replay(out: Path, doc: dict, run: bool = True):
    """The recorded test capture through a session replay of `doc` (budget tests: v1_18 itself)."""
    from test_session_replay import RunRecordInterlockAndCompare as W, SLICES
    from new_backtest.profiles import apply_profile
    cap = out.parent / "capture"
    if not cap.exists():
        W._record(cap)
    cfg = apply_profile(doc, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_budget")
    cfg.arb.max_position_base = 1.0
    cfg.arb.participation_max = 0.0
    replay = sr.SessionReplay(cfg, doc, recorded=True)
    if run:
        result = replay.run_recorded(sr.iter_recorded_events(cap))
        sr.write_result(result, out)
        sr.write_evidence(replay, result, out)
    return replay


class Part2BudgetBlocks(unittest.TestCase):
    """Phase 3 Part 2 (owner 21 Nov; key path execution.budgets, coordinator 21 Nov): the hedge and emergency blocks carry the core's own limits one to one; ON with the mapped values = OFF."""

    def test_load_rules(self):
        from crypto_stat_arb.config import budget_load_problems
        ok = _budget_profile(budgets=MAPPED)
        self.assertEqual(budget_load_problems(ok), [])
        cases = [
            ({"entry": {"max_slippage_bps": 1.0}}, "entry block stays absent"),
            ({"wait": {}}, "unknown block"),
            ({"hedge": {"max_seconds": 5.0}}, "max_seconds is not a field"),
            ({"hedge": {"retries": 1.5}}, "whole number"),
            ({"emergency": {"unwind_attempts": 0}}, ">= 1"),
            ({"hedge": {"retries": 3}}, "execution.budgets.hedge.retries = 3 and its old key hedge_faults.max_retries = 2 disagree"),
            ({"hedge": {"max_slippage_bps": 10.0}}, "old key execution.hedge.max_slip_bps = 15.0 disagree"),
            ({"emergency": {"unwind_attempts": 4}}, "hedge_faults.unwind_max_attempts = 3 disagree"),
            ({"emergency": {"max_slippage_bps": 12.0}}, "hedge_faults.unwind_band_bps = 15.0 disagree"),
        ]
        for budgets, text in cases:
            probs = budget_load_problems(_budget_profile(budgets=budgets))
            self.assertTrue(any(text in p for p in probs), (budgets, probs))
        from new_backtest.profiles import ProfileError, apply_profile
        with self.assertRaisesRegex(ProfileError, "disagree"):
            apply_profile(_budget_profile(budgets={"hedge": {"retries": 3}}), pair="SOLUSDT", start_date="2026-10-29", end_date="2026-10-29", data_root="", output_dir="")

    def test_the_residual_clock_key_and_its_check_against_the_breaker(self):
        from crypto_stat_arb.config import budget_load_problems, residual_clock_ms
        self.assertEqual(residual_clock_ms(_budget_profile()), (5000, False))                       # absent: the default, every profile unchanged
        self.assertEqual(residual_clock_ms(_budget_profile(oms={"residual": {"max_residual_age_ms": 4000}})), (4000, True))
        self.assertEqual(budget_load_problems(_budget_profile(oms={"residual": {"max_residual_age_ms": 5000}})), [])      # equal to the breaker's 5 s: not "strictly longer"
        probs = budget_load_problems(_budget_profile(oms={"residual": {"max_residual_age_ms": 5001}}))
        self.assertTrue(any("longer than the breaker's net_exposure_s" in p for p in probs), probs)
        self.assertTrue(budget_load_problems(_budget_profile(oms={"residual": {"kill_after_ms": 1}})))
        for path in sorted((Path(__file__).resolve().parents[1] / "profiles").glob("*.yaml")):
            from new_backtest.profiles import load_profile
            self.assertEqual(budget_load_problems(load_profile(path.stem)), [], path.name)         # every existing profile loads

    def test_the_residual_clock_reaches_the_core(self):
        import copy
        doc = _budget_profile()
        doc["oms"] = {**copy.deepcopy(doc.get("oms") or {}), "residual": {"max_residual_age_ms": 4000}}
        with tempfile.TemporaryDirectory() as tmp:
            r = _budget_replay(Path(tmp) / "x", doc, run=False)
            self.assertEqual(r.session.oms.residual_policy.max_residual_age_ns, 4_000_000_000)
            r0 = _budget_replay(Path(tmp) / "y", _budget_profile(), run=False)
            self.assertEqual(r0.session.oms.residual_policy.max_residual_age_ns, 5_000_000_000)

    def test_blocks_on_with_the_mapped_values_equal_blocks_off(self):
        """Point 4 (equal sends) and the one-source rule: the same replay with the blocks ON at v1_18's own values writes byte-identical outputs; only the manifest adds the budget report."""
        with tempfile.TemporaryDirectory() as tmp:
            off = _budget_replay(Path(tmp) / "off", _budget_profile())
            on = _budget_replay(Path(tmp) / "on", _budget_profile(budgets=MAPPED))
            cmp = sr.compare_sessions(Path(tmp) / "off", Path(tmp) / "on", skip=(sr.RUN_RECORD, "session_manifest.json", sr.ROUTE_RECORD_FILE))
            self.assertEqual(cmp["different"], ["session_manifest.json#effective_settings_sha256"])     # every output byte-identical; only the profile as written differs (the block is on)
            self.assertEqual((on.session.oms.hedge_policy.retry_limit, on.session.oms.hedge_policy.max_slip_bps), (off.session.oms.hedge_policy.retry_limit, off.session.oms.hedge_policy.max_slip_bps))
            self.assertEqual(on.session.oms.hedge_policy.retry_limit, 2)
            m_on = json.loads((Path(tmp) / "on" / "session_manifest.json").read_text())
            m_off = json.loads((Path(tmp) / "off" / "session_manifest.json").read_text())
            report = m_on["manifest"]["config_notes"]["budget_blocks"]
            self.assertEqual({k: v["source"] for k, v in report["fields"].items()},
                             {"hedge.retries": "execution.budgets.hedge.retries", "hedge.max_slippage_bps": "execution.budgets.hedge.max_slippage_bps",
                              "emergency.unwind_attempts": "execution.budgets.emergency.unwind_attempts", "emergency.max_slippage_bps": "execution.budgets.emergency.max_slippage_bps"})
            self.assertEqual(report["governing_deadlines"]["oms.residual.max_residual_age_ms"]["value"], 5000)
            self.assertNotIn("budget_blocks", m_off["manifest"]["config_notes"])
            self.assertEqual(m_on["execution_layer"]["layer"]["config_sha256"], m_off["execution_layer"]["layer"]["config_sha256"])     # the old keys rule: the execution hash is unchanged
            self.assertNotEqual(m_on["manifest"]["release_identity"]["effective_settings_sha256"], m_off["manifest"]["release_identity"]["effective_settings_sha256"])   # ON is still recorded

    def test_each_use_of_the_emergency_slippage_follows_the_block(self):
        """unwind_band_bps sets three things; for each, blocks ON at 15 = OFF, and a block value with the old key removed moves it (the block governs every use)."""
        from decimal import Decimal
        from crypto_stat_arb.ems.risk import plan_flatten_on_trip
        from crypto_stat_arb.models import Side
        from crypto_stat_arb.oms import UnwindUrgency
        from crypto_stat_arb.orderbook import OrderBook
        with tempfile.TemporaryDirectory() as tmp:
            sessions = {"off": _budget_replay(Path(tmp) / "a", _budget_profile(), run=False).session,
                        "on": _budget_replay(Path(tmp) / "b", _budget_profile(budgets=MAPPED), run=False).session,
                        "on12": _budget_replay(Path(tmp) / "c", _budget_profile(budgets={"emergency": {"max_slippage_bps": 12.0}}, drop_old=[("hedge_faults", "unwind_band_bps")]), run=False).session}

        def uses(s):
            inst = s.cfg.instrument_id
            book = OrderBook("BINANCE", inst)
            book.bids, book.asks = {Decimal("100.00"): Decimal("5")}, {Decimal("100.02"): Decimal("5")}
            unwind_px = s.oms._unwind_price("BINANCE", inst, Side.BUY, book, UnwindUrgency.NORMAL if hasattr(UnwindUrgency, "NORMAL") else list(UnwindUrgency)[1], 0)[0]
            steps = plan_flatten_on_trip([], {"BINANCE": 1.0}, {"BINANCE": 100.01}, band_bps=float(s.oms.residual_policy.unwind_price_slippage_bps), attempt=0, retry_budget=10,
                                         available={"BINANCE": True}, touch={"BINANCE": (100.00, 100.02)})
            return {"oms_unwind_price": unwind_px, "breaker_flatten_band": [getattr(x, "worst_price", None) for x in steps], "risk_gate_band": s._gate_limits().band_bps}
        off, on, on12 = (uses(sessions[k]) for k in ("off", "on", "on12"))
        for use in ("oms_unwind_price", "breaker_flatten_band", "risk_gate_band"):
            self.assertEqual(on[use], off[use], use)
            self.assertNotEqual(on12[use], off[use], use)
        self.assertEqual(on12["risk_gate_band"], 12.0)

    def test_retries_and_unwind_attempts_reach_the_core_from_the_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = _budget_replay(Path(tmp) / "a", _budget_profile(budgets={"hedge": {"retries": 1}, "emergency": {"unwind_attempts": 2}},
                                                                 drop_old=[("hedge_faults", "max_retries"), ("hedge_faults", "unwind_max_attempts")]), run=False).session
            s0 = _budget_replay(Path(tmp) / "b", _budget_profile(), run=False).session
        self.assertEqual((s.oms.residual_policy.max_unwind_attempts, s.oms.hedge_policy.retry_limit), (2, 1))
        self.assertEqual((s0.oms.residual_policy.max_unwind_attempts, s0.oms.hedge_policy.retry_limit), (3, 2))


class Part3CapDynamicAndSchedule(unittest.TestCase):
    """Phase 3 Part 3 (owner decisions 1 and 4): cap dynamic and the hedge schedule are accepted and checked at load; the session runtime REFUSES them (NOT DONE / NOT APPROVED)."""

    def test_the_cap_list_covers_every_profile_and_refuses_an_unknown_value(self):
        from crypto_stat_arb.ems.config import CAP_RULES, ExecutionConfig, ExecutionConfigError
        from new_backtest.profiles import load_profile
        for path in sorted((Path(__file__).resolve().parents[1] / "profiles").glob("*.yaml")):
            cap = ((load_profile(path.stem).get("execution") or {}).get("hedge") or {}).get("cap")
            self.assertTrue(cap is None or cap in CAP_RULES, (path.name, cap))
        with self.assertRaisesRegex(ExecutionConfigError, "execution.hedge.cap must be one of"):
            ExecutionConfig(hedge={"tactic": "IOC_CAPPED", "cap": "fixed"})                     # no alias (owner decision 1)
        ExecutionConfig(hedge={"tactic": "IOC_CAPPED", "cap": "dynamic"})

    def test_cap_dynamic_needs_both_slippage_fields_and_the_residual_clock_then_the_runtime_refuses(self):
        import copy
        from crypto_stat_arb.config import budget_load_problems
        doc = _budget_profile()
        doc["execution"]["hedge"]["cap"] = "dynamic"
        probs = budget_load_problems(doc)
        self.assertTrue(any("execution.budgets.hedge.max_slippage_bps" in p for p in probs))
        self.assertTrue(any("execution.budgets.emergency.max_slippage_bps" in p for p in probs))
        self.assertTrue(any("shared residual clock" in p for p in probs))
        doc["execution"]["budgets"] = copy.deepcopy(MAPPED)
        doc["oms"] = {**(doc.get("oms") or {}), "residual": {"max_residual_age_ms": 5000}}
        self.assertEqual(budget_load_problems(doc), [])
        with tempfile.TemporaryDirectory() as tmp, self.assertRaisesRegex(ValueError, "cap dynamic is NOT DONE: the dynamic quantile is not fitted"):
            _budget_replay(Path(tmp) / "x", doc, run=False)

    def test_the_schedule_key(self):
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        from crypto_stat_arb.ems.layer import ExecutionLayer
        base = {"tactic": "IOC_CAPPED", "cap": "size_aware", "max_slip_bps": 15.0}
        self.assertEqual(ExecutionConfig(hedge={**base, "schedule": "fast"}).sha256(), ExecutionConfig(hedge=base).sha256())       # fast written = absent
        # 9B (owner 25 Nov): a non-fast schedule needs its parameters at load; the old loop (an ExecutionLayer not told the OMS runs it) still refuses; the session runtime builds it.
        params = {"capped_chunks": {"schedule_chunk_qty": 0.5, "schedule_chunk_interval_s": 1.0, "schedule_round_trip_s": 0.05},
                  "slices": {"schedule_slices": 3, "schedule_horizon_s": 2.0, "schedule_round_trip_s": 0.05}}
        for mode in ("capped_chunks", "slices"):
            with self.assertRaisesRegex(ExecutionConfigError, f"schedule {mode} needs"):
                ExecutionConfig(hedge={**base, "schedule": mode})
            cfg = ExecutionConfig(hedge={**base, "schedule": mode, **params[mode]})
            with self.assertRaisesRegex(ValueError, f"schedule {mode}: only the session runtime's OMS"):
                ExecutionLayer(cfg, instrument="X")
            ExecutionLayer(cfg, instrument="X", oms_runs_schedule=True)
        with self.assertRaisesRegex(ExecutionConfigError, "schedule must be one of"):
            ExecutionConfig(hedge={**base, "schedule": "twap"})
        with self.assertRaisesRegex(ExecutionConfigError, "read only with a non-fast schedule"):
            ExecutionConfig(hedge={**base, "schedule_slices": 3})
        doc = _budget_profile()
        doc["execution"]["hedge"].update(schedule="slices", **params["slices"])
        with tempfile.TemporaryDirectory() as tmp, self.assertRaisesRegex(ValueError, "dust_carry next_hedge is not built"):
            _budget_replay(Path(tmp) / "x", doc, run=False)                                 # v1_18 carries dust: schedule + dust carry is refused, not mixed
        for k in ("dust_bound_rule", "dust_max_notional_usdt", "dust_max_age_s"):
            doc["hedge_faults"].pop(k, None)                                            # the dust bound keys need the dust carry: off together
        doc["hedge_faults"]["dust_carry"] = "off"
        with tempfile.TemporaryDirectory() as tmp:
            policy = _budget_replay(Path(tmp) / "x", doc, run=False).session.oms.hedge_policy
            self.assertEqual((policy.schedule, policy.schedule_slices, policy.schedule_round_trip_s), ("slices", 3, 0.05))
            self.assertIsNone(policy.schedule_breaker_net_exposure_s)                  # this replay runs without the profile's breaker (profile_safety off): no breaker limit
        from crypto_stat_arb.ems.layer import hedge_policy_fields
        with self.assertRaisesRegex(ValueError, "only the session runtime's OMS"):
            hedge_policy_fields({**base, "schedule": "slices", **params["slices"]}, 2.0)       # a caller that does not pass the breaker limit cannot run a schedule
        fields = hedge_policy_fields({**base, "schedule": "slices", **params["slices"]}, 2.0, breaker_net_exposure_s=5.0)
        self.assertEqual((fields["schedule"], fields["schedule_breaker_net_exposure_s"], fields["schedule_horizon_s"]), ("slices", 5.0, 2.0))
        self.assertNotIn("schedule", hedge_policy_fields(base, 2.0))                            # fast: the policy fields are what they always were


class NineBScheduleThroughTheSession(unittest.TestCase):
    """9B (owner 25 Nov): the hedge schedule switched ON through the session runtime on the recorded TEST capture (not the 29 Oct / 8 Nov recordings: run rule 6). Mechanism only, no result figure.
    v1_18 with dust carry off (schedule + dust carry is refused), schedule slices 3 over 2 s, against the same profile fast."""

    def test_the_schedule_runs_in_the_session_and_every_plan_closes(self):
        params = {"schedule": "slices", "schedule_slices": 3, "schedule_horizon_s": 2.0, "schedule_round_trip_s": 0.05}
        seen = {}
        with tempfile.TemporaryDirectory() as tmp:
            for mode, extra in (("fast", {}), ("slices", params)):
                doc = _budget_profile()
                for k in ("dust_bound_rule", "dust_max_notional_usdt", "dust_max_age_s"):
                    doc["hedge_faults"].pop(k, None)
                doc["hedge_faults"]["dust_carry"] = "off"
                doc["execution"]["hedge"].update(extra)
                oms = _budget_replay(Path(tmp) / mode, doc).session.oms
                seen[mode] = (dict(oms.sched_stats), sum(len(c) for c in oms.hedge_chains.values()), sum(1 for p in oms.plans.values() if p.state.value != "CLOSED"))
        self.assertEqual(seen["fast"], ({"schedules": 0, "refused": 0, "pieces_opened": 0, "pieces_cancelled": 0}, 1, 0))
        self.assertEqual(seen["slices"], ({"schedules": 1, "refused": 0, "pieces_opened": 3, "pieces_cancelled": 0}, 3, 0))


class Part4RouteRecordFile(unittest.TestCase):
    """Phase 3 Part 4 (owner decision 3): session_route_decisions.jsonl, the hash chain inside, in the run record's output hashes; at the cap a TRUNCATED marker and the manifest counts it."""

    def test_the_file_verifies_as_read_and_is_in_the_run_record(self):
        from crypto_stat_arb.ems.venue_selector import reproduce_route_decision, verify_route_chain
        with tempfile.TemporaryDirectory() as tmp:
            _shadow_run(Path(tmp) / "off")
            replay, _ = _shadow_run(Path(tmp) / "on", "shadow")
            self.assertFalse((Path(tmp) / "off" / sr.ROUTE_RECORD_FILE).exists())                  # fixed: no file
            recs = [json.loads(line) for line in (Path(tmp) / "on" / sr.ROUTE_RECORD_FILE).read_text().splitlines()]
            self.assertEqual(len(recs), len(replay.session.intent_observer.layer.route_records))
            self.assertTrue(verify_route_chain(recs)["ok"])
            self.assertTrue(all(reproduce_route_decision(r) == r["decision"] for r in recs))
            cmp = sr.compare_sessions(Path(tmp) / "off", Path(tmp) / "on", skip=(sr.RUN_RECORD, "session_manifest.json", sr.ROUTE_RECORD_FILE))
            self.assertTrue(cmp["equal"], cmp["different"])

    def test_at_the_cap_the_file_says_truncated_and_the_manifest_counts_it(self):
        from unittest import mock
        from crypto_stat_arb.ems import layer as L
        from crypto_stat_arb.ems.venue_selector import verify_route_chain
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(L, "ROUTE_RECORDS_MAX", 1):
            replay, _ = _shadow_run(Path(tmp) / "on", "shadow")
            lines = [json.loads(x) for x in (Path(tmp) / "on" / sr.ROUTE_RECORD_FILE).read_text().splitlines()]
            layer = replay.session.intent_observer.layer
            self.assertGreater(layer.route_records_dropped, 0)
            self.assertEqual(len(lines), 2)
            self.assertEqual((lines[-1]["truncated"], lines[-1]["records_dropped"]), (True, layer.route_records_dropped))
            self.assertTrue(verify_route_chain(lines)["ok"])                                          # the marker is allowed only last
            m = json.loads((Path(tmp) / "on" / "session_manifest.json").read_text())["execution_layer"]["layer"]["routing"]
            self.assertEqual((m["truncated"], m["route_records_dropped"], m["route_records"]), (True, layer.route_records_dropped, 1))

    def test_the_run_record_hashes_the_file(self):
        import hashlib
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "on"
            replay, result = _shadow_run(out, "shadow")
            sr.write_run_record(out, replay)
            doc = json.loads((out / sr.RUN_RECORD).read_text())
            self.assertEqual(doc["outputs"][sr.ROUTE_RECORD_FILE]["sha256"], hashlib.sha256((out / sr.ROUTE_RECORD_FILE).read_bytes()).hexdigest())


class C5HedgeSchedule(unittest.TestCase):
    """Phase 3 C5 (owner decisions 4 and 6): the schedule as a pure function and its refusal before the first send. No session runs a non-fast schedule."""

    def test_fast_is_todays_single_hedge(self):
        from crypto_stat_arb.ems.venue_selector import hedge_schedule
        self.assertEqual(hedge_schedule(1.0, "fast", lot=0.01), [(0.0, 1.0)])

    def test_pieces_are_lot_multiples_that_sum_exactly(self):
        from crypto_stat_arb.ems.venue_selector import hedge_schedule
        for mode, kw in (("capped_chunks", dict(chunk_qty=0.3, chunk_interval_s=0.5)), ("slices", dict(slices=7, horizon_s=3.0)), ("slices", dict(slices=10, horizon_s=30.0, kappa_h=2.0))):
            sched = hedge_schedule(1.0, mode, lot=0.01, **kw)
            self.assertAlmostEqual(sum(q for _, q in sched), 1.0, places=12)
            self.assertTrue(all(abs(q / 0.01 - round(q / 0.01)) < 1e-9 and q > 0 for _, q in sched))
            self.assertEqual([o for o, _ in sched], sorted(o for o, _ in sched))

    def test_capped_chunks(self):
        from crypto_stat_arb.ems.venue_selector import hedge_schedule
        self.assertEqual(hedge_schedule(1.0, "capped_chunks", lot=0.01, chunk_qty=0.4, chunk_interval_s=0.25), [(0.0, 0.4), (0.25, 0.4), (0.5, 0.2)])

    def test_slices_linear_and_front_loaded(self):
        from crypto_stat_arb.ems.venue_selector import hedge_schedule
        lin = hedge_schedule(1.0, "slices", lot=0.01, slices=4, horizon_s=2.0)
        self.assertEqual(lin, [(0.0, 0.25), (0.5, 0.25), (1.0, 0.25), (1.5, 0.25)])
        front = [q for _, q in hedge_schedule(100.0, "slices", lot=0.01, slices=10, horizon_s=30.0, kappa_h=2.0)]
        self.assertTrue(all(a >= b - 1e-9 for a, b in zip(front, front[1:])))                       # kappa_h > 0: non-increasing
        near = [q for _, q in hedge_schedule(100.0, "slices", lot=0.01, slices=10, horizon_s=30.0, kappa_h=1e-6)]
        self.assertTrue(all(abs(q - 10.0) <= 0.01 for q in near))                                    # kappa_h -> 0: linear
        self.assertEqual(hedge_schedule(1.0, "slices", lot=0.01, slices=1, horizon_s=5.0), [(0.0, 1.0)])

    def test_a_piece_below_the_minimum_merges_forward(self):
        from crypto_stat_arb.ems.venue_selector import hedge_schedule
        sched = hedge_schedule(0.1, "slices", lot=0.01, slices=10, horizon_s=1.0, min_qty=0.07)
        self.assertTrue(all(q >= 0.07 - 1e-12 for _, q in sched))
        self.assertAlmostEqual(sum(q for _, q in sched), 0.1, places=12)

    def test_refusal_before_the_first_send(self):
        from crypto_stat_arb.ems.venue_selector import hedge_schedule, schedule_refusal
        long = hedge_schedule(10.0, "slices", lot=0.01, slices=10, horizon_s=30.0)
        self.assertIn("SCHEDULE_CANNOT_FINISH", schedule_refusal(long, round_trip_s=0.05, residual_clock_s=5.0, breaker_net_exposure_s=5.0))
        short = hedge_schedule(10.0, "capped_chunks", lot=0.01, chunk_qty=5.0, chunk_interval_s=0.2)
        self.assertIsNone(schedule_refusal(short, round_trip_s=0.05, residual_clock_s=5.0, breaker_net_exposure_s=5.0))
        self.assertIn("SCHEDULE_CANNOT_FINISH", schedule_refusal(short, round_trip_s=0.05, residual_clock_s=5.0, breaker_net_exposure_s=0.2))    # the shorter limit governs

    def test_bad_arguments_are_refused(self):
        from crypto_stat_arb.ems.venue_selector import hedge_schedule
        for args, kw in ((("twap",), {}), (("capped_chunks",), {}), (("slices",), {"slices": 0, "horizon_s": 1.0})):
            with self.assertRaises(ValueError):
                hedge_schedule(1.0, *args, lot=0.01, **kw)
        with self.assertRaisesRegex(ValueError, "whole number of lots"):
            hedge_schedule(1.005, "fast", lot=0.01)


class C5HarnessOnTheSessionCommand(unittest.TestCase):
    """C5 harness (owner 21 Nov, option (1)-(3)): one fast run's own hedge decisions, the recorded hedge books, the arms evaluated OFFLINE; nothing sent, nothing fed back."""

    def test_the_harness_reads_a_session_run_and_evaluates_each_arm(self):
        from new_backtest import hedge_schedule_study as H
        from test_session_replay import RunRecordInterlockAndCompare as W
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            replay, result = _replay_run(run, causal_intervals=True)
            cap = Path(tmp) / "capture"
            decisions = H.hedge_decisions(run)
            self.assertEqual(len(decisions), sum(1 for r in replay.session.intent_observer.layer.journal if r.get("event") == "intent" and r.get("role") == "hedge"))
            self.assertGreater(len(decisions), 0)
            before = {p.name: p.read_bytes() for p in run.iterdir()}
            profile = json.loads((run / "session_manifest.json").read_text())["profile"]
            code = H.main([str(Path(tmp) / "study"), "--recording", str(cap), "--from-run", str(run), "--profile", profile, "--round-trip-s", "0.05", "--slices", "4", "--horizon-s", "1.0"])
            self.assertEqual(code, 0)
            self.assertEqual({p.name: p.read_bytes() for p in run.iterdir()}, before)                  # nothing fed back into the run
            doc = json.loads((Path(tmp) / "study" / "hedge_schedule_study.json").read_text())
            self.assertTrue(doc["label"].startswith("COUNTERFACTUAL"))
            self.assertIn("does NOT reproduce", doc["label"])
            self.assertEqual(set(doc["arms"]), {"fast", "capped_chunks", "slices"})
            fast = doc["arms"]["fast"]
            self.assertEqual(fast["decisions"], len(decisions))
            self.assertTrue(all(r["pieces"] == 1 for r in fast["rows"]))
            if fast["cost_bps_mean"] is not None:
                self.assertEqual(fast["unhedged_base_seconds_mean"], 0.0)                              # fast: no wait

    def test_walk_cost_and_a_refused_arm(self):
        from decimal import Decimal as D
        from new_backtest import hedge_schedule_study as H
        snap = {"valid": True, "bids": [(D("100"), D("1")), (D("99"), D("1"))], "asks": [(D("101"), D("5"))]}
        cost, share = H.walk_bps(snap, "sell", 2.0)
        self.assertAlmostEqual(cost, 50.0)                                                             # VWAP 99.5 against the 100 touch
        self.assertEqual(share, 1.0)
        dec = [{"intent_id": "h", "ts": 1.0, "venue": "BINANCE", "side": "sell", "qty": 1.0}]
        books = {int(1e9) + int(round(o * 1e9)): snap for o in (0.0, 1.0, 2.0, 3.0, 10.0, 20.0)}
        res = H.evaluate(dec, books, {"slow": {"mode": "slices", "params": {"slices": 2, "horizon_s": 20.0}}}, lot=0.01, min_qty=0.0, round_trip_s=0.05, residual_clock_s=5.0, breaker_net_exposure_s=5.0)
        self.assertEqual((res["slow"]["refused"], res["slow"]["refusal_reasons"]), (1, ["SCHEDULE_CANNOT_FINISH"]))


class A2ParityCommand(unittest.TestCase):
    """A2 (owner 21 Nov): the parity report over the common rows; the command's parser; the paper setup takes a labelled case."""

    def test_a_parity_run_reaches_its_report_and_replays_with_the_paper_configs_dataset(self):
        """Owner 3 Dec ("go ahead with your recommendations"): W12 item 1 made the session command's --dataset required, and parity's replay call did not pass it, so every parity run
        stopped after its paper hour with "the following arguments are required: --dataset" (stage E, 3 Dec). The replay now takes the dataset the paper config was built with."""
        from new_backtest.batch_backtest import PARITY_DATASET, parity_main
        self.assertEqual(PARITY_DATASET, "none")                                    # parity diagnosis 4 Dec (step 1): paper applies no dataset entry, so neither does its replay
        with tempfile.TemporaryDirectory() as tmp:
            session = Path(tmp) / "out" / "live" / "a2"
            (session / "paper").mkdir(parents=True)                                 # an existing paper session (--from-recording): no paper run here, no feed, no key
            self.assertEqual(parity_main(["perp_perp_maker_taker_v1_19", str(Path(tmp) / "out"), "--minutes", "1", "--from-recording", str(session), "--date", "2026-12-03"]), 0)
            report = json.loads((Path(tmp) / "out" / "parity_report.json").read_text())
            self.assertEqual((report["profile"], report["date"]), ("perp_perp_maker_taker_v1_19", "2026-12-03"))
            self.assertTrue((Path(tmp) / "out" / "replay" / "session_manifest.json").exists())
            ident = json.loads((Path(tmp) / "out" / "replay" / "session_manifest.json").read_text())["manifest"]["release_identity"]
            self.assertNotIn("dataset_settings", ident)                              # no March maker windows on a live recording's replay

    def test_the_report_is_equal_for_one_run_and_lists_every_difference(self):
        import shutil
        from new_backtest.batch_backtest import parity_report
        with tempfile.TemporaryDirectory() as tmp:
            _replay_run(Path(tmp) / "a")
            shutil.copytree(Path(tmp) / "a", Path(tmp) / "b")
            rep = parity_report(Path(tmp) / "a", Path(tmp) / "b")
            self.assertTrue(rep["equal"], rep)
            self.assertGreater(rep["files"]["session_fills.jsonl"]["paper_rows"], 0)
            rows = (Path(tmp) / "b" / "session_fills.jsonl").read_text().splitlines()
            first = json.loads(rows[0]); first["fill_price"] = "0.01"; rows[0] = json.dumps(first)
            (Path(tmp) / "b" / "session_fills.jsonl").write_text("\n".join(rows) + "\n")
            rep = parity_report(Path(tmp) / "a", Path(tmp) / "b")
            self.assertFalse(rep["equal"])
            d = rep["files"]["session_fills.jsonl"]["first_differences"][0]
            self.assertEqual((d["row"], d["replay"]["fill_price"]), (0, "0.01"))

    def test_both_sides_empty_is_not_evaluable_never_equal(self):
        """Owner 23 Nov batch (VM_RESULTS_22NOV): four EMPTY row files were reported equal. Now: NOT_EVALUABLE, `equal` null."""
        from new_backtest.batch_backtest import parity_report
        with tempfile.TemporaryDirectory() as tmp:
            for side in ("a", "b"):
                (Path(tmp) / side).mkdir()
                (Path(tmp) / side / "session_manifest.json").write_text(json.dumps({"strategy_counters": {"evaluations": 10, "signals": 0, "rejects": {"no_edge": 10}}}))
            rep = parity_report(Path(tmp) / "a", Path(tmp) / "b")
            self.assertEqual((rep["verdict"], rep["equal"]), ("NOT_EVALUABLE", None))
            self.assertTrue(rep["equal_by_part"]["row_files"])

    def test_strategy_counters_and_gate_windows_are_compared(self):
        import shutil
        from new_backtest.batch_backtest import parity_report, parity_gate_windows, parity_strategy_counters
        c = parity_strategy_counters({"evaluations": 100, "signals": 2, "best_edge_seen_bps": None, "rejects": {"no_edge": 90, "cross_venue_skew": 8}},
                                     {"evaluations": 101, "signals": 2, "rejects": {"no_edge": 91, "cross_venue_skew": 8}})
        self.assertFalse(c["equal"])
        self.assertEqual(c["differing"], ["evaluations", "rejects.no_edge"])
        self.assertEqual(c["counters"]["evaluations"]["replay_minus_paper"], 1)
        fh = lambda ts, state: {"event_type": "FEED_HEALTH_STATE", "ts_ns": ts, "venue": "BYBIT", "instrument_id": "X", "stream": "book", "state": state}
        live = {"event_type": "FEED_CONTROL_STATE_TRANSITION", "ts_ns": 1, "venue": "BYBIT", "new_risk_allowed": False}
        tib = {"event_type": "TIME_INTEGRITY_BLOCK", "ts_ns": 3}
        g = parity_gate_windows([live, fh(10, "DEGRADED"), fh(30, "HEALTHY"), tib, fh(50, "UNSAFE")], [fh(10, "DEGRADED"), fh(30, "HEALTHY"), tib, fh(50, "UNSAFE")])
        self.assertTrue(g["equal"])                                                                    # the live-only book gate is listed, not counted
        key = "FEED_HEALTH_STATE|BYBIT|X|book"
        self.assertEqual(g["gates"][key]["first_paper"], [[10, 30], [50, None]])
        self.assertTrue(g["gates"]["FEED_CONTROL_STATE_TRANSITION|BYBIT"]["live_only"])
        g = parity_gate_windows([fh(10, "DEGRADED"), fh(30, "HEALTHY")], [fh(12, "DEGRADED"), fh(30, "HEALTHY"), tib])
        self.assertFalse(g["equal"])
        self.assertEqual(g["gates"][key]["offsets_ms_paper_minus_replay"], [[-2e-06, 0.0]])          # 2 ns earlier on the paper side, same end
        self.assertEqual(g["gates"][key]["max_abs_offset_ms"], 2e-06)
        self.assertEqual(g["point_blocks"]["TIME_INTEGRITY_BLOCK"], {"paper": 0, "replay": 1, "equal": False})
        with tempfile.TemporaryDirectory() as tmp:                                                     # a run with fills: a counter difference alone makes it DIFFERENT
            _replay_run(Path(tmp) / "a")
            shutil.copytree(Path(tmp) / "a", Path(tmp) / "b")
            self.assertEqual(parity_report(Path(tmp) / "a", Path(tmp) / "b")["verdict"], "EQUAL")
            m = json.loads((Path(tmp) / "b" / "session_manifest.json").read_text())
            m["strategy_counters"]["evaluations"] = m["strategy_counters"].get("evaluations", 0) + 1
            (Path(tmp) / "b" / "session_manifest.json").write_text(json.dumps(m))
            rep = parity_report(Path(tmp) / "a", Path(tmp) / "b")
            self.assertEqual((rep["verdict"], rep["equal"], rep["equal_by_part"]["row_files"]), ("DIFFERENT", False, True))

    def test_the_paper_setup_takes_a_labelled_case_and_testnet_refuses_overrides(self):
        from new_backtest.profiles import ProfileError
        s = sr.live_paper_setup("perp_perp_maker_taker_v1_18", overrides=["oms.session_limits.clock_offset.source=server_time"], case_label="a2_mac")
        self.assertEqual(s["session_kwargs"]["session_limits"]["clock_offset"]["source"], "server_time")
        self.assertNotEqual(s["profile_lifecycle"]["effective_settings_sha256"], sr.live_paper_setup("perp_perp_maker_taker_v1_18")["profile_lifecycle"]["effective_settings_sha256"])
        with self.assertRaises(ProfileError):
            sr.live_paper_setup("perp_perp_maker_taker_v1_18", overrides=["arb.p_fail=0.1"])            # an override needs a case label



class C4StaleQuoteRule(unittest.TestCase):
    """Phase 3 C4 (owner 22 Nov): arb.stale_quote_rule. off (default; every profile, v1_18 included) = today's validity: an unmeasurable edge keeps the quote. entry_checks = a resting quote is also withdrawn
    when an entry check would refuse it now, through THE entry's own helpers (_book_problem, _cross_venue_skew_exceeded, the hedge touch and _hedge_vwap_view), so the two cannot disagree. SYNTHETIC books."""
    NOW = 100.0

    def strategy(self, rule="off", **kw):
        from types import SimpleNamespace
        from crypto_stat_arb.strategies.arb_strategy import ArbConfig, CrossVenueArbStrategy
        venues = {"bybit": SimpleNamespace(fees=SimpleNamespace(maker_bps=-0.5, taker_bps=5.5)), "binance": SimpleNamespace(fees=SimpleNamespace(maker_bps=2.0, taker_bps=5.0))}
        cfg = dict(mode="maker_taker", maker_venues=("bybit",), profile="perp_perp_maker_taker_v1", entry_hedge_price="vwap", max_clip_base=2.0, max_position_base=2.0, depth_utilisation=1.0, max_walk_bps=5.0,
                   safety_buffer_bps=0.5, min_net_edge_bps=1.0, max_touch_age_s=60.0, max_book_age_s=1000.0, max_spread_bps=1000.0, max_cross_venue_skew_s=0.0, quote_withdraw=True, stale_quote_rule=rule)
        cfg.update(kw)
        return CrossVenueArbStrategy("SOLUSDT", venues, ArbConfig(**cfg))

    def books(self, maker_bids=None, maker_asks=None, hedge_bids=None, maker_ts=None, hedge_ts=None):
        from crypto_stat_arb.simulation.order_book import float_mirror
        maker = float_mirror("bybit", "SOLUSDT", maker_bids or {100.20: 10.0, 100.19: 10.0}, maker_asks or {100.30: 10.0, 100.31: 10.0}, self.NOW if maker_ts is None else maker_ts)
        hedge = float_mirror("binance", "SOLUSDT", hedge_bids or {100.30: 10.0, 100.29: 10.0}, {100.40: 10.0, 100.41: 10.0}, self.NOW if hedge_ts is None else hedge_ts)
        return {"bybit": maker, "binance": hedge}

    def both(self, books, now=None, qty=1.0, **kw):
        now = self.NOW if now is None else now
        return (self.strategy("off", **kw).quote_validity("bybit", "buy", 100.20, qty, books, now),
                self.strategy("entry_checks", **kw).quote_validity("bybit", "buy", 100.20, qty, books, now))

    def test_a_measurable_quote_gets_the_same_answer_on_and_off(self):
        off, on = self.both(self.books())
        self.assertEqual(off, on)
        self.assertEqual(off[2], "ok")

    def test_the_unmeasurable_cases_keep_the_quote_off_and_withdraw_it_on(self):
        off, on = self.both(self.books(), now=self.NOW + 61.0)                                     # hedge touch older than max_touch_age_s (60)
        self.assertEqual((off, on), ((True, None, "stale_hedge_touch"), (False, None, "stale_rule:hedge_touch_stale")))
        off, on = self.both(self.books(), qty=50.0)                                                # the hedge book holds 20: it cannot fill the remaining 50
        self.assertEqual((off, on), ((True, None, "hedge_depth_unknown"), (False, None, "stale_rule:hedge_depth_short")))

    def test_each_book_check_of_the_entry_withdraws_with_its_role(self):
        crossed = self.books(maker_bids={100.35: 1.0}, maker_asks={100.30: 1.0})                   # crossed maker book: the reason is the ENTRY's own verdict on it (its first failing check)
        _, on = self.both(crossed)
        entry_says = self.strategy("off")._book_problem(crossed["bybit"], None, self.NOW)
        self.assertIn(entry_says, ("not_ready", "crossed"))
        self.assertEqual(on, (False, None, f"stale_rule:maker_{entry_says}"))
        _, on = self.both(self.books(), max_spread_bps=5.0)                                        # the maker spread is ~10 bps
        self.assertEqual(on, (False, None, "stale_rule:maker_wide_spread"))
        _, on = self.both(self.books(hedge_ts=self.NOW - 5.0), max_book_age_s=1.0)                 # hedge book older than max_book_age_s
        self.assertEqual(on, (False, None, "stale_rule:hedge_stale"))
        off, on = self.both(self.books(hedge_ts=self.NOW - 0.5), max_cross_venue_skew_s=0.2)        # books 0.5 s apart, limit 0.2 s
        self.assertEqual(on, (False, None, "stale_rule:cross_venue_skew"))
        self.assertTrue(off[0])                                                                     # off: book state and skew are entry checks only

    def test_the_entry_counts_the_same_rejects_through_the_shared_helper(self):
        from crypto_stat_arb.simulation.venue_state import VenueState
        s = self.strategy("off", max_spread_bps=5.0)
        b = self.books()
        self.assertFalse(s._venue_tradeable("bybit", b["bybit"], VenueState("bybit"), self.NOW))
        self.assertEqual(s.rejects["wide_spread"], 1)
        s = self.strategy("off")
        self.assertTrue(s._venue_tradeable("bybit", b["bybit"], VenueState("bybit"), self.NOW))
        self.assertEqual(sum(s.rejects.get(k, 0) for k in ("not_ready", "stale", "crossed", "wide_spread", "toxic")), 0)

    def test_the_session_shim_counts_only_real_withdrawals_by_reason(self):
        from types import SimpleNamespace
        from crypto_stat_arb.strategies.arb_strategy import ArbSessionStrategy
        shim = ArbSessionStrategy(self.strategy("entry_checks"), ledger=None, oms=SimpleNamespace(plans={}), states={}, instruments=None, instrument_id="X",
                                  venue_names={"bybit": "BYBIT", "binance": "BINANCE"}, view_books=lambda: {})
        shim.note_quote_withdrawn({"reason": "stale_rule:hedge_touch_stale", "venue_feed": "bybit", "side": "buy"}, 1)
        shim.note_quote_withdrawn({"reason": "edge_below_threshold", "venue_feed": "bybit", "side": "buy"}, 2)
        self.assertEqual(shim.stale_rule_withdrawals, {"stale_rule:hedge_touch_stale": 1})
        self.assertEqual(shim.withdrawn_by_validity, 2)

    def test_a_stale_rule_withdrawal_carries_both_book_ages_and_no_other_reason_does(self):
        """C4 remainder (owner 23 Nov batch): the maker and hedge book ages (ms since each book's last update) on a stale-rule withdrawal; observe-only."""
        from types import SimpleNamespace
        from crypto_stat_arb.strategies.arb_strategy import ArbSessionStrategy
        from crypto_stat_arb.session import TradingSession
        books = self.books(maker_ts=self.NOW - 0.25, hedge_ts=self.NOW - 2.0)
        self.assertEqual(ArbSessionStrategy._stale_rule_book_ages_ms("bybit", books, self.NOW), {"maker": 250.0, "hedge": 2000.0})
        never = self.books(hedge_ts=0.0)
        self.assertEqual(ArbSessionStrategy._stale_rule_book_ages_ms("bybit", never, self.NOW)["hedge"], None)    # a book that never updated
        calls = []
        oms = SimpleNamespace(withdraw_quote=lambda *a, **k: calls.append((a, k)) or True)
        quotes = [{"order_id": "a", "net_bps": None, "reason": "stale_rule:hedge_stale", "venue_feed": "bybit", "side": "buy", "book_ages_ms": {"maker": 1.0, "hedge": 2.0}},
                  {"order_id": "b", "net_bps": -2.0, "reason": "edge_below_threshold", "venue_feed": "bybit", "side": "buy"}]
        strat = SimpleNamespace(quotes_to_withdraw=lambda books, now: quotes, note_quote_withdrawn=lambda q, now: None)
        fake = SimpleNamespace(strategies=[strat], oms=oms, books={}, quotes_withdrawn=0)
        TradingSession._withdraw_invalid_quotes(fake, 5)
        self.assertEqual(calls[0][1], {"detail": {"book_ages_ms": {"maker": 1.0, "hedge": 2.0}}})
        self.assertEqual(calls[1], (("b", 5, "edge_below_threshold", -2.0), {}))                    # any other reason: the old call, byte for byte
        self.assertEqual(fake.quotes_withdrawn, 2)

    def test_the_key_is_validated_and_off_in_the_candidate(self):
        with self.assertRaisesRegex(ValueError, "must be 'off' or 'entry_checks'"):
            self.strategy("on")
        with self.assertRaisesRegex(ValueError, "needs quote_withdraw"):
            self.strategy("entry_checks", quote_withdraw=False)
        from new_backtest.profiles import load_profile
        for name in ("perp_perp_maker_taker_v1_18", "perp_perp_maker_taker_v1_18_case_exit_triggers"):
            self.assertNotIn("stale_quote_rule", load_profile(name)["arb"], name)                  # absent = off: the switch changes cancels, so it stays off



class B5PolicyTable(unittest.TestCase):
    """Phase 3 B5 (owner 23 Nov batch): ems/tactics/base.py POLICY_TABLE, one (action, reason_code, component, status) per market state. Observe-only. Every BUILT/BUILT_OFF row's reason string is
    found in its named component (SOURCE check); the rows whose component is pure or cheap are DRIVEN through the real component (quote validity, the S0 repricing rule, the entry's book and skew
    checks); a NO_CONSUMER row fails loudly once something consumes it."""
    SRC = Path(__file__).resolve().parents[1] / "src" / "crypto_stat_arb"

    def table(self):
        from crypto_stat_arb.ems.tactics.base import POLICY_ACTIONS, POLICY_STATES, POLICY_STATUSES, POLICY_TABLE
        return POLICY_TABLE, POLICY_STATES, POLICY_ACTIONS, POLICY_STATUSES

    def test_one_row_per_state_with_known_values(self):
        table, states, actions, statuses = self.table()
        self.assertEqual(len(states), len(set(states)))
        for state, row in table.items():
            self.assertEqual(len(row), 4, state)
            self.assertIn(row[0], actions, state)
            self.assertIn(row[3], statuses, state)

    def test_every_built_row_names_a_component_that_writes_its_reason(self):
        import ast
        table, *_ = self.table()
        for state, (action, reason, component, status) in table.items():
            if status == "NO_CONSUMER":
                continue
            path, fn = component.split(":")
            text = (self.SRC / path).read_text()
            node = next((n for n in ast.walk(ast.parse(text)) if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name == fn), None)
            self.assertIsNotNone(node, f"{state}: {component} not found")
            body = ast.get_source_segment(text, node)
            self.assertIn(reason.rstrip("*"), body, f"{state}: {reason!r} not written by {component}")

    def test_the_cheap_components_are_driven_and_agree_with_the_table(self):
        from crypto_stat_arb.ems.tactics.passive import RepriceConfig, RepriceState, decide_reprice
        table, *_ = self.table()
        c4 = C4StaleQuoteRule()
        c4.NOW = C4StaleQuoteRule.NOW
        seen = {}
        validity = lambda rule, books, **kw: c4.strategy(rule, **{k: v for k, v in kw.items() if k not in ("now", "qty")}).quote_validity("bybit", "buy", 100.20, kw.get("qty", 1.0), books, kw.get("now", c4.NOW))
        as_row = lambda v: ("maintain" if v[0] else "cancel", v[2])
        seen["QUOTE_EDGE_HOLDS"] = as_row(validity("off", c4.books()))
        seen["QUOTE_EDGE_GONE"] = as_row(validity("off", c4.books(), min_net_edge_bps=50.0))
        seen["QUOTE_HEDGE_TOUCH_STALE"] = as_row(validity("off", c4.books(), now=c4.NOW + 61.0))
        seen["QUOTE_HEDGE_DEPTH_SHORT"] = as_row(validity("off", c4.books(), qty=50.0))
        v = as_row(validity("entry_checks", c4.books(), qty=50.0))
        self.assertTrue(v[1].startswith("stale_rule:"))
        seen["QUOTE_FAILS_ENTRY_CHECK"] = (v[0], "stale_rule:*")
        cfg = RepriceConfig(enabled=True, band_down_bps=1.0, min_interval_ms=1000.0, max_age_s=15.0)
        act = {"HOLD": "maintain", "AMEND": "amend", "CANCEL_REPLACE": "amend", "CANCEL": "cancel"}
        rp = lambda target, now=1.0: (lambda d: (act[d.action], d.reason))(decide_reprice(cfg, "buy", 100.0, target, now, RepriceState(0.0)))
        seen["QUOTE_TARGET_INSIDE_BAND"] = rp(99.995)
        seen["QUOTE_TARGET_MOVED_ADVERSE"] = rp(99.90)
        seen["QUOTE_AT_MAX_AGE"] = rp(99.995, now=16.0)
        seen["QUOTE_NO_TARGET"] = rp(None)
        s = c4.strategy("off", max_spread_bps=5.0, max_book_age_s=1.0)
        crossed = c4.books(maker_bids={100.35: 1.0}, maker_asks={100.30: 1.0})
        entry = lambda book: ("pause", s._book_problem(book, None, c4.NOW))
        seen["BOOK_WIDE_SPREAD"] = entry(c4.books()["bybit"])
        seen["BOOK_STALE"] = entry(c4.books(maker_ts=c4.NOW - 5.0)["bybit"])
        r = entry(crossed["bybit"])
        seen["BOOK_CROSSED" if r[1] == "crossed" else "BOOK_NOT_READY"] = r
        skew = c4.strategy("off", max_cross_venue_skew_s=0.2)
        b = c4.books(hedge_ts=c4.NOW - 0.5)
        self.assertTrue(skew._cross_venue_skew_exceeded(b["bybit"], b["binance"]))
        seen["CROSS_VENUE_SKEW"] = ("pause", "cross_venue_skew")
        for state, got in seen.items():
            self.assertEqual(got, table[state][:2], state)
        self.assertEqual(len(seen), 13)

    def test_no_consumer_rows_have_none_and_built_off_rows_are_off_in_the_candidate(self):
        from new_backtest.profiles import load_profile
        table, *_ = self.table()
        deciders = "".join((self.SRC / f).read_text() for f in ("strategies/arb_strategy.py", "oms.py", "session.py")).lower()
        self.assertEqual(table["BOOK_THINNING"][3], "NO_CONSUMER")
        self.assertNotIn("book_risk", deciders)                                                       # W3 not built: when it is, this row must change
        self.assertNotIn("vpin", deciders)
        self.assertNotIn("dislocation", ((self.SRC / "strategies/arb_strategy.py").read_text() + (self.SRC / "oms.py").read_text()).lower())   # W6 notify-only: no decider reads an episode
        arb = load_profile("perp_perp_maker_taker_v1_18")["arb"]
        self.assertFalse(arb["block_on_toxic"])
        self.assertNotIn("stale_quote_rule", arb)
        self.assertTrue(arb["quote_withdraw"])
        self.assertEqual({k for k, r in table.items() if r[3] == "BUILT_OFF"}, {"QUOTE_FAILS_ENTRY_CHECK", "BOOK_TOXIC", "QUOTE_HEDGE_BOOK_BEHIND"})



class C3EntryHedgeDepth(unittest.TestCase):
    """Phase 3 C3 (owner 23 Nov batch): arb.entry_hedge_depth_check. off (default, every profile) | refuse_short | refuse_short_and_unknown. The bound is the hedge cap's own (execution.hedge.max_slip_bps
    past the touch). SYNTHETIC books; the recorded book only, no synthetic depth in the rule."""
    NOW = 100.0

    def strategy(self, check="off", cap_bps=0.5, **kw):
        from types import SimpleNamespace
        from crypto_stat_arb.strategies.arb_strategy import ArbConfig, CrossVenueArbStrategy
        venues = {"bybit": SimpleNamespace(fees=SimpleNamespace(maker_bps=-0.5, taker_bps=5.5)), "binance": SimpleNamespace(fees=SimpleNamespace(maker_bps=2.0, taker_bps=5.0))}
        cfg = dict(mode="maker_taker", maker_venues=("bybit",), profile="perp_perp_maker_taker_v1", entry_hedge_price="vwap", max_clip_base=2.0, max_position_base=2.0, depth_utilisation=1.0,
                   max_walk_bps=5.0, safety_buffer_bps=0.5, min_net_edge_bps=1.0, max_touch_age_s=60.0, entry_hedge_depth_check=check,
                   **({"entry_hedge_depth_cap_bps": cap_bps} if check != "off" else {}))
        cfg.update(kw)
        return CrossVenueArbStrategy("SOLUSDT", venues, ArbConfig(**cfg))

    def books(self, hedge_bids):
        from crypto_stat_arb.simulation.order_book import float_mirror
        return {"bybit": float_mirror("bybit", "SOLUSDT", {100.20: 10.0, 100.19: 10.0}, {100.30: 10.0, 100.31: 10.0}, self.NOW),
                "binance": float_mirror("binance", "SOLUSDT", hedge_bids, {101.00: 10.0, 101.01: 10.0}, self.NOW)}

    def signal(self, strat, books):
        from crypto_stat_arb.simulation.venue_state import VenueState
        from crypto_stat_arb.strategies.arb_strategy import InventoryBook
        return strat._evaluate_maker_taker("bybit", "binance", books, {v: VenueState(v) for v in books}, InventoryBook(), self.NOW)

    THIN = {100.30: 0.5, 100.29: 2.0, 100.28: 5.0}                       # a 2.0 clip needs the second level: 1 bp past the touch

    def test_short_unknown_and_fit_are_told_apart(self):
        s = self.strategy("refuse_short", cap_bps=0.5)                     # cap 100.30 x (1 - 0.5 bp) = 100.295: only the touch (0.5) is inside
        b = self.books(self.THIN)["binance"]
        self.assertEqual(s._hedge_depth_at_cap(b, "bid", 2.0), "short")      # the book shows levels past the cap
        self.assertIsNone(s._hedge_depth_at_cap(b, "bid", 0.5))
        bbo = self.books({100.30: 0.5})["binance"]                          # a best-bid/ask-only (or captured) book that ends inside the cap
        self.assertEqual(s._hedge_depth_at_cap(bbo, "bid", 2.0), "unknown")
        self.assertIsNone(self.strategy("refuse_short", cap_bps=15.0)._hedge_depth_at_cap(b, "bid", 2.0))     # the v1_18 bound: 7.5 inside

    def test_the_modes_refuse_count_or_admit(self):
        b = self.books(self.THIN)["binance"]
        bbo = self.books({100.30: 0.5})["binance"]
        off = self.strategy("off")
        self.assertFalse(off._entry_hedge_depth_refused(b, "bid", 2.0))
        self.assertEqual({k: v for k, v in off.rejects.items() if "hedge_depth" in k and v}, {})        # off counts nothing
        s = self.strategy("refuse_short")
        self.assertTrue(s._entry_hedge_depth_refused(b, "bid", 2.0))
        self.assertFalse(s._entry_hedge_depth_refused(bbo, "bid", 2.0))
        self.assertEqual((s.rejects["hedge_depth_short_at_cap"], s.rejects["hedge_depth_unknown_at_cap_admitted"]), (1, 1))
        s = self.strategy("refuse_short_and_unknown")
        self.assertTrue(s._entry_hedge_depth_refused(bbo, "bid", 2.0))
        self.assertEqual(s.rejects["hedge_depth_unknown_at_cap"], 1)

    def test_the_entry_is_refused_on_and_sent_off(self):
        sig = self.signal(self.strategy("off"), self.books(self.THIN))
        self.assertIsNotNone(sig)
        self.assertGreater(sig.qty, 0.5)                                    # the walk band (5 bps) reaches past a 0.5 bp cap
        on = self.strategy("refuse_short", cap_bps=0.5)
        self.assertIsNone(self.signal(on, self.books(self.THIN)))
        self.assertEqual(on.rejects["hedge_depth_short_at_cap"], 1)
        wide = self.strategy("refuse_short", cap_bps=15.0)
        self.assertEqual(self.signal(wide, self.books(self.THIN)).qty, sig.qty)    # a cap wider than the walk band never refuses: the entry already sizes from the depth inside the band

    def test_validation_profile_copy_and_off_in_the_candidate(self):
        from new_backtest.profiles import apply_overrides, apply_profile, load_profile
        with self.assertRaisesRegex(ValueError, "must be 'off', 'refuse_short' or 'refuse_short_and_unknown'"):
            self.strategy("on")
        with self.assertRaisesRegex(ValueError, "needs entry_hedge_depth_cap_bps"):
            self.strategy("refuse_short", cap_bps=0.0)
        kw = dict(dataset="mar2024", data_root="", pair="SOLUSDT", start_date="2026-10-29", end_date="2026-10-29", output_dir=tempfile.gettempdir())
        self.assertEqual(apply_profile(load_profile("perp_perp_maker_taker_v1_18"), **kw).arb.entry_hedge_depth_check, "off")
        self.assertNotIn("entry_hedge_depth_check", load_profile("perp_perp_maker_taker_v1_18")["arb"])
        on = apply_profile(apply_overrides(load_profile("perp_perp_maker_taker_v1_18"), ["arb.entry_hedge_depth_check=refuse_short"], "c3_on"), **kw).arb
        self.assertEqual((on.entry_hedge_depth_check, on.entry_hedge_depth_cap_bps), ("refuse_short", 15.0))   # copied from execution.hedge.max_slip_bps



class C1DynamicCapMechanism(unittest.TestCase):
    """Phase 3 C1 mechanism (owner 23 Nov batch): cap dynamic reads a FITTED table given as an explicit input (execution.hedge.dynamic_table {path, sha256}); while it is absent every runtime refuses.
    No fitted table exists: the tables below are TEST FIXTURES (numbers chosen for the arithmetic, not fitted); a fixture is accepted only by building the object directly, never by the loader."""

    def table(self, rows=(("all", "0.5", 3.0), ("all", "2", 8.0))):
        from decimal import Decimal as D
        from crypto_stat_arb.ems.layer import DynamicCapTable
        return DynamicCapTable("test-fixture", "TEST FIXTURE, not fitted", "TEST", 0.99, tuple((r, D(q), b) for r, q, b in rows))

    def test_the_cap_follows_the_row_for_the_size_and_never_passes_the_absolute_limit(self):
        from decimal import Decimal as D
        from crypto_stat_arb.ems.layer import hedge_cap_dynamic
        t, tick = self.table(), D("0.01")
        cap, binds, row = hedge_cap_dynamic("sell", D("100.00"), D("0.4"), t, 15.0, tick)            # 3 bps below the bid, a sell floor rounds UP
        self.assertEqual((cap, binds, row[2]), (D("99.97"), False, 3.0))
        cap, binds, row = hedge_cap_dynamic("buy", D("100.00"), D("1.5"), t, 15.0, tick)             # 8 bps above the ask, a buy cap rounds DOWN
        self.assertEqual((cap, binds, row[2]), (D("100.08"), False, 8.0))
        cap, binds, row = hedge_cap_dynamic("buy", D("100.00"), D("1.5"), t, 5.0, tick)              # the absolute limit binds
        self.assertEqual((cap, binds), (D("100.05"), True))
        cap, binds, row = hedge_cap_dynamic("buy", D("100.00"), D("3"), t, 15.0, tick)               # beyond the table: the absolute limit, recorded as such
        self.assertEqual((cap, binds, row), (D("100.15"), True, None))
        cap, _, _ = hedge_cap_dynamic("buy", D("100.003"), D("0.4"), t, 15.0, tick)                  # 100.033 on the grid without loosening: 100.03
        self.assertEqual(cap, D("100.03"))

    def test_the_loader_refuses_anything_not_fitted_or_not_verifiable(self):
        import hashlib
        from crypto_stat_arb.ems.layer import load_dynamic_cap_table
        good = {"status": "FITTED", "source": "x", "delay_basis": "y", "quantile": 0.99, "rows": [{"regime": "all", "size_max_base": 1, "cap_bps": 4.0}]}
        with tempfile.TemporaryDirectory() as tmp:
            def spec(doc, sha=None):
                f = Path(tmp) / "t.json"
                f.write_text(json.dumps(doc))
                return {"path": str(f), "sha256": sha or hashlib.sha256(f.read_bytes()).hexdigest()}
            self.assertEqual(load_dynamic_cap_table(spec(good)).rows[0][2], 4.0)
            for doc, msg in (({**good, "status": "TEST_FIXTURE"}, "status must be 'FITTED'"), ({**good, "source": ""}, "source must say"),
                             ({**good, "quantile": 1.0}, "quantile"), ({**good, "rows": [{"regime": "high_vol", "size_max_base": 1, "cap_bps": 4.0}]}, "no regime provider"),
                             ({**good, "rows": []}, "no rows"), ({**good, "rows": [{"regime": "all", "size_max_base": 2, "cap_bps": 1.0}, {"regime": "all", "size_max_base": 1, "cap_bps": 2.0}]}, "strictly increasing")):
                with self.assertRaisesRegex(ValueError, msg):
                    load_dynamic_cap_table(spec(doc))
            with self.assertRaisesRegex(ValueError, "does not match"):
                load_dynamic_cap_table(spec(good, sha="0" * 64))

    def test_the_runtime_refuses_without_a_table_and_the_key_is_checked(self):
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        from crypto_stat_arb.ems.layer import ExecutionLayer, hedge_policy_fields
        hedge = {"tactic": "IOC_CAPPED", "cap": "dynamic", "max_slip_bps": 15.0}
        with self.assertRaisesRegex(ValueError, "cap dynamic is NOT DONE"):
            hedge_policy_fields(hedge, 2.0)
        with self.assertRaisesRegex(ValueError, "cap dynamic is NOT DONE"):
            ExecutionLayer(ExecutionConfig(hedge=hedge), instrument="X")
        with self.assertRaisesRegex(ValueError, "does not price the hedge from the fitted table"):            # a table given, but a runtime that does not price from it (the old loop)
            ExecutionLayer(ExecutionConfig(hedge={**hedge, "dynamic_table": {"path": "t.json", "sha256": "0" * 64}}), instrument="X")
        ExecutionLayer(ExecutionConfig(hedge={**hedge, "dynamic_table": {"path": "t.json", "sha256": "0" * 64}}), instrument="X", oms_prices_dynamic_cap=True)   # the session's OMS does
        with self.assertRaisesRegex(ExecutionConfigError, "read only with cap dynamic"):
            ExecutionConfig(hedge={"tactic": "IOC_CAPPED", "cap": "size_aware", "dynamic_table": {"path": "a", "sha256": "b"}})
        with self.assertRaisesRegex(ExecutionConfigError, "must be"):
            ExecutionConfig(hedge={**hedge, "dynamic_table": {"path": "a"}})
        self.assertNotEqual(ExecutionConfig(hedge=hedge).sha256(), ExecutionConfig(hedge={**hedge, "dynamic_table": {"path": "t.json", "sha256": "0" * 64}}).sha256())   # the table is part of the identity

    def test_the_oms_prices_a_hedge_from_the_table_and_records_it(self):
        from dataclasses import replace
        from decimal import Decimal as D
        from types import SimpleNamespace
        from crypto_stat_arb.hedge_lifecycle import HedgePolicy
        from crypto_stat_arb.models import Side
        from crypto_stat_arb.oms import OMS
        events, counters = [], {}
        fake = SimpleNamespace(hedge_policy=replace(HedgePolicy(), dynamic_cap_table=self.table(), max_slip_bps=15.0), realism_counters=counters,
                               instruments=SimpleNamespace(get=lambda v, i: SimpleNamespace(tick_size=D("0.01"))),
                               ledger=SimpleNamespace(record=lambda kind, ts, **kw: events.append((kind, kw))))
        spec = {"side": Side.SELL, "venue": "BINANCE", "instrument_id": "X", "limit_price": D("99.00")}
        plan, chain = SimpleNamespace(parent_id="p"), SimpleNamespace(chain_id="c")
        cap = OMS._dynamic_cap(fake, plan, chain, spec, D("100.00"), D("1"), 5, 1)
        self.assertEqual(cap, D("99.92"))                                                              # the 2-SOL row: 8 bps below the bid
        (kind, rec), = events
        self.assertEqual((kind, rec["table_sha256"], rec["row"]["cap_bps"], rec["beyond_table"]), ("HEDGE_CAP_DYNAMIC", "test-fixture", 8.0, False))
        OMS._dynamic_cap(fake, plan, chain, spec, D("100.00"), D("5"), 6, 1)
        self.assertEqual(counters, {"hedge_cap_dynamic_beyond_table": 1})
        self.assertEqual(OMS._dynamic_cap(fake, plan, chain, spec, D("100.00"), D("1"), 7, 1, record=False), D("99.92"))
        self.assertEqual(len(events), 2)                                                               # a dry run records nothing
        self.assertIsNone(HedgePolicy().dynamic_cap_table)                                             # every other cap rule: no table


class D1D2CandidateReservationsAndFallback(unittest.TestCase):
    """Phase 3 Part D, D1 and D2 (owner 23 Nov batch): FAKE VENUES only; no runtime reads these (dynamic_role and split stay refused)."""

    def book(self):
        from crypto_stat_arb.ems.risk import ReservationBook, RiskLimits
        return ReservationBook(), RiskLimits(venue_cap=2.0, net_ceiling=3.0)

    def test_candidate_reservations_are_all_or_none(self):
        rb, lim = self.book()
        why, verdicts = rb.reserve_candidates("h1", "sell", 1.0, ["BINANCE", "OKX"], lim, {})
        self.assertEqual(why, "")
        self.assertEqual(rb.candidates_of("h1"), ["BINANCE", "OKX"])
        rb2, _ = self.book()
        rb2.reserve("other", "OKX", "sell", 1.5)                                                       # OKX has 0.5 of headroom left
        why, verdicts = rb2.reserve_candidates("h1", "sell", 1.0, ["BINANCE", "OKX"], lim, {})
        self.assertEqual((why, verdicts["OKX"], verdicts["BINANCE"]), ("OKX:venue_cap:OKX", "venue_cap:OKX", ""))
        self.assertEqual(rb2.candidates_of("h1"), [])                                                  # nothing written: none, not some
        why, _ = rb.reserve_candidates("h1", "sell", 1.0, ["BINANCE"], lim, {})
        self.assertEqual(why, "BINANCE:already_reserved")
        why, verdicts = self.book()[0].reserve_candidates("h2", "sell", 1.0, ["BINANCE", "OKX"], lim, {}, margin_ok=lambda v, s, q: "margin_short" if v == "OKX" else "")
        self.assertEqual(why, "OKX:margin_short")

    def test_the_chosen_is_revalidated_and_the_unchosen_released(self):
        rb, lim = self.book()
        rb.reserve_candidates("h1", "sell", 1.0, ["BINANCE", "OKX"], lim, {})
        self.assertEqual(rb.revalidate_candidate("h1", "OKX", lim, {}), "")
        rb.reserve("late", "OKX", "sell", 1.5)                                                         # another order took OKX headroom in between
        self.assertEqual(rb.revalidate_candidate("h1", "OKX", lim, {}), "venue_cap:OKX")
        self.assertEqual(rb.candidates_of("h1"), ["BINANCE", "OKX"])                                   # revalidation writes nothing
        self.assertEqual(rb.keep_candidate("h1", "BINANCE"), 1.0)                                      # OKX's 1.0 freed
        self.assertEqual((rb.candidates_of("h1"), rb.held["h1"].venue), ([], "BINANCE"))
        rb.reserve_candidates("h3", "buy", 0.5, ["BINANCE", "OKX"], lim, {"BINANCE": -1.0})
        self.assertEqual(rb.release_candidates("h3"), 1.0)
        with self.assertRaisesRegex(ValueError, "holds no candidate"):
            rb.keep_candidate("h3", "OKX")

    def test_fallback_is_the_fixed_pair_only_when_it_is_healthy_now(self):
        from crypto_stat_arb.ems.venue_selector import RouteCost, VenueRoleState, rank_routes, route_fallback
        ok = dict(contract_permitted=True, feed_healthy=True, account_confirmed=True, margin_reserved=True, inventory_ok=True, lot_tick_notional_ok=True, position_mode_ok=True,
                  message_budget_ok=True, pair_owner_ok=True)
        def fixed_now(bad=None):
            bad = bad or {}
            states = [VenueRoleState(v, role, **{**ok, **bad.get((v, role), {})}) for v in ("BYBIT", "BINANCE", "OKX") for role in ("rest", "hedge")]
            costs = [RouteCost(r, h, {"maker_bps": 0.0, "hedge_taker_bps": 5.0}) for r in ("BYBIT", "BINANCE", "OKX") for h in ("BYBIT", "BINANCE", "OKX") if r != h]
            return rank_routes(states, costs, fixed=("BYBIT", "BINANCE"))["fixed_route"]
        okx = {"rest": "BYBIT", "hedge": "OKX"}
        self.assertEqual(route_fallback(okx, "", fixed_now())["reason"], "DYNAMIC_CHOICE")
        f = route_fallback(okx, "venue_cap:OKX", fixed_now())                                          # the dynamic choice failed its fill-time revalidation
        self.assertEqual((f["action"], f["rest"], f["hedge"], f["reason"], f["dynamic_failure"]), ("ROUTE", "BYBIT", "BINANCE", "FALLBACK_FIXED_HEALTHY", "venue_cap:OKX"))
        f = route_fallback(okx, "venue_cap:OKX", fixed_now({("BINANCE", "hedge"): {"feed_healthy": False}}))
        self.assertEqual((f["action"], f["block_new_entries"], f["fixed_reasons"]), ("NO_ROUTE", True, ["hedge:BINANCE:FEED_NOT_HEALTHY"]))
        f = route_fallback(None, "", fixed_now({("BYBIT", "rest"): {"account_confirmed": None}}))      # NOT_EVALUABLE never passes silently
        self.assertEqual((f["action"], f["dynamic_failure"]), ("NO_ROUTE", "NO_DYNAMIC_CHOICE"))
        self.assertEqual(route_fallback(None, "", None)["fixed_reasons"], ["NO_FIXED_ROUTE"])

    def test_every_hedge_order_is_a_capped_ioc_on_another_contract_or_venue(self):
        from crypto_stat_arb.ems.venue_selector import hedge_order_problems
        base = dict(rest_venue="BYBIT", rest_instrument="SOL-USDT-PERP", hedge_venue="BINANCE", hedge_instrument="SOL-USDT-PERP", order_type="LIMIT", time_in_force="IOC", limit_price=100)
        self.assertEqual(hedge_order_problems(**base), [])
        self.assertEqual(hedge_order_problems(**{**base, "hedge_venue": "BYBIT"}), ["HEDGE_SAME_CONTRACT_SAME_VENUE"])
        self.assertEqual(hedge_order_problems(**{**base, "hedge_venue": "BYBIT", "hedge_instrument": "SOL-USDT-SPOT"}), [])     # another contract on the same venue
        self.assertEqual(hedge_order_problems(**{**base, "time_in_force": "GTC"}), ["HEDGE_TIME_IN_FORCE_GTC"])
        self.assertEqual(hedge_order_problems(**{**base, "order_type": "MARKET", "limit_price": None}), ["HEDGE_NOT_CAPPED"])

class GapsBatch6_8Dec(unittest.TestCase):
    """8 Dec audit gaps, batch 6: Step 13c the hedge-path stage (operations.hedge_path_timing) and EMS #1 the venue health inputs (sor.route_health). The v1_5 test replay; synthetic answers."""

    def _run(self, out, ops=None, sor=None):
        import dataclasses
        from test_session_replay import RunRecordInterlockAndCompare as W, SLICES
        from new_backtest.profiles import apply_profile, load_profile
        cap = out.parent / "capture"
        if not cap.exists():
            W._record(cap)
        profile = dict(load_profile("perp_perp_maker_taker_v1_5"))
        if ops is not None:                                                                # the switches go in through the profile document, as a run sets them
            profile["operations"] = {**(profile.get("operations") or {}), **ops}
        if sor is not None:
            profile["sor"] = {**(profile.get("sor") or {}), **sor}
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_b6")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        cfg.execution = dataclasses.replace(cfg.execution, routing={"mode": "shadow"})
        replay = sr.SessionReplay(cfg, profile, recorded=True)
        result = replay.run_recorded(sr.iter_recorded_events(cap))
        sr.write_result(result, out)
        return replay, result

    def test_hedge_path_stage_is_recorded_only_when_on_and_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            off, r_off = self._run(Path(tmp) / "off")
            on, r_on = self._run(Path(tmp) / "on", ops={"hedge_path_timing": True})
            rep_off, rep_on = off.session.latency_report(), on.session.latency_report()
            self.assertNotIn("hedge_path", rep_off)
            self.assertIsNone(off.session.oms.stage_hook)
            chains = sum(1 for e in on.session.ledger.events if e["event_type"] == "HEDGE_CHAIN_OPENED")
            self.assertGreater(chains, 0)
            timed = on.session.stage_timer.report().get("hedge_fill_to_submit_ns", {}).get("count", 0)
            self.assertGreater(timed + rep_on["hedge_path"]["first_sends_at_a_later_event"], 0)
            self.assertLessEqual(timed + rep_on["hedge_path"]["first_sends_at_a_later_event"], chains)
            self.assertNotIn("hedge_fill_to_submit_ns", off.session.stage_timer.report())
            strip = lambda rows: [(e["event_type"], e.get("ts_ns")) for e in rows]
            self.assertEqual(strip(off.session.ledger.events), strip(on.session.ledger.events))     # record only: the same events at the same times

    def test_venue_health_counts_the_first_answer_with_its_delay(self):
        from collections import deque
        from types import SimpleNamespace
        from crypto_stat_arb.oms import OMS
        from crypto_stat_arb.oms import OrderState
        o = SimpleNamespace(venue_health={}, _health_seen=set(), _venue_health_window=3)
        mk = lambda oid, state, sent=1_000: SimpleNamespace(order_id=oid, venue="BYBIT", state=state, state_updates=[{"state": "SENT", "event_ts_ns": sent}])
        OMS._venue_health_observe(o, mk("a", OrderState.SENT), 2_000)                 # no answer yet: not counted
        OMS._venue_health_observe(o, mk("a", OrderState.ACKNOWLEDGED), 3_001_000)     # 3 ms
        OMS._venue_health_observe(o, mk("a", OrderState.FILLED), 9_000_000)           # not the first answer: not counted
        OMS._venue_health_observe(o, mk("b", OrderState.REJECTED), 5_001_000)        # 5 ms, rejected
        st = OMS.venue_health_stats(o, "BYBIT")
        self.assertEqual((st["answers"], st["ack_p50_ms"], st["reject_rate"]), (2, 3.0, 0.5))
        for i in range(3):
            OMS._venue_health_observe(o, mk(f"c{i}", OrderState.ACKNOWLEDGED), 1_000 + 1_000_000)
        self.assertEqual(OMS.venue_health_stats(o, "BYBIT"), {"answers": 3, "ack_p50_ms": 1.0, "reject_rate": 0.0})     # the window keeps the last 3
        self.assertEqual(OMS.venue_health_stats(o, "OKX"), {"answers": 0, "ack_p50_ms": None, "reject_rate": None})

    def test_route_health_refuses_a_slow_or_rejecting_venue_and_absent_is_as_before(self):
        from crypto_stat_arb.ems.venue_selector import eligible, route_inputs_record
        with tempfile.TemporaryDirectory() as tmp:
            off, _ = self._run(Path(tmp) / "off")
            s0 = off.session
            got0 = s0.route_inputs(role="rest", side="sell", qty=1.0, now_ns=s0.last_event_ts_ns)
            rec0 = route_inputs_record(got0)
            self.assertTrue(all("ack_delay_ok" not in r and "health_evaluated" not in r for r in rec0["states"]))     # absent: the record as before
            layer_recs = s0.intent_observer.layer.route_records                            # the layer's own route records (session_route_decisions.jsonl): as before too
            self.assertTrue(layer_recs)
            self.assertTrue(all(not {"ack_delay_ok", "reject_rate_ok", "health_evaluated"} & set(st) for r in layer_recs for st in r["inputs"]["states"]))
            on, _ = self._run(Path(tmp) / "on", sor={"route_health": {"ack_ms_max": 50, "reject_rate_max": 0.2, "min_answers": 4, "label": "test"}})
            s = on.session
            self.assertIsNotNone(s.oms.venue_health)
            s.oms.venue_health.clear()
            ask = lambda: {(x.venue, x.role): x for x in s.route_inputs(role="rest", side="sell", qty=1.0, now_ns=s.last_event_ts_ns)["states"]}
            st = ask()                                                                     # no answers yet: not judged, passes
            x = st[("BYBIT", "rest")]
            self.assertEqual((x.health_evaluated, x.ack_delay_ok, x.reject_rate_ok), (True, True, True))
            self.assertIn("not judged", dict(x.sources)["ack_delay_ok"])
            from collections import deque
            s.oms.venue_health["BYBIT"] = deque([(0, 80_000_000, False)] * 4)              # median 80 ms against 50
            s.oms.venue_health["BINANCE"] = deque([(0, 1_000_000, True)] * 1 + [(0, 1_000_000, False)] * 3)     # 25% rejected against 20%
            st = ask()
            self.assertIn("ACK_DELAY_HIGH", eligible(st[("BYBIT", "rest")], not_evaluable_passes=())[1])
            self.assertIn("REJECT_RATE_HIGH", eligible(st[("BINANCE", "hedge")], not_evaluable_passes=())[1])
            self.assertNotIn("ACK_DELAY_HIGH", eligible(st[("BINANCE", "hedge")], not_evaluable_passes=())[1])
            rec = route_inputs_record(s.route_inputs(role="rest", side="sell", qty=1.0, now_ns=s.last_event_ts_ns))
            self.assertTrue(all(r["health_evaluated"] for r in rec["states"]))
            self.assertTrue(all(st.get("health_evaluated") is True for r in s.intent_observer.layer.route_records for st in r["inputs"]["states"]))

    def test_route_health_settings_are_checked_at_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            for bad in ({"ack_ms_max": 0, "reject_rate_max": 0.1}, {"ack_ms_max": 10, "reject_rate_max": 1.5}, {"ack_ms_max": 10, "reject_rate_max": 0.1, "window": True},
                        {"ack_ms_max": 10, "reject_rate_max": 0.1, "other": 1}, "on"):
                with self.assertRaises(ValueError):
                    self._run(Path(tmp) / "bad", sor={"route_health": bad})

    def test_schema_and_registry_rows(self):
        from crypto_stat_arb.config_schema import SCHEMA
        from new_backtest.profiles import SWITCHES
        self.assertIn("route_health", SCHEMA["sor"])
        self.assertIn("hedge_path_timing", SCHEMA["operations"])
        keys = {sw.key for sw in SWITCHES}
        self.assertIn("sor.route_health", keys)
        self.assertIn("hedge_path_timing", next(sw.note for sw in SWITCHES if sw.key == "operations"))


class ConcurrencyC1(unittest.TestCase):
    """Concurrency order of 12 Dec, C1 (operations.hedge_contention_record): record only. The v1_5 test replay, the live feed's lag reading, and the stand-in venue of scripts/stress_feed.py."""

    def _harness(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        import stress_feed
        return stress_feed

    def test_on_records_every_hedge_and_request_and_changes_nothing(self):
        run = GapsBatch6_8Dec()._run
        with tempfile.TemporaryDirectory() as tmp:
            off, _ = run(Path(tmp) / "off")
            on, _ = run(Path(tmp) / "on", ops={"hedge_contention_record": True})
        self.assertIsNone(off.session.oms.contention_hook)
        self.assertIsNone(off.session.oms.router.request_hook)
        stages = on.session.stage_timer.report()
        hedges = sum(1 for e in on.session.ledger.events if e["event_type"] == "HEDGE_SUBMIT")
        self.assertGreater(hedges, 0)
        self.assertEqual(stages["hedge_cap_feed_lag_ns"]["count"], hedges)
        self.assertTrue(any(k.startswith("order_request_blocked_ns:") for k in stages))
        self.assertFalse(any(k.startswith(("order_request_blocked_ns", "hedge_cap_feed")) for k in off.session.stage_timer.report()))
        strip = lambda s: [(e["event_type"], e.get("ts_ns"), e.get("order_id"), e.get("quantity")) for e in s.session.ledger.events]
        self.assertEqual(strip(off), strip(on))

    def test_the_switch_is_checked_and_registered(self):
        from crypto_stat_arb.config_schema import SCHEMA
        from new_backtest.profiles import SWITCHES
        self.assertIn("hedge_contention_record", SCHEMA["operations"])
        self.assertIn("hedge_contention_record", next(sw.note for sw in SWITCHES if sw.key == "operations"))
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError):
            GapsBatch6_8Dec()._run(Path(tmp) / "bad", ops={"hedge_contention_record": "yes"})

    def test_feed_lag_is_the_wait_of_the_oldest_queued_frame(self):
        from collections import deque
        from types import SimpleNamespace
        from crypto_stat_arb.live_feed import LiveOrderBookService as L
        fake = SimpleNamespace(_loop_blocks=deque(), _arrival={"BINANCE": SimpleNamespace(queue=deque([("a", 0, 1_000), ("b", 0, 4_000)]))}, settings=SimpleNamespace(arrival_stamp=True), monotonic_ns=lambda: 9_000)
        self.assertEqual(L.book_feed_lag(fake, "BINANCE"), {"lag_ns": 8_000, "queued_frames": 2})
        fake._arrival["BINANCE"].queue.clear()
        self.assertEqual(L.book_feed_lag(fake, "BINANCE"), {"lag_ns": 0, "queued_frames": 0})
        self.assertEqual(L.book_feed_lag(fake, "BYBIT"), {"lag_ns": None, "queued_frames": None})       # no connection: unknown, never zero
        fake.settings.arrival_stamp = False
        self.assertEqual(L.book_feed_lag(fake, "BINANCE"), {"lag_ns": None, "queued_frames": None})

    def test_reply_delays_follow_each_exchanges_own_measured_quantiles(self):
        sf = self._harness()
        for venue, (p1, p50, p90, p99, top) in {"BINANCE": (3.5, 3.906, 4.776, 14.467, 16.146), "BYBIT": (5.058, 7.28, 9.109, 18.31, 30.973), "OKX": (13.317, 18.686, 28.375, 37.531, 242.29)}.items():
            for q, want in ((0.0, p1), (0.5, p50), (0.9, p90), (0.99, p99), (1.0, top)):
                self.assertAlmostEqual(sf.draw_reply_ms(venue, q), want)

    def _venue(self, sf, venue="BYBIT", share=0.0, mean=1000.0):
        import random
        import time
        log, plan = [], {"venue": "BYBIT", "in_flight_share": share, "resting_mean_s": mean}
        v = sf.stand_in_venue(venue, rng=random.Random(1), now_ns=time.time_ns, log=log, plan=plan, touch={"wall_minus_perf": time.time_ns() - time.perf_counter_ns(), "fees": {}, (venue, "ask"): "100.01", (venue, "bid"): "100.00"})
        return v, log

    def test_the_stand_in_is_driven_by_the_real_transports_round_trips(self):
        """A Bybit quote is two round trips (create, then read), an amend two, a cancel two; a filled Binance hedge two (order, then the fill's fee)."""
        from crypto_stat_arb.testnet import BinanceFuturesTestnetTransport, BybitV5LinearTestnetTransport
        sf = self._harness()
        key = memoryview(b"stand-in:stand-in")
        v, log = self._venue(sf)
        bybit = BybitV5LinearTestnetTransport(symbols={"X": "SOLUSDT"}, http=v.http)
        base = {"instrument_id": "X", "side": "BUY", "order_type": "LIMIT", "price": "100", "quantity": "1", "time_in_force": "GTC", "post_only": True}
        got = bybit({**base, "action": "SUBMIT", "order_id": "q1"}, key)
        self.assertEqual([e["event_type"] for e in got], ["ACKNOWLEDGED"])
        self.assertEqual([x["path"] for x in log], ["create", "realtime"])
        got = bybit({**base, "action": "REPLACE", "order_id": "q2", "target_order_id": "q1", "price": "99.9"}, key)
        self.assertEqual([e["event_type"] for e in got], ["REPLACED", "ACKNOWLEDGED"])
        got = bybit({"action": "CANCEL", "instrument_id": "X", "order_id": "c1", "target_order_id": "q2"}, key)
        self.assertEqual(got[-1]["event_type"], "CANCELLED")
        self.assertEqual([x["path"] for x in log], ["create", "realtime", "amend", "realtime", "cancel", "realtime"])
        self.assertGreater(min(x["end_ns"] - x["start_ns"] for x in log), 4_000_000)
        h, hlog = self._venue(sf, "BINANCE")
        binance = BinanceFuturesTestnetTransport(symbols={"X": "SOLUSDT"}, http=h.http)
        got = binance({"action": "SUBMIT", "instrument_id": "X", "order_id": "h1", "side": "SELL", "order_type": "LIMIT", "price": "99", "quantity": "1", "time_in_force": "IOC", "post_only": False}, key)
        self.assertEqual((got[-1]["event_type"], float(got[-1]["average_price"])), ("FILLED", 100.0))
        self.assertEqual([x["path"] for x in hlog], ["order", "userTrades"])

    def test_the_replay_fills_by_the_stand_ins_rule_with_the_harness_settings_and_not_without_them(self):
        """14 Dec (owner: both sides of C5 fill by the same rule): 120 quotes, each with a book, changes of its level and prints at, through and off its price, smaller and larger than the quote. After
        every print the simulator with v1_20's settings plus SAME_FILL_RULE says filled exactly when the stand-in does, in full; with v1_20's settings alone it does not."""
        import random
        from unittest import mock
        from new_backtest.profiles import apply_profile, load_profile
        from crypto_stat_arb.simulation.models import Side
        from test_fill_engine_queue import _book, _executor, _place
        sf = self._harness()
        doc = load_profile("perp_perp_maker_taker_v1_20")
        doc["maker"].update(unknown_queue_dist="floor", unknown_queue_floor=25.0)                                             # the fitted draw needs the run's fit file; not what is compared here
        own = apply_profile(doc, pair="SOLUSDT").maker
        for key, value in sf.SAME_FILL_RULE.items():
            doc["maker"][key.split(".", 1)[1]] = value
        same = apply_profile(doc, pair="SOLUSDT").maker
        self.assertTrue(same.share_trade_volume and same.dedupe_trade_depth)                     # the two mandatory controls stay on
        results = {}
        for name, cfg in (("v1_20", own), ("same", same)):
            rng, differ, fills = random.Random(5), 0, 0
            v, _ = self._venue(sf)
            v.plan.update(prints=[], next_print=0)
            with mock.patch("time.sleep"):
                for n in range(120):
                    buy, px, size = rng.random() < 0.5, 100.0, 0.2
                    level = rng.choice((0.0, 0.1, 3.0, 40.0))                                         # what is displayed at the quote's price: nothing, less than the quote, more
                    rows = [(px, level)] if level else [(px - 0.01 if buy else px + 0.01, 5.0)]
                    ex = _executor(cfg)
                    order = _place(ex, _book(bids=rows) if buy else _book(asks=rows), price=px, size=size, side=Side.BID if buy else Side.ASK)
                    order.arrival_ts = 0.0
                    v.http("POST", "https://x/v5/order/create", {}, json.dumps({"orderLinkId": f"q{n}", "side": "Buy" if buy else "Sell", "qty": "0.2", "price": "100.0", "orderType": "Limit", "timeInForce": "PostOnly"}), 1.0)
                    now = 10.0
                    for _ in range(6):
                        now += rng.choice((0.004, 0.03, 0.3))
                        at, sell, volume = px + rng.choice((-0.02, 0.0, 0.0, 0.02)), rng.random() < 0.7 if buy else rng.random() < 0.3, rng.choice((0.1, 0.2, 5.0))
                        if level and rng.random() < 0.6:                                              # the book often shows the trade first
                            level = round(level * rng.choice((0.0, 0.5)), 3)
                            ex.on_delta("bybit", "bid" if buy else "ask", px, level, now, 0.01, 0.0, event_ts=now)
                        elif at != px:
                            ex.on_delta("bybit", "bid" if sell else "ask", at, 50.0, now, 0.01, 0.0, event_ts=now)
                            ex.on_delta("bybit", "bid" if sell else "ask", at, 0.0, now, 0.01, 0.0, event_ts=now)
                        if cfg.opposite_cross_fills and rng.random() < 0.3:                           # the other side's best shows at the quote's price with no trade: only a print may fill
                            ex.on_opposite_cross("bybit", _book(bids=[(px, 1.0)], asks=[(px, 1.0)]), now, 0.0, event_ts=now)
                        now += rng.choice((0.002, 0.035))
                        ex.on_trade("bybit", at, volume, -1 if sell else 1, now, 0.0, event_ts=now)
                        v.plan["prints"].append((0, "Sell" if sell else "Buy", at))
                        v.http("GET", f"https://x/v5/order/realtime?orderLinkId=q{n}", {}, None, 1.0)
                        theirs = v.orders[f"q{n}"]["cum"]
                        differ += abs(theirs - order.filled_qty) > 1e-9
                        self.assertIn(theirs, (0.0, size))
                    fills += theirs > 0
                    v.orders[f"q{n}"]["status"] = "Cancelled" if not theirs else "Filled"
            results[name] = differ
            self.assertGreater(fills, 40)
            self.assertLess(fills, 120)
            ex = _executor(cfg)                                                                       # two quotes, the print goes through one and takes the level of the other, whose book change came first
            two = [_place(ex, _book(bids=[(100.0, 5.0), (99.98, 5.0)]), price=px, size=0.2, tick_size=0.01) for px in (100.0, 99.98)]
            for o in two:
                o.arrival_ts = 0.0
            ex.on_delta("bybit", "bid", 99.98, 3.0, 10.0, 0.01, 0.0, event_ts=10.0)
            ex.on_trade("bybit", 99.98, 2.0, -1, 10.002, 0.0, event_ts=10.002)
            results[name + ", two quotes"] = [o.filled_qty for o in two]
        self.assertEqual(results["same, two quotes"], [0.2, 0.2])
        self.assertEqual(results["same"], 0)
        self.assertGreater(results["v1_20"], 50)

    def test_without_the_kept_alive_connection_each_request_pays_for_a_new_one(self):
        import random
        import time
        from unittest import mock
        from crypto_stat_arb import testnet
        sf, loads, took = self._harness(), [], {}
        for new in (False, True):
            log = []
            v = sf.stand_in_venue("BYBIT", rng=random.Random(1), now_ns=time.time_ns, log=log, plan={"venue": "BYBIT", "in_flight_share": 0.0, "resting_mean_s": 1e3}, touch={"wall_minus_perf": 0, "fees": {}},
                                  new_connection=new)
            with mock.patch.object(testnet, "verified_ssl_context", lambda: loads.append(new)):
                for _ in range(5):
                    v.http("GET", "https://x/v5/order/realtime?orderLinkId=q", {}, None, 1.0)
            took[new] = sum(x["end_ns"] - x["start_ns"] for x in log) / 1e6
        self.assertEqual(loads, [True] * 5)                                          # the certificate store is loaded for each request, as testnet.urllib_http does
        self.assertGreater(took[True], took[False] + 5 * 2 * 5.058)                  # two more round trips each, none under the measured p1

    def test_the_own_lag_table_counts_what_each_limit_would_have_touched(self):
        from types import SimpleNamespace as N
        sf, ms = self._harness(), 1_000_000
        sock = N(prefix=1, times=[10 * ms, 20 * ms, 90 * ms])                         # due at 10, 20 and 90 ms; the first two wait until 40 ms
        ends = [(sock, 0), (sock, 40 * ms), (sock, 41 * ms), (sock, 90 * ms)]
        orders = {"a": {"tif": "PostOnly", "status": "Filled", "born": 5 * ms, "filled_at": 30 * ms}, "b": {"tif": "PostOnly", "status": "Cancelled", "born": 50 * ms, "t": 60 * ms}, "h": {"tif": "IOC"}}
        fills = [{"venue_fill_ns": 30 * ms, "arrival_ns": 33 * ms}, {"venue_fill_ns": 12 * ms, "arrival_ns": 15 * ms}, {"venue_fill_ns": 70 * ms, "arrival_ns": 73 * ms}]
        lags = [(8 * ms, 0, True), (25 * ms, 15 * ms, False), (32 * ms, 22 * ms, True), (55 * ms, 0, True)]
        health = N(policy=N(own_lag_ns=100 * ms), report=lambda: {"own_lag_episodes": 1, "feeds": {"x": {"own_lag_events": 2, "own_lag_max_ms": 30.0}}})
        paper = N(session=N(feed_health=health, _feed_health_cfg={"actions": {"own_lag": "none"}}, feed_health_counters={}))
        out = sf.own_lag_table(paper, orders, fills, lags, [(32 * ms, True), (40 * ms, False)], ends, 0, "BINANCE")
        row = out["by_own_lag_ms"]
        # at 30 ms the book is 20 ms behind, at 12 ms 2 ms, at 70 ms nothing waits; a withdrawal needs 3.64 ms to reach the exchange
        self.assertEqual([row[k]["fills_while_behind"] for k in (1, 2, 10, 20)], [2, 1, 1, 0])
        self.assertEqual([row[k]["of_those_a_withdrawal_could_have_been_in_time"] for k in (1, 10)], [1, 1])
        self.assertEqual([(row[k]["decision_steps_held"], row[k]["new_quotes_missed_that_passed_every_check"], row[k]["resting_quotes_withdrawn"]) for k in (10, 20, 50)], [(2, 1, 1), (1, 1, 0), (0, 0, 0)])
        self.assertEqual((out["resting_quotes"], out["new_quotes"], out["flag_of_this_run"]["fills_arrived_while_the_flag_was_up"]), (2, 3, 1))

    def test_the_handling_times_are_also_given_by_the_quotes_sent(self):
        """14 Dec (C5): every message is in exactly one stage, the stage of the quotes sent before it began, and the whole run's lists stay as they were."""
        ms, handled, requests = 1_000_000, [], []
        for i in range(10):                                                # each second: a quote (2 ms to the request, 5 on the wire, i+1 after it), then a book message of i+1 ms
            t = i * 1000 * ms
            handled += [("book", t, t + (2 + 5 + i + 1) * ms), ("book", t + 500 * ms, t + (500 + i + 1) * ms)]
            requests.append({"venue": "BYBIT", "action": "SUBMIT", "start_ns": t + 2 * ms, "end_ns": t + 7 * ms, "blocked_ns": 5 * ms})
            requests.append({"venue": "BINANCE", "action": "SUBMIT", "start_ns": t + 800 * ms, "end_ns": t + 805 * ms, "blocked_ns": 0})           # a hedge sent from elsewhere: not a quote
        out = self._harness().host_times(handled, [], requests)
        self.assertEqual([(s["quotes_from"], s["quotes_to"]) for s in out["stages"]], [(0, 2), (2, 4), (4, 6), (6, 8), (8, 10)])
        self.assertEqual([[row[1] for row in s["request_ms"]["quote"]] for s in out["stages"]], [[1.0, 2.0], [3.0, 4.0], [5.0, 6.0], [7.0, 8.0], [9.0, 10.0]])
        self.assertEqual([s["service_ms"]["book"]["n"] for s in out["stages"]], [1, 2, 2, 2, 3])
        self.assertEqual((out["service_ms"]["book"]["n"], len(out["request_ms"]["quote"])), (10, 10))
        self.assertEqual([row[0] for row in out["request_ms"]["quote"]], [2.0] * 10)

    def test_the_time_before_and_after_a_request_is_listed_by_the_sort_of_request_and_only_from_messages_that_sent_one(self):
        """14 Dec (the owner's D4): what a message's request costs is nearly the same whatever kind of message carries it, so the pairs are kept by request, unsorted (each pair is one message)."""
        ms, handled, requests = 1_000_000, [], []
        def message(kind, t, end, *rows):
            handled.append((kind, t * ms, end * ms))
            for venue, action, start, took, lane in rows:
                requests.append({"venue": venue, "action": action, "start_ns": start * ms, "end_ns": (start + took) * ms, "blocked_ns": took * ms, "lane": lane})
        message("book", 0, 20, ("BYBIT", "SUBMIT", 4, 10, "quote"))                                                              # a quote: 4 before, 6 after
        message("trade", 100, 130, ("BYBIT", "CANCEL", 103, 7, "reserved"))                                                      # 3, 20
        message("report", 200, 222, ("BINANCE", "SUBMIT", 208, 4, "reserved"))                                                   # a hedge: 8, 10
        message("timer", 300, 340, ("BYBIT", "QUERY", 301, 16, "reserved"), ("BINANCE", "SUBMIT", 326, 4, "reserved"))            # asked first: 9 from the answer to the hedge, 10 after it
        message("book", 400, 450, ("BYBIT", "REPLACE", 406, 5, "quote"), ("BYBIT", "SUBMIT", 430, 10, "quote"))                  # two: in no list
        message("book", 500, 520, ("BYBIT", "REPLACE", 506, 5, "quote"))                                                         # 6, 9
        message("report", 600, 630, ("BYBIT", "QUERY", 605, 8, "reserved"))                                                      # a question alone: a sort of its own
        message("reply_query", 700, 710, ("BYBIT", "QUERY", 706, 2, "reserved"))                                                  # made while an answer is handled: the answer's handling is not the question's
        message("report", 800, 830, ("BINANCE", "SUBMIT", 806, 4, "reserved"), ("BYBIT", "QUERY", 815, 8, "reserved"))            # the question after the hedge (hedge first): in no list
        out = self._harness().host_times(handled, [], requests)
        self.assertEqual(out["request_ms"], {"quote": [[4.0, 6.0]], "amend": [[6.0, 9.0]], "cancel": [[3.0, 20.0]], "hedge": [[8.0, 10.0]], "hedge_asked": [[9.0, 10.0]], "ask": [[5.0, 17.0]]})
        self.assertNotIn("report", out["service_ms"])
        self.assertEqual(out["messages_with_more_than_one_request"], 2)
        # through the gateway a request may leave while a later message is in hand: it belongs to the message that made it, and its wait is no handling time
        handled, requests = [("report", 0, 12 * ms), ("book", 13 * ms, 30 * ms), ("trade", 40 * ms, 41 * ms)], [
            {"venue": "BINANCE", "action": "SUBMIT", "start_ns": 20 * ms, "end_ns": 24 * ms, "blocked_ns": 0, "lane": "reserved", "queue_wait_ns": 13 * ms, "worker_start_wait_ns": 1 * ms}]
        out = self._harness().host_times(handled, [], requests)
        self.assertEqual((out["request_ms"], {k: v["mean"] for k, v in out["service_ms"].items()}), ({"hedge": [[6.0, 6.0]]}, {"book": 17.0, "trade": 1.0}))

    def test_a_long_memory_clean_up_is_a_row_of_its_own_and_no_longer_part_of_the_message_it_fell_in(self):
        """14 Dec (the owner's D4): its time is moved, not dropped: every list without it plus the pauses add up to what was measured. Its age counts from the first order request."""
        ms = 1_000_000
        ask = lambda action, venue, start, end, **k: {"venue": venue, "action": action, "start_ns": start * ms, "end_ns": end * ms, "blocked_ns": (end - start) * ms, **k}
        handled = [("book", 0, 12 * ms), ("trade", 100 * ms, 1101 * ms), ("report", 2000 * ms, 2540 * ms), ("report", 3000 * ms, 3700 * ms), ("book", 4000 * ms, 4450 * ms), ("book", 5000 * ms, 5020 * ms)]
        requests = [ask("SUBMIT", "BYBIT", 4, 9), ask("SUBMIT", "BINANCE", 2508, 2512), ask("SUBMIT", "BINANCE", 3007, 3011), ask("CANCEL", "BYBIT", 4003, 4413), ask("CANCEL", "BYBIT", 5001, 5011)]
        pauses = [(50 * ms, 10 * ms), (100 * ms + 1000, 1000 * ms), (2001 * ms, 500 * ms), (3100 * ms, 600 * ms), (4004 * ms, 400 * ms)]        # between messages; in a trade; before a hedge; after one; in a request
        out = self._harness().host_times(handled, [], requests, pauses)
        self.assertEqual(out["pauses"], [[0.046, 10.0], [0.096, 1000.0], [1.997, 500.0], [3.096, 600.0], [4.0, 400.0]])
        self.assertEqual(out["service_ms"]["trade"]["mean"], 1.0)
        self.assertEqual(out["request_ms"], {"quote": [[4.0, 3.0]], "hedge": [[8.0, 28.0], [7.0, 89.0]], "cancel": [[3.0, 37.0], [1.0, 9.0]]})
        self.assertEqual((out["reply_ms"]["BYBIT"]["CANCEL"]["quantiles"], out["reply_ms"]["BINANCE"]["SUBMIT"]["quantiles"]), ([10.0, 10.0], [4.0, 4.0]))
        whole = self._harness().host_times(handled, [], requests)
        self.assertEqual((whole["pauses"], whole["service_ms"]["trade"]["mean"], whole["request_ms"]["hedge"]), ([], 1001.0, [[508.0, 28.0], [7.0, 689.0]]))

    def test_a_question_that_finds_a_fill_has_its_own_times(self):
        """14 Dec (the owner's D4): it also reads the venue's trade list (two round trips against one). A trade list read for another request, or on the other venue, does not count."""
        ms = 1_000_000
        ask = lambda t, took, venue="BYBIT": {"venue": venue, "action": "QUERY", "start_ns": t * ms, "end_ns": (t + took) * ms, "blocked_ns": took * ms}
        read = lambda t, path, venue="BYBIT": {"venue": venue, "method": "GET", "path": path, "start_ns": t * ms}
        requests = [ask(0, 8), ask(100, 16), ask(200, 9), ask(300, 17), ask(400, 5, "BINANCE"), ask(500, 15, "BINANCE")]
        log = [read(0, "realtime"), read(100, "realtime"), read(108, "list"), read(200, "realtime"), read(205, "list", "BINANCE"), read(250, "list"), read(300, "realtime"), read(309, "list"), read(400, "openOrders"), read(500, "openOrders"), read(507, "userTrades", "BINANCE")]
        out = self._harness().host_times([("book", 0, ms), ("book", 2 * ms, 3 * ms)], log, requests)["reply_ms"]
        self.assertEqual({k: v["quantiles"] for k, v in out["BYBIT"].items()}, {"QUERY": [8.0, 9.0], "QUERY_FILL": [16.0, 17.0]})
        self.assertEqual({k: v["n"] for k, v in out["BINANCE"].items()}, {"QUERY": 1, "QUERY_FILL": 1})

    def test_an_answer_is_timed_by_what_was_asked(self):
        """14 Dec (C5): booking a hedge's answer takes far longer than noting a quote's, so they are separate lists; a row is named after the last answer that came before it."""
        ms, handled, requests = 1_000_000, [], []
        for i, (action, lane) in enumerate([("SUBMIT", "quote"), ("SUBMIT", "reserved"), ("REPLACE", "quote"), ("CANCEL", "reserved"), ("QUERY", "reserved")] * 2):
            t = i * 100 * ms
            requests.append({"venue": "BYBIT", "action": action, "lane": lane, "start_ns": t, "end_ns": t + 5 * ms, "blocked_ns": 0, "reply_to_loop_ns": 2 * ms})
            handled.append(("reply", t + 7 * ms + 1000, t + 7 * ms + 1000 + (i % 5 + 1) * ms))
        out = self._harness().host_times(handled, [], requests)["service_ms"]
        self.assertEqual({k: (v["n"], v["mean"]) for k, v in out.items()}, {"reply_quote": (2, 1.0), "reply_hedge": (2, 2.0), "reply_amend": (2, 3.0), "reply_cancel": (2, 4.0), "reply_query": (2, 5.0), "reply_turn": (10, 0.0)})
        handled, requests = [("book", 0, 10 * ms), ("trade", 10 * ms, 13 * ms), ("book", 13 * ms, 17 * ms), ("reply", 18 * ms, 20 * ms), ("trade", 20 * ms, 21 * ms)], requests[:1]
        requests[0] = {**requests[0], "end_ns": 5 * ms, "reply_to_loop_ns": 13 * ms}                       # back while the first book was in hand: the trade and the second book went before it
        self.assertEqual(self._harness().host_times(handled, [], requests)["service_ms"]["reply_turn"]["mean"], 7.0)
        requests[0] = {**requests[0], "end_ns": 25 * ms, "reply_to_loop_ns": 7 * ms}                        # back while nothing was in hand: it waited for nobody's turn
        idle = handled[:3] + [("book", 26 * ms, 31 * ms), ("reply", 33 * ms, 34 * ms)]
        self.assertEqual(self._harness().host_times(idle, [], requests)["service_ms"]["reply_turn"]["mean"], 0.0)

    def test_the_bursts_pass_checks_fail_on_a_wrong_book_a_doubled_hedge_and_a_lost_report(self):
        """Owner 12 Dec (concurrency additions, 3): the checks of scripts/stress_feed.py burst_checks; a check that cannot fail proves nothing."""
        from types import SimpleNamespace as N
        sf = self._harness()
        snap = json.dumps({"type": "snapshot", "data": {"b": [["100", "1"], ["99", "2"]], "a": [["101", "1"]]}})
        d1, d2 = (json.dumps({"type": "delta", "data": {"b": b, "a": []}}) for b in ([["99", "0"]], [["98", "5"]]))
        frames, empty = [snap, d1, json.dumps({"op": "pong"}), d2], {"b": {}, "a": {}}
        right = (((100.0, 1.0), (98.0, 5.0)), ((101.0, 1.0),))

        def run(seen=right, hedges=(("h1", 0.2),), ours=0.2, checkpoints=None, extra=()):
            child = lambda oid, venue, role, q: N(order_id=oid, venue=venue, order_role=role, filled_quantity=q)
            plan = N(parent_id="p", children=[child("q1", "BYBIT", "PRIMARY", ours)] + [child(i, "BINANCE", "HEDGE", q) for i, q in hedges])
            paper = N(session=N(oms=N(plans={"p": plan}), ledger=N(events=[])))
            venues = {"BYBIT": N(orders={"q1": {"id": "q1", "cum": 0.2}, **{i: {"id": i, "cum": 0.1} for i in extra}}), "BINANCE": N(orders={i: {"id": i, "cum": q} for i, q in hedges})}
            return sf.burst_checks(paper, venues, [("BYBIT", 4, frames, empty, seen)] if checkpoints is None else checkpoints, {})
        self.assertTrue(run()["pass"], run())
        skipped = run(seen=(((100.0, 1.0), (99.0, 2.0), (98.0, 5.0)), ((101.0, 1.0),)))                 # the platform skipped one update
        self.assertEqual((skipped["pass"], skipped["books"]["different_n"]), (False, 1))
        doubled = run(hedges=(("h1", 0.2), ("h2", 0.2)))
        self.assertEqual((doubled["pass"], doubled["hedges"]["hedged_too_much"]), (False, 1))
        missing = run(hedges=())
        self.assertEqual((missing["pass"], missing["hedges"]["hedged_too_little"]), (False, 1))
        lost = run(ours=0.0)                                                                          # the exchange filled the quote, the platform never heard
        self.assertEqual((lost["pass"], lost["order_reports"]["different"]), (False, 1))
        self.assertFalse(run(extra=("ghost",))["pass"])                                               # an order at the exchange that the platform does not know
        self.assertFalse(run(checkpoints=[])["pass"])                                                 # nothing compared is not a pass

    def _recorded_books(self):
        """Ten minutes of made-up frames, one a second on each venue, with a level that comes and goes and a control frame: enough to fold."""
        rows = {"BINANCE": [], "BYBIT": []}
        for i in range(1, 601):
            side = {"b": [[str(100 - i % 7), str(i % 5)]], "a": [[str(101 + i % 7), str(i % 3)]], "u": i}
            rows["BINANCE"].append((i * 1_000_000_000, json.dumps({"U": i, **side})))
            rows["BYBIT"].append((i * 1_000_000_000, json.dumps({"op": "pong"} if i % 50 == 0 else {"type": "delta", "data": side})))
        start = {"b": {"90": "1"}, "a": {"110": "1"}, "u": 0}
        return {"books": {"BINANCE": {**start, "last": "before"}, "BYBIT": dict(start)}, "streams": {(v, "book"): r for v, r in rows.items()}}

    def test_a_rebuilt_book_is_the_same_from_a_prepared_mark_and_reads_at_most_a_minute(self):
        """F15 (owner 31 Dec): a reconnection of the stress test folded the recording from its beginning, on the session's own loop."""
        import copy
        import unittest.mock as mock
        sf, window, second = self._harness(), self._recorded_books(), 1_000_000_000
        untouched = copy.deepcopy(window)
        for venue in ("BINANCE", "BYBIT"):
            marks = sf.book_marks(window, venue)
            self.assertEqual(len(marks), 11)                                    # 0 to 10 minutes
            for at in (0, 1, second, 59 * second, 60 * second, 60 * second + 1, 121 * second, 333 * second + 5, 599 * second, 600 * second, 9_999 * second):
                self.assertEqual(sf.book_at(window, venue, at, marks), sf.book_at(window, venue, at), (venue, at))
            book, first = sf.book_at(window, venue, 333 * second, marks)
            self.assertEqual((first, book["u"]), (333, 333))                    # the next frame to hand over is the first one after that time
            self.assertEqual(sf.book_at(window, venue, 9_999 * second, marks)[1], 600)          # at the end nothing is handed over twice
            with mock.patch.object(sf.json, "loads", side_effect=json.loads) as reads:
                sf.book_at(window, venue, 599 * second, marks)
            self.assertLessEqual(reads.call_count, 60)
            book["b"]["1"] = "1"                                                # a caller's book is its own: the mark is not changed
            self.assertEqual(sf.book_at(window, venue, 333 * second, marks), sf.book_at(window, venue, 333 * second))
        self.assertEqual(window, untouched)

    def test_an_old_connection_keeps_only_what_it_handed_over_and_the_checks_read_the_same(self):
        """F15: every old connection kept the rest of its stream until the end of the run."""
        import asyncio
        sf, ms = self._harness(), 1_000_000
        texts, times = [f"f{i}" for i in range(6)], [i * ms for i in range(1, 7)]
        sock = sf.PacedSocket(["snapshot"] + texts, 0.0, [0], [], prefix=1, times=list(times))

        async def take(n):
            return [await sock.recv() for _ in range(n)]
        self.assertEqual(asyncio.run(take(4)), ["snapshot", "f0", "f1", "f2"])
        sock.let_go()
        self.assertEqual((sock.frames, sock.times, sock.i), (["snapshot", "f0", "f1", "f2"], times[:3], 4))
        fresh = sf.PacedSocket(["snapshot"] + texts, 0.0, [0], [], prefix=1, times=list(times))
        fresh.let_go()                                                          # replaced before it handed anything over
        self.assertEqual((fresh.frames, fresh.times), ([], []))

    def test_prints_mode_fills_a_quote_only_when_a_recorded_print_goes_through_it(self):
        import time
        from crypto_stat_arb.testnet import BybitV5LinearTestnetTransport
        sf = self._harness()
        v, _ = self._venue(sf)
        plan = v.plan
        now = time.perf_counter_ns()
        plan.update(next_print=0, prints=[(now - 1, "Sell", 99.0), (now + 60_000_000, "Buy", 99.0), (now + 61_000_000, "Sell", 100.1), (now + 62_000_000, "Sell", 100.0), (now + 63_000_000, "Sell", 99.0)])
        bybit = BybitV5LinearTestnetTransport(symbols={"X": "SOLUSDT"}, http=v.http)
        base = {"instrument_id": "X", "side": "BUY", "order_type": "LIMIT", "price": "100", "quantity": "1", "time_in_force": "GTC", "post_only": True}
        bybit({**base, "action": "SUBMIT", "order_id": "q1"}, memoryview(b"stand-in:stand-in"))
        self.assertEqual(v.fills, [])                                       # the print before the quote does not fill it
        time.sleep(0.08)
        bybit({**base, "action": "QUERY", "order_id": "q1"}, memoryview(b"stand-in:stand-in"))
        self.assertEqual([(f["venue_fill_ns"] - now, f["qty"], f["kind"]) for f in v.fills], [(62_000_000, 1.0, "print")])          # the first seller at or under 100, once

    def test_a_fill_planned_for_a_request_in_flight_arrives_while_it_is(self):
        from crypto_stat_arb.testnet import BybitV5LinearTestnetTransport
        sf = self._harness()
        v, log = self._venue(sf, share=1.0)
        bybit = BybitV5LinearTestnetTransport(symbols={"X": "SOLUSDT"}, http=v.http)
        base = {"instrument_id": "X", "side": "BUY", "order_type": "LIMIT", "price": "100", "quantity": "1", "time_in_force": "GTC", "post_only": True}
        key = memoryview(b"stand-in:stand-in")
        bybit({**base, "action": "SUBMIT", "order_id": "q1"}, key)
        self.assertEqual(v.fills, [])
        bybit({**base, "action": "REPLACE", "order_id": "q2", "target_order_id": "q1", "price": "99.9"}, key)
        import time
        time.sleep(0.05)
        bybit({**base, "action": "QUERY", "order_id": "q1"}, key)                       # any later call brings the stand-in's clock forward
        self.assertEqual([f["kind"] for f in v.fills], ["in_flight"])
        amend = log[2]
        self.assertGreaterEqual(v.fills[0]["arrival_ns"], amend["start_ns"] - 1)
        self.assertLess(v.fills[0]["arrival_ns"], amend["start_ns"] + 60_000_000)


class ConcurrencyC2(unittest.TestCase):
    """Concurrency order of 12 Dec, C2: the lag reading after a loop block. The rule itself is feed_health.actions.own_lag: tests/test_feed_health.py, OwnLagOnTheHedgeVenue."""

    def test_after_a_loop_block_the_lag_counts_from_its_start_until_the_readers_have_caught_up(self):
        import asyncio
        import time
        from types import SimpleNamespace as N
        from crypto_stat_arb import live_feed as lf

        async def go():
            box = lf._ArrivalBox()
            fake = N(_arrival={"BINANCE": box}, _loop_blocks=lf.deque(), settings=N(arrival_stamp=True), monotonic_ns=time.monotonic_ns, LOOP_TURNS_TO_CATCH_UP=lf.LiveOrderBookService.LOOP_TURNS_TO_CATCH_UP)
            lag = lambda: lf.LiveOrderBookService.book_feed_lag(fake, "BINANCE")["lag_ns"]
            self.assertEqual(lag(), 0)
            time.sleep(0.02)
            lf.LiveOrderBookService.note_loop_block(fake, 20_000_000)
            self.assertGreaterEqual(lag(), 20_000_000)                       # the queue is empty, but nothing has been read since the block began
            for _ in range(6):
                await asyncio.sleep(0)
            self.assertEqual((lag(), len(fake._loop_blocks)), (0, 0))
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()


class D3DynamicRoleWired(unittest.TestCase):
    """Phase 3 D1 + D2 + D3 wired (owner 25 Nov "GO"): a TradingSession with execution.routing.mode dynamic_role (and the maker model's label), the layer in ENFORCE, FILL_TRIGGERED, the fixed pair
    Bybit rests / Binance hedges. Fake venues only. The strategy names the maker venue it priced; the session checks that route, reserves on both venues, falls back only to a healthy fixed pair."""

    LABEL = "ASSUMED_SPOT_FIT_NOT_PERP_CALIBRATED"

    def build(self, *, maker_script=("ack",), hedge_script=(), limits=None):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from decimal import Decimal as D
        from crypto_stat_arb.ems.config import ExecutionConfig
        from crypto_stat_arb.execution import DispatchPolicy
        from test_fill_triggered import Venue
        from test_session_breaker import A, B, CFG, INSTR, S, session, snapshot
        self.A, self.B, self.INSTR, self.S, self.D = A, B, INSTR, S, D
        self.venues = {A: Venue(A, list(maker_script), price="60000.0"), B: Venue(B, list(hedge_script), price="60060.1")}
        cfg = ExecutionConfig(routing={"mode": "dynamic_role", "maker_model_label": self.LABEL}, risk_reservation="enforce")
        s = session(None, adapters=self.venues, dispatch_policy=DispatchPolicy.FILL_TRIGGERED, maker_venues=(B,), intent_journal=True, execution_config=cfg, layer_risk_mode="enforce",
                    **({"gate_limits": limits} if limits is not None else {}))
        for v, (bid, ask) in {A: ("59999.9", "60000.0"), B: ("60060.0", "60060.1")}.items():
            s.books[(v, INSTR)].apply(snapshot(v, 2 * S, bid, ask, seq=2))
        s.oms._books.update(s.books)
        self.s = s
        return s

    def opp(self, maker):
        from dataclasses import replace
        from test_session_breaker import opp
        o = replace(opp("0.01"), buy_price=self.D("60000.0"), sell_price=self.D("60060.1"), observed_ts_ns=2 * self.S,
                    source_event_ids=tuple(self.s.books[(v, self.INSTR)].last_event_id or "" for v in (self.A, self.B)))
        fp = self.s.oms.eligibility_policy.evaluate(self.s.books, 2 * self.S).fingerprint if self.s.oms.eligibility_policy is not None else ""
        o = replace(o, eligibility_fingerprint=fp)

        class Strat:
            strategy_id = "s-1"

            def maker_venue_of(self, opportunity_id):
                return maker
        return Strat(), o

    def decisions(self):
        return [e for e in self.s.ledger.events if e["event_type"] == "DYNAMIC_ROUTE_DECISION"]

    def test_config_refuses_dynamic_role_without_the_label_and_a_replay_refuses_it(self):
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        with self.assertRaisesRegex(ExecutionConfigError, "MAKER_MODEL_NOT_PERP_CALIBRATED"):
            ExecutionConfig(routing={"mode": "dynamic_role", "maker_model_label": "FITTED"})
        with self.assertRaisesRegex(ExecutionConfigError, "only with mode dynamic_role"):
            ExecutionConfig(routing={"mode": "shadow", "maker_model_label": self.LABEL})
        cfg = type("C", (), {"runtime": "session", "execution": ExecutionConfig(routing={"mode": "dynamic_role", "maker_model_label": self.LABEL})})()
        with self.assertRaisesRegex(ValueError, "refused in a replay"):
            sr.SessionReplay(cfg, {})

    def test_binance_as_maker_routes_reserves_on_both_venues_keeps_the_chosen_at_the_fill_and_hedges_on_bybit(self):
        s = self.build(hedge_script=[("fill", None)])
        strat, o = self.opp(self.A)                                   # the strategy priced Binance (the buy venue) as the resting venue: a bid on Binance, the hedge sells on Bybit
        plan = s._dispatch(strat, o, 2 * self.S, 2 * self.S)
        (d,) = self.decisions()
        self.assertEqual((d["action"], d["reason"], d["chosen_rest"], d["chosen_hedge"], d["maker_model"]), ("ROUTE", "DYNAMIC_CHOICE", self.A, self.B, self.LABEL))
        (maker,) = plan.children
        self.assertEqual((maker.venue, maker.side.value, maker.post_only), (self.A, "BUY", True))
        layer = s.intent_observer.layer
        it = s.intent_observer._by_order[maker.order_id]
        self.assertEqual(layer.reservations.candidates_of(it.intent_id), sorted([self.A, self.B]))         # D1: both venues hold the candidate reservation while the quote rests
        self.assertEqual(layer.counts["candidate_reservations_made"], 1)
        from crypto_stat_arb.execution import CanonicalOrderUpdate, ExecutionEventType, OrderUpdateSource
        s.oms.ingest_order_update(CanonicalOrderUpdate(update_id="f1", source=OrderUpdateSource.PRIVATE_STREAM, parent_order_id=plan.parent_id, order_id=maker.order_id, venue=self.A,
                                                       instrument_id=self.INSTR, state=ExecutionEventType.FILLED, event_ts_ns=3 * self.S, observed_ts_ns=3 * self.S,
                                                       cumulative_filled_quantity=self.D("0.01"), average_price=self.D("60000.0")))
        self.assertEqual(layer.reservations.candidates_of(it.intent_id), [])                              # the first fill decided: Bybit's candidate released, Binance's kept (re-keyed)
        self.assertEqual(layer.counts["candidate_revalidation_passed"], 1)
        self.assertGreater(layer.counts["candidate_qty_released"], 0)
        hedges = [c for c in plan.children if c.order_role == "HEDGE"]
        self.assertEqual([(h.venue, h.side.value, h.time_in_force) for h in hedges], [(self.B, "SELL", "IOC")])
        self.assertEqual(layer.counts["hedge_order_refused"], 0)                                          # D2: the hedge passed its per-order checks

    def test_an_unfilled_quote_releases_every_candidate(self):
        s = self.build()
        strat, o = self.opp(self.A)
        plan = s._dispatch(strat, o, 2 * self.S, 2 * self.S)
        layer = s.intent_observer.layer
        it = s.intent_observer._by_order[plan.children[0].order_id]
        layer.settle(it, 5.0, "quote ended unfilled")
        self.assertEqual((layer.reservations.candidates_of(it.intent_id), layer.counts["candidate_releases_unfilled"]), ([], 1))

    def test_fallback_only_to_a_healthy_fixed_pair_and_never_at_a_price_priced_for_the_other_direction(self):
        from crypto_stat_arb.orderbook import BookState
        s = self.build()
        strat, o = self.opp(self.A)
        s.books[(self.A, self.INSTR)].state = BookState.STALE                           # the chosen route (Binance rests) is not eligible now; the fixed pair needs Binance as the HEDGE venue: also stale
        self.assertIsNone(s._dispatch(strat, o, 2 * self.S, 2 * self.S))
        (d,) = self.decisions()
        self.assertEqual((d["action"], d["reason"]), ("NO_ROUTE", "FIXED_NOT_HEALTHY"))
        self.assertEqual(len(s.oms.plans), 0)

    def test_a_chosen_route_not_eligible_with_the_fixed_pair_healthy_is_skipped_not_traded_at_the_wrong_price(self):
        s = self.build()
        strat, o = self.opp(self.A)
        s.oms.router.quote_has_room = lambda venue, instrument, now: venue != self.A     # only Binance's quote budget is used up: the chosen route fails, the fixed pair (Bybit rests) is eligible
        self.assertIsNone(s._dispatch(strat, o, 2 * self.S, 2 * self.S))
        (d,) = self.decisions()
        self.assertEqual((d["action"], d["reason"]), ("SKIP", "FALLBACK_FIXED_HEALTHY_BUT_SIGNAL_PRICED_FOR_THE_OTHER_DIRECTION"))
        self.assertIn("MESSAGE_BUDGET_EXHAUSTED", d["failure"])

    def test_every_reachable_decision_kind_is_reproduced_from_its_own_record(self):
        """EMS 4 Dec step 10: each DYNAMIC_ROUTE_DECISION carries the inputs of the decision (the B1/B2 inputs of the chosen route, and of the fixed pair when it was consulted); the same pure function
        rebuilt from the record alone gives the same action, reason and route. ROUTE / FALLBACK_FIXED_HEALTHY is not a final kind: a healthy fixed pair other than the chosen route becomes the SKIP."""
        import copy
        from crypto_stat_arb.ems.venue_selector import reproduce_dynamic_route
        from crypto_stat_arb.orderbook import BookState
        kinds = {}
        for name in ("choice", "fixed_not_healthy", "skip", "no_maker"):
            s = self.build()
            strat, o = self.opp(None if name == "no_maker" else self.A)
            if name == "fixed_not_healthy":
                s.books[(self.A, self.INSTR)].state = BookState.STALE
            if name == "skip":
                s.oms.router.quote_has_room = lambda venue, instrument, now: venue != self.A
            s._dispatch(strat, o, 2 * self.S, 2 * self.S)
            (d,) = self.decisions()
            kinds[(d["action"], d["reason"])] = d
            again = reproduce_dynamic_route(copy.deepcopy(d))
            routed = again["action"] == "ROUTE"
            self.assertEqual((again["action"], again["reason"], again.get("rest") if routed else None, again.get("hedge") if routed else None),
                             (d["action"], d["reason"], d.get("chosen_rest") if d["action"] == "ROUTE" else None, d.get("chosen_hedge") if d["action"] == "ROUTE" else None), name)
        self.assertEqual(set(kinds), {("ROUTE", "DYNAMIC_CHOICE"), ("NO_ROUTE", "FIXED_NOT_HEALTHY"), ("SKIP", "FALLBACK_FIXED_HEALTHY_BUT_SIGNAL_PRICED_FOR_THE_OTHER_DIRECTION"),
                                     ("NO_ROUTE", "the strategy names no maker venue of this opportunity")})
        tampered = copy.deepcopy(kinds[("SKIP", "FALLBACK_FIXED_HEALTHY_BUT_SIGNAL_PRICED_FOR_THE_OTHER_DIRECTION")])      # the record is what decides: an input changed in it changes the result
        for st in tampered["inputs"]["fixed_inputs"]["states"]:
            if st["venue"] == self.B and st["role"] == "rest":
                st["feed_healthy"] = False                                                  # the fixed pair (Bybit rests) no longer healthy in the record
        self.assertEqual(reproduce_dynamic_route(tampered)["reason"], "FIXED_NOT_HEALTHY")
        choice = kinds[("ROUTE", "DYNAMIC_CHOICE")]
        self.assertIsNone(choice["inputs"]["fixed_inputs"])                                 # the fixed pair is read only when the chosen route failed
        with self.assertRaisesRegex(ValueError, "carries no dynamic_route_inputs"):
            reproduce_dynamic_route({k: v for k, v in choice.items() if k != "inputs"})

    def test_a_candidate_that_does_not_fit_refuses_the_package_all_or_none(self):
        from crypto_stat_arb.ems.risk_gate import GateLimits
        s = self.build()
        s.ledger.positions[(self.B, self.INSTR)] = self.D("-0.045")                        # Bybit near the LAYER's venue cap (0.05) on the SELL side: a resting ask there (the other candidate) would not fit;
        s.intent_observer.layer.set_risk(lambda: __import__("crypto_stat_arb.ems.risk", fromlist=["RiskLimits"]).RiskLimits(venue_cap=0.05, net_ceiling=1.0), s._base_by_venue)   # the OMS's own 0.10 is not reached
        strat, o = self.opp(self.A)
        plan = s._dispatch(strat, o, 2 * self.S, 2 * self.S)
        self.assertTrue(plan is None or plan.state.value in ("REJECTED", "CLOSED"))
        self.assertEqual(s.intent_observer.layer.counts["candidate_reservation_refusals"], 1)
        self.assertEqual(s.intent_observer.layer.reservations.held, {})                  # nothing written

    def test_a_hedge_on_the_resting_venue_is_refused_by_the_per_order_check(self):
        s = self.build()
        strat, o = self.opp(self.A)
        plan = s._dispatch(strat, o, 2 * self.S, 2 * self.S)
        from dataclasses import replace as dreplace
        bad = dreplace(plan.children[0], order_id="h-same", order_role="HEDGE", post_only=False, time_in_force="IOC")       # a hedge built on the resting venue itself
        self.assertTrue(s.intent_observer.route_venue(plan, bad, False, 3.0).startswith("REFUSED:HEDGE_SAME_CONTRACT_SAME_VENUE"))


class C1FitProcedure(unittest.TestCase):
    """Phase 3 C1 (owner 25 Nov): the fitting procedure. Nearest-rank quantile per size, nothing invented, and a table not fitted from production send-to-fill timings is refused by the loader."""

    def test_nearest_rank_quantile_per_size_and_the_loader_refuses_a_non_fitted_status(self):
        from crypto_stat_arb.ems.layer import dynamic_cap_table_from_doc, fit_dynamic_cap_table
        doc = fit_dynamic_cap_table({"1": [0.0, 0.0, 1.4, 2.8], "5": [0.0, 1.4, 1.4, 4.2]}, 0.75, status="FITTED_FROM_PRODUCTION_HOST_MARKET_DATA_AND_TESTNET_TIMINGS", source="s", delay_basis="d")
        self.assertEqual([(r["size_max_base"], r["cap_bps"], r["samples"]) for r in doc["rows"]], [("1", 1.4, 4), ("5", 1.4, 4)])
        with self.assertRaisesRegex(ValueError, "status must be 'FITTED'"):
            dynamic_cap_table_from_doc(doc, "h")
        fitted = dynamic_cap_table_from_doc({**doc, "status": "FITTED"}, "h")              # the same rows under FITTED load (the mechanism); only production send-to-fill may be labelled so
        self.assertEqual(fitted.row_for(__import__("decimal").Decimal("0.5"))[2], 1.4)

    def test_no_samples_is_refused_never_filled_in(self):
        from crypto_stat_arb.ems.layer import fit_dynamic_cap_table
        with self.assertRaisesRegex(ValueError, "no value is invented"):
            fit_dynamic_cap_table({"1": []}, 0.99, status="x", source="s", delay_basis="d")
        with self.assertRaises(ValueError):
            fit_dynamic_cap_table({"1": [1.0]}, 1.0, status="x", source="s", delay_basis="d")

    def test_step5b_the_arrival_cost_table_is_a_second_output_with_three_quantiles_and_insufficient_cells(self):
        """Build instructions of 7 Dec, Step 5b. Nearest rank k = ceil(q n) - 1. Ten samples 0.0 .. 4.5 in steps of 0.5: p50 = x[4] = 2.0, p75 = x[7] = 3.5, p95 = x[9] = 4.5.
        Five signed samples -1.0, 0.0, 0.2, 0.4, 3.0: p50 = x[2] = 0.2, p75 = x[3] = 0.4, p95 = x[4] = 3.0 (a favourable move keeps its sign). Two samples under a minimum of 5: no numbers."""
        from crypto_stat_arb.ems.layer import fit_dynamic_cap_table
        kw = dict(status="REPLAY_FIT", source="s", delay_basis="d")
        base = fit_dynamic_cap_table({"1": [0.0, 0.0, 1.4, 2.8]}, 0.75, **kw)
        self.assertNotIn("arrival_cost", base)                                                  # without the argument the document is as before
        arrival = {("BINANCE", "1", "all"): [4.5, 0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0], ("OKX", "1", "all"): [3.0, -1.0, 0.0, 0.4, 0.2],
                   ("BINANCE", "5", "volatility:high"): [1.0, 2.0]}
        doc = fit_dynamic_cap_table({"1": [0.0, 0.0, 1.4, 2.8]}, 0.75, arrival=arrival, min_samples=5, **kw)
        self.assertEqual(doc["rows"], base["rows"])                                             # the cap rows are untouched
        block = doc["arrival_cost"]
        self.assertEqual((block["quantiles"], block["min_samples"]), ([0.5, 0.75, 0.95], 5))
        rows = {(r["venue"], r["size_max_base"], r["regime"]): r for r in block["rows"]}
        self.assertEqual({k: (r["status"], r["samples"], r.get("p50"), r.get("p75"), r.get("p95")) for k, r in rows.items()},
                         {("BINANCE", "1", "all"): ("FITTED", 10, 2.0, 3.5, 4.5), ("OKX", "1", "all"): ("FITTED", 5, 0.2, 0.4, 3.0),
                          ("BINANCE", "5", "volatility:high"): ("INSUFFICIENT", 2, None, None, None)})
        with self.assertRaisesRegex(ValueError, "regime"):
            fit_dynamic_cap_table({"1": [1.0]}, 0.5, arrival={("BINANCE", "1", "weather:hot"): [1.0]}, **kw)
        with self.assertRaisesRegex(ValueError, "min_samples"):
            fit_dynamic_cap_table({"1": [1.0]}, 0.5, arrival={("BINANCE", "1", "all"): [1.0]}, min_samples=0, **kw)

    ARRIVAL_DOC = {"status": "REPLAY_FIT", "source": "s", "delay_basis": "60 ms, Tokyo (measured)", "quantile": 0.75, "rows": [], "fit_end_ts": 100.0,
                   "arrival_cost": {"quantiles": [0.5, 0.75, 0.95], "min_samples": 5, "rows": [
                       {"venue": "BINANCE", "size_max_base": "1", "regime": "all", "samples": 10, "status": "FITTED", "p50": 0.4, "p75": 0.9, "p95": 2.1},
                       {"venue": "BINANCE", "size_max_base": "5", "regime": "all", "samples": 3, "status": "INSUFFICIENT"},
                       {"venue": "OKX", "size_max_base": "5", "regime": "all", "samples": 40, "status": "FITTED", "p50": 0.2, "p75": 0.5, "p95": 1.2}]}}

    def test_step5c_the_arrival_rows_load_only_for_the_estimate_and_the_lookup_says_how_sure_it_is(self):
        """Build instructions of 7 Dec, Step 5c. A table fitted from replays is not a FITTED cap table: it loads only with arrival_only, and then gives the cap no row."""
        from decimal import Decimal
        from crypto_stat_arb.ems.layer import dynamic_cap_table_from_doc
        with self.assertRaisesRegex(ValueError, "status must be 'FITTED'"):
            dynamic_cap_table_from_doc(self.ARRIVAL_DOC, "h")
        t = dynamic_cap_table_from_doc(self.ARRIVAL_DOC, "h", arrival_only=True)
        self.assertEqual((t.rows, t.fit_end_ts, len(t.arrival)), ((), 100.0, 3))
        self.assertIsNone(t.row_for(Decimal("0.5")))                                            # the cap lookup finds nothing: this table can never set a cap
        self.assertEqual(t.row_for(Decimal("0.8"), "all", "BINANCE"), {"arrival_bps": {"p50": 0.4, "p75": 0.9, "p95": 2.1}, "samples": 10, "size_max_base": "1", "confidence": "fitted"})
        self.assertEqual(t.row_for(Decimal("1.2"), "all", "OKX")["arrival_bps"], {"p50": 0.2, "p75": 0.5, "p95": 1.2})
        got = t.row_for(Decimal("1.3"), "all", "BINANCE")                                       # the 5-lot band holds 3 samples under a minimum of 5
        self.assertEqual((got["confidence"], got["samples"], set(got["arrival_bps"])), ("insufficient", 3, {"missing"}))
        for qty, venue in ((Decimal("9"), "BINANCE"), (Decimal("1"), "BYBIT")):                 # beyond every band; a venue with no cell
            got = t.row_for(qty, "all", venue)
            self.assertEqual((got["confidence"], set(got["arrival_bps"])), ("insufficient", {"missing"}))
        # stale: the fit data ends at 100 s; read at 400 s with a 200 s limit it is 300 s old
        self.assertEqual(t.row_for(Decimal("0.8"), "all", "BINANCE", now_s=400.0, max_age_s=200.0)["confidence"], "stale")
        self.assertEqual(t.row_for(Decimal("0.8"), "all", "BINANCE", now_s=250.0, max_age_s=200.0)["confidence"], "fitted")
        fitted = dynamic_cap_table_from_doc({**self.ARRIVAL_DOC, "status": "FITTED", "rows": [{"regime": "all", "size_max_base": "1", "cap_bps": 1.4}]}, "h")
        self.assertEqual((fitted.row_for(Decimal("0.5"))[2], len(fitted.arrival)), (1.4, 3))    # a FITTED cap table may carry the arrival rows too

    def test_step5d_the_profile_keys_reach_the_policy_and_are_set_in_no_profile(self):
        import hashlib, json, tempfile
        from pathlib import Path
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        from crypto_stat_arb.ems.layer import hedge_policy_fields
        from crypto_stat_arb.hedge_lifecycle import HedgePolicy
        from new_backtest.profiles import load_profile
        self.assertEqual((HedgePolicy().cost_estimate, HedgePolicy().cost_table, HedgePolicy().cost_table_max_age_s), ("off", None, 30 * 86400.0))
        self.assertFalse({"cost_estimate", "cost_table", "cost_table_max_age_s"} & set(hedge_policy_fields({}, 2.0)))
        self.assertEqual(hedge_policy_fields({"cost_estimate": "record"}, 2.0)["cost_estimate"], "record")          # no table: every arrival field will say missing
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "arrival.json"
            f.write_text(json.dumps(self.ARRIVAL_DOC))
            spec = {"path": str(f), "sha256": hashlib.sha256(f.read_bytes()).hexdigest()}
            got = hedge_policy_fields({"cost_estimate": "record", "cost_table": spec, "cost_table_max_age_days": 2}, 2.0)
            self.assertEqual((len(got["cost_table"].arrival), got["cost_table_max_age_s"]), (3, 2 * 86400.0))
            with self.assertRaisesRegex(ValueError, "sha256"):
                hedge_policy_fields({"cost_estimate": "record", "cost_table": {**spec, "sha256": "0" * 64}}, 2.0)
        ex = load_profile("perp_perp_maker_taker_v1_20")["execution"]
        ex = {**ex, "hedge": {k: v for k, v in ex["hedge"].items() if k not in ("cost_estimate", "cost_table")}}   # the refusal cases below start from a hedge block without the switch
        for name in ("perp_perp_maker_taker_v1_18", "perp_perp_maker_taker_v1_20", "perp_perp_maker_taker_v1_21", "perp_perp_maker_taker_v1_22"):
            self.assertEqual({"cost_estimate", "cost_table"} & set((load_profile(name).get("execution") or {}).get("hedge") or {}), set() if name.endswith("v1_18") else {"cost_estimate", "cost_table"}, name)   # owner 10 Dec ("Everything built"): on in v1_20, v1_21 and v1_22
        ExecutionConfig(**{**ex, "hedge": {**ex["hedge"], "cost_estimate": "record", "cost_table": {"path": "t.json", "sha256": "a" * 64}}})
        for bad in ({"cost_estimate": "enforce"}, {"cost_table": {"path": "t.json", "sha256": "a" * 64}}, {"cost_estimate": "record", "cost_table": "t.json"},
                    {"cost_estimate": "record", "cost_table_max_age_days": 0}):
            with self.assertRaises(ExecutionConfigError, msg=str(bad)):
                ExecutionConfig(**{**ex, "hedge": {**ex["hedge"], **bad}})


class Step4OptionTwoSizing(unittest.TestCase):
    """Owner 2 Dec, Step 4 (option2_tier1_holes_30nov PART2_PLAN): P1 band bounds on the price grid; P3 sizing fields per signal behind arb.sizing_record (OFF; owner 2 Dec: a switch, so v1_18's
    output stays byte-identical); hedge_cap behind arb.entry_size_rule (OFF), P2 (b): own takes NOT netted, every record says own_unrefilled_netted false; hedge_cap needs C3 (refuse_short or
    refuse_short_and_unknown); 2b behind arb.edge_size: final (OFF). No 2c. SYNTHETIC books, tests only."""
    NOW = 100.0

    def strategy(self, **kw):
        from types import SimpleNamespace
        from crypto_stat_arb.strategies.arb_strategy import ArbConfig, CrossVenueArbStrategy
        venues = {"bybit": SimpleNamespace(fees=SimpleNamespace(maker_bps=-0.5, taker_bps=5.5)), "binance": SimpleNamespace(fees=SimpleNamespace(maker_bps=2.0, taker_bps=5.0))}
        cfg = dict(mode="maker_taker", maker_venues=("bybit",), profile="perp_perp_maker_taker_v1", entry_hedge_price="vwap", max_clip_base=100.0, max_position_base=100.0, depth_utilisation=0.5,
                   max_walk_bps=5.0, safety_buffer_bps=0.5, min_net_edge_bps=1.0, max_touch_age_s=60.0, venue_ticks={"bybit": 0.01, "binance": 0.01})
        cfg.update(kw)
        return CrossVenueArbStrategy("SOLUSDT", venues, ArbConfig(**cfg))

    def hedge_cap(self, **kw):
        return self.strategy(**{"entry_size_rule": "hedge_cap", "entry_hedge_depth_check": "refuse_short", "entry_hedge_depth_cap_bps": 15.0, **kw})

    HEDGE_BIDS = {100.33: 2.0, 100.30: 4.0, 100.25: 10.0, 100.10: 50.0}     # touch 100.33; 15 bps -> 100.1795, on the 0.01 grid (a sell rounds up) 100.18; 5 bps -> 100.2798

    def books(self, hedge_bids=None):
        from crypto_stat_arb.simulation.order_book import float_mirror
        return {"bybit": float_mirror("bybit", "SOLUSDT", {100.20: 10.0, 100.19: 10.0}, {100.30: 10.0, 100.31: 10.0}, self.NOW),
                "binance": float_mirror("binance", "SOLUSDT", hedge_bids or self.HEDGE_BIDS, {100.40: 10.0, 100.41: 10.0}, self.NOW)}

    def signal(self, strat, books):
        from crypto_stat_arb.simulation.venue_state import VenueState
        from crypto_stat_arb.strategies.arb_strategy import InventoryBook
        return strat._evaluate_maker_taker("bybit", "binance", books, {v: VenueState(v) for v in books}, InventoryBook(), self.NOW)

    # P1
    def test_p1_a_bound_that_lands_on_the_grid_keeps_its_level_on_both_sides(self):
        """B01-1: touch 100.00 and 15 bps give 99.85 exactly on the grid; the float form 99.85000000000001 dropped that level (C3 said short while the hedge would fill)."""
        from crypto_stat_arb.simulation.order_book import float_mirror
        s = self.strategy(entry_hedge_depth_check="refuse_short", entry_hedge_depth_cap_bps=15.0)
        bids = float_mirror("binance", "SOLUSDT", {100.00: 1.0, 99.85: 5.0, 99.84: 5.0}, {100.50: 5.0}, self.NOW)
        self.assertIsNone(s._hedge_depth_at_cap(bids, "bid", 3.0))                                     # 1 + 5 inside the bound
        self.assertEqual(s._hedge_depth_at_cap(bids, "bid", 7.0), "short")
        asks = float_mirror("binance", "SOLUSDT", {99.50: 5.0}, {100.00: 1.0, 100.15: 5.0, 100.16: 5.0}, self.NOW)
        self.assertIsNone(s._hedge_depth_at_cap(asks, "ask", 3.0))
        self.assertEqual(s._hedge_depth_at_cap(asks, "ask", 7.0), "short")

    # hedge_cap
    def test_hedge_cap_sizes_on_the_bound_and_walk_band_is_unchanged(self):
        walk, cap = self.strategy(), self.hedge_cap()
        b = self.books()["binance"]
        self.assertAlmostEqual(walk._tradeable_depth(b, "bid", 100.33), 0.5 * (2.0 + 4.0))          # walk_band: 5 bps -> 100.33 and 100.30
        self.assertAlmostEqual(cap._tradeable_depth(b, "bid", 100.33), 0.5 * (2.0 + 4.0 + 10.0))    # hedge_cap: inside 100.18, own takes NOT netted (P2 (b))
        self.assertEqual(self.signal(walk, self.books()).qty, 3.0)
        sig = self.signal(cap, self.books())
        self.assertEqual(sig.qty, 8.0)
        self.assertEqual({k: v for k, v in cap.rejects.items() if "hedge_depth" in k and v}, {})     # C3 on, no refusal: the interlock

    def test_hedge_cap_visible_depth_guard_binds_only_above_utilisation_one(self):
        cap = self.hedge_cap(depth_utilisation=2.0)
        b = self.books()["binance"]
        self.assertAlmostEqual(cap._tradeable_depth(b, "bid", 100.33), min(66.0, 2.0 * 16.0))       # 32 inside 66 visible
        thin = self.books({100.33: 2.0, 100.30: 4.0})["binance"]
        self.assertAlmostEqual(cap._tradeable_depth(thin, "bid", 100.33), 6.0)                       # 2 x 6 = 12 > 6 visible: the visible depth binds

    def test_hedge_cap_needs_c3_at_load(self):
        with self.assertRaisesRegex(ValueError, "entry_size_rule hedge_cap needs entry_hedge_depth_check"):
            self.strategy(entry_size_rule="hedge_cap")
        for check in ("refuse_short", "refuse_short_and_unknown"):
            self.hedge_cap(entry_hedge_depth_check=check)
        with self.assertRaises(ValueError):
            self.strategy(entry_size_rule="bigger")
        with self.assertRaises(ValueError):
            self.strategy(edge_size="largest")

    def test_the_interlock_no_c3_refusal_on_identical_books_with_p1(self):
        """Under hedge_cap the size is at most utilisation x the depth inside the same bound C3 checks, so C3 never refuses on its own size; touches include 100.00 and 120.00, where 15 bps lands
        on the grid (the P1 case)."""
        from crypto_stat_arb.simulation.order_book import float_mirror
        for util in (0.5, 1.0):
            s = self.hedge_cap(depth_utilisation=util)
            for touch in (80.00, 100.00, 101.00, 120.00, 133.37):
                for side in ("bid", "ask"):
                    sign = -1 if side == "bid" else 1
                    levels = {round(touch + sign * 0.01 * k, 2): 1.0 + k for k in range(0, 40)}
                    book = float_mirror("binance", "SOLUSDT", levels if side == "bid" else {touch - 1.0: 5.0}, levels if side == "ask" else {touch + 1.0: 5.0}, self.NOW)
                    qty = s._tradeable_depth(book, side, touch)
                    self.assertGreater(qty, 0)
                    self.assertIsNone(s._hedge_depth_at_cap(book, side, qty), (util, touch, side, qty))

    def test_the_profile_loader_refuses_hedge_cap_without_c3_before_any_data(self):
        from new_backtest.profiles import ProfileError, apply_overrides, apply_profile, load_profile
        doc = apply_overrides(load_profile("perp_perp_maker_taker_v1_18"), ["arb.entry_size_rule=hedge_cap"], "step4-test")
        with self.assertRaisesRegex(ProfileError, "hedge_cap"):
            apply_profile(doc, dataset="mar2024", data_root="unused", pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/unused")
        cfg = apply_profile(load_profile("perp_perp_maker_taker_v1_18"), dataset="mar2024", data_root="unused", pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/unused")
        self.assertEqual((cfg.arb.entry_size_rule, cfg.arb.edge_size, cfg.arb.sizing_record), ("walk_band", "pre_participation", False))      # v1_18: all off

    # P3
    def test_p3_off_writes_nothing_and_counts_nothing(self):
        s = self.strategy()
        sig = self.signal(s, self.books())
        self.assertIsNone(sig.sizing)
        self.assertEqual({k: v for k, v in s.clip_binding.items() if v}, {})

    def test_p3_on_records_every_cap_and_the_binding_one(self):
        s = self.hedge_cap(sizing_record=True, max_clip_base=5.0, max_position_base=100.0)
        sig = self.signal(s, self.books())
        z = sig.sizing
        self.assertEqual(sig.qty, 5.0)
        self.assertEqual((z["rule"], z["own_unrefilled_netted"], z["cap_bound_bps"], z["band_bps"]), ("hedge_cap", False, 15.0, 15.0))
        self.assertAlmostEqual(z["depth_cap"], 8.0)
        self.assertAlmostEqual(z["visible_depth"], 66.0)
        self.assertAlmostEqual(z["clip_cap"], 5.0)
        self.assertGreater(z["inv_cap"], 5.0)
        self.assertIsNone(z["participation_limit"])                                                   # participation off
        self.assertEqual(z["binding"], ["clip"])
        self.assertEqual(z["qty"], 5.0)
        self.assertEqual({k: v for k, v in s.clip_binding.items() if v}, {"clip": 1})
        w = self.strategy(sizing_record=True)
        z = self.signal(w, self.books()).sizing
        self.assertEqual((z["rule"], z["band_bps"], z["binding"]), ("walk_band", 5.0, ["depth"]))
        self.assertNotIn("visible_depth", z)

    def test_clip_binding_counters_count_without_the_sizing_record(self):
        """Coordinator queue item 3 (owner 3 Dec): arb.clip_binding_counters (OFF; a switch because counting always would change v1_18's session_ems_path_coverage.json): on, the maker-taker
        paths count clip_binding (the EMS coverage's maker_clipped_by_hedge_depth / maker_sized_by_inventory / maker_sized_by_clip) with sizing_record off; the signal carries no sizing."""
        from crypto_stat_arb.strategies.arb_strategy import ArbConfig
        self.assertIs(ArbConfig.__dataclass_fields__["clip_binding_counters"].default, False)
        s = self.hedge_cap(clip_binding_counters=True, max_clip_base=5.0, max_position_base=100.0)
        sig = self.signal(s, self.books())
        self.assertIsNone(sig.sizing)
        self.assertEqual({k: v for k, v in s.clip_binding.items() if v}, {"clip": 1})
        off = self.hedge_cap(max_clip_base=5.0, max_position_base=100.0)
        self.assertIsNone(self.signal(off, self.books()).sizing)
        self.assertEqual({k: v for k, v in off.clip_binding.items() if v}, {})

    def test_p3_participation_binding_and_the_coverage_key(self):
        from crypto_stat_arb.metrics import ems_path_coverage
        s = self.hedge_cap(sizing_record=True, participation_max=0.1)
        s._participation_limit = lambda state, price, now, venue="", side="bid", sample=True: 3.0          # 10% of 30 SOL printed at the level (synthetic)
        sig = self.signal(s, self.books())
        self.assertEqual(sig.qty, 3.0)
        self.assertEqual((sig.sizing["participation_limit"], sig.sizing["binding"]), (3.0, ["participation"]))
        self.assertEqual({k: v for k, v in s.clip_binding.items() if v}, {"participation": 1})
        cov = ems_path_coverage([], [], [], set(), {}, {"participation": 4}, {}, [], None)
        self.assertEqual(cov["paths"]["maker_sized_by_participation"], 4)
        cov0 = ems_path_coverage([], [], [], set(), {}, {}, {}, [], None)
        self.assertNotIn("maker_sized_by_participation", cov0["paths"])

    # 2b
    def test_2b_final_prices_the_edge_at_the_size_actually_quoted(self):
        out = {}
        for mode in ("pre_participation", "final"):
            s = self.hedge_cap(edge_size=mode, participation_max=0.1, estimate_at_decision=True)
            s._participation_limit = lambda state, price, now, venue="", side="bid", sample=True: 3.0
            sig = self.signal(s, self.books())
            out[mode] = sig
            self.assertEqual(sig.qty, 3.0)
        self.assertEqual(out["pre_participation"].estimate["edge_size_base"], 8.0)                 # today: the edge is walked at the size before participation
        self.assertEqual(out["final"].estimate["edge_size_base"], 3.0)                              # 2b: at the size quoted
        self.assertGreater(out["final"].estimate["conditional_edge_bps"], out["pre_participation"].estimate["conditional_edge_bps"])   # a shorter walk: a better hedge VWAP


class Phase2Step1HedgeVenueExplicit(unittest.TestCase):
    """K3B phase 2 step 1 (owner 2 Dec; okx_phase2_plan/PHASE2_PLAN_CHECK.md S4-S6, S8): the strategy is given the hedge venue explicitly instead of next(v != maker). With a third venue in
    the books, next() picks whichever comes first (a silent mis-pick); with the hedge venue passed, the answer equals the two-venue answer. Two venues: the same venue, a pure refactor."""
    NOW = 100.0

    def strategy(self, **kw):
        return Step4OptionTwoSizing().strategy(**kw)

    def books(self, decoy=True):
        from crypto_stat_arb.simulation.order_book import float_mirror
        b = {"bybit": float_mirror("bybit", "SOLUSDT", {100.20: 10.0, 100.19: 10.0}, {100.30: 10.0, 100.31: 10.0}, self.NOW)}
        if decoy:                                                                            # a third venue BEFORE the hedge venue: next(v != maker) would take it
            b["okx"] = float_mirror("okx", "SOLUSDT", {90.00: 10.0}, {90.10: 10.0}, self.NOW)
        b["binance"] = float_mirror("binance", "SOLUSDT", {100.33: 2.0, 100.30: 4.0, 100.25: 10.0}, {100.40: 10.0, 100.41: 10.0}, self.NOW)
        return b

    def test_requote_target_and_quote_validity_read_the_named_hedge_venue(self):
        s = self.strategy()
        two = s.requote_target("bybit", "buy", 1.0, self.books(decoy=False), self.NOW)
        self.assertEqual(s.requote_target("bybit", "buy", 1.0, self.books(), self.NOW, hedge_venue="binance"), two)
        self.assertEqual(s.requote_target("bybit", "buy", 1.0, self.books(decoy=False), self.NOW, hedge_venue="binance"), two)       # two venues: the same answer either way
        price = two[0] if two[0] is not None else 100.21
        vtwo = s.quote_validity("bybit", "buy", price, 1.0, self.books(decoy=False), self.NOW)
        self.assertEqual(s.quote_validity("bybit", "buy", price, 1.0, self.books(), self.NOW, hedge_venue="binance"), vtwo)
        with self.assertRaises(KeyError):                                                    # today's lookup with a third venue: it picks okx (no fee row): the silent mis-pick made loud here
            s.requote_target("bybit", "buy", 1.0, self.books(), self.NOW)

    def test_the_do_not_quote_filter_reads_the_named_hedge_book(self):
        from types import SimpleNamespace
        s = self.strategy()
        seen = []

        class Seen(Exception):
            pass

        def observe(now, maker_book, hedge_book, state):
            seen.append(hedge_book.venue)
            raise Seen()
        s.config.do_not_quote = SimpleNamespace(skip=lambda side, vec: False)
        s._quote_features = SimpleNamespace(observe=observe)
        with self.assertRaises(Seen):
            s._dnq_skip("bid", 100.21, "bybit", self.books(), {"bybit": None}, -0.5, 5.0, self.NOW, hedge_venue="binance")
        self.assertEqual(seen, ["binance"])

    def test_the_session_driver_names_the_plans_other_leg(self):
        from types import SimpleNamespace
        from crypto_stat_arb.strategies.arb_strategy import ArbSessionStrategy
        stub = SimpleNamespace(_feed_name={"BYBIT": "bybit", "BINANCE": "binance", "OKX": "okx"})
        plan = SimpleNamespace(opportunity=SimpleNamespace(buy_venue="BYBIT", sell_venue="BINANCE"))
        self.assertEqual(ArbSessionStrategy._hedge_feed_of(stub, plan, SimpleNamespace(venue="BYBIT")), "binance")
        self.assertEqual(ArbSessionStrategy._hedge_feed_of(stub, plan, SimpleNamespace(venue="BINANCE")), "bybit")


class Phase2Step7HiddenVenues(unittest.TestCase):
    """K3B phase 2 step 7 (owner 2 Dec, book_gate_rule valid_pair, OFF by default): a venue whose book is invalid is hidden from the strategy (its feed is removed from what the strategy reads, and the
    eligibility check skips it); a resting maker quote whose plan's hedge venue is hidden is withdrawn ("hedge_venue_hidden"), whether or not quote_withdraw is on (owner: withdraw it)."""

    def shim(self, hidden=()):
        from decimal import Decimal
        from types import SimpleNamespace
        from crypto_stat_arb.models import ChildOrder, OrderState, Side
        from crypto_stat_arb.strategies.arb_strategy import ArbSessionStrategy
        from test_entry_hedge_vwap import strategy
        plans = {}
        for oid, hedge in (("q_okx", "OKX"), ("q_binance", "BINANCE")):
            child = ChildOrder(order_id=oid, parent_id=oid, opportunity_id=f"o_{oid}", venue="BYBIT", instrument_id="SOL-USDT-PERP", side=Side.BUY, quantity=Decimal("1"), limit_price=Decimal("100.2"),
                               state=OrderState.ACKNOWLEDGED, filled_quantity=Decimal("0"), post_only=True)
            plans[oid] = SimpleNamespace(parent_id=oid, children=[child], opportunity=SimpleNamespace(opportunity_id=f"o_{oid}", buy_venue="BYBIT", sell_venue=hedge))
        shim = ArbSessionStrategy(strategy("touch"), ledger=None, oms=SimpleNamespace(plans=plans, live_plans=plans.values), states={}, instruments=None, instrument_id="X",
                                  venue_names={"bybit": "BYBIT", "binance": "BINANCE", "okx": "OKX"}, view_books=lambda: {})
        if hidden is not None:
            shim.hidden_venues = lambda: tuple(hidden)
        return shim

    def test_a_quote_hedged_on_a_hidden_venue_is_withdrawn_even_with_quote_withdraw_off(self):
        shim = self.shim(hidden=("OKX",))
        self.assertFalse(shim.strategy.config.quote_withdraw)
        out = shim.quotes_to_withdraw({}, int(100 * 1e9))
        self.assertEqual([(q["order_id"], q["reason"]) for q in out], [("q_okx", "hedge_venue_hidden")])
        self.assertEqual(self.shim(hidden=()).quotes_to_withdraw({}, int(100 * 1e9)), [])         # nothing hidden: today's answer (quote_withdraw off: nothing)
        self.assertEqual(self.shim(hidden=None).quotes_to_withdraw({}, int(100 * 1e9)), [])       # no hook (the switch off): today's answer

    def test_the_strategy_reads_only_the_visible_feeds(self):
        shim = self.shim(hidden=("OKX",))
        floats = {"bybit": 1, "binance": 2, "okx": 3}
        self.assertEqual(shim._visible(floats), {"bybit": 1, "binance": 2})
        self.assertEqual(self.shim(hidden=None)._visible(floats), floats)                          # off: the same mapping
        self.assertIs(self.shim(hidden=None)._visible(floats), floats)

    def test_the_eligibility_check_skips_a_hidden_venue(self):
        from crypto_stat_arb.alignment import CrossVenueEligibilityPolicy
        from crypto_stat_arb.orderbook import OrderBook
        from crypto_stat_arb.models import MarketEvent
        def snap(v):
            return MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": v, "instrument_id": "X", "exchange_ts_ns": 10, "receive_ts_ns": 10, "sequence": 1, "bids": [["100", "1"]], "asks": [["101", "1"]]})
        books = {}
        for v in ("BYBIT", "BINANCE", "OKX"):
            books[(v, "X")] = OrderBook(v, "X")
            books[(v, "X")].apply(snap(v))
        books[("OKX", "X")].start_resync("stale")
        policy = CrossVenueEligibilityPolicy(instrument_id="X", required_venues=("BYBIT", "BINANCE", "OKX"), max_age_ns=10 ** 9)
        self.assertFalse(policy.evaluate(books, 20).eligible)
        self.assertTrue(policy.evaluate(books, 20, exclude=("OKX",)).eligible)

    def test_the_profile_key_is_validated_and_absent_by_default(self):
        from crypto_stat_arb.config import book_gate_rule_from_profile
        self.assertIsNone(book_gate_rule_from_profile({}))
        self.assertEqual(book_gate_rule_from_profile({"oms": {"book_gate_rule": "valid_pair"}}), "valid_pair")
        self.assertEqual(book_gate_rule_from_profile({"oms": {"book_gate_rule": "every_venue"}}), "every_venue")
        with self.assertRaisesRegex(ValueError, "book_gate_rule"):
            book_gate_rule_from_profile({"oms": {"book_gate_rule": "any"}})


class Phase2Step5MappedRouting(unittest.TestCase):
    """K3B phase 2 step 5 (owner 2 Dec; PHASE2_PLAN_CHECK.md T1, T7), switch OFF: `execution.routing.hedge_venue_of` names each maker venue's hedge venue. Two venues: the key must agree with today's
    fixed pair (the first maker venue rests, the other hedges), and nothing else changes. Three or more venues: the layer routes each maker venue's resting leg to itself and its hedge to the mapped venue;
    an opportunity whose venues are not a mapped pair is REFUSED at dispatch (ROUTE_NOT_MAPPED, owner); a hedge child on another venue than the mapped one is REFUSED with an alarm
    (ROUTE_HEDGE_MISMATCH, owner), whatever the layer's route mode. T7 (checked): a primary intent has one venue, the child's own, so the first fill is always on intent.venues[0]."""

    def build(self, mapping, *, script_b=()):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from crypto_stat_arb.ems.config import ExecutionConfig
        from crypto_stat_arb.execution import DispatchPolicy
        from test_fill_triggered import Venue
        from test_session_breaker import A, B, INSTR, S, session, snapshot
        self.A, self.B, self.INSTR, self.S = A, B, INSTR, S
        venues = {A: Venue(A, ["ack"], price="60000.0"), B: Venue(B, list(script_b), price="60060.1")}
        cfg = ExecutionConfig(routing={"hedge_venue_of": mapping}) if mapping is not None else None
        s = session(None, adapters=venues, dispatch_policy=DispatchPolicy.FILL_TRIGGERED, maker_venues=(B,), intent_journal=True, **({"execution_config": cfg} if cfg is not None else {}))
        for v, (bid, ask) in {A: ("59999.9", "60000.0"), B: ("60060.0", "60060.1")}.items():
            s.books[(v, INSTR)].apply(snapshot(v, 2 * S, bid, ask, seq=2))
        s.oms._books.update(s.books)
        return s

    def opp(self, s):
        from dataclasses import replace
        from decimal import Decimal as D
        from test_session_breaker import opp
        o = replace(opp("0.01"), buy_price=D("60000.0"), sell_price=D("60060.1"), observed_ts_ns=2 * self.S,
                    source_event_ids=tuple(s.books[(v, self.INSTR)].last_event_id or "" for v in (self.A, self.B)))
        fp = s.oms.eligibility_policy.evaluate(s.books, 2 * self.S).fingerprint if s.oms.eligibility_policy is not None else ""
        return replace(o, eligibility_fingerprint=fp)

    def test_the_config_key_is_validated_and_in_the_hash_only_when_set(self):
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        self.assertNotIn("routing", ExecutionConfig().as_dict())
        self.assertEqual(ExecutionConfig(routing={"hedge_venue_of": {"BYBIT": "BINANCE"}}).as_dict()["routing"], {"hedge_venue_of": {"BYBIT": "BINANCE"}})
        for bad in ({"BYBIT": "BYBIT"}, {"BYBIT": 3}, ["BYBIT"], {}):
            with self.subTest(bad=bad), self.assertRaises(ExecutionConfigError):
                ExecutionConfig(routing={"hedge_venue_of": bad})
        with self.assertRaises(ExecutionConfigError):
            ExecutionConfig(routing={"mode": "split", "hedge_venue_of": {"BYBIT": "BINANCE"}})               # fixed mode only

    def test_two_venues_the_key_must_agree_with_todays_pair_and_changes_nothing(self):
        plain, keyed = self.build(None), self.build({"BYBIT": "BINANCE"})
        self.assertEqual(plain.intent_observer.layer._routing, (self.B, self.A))
        self.assertEqual(keyed.intent_observer.layer._routing, plain.intent_observer.layer._routing)
        self.assertEqual(keyed._route_map, {})                                                             # two venues: no map, today's single pair
        with self.assertRaisesRegex(ValueError, "hedge_venue_of"):
            self.build({"BYBIT": "OKX"})                                                                    # a venue the session does not trade

    def test_an_unmapped_opportunity_is_refused_at_dispatch(self):
        s = self.build(None)
        s._route_map = {self.B: "OKX"}                                                                      # three-venue mode set after the start, test only (step 0 refuses three venues at start)
        self.assertIsNone(s._dispatch(type("St", (), {"strategy_id": "s-1"})(), self.opp(s), 2 * self.S, 2 * self.S))
        (ev,) = [e for e in s.ledger.events if e["event_type"] == "ROUTE_NOT_MAPPED"]
        self.assertEqual((ev["maker_venue"], ev["hedge_venue"], ev["mapped_hedge_venue"]), (self.B, self.A, "OKX"))
        self.assertEqual((s.route_not_mapped, len(s.oms.plans)), (1, 0))
        s._route_map = {self.B: self.A}
        self.assertIsNotNone(s._dispatch(type("St", (), {"strategy_id": "s-1"})(), self.opp(s), 2 * self.S, 2 * self.S))   # a mapped pair goes through

    def test_the_layer_routes_by_the_map_and_refuses_a_hedge_on_another_venue(self):
        s = self.build(None)
        layer = s.intent_observer.layer
        layer.set_routing_map({self.B: self.A})
        from crypto_stat_arb.ems.intent import Role
        self.assertEqual((layer.decide_route(role=Role.PRIMARY, passive=True, order_venue=self.B).reason, layer.decide_route(role=Role.HEDGE, passive=False, order_venue=self.A).reason),
                         ("MAPPED_REST", "MAPPED_HEDGE"))
        plan = s._dispatch(type("St", (), {"strategy_id": "s-1"})(), self.opp(s), 2 * self.S, 2 * self.S)
        from dataclasses import replace as dreplace
        maker = next(c for c in plan.children if c.venue == self.B)
        bad = dreplace(maker, order_id="h-bad", venue="OKX", order_role="HEDGE", post_only=False, time_in_force="IOC")
        self.assertTrue(s.intent_observer.route_venue(plan, bad, False, 3.0).startswith("REFUSED:ROUTE_HEDGE_MISMATCH"))
        self.assertEqual(layer.counts["route_hedge_mismatch"], 1)

    def test_the_oms_rejects_a_mismatched_hedge_in_count_mode_and_records_the_alarm(self):
        s = self.build(None)                                                                                 # the layer's route mode is count (the default)
        s.intent_observer.layer.set_routing_map({self.B: "OKX"})                                            # the layer says OKX hedges Bybit; the session's own refusal is not set (test only)
        plan = s._dispatch(type("St", (), {"strategy_id": "s-1"})(), self.opp(s), 2 * self.S, 2 * self.S)
        for k in range(3, 8):
            s.oms.advance_time(k * self.S)                                                                 # Bybit's maker quote fills (the fake fills), the hedge on Binance is built and refused
        alarms = [e for e in s.ledger.events if e["event_type"] == "ROUTE_HEDGE_MISMATCH"]
        self.assertEqual(len(alarms), 1)
        self.assertEqual((alarms[0]["order_venue"], alarms[0]["mapped_hedge_venue"]), (self.A, "OKX"))
        hedge = next(c for c in s.oms.plans[plan.parent_id].children if c.order_role == "HEDGE")
        self.assertEqual(hedge.state.value, "REJECTED")                                                     # refused, not re-routed, and not sent on its own venue either
        self.assertTrue(all(c.venue in (self.A, self.B) for c in s.oms.plans[plan.parent_id].children))     # the residual is left to the normal unwind on the plan's own venues (step 2)


# ---- moved from out/integration/option2_tier1_holes_30nov/test_drafts/test_draft_part1_tier1.py (coordinator queue item 8, owner 3 Dec: "yes go ahead with all my decisions"; drafts of 30 Nov / 2 Dec) ----
from decimal import Decimal as D   # noqa: E402
from types import SimpleNamespace   # noqa: E402
from crypto_stat_arb.ems.layer import hedge_cap_on_grid, hedge_cap_size_aware   # noqa: E402
from crypto_stat_arb.models import Side   # noqa: E402
from crypto_stat_arb.simulation.order_book import OrderBook, core_book_from_float, float_mirror   # noqa: E402
from crypto_stat_arb.simulation.venue_state import VenueState   # noqa: E402
from crypto_stat_arb.strategies.arb_strategy import ArbConfig, CrossVenueArbStrategy, InventoryBook   # noqa: E402
_T1_NOW, _T1_TICK = 100.0, D("0.01")
_T1_BIDS = {100.30: 0.5, 100.29: 2.0, 100.28: 5.0, 100.25: 40.0}
_T1_ASKS = {100.31: 0.7, 100.32: 1.3, 100.34: 6.0, 100.40: 30.0}


def _t1_strategy(**kw):
    venues = {"bybit": SimpleNamespace(fees=SimpleNamespace(maker_bps=-0.5, taker_bps=5.5)), "binance": SimpleNamespace(fees=SimpleNamespace(maker_bps=2.0, taker_bps=5.0))}
    cfg = dict(mode="maker_taker", maker_venues=("bybit",), profile="perp_perp_maker_taker_v1", entry_hedge_price="vwap", max_clip_base=1000.0, max_position_base=1000.0,
               depth_utilisation=0.5, max_walk_bps=2.0, safety_buffer_bps=0.5, min_net_edge_bps=1.0, max_touch_age_s=60.0)
    cfg.update(kw)
    return CrossVenueArbStrategy("SOLUSDT", venues, ArbConfig(**cfg))


def _t1_pair(bids, asks):
    view = float_mirror("binance", "SOLUSDT", bids, asks, _T1_NOW)
    return view, core_book_from_float("BINANCE", "SOL-USDT-PERP", view, int(_T1_NOW * 1e9))


def _t1_oms_size_aware(core, side, qty, slack=5.0, max_slip=15.0):
    """OMS._size_aware_cap (oms.py:5034-5042), vol_k 0: (cap, binds, covered, levels, fallback, deepest)."""
    touch = core.best_ask if side == Side.BUY else core.best_bid
    deepest, covered, n = core.reach(side, qty)
    fallback = n <= 1 and covered < qty
    if fallback or deepest is None:
        return hedge_cap_on_grid(side.value, touch, slack, _T1_TICK), False, covered, n, fallback, deepest
    cap, binds = hedge_cap_size_aware(side.value, touch, deepest, slack, 0.0, max_slip, _T1_TICK)
    return cap, binds, covered, n, fallback, deepest


class Option2B01SameBookSameAnswer(unittest.TestCase):
    def test_filled_vwap_and_worst_price_agree_on_both_sides_across_levels(self):
        view, core = _t1_pair(_T1_BIDS, _T1_ASKS)
        for vs, cs in (("ask", Side.BUY), ("bid", Side.SELL)):
            for qty in (0.5, 2.0, 5.0, 7.5, 30.0):                                                    # inside the visible depth of both sides (bids 47.5, asks 38)
                w = view.walk(vs, qty)
                f, v = core.walk(cs, D(repr(qty)), D("Infinity") if cs == Side.BUY else D("0"))
                deepest, covered, _ = core.reach(cs, D(repr(qty)))
                self.assertAlmostEqual(w.filled_qty, float(f), places=12, msg=(vs, qty))
                self.assertAlmostEqual(w.vwap, float(v), places=10, msg=(vs, qty))
                self.assertEqual(D(repr(w.worst_price)), deepest, (vs, qty))                       # the worst marginal price is the reach's deepest level
                self.assertEqual(D(repr(w.filled_qty)), covered, (vs, qty))
                self.assertEqual(CrossVenueArbStrategy._hedge_vwap_view(view, vs, qty).best_bid, w.vwap)   # the entry / quote_validity walk is this walk

    def test_the_hedge_ioc_at_the_oms_cap_fills_what_the_strategy_priced(self):
        view, core = _t1_pair(_T1_BIDS, _T1_ASKS)
        for vs, cs in (("ask", Side.BUY), ("bid", Side.SELL)):
            for qty in (0.5, 2.0, 5.0):
                cap, *_ = _t1_oms_size_aware(core, cs, D(repr(qty)))
                f, v = core.walk(cs, D(repr(qty)), cap)
                self.assertEqual(f, D(repr(qty)), (vs, qty))
                self.assertAlmostEqual(float(v), view.walk(vs, qty).vwap, places=10)

    # was @unittest.expectedFailure (30 Nov); passes since Step 4 P1 put the bound on the price grid (core 38173e9, 2 Dec)
    def test_c3_and_the_oms_cap_agree_at_a_bound_that_lands_on_the_grid(self):
        # FOUND 30 Nov: touch 100.00 (also 80.00, 120.00), 15 bps. Decimal 100.00 x (1 - 0.0015) = 99.85, float 100.0 x (1 - 15/1e4) = 99.85000000000001, so C3's depth_within
        # (arb_strategy.py:797-799) drops the 99.85 level that the OMS cap (hedge_cap_on_grid) includes. C3 says "short" while the IOC at the cap fills in full.
        view, core = _t1_pair({100.00: 1.0, 99.85: 50.0, 99.50: 100.0}, {100.01: 100.0})
        s = _t1_strategy(entry_hedge_depth_check="refuse_short", entry_hedge_depth_cap_bps=15.0)
        cap = hedge_cap_on_grid("sell", D("100.00"), 15.0, _T1_TICK)
        self.assertEqual(core.walk(Side.SELL, D("10"), cap)[0], D("10"))
        self.assertIsNone(s._hedge_depth_at_cap(view, "bid", 10.0))


class Option2B02SizeAboveVisibleDepth(unittest.TestCase):
    def test_the_strategy_never_prices_a_size_the_book_cannot_fill(self):
        view, _ = _t1_pair({100.30: 0.5, 100.29: 2.0}, {100.31: 10.0})
        self.assertIsNone(CrossVenueArbStrategy._hedge_vwap_view(view, "bid", 5.0))
        self.assertTrue(view.walk("bid", 5.0).exhausted)

    def test_quote_validity_never_returns_a_full_fill_edge_for_a_size_above_depth(self):
        books = {"bybit": float_mirror("bybit", "SOLUSDT", {100.20: 10.0}, {100.30: 10.0}, _T1_NOW), "binance": float_mirror("binance", "SOLUSDT", {100.30: 0.5, 100.29: 2.0}, {100.40: 10.0}, _T1_NOW)}
        for rule, want in (("off", (True, None, "hedge_depth_unknown")), ("entry_checks", (False, None, "stale_rule:hedge_depth_short"))):
            s = _t1_strategy(stale_quote_rule=rule, quote_withdraw=True, max_book_age_s=1000.0, max_spread_bps=1000.0)
            self.assertEqual(s.quote_validity("bybit", "buy", 100.20, 5.0, books, _T1_NOW), want, rule)          # off: the quote is KEPT unpriced (v1_18); on: withdrawn

    def test_the_oms_cap_on_a_short_multi_level_book_is_not_flagged_and_the_one_level_book_is(self):
        # B02, hedge cap: with 2+ levels and covered < qty the size-aware cap is the deepest level - slack, with no insufficient-depth flag (only covered_qty in the ledger event);
        # with one level it falls back to touch_slack and is counted (hedge_cap_depth_fallback). The IOC then takes what is there and the OMS tracks the rest (B06).
        _, core2 = _t1_pair({100.30: 0.5, 100.29: 2.0}, {100.31: 10.0})
        cap, binds, covered, n, fallback, deepest = _t1_oms_size_aware(core2, Side.SELL, D("5"))
        self.assertEqual((covered, n, fallback, deepest), (D("2.5"), 2, False, D("100.29")))
        self.assertEqual(core2.walk(Side.SELL, D("5"), cap)[0], D("2.5"))                                 # never more than visible
        _, core1 = _t1_pair({100.30: 0.5}, {100.31: 10.0})
        cap1, _, covered1, n1, fallback1, _ = _t1_oms_size_aware(core1, Side.SELL, D("5"))
        self.assertEqual((covered1, n1, fallback1, cap1), (D("0.5"), 1, True, hedge_cap_on_grid("sell", D("100.30"), 5.0, _T1_TICK)))


class Option2OwnUnrefilledTakes(unittest.TestCase):
    """The view book's overlay mechanism (order_book.py:552-599, 525-538). DORMANT on the session path: the only writer is fill_engine.TakerExecutor (fill_engine.py:127),
    used by backtester.py:693 only; session_replay.py:235 turns own_overlay on for the views but nothing fills them."""

    def overlay_book(self):
        ob = OrderBook("binance", "SOLUSDT", own_overlay=True)
        ob.apply_snapshot([[100.30, 3.0], [100.29, 3.0], [100.28, 3.0]], [[100.40, 10.0]], _T1_NOW)
        ob.consume_overlay("bid", 4.0)
        return ob

    def test_walk_subtracts_our_takes_and_depth_within_does_not(self):
        ob = self.overlay_book()
        self.assertEqual(ob.depth_within("bid", 100.30 - 100.30 * 2.0 / 1e4), 9.0)
        w = ob.walk("bid", 5.0)
        self.assertEqual((w.filled_qty, w.worst_price), (5.0, 100.28))
        self.assertAlmostEqual(w.vwap, (2 * 100.29 + 3 * 100.28) / 5)

    def test_sizing_and_c3_read_depth_within_and_the_edge_reads_the_walk(self):
        ob = self.overlay_book()
        s = _t1_strategy(entry_hedge_depth_check="refuse_short", entry_hedge_depth_cap_bps=15.0)
        self.assertEqual(s._tradeable_depth(ob, "bid", ob.best_bid), 4.5)                       # sized on 9.0 visible, not the 5.0 left to us
        self.assertIsNone(s._hedge_depth_at_cap(ob, "bid", 6.0))                                # C3 admits 6.0 ...
        self.assertIsNone(CrossVenueArbStrategy._hedge_vwap_view(ob, "bid", 6.0))               # ... the edge walk cannot price it

    def test_an_entry_sized_on_depth_within_is_refused_by_its_own_walk(self):
        maker = float_mirror("bybit", "SOLUSDT", {100.10: 10.0}, {100.45: 10.0}, _T1_NOW)
        ob = OrderBook("binance", "SOLUSDT", own_overlay=True)
        ob.apply_snapshot([[100.50, 10.0]], [[100.60, 10.0]], _T1_NOW)
        ob.consume_overlay("bid", 8.0)                                                         # 2.0 left to us; 0.5 x 10 = 5.0 sized
        s = _t1_strategy()
        sig = s._evaluate_maker_taker("bybit", "binance", {"bybit": maker, "binance": ob}, {v: VenueState(v) for v in ("bybit", "binance")}, InventoryBook(), _T1_NOW)
        self.assertIsNone(sig)
        self.assertEqual(s.rejects["no_depth"], 1)                                             # refused (no_depth), never priced as a full fill

    def test_the_session_path_never_fills_the_view_overlay(self):
        import re
        src = Path(__file__).resolve().parent.parent / "src"
        writers = [p for p in (src / "crypto_stat_arb").rglob("*.py") if "crypto_MFT_arb_platform" not in str(p.relative_to(src / "crypto_stat_arb")) and re.search(r"\.consume_overlay\(", p.read_text())]
        self.assertEqual(sorted(p.name for p in writers), ["fill_engine.py"])                  # TakerExecutor only; it is not on the session path
        self.assertNotIn("TakerExecutor", (src / "new_backtest" / "session_replay.py").read_text())


class RoutingModesForTestProfiles(unittest.TestCase):
    """Owner 3 Dec (client proof step 5a, decision (a): "use your recommendations for all three"): a replay of a profile whose lifecycle is TEST may run execution.routing.mode dynamic_role or
    split, labelled "mechanics only, inputs ASSUMED". Every other profile keeps both replay refusals (D3 25 Nov, D4 26 Nov) exactly as before; live sessions are not touched here."""

    NAME = "perp_perp_test_routing_example"

    def cfg(self, mode):
        from types import SimpleNamespace
        return SimpleNamespace(runtime="session", execution=SimpleNamespace(routing_mode=mode))

    def registered(self, life):
        from unittest import mock
        from crypto_stat_arb import config as core_config
        return mock.patch.dict(core_config.PROFILE_LIFECYCLE, {self.NAME: life})

    def test_a_test_profile_may_replay_dynamic_role_and_split_and_is_labelled(self):
        with self.registered("TEST"):
            for mode in ("dynamic_role", "split"):
                refusal, label = sr.replay_routing_mode_check(self.cfg(mode), {"name": self.NAME})
                self.assertIsNone(refusal)
                self.assertEqual(label, {"mode": mode, "profile": self.NAME, "lifecycle": "TEST", "label": "mechanics only, inputs ASSUMED",
                                         "lifted_by": "owner 3 Dec (client proof 5a, decision (a)): TEST profiles only; every other profile and every live session keep the D3/D4 rule"})

    def test_every_other_profile_keeps_both_refusals(self):
        for life in ("CANDIDATE", "ARCHIVED", "FROZEN_BASELINE", "OUT_OF_SCOPE", None):
            for mode, text in (("dynamic_role", "dynamic_role: refused in a replay"), ("split", "split: refused in a replay")):
                with self.subTest(life=life, mode=mode):
                    if life is None:                                          # an unregistered name (a plain config) is not TEST either
                        refusal, label = sr.replay_routing_mode_check(self.cfg(mode), {"name": "not_registered_anywhere"})
                    else:
                        with self.registered(life):
                            refusal, label = sr.replay_routing_mode_check(self.cfg(mode), {"name": self.NAME})
                    self.assertIn(text, refusal)
                    self.assertIsNone(label)
        with self.assertRaisesRegex(ValueError, "split: refused in a replay"):
            sr.SessionReplay(self.cfg("split"), {"name": "perp_perp_maker_taker_v1_19"})
        with self.assertRaisesRegex(ValueError, "dynamic_role: refused in a replay"):
            sr.SessionReplay(self.cfg("dynamic_role"), {})

    def test_fixed_and_shadow_are_unchanged_for_every_lifecycle(self):
        for life in ("TEST", "CANDIDATE"):
            with self.registered(life):
                for mode in ("fixed", "shadow"):
                    self.assertEqual(sr.replay_routing_mode_check(self.cfg(mode), {"name": self.NAME}), (None, None))

    def test_a_test_profile_gets_past_the_refusal_in_the_replay_itself(self):
        with self.registered("TEST"):
            try:
                sr.SessionReplay(self.cfg("split"), {"name": self.NAME})
            except Exception as exc:                                          # the bare test config fails later (it has no venues); what matters is that it is not the refusal
                self.assertNotIn("refused in a replay", str(exc))


class SorPart2ParentExecutor(unittest.TestCase):
    """SOR AND DESK ORDER (owner 5 Dec) part 2: the parent is worked by the existing schedule, split and residual rules (no new component)."""

    def test_parent_schedule_child_size_is_the_smallest_cap_and_stops_at_expiry(self):
        from crypto_stat_arb.ems.venue_selector import hedge_schedule
        caps = {"band": 250.0, "venue_max": 1000.0, "margin_room": 900.0, "printed_volume": 1500.0, "depth_in_cap": 4000.0}   # 10% of prints = 150 binds
        self.assertEqual(hedge_schedule(500.0, "parent", lot=0.1, child_caps=caps, chunk_interval_s=10.0, horizon_s=100.0), [(0.0, 150.0), (10.0, 150.0), (20.0, 150.0), (30.0, 50.0)])
        self.assertEqual(hedge_schedule(500.0, "parent", lot=0.1, child_caps=caps, chunk_interval_s=10.0, horizon_s=15.0), [(0.0, 150.0), (10.0, 150.0)])   # 200 left at expiry: the remainder
        self.assertEqual(hedge_schedule(500.0, "parent", lot=0.1, min_qty=200.0, child_caps=caps, chunk_interval_s=10.0, horizon_s=100.0), [])          # below the band floor: no child
        with self.assertRaises(ValueError):
            hedge_schedule(500.0, "parent", lot=0.1, child_caps={"foo": 1.0}, chunk_interval_s=1.0, horizon_s=1.0)

    def test_start_checks_entry_only(self):
        from crypto_stat_arb.ems.venue_selector import schedule_refusal
        self.assertIn("BELOW_BUSINESS_MINIMUM", schedule_refusal(None, purpose="entry", notional_usd=19_999.0))
        self.assertIn("PARTICIPATION_INFEASIBLE", schedule_refusal(None, purpose="entry", notional_usd=1e6, participation_qty=10.0, requested_qty=11.0))
        for p in ("hedge", "exit", "residual"):
            self.assertIsNone(schedule_refusal(None, purpose=p, notional_usd=1.0, participation_qty=10.0, requested_qty=1e9))
        self.assertIsNone(schedule_refusal(None, purpose="entry", notional_usd=20_000.0, participation_qty=10.0, requested_qty=10.0))
        self.assertIsNotNone(schedule_refusal([(0.0, 1.0), (9.0, 1.0)], round_trip_s=1.0, residual_clock_s=5.0, breaker_net_exposure_s=None))   # the old rule unchanged

    def test_split_walk_cost_orders_by_the_walk_not_the_touch(self):
        from crypto_stat_arb.ems.venue_selector import TakerVenue, split_hedge
        # buy 5: A has the best touch (1 at 100, 1 at 103), B 2 at 100.5. The books place 4 (A 2, B 2); the 1 they cannot place goes to the first venue of the order:
        # the touch says A (100), the book walk at the child's size says B (A alone averages 101.5, B 100.5)
        a = TakerVenue("A", True, 0.0, ((100.0, 1.0), (103.0, 1.0)))
        b = TakerVenue("B", True, 0.0, ((100.5, 2.0),))
        rules = {"A": (1.0, 1.0, 0.0), "B": (1.0, 1.0, 0.0)}
        touch = split_hedge("M", "X", "buy", 5.0, [a, b], {"A": "X", "B": "X"}, rules)
        walk = split_hedge("M", "X", "buy", 5.0, [a, b], {"A": "X", "B": "X"}, rules, walk_cost=True)
        self.assertEqual((touch["pieces"], walk["pieces"]), ({"A": 3.0, "B": 2.0}, {"A": 2.0, "B": 3.0}))

    def test_one_residual_ledger_per_parent(self):
        from crypto_stat_arb.oms import OMS
        from crypto_stat_arb.models import PlanState
        recs = []
        plan = lambda pid, res, since: SimpleNamespace(parent_id=pid, state=PlanState.HEDGE_UNWIND, residual_base=D(res), residual_since_ts_ns=since)
        fake = SimpleNamespace(residual_policy=SimpleNamespace(parent_max_residual_base=D("1.0"), parent_hedge_deadline_ns=5_000_000_000),
                               parent_of_plan={"p1": "PAR", "p2": "PAR", "p3": "OTHER"}, plans={"p1": plan("p1", "0.6", 0), "p2": plan("p2", "-0.6", 0), "p3": plan("p3", "0.9", 0)},
                               _parent_residual_breach={}, ledger=SimpleNamespace(record=lambda name, ts, **kw: recs.append((name, kw.get("parent_order"), kw.get("kind")))),
                               alert_context=lambda now, plan_ids=None: {"pending_hedge_qty": "0", "oldest_exposure_age_s": None, "execution_blocked_reason": ""})
        OMS._check_parent_residuals(fake, 1_000_000_000)                    # PAR: 0.6 + 0.6 = 1.2 > 1.0 (each plan alone is under it)
        self.assertEqual(recs, [("PARENT_RESIDUAL_BREACH", "PAR", "PARENT_MAX_RESIDUAL")])
        fake.plans["p2"].residual_base = D("0")
        OMS._check_parent_residuals(fake, 6_000_000_000)                    # PAR clears the size rule, OTHER and PAR are past the 5 s hedge deadline
        self.assertEqual(sorted(fake._parent_residual_breach.items()), [("OTHER", "PARENT_HEDGE_DEADLINE"), ("PAR", "PARENT_HEDGE_DEADLINE")])

    def test_observer_refuses_packages_outside_the_parent(self):
        from crypto_stat_arb.ems.config import ExecutionConfig
        from crypto_stat_arb.ems.layer import ExecutionLayer, IntentObserver
        from crypto_stat_arb.ems.intent import Role
        obs = IntentObserver(ExecutionLayer(ExecutionConfig(risk_reservation="off"), instrument="SOLUSDT"))
        obs.parent_mode = True
        leg = lambda side, q: SimpleNamespace(post_only=True, side=SimpleNamespace(value=side), quantity=q, venue="BYBIT", instrument_id="SOLUSDT", limit_price=200, order_id=f"o-{side}-{q}", intent_id="")
        pkg = lambda side, q: SimpleNamespace(parent_id=f"plan-{side}-{q}", children=[leg(side, q)], opportunity=None)
        self.assertTrue(obs.admit(pkg("BUY", 1.0), 1.0).startswith("PARENT_NOT_OPEN"))
        p = obs.layer.open_intent(role=Role.PRIMARY, side="buy", qty=150.0, venues=("BYBIT",), worst_price=201.0, now=1.0, signal_id=0, deadline_ts=50.0,
                                  sor={"is_parent": True, "purpose": "entry", "start_check": {"mid": 200.0}})
        obs.parent_order = p.intent_id
        self.assertTrue(obs.admit(pkg("SELL", 1.0), 2.0).startswith("PARENT_OTHER_DIRECTION"))
        self.assertTrue(obs.admit(pkg("BUY", 151.0), 2.0).startswith("PARENT_REMAINING"))
        self.assertIsNone(obs.admit(pkg("BUY", 100.0), 2.0))
        self.assertIsNone(obs.plan_opened(pkg("BUY", 100.0), 2.0))
        self.assertEqual(obs.plan_parent, {"plan-BUY-100.0": p.intent_id})
        self.assertTrue(obs.admit(pkg("BUY", 60.0), 3.0).startswith("PARENT_REMAINING"))           # 100 working: 50 left
        self.assertTrue(obs.admit(pkg("BUY", 10.0), 51.0).startswith("PARENT_EXPIRED"))


class SorPart3SpotBorrow(unittest.TestCase):
    """SOR AND DESK ORDER (owner 5 Dec) part 3: borrow interest and funding in the existing route cost terms; the parent's inventory or loan confirmed through the existing engines."""

    def _fake(self, product="LINEAR_PERP", predicted=None, realized=(), borrow_line=None):
        from crypto_stat_arb.funding import FundingRate
        spec = SimpleNamespace(interval_ns=8 * 3600 * 10**9)
        rates = SimpleNamespace(predicted=predicted or {}, realized={(r.venue, r.instrument_id, r.funding_ts_ns): r for r in realized})
        return SimpleNamespace(cfg=SimpleNamespace(sor={"route_financing": {"holding_s": 8 * 3600}}, instruments=SimpleNamespace(get=lambda v, i, t: SimpleNamespace(product_type=product))),
                               funding=SimpleNamespace(specs={("A", "SOL"): spec, ("B", "SOL"): spec}, rates=rates),
                               borrow=SimpleNamespace(lines={("B", "SOL"): borrow_line} if borrow_line else {}), ledger=SimpleNamespace(asset_resolver=lambda v, i: ("SOL", "USDT")))

    def test_funding_uses_only_rates_known_at_the_decision(self):
        from crypto_stat_arb.funding import FundingRate
        from crypto_stat_arb.session import TradingSession
        past = FundingRate("A", "SOL", 100, D("0.0001"))
        future = FundingRate("A", "SOL", 10**12, D("0.01"))                    # settles after the decision: never read
        b = FundingRate("B", "SOL", 50, D("-0.0002"))
        f = TradingSession._route_financing_bps(self._fake(realized=(past, future, b)), "A", "B", "buy", "SOL", 10**9)
        self.assertAlmostEqual(f["funding_bps"], (0.0001 - (-0.0002)) * 1e4)    # long A pays +1 bp, short B pays -(-2) bp, over one interval
        self.assertEqual(f["borrow_bps"], 0.0)                                   # perp legs: no borrow
        self.assertIsNone(TradingSession._route_financing_bps(self._fake(realized=(past,)), "A", "B", "buy", "SOL", 10**9)["funding_bps"])   # B has no rate yet

    def test_spot_short_leg_pays_its_borrow_line(self):
        from crypto_stat_arb.session import TradingSession
        line = SimpleNamespace(rate_at=lambda t: D("0.00001"), interval_ns=3600 * 10**9)
        f = TradingSession._route_financing_bps(self._fake(product="SPOT", borrow_line=line), "A", "B", "buy", "SOL", 10**9)
        self.assertAlmostEqual(f["borrow_bps"], 0.00001 * 8 * 1e4)              # 8 h at 0.1 bp per hour
        self.assertIsNone(TradingSession._route_financing_bps(self._fake(product="SPOT"), "A", "B", "buy", "SOL", 10**9)["borrow_bps"])

    def test_borrow_term_listed_only_when_given(self):
        from crypto_stat_arb.ems.venue_selector import RouteCost, route_score
        self.assertNotIn("borrow_bps", route_score(RouteCost("A", "B", {"maker_bps": 1.0}))["not_evaluable"])
        self.assertIn("borrow_bps", route_score(RouteCost("A", "B", {"maker_bps": 1.0, "borrow_bps": None}))["not_evaluable"])
        self.assertEqual(route_score(RouteCost("A", "B", {"maker_bps": 1.0, "borrow_bps": 0.5}))["total_bps"], 1.5)

    def test_parent_inventory_or_borrow_must_be_confirmed(self):
        from crypto_stat_arb.borrow import BorrowUnavailable
        from crypto_stat_arb.session import TradingSession

        def require(v, a, q, reserved):
            if q > 5:
                raise BorrowUnavailable(v, a, "LIMIT_EXHAUSTED")
        fake = SimpleNamespace(risk=SimpleNamespace(held_base=lambda v: D("3"), reserved_borrow={}), borrow=SimpleNamespace(require=require))
        r = lambda inv, q: TradingSession._sor_inventory_refusal(fake, inv, q, 0)
        self.assertEqual(r({"kind": "inventory", "venue": "B"}, 3.0), "")
        self.assertTrue(r({"kind": "inventory", "venue": "B"}, 4.0).startswith("NO_CONFIRMED_INVENTORY"))
        self.assertEqual(r({"kind": "borrow", "venue": "B", "asset": "SOL"}, 5.0), "")
        self.assertTrue(r({"kind": "borrow", "venue": "B", "asset": "SOL"}, 6.0).startswith("NO_CONFIRMED_BORROW"))


class SorPart4MarginCapital(unittest.TestCase):
    """SOR AND DESK ORDER (owner 5 Dec) part 4: plan at 50% initial-margin use incl. pending fills, pause above 60%, brackets re-read before a parent, venue budget drift (report only)."""

    def _sched(self):
        from crypto_stat_arb.margin import RiskTier, TierSchedule
        return TierSchedule((RiskTier(D("100000"), D("0.005"), D("0.1")), RiskTier(D("1000000"), D("0.01"), D("0.2"))))

    def test_im_use_counts_pending_fills_and_the_room_stops_at_the_plan(self):
        from crypto_stat_arb.margin import initial_margin_use, margin_room_base
        s = self._sched()
        self.assertEqual(initial_margin_use(s, D("50000"), D("0"), D("10000")), D("0.5"))                  # 10% of 50k / 10k
        self.assertEqual(initial_margin_use(s, D("50000"), D("50000"), D("10000")), D("1"))                # the resting quotes filling double it
        self.assertIsNone(initial_margin_use(s, D("2000000"), D("0"), D("10000")))                         # past the last tier: not evaluable
        room = margin_room_base(s, D("20000"), D("0"), D("10000"), D("200"), D("0.5"))                     # 10% tier: 50k notional allowed, 30k left = 150 base
        self.assertEqual(room, D("150"))
        self.assertEqual(margin_room_base(s, D("60000"), D("0"), D("10000"), D("200"), D("0.5")), D("0"))  # already above the plan

    def test_budget_drift_report(self):
        from crypto_stat_arb.margin import venue_budget_drift
        budgets = {"BINANCE": 0.4, "BYBIT": 0.3, "OKX": 0.2, "RESERVE": 0.1}                             # the reserve row has no venue: renormalised over the three
        nav = {"BINANCE": D("44"), "BYBIT": D("33"), "OKX": D("23")}
        self.assertEqual(venue_budget_drift(nav, budgets), {})
        drift = venue_budget_drift({"BINANCE": D("50"), "BYBIT": D("30"), "OKX": D("20")}, budgets)     # targets 44.4 / 33.3 / 22.2: only Binance is more than 5 points off
        self.assertEqual(sorted(drift), ["BINANCE"])
        self.assertAlmostEqual(drift["BINANCE"]["drift_points"], 50 - 400 / 9, places=3)

    def test_brackets_reread_before_a_parent(self):
        from crypto_stat_arb.session import TradingSession
        recs = []
        s = self._sched()
        fake = SimpleNamespace(account_tier_readers=None, ledger=SimpleNamespace(record=lambda n, t, **kw: recs.append((n, kw))), cfg=SimpleNamespace(instrument_id="SOLUSDT"),
                               margin_config=SimpleNamespace(venues={"BYBIT": SimpleNamespace(tiers={"SOLUSDT": s})}))
        self.assertEqual(TradingSession._sor_bracket_refusal(fake, ("BYBIT",), 1), "")
        self.assertEqual(recs[-1][0], "PARENT_BRACKETS_NOT_REREAD")
        import crypto_stat_arb.margin as m
        orig = m.read_account_tiers
        try:
            fake.account_tier_readers = {"BYBIT": object()}
            m.read_account_tiers = lambda r, v, i: {"BYBIT": s}
            self.assertEqual(TradingSession._sor_bracket_refusal(fake, ("BYBIT",), 1), "")
            from crypto_stat_arb.margin import RiskTier, TierSchedule
            m.read_account_tiers = lambda r, v, i: {"BYBIT": TierSchedule((RiskTier(D("50000"), D("0.005"), D("0.1")),))}
            self.assertTrue(TradingSession._sor_bracket_refusal(fake, ("BYBIT",), 1).startswith("BRACKETS_CHANGED"))
        finally:
            m.read_account_tiers = orig

    def test_margin_room_caps_an_increment(self):
        from crypto_stat_arb.ems.config import ExecutionConfig
        from crypto_stat_arb.ems.layer import ExecutionLayer, IntentObserver
        from crypto_stat_arb.ems.intent import Role
        obs = IntentObserver(ExecutionLayer(ExecutionConfig(risk_reservation="off"), instrument="SOLUSDT"))
        obs.parent_mode = True
        p = obs.layer.open_intent(role=Role.PRIMARY, side="buy", qty=500.0, venues=("BYBIT",), worst_price=201.0, now=1.0, signal_id=0, sor={"is_parent": True, "purpose": "entry"})
        obs.parent_order = p.intent_id
        obs.child_caps["margin_room"] = 40.0
        leg = SimpleNamespace(post_only=True, side=SimpleNamespace(value="BUY"), quantity=50.0, venue="BYBIT", instrument_id="SOLUSDT", limit_price=200, order_id="o", intent_id="")
        self.assertTrue(obs.admit(SimpleNamespace(parent_id="x", children=[leg], opportunity=None), 2.0).startswith("PARENT_CHILD_CAP: increment 50 > margin_room 40"))


class SorPart7TwapVwap(unittest.TestCase):
    """SOR AND DESK ORDER (owner 5 Dec) part 7: twap and vwap as two more modes of hedge_schedule; never past the signal's expiry."""

    def test_twap_equal_pieces_inside_the_expiry(self):
        from crypto_stat_arb.ems.venue_selector import hedge_schedule
        self.assertEqual(hedge_schedule(1.0, "twap", lot=0.01, slices=4, horizon_s=60.0), [(0.0, 0.25), (15.0, 0.25), (30.0, 0.25), (45.0, 0.25)])
        sched = hedge_schedule(1.0, "twap", lot=0.01, slices=4, horizon_s=60.0, expiry_s=20.0)          # the signal expires at 20 s: the whole schedule fits inside it
        self.assertEqual(sched, [(0.0, 0.25), (5.0, 0.25), (10.0, 0.25), (15.0, 0.25)])
        self.assertTrue(max(o for o, _ in sched) < 20.0)

    def test_vwap_pieces_start_on_the_utc_bucket_boundaries(self):
        """Owner 6 Dec (rethink, Ariel 7.2): the profile and the live cap use UTC buckets; a parent that starts 120 s into a 300 s bucket gets its pieces at 0, 180 and 480 s (the bucket starts),
        the first and last buckets weighted by the part inside the 600 s window (180/300 and 120/300). Without bucket_s the old spacing (i * H / n) is unchanged."""
        from crypto_stat_arb.ems.venue_selector import hedge_schedule
        sched = hedge_schedule(10.0, "vwap", lot=0.01, horizon_s=600.0, volume_profile=[1.0, 1.0, 1.0], bucket_s=300.0, phase_s=120.0)
        self.assertEqual([o for o, _ in sched], [0.0, 180.0, 480.0])
        w = [0.6, 1.0, 0.4]
        self.assertEqual([q for _, q in sched], [round(10.0 * x / sum(w), 2) for x in w])
        self.assertAlmostEqual(sum(q for _, q in sched), 10.0)
        self.assertEqual([o for o, _ in hedge_schedule(10.0, "vwap", lot=0.01, horizon_s=600.0, volume_profile=[1.0, 1.0, 1.0])], [0.0, 200.0, 400.0])
        self.assertEqual([o for o, _ in hedge_schedule(10.0, "vwap", lot=0.01, horizon_s=600.0, volume_profile=[1.0, 1.0], bucket_s=300.0, phase_s=0.0)], [0.0, 300.0])
        with self.assertRaises(ValueError):
            hedge_schedule(10.0, "vwap", lot=0.01, horizon_s=600.0, volume_profile=[1.0, 1.0], bucket_s=300.0, phase_s=120.0)      # 120 + 600 s touches 3 buckets, 2 shares given

    def test_vwap_follows_the_profile_and_sums_exactly(self):
        from crypto_stat_arb.ems.venue_selector import hedge_schedule
        sched = hedge_schedule(1.0, "vwap", lot=0.01, horizon_s=30.0, volume_profile=[1.0, 0.0, 3.0])
        self.assertEqual(sched, [(0.0, 0.25), (20.0, 0.75)])                                              # the empty bucket gets no piece
        self.assertAlmostEqual(sum(q for _, q in hedge_schedule(1.0, "vwap", lot=0.01, horizon_s=30.0, volume_profile=[1, 1, 1])), 1.0)
        with self.assertRaises(ValueError):
            hedge_schedule(1.0, "vwap", lot=0.01, horizon_s=30.0, volume_profile=[0.0])


class SorPart7Fix(unittest.TestCase):
    """Owner 5 Dec answers: part 7 fix (D3 jitter, D4 urgency, D5 profile, D6 live cap, D7 report after final states, D13 algo field, E2 alert fields), D11 hold at admission, D12 caps at admission."""

    def test_step8b_start_after_s_moves_the_lookback_into_the_recording(self):
        from crypto_stat_arb.session import TradingSession
        trade = lambda q: SimpleNamespace(venue="BYBIT", quantity=q)
        def fake(after_ns):
            f = SimpleNamespace(_sor_parent_cfg={}, _sor_parent_state="waiting", _sor_first_ns=None, _sor_volume=0.0, _sor_anchor_ns=None, cfg=SimpleNamespace(venues=("BYBIT",)))
            if after_ns is not None:
                f._sor_start_after_ns = after_ns
            return f
        t0 = 1_000_000_000_000
        for after in (None, 0):                                              # absent or 0: the first print starts the lookback and every print counts (unchanged)
            f = fake(after)
            for k, q in enumerate((1.0, 2.0, 3.0)):
                TradingSession.sor_note_trade(f, trade(q), t0 + k * 10**9)
            self.assertEqual((f._sor_first_ns, f._sor_volume), (t0, 6.0))
        f = fake(int(600e9))                                                 # a window 600 s into the recording
        TradingSession.sor_note_trade(f, trade(1.0), t0)                     # the anchor: ignored
        TradingSession.sor_note_trade(f, trade(2.0), t0 + int(599.9e9))      # still before the window: ignored
        self.assertEqual((f._sor_anchor_ns, f._sor_first_ns, f._sor_volume), (t0, None, 0.0))
        TradingSession.sor_note_trade(f, trade(3.0), t0 + int(600e9))        # the window starts: the lookback starts here
        TradingSession.sor_note_trade(f, trade(4.0), t0 + int(700e9))
        self.assertEqual((f._sor_first_ns, f._sor_volume), (t0 + int(600e9), 7.0))

    def test_step11_fair_value_is_the_net_of_fee_consolidated_mid(self):
        from crypto_stat_arb.ems.venue_selector import fair_value_signal
        # hand calculation: BYBIT 99.9/100.1 at 5.5 bps taker, BINANCE 100.0/100.2 at 4.0 bps
        #   net bids: 99.9 x (1 - 0.00055) = 99.845055; 100.0 x (1 - 0.0004) = 99.96  -> 99.96
        #   net asks: 100.1 x 1.00055 = 100.155055; 100.2 x 1.0004 = 100.24008     -> 100.155055
        #   fair value = (99.96 + 100.155055) / 2 = 100.0575275; BYBIT mid 100.0 -> signal = (100.0 - 100.0575275) / 100.0575275 x 1e4 = -5.749442...
        r = fair_value_signal({"BYBIT": (99.9, 100.1), "BINANCE": (100.0, 100.2)}, "BYBIT", {"BYBIT": 5.5, "BINANCE": 4.0})
        self.assertAlmostEqual(r["net_bid"], 99.96, places=9)
        self.assertAlmostEqual(r["net_ask"], 100.155055, places=9)
        self.assertAlmostEqual(r["fair_value"], 100.0575275, places=9)
        self.assertAlmostEqual(r["signal_bps"], (100.0 - 100.0575275) / 100.0575275 * 1e4, places=9)
        self.assertEqual(r["venues"], ["BINANCE", "BYBIT"])
        self.assertIsNone(fair_value_signal({"BINANCE": (100.0, 100.2)}, "BYBIT", {"BINANCE": 4.0}))               # no maker venue book: unknown, never zero
        self.assertIsNone(fair_value_signal({"BYBIT": (100.2, 100.0)}, "BYBIT", {"BYBIT": 5.5}))                   # crossed: not eligible

    def test_step11_rule_posts_only_when_the_signal_favours_waiting_and_resting_is_cheaper(self):
        from crypto_stat_arb.ems.venue_selector import passive_seek_choice
        kw = dict(side="buy", time_left_s=600.0, deadline_s=60.0, favour_bps=0.0, fill_prob=0.5, c_passive_bps=-2.0, c_take_bps=4.0, c_wait_bps=0.5)
        # E[C_rest] = 0.5 x -2 + 0.5 x 4 + 0.5 = 1.5 < 4
        r = passive_seek_choice(urgency="on_schedule", signal_bps=1.0, **kw)
        self.assertEqual((r["action"], r["why"]), ("POST", "SIGNAL_FAVOURS_WAITING"))
        self.assertAlmostEqual(r["e_rest_bps"], 1.5, places=12)
        self.assertEqual(passive_seek_choice(urgency="on_schedule", signal_bps=-1.0, **kw)["why"], "SIGNAL_AGAINST_WAITING")      # a buy on a cheap venue: take
        self.assertEqual(passive_seek_choice(urgency="on_schedule", signal_bps=-1.0, **{**kw, "side": "sell"})["action"], "POST")   # a sell on a cheap venue: wait
        self.assertEqual(passive_seek_choice(urgency="behind", signal_bps=1.0, **kw)["why"], "BEHIND_SCHEDULE")
        self.assertEqual(passive_seek_choice(urgency="on_schedule", signal_bps=1.0, **{**kw, "time_left_s": 30.0})["why"], "NEAR_DEADLINE")
        self.assertEqual(passive_seek_choice(urgency="ahead", signal_bps=1.0, **kw)["action"], "NONE")
        r = passive_seek_choice(urgency="on_schedule", signal_bps=1.0, **{**kw, "fill_prob": 0.0, "c_wait_bps": 0.0})   # E[C_rest] = C_take: not cheaper
        self.assertEqual(r["why"], "REST_COSTS_MORE")

    def test_step11_shadow_row_records_and_sends_nothing(self):
        from decimal import Decimal
        from crypto_stat_arb.models import BookState
        from crypto_stat_arb.session import TradingSession
        rows = []
        book = lambda b, a: SimpleNamespace(bids={Decimal(str(b)): 1}, asks={Decimal(str(a)): 1}, best_bid=Decimal(str(b)), best_ask=Decimal(str(a)), state=BookState.VALID)
        rates = {("BYBIT", "taker"): 5.5, ("BYBIT", "maker"): 0.0, ("BINANCE", "taker"): 4.0}
        fees = SimpleNamespace(raw_rate_bps=lambda v, i, liq, ts: Decimal(str(rates[(v, liq.value.lower())])))
        f = SimpleNamespace(_sor_algo={"maker_venue": "BYBIT", "hedge_venue": "BINANCE", "behind_ioc": True,
                                       "passive_seek": {"mode": "shadow", "fill_prob": 0.5, "wait_cost_bps": 0.0, "favour_bps": 0.0, "deadline_s": 60.0}},
                            _sor_parent_cfg={}, cfg=SimpleNamespace(instrument_id="SOL", venues=("BYBIT", "BINANCE"), instruments=SimpleNamespace(fee_schedule=fees)),
                            books={("BYBIT", "SOL"): book(100.1, 100.3), ("BINANCE", "SOL"): book(100.0, 100.2)},
                            ledger=SimpleNamespace(record=lambda kind, ts, **kw: rows.append((kind, kw))))
        it = SimpleNamespace(intent_id="P1", side="buy", deadline_ts=10_000.0)
        TradingSession._sor_passive_shadow(f, it, int(1_000e9), "on_schedule", 3, 10.0)
        kind, r = rows[0]
        self.assertEqual((kind, r["actual_tactic"], r["slice"]), ("PARENT_PASSIVE_SHADOW", "PASSIVE", 3))
        fv = (max(100.1 * (1 - 5.5e-4), 100.0 * (1 - 4e-4)) + min(100.3 * (1 + 5.5e-4), 100.2 * (1 + 4e-4))) / 2
        self.assertAlmostEqual(r["fair_value"], round(fv, 9), places=9)
        self.assertAlmostEqual(r["c_take_bps"], round((100.3 * (1 + 5.5e-4) - fv) / fv * 1e4, 6), places=6)
        self.assertAlmostEqual(r["c_passive_bps"], round((100.1 - fv) / fv * 1e4, 6), places=6)
        self.assertEqual(r["would"], "POST")                                 # BYBIT mid 100.2 is above the fair value (rich for a buyer) and resting is cheaper
        self.assertTrue(r["agrees"])
        self.assertIn("UNVALIDATED", r["label"])
        f.books.pop(("BYBIT", "SOL"))
        TradingSession._sor_passive_shadow(f, it, int(1_000e9), "behind", 4, 10.0)
        self.assertEqual((rows[1][1]["would"], rows[1][1]["actual_tactic"]), ("UNKNOWN", "IOC_CAPPED"))

    def test_twap_jitter_bounds_exact_sum_and_seeded(self):
        from crypto_stat_arb.ems.venue_selector import hedge_schedule
        plain = hedge_schedule(120.0, "twap", lot=0.1, slices=12, horizon_s=3600.0)
        self.assertEqual(plain, hedge_schedule(120.0, "twap", lot=0.1, slices=12, horizon_s=3600.0, time_jitter=0.3))      # no seed: unchanged
        a = hedge_schedule(120.0, "twap", lot=0.1, slices=12, horizon_s=3600.0, jitter_seed=7)
        self.assertEqual(a, hedge_schedule(120.0, "twap", lot=0.1, slices=12, horizon_s=3600.0, jitter_seed=7))             # same seed, same schedule (replay = live)
        self.assertNotEqual(a, hedge_schedule(120.0, "twap", lot=0.1, slices=12, horizon_s=3600.0, jitter_seed=8))
        self.assertAlmostEqual(sum(q for _, q in a), 120.0, places=9)
        self.assertEqual(a[0][0], 0.0)
        for i, (o, q) in enumerate(a):
            self.assertLessEqual(abs(o - i * 300.0), 0.2 * 300.0 + 1e-6)                                                  # time within +-20% of one interval
            self.assertLessEqual(abs(q - 10.0), 1.0 + 0.1 + 1e-9)                                                         # size within +-10% (plus one lot of rounding)
            self.assertTrue(0.0 <= o < 3600.0)
        self.assertEqual([o for o, _ in a], sorted(o for o, _ in a))
        import random
        random.seed(1); before = random.random(); random.seed(1)
        hedge_schedule(120.0, "twap", lot=0.1, slices=12, horizon_s=3600.0, jitter_seed=7)
        self.assertEqual(random.random(), before)                                                                       # the module's random is untouched

    def test_schedule_urgency(self):
        from crypto_stat_arb.ems.venue_selector import schedule_urgency
        sched = [(0.0, 10.0), (300.0, 10.0), (600.0, 10.0)]
        self.assertEqual(schedule_urgency(sched, 0.0, 0.0), "on_schedule")             # 10 due, 0 filled: one slice short at most
        self.assertEqual(schedule_urgency(sched, 300.0, 5.0), "behind")                # 20 due, 15 short > one slice (10)
        self.assertEqual(schedule_urgency(sched, 300.0, 10.0), "on_schedule")          # 10 short = one slice
        self.assertEqual(schedule_urgency(sched, 300.0, 9.0), "behind")                # 11 short: more than one slice
        self.assertEqual(schedule_urgency(sched, 299.0, 15.0), "ahead")                # 10 due, 15 filled

    def test_volume_profile_keeps_funding_buckets_apart(self):
        from crypto_stat_arb.ems.venue_selector import volume_profile
        day = 86400
        prof = volume_profile([(3 * day + 10, 5.0), (3 * day + 400, 15.0), (4 * day + 28800 + 5, 30.0)], 300.0, funding_times_s=(28800,))
        self.assertEqual((prof["days"], prof["funding_buckets"], len(prof["shares"])), (2, [96], 288))
        self.assertAlmostEqual(sum(prof["shares"]), 1.0)
        self.assertEqual((prof["shares"][0], prof["shares"][1], prof["shares"][96]), (0.1, 0.3, 0.6))
        with self.assertRaises(ValueError):
            volume_profile([], 300.0)
        with self.assertRaises(ValueError):
            volume_profile([(0, 1.0)], 7.0)

    def _obs(self, reservation="off", limits=None, base=None):
        from crypto_stat_arb.ems.config import ExecutionConfig
        from crypto_stat_arb.ems.layer import ExecutionLayer, IntentObserver
        obs = IntentObserver(ExecutionLayer(ExecutionConfig(risk_reservation=reservation), instrument="SOLUSDT"))
        if limits is not None:
            obs.layer.set_risk(lambda: limits, lambda: dict(base or {}))
        obs.parent_mode = True
        return obs

    @staticmethod
    def _pkg(side, q, venue="BYBIT"):
        leg = SimpleNamespace(post_only=True, side=SimpleNamespace(value=side), quantity=q, venue=venue, instrument_id="SOLUSDT", limit_price=200, order_id=f"o-{side}-{q}-{venue}", intent_id="")
        return SimpleNamespace(parent_id=f"plan-{side}-{q}-{venue}", children=[leg], opportunity=None)

    def _parent(self, obs, qty=150.0, sor=None, side="buy"):
        from crypto_stat_arb.ems.intent import Role
        p = obs.layer.open_intent(role=Role.PRIMARY, side=side, qty=qty, venues=("BYBIT",), worst_price=201.0, now=1.0, signal_id=0, deadline_ts=5000.0,
                                  sor={"is_parent": True, "purpose": "entry", "start_check": {"mid": 200.0}, **(sor or {})})
        obs.parent_order = p.intent_id
        return p

    def test_pacing_ahead_pauses_and_the_live_volume_cap_binds(self):
        obs = self._obs()
        p = self._parent(obs, sor={"algo": {"name": "twap", "slices": 3}})
        self.assertEqual(p.as_record()["algo"], {"name": "twap", "slices": 3})                                      # D13: on the parent record
        obs.schedule, obs.schedule_t0 = [(0.0, 50.0), (300.0, 50.0), (600.0, 50.0)], 1.0
        p.filled_qty = 60.0                                                                                       # 50 due at 1 s: ahead
        self.assertTrue(obs.admit(self._pkg("BUY", 10.0), 2.0).startswith("PARENT_AHEAD_OF_SCHEDULE"))
        p.filled_qty = 0.0
        obs.live_cap = {"share": 0.05, "bucket_s": 300.0, "bucket": 0, "volume": 400.0, "sent": 0.0}            # 5% of 400 = 20
        self.assertTrue(obs.admit(self._pkg("BUY", 25.0), 2.0).startswith("PARENT_LIVE_VOLUME_CAP"))
        self.assertIsNone(obs.admit(self._pkg("BUY", 15.0), 2.0))
        self.assertEqual(obs.live_cap["sent"], 15.0)
        self.assertTrue(obs.admit(self._pkg("BUY", 10.0, venue="OKX"), 2.0).startswith("PARENT_LIVE_VOLUME_CAP"))   # 5 left in the bucket

    def test_d11_hold_blocks_others_not_its_own_increments_and_ends_with_the_parent(self):
        from crypto_stat_arb.ems.risk import RiskLimits
        from crypto_stat_arb.ems.intent import Role, RiskRefused
        obs = self._obs("enforce", RiskLimits(venue_cap=1000.0, net_ceiling=160.0), {})
        p = self._parent(obs, qty=150.0, sor={"reserve_at_admission": True})
        key = "parent-hold:" + p.intent_id
        self.assertEqual(obs.layer.reservations.held[key].remaining, 150.0)
        self.assertNotIn("reserve_at_admission", p.as_record())
        self.assertIsNone(obs.admit(self._pkg("BUY", 100.0), 2.0))                       # its own increment: the hold steps aside (net 0 + 150 hold + 100 would breach 160 otherwise)
        with self.assertRaises(RiskRefused):                                              # a foreign buy of 20: 150 held + 20 > 160
            obs.layer.open_intent(role=Role.PRIMARY, side="buy", qty=20.0, venues=("OKX",), worst_price=201.0, now=2.0, signal_id=9)
        inc = obs.layer.open_intent(role=Role.PRIMARY, side="buy", qty=100.0, venues=("BYBIT",), worst_price=201.0, now=2.0, signal_id=1, sor={"parent_order": p.intent_id})
        self.assertEqual(obs.layer.reservations.held[key].remaining, 50.0)               # qty - filled - working = 150 - 0 - 100
        from crypto_stat_arb.ems.intent import IntentState
        obs.layer._move(inc, IntentState.WORKING, 2.5, "sent")                            # as child_sent would
        obs.layer.note_filled(inc, 40.0, 3.0)
        self.assertEqual(obs.layer.reservations.held[key].remaining, 50.0)               # 150 - 40 - 60
        obs.layer.settle(inc, 4.0, "cancelled")
        self.assertEqual(obs.layer.reservations.held[key].remaining, 110.0)              # the unfilled 60 comes back to the hold
        obs.layer.parent_expired(p.intent_id, 5001.0)
        self.assertNotIn(key, obs.layer.reservations.held)
        obs.layer.finalize(5002.0)
        self.assertEqual(obs.layer.leaked_reservations(), [])

    def test_d11_hedged_hold_is_per_leg_and_steps_aside_on_the_candidate_path(self):
        """5 Dec Tokyo parent cut: a hedged parent's hold is booked per leg (venue room on both venues, ~0 net), and the dynamic_role candidate check of its own increment does not see it."""
        from crypto_stat_arb.ems.risk import RiskLimits
        from crypto_stat_arb.ems.intent import Role, RiskRefused
        obs = self._obs("enforce", RiskLimits(venue_cap=1000.0, net_ceiling=2000.0), {})
        p = self._parent(obs, qty=900.0, sor={"reserve_at_admission": True, "hedge_ratio": -1.0, "hold_venues": {"maker": "BYBIT", "hedge": "BINANCE"}})
        held = obs.layer.reservations.held
        key = "parent-hold:" + p.intent_id
        self.assertEqual((held[key].venue, held[key].side, held[key].remaining), ("BYBIT", "buy", 900.0))
        self.assertEqual((held[key + ":hedge"].venue, held[key + ":hedge"].side, held[key + ":hedge"].remaining), ("BINANCE", "sell", 900.0))
        self.assertNotIn("hold_venues", p.as_record())
        spec = {"qty": 500.0, "side": "buy", "venues": ("BYBIT",), "worst_price": 201.0, "candidates": {"BYBIT": "buy"}, "sor": {"parent_order": p.intent_id}}
        inc = obs.layer.open_primary_group([spec], now=2.0, signal_id=1)[0]               # its own increment, candidate path: 900 held + 500 > 1000 on BYBIT if the hold did not step aside
        self.assertEqual((held[key].remaining, held[key + ":hedge"].remaining), (400.0, 400.0))
        with self.assertRaisesRegex(RiskRefused, "venue_cap:BINANCE"):                    # a foreign sell of 700 on BINANCE: 400 held + 700 > 1000
            obs.layer.open_intent(role=Role.PRIMARY, side="sell", qty=700.0, venues=("BINANCE",), worst_price=199.0, now=2.0, signal_id=9)
        self.assertIsNotNone(obs.layer.open_intent(role=Role.PRIMARY, side="buy", qty=100.0, venues=("OKX",), worst_price=201.0, now=2.0, signal_id=8))   # OKX: no hold there
        obs.layer.settle(inc, 3.0, "cancelled")
        obs.layer.parent_expired(p.intent_id, 5001.0)
        self.assertFalse(any(k.startswith("parent-hold:") for k in held))

    def test_d11_off_makes_no_hold(self):
        obs = self._obs("enforce")
        self._parent(obs)
        self.assertEqual(obs.layer.parent_holds, {})
        self.assertFalse(any(k.startswith("parent-hold:") for k in obs.layer.reservations.held))

    def test_d11_answer_a_declined_parent_leaves_no_hold(self):
        """Owner 5 Dec D11 answer: released at decline (nothing is ever held for a declined parent)."""
        from crypto_stat_arb.ems.risk import RiskLimits
        from crypto_stat_arb.ems.intent import RiskRefused
        obs = self._obs("enforce", RiskLimits(venue_cap=1000.0, net_ceiling=1000.0), {})
        with self.assertRaises(RiskRefused):                                              # USD 10 x 200 = 2,000 < the 20,000 entry minimum: DECLINE
            self._parent(obs, qty=10.0, sor={"reserve_at_admission": True, "start_check": {"mid": 200.0, "entry_min_usd": 20_000.0}})
        self.assertEqual(obs.layer.parent_holds, {})
        self.assertFalse(any(k.startswith("parent-hold:") for k in obs.layer.reservations.held))

    def test_d11_answer_b_reduced_parent_holds_the_reduced_quantity(self):
        """Owner 5 Dec D11 answer: released at reduce: the hold is the admitted (reduced) quantity, not the asked one."""
        from crypto_stat_arb.ems.risk import RiskLimits
        obs = self._obs("enforce", RiskLimits(venue_cap=1000.0, net_ceiling=500.0), {"BYBIT": 100.0, "BINANCE": 300.0})
        p = self._parent(obs, qty=5000.0, sor={"reserve_at_admission": True, "admission_limits": True,
                                               "start_check": {"mid": 200.0, "participation_qty": 10_000.0, "entry_min_usd": 20_000.0, "gross_limit_usd": 1e9, "gross_now_usd": 0.0,
                                                               "symbol_cap_usd": 100_000.0}})
        self.assertAlmostEqual(p.qty, 100.0)
        self.assertAlmostEqual(obs.layer.reservations.held["parent-hold:" + p.intent_id].remaining, 100.0)

    def test_d11_answer_c_session_end_releases_the_unused_part(self):
        """Owner 5 Dec D11 answer: the unused part is released when the parent stops: here the session ends before the parent's expiry (ExecutionLayer.finalize settles the parent)."""
        from crypto_stat_arb.ems.risk import RiskLimits
        obs = self._obs("enforce", RiskLimits(venue_cap=1000.0, net_ceiling=1000.0), {})
        p = self._parent(obs, qty=150.0, sor={"reserve_at_admission": True})
        self.assertIn("parent-hold:" + p.intent_id, obs.layer.reservations.held)
        obs.layer.finalize(100.0)                                                          # before the deadline (5000)
        self.assertTrue(p.terminal)
        self.assertFalse(any(k.startswith("parent-hold:") for k in obs.layer.reservations.held))
        self.assertEqual(obs.layer.counts["parent_holds_released"], 1)

    def test_d11_answer_d_no_hold_blocks_a_risk_reducing_order_of_any_parent(self):
        """Owner 5 Dec D11 answer: "Never blocks a hedge, exit or residual order of any parent." Another parent's hold blocks a new-risk primary, never an exit / residual primary or a closing
        (reduce-only) package. Hedges and unwinds never reach the reservation check at all."""
        from crypto_stat_arb.ems.risk import RiskLimits
        from crypto_stat_arb.ems.intent import Role, RiskRefused
        obs = self._obs("enforce", RiskLimits(venue_cap=1000.0, net_ceiling=160.0), {})
        self._parent(obs, qty=150.0, sor={"reserve_at_admission": True})                  # 150 held: a buy of 20 elsewhere breaks the 160 net ceiling
        with self.assertRaises(RiskRefused):
            obs.layer.open_intent(role=Role.PRIMARY, side="buy", qty=20.0, venues=("OKX",), worst_price=201.0, now=2.0, signal_id=9, sor={"purpose": "entry"})
        for i, purpose in enumerate(("exit", "residual", "hedge")):
            self.assertIsNotNone(obs.layer.open_intent(role=Role.PRIMARY, side="buy", qty=20.0, venues=("OKX",), worst_price=201.0, now=2.0, signal_id=10 + i, sor={"purpose": purpose}))
            obs.layer.settle(obs.layer.intents[f"sig{10 + i}-P1"], 2.5, "done")
        obs.parent_mode = False                                                            # a package outside the parent: refused as new risk, admitted when it closes (reduce-only)
        pkg = self._pkg("BUY", 20.0, venue="OKX")
        self.assertIn("net_ceiling", obs.admit(pkg, 3.0))
        pkg.children[0].reduce_only = True
        self.assertIsNone(obs.admit(pkg, 3.0))

    _D12 = {"mid": 200.0, "participation_qty": 10_000.0, "entry_min_usd": 20_000.0, "gross_limit_usd": 1e9, "gross_now_usd": 0.0}

    def _d12(self, base, cap_usd, qty=5000.0, side="buy", lot=None, **sor):
        from crypto_stat_arb.ems.risk import RiskLimits
        obs = self._obs("enforce", RiskLimits(venue_cap=1e6, net_ceiling=1e6), base)
        p = self._parent(obs, qty=qty, side=side, sor={"admission_limits": True, "start_check": {**self._D12, "symbol_cap_usd": cap_usd, **({"lot": lot} if lot else {})}, **sor})
        return obs, p, [r for r in obs.layer.journal if r.get("event") == "parent_start"][-1]

    # ---- user 6 Dec ("Yes, round the parent to a tradable step at open"): the admitted size is floored to the start check's lot, after the caps ----------------------------------------------
    def test_parent_size_is_floored_to_the_lot_at_open(self):
        obs = self._obs()
        p = self._parent(obs, qty=150.0294, sor={"start_check": {"mid": 200.0, "lot": 0.1}})
        rec = [r for r in obs.layer.journal if r.get("event") == "parent_start"][-1]
        self.assertEqual((p.qty, rec["requested_qty"], rec["admitted_qty"], rec["lot_floor"]), (150.0, 150.0294, 150.0, 0.0294))
        obs = self._obs()
        p = self._parent(obs, qty=150.0294)                                               # no lot in the start check: unchanged
        self.assertEqual(p.qty, 150.0294)
        self.assertNotIn("lot_floor", [r for r in obs.layer.journal if r.get("event") == "parent_start"][-1])

    def test_parent_reduced_to_a_cap_is_floored_too_and_below_one_lot_declines(self):
        from crypto_stat_arb.ems.intent import RiskRefused
        obs, p, rec = self._d12({"BYBIT": 100.0, "BINANCE": 300.0}, 100_000.0 + 7.0, lot=0.1)    # cap 500.035 base; longs 400; room 100.035 -> 100.0
        self.assertEqual((p.qty, rec["verdict"], rec["admitted_qty"]), (100.0, "REDUCE", 100.0))
        obs = self._obs()
        with self.assertRaises(RiskRefused) as e:
            self._parent(obs, qty=0.05, sor={"start_check": {"mid": 200.0, "lot": 0.1, "entry_min_usd": 0.0}})
        self.assertEqual(str(e.exception), "BELOW_ONE_LOT")

    def test_session_opens_the_parent_on_the_schedule_step_so_it_can_complete(self):
        """The session's start check carries the maker venue's step; the opened parent equals the schedule total (before 6 Dec the parent kept the sub-lot rest and could never be DONE)."""
        from crypto_stat_arb.session import TradingSession
        recs = []
        obs = self._obs()
        bk = SimpleNamespace(bids={D("72.67"): D(1)}, asks={D("72.69"): D(1)}, best_bid=D("72.67"), best_ask=D("72.69"))
        fake = SimpleNamespace(_sor_parent_cfg={"side": "buy", "target_usd": 500_000.0, "purpose": "entry", "duration_s": 5400.0, "lookback_s": 1.0, "cost_band_bps": 50.0},
                               intent_observer=obs, _sor_parent_state="waiting", _sor_first_ns=0, _sor_volume=1e9,
                               _sor_algo={"name": "twap", "slices": 12, "maker_venue": "BYBIT", "hedge_venue": "BINANCE", "jitter_seed": 7},
                               cfg=SimpleNamespace(venues=("BYBIT", "BINANCE"), instrument_id="SOL-USDT-PERP",
                                                   instruments=SimpleNamespace(get=lambda v, i: SimpleNamespace(quantity_step=D("0.1") if v == "BYBIT" else D("0.01")))),
                               books={("BYBIT", "SOL-USDT-PERP"): bk, ("BINANCE", "SOL-USDT-PERP"): bk}, _sor_bracket_refusal=lambda venues, now: "",
                               ledger=SimpleNamespace(record=lambda name, ts, **kw: recs.append((name, kw))))
        TradingSession._sor_step(fake, 2_000_000_000)
        opened = dict(recs)["PARENT_OPENED"]
        it = obs.layer.intents[fake._sor_parent_id]
        self.assertEqual((it.qty, opened["qty"], opened["lot"]), (6879.4, "6879.4", "0.1"))            # 500,000 / 72.68 = 6879.47 -> 6879.4
        self.assertAlmostEqual(sum(q for _o, q in obs.schedule), it.qty, places=9)
        self.assertEqual([r["lot_floor"] for r in obs.layer.journal if r.get("event") == "parent_start"], [round(500_000.0 / 72.68 - 6879.4, 12)])
        self.assertEqual(opened["arrival_mids"], {"BYBIT": "72.68", "BINANCE": "72.68"})             # S3 (8 Dec, record only): each venue's mid at the open, the benchmark

    def test_step13a_sor_parents_setting_by_hand(self):
        """Step 13a (owner 10 Dec: "yes build 13a and 2.4 as proposed"): sor.parents, the rules of the list."""
        from crypto_stat_arb.session import sor_parents_problem
        algo = {"name": "twap", "slices": 4}
        one = {"name": "a", "side": "buy"}
        self.assertIsNone(sor_parents_problem({}))                                                   # absent: sor.parent as before
        self.assertIsNone(sor_parents_problem({"parents": [one]}))                                   # one parent may be without an algo (the part 2 path)
        self.assertIsNone(sor_parents_problem({"parents": [{**one, "algo": algo, "priority": 3}, {"name": "b", "algo": algo}]}))
        bad = {"both": {"parent": {"side": "buy"}, "parents": [one]}, "empty": {"parents": []}, "not a list": {"parents": one},
               "no name": {"parents": [{"side": "buy"}]}, "same name": {"parents": [{**one, "algo": algo}, {**one, "algo": algo}]},
               "float priority": {"parents": [{**one, "priority": 1.5}]}, "bool priority": {"parents": [{**one, "priority": True}]},
               "two without algo": {"parents": [{**one, "algo": algo}, {"name": "b"}]},
               "rules differ": {"parents": [{**one, "algo": algo}, {"name": "b", "algo": {**algo, "child_rules": "strategy"}}]}}
        for why, sor in bad.items():
            self.assertIsNotNone(sor_parents_problem(sor), why)

    def test_step13a_two_parents_open_in_priority_order_each_on_its_own_fields(self):
        """Three parents of sor.parents on one session; books 72.67 / 72.69 (mid 72.68) on both venues, lot 0.1 on BYBIT. a: buy USD 500k entry, priority 1, 12 slices; b: buy USD 200k
        rebalance, priority 0, 4 slices; c: as a with start_after_s 600. One print of 1e6 at t = 1 s, the step at t = 2 s (lookback 1 s).
        By hand: the order is b (priority 0), a (1), c (2); b opens first with 200,000 / 72.68 = 2751.79 -> 2751.7, a with 500,000 / 72.68 = 6879.47 -> 6879.4; c saw the print as its anchor
        only (600 s window), so it is still waiting with no volume. Between steps the session holds the first open parent, b: the observer's parent and schedule are b's."""
        from crypto_stat_arb.session import SorParentRun, TradingSession
        recs = []
        obs = self._obs()
        bk = SimpleNamespace(bids={D("72.67"): D(1)}, asks={D("72.69"): D(1)}, best_bid=D("72.67"), best_ask=D("72.69"))
        base = {"side": "buy", "purpose": "entry", "duration_s": 5400.0, "lookback_s": 1.0, "cost_band_bps": 50.0}
        algo = lambda n, seed: {"name": "twap", "slices": n, "maker_venue": "BYBIT", "hedge_venue": "BINANCE", "jitter_seed": seed}
        ra = SorParentRun(name="a", priority=1, index=0, parent_cfg={**base, "target_usd": 500_000.0, "priority": 1}, parent_state="waiting", algo=algo(12, 7))
        rb = SorParentRun(name="b", priority=0, index=1, parent_cfg={**base, "target_usd": 200_000.0, "purpose": "rebalance", "priority": 0}, parent_state="waiting", algo=algo(4, 3))
        rc = SorParentRun(name="c", priority=2, index=2, parent_cfg={**base, "target_usd": 500_000.0, "priority": 2}, parent_state="waiting", algo=algo(12, 5), start_after_ns=int(600e9))
        fake = SimpleNamespace(intent_observer=obs, _sor_runs=sorted([ra, rb, rc], key=SorParentRun.order_key),
                               cfg=SimpleNamespace(venues=("BYBIT", "BINANCE"), instrument_id="SOL-USDT-PERP",
                                                   instruments=SimpleNamespace(get=lambda v, i: SimpleNamespace(quantity_step=D("0.1") if v == "BYBIT" else D("0.01")))),
                               books={("BYBIT", "SOL-USDT-PERP"): bk, ("BINANCE", "SOL-USDT-PERP"): bk}, _sor_bracket_refusal=lambda venues, now: "",
                               ledger=SimpleNamespace(record=lambda name, ts, **kw: recs.append((name, kw))))
        self.assertEqual([r.name for r in fake._sor_runs], ["b", "a", "c"])
        TradingSession._sor_load_front(fake)
        TradingSession.sor_note_trade(fake, SimpleNamespace(venue="BYBIT", quantity=1e6), 1_000_000_000)
        self.assertEqual([(r.name, r.volume, r.first_ns, r.anchor_ns) for r in fake._sor_runs],
                         [("b", 1e6, 1_000_000_000, None), ("a", 1e6, 1_000_000_000, None), ("c", 0.0, None, 1_000_000_000)])
        TradingSession._sor_step(fake, 2_000_000_000)
        opened = [kw for name, kw in recs if name == "PARENT_OPENED"]
        self.assertEqual([(o["parent_order"], o["qty"]) for o in opened], [(rb.parent_id, "2751.7"), (ra.parent_id, "6879.4")])
        self.assertEqual([r.parent_state for r in fake._sor_runs], ["open", "open", "waiting"])
        self.assertEqual((len(rb.obs_schedule), len(ra.obs_schedule), rc.obs_schedule), (4, 12, []))
        self.assertAlmostEqual(sum(q for _o, q in ra.obs_schedule), 6879.4, places=9)
        self.assertEqual((obs.parent_order, obs.schedule, fake._sor_parent_id), (rb.parent_id, rb.obs_schedule, rb.parent_id))     # the front parent between steps
        self.assertEqual(obs.layer._parent_priority, {ra.parent_id: 1})                                # the layer's hold order (priority 0 is the default, not stored)
        fake.oms = SimpleNamespace(parent_of_plan={"plan-a": ra.parent_id, "plan-b": rb.parent_id})
        role = lambda r: SimpleNamespace(order_role=r)
        purposes = [TradingSession._sor_purpose_of(fake, SimpleNamespace(parent_id=p), role(r)) for p, r in (("plan-a", "PRIMARY"), ("plan-b", "PRIMARY"), ("plan-a", "HEDGE"), ("plan-x", "PRIMARY"))]
        self.assertEqual(purposes, ["entry", "rebalance", "hedge", ""])                               # each plan's own parent

    def test_d12_answer_long_side_over_the_cap_reduces(self):
        """Owner's D12 answer 5 Dec: long side = longs on all venues + long reservations + the parent's long leg, at or under the USD cap (converted at the admission mid)."""
        obs, p, rec = self._d12({"BYBIT": 100.0, "BINANCE": 300.0}, 100_000.0)            # cap 500 base; longs 400; room 100
        self.assertAlmostEqual(p.qty, 100.0)
        self.assertEqual((rec["verdict"], rec["binding_cap"]), ("REDUCE", "symbol_cap_long"))
        self.assertNotIn("venue_cap", rec["caps"])                                         # the per-leg venue cap (reading 2b) left admission; per increment only
        self.assertNotIn("symbol_cap", rec["caps"])                                        # and so did the net ceiling (arb.max_position_base)
        from crypto_stat_arb.ems.risk import RiskLimits
        obs = self._obs("enforce", RiskLimits(venue_cap=1e6, net_ceiling=1e6), {"BYBIT": 400.0})
        hedged = self._parent(obs, qty=5000.0, sor={"admission_limits": True, "hedge_ratio": -1.0,
                                                    "start_check": {**self._D12, "gross_limit_usd": 1_000_000.0, "gross_now_usd": 80_000.0, "symbol_cap_usd": 1e9}})
        self.assertAlmostEqual(hedged.qty, 2300.0)                                         # the gross limit as before: (1,000,000 - 80,000) / (200 x 2)

    def test_d12_answer_reduced_below_the_minimum_declines_and_the_cap_does_not_scale_with_venues(self):
        from crypto_stat_arb.ems.intent import RiskRefused
        with self.assertRaisesRegex(RiskRefused, "BELOW_BUSINESS_MINIMUM"):                # three venues x 150 long = 450 of 500: room 50 x 200 = USD 10k < 20k
            self._d12({"BYBIT": 150.0, "BINANCE": 150.0, "OKX": 150.0}, 100_000.0)
        _, p, _ = self._d12({"BYBIT": 100.0, "BINANCE": 100.0, "OKX": 100.0}, 200_000.0)  # one cap of 1,000 base, not 3 x 1,000
        self.assertAlmostEqual(p.qty, 700.0)
        with self.assertRaisesRegex(RiskRefused, "SYMBOL_CAP_LONG_NOTHING_LEFT"):
            self._d12({"BYBIT": 600.0}, 100_000.0)

    def test_d12_answer_hedged_book_counts_on_both_sides_and_reservations_by_side(self):
        _, p, rec = self._d12({"BYBIT": 1000.0, "BINANCE": -1000.0}, 300_000.0, hedge_ratio=-1.0)    # cap 1,500; long 1,000 and short 1,000: each side room 500
        self.assertAlmostEqual(p.qty, 500.0)
        self.assertEqual(set(rec["caps"]) >= {"symbol_cap_long", "symbol_cap_short"}, True)
        _, p, rec = self._d12({"BYBIT": 1000.0, "BINANCE": -1200.0}, 300_000.0, side="sell")         # unhedged sell: the short side alone, room 300
        self.assertAlmostEqual(p.qty, 300.0)
        self.assertEqual(rec["binding_cap"], "symbol_cap_short")
        self.assertNotIn("symbol_cap_long", rec["caps"])
        from crypto_stat_arb.ems.risk import RiskLimits
        obs = self._obs("enforce", RiskLimits(venue_cap=1e6, net_ceiling=1e6), {})
        obs.layer.reservations.reserve("other", "BYBIT", "buy", 200.0)                     # a long reservation counts on the long side only
        buy = self._parent(obs, qty=5000.0, sor={"admission_limits": True, "start_check": {**self._D12, "symbol_cap_usd": 100_000.0}})
        self.assertAlmostEqual(buy.qty, 300.0)
        obs2 = self._obs("enforce", RiskLimits(venue_cap=1e6, net_ceiling=1e6), {})
        obs2.layer.reservations.reserve("other", "BYBIT", "buy", 200.0)
        sell = self._parent(obs2, qty=5000.0, side="sell", sor={"admission_limits": True, "start_check": {**self._D12, "symbol_cap_usd": 100_000.0}})
        self.assertAlmostEqual(sell.qty, 500.0)

    def test_d12_answer_usd_500k_at_flat_passes(self):
        mid = 72.68
        q = 500_000.0 / mid                                                                # the session sizes the parent as target_usd / mid
        from crypto_stat_arb.ems.risk import RiskLimits
        obs = self._obs("enforce", RiskLimits(venue_cap=1e6, net_ceiling=1e6), {})
        p = self._parent(obs, qty=q, sor={"admission_limits": True, "hedge_ratio": -1.0,
                                          "start_check": {"mid": mid, "participation_qty": 1e9, "entry_min_usd": 20_000.0, "symbol_cap_usd": 500_000.0}})
        self.assertEqual(p.qty, q)
        self.assertEqual([r for r in obs.layer.journal if r.get("event") == "parent_start"][-1]["verdict"], "PASS")

    def test_d12_answer_hedge_exit_residual_parents_never_meet_the_cap(self):
        for purpose in ("hedge", "exit", "residual"):
            obs, p, rec = self._d12({"BYBIT": 600.0}, 100_000.0, purpose=purpose)          # long side already over the cap
            self.assertEqual((p.qty, rec["verdict"], obs.layer.counts["parents_stretch"]), (5000.0, "PASS", 0))
            self.assertFalse(any(k.startswith("symbol_cap") for k in rec["caps"]))

    def test_d12_answer_parent_above_a_venue_cap_is_admitted_and_its_hold_blocks_others_per_increment(self):
        """The venue cap left admission: a parent above one venue's cap is admitted whole (USD cap binding nothing here). With D11 its hold sat above that venue's cap until the owner's B (5 Dec):
        now it is capped at the venue room (1000 of the 3000 wanted). Its own increment passes; a foreign new-risk primary on that venue is still refused per increment (the capped hold takes the room)."""
        from crypto_stat_arb.ems.risk import RiskLimits
        from crypto_stat_arb.ems.intent import Role, RiskRefused
        obs = self._obs("enforce", RiskLimits(venue_cap=1000.0, net_ceiling=1e6), {})
        p = self._parent(obs, qty=3000.0, sor={"admission_limits": True, "reserve_at_admission": True, "hedge_ratio": -1.0, "hold_venues": {"maker": "BYBIT", "hedge": "BINANCE"},
                                               "start_check": {**self._D12, "symbol_cap_usd": 1_000_000.0}})
        self.assertEqual(p.qty, 3000.0)
        self.assertEqual(obs.layer.reservations.held["parent-hold:" + p.intent_id].remaining, 1000.0)          # owner 5 Dec B (was 3000: the hold above the cap)
        self.assertEqual(obs.layer.parent_status(p.intent_id)["hold_legs"][0], {"venue": "BYBIT", "side": "buy", "wanted": 3000.0, "held": 1000.0})
        spec = {"qty": 500.0, "side": "buy", "venues": ("BYBIT",), "worst_price": 201.0, "candidates": {"BYBIT": "buy"}, "sor": {"parent_order": p.intent_id}}
        self.assertEqual(len(obs.layer.open_primary_group([spec], now=2.0, signal_id=1)), 1)
        with self.assertRaisesRegex(RiskRefused, "venue_cap:BYBIT"):
            obs.layer.open_intent(role=Role.PRIMARY, side="buy", qty=100.0, venues=("BYBIT",), worst_price=201.0, now=2.0, signal_id=9, sor={"purpose": "entry"})

    def _b_parent(self, limits, base, qty=3000.0):
        obs = self._obs("enforce", limits, base)
        obs.layer.set_risk(lambda: limits, lambda: dict(base))                            # live view of `base`: the test moves positions
        p = self._parent(obs, qty=qty, sor={"admission_limits": True, "reserve_at_admission": True, "hedge_ratio": -1.0, "hold_venues": {"maker": "BYBIT", "hedge": "BINANCE"},
                                            "start_check": {**self._D12, "symbol_cap_usd": 10_000_000.0}})
        held = lambda leg: obs.layer.reservations.held["parent-hold:" + p.intent_id + leg].remaining
        return obs, p, held

    def test_b_hold_is_capped_at_each_legs_venue_room(self):
        """Owner 5 Dec B: each hold leg <= venue cap - the venue's base in the leg's direction - other reservations there. Bybit buy room 1000 - 300 = 700; Binance sell room 1000 - 600 = 400."""
        from crypto_stat_arb.ems.risk import RiskLimits
        obs, p, held = self._b_parent(RiskLimits(venue_cap=1000.0, net_ceiling=1e6), {"BYBIT": 300.0, "BINANCE": -600.0})
        self.assertEqual((p.qty, held(""), held(":hedge")), (3000.0, 700.0, 400.0))      # admission unchanged (A not chosen): the whole parent
        self.assertEqual(obs.layer.parent_status(p.intent_id)["hold_legs"], [{"venue": "BYBIT", "side": "buy", "wanted": 3000.0, "held": 700.0},
                                                                             {"venue": "BINANCE", "side": "sell", "wanted": 3000.0, "held": 400.0}])

    def test_b_foreign_entry_within_the_cap_minus_the_capped_hold_is_admitted(self):
        """Net ceiling 1200: the uncapped hold (3000 long on Bybit) alone was over it, so every foreign entry was refused; capped at 1000, a foreign OKX buy of 100 fits (1000 + 100 <= 1200) and is
        admitted; one of 300 does not (1300) and is refused."""
        from crypto_stat_arb.ems.risk import RiskLimits
        from crypto_stat_arb.ems.intent import Role, RiskRefused
        obs, p, held = self._b_parent(RiskLimits(venue_cap=1000.0, net_ceiling=1200.0), {})
        self.assertEqual(held(""), 1000.0)
        it = obs.layer.open_intent(role=Role.PRIMARY, side="buy", qty=100.0, venues=("OKX",), worst_price=201.0, now=2.0, signal_id=9, sor={"purpose": "entry"})
        self.assertEqual(it.qty, 100.0)
        with self.assertRaisesRegex(RiskRefused, "net_ceiling"):
            obs.layer.open_intent(role=Role.PRIMARY, side="buy", qty=300.0, venues=("OKX",), worst_price=201.0, now=2.0, signal_id=10, sor={"purpose": "entry"})

    def test_b_hold_grows_back_when_room_frees(self):
        from crypto_stat_arb.ems.risk import RiskLimits
        from crypto_stat_arb.ems.intent import Role
        base = {"BYBIT": 800.0, "BINANCE": -800.0}
        obs, p, held = self._b_parent(RiskLimits(venue_cap=1000.0, net_ceiling=1e6), base)
        self.assertEqual((held(""), held(":hedge")), (200.0, 200.0))
        it = obs.layer.open_intent(role=Role.PRIMARY, side="buy", qty=50.0, venues=("OKX",), worst_price=201.0, now=2.0, signal_id=9, sor={"purpose": "entry"})
        base.update({"BYBIT": 100.0, "BINANCE": -100.0})                                  # positions reduced: the room frees
        obs.layer.settle(it, 3.0, "foreign entry closed")                                 # any reservation change re-sets every parent hold
        self.assertEqual((held(""), held(":hedge")), (900.0, 900.0))

    def test_b_no_leaked_reservations_at_expiry(self):
        from crypto_stat_arb.ems.risk import RiskLimits
        obs, p, held = self._b_parent(RiskLimits(venue_cap=1000.0, net_ceiling=1e6), {"BYBIT": 300.0, "BINANCE": -300.0})
        self.assertEqual(held(""), 700.0)
        obs.layer.parent_expired(p.intent_id, 5001.0)                                     # past the parent's deadline (5000)
        self.assertEqual([k for k in obs.layer.reservations.held if k.startswith("parent-hold:")], [])
        self.assertEqual((obs.layer.leaked_reservations(), obs.layer.counts["parent_holds_released"]), ([], 1))
        self.assertEqual(obs.layer.parent_status(p.intent_id)["hold_legs"][0]["held"], 700.0)       # the last capped hold stays on the parent's record

    def test_step13a_a_strategy_parent_needs_the_switch_and_the_desk_parent_is_unchanged(self):
        from crypto_stat_arb.ems.intent import RiskRefused, IntentError
        obs = self._obs()
        with self.assertRaisesRegex(RiskRefused, "STRATEGY_PARENT_OFF"):
            self._parent(obs, qty=150.0, sor={"strategy_id": "arb_strategy"})
        self.assertEqual(obs.layer.counts["parents_refused_strategy_off"], 1)
        desk = self._parent(obs, qty=150.0)                                                         # no strategy_id: the desk's parent, admitted as before
        self.assertEqual((desk.is_parent, desk.strategy_id), (True, ""))
        obs.layer.strategy_parents = True
        p = self._parent(obs, qty=150.0, sor={"strategy_id": "arb_strategy", "priority": 2})
        self.assertEqual((p.is_parent, p.strategy_id, obs.layer._parent_priority[p.intent_id]), (True, "arb_strategy", 2))
        self.assertNotIn("priority", p.as_record())
        with self.assertRaisesRegex(IntentError, "priority must be an integer"):
            self._parent(obs, qty=150.0, sor={"priority": 1.5})

    def _two_parents(self, first, second, base=None):
        """Two parents with holds on BYBIT (buy) and BINANCE (sell) under a venue cap of 1000: `first` opens, then `second`; returns (obs, p1, p2, held(parent, leg))."""
        from crypto_stat_arb.ems.risk import RiskLimits
        limits = RiskLimits(venue_cap=1000.0, net_ceiling=1e6)
        obs = self._obs("enforce", limits, base or {})
        obs.layer.strategy_parents = True
        hold = {"admission_limits": True, "reserve_at_admission": True, "hedge_ratio": -1.0, "hold_venues": {"maker": "BYBIT", "hedge": "BINANCE"},
                "start_check": {**self._D12, "symbol_cap_usd": 10_000_000.0}}
        p1 = self._parent(obs, qty=3000.0, sor={**hold, **first})
        p2 = self._parent(obs, qty=3000.0, sor={**hold, **second})
        held = lambda p, leg: obs.layer.reservations.held["parent-hold:" + p.intent_id + leg].remaining
        return obs, p1, p2, held

    def test_step13a_the_lower_priority_number_takes_the_venue_room_first(self):
        obs, p1, p2, held = self._two_parents({"strategy_id": "s_low", "priority": 5}, {"strategy_id": "s_high", "priority": 0})
        self.assertEqual((held(p2, ""), held(p2, ":hedge"), held(p1, ""), held(p1, ":hedge")), (1000.0, 1000.0, 0.0, 0.0))   # opened second, placed first
        obs, p1, p2, held = self._two_parents({"priority": 0}, {"strategy_id": "s", "priority": 0})                          # equal priority: the earlier parent first
        self.assertEqual((held(p1, ""), held(p2, "")), (1000.0, 0.0))

    def test_step13a_a_risk_reducing_parent_goes_before_any_entry_parent(self):
        obs, p1, p2, held = self._two_parents({"priority": 0}, {"strategy_id": "s", "priority": 9, "purpose": "exit"})
        self.assertEqual((held(p2, ""), held(p1, "")), (1000.0, 0.0))

    def test_step13a_one_parent_holds_as_before(self):
        from crypto_stat_arb.ems.risk import RiskLimits
        obs, p, held = self._b_parent(RiskLimits(venue_cap=1000.0, net_ceiling=1e6), {"BYBIT": 300.0, "BINANCE": -600.0})
        self.assertEqual((held(""), held(":hedge"), obs.layer._parent_priority), (700.0, 400.0, {}))

    def test_step13a_strategy_parents_key_passes_the_config_schema_and_a_non_bool_is_refused(self):
        import json as _json, yaml
        from crypto_stat_arb.config_schema import validate_config_keys
        root = Path(__file__).resolve().parents[1]
        raw = _json.loads((root / "config" / "research.json").read_text())
        raw["sor"] = {**dict(yaml.safe_load((root / "profiles" / "perp_perp_maker_taker_v1_22.yaml").read_text())["sor"]), "strategy_parents": True}
        validate_config_keys(raw)

    def test_step13a_sor_parents_key_passes_the_config_schema_and_no_profile_sets_it(self):
        """Step 13a (owner 10 Dec): sor.parents is known to the schema; absent in every profile (one parent, sor.parent, as before)."""
        import json as _json, yaml
        from crypto_stat_arb.config_schema import validate_config_keys
        root = Path(__file__).resolve().parents[1]
        raw = _json.loads((root / "config" / "research.json").read_text())
        raw["sor"] = {"parents": [{"name": "a", "side": "buy"}]}
        validate_config_keys(raw)
        for f in sorted((root / "profiles").glob("*.yaml")):
            doc = yaml.safe_load(f.read_text()) or {}
            self.assertNotIn("parents", dict((doc.get("sor") or {}) if isinstance(doc, dict) else {}), f.name)

    def test_d12_and_d9_keys_pass_the_config_schema(self):
        """gates8 smokes: the v1_22 start was refused because the schema did not know sor.symbol_cap_usd (and sor.self_cross_preference, D9)."""
        import json as _json, yaml
        from crypto_stat_arb.config_schema import validate_config_keys
        root = Path(__file__).resolve().parents[1]
        raw = _json.loads((root / "config" / "research.json").read_text())
        raw["sor"] = {**dict(yaml.safe_load((root / "profiles" / "perp_perp_maker_taker_v1_22.yaml").read_text())["sor"]), "self_cross_preference": True}
        self.assertEqual(raw["sor"]["symbol_cap_usd"], {"SOL": 500000.0})
        validate_config_keys(raw)

    def test_d12_answer_switch_absent_is_today_and_no_cap_is_refused(self):
        from crypto_stat_arb.ems.risk import RiskLimits
        obs = self._obs("enforce", RiskLimits(venue_cap=1000.0, net_ceiling=500.0), {"BYBIT": 100.0, "BINANCE": 300.0})
        p = self._parent(obs, qty=5000.0, sor={"start_check": {**self._D12, "symbol_cap_usd": 1.0}})
        self.assertEqual(p.qty, 5000.0)                                                    # switch OFF: participation only, as before; the cap is not read
        with self.assertRaisesRegex(ValueError, "symbol cap"):
            self._parent(self._obs("enforce", RiskLimits(venue_cap=1e6, net_ceiling=1e6), {}), qty=5000.0, sor={"admission_limits": True, "start_check": self._D12})

    def test_e2_breach_carries_this_parents_alert_fields(self):
        from crypto_stat_arb.oms import OMS
        from crypto_stat_arb.models import PlanState
        chain = lambda q, t: SimpleNamespace(state="OPEN", exposure_closed_ts=None, exposure_qty=q, hedged_qty=1.0, unwound_qty=0.0, opened_ts=t)
        fake = SimpleNamespace(residual_risk_snapshot=lambda: {"total_residual_base": "9"}, _CHAIN_OPEN={"OPEN"}, risk=SimpleNamespace(kill_switch=False),
                               unwind_exhausted_alarms=set(), lot_residual_alarm=None, hedge_chains={"p1": {"c": chain(3.0, 1.0)}, "p9": {"c": chain(50.0, 0.5)}},
                               live_plans=lambda: [SimpleNamespace(parent_id="p1", residual_since_ts_ns=None, state=PlanState.HEDGE_UNWIND)], _live_chain_plans=lambda: ["p1", "p9"])
        whole, mine = OMS.alert_context(fake, 3_500_000_000), OMS.alert_context(fake, 3_500_000_000, plan_ids={"p1"})
        self.assertEqual((whole["pending_hedge_qty"], whole["oldest_exposure_age_s"]), ("51.0", 3.0))      # every plan, as before
        self.assertEqual((mine["pending_hedge_qty"], mine["oldest_exposure_age_s"]), ("2.0", 2.5))         # only the parent's plan
        recs, seen = [], []
        plan = SimpleNamespace(parent_id="p1", state=PlanState.HEDGE_UNWIND, residual_base=D("2"), residual_since_ts_ns=1_000_000_000)
        rf = SimpleNamespace(residual_policy=SimpleNamespace(parent_max_residual_base=D("1.0"), parent_hedge_deadline_ns=None), parent_of_plan={"p1": "PAR", "p2": "OTHER"}, plans={"p1": plan},
                             _parent_residual_breach={}, ledger=SimpleNamespace(record=lambda name, ts, **kw: recs.append(kw)),
                             alert_context=lambda now, plan_ids=None: seen.append(plan_ids) or {"pending_hedge_qty": "2.0", "oldest_exposure_age_s": 2.5, "execution_blocked_reason": "lot_residual_alarm"})
        OMS._check_parent_residuals(rf, 3_500_000_000)
        self.assertEqual(seen, [{"p1"}])
        self.assertEqual((recs[0]["pending_hedge_base"], recs[0]["oldest_age_s"], recs[0]["execution_blocked_reason"]), ("2.0", 2.5, "lot_residual_alarm"))

    def _expiry_fake(self, live_states, waited_ns=1_000_000_000, wait_s=30.0):
        from crypto_stat_arb.ems.intent import IntentState
        recs = []
        orders = [SimpleNamespace(state=st) for st in live_states]
        parent = SimpleNamespace(terminal=False, filled_qty=40.0, qty=150.0)
        layer = SimpleNamespace(intents={"PAR": parent}, parent_status=lambda pid: {"parent_id": pid, "filled": 40.0, "remaining": 110.0})
        return recs, SimpleNamespace(intent_observer=SimpleNamespace(layer=layer), _sor_parent_id="PAR", oms=SimpleNamespace(parent_of_plan={"pl": "PAR"}, plans={"pl": SimpleNamespace(children=orders, state=None)}),
                                     _sor_expiring_since=0, _sor_parent_cfg={"expiry_wait_s": wait_s}, _sor_parent_state="expiring",
                                     ledger=SimpleNamespace(record=lambda name, ts, **kw: recs.append((name, kw))))

    def test_d7_report_waits_for_final_states(self):
        from crypto_stat_arb.session import TradingSession
        from crypto_stat_arb.oms import LIVE_ORDER_STATES
        from crypto_stat_arb.models import OrderState
        live = next(iter(LIVE_ORDER_STATES))
        done = next(s for s in OrderState if s not in LIVE_ORDER_STATES)
        recs, fake = self._expiry_fake([live])
        TradingSession._sor_expiry_report(fake, 1_000_000_000, final=False)
        self.assertEqual((recs, fake._sor_parent_state), ([], "expiring"))                # a live order: no report yet
        fake.oms.plans["pl"].children[0].state = done
        TradingSession._sor_expiry_report(fake, 2_000_000_000, final=False)
        self.assertEqual(recs[0][0], "PARENT_EXPIRED")
        self.assertEqual((recs[0][1]["final_states_confirmed"], recs[0][1]["filled"], recs[0][1]["remaining"]), (True, "40.0", "110.0"))
        recs, fake = self._expiry_fake([live])
        TradingSession._sor_expiry_report(fake, 31_000_000_000, final=False)              # waited past expiry_wait_s: reported, unconfirmed
        self.assertEqual((recs[0][1]["final_states_confirmed"], recs[0][1]["live_orders"]), (False, 1))
        recs, fake = self._expiry_fake([live])
        TradingSession._sor_expiry_report(fake, 1_000_000_000, final=True)                # end of session: reported, unconfirmed
        self.assertFalse(recs[0][1]["final_states_confirmed"])
        from crypto_stat_arb.models import PlanState
        recs, fake = self._expiry_fake([OrderState.CREATED])                               # a child refused before sending (its plan CLOSED) is not live (5 Dec Tokyo parent cut)
        fake.oms.plans["pl"].state = PlanState.CLOSED
        TradingSession._sor_expiry_report(fake, 1_000_000_000, final=False)
        self.assertEqual((recs[0][1]["final_states_confirmed"], recs[0][1]["live_orders"]), (True, 0))

    def test_algo_slice_sends_what_is_due_and_pauses_when_ahead(self):
        from crypto_stat_arb.session import TradingSession
        sent, recs = [], []
        obs = self._obs()
        p = self._parent(obs, qty=150.0)
        obs.schedule, obs.schedule_t0 = [(0.0, 50.0), (300.0, 50.0), (600.0, 50.0)], 0.0
        book = lambda bid, ask: SimpleNamespace(bids=[1], asks=[1], best_bid=D(bid), best_ask=D(ask), last_event_id="e")
        fake = SimpleNamespace(intent_observer=obs, _sor_algo={"maker_venue": "BYBIT", "hedge_venue": "BINANCE"}, _sor_slice_k=0, _sor_last_send_ns=0, _sor_sends=0,
                               cfg=SimpleNamespace(instrument_id="SOL-USDT-PERP", instruments=SimpleNamespace(get=lambda v, i: SimpleNamespace(quantity_step=D("0.1")))),
                               books={("BYBIT", "SOL-USDT-PERP"): book("199.9", "200.0"), ("BINANCE", "SOL-USDT-PERP"): book("199.95", "200.05")},
                               _dispatch=lambda strat, opp, now, wall, primary_ioc_cap=None: sent.append((strat.maker_venue_of(opp.opportunity_id), opp)) or SimpleNamespace(state=SimpleNamespace(value="WORKING"), terminal_outcome="", transitions=[]),
                               _sor_parent_cfg={}, _sor_room_out=False, _dispatch_stop="",
                               wall_ns=lambda: 0, ledger=SimpleNamespace(record=lambda name, ts, **kw: recs.append((name, kw))), oms=SimpleNamespace(eligibility_policy=None, hidden_venues=None))
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        mv, opp = sent[0]
        self.assertEqual((mv, opp.buy_venue, opp.sell_venue, opp.buy_price, opp.sell_price, opp.quantity), ("BYBIT", "BYBIT", "BINANCE", D("199.9"), D("199.95"), D("50.0")))
        TradingSession._sor_slice(fake, p, 2_000_000_000)                                 # same slice: nothing more (nothing working in this fake, but resend_s 5 s has not passed)
        self.assertEqual(len(sent), 1)
        TradingSession._sor_slice(fake, p, 7_000_000_000)                                 # the slice ended unfilled (nothing working), 6 s later: the due quantity is sent again
        self.assertEqual((len(sent), sent[-1][1].quantity), (2, D("50.0")))
        p.filled_qty = 110.0                                                              # 100 due at 300 s, 110 filled: ahead -> pause
        TradingSession._sor_slice(fake, p, 300_000_000_000)
        self.assertEqual(len(sent), 2)
        self.assertEqual((recs[-1][1]["sent"], recs[-1][1]["urgency"]), (False, "ahead"))

    def test_step1a_desk_child_caps_bind_at_dispatch_and_the_binding_cap_is_recorded(self):
        """Step 1a (owner 7 Dec, build instructions): with sor.parent.child_caps the slice also takes the smallest of the desk's three market caps, from the books and prints as they are at
        dispatch. Hand-calculated: parent buy, 50 due; maker ask 200.0; hedge bid 199.95, band 15 bps -> the hedge sells down to 199.95 x (1 - 0.0015) = 199.650075."""
        from collections import deque
        from crypto_stat_arb.session import TradingSession
        asked = []

        def run(band_usd, prints, hedge_depth, now_ns=1_000_000_000, maker_depth=10_000.0, behind=False):
            sent, recs = [], []
            obs = self._obs()
            p = self._parent(obs, qty=150.0, sor={"hedge_ratio": -1.0})                        # every increment is a hedged pair, as the session requires
            p.worst_price = 200.3
            obs.schedule, obs.schedule_t0 = [(0.0, 50.0), (300.0, 50.0), (600.0, 50.0)], 0.0

            def book(bid, ask, depth):
                return SimpleNamespace(bids=[1], asks=[1], best_bid=D(bid), best_ask=D(ask), last_event_id="e",
                                       available=lambda side, limit: asked.append((bid, side, limit)) or D(str(depth)))
            fake = SimpleNamespace(intent_observer=obs, _sor_algo={"maker_venue": "BYBIT", "hedge_venue": "BINANCE", "behind_ioc": behind}, _sor_slice_k=0, _sor_last_send_ns=0, _sor_sends=0,
                                   cfg=SimpleNamespace(instrument_id="SOL-USDT-PERP", instruments=SimpleNamespace(get=lambda v, i: SimpleNamespace(quantity_step=D("0.1"), tick_size=D("0.01"))), sor={}),
                                   books={("BYBIT", "SOL-USDT-PERP"): book("199.9", "200.0", maker_depth), ("BINANCE", "SOL-USDT-PERP"): book("199.95", "200.05", hedge_depth)},
                                   _dispatch=lambda strat, opp, now, wall, primary_ioc_cap=None: sent.append(opp) or SimpleNamespace(state=SimpleNamespace(value="WORKING"), terminal_outcome="", transitions=[]),
                                   _sor_parent_cfg={"cost_band_bps": 15.0, "child_caps": {"band_usd": band_usd, "printed_window_s": 60.0}}, _sor_room_out=False, _dispatch_stop="",
                                   _sor_prints=deque(prints),
                                   wall_ns=lambda: 0, ledger=SimpleNamespace(record=lambda name, ts, **kw: recs.append((name, kw))),
                                   oms=SimpleNamespace(eligibility_policy=None, hidden_venues=None, plans={}, realism_counters={}))
            TradingSession._sor_slice(fake, p, now_ns)
            return (float(sent[-1].quantity) if sent else None), recs[-1][1]

        fresh = [(500_000_000, 300.0)]                                                    # 300 printed half a second ago
        size, rec = run(8000.0, fresh, 250.0)
        # band 8000 / 200.0 = 40; prints 10% x 300 = 30; depth 10% x 250 = 25 -> 25 binds
        self.assertEqual((size, rec["binding_cap"]), (25.0, "depth_in_cap"))
        self.assertEqual(rec["desk_caps"], {"band": 40.0, "printed_volume": 30.0, "depth_in_cap": 25.0})
        self.assertEqual(asked[-1][1], Side.SELL)                                         # the hedge of a buy sells: the hedge venue's bids
        self.assertAlmostEqual(float(asked[-1][2]), 199.650075)
        self.assertEqual(len(asked), 1)                                                   # on schedule (a resting child): only the hedge venue's book is taken
        self.assertEqual(run(8000.0, fresh, 1000.0)[1]["binding_cap"], "printed_volume")   # depth 100, prints 30, band 40
        self.assertEqual(run(8000.0, [(500_000_000, 1000.0)], 1000.0)[0], 40.0)            # depth 100, prints 100, band 40 -> the band binds
        size, rec = run(20000.0, [(500_000_000, 1000.0)], 1000.0)                          # all three at 100: nothing binds, the 50 due is sent
        self.assertEqual((size, rec["binding_cap"]), (50.0, ""))
        size, rec = run(20000.0, [(500_000_000, 1000.0), (900_000_000, 40.0)], 1000.0, now_ns=60_800_000_000)   # at 60.8 s the first print is older than 60 s: 10% x 40 = 4
        self.assertEqual((size, rec["binding_cap"], rec["desk_caps"]["printed_volume"]), (4.0, "printed_volume", 4.0))
        size, rec = run(20000.0, [], 1000.0)                                              # nothing printed in the window: no child (10% of nothing), not an unlimited one
        self.assertEqual((size, rec["binding_cap"], rec["sent"]), (None, "printed_volume", False))
        asked.clear()                                                                     # behind (700 s: 150 due, none filled): the child would take on the maker venue too, inside the parent's cap
        size, rec = run(100000.0, [(699_500_000_000, 10_000.0)], 5000.0, now_ns=700_000_000_000, maker_depth=1200.0, behind=True)
        self.assertEqual((size, rec["binding_cap"], rec["urgency"]), (120.0, "depth_in_cap", "behind"))      # min(10% x 5000, 10% x 1200) = 120 of the 150 due
        self.assertEqual([(a[1], float(a[2])) for a in asked if a[0] == "199.9"], [(Side.BUY, 200.3)])       # the maker venue's asks up to the parent's price cap
        size, rec = run(100000.0, [(699_500_000_000, 10_000.0)], 5000.0, now_ns=700_000_000_000, maker_depth=1200.0)      # behind with the IOC switched off: the child rests, so only the hedge depth counts
        self.assertEqual((size, rec["binding_cap"]), (150.0, ""))                                                                  # 10% x 5000 = 500 > the 150 due

    def test_step1a_child_caps_per_instrument_and_purpose(self):
        """10 Dec (owner "Yes, build them"; plan gap row 2: caps are settings per instrument and purpose). Same book as the Step 1a test: maker ask 200.0, hedge depth inside the cap 250,
        300 printed half a second ago, 50 due. Base {band 8000, window 60} -> band 40, prints 30, depth 25 (depth binds), exactly as before. Hand-calculated overrides below."""
        from collections import deque
        from crypto_stat_arb.session import TradingSession, child_caps_problem, child_caps_setting, child_caps_window_s

        def run(caps, purpose="entry"):
            sent, recs = [], []
            obs = self._obs()
            p = self._parent(obs, qty=150.0, sor={"hedge_ratio": -1.0, "purpose": purpose})
            p.worst_price = 200.3
            obs.schedule, obs.schedule_t0 = [(0.0, 50.0), (300.0, 50.0), (600.0, 50.0)], 0.0
            book = lambda bid, ask, depth: SimpleNamespace(bids=[1], asks=[1], best_bid=D(bid), best_ask=D(ask), last_event_id="e", available=lambda side, limit: D(str(depth)))
            fake = SimpleNamespace(intent_observer=obs, _sor_algo={"maker_venue": "BYBIT", "hedge_venue": "BINANCE", "behind_ioc": False}, _sor_slice_k=0, _sor_last_send_ns=0, _sor_sends=0,
                                   cfg=SimpleNamespace(instrument_id="SOL-USDT-PERP", instruments=SimpleNamespace(get=lambda v, i: SimpleNamespace(quantity_step=D("0.1"), tick_size=D("0.01"))), sor={}),
                                   books={("BYBIT", "SOL-USDT-PERP"): book("199.9", "200.0", 10_000.0), ("BINANCE", "SOL-USDT-PERP"): book("199.95", "200.05", 250.0)},
                                   _dispatch=lambda strat, opp, now, wall, primary_ioc_cap=None: sent.append(opp) or SimpleNamespace(state=SimpleNamespace(value="WORKING"), terminal_outcome="", transitions=[]),
                                   _sor_parent_cfg={"cost_band_bps": 15.0, "child_caps": caps}, _sor_room_out=False, _dispatch_stop="", _sor_prints=deque([(500_000_000, 300.0)]),
                                   wall_ns=lambda: 0, ledger=SimpleNamespace(record=lambda name, ts, **kw: recs.append((name, kw))),
                                   oms=SimpleNamespace(eligibility_policy=None, hidden_venues=None, plans={}, realism_counters={}))
            TradingSession._sor_slice(fake, p, 1_000_000_000)
            return (float(sent[-1].quantity) if sent else None), recs[-1][1]

        base = {"band_usd": 8000.0, "printed_window_s": 60.0}
        size, rec = run(base)
        self.assertEqual((size, rec["binding_cap"], rec["desk_caps"]), (25.0, "depth_in_cap", {"band": 40.0, "printed_volume": 30.0, "depth_in_cap": 25.0}))
        self.assertNotIn("desk_caps_setting", rec)                                         # the base alone: the record exactly as before
        size, rec = run({**base, "depth_share": 0.2})                                      # depth 20% x 250 = 50; prints 30 bind
        self.assertEqual((size, rec["binding_cap"]), (30.0, "printed_volume"))
        self.assertEqual(rec["desk_caps_setting"]["depth_share"], 0.2)
        ov = {**base, "overrides": [{"purpose": "exit", "band_usd": 4000.0},                 # exit: band 4000 / 200 = 20
                                    {"instrument": "SOL-USDT-PERP", "printed_share": 0.05},  # this instrument, any purpose: prints 5% x 300 = 15
                                    {"instrument": "SOL-USDT-PERP", "purpose": "exit", "depth_share": 0.04}]}   # both: depth 4% x 250 = 10
        size, rec = run(ov, purpose="entry")                                               # only the instrument override matches: prints 15 bind
        self.assertEqual((size, rec["binding_cap"], rec["desk_caps_setting"]["override"]), (15.0, "printed_volume", 1))
        size, rec = run(ov, purpose="exit")                                                # instrument and purpose wins: depth 10 (band and prints from the base: 40, 30)
        self.assertEqual((size, rec["binding_cap"], rec["desk_caps"]), (10.0, "depth_in_cap", {"band": 40.0, "printed_volume": 30.0, "depth_in_cap": 10.0}))
        size, rec = run({**base, "overrides": [{"purpose": "exit", "band_usd": 4000.0}, {"instrument": "SOL-USDT-PERP", "printed_share": 0.05}]}, purpose="exit")
        self.assertEqual((size, rec["binding_cap"]), (20.0, "band"))                       # purpose beats instrument
        # the rule alone
        self.assertEqual(child_caps_setting(base, "X", "entry"), {"band_usd": 8000.0, "printed_window_s": 60.0, "printed_share": 0.1, "depth_share": 0.1})
        tie = {**base, "overrides": [{"purpose": "exit", "band_usd": 1.0}, {"purpose": "hedge", "band_usd": 2.0}]}
        self.assertEqual(child_caps_setting(tie, "X", "hedge")["band_usd"], 2.0)
        self.assertEqual(child_caps_window_s({**base, "overrides": [{"purpose": "exit", "printed_window_s": 300.0}]}), 300.0)
        self.assertIsNone(child_caps_problem(ov))
        for bad in ({"band_usd": 1.0}, {**base, "printed_share": 1.5}, {**base, "foo": 1}, {**base, "overrides": [{"band_usd": 1.0}]},
                    {**base, "overrides": [{"purpose": "lunch", "band_usd": 1.0}]}, {**base, "overrides": [{"purpose": "exit"}]},
                    {**base, "overrides": [{"purpose": "exit", "band_usd": 1.0}, {"purpose": "exit", "depth_share": 0.5}]}, {**base, "overrides": {"purpose": "exit"}}):
            self.assertIsNotNone(child_caps_problem(bad), bad)

    def _behind_fake(self, algo, sor=None, plans=None, counters=None, obs=None, parent_cfg=None, dispatch=None, keep=False, parent_sor=None):
        from crypto_stat_arb.session import TradingSession
        sent, recs = [], []
        obs = obs or self._obs()
        hr = {"hedge_ratio": float(parent_cfg["hedge_ratio"])} if parent_cfg and "hedge_ratio" in parent_cfg else {}     # the parent's own hedge ratio, as _sor_step sets it from the config
        p = self._parent(obs, qty=150.0, sor={**hr, **(parent_sor or {})} or None)
        p.worst_price = 200.0345                                                          # the parent's price cap (mid x (1 + band) at admission)
        obs.schedule, obs.schedule_t0 = [(0.0, 50.0), (300.0, 50.0), (600.0, 50.0)], 0.0
        book = lambda bid, ask: SimpleNamespace(bids=[1], asks=[1], best_bid=D(bid), best_ask=D(ask), last_event_id="e")
        fake = SimpleNamespace(intent_observer=obs, _sor_algo={"maker_venue": "BYBIT", "hedge_venue": "BINANCE", **algo}, _sor_slice_k=0, _sor_last_send_ns=0, _sor_sends=0,
                               cfg=SimpleNamespace(instrument_id="SOL-USDT-PERP", instruments=SimpleNamespace(get=lambda v, i: SimpleNamespace(quantity_step=D("0.1"), tick_size=D("0.01"))), sor=sor or {}),
                               books={("BYBIT", "SOL-USDT-PERP"): book("199.9", "200.0"), ("BINANCE", "SOL-USDT-PERP"): book("199.95", "200.05")},
                               _dispatch=dispatch or (lambda strat, opp, now, wall, primary_ioc_cap=None: sent.append((opp, primary_ioc_cap)) or SimpleNamespace(state=SimpleNamespace(value="WORKING"), terminal_outcome="", transitions=[])),
                               _sor_parent_cfg=parent_cfg or {}, _sor_room_out=False, _dispatch_stop="",
                               wall_ns=lambda: 0, ledger=SimpleNamespace(record=lambda name, ts, **kw: recs.append((name, kw))), oms=SimpleNamespace(eligibility_policy=None, hidden_venues=None, plans=plans or {}, live_plans=(plans or {}).values, realism_counters=counters if counters is not None else {}))
        TradingSession._sor_slice(fake, p, 700_000_000_000)                               # 700 s: 150 due, 0 filled: more than one slice behind
        return (sent, recs, fake, p) if keep else (sent, recs)

    def test_d4_behind_slice_takes_as_ioc_at_the_parent_cap_when_switched_on(self):
        sent, recs = self._behind_fake({"behind_ioc": True})
        ((opp, cap),) = sent
        self.assertEqual((cap, opp.quantity), (D("200.03"), D("150.0")))                  # the cap on the grid, never loosened (a buy rounds down)
        self.assertEqual((recs[-1][1]["urgency"], recs[-1][1]["tactic"], recs[-1][1]["ioc_cap"]), ("behind", "IOC_CAPPED", "200.03"))

    def test_d4_off_behind_still_rests_and_records_not_built(self):
        sent, recs = self._behind_fake({"behind_ioc": False})                              # owner 6 Dec (follow Ariel 7.1): OFF only when set false
        self.assertIsNone(sent[0][1])
        self.assertEqual((recs[-1][1]["tactic"], "ioc_cap" in recs[-1][1]), ("PASSIVE_BEHIND_IOC_OFF", False))

    def _hold_fake(self, hold, purpose="entry"):
        """Owner 8 Dec ("Yes, hold them"): an algo parent (behind_ioc on) with a breaker whose answer the test sets; sor.parent.breaker_hold = hold."""
        sent, recs = [], []
        obs = self._obs()
        p = self._parent(obs, qty=150.0, sor={"purpose": purpose})
        p.worst_price = 200.0345
        obs.schedule, obs.schedule_t0 = [(0.0, 50.0), (300.0, 50.0), (600.0, 50.0)], 0.0
        book = lambda bid, ask: SimpleNamespace(bids=[1], asks=[1], best_bid=D(bid), best_ask=D(ask), last_event_id="e")
        brk = SimpleNamespace(ok=False)
        brk.allow_signal = lambda ts, net_abs: brk.ok
        brk.state = lambda: "OK" if brk.ok else "TRIPPED"
        fake = SimpleNamespace(intent_observer=obs, _sor_algo={"maker_venue": "BYBIT", "hedge_venue": "BINANCE", "behind_ioc": True}, _sor_slice_k=0, _sor_last_send_ns=0, _sor_sends=0,
                               cfg=SimpleNamespace(instrument_id="SOL-USDT-PERP", instruments=SimpleNamespace(get=lambda v, i: SimpleNamespace(quantity_step=D("0.1"), tick_size=D("0.01"))), sor={}),
                               books={("BYBIT", "SOL-USDT-PERP"): book("199.9", "200.0"), ("BINANCE", "SOL-USDT-PERP"): book("199.95", "200.05")},
                               _dispatch=lambda strat, opp, now, wall, primary_ioc_cap=None: sent.append((opp, primary_ioc_cap)) or SimpleNamespace(state=SimpleNamespace(value="WORKING"), terminal_outcome="", transitions=[]),
                               _sor_parent_cfg={"breaker_hold": True} if hold else {}, _sor_room_out=False, _dispatch_stop="", breaker=brk, _net_abs=lambda: 0.0,
                               _sor_breaker_held=None, parent_slices_held_by_breaker=0,
                               wall_ns=lambda: 0, ledger=SimpleNamespace(record=lambda name, ts, **kw: recs.append((name, kw))),
                               oms=SimpleNamespace(eligibility_policy=None, hidden_venues=None, plans={}, realism_counters={}))
        return sent, recs, fake, p, brk

    def test_breaker_hold_holds_new_risk_slices_one_row_per_slice_time(self):
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p, _brk = self._hold_fake(True)
        TradingSession._sor_slice(fake, p, 1_000_000_000)                                 # slice 1 due, breaker TRIPPED: held
        TradingSession._sor_slice(fake, p, 2_000_000_000)                                 # same slice time: no second row
        TradingSession._sor_slice(fake, p, 301_000_000_000)                               # slice 2: one more row
        self.assertEqual(sent, [])
        held = [kw for name, kw in recs if name == "PARENT_SLICE"]
        self.assertEqual([(r["sent"], r["why"], r["breaker_state"], r["slice"]) for r in held], [(False, "BREAKER_HOLD", "TRIPPED", 1), (False, "BREAKER_HOLD", "TRIPPED", 2)])
        self.assertEqual((fake.parent_slices_held_by_breaker, fake._sor_slice_k), (2, 0))  # a held slice is not marked as handled

    def test_breaker_hold_end_writes_one_row_and_the_gap_goes_out_as_one_capped_ioc(self):
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p, brk = self._hold_fake(True)
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        TradingSession._sor_slice(fake, p, 301_000_000_000)
        brk.ok = True                                                                     # a pause ends (or a simulated operator reset)
        TradingSession._sor_slice(fake, p, 700_000_000_000)                               # 150 due, 0 filled: behind
        ends = [kw for name, kw in recs if name == "PARENT_BREAKER_HOLD_END"]
        self.assertEqual(len(ends), 1)
        self.assertEqual((ends[0]["slices_held"], ends[0]["first_slice"], ends[0]["last_slice"], ends[0]["state_at_start"]), (2, 1, 2, "TRIPPED"))
        ((opp, cap),) = sent
        self.assertEqual((cap, opp.quantity, recs[-1][1]["tactic"]), (D("200.03"), D("150.0"), "IOC_CAPPED"))     # the whole gap as one capped IOC (today's behind rule)
        self.assertIsNone(fake._sor_breaker_held)

    def test_breaker_hold_never_holds_a_risk_reducing_parent_and_is_off_when_absent(self):
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p, _brk = self._hold_fake(True, purpose="exit")                  # exit reduces risk (ems/intent.PURPOSE_REDUCES_RISK): never held
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        self.assertEqual((len(sent), fake.parent_slices_held_by_breaker), (1, 0))
        sent, recs, fake, p, _brk = self._hold_fake(False)                                 # switch absent: today's behaviour, the tripped breaker does not stop the slice
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        self.assertEqual((len(sent), [kw.get("why") for name, kw in recs if name == "PARENT_SLICE"]), (1, [None]))

    # G8 (Block G, 11 Dec): the basis of a pair BUY parent hedged on BINANCE with 300 s slices (its hedge sells into bids), and a fake parent set up on it
    PAIR_BASIS = {"dt_s": 300.0, "venue": "BINANCE", "side": "bid", "quantity_rule": "the fixed child of the slice", "days": ["2026-10-29"]}

    @staticmethod
    def _basis_fake(one_leg=False, side="buy"):
        return SimpleNamespace(_sor_algo={"maker_venue": "BYBIT", "hedge_venue": "" if one_leg else "BINANCE", **({"one_leg": True} if one_leg else {})},
                               _sor_parent_cfg={"side": side}, _sor_adaptive_vol=None, _sor_adaptive_dt=0.0)

    def _adaptive_fake(self, mode, settings_extra=None, filled=0.0):
        """S1 (optimal-execution note of 8 Dec): an algo parent of 150 (deadline 5000 s) with sor.parent.algo.adaptive = mode, slices every 300 s, the hedge (BINANCE) bids 10 @ 199.95, 100 @ 199.90,
        1000 @ 199.85 and a 30 s volatility tracker fed with BINANCE mids. eta0 and sigma0 are set equal to what the book and the tracker give, so T* = T0 = 1800 s."""
        from crypto_stat_arb.ems.venue_selector import book_eta
        from crypto_stat_arb.strategies.edge import AdverseFeatures
        sent, recs = [], []
        obs = self._obs()
        p = self._parent(obs, qty=150.0)
        p.filled_qty = filled
        p.worst_price = 200.0345
        obs.schedule, obs.schedule_t0 = [(0.0, 50.0), (300.0, 50.0), (600.0, 50.0)], 0.0
        tracker = AdverseFeatures(30.0)
        for i, m in enumerate([200.0, 200.1, 200.0, 200.2, 200.1, 200.0, 200.1]):
            tracker.on_mid("BINANCE", float(i), m)
        sigma = tracker.vol_abs("BINANCE")
        eta = book_eta([(D("199.95"), D("10")), (D("199.90"), D("100")), (D("199.85"), D("1000"))], 50.0, 300.0)["eta"]
        st = {"risk_basis": "outright", "normal_horizon_s": 1800.0, "eta0": eta, "sigma0": sigma, "label": "test, 8 Dec", **(settings_extra or {})}
        book = lambda bids, asks: SimpleNamespace(bids={D(k): D(v) for k, v in bids.items()}, asks={D(k): D(v) for k, v in asks.items()}, best_bid=D(max(bids, key=float)),
                                                  best_ask=D(min(asks, key=float)), last_event_id="e")
        fake = SimpleNamespace(intent_observer=obs, _sor_algo={"maker_venue": "BYBIT", "hedge_venue": "BINANCE", "behind_ioc": True, "adaptive": mode, "adaptive_settings": st},
                               _sor_slice_k=0, _sor_last_send_ns=0, _sor_sends=0,
                               cfg=SimpleNamespace(instrument_id="SOL-USDT-PERP", instruments=SimpleNamespace(get=lambda v, i: SimpleNamespace(quantity_step=D("0.1"), tick_size=D("0.01"))), sor={}),
                               books={("BYBIT", "SOL-USDT-PERP"): book({"199.9": "5"}, {"200.0": "5"}),
                                      ("BINANCE", "SOL-USDT-PERP"): book({"199.95": "10", "199.90": "100", "199.85": "1000"}, {"200.05": "10"})},
                               _dispatch=lambda strat, opp, now, wall, primary_ioc_cap=None: sent.append((opp, primary_ioc_cap)) or SimpleNamespace(state=SimpleNamespace(value="WORKING"), terminal_outcome="", transitions=[]),
                               _sor_parent_cfg={"lookback_s": 300.0}, _sor_volume=30000.0, _sor_room_out=False, _dispatch_stop="",
                               _sor_adaptive_vol=tracker, _sor_adaptive_dt=300.0, _sor_adaptive_prev=None, _sor_adaptive_due=None,
                               wall_ns=lambda: 0, ledger=SimpleNamespace(record=lambda name, ts, **kw: recs.append((name, kw))),
                               oms=SimpleNamespace(eligibility_policy=None, hidden_venues=None, plans={}, realism_counters={}, _decision_book=lambda b: b))
        return sent, recs, fake, p, sigma, eta

    def test_s1_shadow_records_the_adaptive_child_beside_the_fixed_one_and_sends_the_fixed_one(self):
        import math
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p, sigma, eta = self._adaptive_fake("shadow")
        TradingSession._sor_slice(fake, p, 1_000_000_000)                                 # 1 s: slice 1, 50 due, nothing filled
        ((opp, _cap),) = sent
        self.assertEqual(opp.quantity, D("50.0"))                                         # shadow: the fixed child is sent
        ad = recs[-1][1]["adaptive"]
        self.assertAlmostEqual(eta, 300.0 / (2 * 110 / 0.10))                             # 110 ahead of the third level, 0.10 from the touch: eta = dt / (2 rho)
        self.assertEqual((ad["status"], ad["mode"], ad["risk_basis"], ad["fixed_child"]), ("ok", "shadow", "outright", 50.0))
        self.assertAlmostEqual(ad["T_star_s"], 1800.0, places=6)                          # inputs at their normal values: T* = T0
        self.assertAlmostEqual(ad["kappa"], math.sqrt(3.0) / 1800.0)
        k = math.acosh(1 + ad["kappa"] ** 2 * 300.0 ** 2 / 2) / 300.0                      # the discrete urgency (amendment f)
        child = math.floor((150.0 - 150.0 * math.sinh(k * 1500.0) / math.sinh(k * 1800.0)) / 0.1 + 0.5) * 0.1      # to the nearest lot
        self.assertAlmostEqual(ad["child"], child)
        self.assertEqual(ad["eta_flow"]["status"], "missing")                             # no flow_y for BINANCE in the settings: recorded missing, never zero
        self.assertIn("units", ad)
        self.assertEqual(ad["lambda"], 3 * eta / (sigma ** 2 * 1800.0 ** 2))

    def test_s1_enforce_sends_the_adaptive_child_and_a_missing_input_falls_back_to_the_fixed_schedule(self):
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p, _s, _e = self._adaptive_fake("enforce")
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        ((opp, cap),) = sent
        ad = recs[-1][1]["adaptive"]
        self.assertTrue(ad["enforced"])
        self.assertEqual((opp.quantity, cap, recs[-1][1]["urgency"]), (D(str(round(ad["child"], 1))), None, "on_schedule"))     # the child rests (not the last decision)
        self.assertNotEqual(float(opp.quantity), 50.0)
        sent, recs, fake, p, _s, _e = self._adaptive_fake("enforce", {"risk_basis": "gap"})                                   # gap basis with no gap measure: fallback
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        ((opp, _cap),) = sent
        ad = recs[-1][1]["adaptive"]
        self.assertEqual((ad["status"], ad["enforced"], opp.quantity), ("fallback", False, D("50.0")))
        self.assertIn("sigma", ad["reason"])

    def test_s1_enforce_the_oms_ahead_check_reads_the_adaptive_path_not_the_fixed_schedule(self):
        """8 Dec fix, found in the S3 runs: the OMS refused an enforced adaptive child as PARENT_AHEAD_OF_SCHEDULE whenever the parent's fills had passed the FIXED schedule's due (75-95% of the
        adaptive slices), so the controller never acted. Now the ahead check reads what the adaptive path asked for."""
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p, _s, _e = self._adaptive_fake("enforce", filled=60.0)        # 60 filled at 1 s: ahead of the fixed schedule (50 due)
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        ((opp, _cap),) = sent
        self.assertTrue(recs[-1][1]["adaptive"]["enforced"])
        q, obs = float(opp.quantity), fake.intent_observer
        self.assertGreater(q, 0.0)
        self.assertAlmostEqual(obs.adaptive_due, 60.0 + q)
        self.assertIsNone(obs.admit(self._pkg("BUY", q), 1.0))                             # the adaptive child passes the OMS
        obs.adaptive_due = None                                                           # the check before the fix (the fixed schedule): the same child refused
        self.assertTrue(obs.admit(self._pkg("BUY", q, venue="OKX"), 1.0).startswith("PARENT_AHEAD_OF_SCHEDULE"))
        obs.adaptive_due = 60.0                                                           # the path asked for nothing more: ahead of the adaptive path
        self.assertTrue(obs.admit(self._pkg("BUY", 1.0), 1.0).startswith("PARENT_AHEAD_OF_ADAPTIVE_PATH"))
        sent, recs, fake, p, _s, _e = self._adaptive_fake("enforce", {"risk_basis": "gap"}, filled=60.0)     # a fallback: the fixed schedule's check, as before
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        self.assertIsNone(fake.intent_observer.adaptive_due)
        sent, recs, fake, p, _s, _e = self._adaptive_fake("shadow", filled=60.0)          # shadow never sets it
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        self.assertIsNone(fake.intent_observer.adaptive_due)

    def test_s1_enforce_takes_at_the_last_decision_and_never_below_the_minimum_notional(self):
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p, _s, _e = self._adaptive_fake("enforce", {"min_notional_usd": 20000.0})
        p.deadline_ts = 200.0                                                             # less than one slice interval left: the last decision takes the rest as a capped IOC
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        ((opp, cap),) = sent
        self.assertEqual((opp.quantity, recs[-1][1]["urgency"], cap), (D("150.0"), "behind", D("200.03")))
        sent, recs, fake, p, _s, _e = self._adaptive_fake("shadow", {"min_notional_usd": 20010.0})
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        ad = recs[-1][1]["adaptive"]
        self.assertEqual(ad["min_child"], 100.1)                                          # 20010 / 200.0 (the hedge mid) = 100.05 -> up to 100.1 on the 0.1 lot
        self.assertGreaterEqual(ad["child"], 100.1)

    N4_KEYS = ("eta_from", "depth_form", "risk_measured", "liquidity_timing", "delay_drift", "arrival_ratio", "cross_venue")

    def test_n4_every_switch_off_writes_nothing_new_and_sends_the_same_child(self):
        """N4 (10 Dec): with every N4 switch absent, the record has none of the new keys (the 8 Dec runs reproduce)."""
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p, _s, _e = self._adaptive_fake("enforce")
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        ad = recs[-1][1]["adaptive"]
        self.assertFalse(set(self.N4_KEYS) & set(ad))
        self.assertEqual(sent[0][0].quantity, D(str(round(ad["child"], 1))))

    def _n4_slice(self, extra=None, algo=None, books=None):
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p, sigma, eta = self._adaptive_fake("enforce", extra)
        fake._sor_algo.update(algo or {})
        if books:
            fake.books.update(books)
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        return sent, recs[-1][1]["adaptive"], sigma, eta

    def test_n4a_gap_with_no_table_is_urgency_zero_in_the_session(self):
        sent, ad, _s, _e = self._n4_slice({"risk_basis": "gap", "risk_source": "measured"})
        self.assertEqual((ad["status"], ad["sigma"], ad["kappa"]), ("ok", 0.0, 0.0))     # before N4 a gap with no measure fell back (test above); now the even split
        self.assertEqual(ad["child"], round(150.0 * 300.0 / 4999.0, 1))                  # 150 x dt 300 / time left 4999 = 9.0 to the lot
        self.assertIn("urgency zero", ad["risk_measured"]["why"])

    def test_n4b_liquidity_timing_at_the_normal_eta_reproduces_the_child_and_bounds_it_otherwise(self):
        _sent, base, _s, eta = self._n4_slice()
        lt = {"g": 0.5, "m_min": 0.5, "m_max": 2.0, "half_life_s": 10.0, "jump_band": 0.5, "label": "ASSUMED test"}
        _sent, same, _s, _e = self._n4_slice(algo={"liquidity_timing": {**lt, "eta_normal": eta}})
        self.assertEqual((same["liquidity_timing"]["m"], same["child"]), (1.0, base["child"]))
        _sent, slow, _s, _e = self._n4_slice(algo={"liquidity_timing": {**lt, "eta_normal": eta / 100.0}})
        self.assertEqual(slow["liquidity_timing"]["m"], 0.5)                             # (1/100)^0.5 = 0.1, clamped to m_min
        self.assertLess(slow["child"], base["child"])

    def test_n4c_book_fit_uses_the_depth_form_only_past_the_displayed_book(self):
        from crypto_stat_arb.ems.venue_selector import depth_form_eta
        st = {"eta_source": "book_fit", "depth_form": {"b": 2.9, "delta": 0.44, "band_bps": 10.0, "qd_max": 1.685, "status": "OBSERVATIONAL", "source": "N3a test"}}
        _sent, inside, _s, eta = self._n4_slice(st)
        self.assertEqual((inside["eta_from"], inside["eta_used"]), ("book_walk", eta))   # the walk reaches a level it does not need: the walk alone
        self.assertNotIn("depth_form", inside)
        thin = {("BINANCE", "SOL-USDT-PERP"): SimpleNamespace(bids={D("199.95"): D("10"), D("199.90"): D("20")}, asks={D("200.05"): D("10")}, best_bid=D("199.95"),
                                                              best_ask=D("200.05"), last_event_id="e")}
        _sent, past, _s, _e = self._n4_slice(st, books=thin)                            # 50 asked, 30 displayed: the walk runs past the book
        fe = depth_form_eta([(D("199.95"), D("10")), (D("199.90"), D("20"))], 50.0, 300.0, 200.0, b=2.9, delta=0.44, band_bps=10.0, qd_max=1.685)
        self.assertEqual((past["eta_book"]["status"], past["eta_from"]), ("short", "depth_form"))
        self.assertAlmostEqual(past["eta_used"], fe["eta"])                              # the depth form alone, never added to the walk
        self.assertAlmostEqual(fe["avg_cost_bps"], 2.9 * (50.0 / 30.0) ** 0.44 / 1.44)

    def test_n4d_delay_drift_record_and_use(self):
        dd = {"mode": "record", "rate_bps_per_s": 0.14, "window_s": 10.0, "bps_at_delay": 0.034, "delay_ms": 5.0, "label": "N3b test"}
        _sent, base, _s, _e = self._n4_slice()
        _sent, rec, _s, _e = self._n4_slice(algo={"delay_drift": dd})
        self.assertEqual(rec["child"], base["child"])                                    # record changes nothing sent
        self.assertAlmostEqual(rec["delay_drift"]["expected_wait_drift_bps"], 0.14 * 300.0)
        _sent, use, _s, _e = self._n4_slice(algo={"delay_drift": {**dd, "mode": "use"}})
        self.assertGreater(use["child"], base["child"])                                 # use: a holding cost front-loads
        self.assertAlmostEqual(use["delay_drift"]["mu_price_per_unit_s"], 0.14 / 1e4 * 200.0)

    def test_n4e_cross_venue_is_record_only(self):
        _sent, base, _s, _e = self._n4_slice()
        _sent, cv, _s, eta = self._n4_slice({"cross_venue": {"coef_now": 0.44, "coef_10s": 0.74, "coef_60s": 0.90, "source": "N3f test"}})
        self.assertEqual(cv["child"], base["child"])
        cost = eta * 50.0 / 300.0 / 200.0 * 1e4
        self.assertAlmostEqual(cv["cross_venue"]["child_cost_bps"], cost)
        self.assertAlmostEqual(cv["cross_venue"]["maker_move_now_bps"], 0.44 * cost)

    def test_n4f_h_no_adaptive_child_exceeds_its_price_cap_and_a_price_move_gives_the_same_child(self):
        from crypto_stat_arb.session import TradingSession
        on = {"liquidity_timing": {"g": 0.5, "m_min": 0.5, "m_max": 2.0, "half_life_s": 10.0, "jump_band": 0.5, "label": "t"},
              "delay_drift": {"mode": "use", "rate_bps_per_s": 0.14, "window_s": 10.0, "bps_at_delay": 0.034, "delay_ms": 5.0, "label": "t"},
              "arrival_depth": {"ratio": 0.9, "label": "t"}}
        sent, recs, fake, p, _s, _e = self._adaptive_fake("enforce", {"risk_basis": "gap", "risk_source": "measured"})
        fake._sor_algo.update(on)
        p.deadline_ts = 200.0                                                            # the last decision: the capped IOC
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        ((opp, cap),) = sent
        self.assertEqual((opp.quantity, recs[-1][1]["urgency"]), (D("150.0"), "behind"))
        self.assertLessEqual(cap, D(str(p.worst_price)))                                 # a buy's IOC never above the parent's own cap
        shift = lambda b: SimpleNamespace(bids={k + 10: v for k, v in b.bids.items()}, asks={k + 10: v for k, v in b.asks.items()}, best_bid=b.best_bid + 10,
                                          best_ask=b.best_ask + 10, last_event_id="e")
        _sent, ad0, _s, _e = self._n4_slice(algo={k: v for k, v in on.items() if k != "delay_drift"})
        sent, recs, fake, p, _s, _e = self._adaptive_fake("enforce")
        fake._sor_algo.update({k: v for k, v in on.items() if k != "delay_drift"})
        fake.books = {key: shift(b) for key, b in fake.books.items()}                    # every price 10 higher, the tracker (sigma) and the book's shape (eta) unchanged
        p.worst_price = 210.0345
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        self.assertEqual(recs[-1][1]["adaptive"]["child"], ad0["child"])

    def test_n4g_passive_seek_row_carries_the_enforced_child(self):
        from decimal import Decimal
        from crypto_stat_arb.models import BookState
        from crypto_stat_arb.session import TradingSession
        rows = []
        book = lambda b, a: SimpleNamespace(bids={Decimal(str(b)): 1}, asks={Decimal(str(a)): 1}, best_bid=Decimal(str(b)), best_ask=Decimal(str(a)), state=BookState.VALID)
        rates = {("BYBIT", "taker"): 5.5, ("BYBIT", "maker"): 0.0, ("BINANCE", "taker"): 4.0}
        fees = SimpleNamespace(raw_rate_bps=lambda v, i, liq, ts: Decimal(str(rates[(v, liq.value.lower())])))
        f = SimpleNamespace(_sor_algo={"maker_venue": "BYBIT", "hedge_venue": "BINANCE", "behind_ioc": True,
                                       "passive_seek": {"mode": "shadow", "fill_prob": 0.5, "wait_cost_bps": 0.0, "favour_bps": 0.0, "deadline_s": 60.0}},
                            _sor_parent_cfg={}, cfg=SimpleNamespace(instrument_id="SOL", venues=("BYBIT", "BINANCE"), instruments=SimpleNamespace(fee_schedule=fees)),
                            books={("BYBIT", "SOL"): book(100.1, 100.3), ("BINANCE", "SOL"): book(100.0, 100.2)},
                            ledger=SimpleNamespace(record=lambda kind, ts, **kw: rows.append((kind, kw))))
        it = SimpleNamespace(intent_id="P1", side="buy", deadline_ts=10_000.0)
        TradingSession._sor_passive_shadow(f, it, int(1_000e9), "on_schedule", 3, 10.0, adaptive={"child": 10.0, "increment": 10.0, "kappa_tau": 0.3, "enforced": True})
        TradingSession._sor_passive_shadow(f, it, int(1_000e9), "on_schedule", 4, 10.0)
        self.assertEqual(rows[0][1]["adaptive_enforced"], {"child": 10.0, "increment": 10.0, "kappa_tau": 0.3})
        self.assertNotIn("adaptive_enforced", rows[1][1])

    def test_n4_settings_are_checked(self):
        from crypto_stat_arb.session import TradingSession
        good = {"risk_basis": "gap", "normal_horizon_s": 1800, "eta0": 0.1, "sigma0": 0.05, "label": "ASSUMED, 8 Dec"}
        cfg = SimpleNamespace(origin="profile:perp_perp_maker_taker_v1_22")
        rt = {"var_bps2_per_s": 1.8, "half_life_s": 9.6, "status": "OBSERVATIONAL", "source": "N3c"}
        df = {"b": 2.9, "delta": 0.44, "band_bps": 10.0, "qd_max": 1.685, "status": "OBSERVATIONAL", "source": "N3a"}
        lt = {"g": 0.5, "m_min": 0.5, "m_max": 2.0, "half_life_s": 10.0, "jump_band": 0.5, "label": "ASSUMED"}
        dd = {"mode": "use", "rate_bps_per_s": 0.14, "window_s": 10.0, "bps_at_delay": 0.034, "delay_ms": 5.0, "label": "N3b"}
        good = {**good, "eta0_basis": self.PAIR_BASIS, "sigma0_basis": "gap"}                                       # G8 (Block G): enforce needs the eta0 basis, on the parent's own basis (_basis_fake)
        for algo in ({"adaptive": "enforce", "adaptive_settings": {**good, "risk_source": "measured"}},
                     {"adaptive": "enforce", "adaptive_settings": {**good, "risk_source": "measured", "risk_table": rt}},
                     {"adaptive": "shadow", "adaptive_settings": {**good, "eta_source": "book_fit", "depth_form": df}},      # G1e (Block G): book_fit is shadow only until G1
                     {"adaptive": "enforce", "adaptive_settings": {**good, "cross_venue": {"coef_now": 0.44, "coef_10s": 0.74, "coef_60s": 0.9, "source": "N3f"}}},
                     {"adaptive": "enforce", "adaptive_settings": good, "liquidity_timing": lt, "arrival_depth": {"ratio": 0.99, "label": "N3e"}, "delay_drift": dd},
                     {"adaptive": "shadow", "adaptive_settings": good, "delay_drift": "off"}):
            TradingSession._sor_adaptive_check(self._basis_fake(), cfg, algo, 300.0)
        with self.assertRaisesRegex(ValueError, "sinh path, non-linear horizon"):                 # G1e: enforce with book_fit is refused
            TradingSession._sor_adaptive_check(self._basis_fake(), cfg, {"adaptive": "enforce", "adaptive_settings": {**good, "eta_source": "book_fit", "depth_form": df}}, 300.0)
        for algo in ({"liquidity_timing": lt}, {"adaptive": "off", "delay_drift": dd},
                     {"adaptive": "shadow", "adaptive_settings": {**good, "risk_source": "learnt"}},
                     {"adaptive": "shadow", "adaptive_settings": {**good, "risk_table": rt}},                                         # a table without measured
                     {"adaptive": "shadow", "adaptive_settings": {**good, "risk_source": "measured", "risk_table": {**rt, "status": "ASSUMED"}}},
                     {"adaptive": "shadow", "adaptive_settings": {**good, "risk_basis": "outright", "risk_source": "measured"}},      # outright needs a table
                     {"adaptive": "shadow", "adaptive_settings": {**good, "risk_source": "measured", "fixed_inputs": True}},
                     {"adaptive": "shadow", "adaptive_settings": {**good, "eta_source": "book_fit"}},
                     {"adaptive": "shadow", "adaptive_settings": {**good, "depth_form": df}},
                     {"adaptive": "shadow", "adaptive_settings": {**good, "eta_source": "book_fit", "depth_form": {**df, "delta": 1.5}}},
                     {"adaptive": "shadow", "adaptive_settings": good, "liquidity_timing": {**lt, "m_min": 1.5}},
                     {"adaptive": "shadow", "adaptive_settings": good, "liquidity_timing": {k: v for k, v in lt.items() if k != "label"}},
                     {"adaptive": "shadow", "adaptive_settings": good, "arrival_depth": {"ratio": 1.2, "label": "x"}},
                     {"adaptive": "shadow", "adaptive_settings": good, "delay_drift": {**dd, "mode": "on"}},
                     {"adaptive": "shadow", "adaptive_settings": good, "delay_drift": {k: v for k, v in dd.items() if k != "window_s"}}):
            with self.assertRaises(ValueError, msg=str(algo)):
                TradingSession._sor_adaptive_check(SimpleNamespace(), cfg, algo, 300.0)

    def test_n4_registry_rows(self):
        from new_backtest.profiles import SWITCHES
        self.assertTrue({"sor.parent.algo.liquidity_timing", "sor.parent.algo.arrival_depth", "sor.parent.algo.delay_drift"} <= {s.key for s in SWITCHES})

    def test_s1_adaptive_settings_are_checked_and_enforce_is_for_test_profiles_only(self):
        from crypto_stat_arb.session import TradingSession
        good = {"risk_basis": "gap", "normal_horizon_s": 1800, "eta0": 0.1, "sigma0": 0.05, "label": "ASSUMED, 8 Dec"}
        fake = SimpleNamespace(_sor_adaptive_vol=None, _sor_adaptive_dt=0.0)
        cfg = SimpleNamespace(origin="profile:perp_perp_maker_taker_v1_20")
        TradingSession._sor_adaptive_check(fake, cfg, {"adaptive": "shadow", "adaptive_settings": good}, 300.0)
        self.assertEqual((fake._sor_adaptive_dt, fake._sor_adaptive_vol is not None), (300.0, True))
        TradingSession._sor_adaptive_check(fake, cfg, {}, 300.0)                         # absent = off
        for algo in ({"adaptive": "on"}, {"adaptive": "off", "adaptive_settings": good}, {"adaptive": "shadow"},
                     {"adaptive": "shadow", "adaptive_settings": {**good, "risk_basis": "pair"}}, {"adaptive": "shadow", "adaptive_settings": {**good, "eta0": 0}},
                     {"adaptive": "shadow", "adaptive_settings": {**good, "lambda": 1.0}}, {"adaptive": "shadow", "adaptive_settings": {**good, "label": " "}},
                     {"adaptive": "shadow", "adaptive_settings": {**good, "eta_source": "flow"}}, {"adaptive": "shadow", "adaptive_settings": {**good, "change_band": 1.0}},
                     {"adaptive": "shadow", "adaptive_settings": {**good, "delta": 1.5}}, {"adaptive": "shadow", "adaptive_settings": {**good, "flow_y": {"BINANCE": {"y": 0.13}}}},
                     {"adaptive": "enforce", "adaptive_settings": good}):
            with self.assertRaises(ValueError, msg=str(algo)):
                TradingSession._sor_adaptive_check(SimpleNamespace(), cfg, algo, 300.0)
        TradingSession._sor_adaptive_check(self._basis_fake(), SimpleNamespace(origin="profile:perp_perp_maker_taker_v1_22"),
                                           {"adaptive": "enforce", "adaptive_settings": {**good, "eta0_basis": self.PAIR_BASIS, "sigma0_basis": "gap"}}, 300.0)   # G8: with its basis

    def test_s1_registry_rows(self):
        from new_backtest.profiles import SWITCHES
        self.assertTrue({"sor.parent.algo.adaptive", "sor.parent.algo.adaptive_settings"} <= {s.key for s in SWITCHES})

    # ---- Block G, 11 Dec: G8 (eta0 basis), G1e (path), G5 (risk basis per kind of parent) ----
    def test_g8d_pair_parent_t_star_equals_t0_on_its_own_basis(self):
        """_adaptive_fake: eta0 = book_eta of the BINANCE bids at q 50 and dt 300 s, sigma0 = the tracker's sigma: on the stated basis (dt 300, BINANCE, bid) T* = T0 = 1800 s to 1e-9."""
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p, _s, _e = self._adaptive_fake("shadow", {"risk_basis": "gap", "eta0_basis": self.PAIR_BASIS, "sigma0_basis": "gap"})
        fake._sor_adaptive_vol = SimpleNamespace(vol_abs=lambda key: _s)           # the gap's sigma = sigma0 (the pair parent's own risk basis)
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        ad = recs[-1][1]["adaptive"]
        self.assertLess(abs(ad["T_star_s"] - 1800.0), 1e-9)
        self.assertEqual((ad["eta0_basis"]["check"], ad["path"], ad["eta0_basis"]["own"]), ("matches", "sinh", {"dt_s": 300.0, "venues": ["BINANCE"], "side": "bid"}))

    def test_g8a_eta0_on_another_dt_moves_t_star_by_the_root_of_the_dt_ratio_and_enforce_is_refused(self):
        """book_eta = dt / (2 rho): eta0 measured at dt 0.5 s used by a 300 s controller makes eta / eta0 = 600, so T* = T0 sqrt(600) = 1800 x 24.494897 = 44090.81 s (hand: sqrt(600) =
        24.4948974). The reverse (the 11 Dec hedge smoke: a 300 s eta0 at a 0.5 s controller) gives T0 / sqrt(600) = 73.4847 s. Shadow records the mismatch; enforce is refused."""
        import math
        from crypto_stat_arb.ems.venue_selector import book_eta
        from crypto_stat_arb.session import TradingSession
        lv = [(D("199.95"), D("10")), (D("199.90"), D("100")), (D("199.85"), D("1000"))]
        eta05 = book_eta(lv, 50.0, 0.5)["eta"]
        basis05 = {**self.PAIR_BASIS, "dt_s": 0.5}
        sent, recs, fake, p, _s, _e = self._adaptive_fake("shadow", {"eta0": eta05, "eta0_basis": basis05})
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        ad = recs[-1][1]["adaptive"]
        self.assertAlmostEqual(ad["T_star_s"], 1800.0 * math.sqrt(600.0), places=6)
        self.assertAlmostEqual(ad["T_star_s"], 44090.8153, places=3)
        self.assertEqual(ad["eta0_basis"]["check"], "mismatch")
        self.assertIn("dt_s 0.5 (basis) vs 300 (controller)", ad["eta0_basis"]["mismatch"][0])
        sent, recs, fake, p, _s, _e = self._adaptive_fake("shadow", {"dt_s": 0.5})          # eta0 on 300 s, the controller at 0.5 s (the smoke's case)
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        ad = recs[-1][1]["adaptive"]
        self.assertAlmostEqual(ad["T_star_s"], 1800.0 / math.sqrt(600.0), places=6)
        self.assertAlmostEqual(ad["T_star_s"], 73.4847, places=3)
        cfg = SimpleNamespace(origin="profile:perp_perp_maker_taker_v1_22")
        good = {"risk_basis": "gap", "normal_horizon_s": 1800, "eta0": 0.1, "sigma0": 0.05, "label": "ASSUMED"}
        with self.assertRaisesRegex(ValueError, r"enforce refused: mismatch: dt_s 0.5 \(basis\) vs 300"):
            TradingSession._sor_adaptive_check(self._basis_fake(), cfg, {"adaptive": "enforce", "adaptive_settings": {**good, "eta0_basis": basis05}}, 300.0)

    def test_g8bc_enforce_needs_a_matching_basis_and_shadow_records_the_check(self):
        from crypto_stat_arb.session import TradingSession
        cfg = SimpleNamespace(origin="profile:perp_perp_maker_taker_v1_22")
        good = {"risk_basis": "gap", "normal_horizon_s": 1800, "eta0": 0.1, "sigma0": 0.05, "label": "ASSUMED"}
        for basis, why in ((None, "eta0 basis not stated"), ({**self.PAIR_BASIS, "venue": "BYBIT"}, "venue BYBIT .basis. vs BINANCE"),
                           ({**self.PAIR_BASIS, "side": "ask"}, "side ask .basis. vs bid"), ({**self.PAIR_BASIS, "dt_s": 60.0}, "dt_s 60 .basis. vs 300")):
            st = {**good, **({"eta0_basis": basis} if basis else {})}
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                TradingSession._sor_adaptive_check(self._basis_fake(), cfg, {"adaptive": "enforce", "adaptive_settings": st}, 300.0)
            TradingSession._sor_adaptive_check(self._basis_fake(), cfg, {"adaptive": "shadow", "adaptive_settings": st}, 300.0)      # shadow is allowed and records
        TradingSession._sor_adaptive_check(self._basis_fake(), cfg, {"adaptive": "enforce", "adaptive_settings": {**good, "sigma0_basis": "gap", "eta0_basis": {**self.PAIR_BASIS, "side": "both"}}}, 300.0)   # pooled
        TradingSession._sor_adaptive_check(self._basis_fake(side="sell"), cfg, {"adaptive": "enforce", "adaptive_settings": {**good, "sigma0_basis": "gap", "eta0_basis": {**self.PAIR_BASIS, "side": "ask"}}}, 300.0)
        for sb, why in ((None, "sigma0 basis not stated"), ("outright", "sigma0 basis outright .stated. vs gap")):      # owner 12 Dec: the risk sigma0 measured
            st = {**good, "eta0_basis": self.PAIR_BASIS, **({"sigma0_basis": sb} if sb else {})}
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                TradingSession._sor_adaptive_check(self._basis_fake(), cfg, {"adaptive": "enforce", "adaptive_settings": st}, 300.0)
            TradingSession._sor_adaptive_check(self._basis_fake(), cfg, {"adaptive": "shadow", "adaptive_settings": st}, 300.0)
        with self.assertRaisesRegex(ValueError, "sigma0_basis must be one of"):
            TradingSession._sor_adaptive_check(self._basis_fake(), cfg, {"adaptive": "shadow", "adaptive_settings": {**good, "sigma0_basis": "price"}}, 300.0)
        for bad in ({**self.PAIR_BASIS, "days": []}, {**self.PAIR_BASIS, "side": "buy"}, {**self.PAIR_BASIS, "dt_s": 0}, {k: v for k, v in self.PAIR_BASIS.items() if k != "venue"},
                    {**self.PAIR_BASIS, "days": ["29 Oct"]}):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "eta0_basis"):
                TradingSession._sor_adaptive_check(self._basis_fake(), cfg, {"adaptive": "shadow", "adaptive_settings": {**good, "eta0_basis": bad}}, 300.0)
        sent, recs, fake, p, _s, _e = self._adaptive_fake("shadow")                          # no basis: the slice record says so
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        self.assertEqual(recs[-1][1]["adaptive"]["eta0_basis"], {"stated": None, "own": {"dt_s": 300.0, "venues": ["BINANCE"], "side": "bid"}, "check": "eta0 basis not stated"})
        self.assertEqual(recs[-1][1]["adaptive"]["sigma0_basis"]["check"], "sigma0 basis not stated")

    def test_g1e_enforce_refused_on_a_non_linear_horizon_and_shadow_records_the_sinh_path(self):
        from crypto_stat_arb.session import TradingSession
        cfg = SimpleNamespace(origin="profile:perp_perp_maker_taker_v1_22")
        good = {"risk_basis": "gap", "normal_horizon_s": 1800, "eta0": 0.1, "sigma0": 0.05, "label": "ASSUMED", "eta0_basis": self.PAIR_BASIS, "sigma0_basis": "gap"}
        df = {"b": 2.9, "delta": 0.44, "band_bps": 10.0, "qd_max": 1.685, "status": "OBSERVATIONAL", "source": "N3a"}
        for extra in ({"delta": 0.5}, {"delta": 0.8}, {"eta_source": "book_fit", "depth_form": df}):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, "sinh path, non-linear horizon"):
                TradingSession._sor_adaptive_check(self._basis_fake(), cfg, {"adaptive": "enforce", "adaptive_settings": {**good, **extra}}, 300.0)
            TradingSession._sor_adaptive_check(self._basis_fake(), cfg, {"adaptive": "shadow", "adaptive_settings": {**good, **extra}}, 300.0)
        sent, recs, fake, p, _s, _e = self._adaptive_fake("shadow", {"delta": 0.5, "eta0_basis": self.PAIR_BASIS, "sigma0_basis": "gap"})
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        self.assertEqual(recs[-1][1]["adaptive"]["path"], "sinh path, non-linear horizon")

    def test_g1d_path_exact_on_the_parent(self):
        """Block G, 12 Dec (G1d): adaptive_settings.path exact: the G1e refusal is lifted for delta other than 1 with eta from the book; not for book_fit, and not beside another correction of the sinh path."""
        from crypto_stat_arb.ems.venue_selector import adaptive_child
        from crypto_stat_arb.session import TradingSession
        cfg = SimpleNamespace(origin="profile:perp_perp_maker_taker_v1_22")
        good = {"risk_basis": "gap", "normal_horizon_s": 1800, "eta0": 0.1, "sigma0": 0.05, "label": "ASSUMED", "eta0_basis": self.PAIR_BASIS, "sigma0_basis": "gap"}
        check = lambda mode, extra, **algo: TradingSession._sor_adaptive_check(self._basis_fake(), cfg, {"adaptive": mode, "adaptive_settings": {**good, **extra}, **algo}, 300.0)
        check("enforce", {"delta": 0.5, "path": "exact"})
        check("enforce", {"path": "exact"})
        lt = {"g": 0.5, "m_min": 0.5, "m_max": 2.0, "half_life_s": 60.0, "jump_band": 1.0, "label": "x"}
        dd = {"mode": "use", "rate_bps_per_s": 0.1, "window_s": 10.0, "bps_at_delay": 0.0, "delay_ms": 0.0, "label": "x"}
        df = {"b": 2.9, "delta": 0.44, "band_bps": 10.0, "qd_max": 1.685, "status": "OBSERVATIONAL", "source": "N3a"}
        with self.assertRaisesRegex(ValueError, "path must be exact"):
            check("shadow", {"path": "sinh"})
        for extra, algo in (({"kappa_tau_max": 3.0}, {}), ({"change_band": 0.1}, {}), ({"eta_source": "book_fit", "depth_form": df}, {}), ({}, {"liquidity_timing": lt}), ({}, {"delay_drift": dd})):
            with self.subTest(extra=extra, algo=algo), self.assertRaisesRegex(ValueError, "path exact is not built with"):
                check("shadow", {"path": "exact", **extra}, **algo)
        recs = {}
        for path in (None, "exact"):
            sent, rows, fake, p, _s, _e = self._adaptive_fake("shadow", {"delta": 0.5, "eta0_basis": self.PAIR_BASIS, "sigma0_basis": "gap", **({"path": path} if path else {})})
            TradingSession._sor_slice(fake, p, 1_000_000_000)
            recs[path] = (sent, rows[-1][1]["adaptive"])
        ad = recs["exact"][1]
        self.assertEqual((ad["path"], recs[None][1]["path"]), ("exact", "sinh path, non-linear horizon"))
        want = adaptive_child(ad["remaining"], ad["time_left_s"], ad["dt_s"], ad["sigma"], ad["eta_used"], ad["lambda"], 0.5, lot=0.1, min_child=ad["min_child"], path="exact")
        self.assertEqual(ad["child"], want["child"])
        self.assertEqual(str(recs["exact"][0]), str(recs[None][0]))                         # shadow: what was sent is the same

    def test_g3a_every_estimate_in_the_parent_record_carries_its_contract(self):
        """Block G, 11 Dec (G3a): each estimate has the same seven fields; live inputs say LIVE, what a block does not state is "not stated", never invented; the child is unchanged."""
        from crypto_stat_arb.session import TradingSession
        rt = {"var_bps2_per_s": 1.8, "half_life_s": 9.6, "status": "OBSERVATIONAL", "source": "N3c"}
        for extra, names in (({"eta0_basis": self.PAIR_BASIS, "sigma0_basis": "gap"}, {"eta0", "sigma0", "lambda", "eta", "sigma"}),
                             ({"risk_basis": "gap", "risk_source": "measured", "risk_table": rt}, {"eta0", "sigma0", "lambda", "eta", "sigma", "risk_table"})):
            sent, recs, fake, p, _s, _e = self._adaptive_fake("shadow", extra)
            TradingSession._sor_slice(fake, p, 1_000_000_000)
            ad = recs[-1][1]["adaptive"]
            est = ad["estimates"]
            self.assertEqual(set(est), names)
            for k, r in est.items():
                self.assertEqual(set(r), {"value", "unit", "source", "fit_days", "interval", "status", "basis"}, k)
            self.assertEqual((est["eta"]["value"], est["sigma"]["value"], est["lambda"]["value"]), (ad["eta_used"], ad["sigma"], ad["lambda"]))
            self.assertEqual((est["eta"]["status"], est["eta"]["basis"], est["eta0"]["interval"]), ("LIVE", ad["eta0_basis"]["own"], "not stated"))
        self.assertEqual((est["sigma"]["status"], est["sigma"]["source"], est["eta0"]["fit_days"], est["eta0"]["basis"]), ("OBSERVATIONAL", "N3c", "not stated", "not stated"))
        sent, recs, fake, p, _s, _e = self._adaptive_fake("shadow", {"eta0_basis": self.PAIR_BASIS, "sigma0_basis": "gap"})
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        est = recs[-1][1]["adaptive"]["estimates"]
        self.assertEqual((est["eta0"]["fit_days"], est["eta0"]["basis"], est["sigma0"]["basis"]), (["2026-10-29"], self.PAIR_BASIS, {"risk_basis": "gap"}))

    def test_g5_risk_basis_per_kind_of_parent(self):
        """Amendment a, in the Block G contract (G5): a pair parent's waiting risk is the gap, a one-leg parent's the outright price (a hedge leg: execution.hedge, test_fill_triggered)."""
        from crypto_stat_arb.session import TradingSession
        cfg = SimpleNamespace(origin="profile:perp_perp_maker_taker_v1_22")
        st = lambda basis: {"risk_basis": basis, "normal_horizon_s": 1800, "eta0": 0.1, "sigma0": 0.05, "label": "ASSUMED"}
        with self.assertRaisesRegex(ValueError, "pair parent: risk_basis must be gap"):
            TradingSession._sor_adaptive_check(self._basis_fake(), cfg, {"adaptive": "shadow", "adaptive_settings": st("outright")}, 300.0)
        with self.assertRaisesRegex(ValueError, "one_leg: the adaptive controller's risk_basis must be outright"):
            TradingSession._sor_adaptive_check(self._basis_fake(one_leg=True), cfg, {"adaptive": "shadow", "adaptive_settings": st("gap")}, 300.0)
        TradingSession._sor_adaptive_check(self._basis_fake(), cfg, {"adaptive": "shadow", "adaptive_settings": st("gap")}, 300.0)
        TradingSession._sor_adaptive_check(self._basis_fake(one_leg=True), cfg, {"adaptive": "shadow", "adaptive_settings": st("outright")}, 300.0)

    def test_g8d_one_leg_parent_t_star_equals_t0_on_its_own_basis(self):
        """One-leg buy parent on BYBIT: eta0 = book_eta of the BYBIT asks (the side a buy takes) at q 50, dt 300; sigma0 = the BYBIT tracker; basis (300, BYBIT, ask): T* = T0 to 1e-9."""
        from crypto_stat_arb.ems.venue_selector import book_eta
        from crypto_stat_arb.session import TradingSession
        from crypto_stat_arb.strategies.edge import AdverseFeatures
        tr = AdverseFeatures(30.0)
        for i, m in enumerate([200.0, 200.1, 200.0, 200.2, 200.1, 200.0, 200.1]):
            tr.on_mid("BYBIT", float(i), m)
        eta0 = book_eta([(D("200.00"), D("10")), (D("200.05"), D("100")), (D("200.10"), D("1000"))], 50.0, 300.0)["eta"]
        basis = {"dt_s": 300.0, "venue": "BYBIT", "side": "ask", "quantity_rule": "the fixed child of the slice", "days": ["2026-10-29"]}
        sent, recs, fake, p, calls = self._one_leg_fake("shadow", {"eta0": eta0, "sigma0": tr.vol_abs("BYBIT"), "eta0_basis": basis})
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        ad = recs[-1][1]["adaptive"]
        self.assertLess(abs(ad["T_star_s"] - 1800.0), 1e-9)
        self.assertEqual((ad["eta0_basis"]["check"], ad["eta0_basis"]["own"]), ("matches", {"dt_s": 300.0, "venues": ["BYBIT"], "side": "ask"}))
        TradingSession._sor_adaptive_check(self._basis_fake(one_leg=True), SimpleNamespace(origin="profile:perp_perp_maker_taker_v1_22"),
                                           {"adaptive": "enforce", "adaptive_settings": {"risk_basis": "outright", "normal_horizon_s": 1800, "eta0": eta0, "sigma0": 0.05, "label": "x", "eta0_basis": basis, "sigma0_basis": "outright"}}, 300.0)

    def test_s3_child_tactic_ioc_sends_every_child_as_the_capped_ioc(self):
        """S3 arm chunks (8 Dec): child_tactic ioc turns an on-schedule child into the behind path's price-capped IOC; rest (absent) leaves it resting."""
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p, _s, _e = self._adaptive_fake("shadow")
        fake._sor_algo["child_tactic"] = "ioc"
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        ((opp, cap),) = sent
        self.assertEqual((opp.quantity, cap, recs[-1][1]["urgency"], recs[-1][1]["tactic"]), (D("50.0"), D("200.03"), "behind", "IOC_CAPPED"))
        sent, recs, fake, p, _s, _e = self._adaptive_fake("shadow")
        fake._sor_algo["child_tactic"] = "rest"
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        self.assertEqual((sent[0][1], recs[-1][1]["tactic"]), (None, "PASSIVE"))

    def test_s3_fixed_inputs_use_sigma0_and_eta0_and_record_the_measured_ones(self):
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p, sigma, eta = self._adaptive_fake("shadow", {"fixed_inputs": True, "eta0": 0.5, "sigma0": 0.2})
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        ad = recs[-1][1]["adaptive"]
        self.assertEqual((ad["status"], ad["sigma"], ad["eta_used"]), ("ok", 0.2, 0.5))
        self.assertAlmostEqual(ad["eta_book"]["eta"], eta)                                # the measured eta is still recorded
        self.assertIn("fixed_inputs", ad["sigma_source"])
        self.assertAlmostEqual(ad["T_star_s"], 1800.0, places=6)                          # inputs at sigma0, eta0: T* = T0 whatever the market did

    def test_s3_settings_and_test_profile_rule(self):
        from crypto_stat_arb.session import TradingSession
        good = {"risk_basis": "gap", "normal_horizon_s": 1800, "eta0": 0.1, "sigma0": 0.05, "label": "ASSUMED, 8 Dec"}
        v120, v122 = SimpleNamespace(origin="profile:perp_perp_maker_taker_v1_20"), SimpleNamespace(origin="profile:perp_perp_maker_taker_v1_22")
        TradingSession._sor_adaptive_check(SimpleNamespace(), v120, {"adaptive": "shadow", "adaptive_settings": {**good, "fixed_inputs": True}}, 300.0)
        with self.assertRaises(ValueError):
            TradingSession._sor_adaptive_check(SimpleNamespace(), v120, {"adaptive": "shadow", "adaptive_settings": {**good, "fixed_inputs": "yes"}}, 300.0)
        TradingSession._sor_require_test_profile(v122, "sor.parent.algo.child_tactic ioc")
        with self.assertRaises(ValueError):
            TradingSession._sor_require_test_profile(v120, "sor.parent.algo.child_tactic ioc")

    def test_s3_and_fault_registry_rows(self):
        from new_backtest.profiles import SWITCHES
        self.assertTrue({"sor.parent.algo.child_tactic", "hedge_faults.duplicate_report_prob", "hedge_faults.cancel_race_prob", "hedge_faults.amend_reject_prob",
                         "hedge_faults.outages"} <= {s.key for s in SWITCHES})

    def test_breaker_hold_registry_row(self):
        from new_backtest.profiles import SWITCHES
        self.assertIn("sor.parent.breaker_hold", {s.key for s in SWITCHES})

    def test_behind_ioc_is_on_by_default_for_an_algo_parent(self):
        """Owner 6 Dec ("fix all the open items ... follow Ariel's doc"): Ariel 7.1, behind by more than one slice -> price-capped IOC. With no behind_ioc key the behind slice takes the IOC."""
        sent, recs = self._behind_fake({})
        ((opp, cap),) = sent
        self.assertEqual((cap, recs[-1][1]["tactic"]), (D("200.03"), "IOC_CAPPED"))

    def test_twap_jitter_seed_comes_from_the_parent_id_when_none_is_given(self):
        """Owner 6 Dec (Ariel 7.1, "vary each slice ... so the pattern is not predictable"): no jitter_seed -> a seed from sha256(parent id), the same in replay and live (never hash(), which is salted per
        process); another parent id gives another schedule."""
        import hashlib
        from crypto_stat_arb.ems.venue_selector import hedge_schedule, parent_jitter_seed
        self.assertEqual(parent_jitter_seed("sig0-P1"), int.from_bytes(hashlib.sha256(b"sig0-P1").digest()[:8], "big"))
        self.assertNotEqual(parent_jitter_seed("sig0-P1"), parent_jitter_seed("sig0-P2"))
        a = hedge_schedule(120.0, "twap", lot=0.1, slices=12, horizon_s=3600.0, jitter_seed=parent_jitter_seed("sig0-P1"))
        self.assertNotEqual(a, hedge_schedule(120.0, "twap", lot=0.1, slices=12, horizon_s=3600.0))
        self.assertAlmostEqual(sum(q for _, q in a), 120.0, places=9)

    def _room_parent(self, venue_cap, qty=5000.0, purpose="entry", **sor):
        from crypto_stat_arb.ems.risk import RiskLimits
        obs = self._obs("enforce", RiskLimits(venue_cap=venue_cap, net_ceiling=1e9), {})
        p = self._parent(obs, qty=qty, sor={"purpose": purpose, "hedge_ratio": -1.0, "start_check": {"mid": 200.0, "participation_qty": 1e9, "entry_min_usd": 20_000.0},
                                            "hold_venues": {"maker": "BYBIT", "hedge": "BINANCE", "rests": ["BYBIT", "OKX"], "hedges": ["BINANCE"]}, **sor})
        return obs, p, [r for r in obs.layer.journal if r.get("event") == "parent_start"][-1]

    def test_admission_by_venue_room_reduces_an_entry_to_what_the_rest_and_hedge_sets_can_hold(self):
        """Owner 6 Dec (Ariel 3, the feasibility result; desk 5): sor.parent.admission_venue_room. Feasible = min(sum of the rest set's rooms, sum of the hedge set's rooms / |ratio|): two rest venues of
        1,000 and one hedge venue of 1,000 hold 1,000, not 3,000. ENTRY is reduced to it; any other purpose is never declined (STRETCH); under USD 20k after the reduction an entry is declined. Absent: no cap."""
        from crypto_stat_arb.ems.intent import RiskRefused
        obs, p, rec = self._room_parent(1000.0, admission_venue_room=True)
        self.assertEqual((round(p.qty, 9), rec["verdict"], rec["binding_cap"]), (1000.0, "REDUCE", "venue_room"))
        self.assertEqual(rec["caps"]["venue_room"], 1000.0)
        obs, p, rec = self._room_parent(1000.0, purpose="exit", admission_venue_room=True)
        self.assertEqual((p.qty, rec["verdict"], obs.layer.counts["parents_stretch"]), (5000.0, "STRETCH", 1))
        with self.assertRaisesRegex(RiskRefused, "BELOW_BUSINESS_MINIMUM"):                  # 50 x 200 = USD 10k < 20k
            self._room_parent(50.0, admission_venue_room=True)
        _obs, p, rec = self._room_parent(1000.0)
        self.assertEqual((p.qty, rec["verdict"]), (5000.0, "PASS"))
        self.assertNotIn("caps", rec)

    def _child_rules_shim(self, lifetime_ns, hidden=()):
        from crypto_stat_arb.models import ChildOrder, OrderState, Side
        from crypto_stat_arb.strategies.arb_strategy import ArbSessionStrategy
        from test_entry_hedge_vwap import strategy
        plans = {}
        for oid in ("arb", "par"):
            child = ChildOrder(order_id=oid, parent_id=oid, opportunity_id=f"o_{oid}", venue="BYBIT", instrument_id="SOL-USDT-PERP", side=Side.BUY, quantity=D("1"), limit_price=D("100.2"),
                               state=OrderState.ACKNOWLEDGED, filled_quantity=D("0"), post_only=True)
            plans[oid] = SimpleNamespace(parent_id=oid, children=[child], opportunity=SimpleNamespace(opportunity_id=f"o_{oid}", buy_venue="BYBIT", sell_venue="BINANCE"))
        strat = strategy("touch", quote_withdraw=True)
        strat.quote_validity = lambda *a, **k: (False, -1.0, "edge_below_threshold")
        strat.requote_target = lambda *a, **k: (100.0, "ok")
        shim = ArbSessionStrategy(strat, ledger=None, oms=SimpleNamespace(plans=plans, live_plans=plans.values, parent_of_plan={"par": "sig0-P1"}, parent_child_lifetime_ns=lifetime_ns), states={}, instruments=None,
                                  instrument_id="X", venue_names={"bybit": "BYBIT", "binance": "BINANCE"}, view_books=lambda: {})
        book = SimpleNamespace(best_bid=100.0, best_ask=100.1)
        shim._floats = lambda books, now: {"bybit": book, "binance": book}
        shim.hidden_venues = lambda: tuple(hidden)
        return shim

    def test_a_parent_child_leaves_the_arb_quote_rules_and_keeps_the_hidden_venue_rule(self):
        """Owner 6 Dec (diagnosis: no post-only child of the parent ever filled, every one was repriced to the arb's edge target or withdrawn within 15.3 s). Ariel 4.2 / 7.1 / 9 and desk 9: a parent's
        child follows the parent's rules. With parent rules (OMS.parent_child_lifetime_ns set) the strategy neither reprices nor edge-withdraws it; a hidden hedge venue still withdraws it (health rule).
        Without (child_rules strategy: the attribute None): both quotes are offered, as before."""
        shim = self._child_rules_shim(300_000_000_000)
        self.assertEqual([q["order_id"] for q in shim.quote_targets({}, 100_000_000_000)], ["arb"])
        self.assertEqual([q["order_id"] for q in shim.quotes_to_withdraw({}, 100_000_000_000)], ["arb"])
        old = self._child_rules_shim(None)
        self.assertEqual(sorted(q["order_id"] for q in old.quote_targets({}, 100_000_000_000)), ["arb", "par"])
        self.assertEqual(sorted(q["order_id"] for q in old.quotes_to_withdraw({}, 100_000_000_000)), ["arb", "par"])
        hid = self._child_rules_shim(300_000_000_000, hidden=("BINANCE",))
        self.assertEqual(sorted((q["order_id"], q["reason"]) for q in hid.quotes_to_withdraw({}, 100_000_000_000)), [("arb", "hedge_venue_hidden"), ("par", "hedge_venue_hidden")])

    def test_d9_ioc_cap_steps_inside_our_own_resting_quote_and_is_still_sent(self):
        """Owner 5 Dec D9 answer: the router prefers a price that does not cross our own resting quote; preference, not refusal; each change recorded. A resting sell of ours at 200.02 on the
        maker venue: the buy IOC's cap 200.03 would reach it, so it moves one tick inside (200.01), is still sent, and SELF_CROSS_PREFERENCE is written. Off (absent): the cap stays."""
        from crypto_stat_arb.oms import OrderState, PlanState
        own = SimpleNamespace(venue="BYBIT", limit_price=D("200.02"), time_in_force="GTC", side=SimpleNamespace(value="SELL"), state=OrderState.ACKNOWLEDGED)
        plans = {"pl": SimpleNamespace(children=[own], state=PlanState.DISPATCHED)}
        counters = {}
        sent, recs = self._behind_fake({"behind_ioc": True}, sor={"self_cross_preference": True}, plans=plans, counters=counters)
        self.assertEqual(sent[0][1], D("200.01"))
        ((_name, kw),) = [r for r in recs if r[0] == "SELF_CROSS_PREFERENCE"]
        self.assertEqual((kw["own_price"], kw["from_cap"], kw["to_cap"], counters["self_cross_preference"]), ("200.02", "200.03", "200.01", 1))
        self.assertEqual(recs[-1][1]["ioc_cap"], "200.01")
        sent, recs = self._behind_fake({"behind_ioc": True}, plans=plans)                                 # switch absent: the cap is the parent's
        self.assertEqual((sent[0][1], [r for r in recs if r[0] == "SELF_CROSS_PREFERENCE"]), (D("200.03"), []))
        own.limit_price = D("200.05")                                                                     # our sell is beyond the cap: nothing to avoid
        sent, recs = self._behind_fake({"behind_ioc": True}, sor={"self_cross_preference": True}, plans=plans)
        self.assertEqual(sent[0][1], D("200.03"))


    def test_slice_is_clipped_to_the_smaller_leg_room_under_the_venue_cap(self):
        """Owner 5 Dec ("Fix only, no rerun", cut (i)): a behind slice asks for the whole gap (150); the venue cap (100) leaves BYBIT buy room 60 and BINANCE sell room 30 (hedge ratio -1): the slice
        is 30 and the record names venue_cap_room. Without risk limits wired nothing is clipped (the cases above)."""
        from crypto_stat_arb.ems.risk import RiskLimits
        obs = self._obs("enforce", RiskLimits(venue_cap=100.0, net_ceiling=1000.0), {"BYBIT": 40.0, "BINANCE": -70.0})
        sent, recs = self._behind_fake({"behind_ioc": True}, obs=obs, parent_cfg={"hedge_ratio": -1.0})
        self.assertEqual(sent[0][0].quantity, D("30.0"))
        self.assertEqual((recs[-1][1]["binding_cap"], recs[-1][1]["size"], recs[-1][1]["sent"]), ("venue_cap_room", 30.0, True))

    def test_the_slice_clip_reads_the_parents_hedge_ratio_not_a_config_default(self):
        """Owner 6 Dec (rethink): the parent's hedge ratio is set once by _sor_step (default -1.0, hedged); the slice clip read the config with a 0.0 default, so a parent that left the key out
        was clipped on the maker leg's room only (60 here) while the OMS hedged every fill. It now reads the parent's own field: both legs, 30."""
        from crypto_stat_arb.ems.risk import RiskLimits
        obs = self._obs("enforce", RiskLimits(venue_cap=100.0, net_ceiling=1000.0), {"BYBIT": 40.0, "BINANCE": -70.0})
        sent, recs = self._behind_fake({"behind_ioc": True}, obs=obs, parent_cfg={}, parent_sor={"hedge_ratio": -1.0})
        self.assertEqual(sent[0][0].quantity, D("30.0"))
        self.assertEqual(recs[-1][1]["binding_cap"], "venue_cap_room")

    def test_nothing_left_under_the_venue_cap_is_recorded_once_without_a_retry_storm(self):
        from crypto_stat_arb.ems.risk import RiskLimits
        from crypto_stat_arb.session import TradingSession
        base = {"BYBIT": 100.0, "BINANCE": -100.0}
        obs = self._obs("enforce", RiskLimits(venue_cap=100.0, net_ceiling=1000.0), base)
        obs.layer.set_risk(lambda: RiskLimits(venue_cap=100.0, net_ceiling=1000.0), lambda: dict(base))
        sent, recs, fake, p = self._behind_fake({"behind_ioc": True}, obs=obs, parent_cfg={"hedge_ratio": -1.0}, keep=True)
        for t in (706, 712, 718, 724):                                                    # every resend_s (5 s) after: no send, no new row
            TradingSession._sor_slice(fake, p, t * 1_000_000_000)
        self.assertEqual(sent, [])
        rows = [kw for name, kw in recs if name == "PARENT_SLICE"]
        self.assertEqual([(r["why"], r["binding_cap"], r["room"]) for r in rows], [("VENUE_CAP_NOTHING_LEFT", "venue_cap_room", 0.0)])
        base.update({"BYBIT": 50.0, "BINANCE": -50.0})                                    # the room is back: the slice resumes, clipped to it
        TradingSession._sor_slice(fake, p, 730_000_000_000)
        self.assertEqual((len(sent), sent[0][0].quantity, recs[-1][1]["binding_cap"]), (1, D("50.0"), "venue_cap_room"))

    def test_refused_slice_records_refused_by(self):
        """A slice _dispatch stops carries the stop; a plan the layer / OMS rejected carries oms:<reason>; a sent slice carries none."""
        holder = {}
        def stopped(strat, opp, now, wall, primary_ioc_cap=None):
            holder["fake"]._dispatch_stop = "route:NO_ROUTE:FIXED_NOT_HEALTHY:NOT_ELIGIBLE:rest:BYBIT:INVENTORY"
            return None
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p = self._behind_fake({"behind_ioc": True}, dispatch=lambda *a, **k: None, keep=True)
        holder["fake"], fake._dispatch = fake, stopped
        TradingSession._sor_slice(fake, p, 800_000_000_000)
        self.assertEqual((recs[-1][1]["sent"], recs[-1][1]["refused_by"]), (False, "route:NO_ROUTE:FIXED_NOT_HEALTHY:NOT_ELIGIBLE:rest:BYBIT:INVENTORY"))
        fake._dispatch = lambda *a, **k: SimpleNamespace(state=SimpleNamespace(value="CLOSED"), terminal_outcome="REJECTED",
                                                         transitions=[{"state": "PLANNED", "reason": ""}, {"state": "REJECTED", "reason": "signal 43: venue_cap:BYBIT"}])
        TradingSession._sor_slice(fake, p, 900_000_000_000)
        self.assertEqual((recs[-1][1]["sent"], recs[-1][1]["refused_by"]), (True, "oms:signal 43: venue_cap:BYBIT"))
        sent, recs = self._behind_fake({"behind_ioc": True})
        self.assertNotIn("refused_by", recs[-1][1])

    # ---- owner 6 Dec ("build R, the router step per slice"): route_slice (pure) and its wiring in _sor_slice ------------------------------------------------------------------------------
    @staticmethod
    def _ranked(costs, bad=()):
        return {"routes": [{"rest": r, "hedge": h, "eligible": (r, h) not in bad, "reasons": ["rest:%s:INVENTORY" % r] if (r, h) in bad else [], "score": {"total_bps": c}}
                           for (r, h), c in costs.items()]}

    def test_route_slice_on_schedule_takes_the_cheapest_eligible_route_with_room(self):
        from crypto_stat_arb.ems.venue_selector import route_slice
        cands = [{"rest": "BYBIT", "hedge": "BINANCE", "room": None, "lot": 0.1}, {"rest": "OKX", "hedge": "BINANCE", "room": 40.0, "lot": 0.01}]
        ranked = self._ranked({("BYBIT", "BINANCE"): 3.0, ("OKX", "BINANCE"): 2.0})
        d = route_slice(urgency="on_schedule", size=50.0, side="buy", limit=None, behind_ioc=False, candidates=cands, ranked=ranked)
        self.assertEqual((d["action"], d["reason"], d["children"]), ("SEND", "CHEAPEST_ELIGIBLE_WITH_ROOM", [{"rest": "OKX", "hedge": "BINANCE", "qty": 40.0, "tactic": "PASSIVE", "limit": None}]))
        cands[1]["room"] = 0.005                                                          # less than one OKX lot: the next cheapest route
        d = route_slice(urgency="on_schedule", size=50.0, side="buy", limit=None, behind_ioc=False, candidates=cands, ranked=ranked)
        self.assertEqual((d["children"][0]["rest"], d["children"][0]["qty"]), ("BYBIT", 50.0))
        cands[1]["room"] = None
        d = route_slice(urgency="behind", size=50.0, side="buy", limit=None, behind_ioc=False, candidates=cands, ranked=self._ranked({("BYBIT", "BINANCE"): 3.0, ("OKX", "BINANCE"): 2.0}, bad={("OKX", "BINANCE")}))
        self.assertEqual((d["children"][0]["rest"], d["children"][0]["tactic"]), ("BYBIT", "PASSIVE_BEHIND_IOC_OFF"))   # the ineligible cheaper route is skipped; behind_ioc off rests
        self.assertEqual([c["eligible"] for c in d["choices"]], [True, False])
        cands = [{**c, "room": 0.0} for c in cands]
        self.assertEqual(route_slice(urgency="on_schedule", size=50.0, side="buy", limit=None, behind_ioc=False, candidates=cands, ranked=ranked)["reason"], "VENUE_CAP_NOTHING_LEFT")
        self.assertEqual(route_slice(urgency="on_schedule", size=50.0, side="buy", limit=None, behind_ioc=False, candidates=[{**c, "room": None} for c in cands],
                                     ranked=self._ranked({("BYBIT", "BINANCE"): 3.0, ("OKX", "BINANCE"): 2.0}, bad={("BYBIT", "BINANCE"), ("OKX", "BINANCE")}))["reason"], "NO_ELIGIBLE_ROUTE")
        self.assertEqual(route_slice(urgency="on_schedule", size=50.0, side="buy", limit=None, behind_ioc=False, candidates=cands,      # no room AND ineligible: no room is named first
                                     ranked=self._ranked({("BYBIT", "BINANCE"): 3.0, ("OKX", "BINANCE"): 2.0}, bad={("BYBIT", "BINANCE"), ("OKX", "BINANCE")}))["reason"], "VENUE_CAP_NOTHING_LEFT")

    def test_route_slice_behind_splits_by_taker_cost_within_the_limit_and_each_room(self):
        """behind with behind_ioc: split_taker over the rest venues, levels beyond the parent's limit never used, each venue's room its limit, one IOC_CAPPED child per venue on its lot."""
        from crypto_stat_arb.ems.venue_selector import route_slice
        cands = [{"rest": "BYBIT", "hedge": "BINANCE", "room": 60.0, "lot": 0.1}, {"rest": "OKX", "hedge": "BINANCE", "room": None, "lot": 0.1}]
        ranked = self._ranked({("BYBIT", "BINANCE"): 3.0, ("OKX", "BINANCE"): 2.0})
        takers = {"BYBIT": {"taker_bps": 5.5, "levels": [[200.00, 20.0], [200.02, 50.0], [200.05, 100.0]]}, "OKX": {"taker_bps": 5.0, "levels": [[200.01, 30.0], [200.04, 100.0]]}}
        d = route_slice(urgency="behind", size=150.0, side="buy", limit=200.03, behind_ioc=True, candidates=cands, ranked=ranked, takers=takers)
        self.assertEqual((d["action"], d["reason"]), ("SEND", "SPLIT_TAKER"))
        self.assertEqual([(c["rest"], c["hedge"], c["qty"], c["tactic"], c["limit"]) for c in d["children"]],
                         [("BYBIT", "BINANCE", 60.0, "IOC_CAPPED", 200.03), ("OKX", "BINANCE", 30.0, "IOC_CAPPED", 200.03)])   # 200.05 / 200.04 lie beyond the limit: never taken
        sell = route_slice(urgency="behind", size=10.0, side="sell", limit=199.99, behind_ioc=True, candidates=cands, ranked=ranked,
                           takers={"BYBIT": {"taker_bps": 5.5, "levels": [[199.98, 50.0]]}, "OKX": {"taker_bps": 5.0, "levels": [[200.00, 4.0], [199.99, 50.0]]}})
        self.assertEqual([(c["rest"], c["qty"]) for c in sell["children"]], [("OKX", 10.0)])        # a sell never below its limit (199.98 is out); OKX is better at 200.00 then 199.99
        cands[0]["hedge_room"], cands[1]["hedge_room"] = 70.0, 70.0                    # both routes hedge on BINANCE, 70 of room in all: BYBIT 60, then OKX only 10
        d = route_slice(urgency="behind", size=150.0, side="buy", limit=200.03, behind_ioc=True, candidates=cands, ranked=ranked, takers=takers)
        self.assertEqual([(c["rest"], c["qty"]) for c in d["children"]], [("BYBIT", 60.0), ("OKX", 10.0)])
        none = route_slice(urgency="behind", size=10.0, side="buy", limit=199.0, behind_ioc=True, candidates=cands, ranked=ranked, takers=takers)
        self.assertEqual((none["action"], none["reason"], none["children"]), ("NONE", "NO_DEPTH_WITHIN_LIMIT", []))

    def _ranked_parts(self):
        """B2 parts per route: BYBIT->BINANCE rests with a rebate but a larger adverse term; OKX->BINANCE has the dearer hedge. Passive totals: BYBIT 6.0, OKX 7.5."""
        parts = {("BYBIT", "BINANCE"): {"maker_bps": -1.0, "adverse_bps": 2.0, "hedge_taker_bps": 4.0, "hedge_slippage_bps": 1.0},
                 ("OKX", "BINANCE"): {"maker_bps": 0.0, "adverse_bps": 0.5, "hedge_taker_bps": 4.0, "hedge_slippage_bps": 3.0}}
        return {"routes": [{"rest": r, "hedge": h, "eligible": True, "reasons": [], "score": {"total_bps": sum(p.values()), "parts": p}} for (r, h), p in parts.items()]}

    def test_route_slice_behind_cost_route_prices_the_ioc_route_and_spends_a_shared_hedge_room_cheapest_first(self):
        """User 7 Dec (items 9, 11): behind_cost "route": a behind route costs the rest venue's TAKER fee plus its hedge and pair terms (no maker fee, no adverse term: an IOC is not a resting fill);
        the split and a shared hedge room follow that cost. Default "taker_fee": exactly as before (rest taker fee only, the room in route-map order)."""
        from crypto_stat_arb.ems.venue_selector import route_slice
        ranked = self._ranked_parts()
        cands = [{"rest": "OKX", "hedge": "BINANCE", "room": None, "lot": 0.1, "hedge_room": 50.0}, {"rest": "BYBIT", "hedge": "BINANCE", "room": None, "lot": 0.1, "hedge_room": 50.0}]
        takers = {"BYBIT": {"taker_bps": 5.5, "levels": [[200.00, 40.0]]}, "OKX": {"taker_bps": 5.0, "levels": [[200.00, 40.0]]}}
        kw = dict(urgency="behind", size=100.0, side="buy", limit=200.03, behind_ioc=True, candidates=cands, ranked=ranked, takers=takers)
        old = route_slice(**kw)
        self.assertEqual([(c["rest"], c["qty"]) for c in old["children"]], [("OKX", 40.0), ("BYBIT", 10.0)])          # the room in route-map order (today)
        self.assertEqual(old, route_slice(**kw, behind_cost="taker_fee"))                                             # the default, byte for byte
        self.assertNotIn("behind_bps", old["choices"][0])
        new = route_slice(**kw, behind_cost="route")
        self.assertEqual([(c["rest"], c["qty"]) for c in new["children"]], [("BYBIT", 40.0), ("OKX", 10.0)])          # BYBIT 5.5 + 5.0 = 10.5 < OKX 5.0 + 7.0 = 12.0
        self.assertEqual({c["rest"]: c["behind_bps"] for c in new["choices"]}, {"OKX": 12.0, "BYBIT": 10.5})
        one = route_slice(**{**kw, "size": 30.0, "candidates": [{**c, "hedge_room": None} for c in cands]}, behind_cost="route")
        self.assertEqual([(c["rest"], c["qty"]) for c in one["children"]], [("BYBIT", 30.0)])                         # the split itself picks the cheaper ROUTE (taker_fee: OKX)
        self.assertEqual([(c["rest"], c["qty"]) for c in route_slice(**{**kw, "size": 30.0, "candidates": [{**c, "hedge_room": None} for c in cands]})["children"]], [("OKX", 30.0)])
        with self.assertRaises(ValueError):
            route_slice(**kw, behind_cost="maker")

    def test_route_slice_behind_no_depth_ioc_at_limit_sends_one_capped_ioc_as_the_fixed_path(self):
        """User 7 Dec (item 10): behind_no_depth "ioc_at_limit": no level within the limit still sends ONE IOC_CAPPED child at the limit on the cheapest usable route (its room and hedge room),
        as the fixed path does; the venue decides whether it fills. Default "none": NO_DEPTH_WITHIN_LIMIT, nothing sent (as before)."""
        from crypto_stat_arb.ems.venue_selector import route_slice
        ranked = self._ranked_parts()
        cands = [{"rest": "OKX", "hedge": "BINANCE", "room": None, "lot": 0.1, "hedge_room": 8.0}, {"rest": "BYBIT", "hedge": "BINANCE", "room": 6.0, "lot": 0.1, "hedge_room": 8.0}]
        takers = {"BYBIT": {"taker_bps": 5.5, "levels": [[200.00, 40.0]]}, "OKX": {"taker_bps": 5.0, "levels": [[200.00, 40.0]]}}
        kw = dict(urgency="behind", size=10.0, side="buy", limit=199.0, behind_ioc=True, candidates=cands, ranked=ranked, takers=takers)
        self.assertEqual((route_slice(**kw)["action"], route_slice(**kw)["reason"]), ("NONE", "NO_DEPTH_WITHIN_LIMIT"))
        self.assertEqual(route_slice(**kw, behind_no_depth="none"), route_slice(**kw))
        d = route_slice(**kw, behind_no_depth="ioc_at_limit")
        self.assertEqual((d["action"], d["reason"], d["children"]), ("SEND", "IOC_AT_LIMIT_NO_VISIBLE_DEPTH", [{"rest": "OKX", "hedge": "BINANCE", "qty": 8.0, "tactic": "IOC_CAPPED", "limit": 199.0}]))
        d = route_slice(**kw, behind_no_depth="ioc_at_limit", behind_cost="route")                                   # the cheaper ROUTE is BYBIT; its room 6 binds
        self.assertEqual(d["children"], [{"rest": "BYBIT", "hedge": "BINANCE", "qty": 6.0, "tactic": "IOC_CAPPED", "limit": 199.0}])
        with self.assertRaises(ValueError):
            route_slice(**kw, behind_no_depth="always")

    def test_router_passes_the_behind_keys_only_when_set_and_the_record_reproduces_the_decision(self):
        from crypto_stat_arb.ems.risk import RiskLimits
        from crypto_stat_arb.session import TradingSession
        for algo, expect in (({"behind_ioc": True}, {}), ({"behind_ioc": True, "behind_cost": "route", "behind_no_depth": "ioc_at_limit"}, {"behind_cost": "route", "behind_no_depth": "ioc_at_limit"})):
            obs = self._obs("enforce", RiskLimits(venue_cap=100.0, net_ceiling=1000.0), {"BYBIT": 40.0, "OKX": 0.0, "BINANCE": -10.0})
            sent, recs, fake, p = self._router_fake(algo, obs=obs)
            TradingSession._sor_slice(fake, p, 700_000_000_000)
            dec = [kw for n, kw in recs if n == "PARENT_ROUTE_DECISION"][-1]
            self.assertEqual({k: dec[k] for k in ("behind_cost", "behind_no_depth") if k in dec}, expect)

    # ---- Build instructions of 7 Dec, Step 1g: retarget and volume_profile get runtime callers ---------------------------------------------------------------------------------
    def _amend_fake(self, amend, filled=0.0, schedule=None):
        obs = self._obs()
        p = self._parent(obs, qty=150.0, sor={"hedge_ratio": -1.0, "start_check": {"mid": 200.0, "lot": 0.1}})
        p.filled_qty, p.created_ts = filled, 0.0
        obs.schedule, obs.schedule_t0 = list(schedule or [(0.0, 50.0), (300.0, 50.0), (600.0, 50.0)]), 0.0
        recs, sliced = [], []
        book = SimpleNamespace(bids={D("199.9"): D(5)}, asks={D("200.1"): D(5)}, best_bid=D("199.9"), best_ask=D("200.1"))      # mid 200.0
        fake = SimpleNamespace(intent_observer=obs, _sor_parent_cfg={"side": "buy", "target_usd": 30000.0, "cost_band_bps": 15.0, "amend": amend}, _sor_parent_state="open", _sor_parent_id=p.intent_id,
                               _sor_algo={"maker_venue": "BYBIT", "hedge_venue": "BINANCE", "name": "twap"}, _sor_amended=False, books={("BYBIT", "SOL-USDT-PERP"): book, ("BINANCE", "SOL-USDT-PERP"): book},
                               cfg=SimpleNamespace(venues=("BYBIT", "BINANCE"), instrument_id="SOL-USDT-PERP", instruments=SimpleNamespace(get=lambda v, i: SimpleNamespace(quantity_step=D("0.1")))),
                               ledger=SimpleNamespace(record=lambda kind, ts, **kw: recs.append((kind, kw))), _sor_slice=lambda it, now: sliced.append(now))
        return fake, obs, p, recs, sliced

    def test_step1g_a_parent_reduction_goes_through_retarget_and_rescales_the_slices_not_yet_due(self):
        """150 SOL in three slices of 50 at 0, 300 and 600 s. At 400 s (two slices due = 100) the desk cuts the target to USD 24,000 at mid 200 = 120 SOL: retarget sets 120; the one slice
        not yet due is rescaled from 50 to 20, so the schedule ends at 120. Before 400 s nothing happens; afterwards it is not applied again."""
        from crypto_stat_arb.session import TradingSession
        fake, obs, p, recs, sliced = self._amend_fake({"at_s": 400.0, "target_usd": 24000.0}, filled=60.0)
        TradingSession._sor_step(fake, int(399e9))
        self.assertEqual((p.qty, recs), (150.0, []))
        TradingSession._sor_step(fake, int(400e9))
        self.assertEqual(p.qty, 120.0)
        self.assertEqual(obs.schedule, [(0.0, 50.0), (300.0, 50.0), (600.0, 20.0)])
        (kind, row), = recs
        self.assertEqual((kind, row["qty_from"], row["qty_to"], row["mid"], row["target_usd"], row["slices_rescaled"]), ("PARENT_AMENDED", "150.0", "120.0", "200.0", "24000.0", 1))
        self.assertEqual(obs.layer.counts["parent_amends"], 1)                          # the layer's own amend ran (journalled there)
        TradingSession._sor_step(fake, int(401e9))
        self.assertEqual((len(recs), p.qty, len(sliced)), (1, 120.0, 3))                  # once only; the slicing went on at every step

    def test_step1g_a_cut_below_what_is_due_caps_the_due_slices_and_an_increase_or_a_cut_below_the_fills_is_refused(self):
        from crypto_stat_arb.session import TradingSession
        fake, obs, p, recs, _ = self._amend_fake({"at_s": 400.0, "target_usd": 16000.0}, filled=60.0)      # 80 SOL: below the 100 already due, above the 60 filled
        TradingSession._sor_step(fake, int(400e9))
        self.assertEqual((p.qty, obs.schedule), (80.0, [(0.0, 50.0), (300.0, 30.0), (600.0, 0.0)]))
        fake, obs, p, recs, _ = self._amend_fake({"at_s": 400.0, "target_usd": 40000.0})                 # 200 SOL: an increase
        TradingSession._sor_step(fake, int(400e9))
        self.assertEqual((p.qty, recs[0][0], obs.layer.counts["parent_amends"]), (150.0, "PARENT_AMEND_REFUSED", 0))
        self.assertIn("increase", recs[0][1]["reason"])
        fake, obs, p, recs, _ = self._amend_fake({"at_s": 400.0, "target_usd": 10000.0}, filled=60.0)      # 50 SOL: below the 60 already filled
        TradingSession._sor_step(fake, int(400e9))
        self.assertEqual((p.qty, recs[0][0]), (150.0, "PARENT_AMEND_REFUSED"))
        self.assertIn("filled", recs[0][1]["reason"])
        self.assertEqual(obs.schedule, [(0.0, 50.0), (300.0, 50.0), (600.0, 50.0)])                        # a refused amend leaves the schedule alone

    def test_8dec_gap_1g_an_increase_with_increase_admit_passes_the_start_checks_for_the_time_left(self):
        """150 SOL, 60 filled, deadline 5000 s. At 400 s the desk asks for USD 40,000 at mid 200 = 200 SOL (an increase of 50). Time left 4,600 s; participation 0.05 of the forecast volume
        (volume / lookback x time left). Still to trade before the increase: 90. Rate 1.0/s: 230 allowed, room 140: 200 admitted. Rate 0.5/s: 115, room 25: an ENTRY parent is reduced to 175.
        Rate 0.3/s: 69 < 90: nothing can be added, refused. Without increase admit the increase is refused as before."""
        from crypto_stat_arb.session import TradingSession
        for rate, want, kind in ((1.0, 200.0, "PARENT_AMENDED"), (0.5, 175.0, "PARENT_AMENDED"), (0.3, 150.0, "PARENT_AMEND_REFUSED")):
            fake, obs, p, recs, _ = self._amend_fake({"at_s": 400.0, "target_usd": 40000.0, "increase": "admit"}, filled=60.0)
            p.deadline_ts = 5000.0
            fake._sor_parent_cfg.update(lookback_s=100.0, participation=0.05)
            fake._sor_volume, fake._sor_bracket_refusal = rate * 100.0, (lambda venues, now: "")
            TradingSession._sor_step(fake, int(400e9))
            self.assertEqual((p.qty, recs[0][0]), (want, kind), rate)
            inc = [j for j in obs.layer.journal if j.get("event") == "parent_increase"]
            self.assertEqual(len(inc), 1)
            self.assertAlmostEqual(inc[0]["caps"]["participation"], max(0.0, 0.05 * rate * 4600.0 - 90.0))
            if kind == "PARENT_AMEND_REFUSED":
                self.assertIn("increase refused by the admission checks", recs[0][1]["reason"])
            else:
                self.assertAlmostEqual(sum(q for _o, q in obs.schedule), want)                      # the slices not yet due are rescaled up to the new target
        self.assertEqual(obs.layer.counts["parent_increases_refused"], 1)

    def test_step1g_volume_profile_reads_recorded_days_itself_and_says_which_days_it_saw(self):
        """Two recorded sessions, half-day buckets. Day 20000: 3 + 1 in the first half, 4 in the second. Day 20001 (gzip): 2 in the first half. Totals 6 and 4: shares 0.6 and 0.4.
        Rows of another instrument or type are not counted. Funding times default to 00:00, 08:00 and 16:00 UTC of each day seen (ASSUMED 8-hour funding): buckets 0 and 1."""
        import gzip, json
        from crypto_stat_arb.ems.venue_selector import volume_profile
        day = 86400
        row = lambda ts, qty, venue="BYBIT", inst="SOL-USDT-PERP", kind="TRADE": json.dumps({"event_type": kind, "instrument_id": inst, "venue": venue, "exchange_ts_ns": int(ts * 1e9), "quantity": str(qty)})
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "day_a", Path(tmp) / "day_b"
            (a / "part-000").mkdir(parents=True); (a / "part-001").mkdir(); (b / "part-000").mkdir(parents=True)
            (a / "part-000" / "trades.jsonl").write_text("\n".join([row(20000 * day + 100, 3), row(20000 * day + 200, 1, "BINANCE"), row(20000 * day + 300, 9, inst="BTC-USDT-PERP"), row(20000 * day + 400, 9, kind="BOOK")]) + "\n")
            (a / "part-001" / "trades.jsonl").write_text(row(20000 * day + 50000, 4) + "\n")
            with gzip.open(b / "part-000" / "trades.jsonl.gz", "wt") as fh:
                fh.write(row(20001 * day + 10, 2, "BINANCE") + "\n")
            prof = volume_profile((), 43200.0, sessions=[a, b], instrument_id="SOL-USDT-PERP")
            self.assertEqual([round(x, 12) for x in prof["shares"]], [0.6, 0.4])
            self.assertEqual((prof["days"], prof["day_first"], prof["day_last"], prof["prints"], prof["prints_per_venue"]), (2, 20000, 20001, 4, {"BINANCE": 2, "BYBIT": 2}))
            self.assertEqual(prof["funding_buckets"], [0, 1])
            self.assertEqual(volume_profile([(20000 * day + 100, 3.0), (20000 * day + 50000, 1.0)], 43200.0), {"bucket_s": 43200.0, "shares": [0.75, 0.25], "funding_buckets": [], "days": 1})   # without sessions: as before
            with self.assertRaisesRegex(ValueError, "instrument_id"):
                volume_profile((), 43200.0, sessions=[a])
            with self.assertRaisesRegex(ValueError, "no part"):
                volume_profile((), 43200.0, sessions=[Path(tmp) / "missing"], instrument_id="SOL-USDT-PERP")

    def test_step1g_a_profile_holding_the_parents_own_day_is_declined_as_look_ahead(self):
        from crypto_stat_arb.session import TradingSession
        recs = []
        book = SimpleNamespace(bids={D("199.9"): D(5)}, asks={D("200.1"): D(5)}, best_bid=D("199.9"), best_ask=D("200.1"))
        now = int((20001 * 86400 + 3600) * 1e9)                                                            # the parent would open on day 20001
        fake = SimpleNamespace(intent_observer=self._obs(), _sor_parent_cfg={"side": "buy", "target_usd": 30000.0, "cost_band_bps": 15.0, "lookback_s": 900.0, "duration_s": 3600.0}, _sor_parent_state="waiting",
                               _sor_first_ns=now - int(901e9), _sor_volume=1000.0, _sor_algo={"maker_venue": "BYBIT", "hedge_venue": "BINANCE", "name": "vwap"}, _sor_profile={"day_first": 20000, "day_last": 20001, "days": 2, "prints": 4},
                               books={("BYBIT", "SOL-USDT-PERP"): book}, cfg=SimpleNamespace(venues=("BYBIT",), instrument_id="SOL-USDT-PERP"), ledger=SimpleNamespace(record=lambda kind, ts, **kw: recs.append((kind, kw))))
        TradingSession._sor_step(fake, now)
        self.assertEqual((fake._sor_parent_state, recs[0][0]), ("declined", "PARENT_DECLINED"))
        self.assertIn("look-ahead", recs[0][1]["reason"])

    def _router_fake(self, algo, obs=None, size_due=150.0, route_inputs=None, steps=None):
        """Three fake venues: BYBIT and OKX rest, both hedged on BINANCE (the route map); books with levels as dicts (price -> qty), as the core book holds them."""
        from crypto_stat_arb.ems.venue_selector import RouteCost, VenueRoleState
        sent, recs = [], []
        obs = obs or self._obs()
        p = self._parent(obs, qty=size_due, sor={"hedge_ratio": -1.0})
        p.worst_price = 200.0345
        obs.schedule, obs.schedule_t0 = [(0.0, 50.0), (300.0, 50.0), (600.0, 50.0)], 0.0
        def book(bids, asks):
            return SimpleNamespace(bids={D(k): D(v) for k, v in bids.items()}, asks={D(k): D(v) for k, v in asks.items()}, best_bid=max(D(k) for k in bids), best_ask=min(D(k) for k in asks), last_event_id="e")
        books = {("BYBIT", "SOL-USDT-PERP"): book({"199.9": 100}, {"200.00": 20, "200.02": 50, "200.05": 100}), ("OKX", "SOL-USDT-PERP"): book({"199.95": 100}, {"200.01": 30, "200.04": 100}),
                 ("BINANCE", "SOL-USDT-PERP"): book({"199.95": 500}, {"200.05": 500})}
        ok = dict(contract_permitted=True, feed_healthy=True, account_confirmed=True, margin_reserved=True, inventory_ok=True, lot_tick_notional_ok=True, position_mode_ok=True, message_budget_ok=True, pair_owner_ok=True)
        states = [VenueRoleState(v, r, **ok) for v in ("BINANCE", "BYBIT", "OKX") for r in ("rest", "hedge")]
        maker = {"BYBIT": 1.0, "OKX": 0.5, "BINANCE": 2.0}
        costs = [RouteCost(r, h, {"maker_bps": maker[r], "hedge_taker_bps": 4.0, "hedge_slippage_bps": 0.0}) for r in ("BINANCE", "BYBIT", "OKX") for h in ("BINANCE", "BYBIT", "OKX") if r != h]
        fees = SimpleNamespace(raw_rate_bps=lambda v, i, liq, now: {"BYBIT": 5.5, "OKX": 5.0, "BINANCE": 4.0}[v])
        fake = SimpleNamespace(intent_observer=obs, _sor_algo={"maker_venue": "BYBIT", "hedge_venue": "BINANCE", "router": "per_slice", "routes": [("BYBIT", "BINANCE"), ("OKX", "BINANCE")], **algo},
                               _sor_slice_k=0, _sor_last_send_ns=0, _sor_sends=0,
                               cfg=SimpleNamespace(instrument_id="SOL-USDT-PERP", sor={}, instruments=SimpleNamespace(get=lambda v, i: SimpleNamespace(quantity_step=D((steps or {}).get(v, "0.1")), tick_size=D("0.01")), fee_schedule=fees)),
                               books=books, route_inputs=route_inputs or (lambda **kw: {"states": states, "costs": costs, "not_evaluable_passes": ()}),
                               _dispatch=lambda strat, opp, now, wall, primary_ioc_cap=None, rest_venue=None: sent.append((rest_venue, strat.maker_venue_of(opp.opportunity_id), opp, primary_ioc_cap))
                               or SimpleNamespace(state=SimpleNamespace(value="WORKING"), terminal_outcome="", transitions=[]),
                               _sor_parent_cfg={}, _sor_room_out=False, _dispatch_stop="", wall_ns=lambda: 0, ledger=SimpleNamespace(record=lambda name, ts, **kw: recs.append((name, kw))),
                               oms=SimpleNamespace(eligibility_policy=None, hidden_venues=None, plans={}, realism_counters={}))
        return sent, recs, fake, p

    def test_router_per_slice_rests_on_the_cheapest_route_and_tells_dispatch_the_rest_venue(self):
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p = self._router_fake({})
        TradingSession._sor_slice(fake, p, 1_000_000_000)                                 # 1 s: 50 due, on schedule: OKX rests (maker 0.5 + 4.0 < BYBIT 1.0 + 4.0)
        ((rest, maker_of, opp, cap),) = sent
        self.assertEqual((rest, maker_of, opp.buy_venue, opp.sell_venue, opp.quantity, cap), ("OKX", "OKX", "OKX", "BINANCE", D("50.0"), None))
        row = [kw for n, kw in recs if n == "PARENT_SLICE"][-1]
        self.assertEqual((row["router"], row["maker_venue"], row["hedge_venue"], row["tactic"], row["sent"]), ("per_slice", "OKX", "BINANCE", "PASSIVE", True))

    def test_router_per_slice_behind_splits_and_the_record_reproduces_the_decision(self):
        from crypto_stat_arb.ems.risk import RiskLimits
        from crypto_stat_arb.ems.venue_selector import _route_inputs_from_record, rank_routes, route_slice
        from crypto_stat_arb.session import TradingSession
        obs = self._obs("enforce", RiskLimits(venue_cap=100.0, net_ceiling=1000.0), {"BYBIT": 40.0, "OKX": 0.0, "BINANCE": -10.0})   # BINANCE sell room 90: both children fit (60 + 30)
        sent, recs, fake, p = self._router_fake({"behind_ioc": True}, obs=obs)
        TradingSession._sor_slice(fake, p, 700_000_000_000)                               # 700 s: 150 due, 0 filled: behind
        self.assertEqual([(r, o.buy_venue, o.sell_venue, o.quantity, c) for r, _m, o, c in sent],
                         [("BYBIT", "BYBIT", "BINANCE", D("60.0"), D("200.03")), ("OKX", "OKX", "BINANCE", D("30.0"), D("200.03"))])   # BYBIT room 60; OKX depth to 200.03 is 30
        ((_n, dec),) = [(n, kw) for n, kw in recs if n == "PARENT_ROUTE_DECISION"]
        routes = []                                                                       # owner 6 Dec fix: each route ranked from its OWN inputs (evaluated at the quantity it can take)
        for c in dec["candidates"]:
            states, costs, nep = _route_inputs_from_record(dec["route_inputs"][f'{c["rest"]}>{c["hedge"]}'])
            routes += [r for r in rank_routes(states, costs, fixed=tuple(dec["fixed"]), not_evaluable_passes=nep)["routes"] if (r["rest"], r["hedge"]) == (c["rest"], c["hedge"])]
        again = route_slice(urgency=dec["urgency"], size=dec["size"], side=dec["side"], limit=dec["limit"], behind_ioc=dec["behind_ioc"], candidates=dec["candidates"], takers=dec["takers"],
                            ranked={"routes": routes})
        self.assertEqual({x: again[x] for x in ("schema", "action", "reason", "children", "choices")}, dec["decision"])
        self.assertEqual([r["child"] for n, r in recs if n == "PARENT_SLICE"], [0, 1])
        self.assertEqual([c.get("hedge_room") for c in dec["candidates"]], [90.0, 90.0])     # cap 100 + base -10: 90 >= 60 + 30

    def _qty_route_inputs(self, base, cap, steps):
        """A route_inputs stand-in that, as the session's, checks inventory (position plus the leg against the venue cap) and the lot (the quantity on each venue's step) AT THE QUANTITY GIVEN."""
        from crypto_stat_arb.ems.venue_selector import RouteCost, VenueRoleState
        def ri(*, role, side, qty, now_ns):
            q, out = float(qty), []
            for v in ("BINANCE", "BYBIT", "OKX"):
                for r in ("rest", "hedge"):
                    signed = q if (side == "buy") == (r == "rest") else -q
                    step = float(steps.get(v, "0.1"))
                    out.append(VenueRoleState(v, r, contract_permitted=True, feed_healthy=True, account_confirmed=True, margin_reserved=True, position_mode_ok=True, message_budget_ok=True,
                                              pair_owner_ok=True, inventory_ok=abs(base.get(v, 0.0) + signed) <= cap + 1e-9, lot_tick_notional_ok=abs(round(q / step) * step - q) < 1e-9))
            maker = {"BYBIT": 1.0, "OKX": 0.5, "BINANCE": 2.0}
            costs = [RouteCost(a, b, {"maker_bps": maker[a], "hedge_taker_bps": 4.0, "hedge_slippage_bps": 0.0}) for a in maker for b in maker if a != b]
            return {"states": out, "costs": costs, "not_evaluable_passes": ()}
        return ri

    def test_router_evaluates_each_route_at_what_it_can_take_not_the_whole_slice(self):
        """Owner 6 Dec (rec3v run, defect 1): a behind slice of 150 with venue cap 100 (BYBIT +40, OKX 0, BINANCE -10) was refused on inventory on every route (the whole 150 checked), though the
        room clip leaves BYBIT->BINANCE 60 and OKX->BINANCE 90. Each route is now evaluated at min(size, its room): both eligible, and the split sends what fits."""
        from crypto_stat_arb.ems.risk import RiskLimits
        from crypto_stat_arb.session import TradingSession
        base = {"BYBIT": 40.0, "OKX": 0.0, "BINANCE": -10.0}
        obs = self._obs("enforce", RiskLimits(venue_cap=100.0, net_ceiling=1000.0), base)
        sent, recs, fake, p = self._router_fake({"behind_ioc": True}, obs=obs, route_inputs=self._qty_route_inputs(base, 100.0, {}))
        TradingSession._sor_slice(fake, p, 700_000_000_000)
        dec = [kw for n, kw in recs if n == "PARENT_ROUTE_DECISION"][-1]
        self.assertEqual(dec["decision"]["action"], "SEND", dec["decision"])
        self.assertEqual([c["eligibility_qty"] for c in dec["candidates"]], [60.0, 90.0])
        self.assertTrue(sent)

    def test_router_lot_is_the_larger_of_rest_and_hedge_steps(self):
        """Owner 6 Dec (rec3v run, defect 2): with OKX on a 0.01 step the slice size was floored to 0.01 and then refused on BYBIT's 0.1 step. Each route's quantity is now floored to the larger of
        its rest and hedge steps (BYBIT->BINANCE 0.1, OKX->BINANCE 0.1 here as BINANCE is 0.1), so it is never refused on the lot."""
        from crypto_stat_arb.session import TradingSession
        steps = {"OKX": "0.01", "BYBIT": "0.1", "BINANCE": "0.1"}
        obs = self._obs()
        sent, recs, fake, p = self._router_fake({}, obs=obs, route_inputs=self._qty_route_inputs({}, 1e9, steps), steps=steps)
        obs.schedule = [(0.0, 50.05), (300.0, 50.0), (600.0, 50.0)]                        # 50.05 due: not on BYBIT's 0.1 step
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        dec = [kw for n, kw in recs if n == "PARENT_ROUTE_DECISION"][-1]
        self.assertEqual([c["eligible"] for c in dec["decision"]["choices"]], [True, True], dec["decision"]["choices"])
        self.assertEqual([c["lot"] for c in dec["candidates"]], [0.1, 0.1])
        self.assertEqual(sent[0][2].quantity, D("50.0"))

    def test_router_per_slice_nothing_left_is_recorded_once(self):
        from crypto_stat_arb.ems.risk import RiskLimits
        from crypto_stat_arb.session import TradingSession
        base = {"BYBIT": 100.0, "OKX": 100.0, "BINANCE": -100.0}
        obs = self._obs("enforce", RiskLimits(venue_cap=100.0, net_ceiling=1000.0), base)
        sent, recs, fake, p = self._router_fake({"behind_ioc": True}, obs=obs)
        for t in (700, 706, 712):
            TradingSession._sor_slice(fake, p, t * 1_000_000_000)
        self.assertEqual(sent, [])
        self.assertEqual([kw["why"] for n, kw in recs if n == "PARENT_SLICE"], ["router: VENUE_CAP_NOTHING_LEFT"])
        self.assertEqual(len([1 for n, _kw in recs if n == "PARENT_ROUTE_DECISION"]), 1)

    # ---- user 6 Dec ("Yes, make the record-only change"): what is due and unfilled, below every route's minimum order, is written once per slice and amount; still evaluated each time ---------------
    def test_route_slice_names_a_candidate_below_one_lot(self):
        from crypto_stat_arb.ems.venue_selector import route_slice
        cands = [{"rest": "BYBIT", "hedge": "OKX", "room": None, "lot": 0.1, "eligibility_qty": 0.0}, {"rest": "OKX", "hedge": "BINANCE", "room": None, "lot": 0.01}]
        d = route_slice(urgency="on_schedule", size=0.01, side="buy", limit=None, behind_ioc=False, candidates=cands, ranked={"routes": []})
        self.assertEqual((d["action"], d["reason"], [c["reasons"] for c in d["choices"]]), ("NONE", "NO_ELIGIBLE_ROUTE", [["BELOW_ONE_LOT"], ["NO_RANKED_ROUTE"]]))

    def _shortfall_router(self, bad, filled=149.95):
        """BYBIT>BINANCE (lot 0.1) and OKX>BINANCE (lot 0.01); 0.05 due and unfilled, nothing working. `bad`: check name -> False on every state (mutable)."""
        from crypto_stat_arb.ems.venue_selector import RouteCost, VenueRoleState
        ok = dict(contract_permitted=True, feed_healthy=True, account_confirmed=True, margin_reserved=True, inventory_ok=True, lot_tick_notional_ok=True, position_mode_ok=True, message_budget_ok=True, pair_owner_ok=True)
        costs = [RouteCost(r, h, {"maker_bps": 1.0, "hedge_taker_bps": 4.0, "hedge_slippage_bps": 0.0}) for r in ("BINANCE", "BYBIT", "OKX") for h in ("BINANCE", "BYBIT", "OKX") if r != h]
        inputs = lambda **kw: {"states": [VenueRoleState(v, r, **{**ok, **bad}) for v in ("BINANCE", "BYBIT", "OKX") for r in ("rest", "hedge")], "costs": costs, "not_evaluable_passes": ()}
        sent, recs, fake, p = self._router_fake({}, route_inputs=inputs, steps={"OKX": "0.01", "BINANCE": "0.01"})
        p.filled_qty = filled
        return sent, recs, fake, p

    def test_router_shortfall_below_the_minimum_is_written_once_and_still_evaluated(self):
        from crypto_stat_arb.session import TradingSession
        bad = {"lot_tick_notional_ok": False}
        sent, recs, fake, p = self._shortfall_router(bad)
        for t in (700, 706, 712):
            TradingSession._sor_slice(fake, p, t * 1_000_000_000)
        self.assertEqual(sent, [])
        self.assertEqual([(r["why"], r["shortfall"]) for n, r in recs if n == "PARENT_SLICE"], [("router: SHORTFALL_BELOW_MINIMUM", 0.05)])
        dec = [kw for n, kw in recs if n == "PARENT_ROUTE_DECISION"]
        self.assertEqual(len(dec), 1)
        self.assertEqual(sorted(tuple(c["reasons"]) for c in dec[0]["decision"]["choices"]),
                         [("BELOW_ONE_LOT",), ("rest:OKX:LOT_TICK_NOTIONAL_INVALID", "hedge:BINANCE:LOT_TICK_NOTIONAL_INVALID")])
        bad.clear()                                                                       # still evaluated each time: once sendable it is sent and the latch clears
        TradingSession._sor_slice(fake, p, 718 * 1_000_000_000)
        self.assertEqual((len(sent), sent[0][2].quantity, fake._sor_below_min), (1, D("0.05"), None))
        sent, recs, fake, p = self._shortfall_router({"lot_tick_notional_ok": False}, filled=99.95)   # mid-parent (100 due at 300 s): once per slice and amount as well
        for t in (310, 316, 322):
            TradingSession._sor_slice(fake, p, t * 1_000_000_000)
        p.filled_qty = 99.96                                                              # a new amount: written again
        TradingSession._sor_slice(fake, p, 328 * 1_000_000_000)
        self.assertEqual([r["shortfall"] for n, r in recs if n == "PARENT_SLICE"], [0.05, 0.04])

    def test_router_other_no_eligible_route_still_writes_every_row(self):
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p = self._shortfall_router({"feed_healthy": False})
        for t in (700, 706, 712):
            TradingSession._sor_slice(fake, p, t * 1_000_000_000)
        self.assertEqual([kw["why"] for n, kw in recs if n == "PARENT_SLICE"], ["router: NO_ELIGIBLE_ROUTE"] * 3)

    def test_fixed_pair_shortfall_below_one_lot_is_written_once_per_slice(self):
        from crypto_stat_arb.session import TradingSession
        sent, recs = [], []
        obs = self._obs()
        p = self._parent(obs, qty=150.0)
        obs.schedule, obs.schedule_t0 = [(0.0, 50.0), (300.0, 50.0), (600.0, 50.0)], 0.0
        fake = SimpleNamespace(intent_observer=obs, _sor_algo={"maker_venue": "BYBIT", "hedge_venue": "BINANCE"}, _sor_slice_k=0, _sor_last_send_ns=0, _sor_sends=0,
                               cfg=SimpleNamespace(instrument_id="SOL-USDT-PERP", instruments=SimpleNamespace(get=lambda v, i: SimpleNamespace(quantity_step=D("0.1")))), books={},
                               _dispatch=lambda *a, **k: sent.append(a), _sor_parent_cfg={}, _sor_room_out=False, _dispatch_stop="", wall_ns=lambda: 0,
                               ledger=SimpleNamespace(record=lambda name, ts, **kw: recs.append((name, kw))), oms=SimpleNamespace(eligibility_policy=None, hidden_venues=None))
        p.filled_qty = 99.95                                                              # 100 due at 300 s, 0.05 unfilled, below BYBIT's 0.1 step
        for t in (310, 316, 322):
            TradingSession._sor_slice(fake, p, t * 1_000_000_000)
        p.filled_qty = 149.95                                                             # the next slice: the same amount, written once for that slice
        for t in (700, 706):
            TradingSession._sor_slice(fake, p, t * 1_000_000_000)
        self.assertEqual([(kw["why"], kw["slice"], kw["shortfall"], kw["lot"]) for n, kw in recs],
                         [("SHORTFALL_BELOW_MINIMUM", 2, 0.05, 0.1), ("SHORTFALL_BELOW_MINIMUM", 3, 0.05, 0.1)])
        self.assertEqual(sent, [])

    def test_dynamic_role_route_decisions_go_to_the_route_record_file(self):
        """Item 3: the existing route record writer (write_route_records, shadow) also writes a dynamic_role run's DYNAMIC_ROUTE_DECISION rows to session_route_decisions.jsonl; none = no file;
        any other mode = no file, as before."""
        import json as _json
        led = [{"event_type": "DYNAMIC_ROUTE_DECISION", "ts_ns": 1, "action": "NO_ROUTE", "reason": "FIXED_NOT_HEALTHY", "inputs": {"chosen": "BYBIT"}}, {"event_type": "PARENT_SLICE", "ts_ns": 2}]
        layer = lambda mode: SimpleNamespace(cfg=SimpleNamespace(routing_mode=mode))
        with tempfile.TemporaryDirectory() as tmp:
            got = sr.write_route_records(layer("dynamic_role"), Path(tmp), led)
            rows = [_json.loads(x) for x in (Path(tmp) / sr.ROUTE_RECORD_FILE).read_text().splitlines()]
            self.assertEqual((got["records"], [(r["event_type"], r["reason"], r["inputs"]) for r in rows]), (1, [("DYNAMIC_ROUTE_DECISION", "FIXED_NOT_HEALTHY", {"chosen": "BYBIT"})]))
        for mode, events in (("dynamic_role", led[1:]), ("fixed", led), ("dynamic_role", None)):
            with tempfile.TemporaryDirectory() as tmp:
                self.assertIsNone(sr.write_route_records(layer(mode), Path(tmp), events))
                self.assertFalse((Path(tmp) / sr.ROUTE_RECORD_FILE).exists())

    # ── Optimal-execution order of 11 Dec (owner: "One-leg parent orders"; sor.parent.one_leg, absent = today's refusal) ─────────────────────────────────────────────────────────────
    def _one_leg_fake(self, mode="off", settings_extra=None):
        """The S1 fake parent (buy 150, slices every 300 s) made one-leg: it executes on BYBIT, no hedge venue. BYBIT asks 10 @ 200.00, 100 @ 200.05, 1000 @ 200.10 (the side a buy child takes);
        BYBIT mids fed to the 30 s tracker."""
        sent, recs, fake, p, _s, _e = self._adaptive_fake("shadow" if mode == "off" else mode, settings_extra)
        if mode == "off":
            fake._sor_adaptive_vol = None
            del fake._sor_algo["adaptive"], fake._sor_algo["adaptive_settings"]
        fake._sor_algo.update(hedge_venue="", one_leg=True)
        book = lambda bids, asks: SimpleNamespace(bids={D(k): D(v) for k, v in bids.items()}, asks={D(k): D(v) for k, v in asks.items()}, best_bid=D(max(bids, key=float)),
                                                  best_ask=D(min(asks, key=float)), last_event_id="m")
        fake.books = {("BYBIT", "SOL-USDT-PERP"): book({"199.9": "5"}, {"200.00": "10", "200.05": "100", "200.10": "1000"})}
        if fake._sor_adaptive_vol is not None:
            for i, m in enumerate([200.0, 200.1, 200.0, 200.2, 200.1, 200.0, 200.1]):
                fake._sor_adaptive_vol.on_mid("BYBIT", float(i), m)
        calls = []
        fake._dispatch = lambda strat, opp, now, wall, primary_ioc_cap=None, one_leg_side=None: (calls.append(one_leg_side), sent.append((opp, primary_ioc_cap)))[0] or SimpleNamespace(
            state=SimpleNamespace(value="WORKING"), terminal_outcome="", transitions=[])
        return sent, recs, fake, p, calls

    def test_one_leg_slice_rests_on_one_venue_with_no_hedge_leg(self):
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p, calls = self._one_leg_fake()
        TradingSession._sor_slice(fake, p, 1_000_000_000)                                 # slice 1: 50 due, on schedule: one post-only child
        ((opp, cap),) = sent
        self.assertEqual((opp.buy_venue, opp.sell_venue, opp.buy_price, opp.sell_price, opp.quantity, cap), ("BYBIT", "BYBIT", D("199.9"), D("199.9"), D("50.0"), None))
        self.assertEqual(calls, [Side.BUY])
        row = recs[-1][1]
        self.assertEqual((row["one_leg"], row["hedge_venue"], row["tactic"], row["sent"]), (True, "", "PASSIVE", True))

    def test_one_leg_slice_behind_takes_as_an_ioc_at_the_parent_cap(self):
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p, calls = self._one_leg_fake()
        TradingSession._sor_slice(fake, p, 700_000_000_000)                               # 150 due at 700 s, nothing filled: behind
        ((opp, cap),) = sent
        self.assertEqual((cap, opp.quantity, recs[-1][1]["tactic"], calls), (D("200.03"), D("150.0"), "IOC_CAPPED", [Side.BUY]))

    def test_one_leg_adaptive_reads_the_execution_venue_outright(self):
        from crypto_stat_arb.ems.venue_selector import book_eta
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p, calls = self._one_leg_fake("shadow")
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        ad = recs[-1][1]["adaptive"]
        self.assertEqual((ad["status"], ad["risk_basis"]), ("ok", "outright"))
        self.assertTrue(ad["sigma_source"].startswith("BYBIT mid"))
        want = book_eta([(D("200.00"), D("10")), (D("200.05"), D("100")), (D("200.10"), D("1000"))], 50.0, 300.0)["eta"]      # the asks a buy child takes, best first
        self.assertAlmostEqual(ad["eta_used"], want)
        self.assertEqual(sent[0][0].quantity, D("50.0"))                                  # shadow: the fixed child is sent
        sent, recs, fake, p, calls = self._one_leg_fake("enforce")                        # enforce (TEST profiles only at start): the controller's child
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        ad = recs[-1][1]["adaptive"]
        self.assertTrue(ad["enforced"])
        self.assertEqual(sent[0][0].quantity, D(str(round(ad["child"], 1))))
        self.assertEqual(calls, [Side.BUY])

    def test_one_leg_parent_is_refused_when_the_switch_is_off_and_checked_when_on(self):
        from crypto_stat_arb.execution import DispatchPolicy
        from crypto_stat_arb.session import TradingSession
        base = {"side": "buy", "target_usd": 1e5, "purpose": "hedge", "duration_s": 600, "lookback_s": 60, "cost_band_bps": 15}
        algo = {"name": "twap", "slices": 4}
        mk = lambda c: SimpleNamespace(intent_observer=object(), oms=SimpleNamespace(dispatch_policy=DispatchPolicy.FILL_TRIGGERED), _sor_parent_cfg=c)
        with self.assertRaisesRegex(ValueError, "sor.parent.hedge_ratio must be -1.0: every increment is a hedged pair .* a one-leg parent is not built"):     # absent: today's refusal, word for word
            TradingSession._sor_parent_setup(mk({**base, "hedge_ratio": 0.0, "algo": algo}), SimpleNamespace())
        for bad in ({**base, "one_leg": True, "hedge_ratio": -1.0, "algo": algo}, {**base, "one_leg": True, "hedge_ratio": 0.0}, {**base, "one_leg": "yes", "hedge_ratio": 0.0, "algo": algo}):
            with self.assertRaisesRegex(ValueError, "one_leg", msg=str(bad)):
                TradingSession._sor_parent_setup(mk(bad), SimpleNamespace())

    def test_one_leg_parent_admits_only_one_leg_children_and_a_hedged_parent_none(self):
        obs = self._obs()
        p = self._parent(obs, sor={"hedge_ratio": 0.0})
        hedged = self._pkg("BUY", 10.0)
        hedged.opportunity = SimpleNamespace(buy_venue="BINANCE", sell_venue="BYBIT")
        one = self._pkg("BUY", 10.0)
        one.parent_id, one.opportunity = "plan-one", SimpleNamespace(buy_venue="BYBIT", sell_venue="BYBIT")
        self.assertIsNone(obs.admit(hedged, 2.0))                                         # no one-leg parent anywhere: as before
        obs.one_leg_parents.add(p.intent_id)
        self.assertTrue(obs.admit(hedged, 2.0).startswith("PARENT_ONE_LEG"))             # a strategy's hedged package is not an increment of a one-leg parent
        self.assertIsNone(obs.admit(one, 2.0))
        obs.one_leg_parents = {"another-parent"}
        self.assertTrue(obs.admit(one, 2.0).startswith("PARENT_ONE_LEG"))                # a one-leg child joins a one-leg parent only

    def test_one_leg_layer_admission_books_one_leg(self):
        from crypto_stat_arb.ems.risk import RiskLimits
        obs = self._obs("enforce", RiskLimits(venue_cap=1000.0, net_ceiling=160.0), {})
        p = self._parent(obs, qty=150.0, sor={"hedge_ratio": 0.0, "reserve_at_admission": True, "hold_venues": {"maker": "BYBIT", "hedge": ""}})
        legs = obs.layer._parent_hold_legs[p.intent_id]
        self.assertEqual([(v, sd, r) for _k, v, sd, r in legs], [("BYBIT", "buy", 1.0)])  # the maker leg only: no hedge leg is held

    # ── Optimal-execution order of 11 Dec: the hedge-leg controller in a recorded replay (the v1_5 fixture) ─────────────────────────────────────────────────────────────────────────
    HEDGE_ADAPTIVE = {"normal_horizon_s": 2.0, "eta0": 0.001, "sigma0": 0.004, "dt_s": 0.5, "round_trip_s": 0.2, "label": "test 11 Dec, ASSUMED",
                      "eta0_basis": {"dt_s": 0.5, "venue": "BINANCE", "side": "both", "quantity_rule": "test: the hedge quantity left", "days": ["2026-10-29"]}, "sigma0_basis": "outright"}   # G8 (Block G)

    def test_hedge_controller_shadow_changes_no_order_in_a_replay_and_enforce_is_for_test_profiles(self):
        from unittest import mock
        from crypto_stat_arb import config as core_config
        with tempfile.TemporaryDirectory() as tmp:
            off, _ = _shadow_run(Path(tmp) / "off")
            sh, _ = _shadow_run(Path(tmp) / "shadow", hedge={"adaptive_schedule": "shadow", "adaptive_schedule_settings": self.HEDGE_ADAPTIVE})
            key = lambda r: [(p.parent_id, [(c.venue, c.side, str(c.quantity), str(c.limit_price), c.state.value, str(c.filled_quantity)) for c in p.children])
                             for p in r.session.oms.plans.values()]
            self.assertEqual(key(sh), key(off))                                                           # shadow: every plan and order the same
            rows = [e for e in sh.session.ledger.events if e["event_type"] == "HEDGE_ADAPTIVE"]
            self.assertEqual(len(rows), len([e for e in off.session.ledger.events if e["event_type"] == "HEDGE_CHAIN_OPENED"]))      # one row per maker fill's hedge decision
            self.assertTrue(rows and all(r["mode"] == "shadow" and "sent_fixed" in r for r in rows))
            with self.assertRaisesRegex(ValueError, "TEST profile only"):
                _shadow_run(Path(tmp) / "refused", hedge={"adaptive_schedule": "enforce", "adaptive_schedule_settings": self.HEDGE_ADAPTIVE})
            with mock.patch.dict(core_config.PROFILE_LIFECYCLE, {"perp_perp_maker_taker_v1_5": "TEST"}):
                with self.assertRaisesRegex(ValueError, r"eta0_basis venue BYBIT is not the hedge venue\(s\) \['BINANCE'\]"):     # G8c (Block G): the venue at session start
                    _shadow_run(Path(tmp) / "wrong_venue", hedge={"adaptive_schedule": "enforce", "adaptive_schedule_settings": {
                        **self.HEDGE_ADAPTIVE, "eta0_basis": {**self.HEDGE_ADAPTIVE["eta0_basis"], "venue": "BYBIT"}}})
                en, _ = _shadow_run(Path(tmp) / "enforced", hedge={"adaptive_schedule": "enforce", "adaptive_schedule_settings": self.HEDGE_ADAPTIVE})
            rows = [e for e in en.session.ledger.events if e["event_type"] == "HEDGE_ADAPTIVE"]
            self.assertTrue(rows)
            for r in rows:                                                                                # every decision inside the deadline; the last takes the rest
                self.assertTrue(r["time_left_s"] is None or r["time_left_s"] > 0 or r["send"] == r["remaining"])
            self.assertEqual(en.session.oms._hedge_sched, {})


class SorV122Profile(unittest.TestCase):
    """SOR AND DESK ORDER (owner 5 Dec): "v1_21 + sor (Recommended)": v1_22 equals v1_21 except its name, description and the one sor block; no parent is written in the profile."""

    def test_v1_22_is_v1_21_plus_the_sor_block(self):
        from crypto_stat_arb.config import PROFILE_LIFECYCLE, TEST
        from new_backtest.profiles import load_profile
        a, b = dict(load_profile("perp_perp_maker_taker_v1_21")), dict(load_profile("perp_perp_maker_taker_v1_22"))
        self.assertEqual(sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k) and not k.startswith("_")), ["description", "impact", "name", "sor", "split"])   # owner 6 Dec: impact and split (record only) are in v1_21, not v1_22; owner 7 Dec ("Yes, both"): the operations blocks are now equal
        # owner 5 Dec "fix all these": the only other differences are the SOR open items 4-6 switches (v1_22 is TEST)
        mw_a, mw_b = a["oms"]["session_limits"]["margin_warning"], b["oms"]["session_limits"]["margin_warning"]
        self.assertEqual((mw_a, b["oms"]), (mw_b, a["oms"]))                                  # owner 10 Dec ("Everything built"): on in v1_20, v1_21 and v1_22: v1_21 now sets the two margin_warning flags too (SOR open items 5-6)
        self.assertEqual((mw_a["resting_live_only"], mw_a["beyond_tiers_reason"]), (True, True))
        self.assertEqual(b["operations"], a["operations"])                       # owner 7 Dec ("Yes, both"): v1_21 now sets economics_open_basis too (it was v1_22's one operations difference, SOR open item 4)
        self.assertIs(b["operations"]["economics_open_basis"], True)
        self.assertIs(b["operations"]["monitor_session_state"], True)
        self.assertNotIn("sor", a)
        self.assertNotIn("parent", b["sor"])
        self.assertEqual((b["sor"]["margin"]["plan"], b["sor"]["margin"]["pause"]), (0.5, 0.6))
        self.assertEqual(PROFILE_LIFECYCLE["perp_perp_maker_taker_v1_22"], TEST)


class Step7PlanChoiceInTheRouteRecord(unittest.TestCase):
    """Build instructions of 7 Dec, Step 7b and 7e, on the recorded test replay (v1_5 fixture, SYNTHETIC plan settings): with execution.hedge.plan_choice shadow every hedge's candidate plans, their
    scores, the winner and why are in the hash-chained route record, which reproduces them from its own inputs; nothing that trades changes. enforce is refused outside a TEST profile."""

    PLAN = {"caps_bps": [2.0, 5.0, 10.0], "chunks": [1, 2], "chunk_interval_s": 0.2, "deadline_s": 2.0, "weights": {"tail": 0.5, "residual": 50.0, "deadline": 20.0, "label": "ASSUMED (test)"}}

    def test_shadow_records_every_candidate_in_the_chain_and_changes_nothing_that_trades(self):
        from crypto_stat_arb.ems.venue_selector import HEDGE_PLAN_SCHEMA, reproduce_route_decision, verify_route_chain
        rows = lambda d, f: [json.loads(x) for x in (d / f).read_text().splitlines()]
        bare = lambda d, f: [{k: v for k, v in r.items() if k != "ledger_event_id"} for r in rows(d, f)]
        with tempfile.TemporaryDirectory() as tmp:
            off, on = Path(tmp) / "off", Path(tmp) / "on"
            _shadow_run(off, "shadow")
            replay, _ = _shadow_run(on, "shadow", hedge={"plan_choice": "shadow", "plan": self.PLAN})
            self.assertEqual(rows(off, "session_orders.jsonl"), rows(on, "session_orders.jsonl"))
            self.assertEqual(bare(off, "session_fills.jsonl"), bare(on, "session_fills.jsonl"))            # the added ledger row moves the later row ids, nothing else
            layer = replay.session.intent_observer.layer
            recs = json.loads(json.dumps(layer.route_records, default=str))                               # as written to and read from a file
            self.assertEqual(layer.route_record_errors, 0)
            self.assertTrue(verify_route_chain(recs)["ok"])
            hedges = [r for r in recs if r["inputs"]["order"]["leg"] == "hedge"]
            first = [r for r in hedges if "plan_choice" in r["decision"]]
            chains = [e for e in replay.session.ledger.events if e["event_type"] == "HEDGE_CHAIN_BOOK_COST"]
            self.assertGreater(len(first), 0)
            self.assertEqual(len(first), len(chains))                                                     # one per hedge chain (its first child); a retry child repeats no plan
            self.assertFalse(any("plan_choice" in r["decision"] for r in recs if r["inputs"]["order"]["leg"] == "rest"))
            for r in recs:
                self.assertEqual(reproduce_route_decision(r), r["decision"])                              # the rank and the plan choice, from the record alone
            for r, e in zip(first, chains):
                pc = r["decision"]["plan_choice"]
                self.assertEqual(pc, json.loads(json.dumps(e["plan_choice"], default=str)))               # the same choice on the ledger row and in the chain
                self.assertEqual((pc["schema"], e["plan_mode"]), (HEDGE_PLAN_SCHEMA, "shadow"))
                self.assertEqual(sorted(c["name"] for c in pc["candidates"]), sorted(f"single:BINANCE@{cap:g}/{n}" for cap in (2, 5, 10) for n in (1, 2)))      # one hedge venue: three caps, one shot or two chunks
                self.assertEqual(pc["dropped"], {})
                self.assertIn(pc["on_fixed_pair"]["reason"], ("DYNAMIC_CHOICE", "FALLBACK_FIXED_HEALTHY"))
                self.assertNotIn("plan_enforced", e)

    def test_enforce_is_refused_outside_a_test_profile(self):
        from unittest import mock
        from crypto_stat_arb import config as core_config
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "TEST profile only"):
                _shadow_run(Path(tmp) / "refused", "shadow", hedge={"plan_choice": "enforce", "plan": self.PLAN})
            with mock.patch.dict(core_config.PROFILE_LIFECYCLE, {"perp_perp_maker_taker_v1_5": "TEST"}):
                replay, _ = _shadow_run(Path(tmp) / "enforced", "shadow", hedge={"plan_choice": "enforce", "plan": self.PLAN})
            chains = [e for e in replay.session.ledger.events if e["event_type"] == "HEDGE_CHAIN_BOOK_COST"]
            self.assertGreater(len(chains), 0)
            for e in chains:
                applied = e["plan_choice"]["on_fixed_pair"]["reason"] == "DYNAMIC_CHOICE"
                self.assertEqual("plan_enforced" in e, applied)
                if applied:
                    lim, rule = D(e["plan_enforced"]["limit"]), D(e["plan_enforced"]["rule_cap"])
                    self.assertTrue(lim <= rule if e["side"] == "BUY" else lim >= rule)                   # never looser than the cap rule's price


class GapsBatch5_8Dec(unittest.TestCase):
    """8 Dec audit gaps, batch 5 (Implementation Plan rows): EMS #5 the parent new-risk hold, EMS #8 named session states, EMS #4 / #9 the order verdict with book identity, Tier 2 (tail
    quantiles need their samples; a thin regime cell falls back to "all", labelled extrapolated), the estimate's result-contract fields, consolidated_levels, the drift monitor. Synthetic inputs."""

    def test_new_risk_hold_holds_a_parent_slice_on_any_new_quote_stop(self):
        from crypto_stat_arb.session import TradingSession
        sent, recs, fake, p, brk = SorPart7Fix()._hold_fake(False)
        brk.ok = True
        fake._sor_parent_cfg = {"new_risk_hold": True}
        fake.flattening, fake.margin_price_paused, fake.feed_health, fake.recorder_lag_hold, fake.private_stream = False, True, None, None, None
        fake.oms.journal_hold = lambda now, closing=False: None
        fake._new_quote_stop = lambda now: None
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        self.assertEqual((sent, [kw["why"] for name, kw in recs if name == "PARENT_SLICE"], fake.parent_slices_held_new_risk), ([], ["NEW_RISK_HOLD:margin_price_missing"], 1))
        fake.margin_price_paused = False                                                   # the price is back: the hold ends, the slice goes
        TradingSession._sor_slice(fake, p, 2_000_000_000)
        self.assertEqual((len(sent), [name for name, _kw in recs][-2]), (1, "PARENT_BREAKER_HOLD_END"))
        sent, recs, fake, p, brk = SorPart7Fix()._hold_fake(False)                        # switch absent: the stop does not touch the slice (as before)
        brk.ok, fake.margin_price_paused = True, True
        TradingSession._sor_slice(fake, p, 1_000_000_000)
        self.assertEqual(len(sent), 1)

    def _state_fake(self):
        from types import SimpleNamespace
        recs = []
        book = SimpleNamespace(bids={1: 1}, asks={2: 1}, state=SimpleNamespace(value="VALID"))
        brk = SimpleNamespace(st="OK")
        brk.state = lambda: brk.st
        return recs, SimpleNamespace(oms=SimpleNamespace(journal_hold=lambda now: {6: "journal_save_failed", 8: "disk_space_low"}.get(now), risk=SimpleNamespace(kill_switch=False, kill_switch_reason="")), flattening=False, books={}, cfg=SimpleNamespace(venues=("A", "B"), instrument_id="I"),
                                     breaker=brk, margin_price_paused=False, feed_health=None, private_stream=None, _session_state="STARTING", _session_state_why="a venue's book is not valid yet",
                                     session_state_transitions=0, ledger=SimpleNamespace(record=lambda name, ts, **kw: recs.append(kw))), book

    def test_session_states_are_named_and_each_change_is_one_row(self):
        from crypto_stat_arb.session import TradingSession
        recs, s, book = self._state_fake()
        TradingSession._session_state_step(s, 1)                                          # no book yet: STARTING, nothing written
        self.assertEqual(recs, [])
        s.books = {("A", "I"): book, ("B", "I"): book}
        for t in (2, 3):
            TradingSession._session_state_step(s, t)
        s.margin_price_paused, s.breaker.st = True, "PAUSED"
        TradingSession._session_state_step(s, 4)
        s.oms.risk.kill_switch, s.oms.risk.kill_switch_reason = True, "daily loss stop"
        TradingSession._session_state_step(s, 5)
        self.assertEqual([(r["previous"], r["state"], r["why"]) for r in recs], [("STARTING", "RUNNING", ""), ("RUNNING", "NEW_RISK_BLOCKED", "breaker_paused,margin_price_missing"),
                                                                                ("NEW_RISK_BLOCKED", "KILLED", "daily loss stop")])
        self.assertEqual(s.session_state_transitions, 3)
        s.margin_price_paused, s.breaker.st, s.oms.risk.kill_switch = False, "OK", False
        for t in (6, 7, 8):                                                               # 18 Dec: the order journal can't be written at 6; 23 Dec: its disk is nearly full at 8
            TradingSession._session_state_step(s, t)
        self.assertEqual([(r["state"], r["why"]) for r in recs[3:]], [("NEW_RISK_BLOCKED", "journal_save_failed"), ("RUNNING", ""), ("NEW_RISK_BLOCKED", "disk_space_low")])

    def test_order_verdict_names_the_stop_and_the_books_read(self):
        from types import SimpleNamespace
        from crypto_stat_arb.session import TradingSession
        recs = []
        b = SimpleNamespace(sequence=41, last_event_id="e9", last_exchange_ts_ns=900, last_receive_ts_ns=1_000, state=SimpleNamespace(value="VALID"))
        s = SimpleNamespace(_dispatch_stop="order_rate", order_verdicts={}, books={("BYBIT", "I"): b, ("BINANCE", "I"): b}, feed_health=None, _last_dispatch_ts=None,
                            ledger=SimpleNamespace(record=lambda name, ts, **kw: recs.append((name, kw))))
        opp = SimpleNamespace(opportunity_id="o1", strategy_id="arb", buy_venue="BYBIT", sell_venue="BINANCE", instrument_id="I")
        TradingSession._order_verdict(s, opp, None, 3_001_000)
        name, row = recs[0]
        self.assertEqual((name, row["verdict"], row["stop"], row["books"]["BYBIT"]["sequence"], row["books"]["BYBIT"]["age_ms"]), ("ORDER_VERDICT", "REFUSE", "order_rate", 41, 3.0))
        plan = SimpleNamespace(state=SimpleNamespace(value="WORKING"), terminal_outcome="", transitions=[])
        s._last_dispatch_ts = 3_001_000 + 2_500_000
        TradingSession._order_verdict(s, opp, plan, 3_001_000)
        self.assertEqual((recs[1][1]["verdict"], recs[1][1]["expected_arrival_ms"], s.order_verdicts), ("ALLOW", 2.5, {"REFUSE": 1, "ALLOW": 1}))

    def test_tier2_tail_quantiles_need_their_samples_and_a_thin_cell_falls_back_to_all(self):
        from decimal import Decimal
        from crypto_stat_arb.ems.layer import dynamic_cap_table_from_doc, fit_dynamic_cap_table
        xs = [float(i) for i in range(300)]
        doc = fit_dynamic_cap_table({}, 0.95, status="REPLAY_FIT", source="s", delay_basis="d", min_samples=30, arrival_quantiles=(0.5, 0.9, 0.95, 0.99),
                                    quantile_min_samples={0.95: 200, 0.99: 1000}, arrival={("BINANCE", "10", "all"): xs, ("BINANCE", "10", "volatility:high"): xs[:20]})
        cell = next(r for r in doc["arrival_cost"]["rows"] if r["regime"] == "all")
        self.assertEqual((cell["p95"], "p99" in cell, cell["quantiles_dropped"]["p99"]), (284.0, False, "needs 1000 samples, the cell has 300"))
        t = dynamic_cap_table_from_doc({**doc, "status": "REPLAY_FIT"}, "x" * 64, arrival_only=True)
        thin = t.row_for(Decimal("5"), "volatility:high", "BINANCE")
        self.assertEqual(thin["confidence"], "insufficient")                               # as before without the fallback
        up = t.row_for(Decimal("5"), "volatility:high", "BINANCE", fallback_to_all=True)
        self.assertEqual((up["confidence"], up["fallback_from"], up["arrival_bps"]["p95"]), ("extrapolated", "volatility:high", 284.0))
        old = fit_dynamic_cap_table({}, 0.95, status="REPLAY_FIT", source="s", delay_basis="d", min_samples=30, arrival={("BINANCE", "10", "all"): xs})
        self.assertNotIn("quantiles_dropped", old["arrival_cost"]["rows"][0])               # no minimums given: the fit as before

    def test_estimate_contract_fields(self):
        from types import SimpleNamespace
        from decimal import Decimal
        from crypto_stat_arb.oms import OMS
        miss = lambda why: {"missing": why}
        book = SimpleNamespace(bids={Decimal("99.9"): 1}, asks={Decimal("100.1"): 1}, best_bid=Decimal("99.9"), best_ask=Decimal("100.1"), sequence=7, last_event_id="e",
                               last_exchange_ts_ns=None, last_receive_ts_ns=0)
        s = SimpleNamespace(hedge_policy=SimpleNamespace(capital_rate_bps_per_day=None, cost_table=None), residual_policy=SimpleNamespace(max_residual_age_ns=4_000_000_000),
                            _chain_first_result={"c1": "hedged", "c2": "failed", "c3": "hedged", "c4": "hedged"}, _books={("BINANCE", "I"): book},
                            _vol_1s={"BINANCE": [1.0] * 30}, impact_model=None)
        res = SimpleNamespace(quantity=10.0, unfilled=2.0, per_venue={"BINANCE": {"quantity": 8.0, "average_price": 100.0}})
        out = OMS._estimate_contract(s, res, 10.0, {"venue": "BINANCE", "instrument_id": "I"}, 1_000_000, miss)
        self.assertEqual((out["completion_probability"]["value"], out["failure_probability"]["value"]), (0.8, 0.25))
        self.assertAlmostEqual(out["residual_risk_usd"]["value"], 1.645 * 1.0 / 1e4 * 2.0 * 2.0 * 100.0)      # z sigma sqrt(4 s) q P
        self.assertIn("missing", out["capital_cost_usd"])
        self.assertEqual((out["request"]["books"]["BINANCE"]["sequence"], out["request"]["deadline_s"]), (7, 4.0))
        s.hedge_policy.capital_rate_bps_per_day = 10.0
        self.assertAlmostEqual(OMS._estimate_contract(s, res, 10.0, {"venue": "BINANCE", "instrument_id": "I"}, 1_000_000, miss)["capital_cost_usd"]["value"], 800.0 * 10 / 1e4 * 4 / 86400)

    def test_capital_rate_key_is_checked(self):
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        from crypto_stat_arb.ems.layer import hedge_policy_fields
        from new_backtest.profiles import load_profile
        ex = load_profile("perp_perp_maker_taker_v1_22")["execution"]
        ex = {**ex, "hedge": {k: v for k, v in ex["hedge"].items() if k not in ("cost_estimate", "cost_table")}}       # owner 10 Dec: v1_22 sets cost_estimate; the refusal cases start without it
        ExecutionConfig(**{**ex, "hedge": {**ex["hedge"], "cost_estimate": "record", "capital_rate_bps_per_day": 5}})
        for bad in ({"capital_rate_bps_per_day": 5}, {"cost_estimate": "record", "capital_rate_bps_per_day": -1}):
            with self.assertRaises(ExecutionConfigError):
                ExecutionConfig(**{**ex, "hedge": {**ex["hedge"], **bad}})
        self.assertEqual(hedge_policy_fields({"cost_estimate": "record", "capital_rate_bps_per_day": 5}, 2.0)["capital_rate_bps_per_day"], 5.0)

    def test_consolidated_levels_and_the_fair_value_touch_agree(self):
        from crypto_stat_arb.ems.venue_selector import consolidated_levels, fair_value_signal
        fees = {"A": 2.0, "B": 5.0}
        got = consolidated_levels({"A": [(100.0, 1.0), (100.2, 2.0)], "B": [(99.99, 3.0)], "C": [(90.0, 9.0)]}, "buy", fees)
        self.assertEqual([(v, p) for _n, _q, v, p in got], [("A", 100.0), ("B", 99.99), ("A", 100.2)])     # net of fee A 100.02 beats B 100.04; C has no fee: left out
        fv = fair_value_signal({"A": (99.9, 100.0), "B": (99.95, 99.99)}, "A", fees)
        self.assertEqual((fv["net_bid"], fv["net_ask"]), (max(99.9 * (1 - 2e-4), 99.95 * (1 - 5e-4)), min(100.0 * (1 + 2e-4), 99.99 * (1 + 5e-4))))

    def test_prediction_drift_names_two_periods_in_a_row(self):
        from crypto_stat_arb.metrics import prediction_drift
        mk = lambda ts, real: {"ts": ts, "venue": "BINANCE", "predicted": {"p50": 1.0, "p95": 5.0}, "realised_bps": real}
        rows = [mk(10.0 + i, 9.0) for i in range(30)] + [mk(3_610.0 + i, 9.0) for i in range(30)] + [mk(7_210.0 + i, 1.0) for i in range(30)]
        got = prediction_drift(rows)
        self.assertEqual(([p["flag"] for p in got["periods"]["BINANCE"]], got["drift"]), (["low", "low", "high"], {"BINANCE": True}))

    def test_batch5_registry_rows_and_schema(self):
        from crypto_stat_arb.config_schema import SCHEMA
        from new_backtest.profiles import SWITCHES
        self.assertIn("sor.parent.new_risk_hold", {s.key for s in SWITCHES})
        self.assertTrue({"session_states", "order_verdict_record"} <= set(SCHEMA["operations"]))


class ConcurrencyC4(unittest.TestCase):
    """12 Dec C4 (concurrency order): the OMS half of oms.hedge_lag_cap and the two switches. SYNTHETIC books."""
    TABLE = {"budget_ms": 1.0, "table": [[10, 0.5], [50, 2.0]], "quantile": 0.95, "source": "test"}

    def hedge(self, lag_ms, *, cfg=True, size_aware=True, max_slip=15.0, applied=0):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_fill_triggered import Base
        from crypto_stat_arb.config import hedge_lag_cap_from_profile
        from crypto_stat_arb.execution import ExecutionEventType
        from crypto_stat_arb.hedge_lifecycle import HedgePolicy
        b = Base()
        b.build(hedge=[("fill", None)], policy=HedgePolicy(touch_slack_bps=1.0, size_aware=size_aware, max_slip_bps=max_slip))
        self.asked = []
        if cfg:
            b.oms.hedge_lag_cap = hedge_lag_cap_from_profile({"oms": {"hedge_lag_cap": self.TABLE}})
            b.oms.hedge_book_refresh = lambda venue, budget: self.asked.append((venue, budget)) or {"applied": applied, "lag_ns": int(lag_ms * 1e6), "spent_ns": 10}
        b.fill("0.01", ExecutionEventType.FILLED)
        self.b = b
        return float(b.binance.submits[0].price)

    def test_the_allowance_grows_with_the_lag_left_and_never_past_the_maximum(self):
        touch = 60000.0
        bps = lambda px: round((px / touch - 1) * 1e4, 1)
        for size_aware in (True, False):
            self.assertEqual(bps(self.hedge(0, cfg=False, size_aware=size_aware)), 1.0)
            self.assertEqual(bps(self.hedge(0, size_aware=size_aware)), 1.0)                  # no lag left: the cap as before
            self.assertEqual(self.asked, [("BINANCE", 1_000_000)])
            self.assertEqual(bps(self.hedge(10, size_aware=size_aware)), 1.5)
            self.assertEqual(bps(self.hedge(11, size_aware=size_aware)), 3.0)
            self.assertEqual(bps(self.hedge(500, size_aware=size_aware)), 15.0)               # beyond the table: the absolute limit, no further
            self.assertEqual(bps(self.hedge(50, size_aware=size_aware, max_slip=2.0)), 2.0)
        row = next(e for e in self.b.ledger.events if e["event_type"] == "HEDGE_LAG_CAP")
        self.assertEqual((row["lag_left_ns"], row["allowance_bps"], row["frames_applied"]), (50_000_000, 2.0, 0))
        self.assertIsNone(self.b.oms._hedge_lag_now)

    def test_the_cap_is_taken_from_the_book_after_the_refresh(self):
        from decimal import Decimal
        from test_fill_triggered import Base, INSTR
        from crypto_stat_arb.config import hedge_lag_cap_from_profile
        from crypto_stat_arb.execution import ExecutionEventType
        from crypto_stat_arb.hedge_lifecycle import HedgePolicy
        from test_oms import make_book
        b = Base()
        b.build(hedge=[("fill", None)], policy=HedgePolicy(touch_slack_bps=1.0, size_aware=True))
        b.oms.hedge_lag_cap = hedge_lag_cap_from_profile({"oms": {"hedge_lag_cap": self.TABLE}})

        def refresh(venue, budget):
            b.oms._books[("BINANCE", INSTR)] = make_book("BINANCE", "60011.90", "60012.00")
            return {"applied": 3, "lag_ns": 0, "spent_ns": 1}
        b.oms.hedge_book_refresh = refresh
        b.fill("0.01", ExecutionEventType.FILLED)
        self.assertGreaterEqual(b.binance.submits[0].price, Decimal("60012.00") * Decimal("1.0000999"))

    def test_a_refresh_that_breaks_the_book_holds_the_hedge_and_is_no_failed_attempt(self):
        """Found 13 Dec in a Tokyo burst: the book broke inside the hedge's own refresh, the hedge order was made and refused, and the breaker tripped. It waits for the book instead, as with any broken book."""
        from test_fill_triggered import Base, INSTR
        from crypto_stat_arb.config import hedge_lag_cap_from_profile
        from crypto_stat_arb.execution import ExecutionEventType
        from crypto_stat_arb.hedge_lifecycle import HedgePolicy
        from crypto_stat_arb.models import BookState
        b = Base()
        b.build(hedge=[("fill", None)], policy=HedgePolicy(touch_slack_bps=1.0, size_aware=True))
        b.oms.hedge_lag_cap = hedge_lag_cap_from_profile({"oms": {"hedge_lag_cap": self.TABLE}})
        book, calls = b.oms._books[("BINANCE", INSTR)], []

        def refresh(venue, budget):
            calls.append(venue)
            if len(calls) == 1:
                book.state = BookState.GAP_DETECTED
            return {"applied": 1, "lag_ns": 0, "spent_ns": 1}
        b.oms.hedge_book_refresh = refresh
        b.fill("0.01", ExecutionEventType.FILLED)
        kinds = [e["event_type"] for e in b.ledger.events]
        self.assertEqual((len(b.binance.submits), kinds.count("HEDGE_SUBMIT"), kinds.count("HEDGE_DISPATCH_HELD")), (0, 0, 1))
        self.assertIsNone(b.oms._hedge_lag_now)
        book.state = BookState.VALID
        b.oms.advance_time(b.now + 1_000_000 if hasattr(b, "now") else 10_000_000_000, b.oms._books)
        self.assertEqual((len(b.binance.submits), calls), (1, ["BINANCE", "BINANCE"]))

    def test_the_switches_are_checked_registered_and_off_everywhere(self):
        from crypto_stat_arb.config import hedge_lag_cap_from_profile, private_first_from_profile
        from new_backtest.profiles import SWITCHES, load_profile
        for bad in ({}, {**self.TABLE, "budget_ms": -1}, {**self.TABLE, "table": []}, {**self.TABLE, "table": [[10, 1.0], [10, 2.0]]}, {**self.TABLE, "table": [[10, 2.0], [20, 1.0]]}, {**self.TABLE, "quantile": 1.0},
                    {**self.TABLE, "source": " "}, {**self.TABLE, "extra": 1}):
            with self.assertRaises(ValueError):
                hedge_lag_cap_from_profile({"oms": {"hedge_lag_cap": bad}})
        with self.assertRaises(ValueError):
            private_first_from_profile({"session": {"private_first": 1}})
        self.assertTrue({"session.private_first", "oms.hedge_lag_cap", "oms.order_gateway"} <= {s.key for s in SWITCHES})
        for path in sorted((Path(__file__).resolve().parents[1] / "profiles").glob("*.yaml")):
            p = load_profile(path.stem)
            self.assertEqual((private_first_from_profile(p), hedge_lag_cap_from_profile(p)), (False, None), path.stem)
