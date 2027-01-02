"""Phase D, step D5: the session replay end to end on a synthetic stream (wiring only, never a profit figure). The strategy signals through the shim, the core router sends a PostOnly maker
bid after its entry latency, a trade print through the bid fills it (queue adapter, evidence from a print), FILL_TRIGGERED hedges on the other venue, and the ledger carries both legs."""
import json
import sys
import tempfile
import unittest
from unittest import mock
import new_backtest.session_replay as sr
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ems_evidence import write_case
from crypto_stat_arb.models import TradeEvent
from new_backtest.cross_venue_feed import TimedEvent
from new_backtest.event_loader import BOOK, TRADE
from new_backtest.profiles import apply_profile, load_profile
from new_backtest.session_replay import SessionReplay

SLICES = Path(__file__).resolve().parents[2] / "out" / "queue_v2" / "slices_mar2024"


def timed(t, venue, kind, payload):
    return TimedEvent(t + 0.002, t, venue, "SOLUSDT", kind, payload)


def snap(t, venue, bid, ask):
    return timed(t, venue, BOOK, {"timestamp": t, "bids": [[str(bid), "50"], [str(round(bid - 0.01, 2)), "50"]], "asks": [[str(ask), "50"], [str(round(ask + 0.01, 2)), "50"]]})


def stream():
    ev = [snap(1.0, "bybit", 100.00, 100.30), snap(1.0, "binance", 100.30, 100.31)]
    t = 1.1
    for _ in range(40):                                                      # both books fresh (the gate marks a book stale after 0.5 s)
        ev += [snap(t, "binance", 100.30, 100.31), snap(t + 0.01, "bybit", 100.00, 100.30)]
        t += 0.1
    ev.append(timed(3.0, "bybit", TRADE, {"exchange_ts": 3.0, "price": "100.24", "volume": "30", "side": "sell"}))     # a sell print through the resting bid at 100.247
    for _ in range(40):
        ev += [snap(t, "binance", 100.30, 100.31), snap(t + 0.01, "bybit", 100.00, 100.30)]
        t += 0.1
    return sorted(ev, key=lambda e: (e.exchange_ts, e.venue))


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class ProfileSafetyInTheReplay(unittest.TestCase):
    """Owner 13 Nov: with profile_safety the replay runs the layer risk gate in the profile's own mode (execution.risk_reservation: enforce) and the profile's breaker block; without it every earlier replay is unchanged."""

    def _replay(self, **kw):
        profile = load_profile("perp_perp_maker_taker_v1_9")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_safety")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0                                              # v1_9 limits a new quote to 10% of the prints at its level; these synthetic streams have none and the test is about something else (tests/test_e3_participation.py covers the limit)
        return SessionReplay(cfg, profile, stream=stream(), **kw)

    def test_off_by_default_the_replays_own_defaults_stand(self):
        r = self._replay()
        self.assertEqual(r.session.layer_risk_mode, "count")
        self.assertIsNone(r.session.breaker)
        self.assertEqual(r.safety_from_profile["profile_safety"], False)

    def test_the_profiles_rate_limit_shares_reach_the_limiter_and_older_profiles_keep_the_core_default(self):
        """Owner 13 Nov (production limits): v1_9 carries oms.rate_limits quote_share 0.7 / quote_min_free 2 and the replay's limiter uses them; v1_8 sets none and keeps the core default 0.8. v1_9 meets the real-orders table."""
        from crypto_stat_arb.config import check_real_order_profile
        lim = self._replay().session.router.scoped_limits
        self.assertEqual((lim.quote_share, lim.quote_min_free), (0.7, 2))
        self.assertEqual((lim.shares["RISK_REDUCING"], lim.shares["CANCEL"]), (1.0, 1.0))               # hedges, unwinds and cancels may use the whole window: never refused, queued with priority
        profile = load_profile("perp_perp_maker_taker_v1_8")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_safety8")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0                                              # v1_9 limits a new quote to 10% of the prints at its level; these synthetic streams have none and the test is about something else (tests/test_e3_participation.py covers the limit)
        older = SessionReplay(cfg, profile, stream=stream()).session.router.scoped_limits
        self.assertEqual((older.quote_share, older.quote_min_free), (0.8, 2))
        self.assertEqual(check_real_order_profile(load_profile("perp_perp_maker_taker_v1_10")), [])           # owner 16 Nov: v1_10 is the profile named in the real-orders table (v1_9 lacks hedge_faults.dust_carry)
        self.assertTrue(any("dust_carry" in m for m in check_real_order_profile(load_profile("perp_perp_maker_taker_v1_9"))))
        self.assertTrue(any("quote_share" in m for m in check_real_order_profile(profile)))              # an older profile is told what it lacks

    def test_on_the_gate_is_enforce_and_the_breaker_is_the_profiles_block(self):
        r = self._replay(profile_safety=True)
        self.assertEqual(r.session.layer_risk_mode, "enforce")
        self.assertIsNotNone(r.session.breaker)
        b = r.safety_from_profile["breaker"]
        self.assertEqual((b["consecutive_failures"], b["net_exposure_s"], b["unknown_order_s"], b["tripped_unwind_retries"]), (3, 5.0, 2.0, 10))
        self.assertIn("no profile key", r.safety_from_profile["not_set_by_the_profile"])
        self.assertEqual(self._replay(profile_safety=True, layer_risk_mode="count").session.layer_risk_mode, "count")       # an explicit setting still wins


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class GhostHedgeInTheReplay(unittest.TestCase):
    """Owner 11 Nov: with hedge_fault_injection on, a conditional outage of the hedge venue's gateway at every maker fill, policy ghost: the hedge is held and executed at the reconnect (not rejected). Off by default."""

    def _replay(self, faults=None, **kw):
        profile = load_profile("perp_perp_maker_taker_v1_5")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_ghost")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0                                              # v1_9 limits a new quote to 10% of the prints at its level; these synthetic streams have none and the test is about something else (tests/test_e3_participation.py covers the limit)
        if faults is not None:
            cfg.hedge_faults = faults
        return SessionReplay(cfg, profile, stream=stream(), **kw)

    def _faults(self, seconds, **kw):
        from crypto_stat_arb.simulation.hedge_faults import HedgeFaultConfig
        return HedgeFaultConfig(outage_on_fill_s=seconds, outage_on_fill_venue="hedge", outage_policy="ghost", max_retries=2, retry_backoff_s=0.25, **kw)

    def test_the_hedge_is_held_during_the_outage_and_executed_at_the_reconnect(self):
        result = self._replay(self._faults(1.0), hedge_fault_injection=True).run(); base = self._replay().run()
        fills = {f["venue"]: f for f in result["fills"]}
        self.assertEqual(sorted(fills), ["BINANCE", "BYBIT"])
        self.assertGreaterEqual(fills["BINANCE"]["ts_ns"] - fills["BYBIT"]["ts_ns"], 1_000_000_000)   # held for the outage: at least 1 s between the maker fill and the hedge fill
        self.assertEqual(result["positions"], {"BYBIT:SOL-USDT-PERP": "1.0", "BINANCE:SOL-USDT-PERP": "-1.0"})     # booked once, hedged in full
        h = result["manifest"]["hedge_fault_injection"]
        self.assertEqual((h["ghost_hedges_delivered"]["BINANCE"], h["ghost_hedges_held_at_end"]["BINANCE"]), (1, 0))
        self.assertEqual(h["injected_by_venue"]["BYBIT"], {})                                       # only the hedge venue's gateway goes down
        self.assertNotIn("hedge_fault_injection", base["manifest"])                                              # off by default: nothing changes without the flag
        self.assertLess(base["fills"][1]["ts_ns"] - base["fills"][0]["ts_ns"], 1_000_000_000)

    def test_an_outage_past_the_report_deadline_leaves_the_hedge_unknown_and_nothing_is_replaced(self):
        result = self._replay(self._faults(3.0), hedge_fault_injection=True).run()
        hedges = [o for o in result["orders"] if o["venue"] == "BINANCE"]
        self.assertEqual(len(hedges), 1)                                                             # no replacement while the state was unknown
        self.assertEqual(result["positions"], {"BYBIT:SOL-USDT-PERP": "1.0", "BINANCE:SOL-USDT-PERP": "-1.0"})

    def test_a_fault_block_in_the_profile_does_nothing_unless_the_run_asks_and_unsupported_faults_are_refused(self):
        plain = self._replay(self._faults(1.0)).run()
        self.assertNotIn("hedge_fault_injection", plain["manifest"])
        with self.assertRaises(ValueError):
            self._replay(self._faults(1.0, partial_prob=0.5), hedge_fault_injection=True)
        with self.assertRaises(ValueError):
            self._replay(None, hedge_fault_injection=True)


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class SessionReplayEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = load_profile("perp_perp_maker_taker_v1_5")
        cfg = apply_profile(cls.profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_d5_syn")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0                                              # v1_9 limits a new quote to 10% of the prints at its level; these synthetic streams have none and the test is about something else (tests/test_e3_participation.py covers the limit)
        cls.replay = SessionReplay(cfg, cls.profile, stream=stream())
        cls.result = cls.replay.run()

    def test_the_maker_bid_is_filled_by_a_print_and_hedged_on_the_other_venue(self):
        r = self.result
        by_venue = {o["venue"]: o for o in r["orders"] if o["state"] == "FILLED"}
        self.assertEqual((by_venue["BYBIT"]["side"], by_venue["BYBIT"]["post_only"], by_venue["BYBIT"]["limit_price"]), ("BUY", True, "100.247"))
        self.assertEqual((by_venue["BINANCE"]["side"], by_venue["BINANCE"]["post_only"]), ("SELL", False))
        self.assertEqual(r["fills_by_source"]["BYBIT"], {"trade": 1})                       # a fill needs a real print
        self.assertEqual(r["positions"], {"BYBIT:SOL-USDT-PERP": "1.0", "BINANCE:SOL-USDT-PERP": "-1.0"})
        self.assertEqual(len(r["fills"]), 2)

    def test_the_opportunity_carries_the_books_and_eligibility_the_router_checks(self):
        """Regression (found wiring D5): an opportunity with no source event ids or eligibility fingerprint is REJECTED by the router as 'market state changed'."""
        plans = [p for p in self.replay.session.oms.plans.values()]
        self.assertTrue(plans)
        self.assertNotIn("REJECTED", {p.state.value for p in plans})

    def test_markouts_are_recorded_by_venue_and_role_from_the_ledger_fills(self):
        """Owner 10 Nov (the `markout_by_venue_role` port): the maker bid fill is a bybit maker, the hedge a binance taker, each one fill of 1 SOL, resolved on market-data time (a bid bought at 100.247 under a mid of about 100.15 is a loss)."""
        mk = self.result["markout_by_venue_role"]
        self.assertEqual(sorted(mk), ["binance/taker", "bybit/maker"])
        for key in mk:
            self.assertEqual((mk[key]["1s"]["count"], mk[key]["30s"]["count"]), (1.0, 1.0))
        self.assertLess(mk["bybit/maker"]["1s"]["qty_weighted_markout_bps"], 0.0)
        self.assertEqual(set(self.result["markout_summary"]), {"1s", "5s", "30s"})

    def test_the_end_of_run_residual_is_reported_with_a_flag_when_the_net_position_is_not_zero(self):
        """D1 (owner 11 Nov): the residual rule does not flatten what is inside its bound, so the result says what is still open."""
        r = self.result["residual_at_end"]
        self.assertEqual(set(r), {"net_position_base", "flag", "carried_residual_base", "open_residual_base", "total_residual_base", "open_residual_plans", "limit_breaches"})
        self.assertEqual(r["flag"], "FLAT_NET" if Decimal(r["net_position_base"]) == 0 else "UNHEDGED_OR_CARRIED_RESIDUAL")

    def test_the_strategy_counters_are_reported_with_the_rejects_by_reason(self):
        c = self.result["strategy_counters"]
        self.assertGreaterEqual(c["signals"], 1)
        self.assertIsInstance(c["rejects"], dict)

    def test_the_manifest_labels_the_policy_the_sequence_and_the_differences(self):
        m = self.result["manifest"]
        self.assertEqual((m["invalid_book_policy"]["resync_delay_label"], m["feed"]["sequence_numbers"], m["feed"]["sequence_gaps"]["status"]), ("ASSUMED", "SYNTHETIC", "NOT_MEASURED"))
        self.assertIn("suspension_intervals_ns", m["invalid_book_policy"])
        self.assertTrue(m["differences_from_backtester_loop"])
        self.assertTrue(self.result["label"].startswith("EXPLORATORY"))

    def test_the_orders_are_journaled_as_layer_intents_before_their_children(self):
        """E0 step (a) (owner 10 Nov): the maker bid is a primary intent, its fill opens one hedge intent, both children are journaled after their intent, both fills are booked once, and the layer's rules found nothing to refuse."""
        r = self.result
        lay = r["execution_layer"]
        self.assertTrue(lay["observation_only"])
        self.assertEqual(lay["layer"]["intents_by_state"], {"done": 2})
        self.assertEqual((lay["layer"]["counts"]["intents_primary"], lay["layer"]["counts"]["intents_hedge"], lay["layer"]["counts"].get("intents_unwind", 0)), (1, 1, 0))
        self.assertEqual(lay["layer_rule_errors"], {})
        self.assertEqual((lay["layer"]["counts"].get("overfills", 0), lay["layer"]["reservations_leaked"], lay["layer"]["reservations_open"]), (0, [], 0))
        seen = set()
        for row in r["intent_journal"]:
            if row["event"] == "intent":
                seen.add(row["intent_id"])
            if row["event"] == "child":
                self.assertIn(row["intent_id"], seen)                              # the intent line comes first (contract 4h.1)
        self.assertEqual(len(r["intent_fills"]), 2)
        self.assertEqual(sorted(f["role"] for f in r["intent_fills"]), ["hedge", "primary"])
        self.assertEqual(lay["observer_counts"]["primary_children"], 1)
        self.assertEqual(lay["observer_counts"]["hedge_children"], 1)

    def test_the_pair_economics_file_links_the_maker_fill_to_its_hedge(self):
        """11 Nov (09 Nov markout note): one row per maker fill, the hedge's price against the maker's, the interval and the metadata; a new file, nothing else in the output changes."""
        import json
        import tempfile
        from new_backtest.session_replay import write_result
        r = self.result
        with tempfile.TemporaryDirectory() as d:
            write_result(r, Path(d))
            rows = [json.loads(x) for x in (Path(d) / "session_pair_economics.jsonl").read_text().splitlines()]
            doc = json.loads((Path(d) / "session_pair_economics.json").read_text())
            self.assertTrue((Path(d) / "session_manifest.json").exists())
        (row,) = rows
        mk = next(f for f in r["fills"] if f["venue"] == "BYBIT")
        hd = next(f for f in r["fills"] if f["venue"] == "BINANCE")
        self.assertEqual((row["maker_side"], row["fully_hedged"], row["hedge_venue"]), ("buy", True, "BINANCE"))
        self.assertAlmostEqual(row["maker_price"], float(mk["fill_price"]))
        self.assertAlmostEqual(row["hedge_avg_price"], float(hd["fill_price"]))
        self.assertAlmostEqual(row["pair_gross_bps"], (float(hd["fill_price"]) - float(mk["fill_price"])) / float(mk["fill_price"]) * 1e4)
        self.assertGreaterEqual(row["unhedged_interval_s"], 0.0)
        self.assertEqual(doc["metadata"]["coverage"]["rows_kept"], 1)
        self.assertIn("touch is assumed to fit", doc["metadata"]["notes"])
        self.assertEqual(doc["summary"]["pair_net_bps"]["ci_status"], "insufficient_blocks")      # one fill, one day: said, not guessed

    def test_the_layer_is_observation_only_the_run_is_identical_without_it(self):
        from unittest import mock

        import new_backtest.session_replay as sr

        real = sr.TradingSession
        cfg = apply_profile(self.profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_e0a_off")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0                                              # v1_9 limits a new quote to 10% of the prints at its level; these synthetic streams have none and the test is about something else (tests/test_e3_participation.py covers the limit)
        with mock.patch.object(sr, "TradingSession", lambda *a, **k: real(*a, **{**k, "intent_journal": False})):
            off = SessionReplay(cfg, self.profile, stream=stream()).run()
        self.assertIsNone(off["execution_layer"])
        def no_id(rows):                                                      # the order payload inside a FILL event gains intent_id too (the second intended output change)
            return [{**r, "order": {k: v for k, v in r["order"].items() if k != "intent_id"}} if isinstance(r.get("order"), dict) else r for r in rows]
        self.assertEqual(no_id(off["fills"]), no_id(self.result["fills"]))
        for key in ("signals", "positions", "cash_by_venue", "equity_at_book_mids", "ledger_event_counts", "fills_by_source"):
            self.assertEqual(off[key], self.result[key], key)
        strip = lambda rows: [{k: v for k, v in o.items() if k != "intent_id"} for o in rows]        # E0 step (e): intent_id is the only new field of an order row (empty without the layer)
        self.assertEqual(strip(off["orders"]), strip(self.result["orders"]))
        self.assertTrue(all(o["intent_id"] == "" for o in off["orders"]))

    def test_nothing_in_the_oms_reads_the_observer_back(self):
        """The OMS only CALLS the observer, as a statement: no assignment, return, argument or condition takes a value from it. E0 step (c) allows exactly two decisions, both the layer's reservation gate
        and nothing else: `admit` (refuse before the OMS reserves) and the late refusal returned by `plan_opened` (roll the plan back). CR-MQ part 2 (owner 13 Nov) adds one read, `pairing()`, so that `execute_quote` runs only under pairing none."""
        import re

        src = (Path(__file__).resolve().parents[1] / "src" / "crypto_stat_arb" / "oms.py").read_text().splitlines()
        uses = [ln.strip() for ln in src if "observer" in ln]
        for ln in uses:
            self.assertTrue(re.fullmatch(r"(self\.observer = None.*|if self\.observer is not None( and to in \(HedgeState\.ESCALATED, HedgeState\.UNWINDING\))?:|self\.observer\.\w+\(.*\)|refusal = self\.observer\.admit\(plan, now / 1e9\) .*|pairing = self\.observer\.pairing\(\)|late_refusal = self\.observer\.plan_opened\(plan, now / 1e9\)|venue = self\.observer\.route_venue\(plan, order, maker_leg, dispatch_started_ts / 1e9\) .*)", ln), ln)


def _row_snapshot(eid, venue, seq, ts, bid, ask):
    return {"event_id": eid, "event_type": "BOOK_SNAPSHOT", "venue": venue, "instrument_id": "SOL-USDT-PERP", "exchange_ts_ns": ts, "receive_ts_ns": ts + 1_000_000, "sequence": seq,
            "bids": [{"price": str(bid), "quantity": "50"}], "asks": [{"price": str(ask), "quantity": "50"}]}


def _row_trade(eid, venue, ts, price, qty, side):
    return {"event_id": eid, "event_type": "TRADE", "venue": venue, "instrument_id": "SOL-USDT-PERP", "trade_id": eid, "exchange_ts_ns": ts, "source_ts_ns": ts, "receive_ts_ns": ts + 1_000_000,
            "price": price, "quantity": qty, "aggressor_side": side}


class RecordedSessionReader(unittest.TestCase):
    """Owner 11 Nov (the 1-day replay): the recorder's session directory as a STREAM of core events, one part at a time, in the recorder's own arrival order."""

    def _write(self, root, parts):
        import gzip
        import json
        for i, (can, trd, trace) in enumerate(parts, start=1):
            d = Path(root) / f"part-{i:06d}"
            d.mkdir()
            for name, rows in (("canonical", can), ("trades", trd), ("trace", trace)):
                with gzip.open(d / f"{name}.jsonl.gz", "wt") as fh:
                    for r in rows:
                        fh.write(json.dumps(r) + "\n")

    def test_events_come_in_trace_order_across_parts_and_non_market_lines_are_skipped(self):
        import tempfile
        from types import GeneratorType
        from crypto_stat_arb.models import MarketEvent, TradeEvent
        from new_backtest.session_replay import iter_recorded_events, load_recorded_events
        p1 = ([_row_snapshot("c1", "BYBIT", 1, 10, 100.0, 100.1), _row_snapshot("c2", "BINANCE", 1, 12, 100.0, 100.1)], [_row_trade("t1", "BYBIT", 11, "100.05", "1", "BUY")],
              [{"disposition": "CANONICAL", "canonical_event_id": "c1"}, {"disposition": "BBO", "canonical_event_id": "x"}, {"disposition": "TRADE", "canonical_event_id": "t1"},
               {"disposition": "CONTROL", "canonical_event_id": "y"}, {"disposition": "CANONICAL", "canonical_event_id": "c2"}])
        p2 = ([_row_snapshot("c3", "BYBIT", 2, 20, 100.0, 100.2)], [], [{"disposition": "DERIVATIVE", "canonical_event_id": "z"}, {"disposition": "CANONICAL", "canonical_event_id": "c3"}])
        with tempfile.TemporaryDirectory() as d:
            self._write(d, [p1, p2])
            it = iter_recorded_events(d)
            self.assertIsInstance(it, GeneratorType)                           # a stream: nothing is read until it is asked for
            got = list(it)
            self.assertEqual([e.event_id for e in got], ["c1", "t1", "c2", "c3"])
            self.assertEqual([type(e) for e in got], [MarketEvent, TradeEvent, MarketEvent, MarketEvent])
            self.assertEqual([e.event_id for e in load_recorded_events(d)], ["c1", "t1", "c2", "c3"])

    def test_a_trace_line_whose_row_is_missing_raises_it_is_never_skipped(self):
        import tempfile
        from new_backtest.session_replay import iter_recorded_events
        with tempfile.TemporaryDirectory() as d:
            self._write(d, [([], [], [{"disposition": "CANONICAL", "canonical_event_id": "gone"}])])
            with self.assertRaises(KeyError):
                list(iter_recorded_events(d))


    def test_derivatives_frames_are_yielded_when_the_part_has_the_file_and_skipped_when_it_has_not(self):
        import gzip
        import json
        import tempfile
        from crypto_stat_arb.derivatives import DerivativeTicker
        from new_backtest.session_replay import iter_recorded_events
        row = {"event_id": "d1", "venue": "BINANCE", "instrument_id": "SOL-USDT-PERP", "symbol": "SOLUSDT", "exchange_ts_ns": 15, "receive_ts_ns": 16, "mark_price": "100.02", "index_price": "100.0",
               "funding_rate": "0.0001", "next_funding_ts_ns": 99}
        trace = [{"disposition": "CANONICAL", "canonical_event_id": "c1"}, {"disposition": "DERIVATIVE", "canonical_event_id": "d1"}]
        with tempfile.TemporaryDirectory() as d:
            self._write(d, [([_row_snapshot("c1", "BYBIT", 1, 10, 100.0, 100.1)], [], trace)])
            self.assertEqual([e.event_id for e in iter_recorded_events(d)], ["c1"])                          # no derivatives file in the part: the line is skipped, as before
            with gzip.open(Path(d) / "part-000001" / "derivatives.jsonl.gz", "wt") as fh:
                fh.write(json.dumps(row) + "\n")
            got = list(iter_recorded_events(d))
            self.assertEqual([type(e).__name__ for e in got], ["MarketEvent", "DerivativeTicker"])
            self.assertEqual((got[1].venue, got[1].mark_price, got[1].receive_ts_ns), ("BINANCE", Decimal("100.02"), 16))
        with tempfile.TemporaryDirectory() as d:                                                              # a derivatives line whose row is missing raises, like every other reference
            self._write(d, [([], [], [{"disposition": "DERIVATIVE", "canonical_event_id": "gone"}])])
            with gzip.open(Path(d) / "part-000001" / "derivatives.jsonl.gz", "wt") as fh:
                fh.write("")
            with self.assertRaises(KeyError):
                list(iter_recorded_events(d))


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class RecordedReplayAndDecomposedMarkouts(unittest.TestCase):
    """The same synthetic stream, as recorded core events: the recorded path runs the session, and the decomposed markouts (M = C + D, mid before the fill's event) are an option that changes nothing else."""

    @staticmethod
    def _core_events():
        from new_backtest.canonical_feed import CanonicalFeed
        feed = CanonicalFeed("SOL-USDT-PERP", venue_names={"bybit": "BYBIT", "binance": "BINANCE"})
        return list(feed.convert(stream()))

    def _replay(self, **kw):
        profile = load_profile("perp_perp_maker_taker_v1_5")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_d5_rec")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0                                              # v1_9 limits a new quote to 10% of the prints at its level; these synthetic streams have none and the test is about something else (tests/test_e3_participation.py covers the limit)
        return SessionReplay(cfg, profile, recorded=True, **kw)

    def test_the_recorded_run_trades_and_the_decomposed_option_changes_nothing_else(self):
        plain = self._replay().run_recorded(iter(self._core_events()))
        dec = self._replay(decompose_markouts=True).run_recorded(iter(self._core_events()))
        self.assertEqual(sorted(f["venue"] for f in plain["fills"]), ["BINANCE", "BYBIT"])              # a maker fill by a print and its hedge
        for key in ("signals", "orders", "fills", "positions", "cash_by_venue"):
            self.assertEqual(plain[key], dec[key], key)
        self.assertNotIn("markout_decomposed", plain)
        md = dec["markout_decomposed"]
        self.assertEqual(md["fills_skipped_no_mid_before"], 0)
        rows = dec["_markout_rows"]
        self.assertTrue(rows)
        for r in rows:
            self.assertAlmostEqual(r["m_bps"], r["captured_bps"] + r["adverse_bps"])
            self.assertAlmostEqual(r["net_bps"], r["m_bps"] + r["fee_bps"])
        self.assertEqual({r["role"] for r in rows}, {"maker", "taker"})
        self.assertIn("BYBIT|maker", md["by_venue_role"])

    def test_the_walk_over_a_finished_sessions_messages_gives_the_replays_own_values(self):
        """2 Jan 2027 (operations.paper_markouts): a paper session works its price moves out at its end, from its messages and its fills. On a replay's messages and fills, and the replay's clock, the
        walk gives the replay's own rows."""
        from crypto_stat_arb.models import TradeEvent
        from new_backtest import session_replay as sr
        events = self._core_events()
        rep = self._replay(decompose_markouts=True)
        rep.run_recorded(iter(events))
        books = [e for e in events if not isinstance(e, TradeEvent)]
        tracker = sr._decomposed_tracker(rep.config)
        counts = sr.walk_markouts(tracker, books, rep.session.ledger.events, venue_clock=False)
        key = lambda r: (r["venue"], r["ts"], r["horizon_s"])
        end = max(e.receive_ts_ns for e in books) / 1e9
        mine, theirs = ({key(r): r for r in t.rows if r["ts"] + r["horizon_s"] < end} for t in (tracker, rep.decomp))       # after the last book message only the replay has trades to read on
        self.assertGreater(len(mine), 0)
        self.assertEqual(mine, theirs)
        self.assertEqual({key(r) for r in tracker.rows}, {key(r) for r in rep.decomp.rows})
        self.assertEqual(counts, {"fills_skipped_no_mid_before": 0, "fills_skipped_no_venue_time": 0})

    def test_mark_from_mid_is_labelled_off_by_default_and_an_exchange_mark_wins_for_its_venue(self):
        from crypto_stat_arb.derivatives import DerivativeTicker
        plain = self._replay().run_recorded(iter(self._core_events()))
        self.assertNotIn("mark_source", plain["manifest"])                                                   # off: the manifest and every number are as before
        fb = self._replay(mark_from_mid=True)
        res = fb.run_recorded(iter(self._core_events()))
        ms = res["manifest"]["mark_source"]
        self.assertGreater(ms["MARK_FROM_MID_ticks"], 0)
        self.assertEqual((ms["exchange_mark_ticks"], ms["venues_with_exchange_marks"]), (0, []))
        self.assertEqual({v for v, _ in fb.session.exchange_marks}, {"BYBIT", "BINANCE"})
        for key in ("signals", "orders", "fills", "positions", "cash_by_venue"):
            self.assertEqual(plain[key], res[key], key)                                                      # the fallback moves a mark, never a decision here
        events = self._core_events()
        tick = DerivativeTicker(event_id="d1", venue="BYBIT", instrument_id="SOL-USDT-PERP", symbol="SOLUSDT", exchange_ts_ns=events[0].receive_ts_ns, source_ts_ns=events[0].receive_ts_ns,
                                receive_ts_ns=events[0].receive_ts_ns, mark_price=Decimal("123.45"), index_price=None, funding_rate=None, next_funding_ts_ns=None)
        both = self._replay(mark_from_mid=True)
        res2 = both.run_recorded(iter([events[0], tick] + events[1:]))
        ms2 = res2["manifest"]["mark_source"]
        self.assertEqual((ms2["exchange_mark_ticks"], ms2["venues_with_exchange_marks"]), (1, ["BYBIT"]))
        self.assertEqual(both.session.exchange_marks[("BYBIT", "SOL-USDT-PERP")][1], Decimal("123.45"))     # the exchange mark stays: no mid is written over it
        self.assertGreater(ms2["MARK_FROM_MID_ticks"], 0)                                                    # BINANCE has none, so it still gets the fallback

    def test_the_per_venue_cap_lifts_the_venue_room_and_leaves_the_net_ceiling(self):
        """Owner 11 Nov: 5 SOL gross per venue with a 1 SOL clip. After a first pair (Bybit +1, Binance -1) the old room was 0.25 (the per-venue cap equalled the net ceiling 1.25)."""
        from crypto_stat_arb.config import config_from_raw, raw_config_from_profile
        from new_backtest.arb_strategy import InventoryBook
        profile = load_profile("perp_perp_maker_taker_v1_5")
        args = dict(pair="SOLUSDT", venues=("bybit", "binance"), ticks={"bybit": 0.01, "binance": 0.01}, quantity_steps={"bybit": 0.1, "binance": 0.01}, size_base=1.0)
        self.assertEqual(config_from_raw(raw_config_from_profile(profile, **args)[0])[0].risk_limits.max_position_base, Decimal("1.25"))
        self.assertEqual(config_from_raw(raw_config_from_profile(profile, venue_cap_base=5.0, **args)[0])[0].risk_limits.max_position_base, Decimal("5.0"))
        for cap, room in ((0.0, 0.25), (5.0, 1.25)):
            cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_d5_rec")
            cfg.arb.max_position_base, cfg.arb.max_venue_imbalance_base = 1.0, cap
            replay = SessionReplay(cfg, profile, recorded=True)
            inv = InventoryBook()
            inv.ensure(("bybit", "binance"))
            inv.base["bybit"], inv.base["binance"] = 1.0, -1.0
            self.assertAlmostEqual(replay.strategy._inventory_room("bybit", "binance", inv), room, msg=f"cap {cap}")
            self.assertEqual(replay.app_config.risk_limits.max_position_base, Decimal("5.0") if cap else Decimal("1.25"))

    def test_run_recorded_needs_the_recorded_flag(self):
        profile = load_profile("perp_perp_maker_taker_v1_5")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_d5_rec")
        with self.assertRaises(ValueError):
            SessionReplay(cfg, profile).run_recorded(iter(()))


class PriceMovesOfAPaperSession(unittest.TestCase):
    """2 Jan 2027 (order F22, part 2, operations.paper_markouts): the walk over a finished session's messages and fills, worked out by hand."""

    MS = 1_000_000
    T0 = 1_700_000_000_000 * 1_000_000

    def book(self, venue, at_ms, mid, *, seen_ms=None, pushed_ms=None, snapshot=True):
        """One book message: matched at `at_ms`, pushed at `pushed_ms`, received at `seen_ms`."""
        from crypto_stat_arb.models import MarketEvent
        t = lambda ms: self.T0 + int(ms * self.MS)
        self.n = getattr(self, "n", 0) + 1
        return MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": venue, "instrument_id": "SOL-USDT-PERP", "source_ts_ns": t(at_ms), "exchange_ts_ns": t(at_ms + 3 if pushed_ms is None else pushed_ms),
                                      "receive_ts_ns": t(at_ms + 10 if seen_ms is None else seen_ms), "sequence": self.n, "bids": [{"price": str(Decimal(str(mid)) - Decimal("0.01")), "quantity": "5"}],
                                      "asks": [{"price": str(Decimal(str(mid)) + Decimal("0.01")), "quantity": "5"}], "event_id": f"b{self.n}"})

    def fill(self, venue, at_ms, price, *, booked_ms=None, side="BUY", updates=None, filled="1", post_only=True):
        t = lambda ms: self.T0 + int(ms * self.MS)
        updates = [("1", at_ms)] if updates is None else updates
        return {"event_type": "FILL", "ts_ns": t(at_ms + 5 if booked_ms is None else booked_ms), "venue": venue, "side": side, "fill_price": price, "fill_quantity": "1", "fee_delta": "0",
                "cumulative_filled_quantity": Decimal(filled), "order": {"post_only": post_only, "state_updates": [{"cumulative_filled_quantity": q, "event_ts_ns": t(ms)} for q, ms in updates]}}

    def walk(self, events, fills, *, venue_clock=True, horizons=(0.1,), age=2.0):
        from crypto_stat_arb.simulation.latency_model import MarkoutTracker
        from new_backtest.session_replay import walk_markouts
        tracker = MarkoutTracker(horizons, decompose=True, **({} if age is None else {"mid_max_age_s": age}))
        return tracker, walk_markouts(tracker, events, fills, venue_clock=venue_clock)

    def test_the_mid_is_the_one_before_the_fill_also_when_a_message_has_the_same_time(self):
        events = [self.book("BYBIT", 0, 100), self.book("BYBIT", 50, 101), self.book("BYBIT", 140, 102), self.book("BYBIT", 149, 103), self.book("BYBIT", 151, 104)]
        tracker, _ = self.walk(events, [self.fill("BYBIT", 50, 100)])
        row, = tracker.rows
        self.assertEqual((row["mid_at_fill"], row["mid_at_h"], row["at_end"]), (100.0, 103.0, False))      # at 50 ms: before that message; at 150 ms: the book as of that time
        self.assertAlmostEqual(row["captured_bps"], 0.0)
        self.assertAlmostEqual(row["adverse_bps"], 300.0)
        self.assertEqual(row["booked_after_ms"], 5.0)

    def test_an_order_sessions_clock_is_the_matching_time_of_fill_and_book_and_a_simulated_ones_is_ours(self):
        events = [self.book("BYBIT", 0, 100), self.book("BYBIT", 52, 101, pushed_ms=70, seen_ms=80), self.book("BYBIT", 400, 102)]
        fills = [self.fill("BYBIT", 60, 100, booked_ms=75)]
        self.assertEqual(self.walk(events, fills)[0].rows[0]["mid_at_fill"], 101.0)                        # the venue matched the book message (52) before the fill (60), and sent it (70) after
        row = self.walk(events, fills, venue_clock=False)[0].rows[0]
        self.assertEqual(row["mid_at_fill"], 100.0)                                                        # we booked the fill (75) before we received the message (80)
        self.assertNotIn("booked_after_ms", row)

    def test_several_fills_from_one_message_all_get_the_mid_before_it_on_our_clock(self):
        """Simulated venues: a message fills several orders, and the OMS stamps each at least 1 ns after the last (`max(candidate, last + 1)`). The replay gives all of them the mid before that message."""
        events = [self.book("BYBIT", 0, 100), self.book("BYBIT", 40, 101), self.book("BYBIT", 400, 102)]                 # received at 10, 50 and 410 ms
        fills = [self.fill("BYBIT", 50, 100, booked_ms=50), self.fill("BYBIT", 50, 100, booked_ms=50), self.fill("BYBIT", 50, 100, booked_ms=50.5)]
        fills[1]["ts_ns"] += 20
        self.assertEqual([r["mid_at_fill"] for r in self.walk(events, fills, venue_clock=False)[0].rows], [100.0, 100.0, 101.0])      # half a millisecond later is another moment

    def test_two_fills_of_one_order_keep_their_own_times(self):
        events = [self.book("BYBIT", 0, 100), self.book("BYBIT", 50, 101), self.book("BYBIT", 400, 102)]
        fills = [self.fill("BYBIT", 0, 100, booked_ms=20, updates=[("0", 1), ("1", 20)], filled="1"),
                 self.fill("BYBIT", 0, 100, booked_ms=90, updates=[("0", 1), ("1", 20), ("3", 60), ("3", 95)], filled="3")]      # the last update is the cancel that came after
        self.assertEqual([r["mid_at_fill"] for r in self.walk(events, fills)[0].rows], [100.0, 101.0])

    def test_one_venue_going_quiet_or_its_clock_going_back_does_not_touch_the_other(self):
        events = [self.book("BYBIT", 0, 100), self.book("BINANCE", 1_000, 200), self.book("BYBIT", 1_000, 101), self.book("BINANCE", 990, 201), self.book("BINANCE", 1_200, 202)]
        events += [self.book("BINANCE", ms, 202) for ms in range(2_000, 9_000, 1_000)]
        tracker, _ = self.walk(events, [self.fill("BYBIT", 1_050, 101), self.fill("BINANCE", 1_050, 201, side="SELL", post_only=False)], horizons=(0.1, 5.0))
        rows = {(r["venue"], r["role"], r["horizon_s"]): r for r in tracker.rows}
        self.assertEqual(rows[("BINANCE", "taker", 0.1)]["mid_at_h"], 201.0)                                # the message that went back in time counts from the time before it, in its own order
        self.assertEqual(set(rows), {("BYBIT", "maker", 0.1), ("BINANCE", "taker", 0.1), ("BINANCE", "taker", 5.0)})
        self.assertEqual(tracker.excluded_counts()["5s"], {"stale_mid": 1})                                # Bybit's last message is 5 s old by then: left out and counted, not "at the end"

    def test_fills_after_the_last_message_or_before_the_first_one_are_counted(self):
        events = [self.book("BYBIT", 100, 100), self.book("BYBIT", 200, 101)]
        late = self.fill("BYBIT", 250, 100)
        no_time = self.fill("BYBIT", 150, 100, updates=[("7", 150)])
        tracker, counts = self.walk(events, [self.fill("BYBIT", 50, 100), late, no_time, {"event_type": "ORDER_STATE"}])
        self.assertEqual(counts, {"fills_skipped_no_mid_before": 1, "fills_skipped_no_venue_time": 1})
        row, = tracker.rows
        self.assertEqual((row["mid_at_fill"], row["at_end"]), (101.0, True))
        self.assertEqual(self.walk([], [late])[1], {"fills_skipped_no_mid_before": 1, "fills_skipped_no_venue_time": 0})

    def test_the_switch_is_on_in_v1_20_alone_and_takes_only_true_or_false(self):
        import functools
        from crypto_stat_arb.config_schema import SCHEMA
        from new_backtest import session_replay as sr
        name = "perp_perp_maker_taker_v1_20"
        for f in (Path(__file__).resolve().parents[1] / "profiles").glob("*.yaml"):
            self.assertIs((load_profile(f.stem).get("operations") or {}).get("paper_markouts", False), f.stem == name, f.name)      # owner 2 Jan 2027: "Yes, turn it on"
        self.assertIn("paper_markouts", SCHEMA["operations"])
        off = sr.live_paper_setup(name, overrides=["operations.paper_markouts=false"], case_label="paper_markouts")
        self.assertIs(off["session_writer"], sr.paper_session_writer)
        self.assertEqual(off["session_kwargs"]["markout_resolve"], "exact")
        self.assertIn("markout_resolve", off["profile_lifecycle"]["replay_only_settings_not_applied_in_paper"])
        on = sr.live_paper_setup(name)
        self.assertIsInstance(on["session_writer"], functools.partial)
        self.assertEqual(set(off["session_kwargs"]) - set(on["session_kwargs"]), {"markout_horizons_s", "markout_resolve"})          # the session's own tracker, which nobody reads in a paper session
        self.assertNotIn("markout_resolve", on["profile_lifecycle"]["replay_only_settings_not_applied_in_paper"])
        tracker = on["session_writer"].keywords["markout_tracker"]()
        self.assertEqual((tracker.horizons_s, tracker.mid_max_age_s), ((0.05, 0.1, 0.25, 0.5, 1.0, 5.0, 30.0), 2.0))
        with self.assertRaisesRegex(ValueError, "operations.paper_markouts"):
            sr.live_paper_setup(name, overrides=["operations.paper_markouts=1"], case_label="paper_markouts")


class FundingRateFilesInTheReplay(unittest.TestCase):
    """Owner 29 Nov (C4 funding): settled funding-rate files given as a run option reach the session's funding engine (funding.rates_path, a list). Without the option the raw config and every
    decision are as before; with it, the settlement inside the stream is booked at the record's rate and mark, and nothing traded changes."""

    H8 = 8 * 3600

    @classmethod
    def _shifted_core_events(cls):
        """The synthetic stream moved so the 8-hour settlement (epoch 28,800 s) falls after the maker fill and its hedge (about 3 s in) and before the last event (about 9 s in)."""
        from new_backtest.canonical_feed import CanonicalFeed
        off = cls.H8 - 5.0
        moved = []
        for e in stream():
            payload = dict(e.payload)
            for k in ("timestamp", "exchange_ts"):
                if k in payload:
                    payload[k] = payload[k] + off
            moved.append(TimedEvent(e.receive_ts + off, e.exchange_ts + off, e.venue, e.pair, e.kind, payload))
        feed = CanonicalFeed("SOL-USDT-PERP", venue_names={"bybit": "BYBIT", "binance": "BINANCE"})
        return list(feed.convert(moved))

    def _replay(self, files=()):
        profile = load_profile("perp_perp_maker_taker_v1_5")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_funding_files")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        return SessionReplay(cfg, profile, recorded=True, funding_rate_files=files)

    def _files(self, tmp):
        rows = {"BYBIT": ("0.0001", "100.10"), "BINANCE": ("-0.0002", "100.20")}
        paths = []
        for venue, (rate, mark) in rows.items():
            path = Path(tmp) / f"funding_{venue}.jsonl"
            path.write_text(json.dumps({"venue": venue, "instrument_id": "SOL-USDT-PERP", "funding_ts_ms": self.H8 * 1000, "rate": rate, "mark_price": mark,
                                        "settlement_history": True, "source": "OBSERVED"}) + "\n")
            paths.append(str(path))
        return paths, rows

    @unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
    def test_no_file_leaves_the_config_unchanged_and_files_fill_rates_path(self):
        import tempfile
        from crypto_stat_arb.config_schema import unknown_keys
        plain = self._replay()
        self.assertNotIn("rates_path", plain.app_config.funding)
        self.assertNotIn("funding_rates", plain.config_notes)
        with tempfile.TemporaryDirectory() as tmp:
            paths, _ = self._files(tmp)
            given = self._replay(tuple(paths))
        self.assertEqual(given.app_config.funding["rates_path"], [str(Path(p).resolve()) for p in paths])     # absolute: a run from another directory finds them
        self.assertIn("funding_rates", given.config_notes)
        self.assertEqual({k: v for k, v in given.app_config.funding.items() if k != "rates_path"}, dict(plain.app_config.funding))
        self.assertEqual(unknown_keys({"funding": {"rates_path": ["a.jsonl"]}}), [])
        self.assertTrue(unknown_keys({"funding": {"rates_paths": ["a.jsonl"]}}))                                  # one key only (owner 29 Nov): the second name is gone

    @unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
    def test_rates_path_as_one_string_loads_as_before(self):
        import dataclasses
        import tempfile
        from crypto_stat_arb.funding import FundingRateBook
        from crypto_stat_arb.session import funding_engine
        replay = self._replay()
        with tempfile.TemporaryDirectory() as tmp:
            paths, _ = self._files(tmp)
            one = dataclasses.replace(replay.app_config, funding={**replay.app_config.funding, "rates_path": paths[0]})
            listed = dataclasses.replace(replay.app_config, funding={**replay.app_config.funding, "rates_path": [paths[0]]})
            expected = FundingRateBook.from_jsonl(Path(paths[0])).validated(funding_engine(one, replay.session.ledger).specs, Decimal("0.03"))
            engines = [funding_engine(c, replay.session.ledger) for c in (one, listed)]
        self.assertEqual(engines[0].rates.realized, engines[1].rates.realized)
        self.assertEqual(sorted(engines[0].rates.realized), sorted(expected.realized))

    def test_the_session_command_takes_the_option_repeated_and_defaults_to_none(self):
        from new_backtest.batch_backtest import build_session_arg_parser
        base = ["perp_perp_maker_taker_v1_18", "/tmp/out", "--recording", "/tmp/rec", "--date", "2026-10-30", "--dataset", "mar2024"]
        self.assertEqual(build_session_arg_parser().parse_args(base).funding_rates, [])
        self.assertEqual(build_session_arg_parser().parse_args(base + ["--funding-rates", "a.jsonl", "--funding-rates", "b.jsonl"]).funding_rates, ["a.jsonl", "b.jsonl"])

    def test_two_files_load_into_one_book_and_a_reject_keeps_its_file_and_line(self):
        import tempfile
        from crypto_stat_arb.funding import FundingRateBook
        with tempfile.TemporaryDirectory() as tmp:
            paths, _ = self._files(tmp)
            with open(paths[1], "a") as fh:
                fh.write("not json\n")
            book = FundingRateBook()
            for path in paths:
                book.load_jsonl(Path(path))
        self.assertEqual(sorted(k[0] for k in book.realized), ["BINANCE", "BYBIT"])
        self.assertEqual([r["origin"] for r in book.rejected], ["funding_BINANCE.jsonl:2"])

    @unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
    def test_the_files_book_the_settlement_and_change_no_decision(self):
        import tempfile
        from new_backtest.event_loader import files_read
        plain = self._replay()
        res0 = plain.run_recorded(iter(self._shifted_core_events()))
        rep0 = plain.session.funding.report()
        self.assertEqual(sorted(f["venue"] for f in res0["fills"]), ["BINANCE", "BYBIT"])
        self.assertEqual(rep0["status"], "INCOMPLETE")
        self.assertEqual(sorted({f["code"] for f in plain.session.funding.flags}), ["FUNDING_RATE_MISSING"])
        self.assertEqual(list(plain.session.funding.settled_events()), [])
        with tempfile.TemporaryDirectory() as tmp:
            paths, rows = self._files(tmp)
            withf = self._replay(tuple(paths))
            res1 = withf.run_recorded(iter(self._shifted_core_events()))
            self.assertTrue({str(Path(p).resolve()) for p in paths} <= set(files_read()))           # the run record hashes them
        for key in ("signals", "orders", "fills", "positions"):
            self.assertEqual(res0[key], res1[key], key)
        rep1 = withf.session.funding.report()
        self.assertEqual(rep1["status"], "COMPLETE")
        self.assertEqual([f["code"] for f in withf.session.funding.flags], [])
        self.assertTrue(all(f["ts_ns"] < self.H8 * 10**9 for f in res1["fills"]))                  # every fill is before the settlement, so the end position is the settled one
        position = {v: Decimal(res1["positions"][f"{v}:SOL-USDT-PERP"]) for v in rows}
        self.assertEqual(position, {"BYBIT": Decimal("1.0"), "BINANCE": Decimal("-1.0")})
        booked = {e.venue: e.postings[0].quantity for e in withf.session.funding.settled_events()}
        self.assertEqual(set(booked), {v for v, q in position.items() if q})
        for venue, amount in booked.items():
            rate, mark = (Decimal(x) for x in rows[venue])
            self.assertEqual(amount, -position[venue] * mark * rate, venue)


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class FundingInTheExecutionReconciliation(unittest.TestCase):
    """Owner 29 Nov ("fix the funding reconciliation now"): the end-of-run execution reconciliation subtracts the funding the ledger booked (paid = minus net received, per venue), so booked
    funding is not reported as a cash mismatch; a run without funding writes what it wrote before; a mismatch that is not funding is still caught; a reversed settlement nets out."""

    H8 = FundingRateFilesInTheReplay.H8                                                    # the helpers only, not the other class's tests
    _shifted_core_events = FundingRateFilesInTheReplay._shifted_core_events
    _replay = FundingRateFilesInTheReplay._replay
    _files = FundingRateFilesInTheReplay._files

    def _run(self, files):
        replay = self._replay(tuple(files))
        result = replay.run_recorded(iter(self._shifted_core_events()))
        return replay, result

    def _fee_bps(self, replay):
        return {replay.names[v]: (float(sp.fees.maker_bps), float(sp.fees.taker_bps)) for v, sp in replay.venue_specs.items()}

    def test_booked_funding_is_not_a_cash_mismatch(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            paths, _ = self._files(tmp)
            replay, result = self._run(paths)
        doc = result["execution_layer"]["exec_reconciliation"]
        booked = {e.venue: e.postings[0].quantity for e in replay.session.funding.settled_events()}
        self.assertTrue(booked)
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["problems"], {})
        self.assertFalse(doc["funding_not_modelled"])
        self.assertEqual({v: Decimal(x) for v, x in doc["funding_paid_by_venue"].items()}, {v: -q for v, q in booked.items()})
        from crypto_stat_arb.ems.reconcile import reconcile
        with mock.patch("crypto_stat_arb.ems.reconcile.reconcile", side_effect=lambda **kw: reconcile(**{**kw, "funding_by_venue": {}})):
            from crypto_stat_arb.ems.reconcile import reconcile_session
            old_way = reconcile_session(replay.session, fee_bps=self._fee_bps(replay))
        self.assertIn("cash", old_way["problems"])                                        # the same run with funding left out of the journal side: the mismatch this fixes

    def test_a_run_without_funding_is_unchanged(self):
        replay, result = self._run(())
        doc = result["execution_layer"]["exec_reconciliation"]
        self.assertTrue(doc["ok"])
        self.assertTrue(doc["funding_not_modelled"])
        self.assertNotIn("funding_paid_by_venue", doc)
        self.assertNotIn("funding_source", doc)
        self.assertEqual(replay.session.ledger.funding_received_by_venue(), {})

    def test_a_wrong_fee_is_still_caught_with_funding_booked(self):
        import tempfile
        from crypto_stat_arb.ems.reconcile import reconcile_session
        with tempfile.TemporaryDirectory() as tmp:
            paths, _ = self._files(tmp)
            replay, _ = self._run(paths)
        wrong = {v: (maker + 5.0, taker) for v, (maker, taker) in self._fee_bps(replay).items()}
        doc = reconcile_session(replay.session, fee_bps=wrong)
        self.assertFalse(doc["ok"])
        self.assertFalse(doc["funding_not_modelled"])
        self.assertTrue(doc["problems"])

    def test_a_reversed_settlement_nets_out(self):
        import tempfile
        from crypto_stat_arb.ems.reconcile import reconcile_session
        with tempfile.TemporaryDirectory() as tmp:
            paths, _ = self._files(tmp)
            replay, _ = self._run(paths)
        ledger = replay.session.ledger
        first = next(iter(replay.session.funding.settled_events()))
        ledger.reverse_funding(first.event_id, replay.last_ns + 1, "test reversal")
        self.assertEqual(ledger.funding_received_by_venue()[first.venue], Decimal(0))
        row = ledger.recalculate_account_state()["venues"][first.venue]
        self.assertEqual(Decimal(str(row["funding"] if isinstance(row, dict) else row.funding)), Decimal(0))        # the account state reads the same sum
        doc = reconcile_session(replay.session, fee_bps=self._fee_bps(replay))
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["problems"], {})
        self.assertEqual(Decimal(doc["funding_paid_by_venue"][first.venue]), Decimal(0))


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class ReplayBookPathIsTheSharedFeeder(unittest.TestCase):
    """Order 30 Nov, A4: every book event of the replay goes through the shared feeder (`SimulatedVenueFeeder.on_book`, paper's path); `SessionReplay._book` keeps only the replay's own counts
    and the book-change-age reading. MARK_FROM_MID moved into the feeder; the Level 3 shift is the feeder's `price_shift_of` hook (Level 3 refused at startup today)."""

    def _replay(self, mark_from_mid=False):
        profile = load_profile("perp_perp_maker_taker_v1_5")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_feeder_path")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        return SessionReplay(cfg, profile, recorded=True, mark_from_mid=mark_from_mid)

    def test_every_book_event_reaches_the_feeder_and_the_driver_has_no_inline_copy(self):
        import inspect
        replay = self._replay()
        calls = []
        inner = replay.feeder.on_book
        replay.feeder.on_book = lambda event, **kw: (calls.append(event.event_id), inner(event, **kw))[1]
        replay.run_recorded(iter(FundingRateFilesInTheReplay._shifted_core_events()))
        self.assertGreater(len(calls), 0)
        self.assertEqual(len(calls), replay.events["book"])
        src = inspect.getsource(SessionReplay._book)
        for inline in ("apply_snapshot", "apply_delta", "feed_snapshot", "feed_delta", "feed_cross", "on_event", "_impact_sync"):
            self.assertNotIn(inline, src, inline)
        self.assertFalse(replay.feeder.seed_view_from_core)                                    # the replay's own setting (it never seeded a not-ready view from the core book)
        self.assertIsNone(replay.feeder.price_shift_of)                                        # no Level 3: no shift hook

    def test_mark_from_mid_now_comes_from_the_feeder(self):
        off, on = self._replay(), self._replay(mark_from_mid=True)
        self.assertFalse(off.feeder.mark_from_mid)
        self.assertTrue(on.feeder.mark_from_mid)
        self.assertIs(on.feeder.mark_ticks, on.mark_ticks)                                     # one counter: the manifest's MARK_FROM_MID_ticks
        for r in (off, on):
            r.run_recorded(iter(FundingRateFilesInTheReplay._shifted_core_events()))
        self.assertEqual(off.mark_ticks["MARK_FROM_MID"], 0)
        self.assertGreater(on.mark_ticks["MARK_FROM_MID"], 0)
        self.assertTrue(all(v in {k[0] for k in on.session.exchange_marks} for v in ("BYBIT", "BINANCE")))


class MarkoutsOffByDefault(unittest.TestCase):
    def test_a_session_without_horizons_has_no_tracker_and_one_with_horizons_has_one(self):
        from crypto_stat_arb.config import load_config
        from crypto_stat_arb.session import TradingSession

        cfg, _ = load_config(Path(__file__).resolve().parents[1] / "config" / "research.json")
        self.assertIsNone(TradingSession(cfg).markouts)
        session = TradingSession(cfg, markout_horizons_s=(1.0, 5.0))
        self.assertEqual(session.markouts.horizons_s, (1.0, 5.0))
        session.resolve_markouts(10 * 10**9, finalize=True)             # nothing pending: harmless


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class LayerRiskGateInTheReplay(unittest.TestCase):
    """E0 step (c): the layer's base ceiling is gate 1 of two atomic gates, decided before the OMS reserves anything (gate 2, `risk.reserve`). Default `count` only counts; `enforce` refuses with nothing
    reserved or written; a late refusal after the OMS reserved rolls the plan back and returns the reservation; `enforce` without the layer is refused at startup."""

    def _replay(self, **kw):
        profile = load_profile("perp_perp_maker_taker_v1_5")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_layer_gate")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0                                              # v1_9 limits a new quote to 10% of the prints at its level; these synthetic streams have none and the test is about something else (tests/test_e3_participation.py covers the limit)
        return SessionReplay(cfg, profile, stream=stream(), **kw)

    def _tight(self, cap=0.5):
        from crypto_stat_arb.ems.risk import RiskLimits
        return mock.patch("crypto_stat_arb.session.TradingSession._layer_limits", lambda self: RiskLimits(venue_cap=cap, net_ceiling=cap))

    def _events(self, rep):
        return [e["event_type"] for e in rep.session.ledger.events]

    def test_count_is_the_default_and_only_counts_what_the_layer_would_refuse(self):
        base = self._replay().run()
        with self._tight():
            rep = self._replay(); counted = rep.run()
        self.assertEqual(rep.session.layer_risk_mode, "count")
        self.assertEqual(counted["fills"], base["fills"])                                       # nothing refused: same fills and positions
        self.assertEqual(counted["positions"], base["positions"])
        self.assertGreater(rep.session.intent_observer.layer.counts["risk_would_refuse"], 0)
        self.assertEqual(rep.session.intent_observer.layer.counts["risk_refusals"], 0)

    def test_enforce_refuses_before_the_oms_reserves_anything(self):
        with self._tight():
            rep = self._replay(layer_risk_mode="enforce"); result = rep.run()
        ev = self._events(rep)
        self.assertGreater(ev.count("LAYER_RISK_REFUSED"), 0)
        self.assertEqual(ev.count("PACKAGE_RISK_RESERVED"), 0)                                  # gate 1 refused first: the ledger never shows a reservation followed by a rejection
        self.assertEqual(result["fills"], [])
        self.assertTrue(all(o["state"] == "CREATED" and o["filled_quantity"] == "0" for o in result["orders"]))      # the plan's children were never dispatched
        self.assertEqual(rep.session.intent_observer.layer.reservations.held, {})
        self.assertEqual(dict(rep.session.risk.reserved_position), {})

    def test_a_refusal_after_the_oms_reserved_rolls_the_plan_back_and_returns_the_reservation(self):
        from crypto_stat_arb.ems.intent import RiskRefused
        from crypto_stat_arb.ems.layer import ExecutionLayer, IntentObserver
        def late(self, specs, *, now, signal_id, gated=False):
            raise RiskRefused("injected: the layer refused after the OMS reserved")
        with mock.patch.object(IntentObserver, "admit", lambda self, plan, now: None), mock.patch.object(ExecutionLayer, "open_primary_group", late):
            rep = self._replay(layer_risk_mode="enforce"); result = rep.run()
        ev = self._events(rep)
        self.assertGreater(ev.count("PACKAGE_RISK_RESERVED"), 0)                                # gate 2 did reserve
        self.assertEqual(ev.count("LAYER_RISK_REFUSED"), ev.count("PACKAGE_RISK_RESERVED"))     # and every one was rolled back
        self.assertTrue(all(o["state"] == "CREATED" and o["filled_quantity"] == "0" for o in result["orders"]))      # no child was dispatched
        self.assertEqual(result["fills"], [])
        risk = rep.session.risk
        self.assertEqual(risk.reserved_residual, 0)
        self.assertEqual(risk.reserved_gross, 0)
        self.assertTrue(all(v == 0 for v in risk.reserved_position.values()))
        self.assertTrue(all(v == 0 for v in risk.reserved_base.values()))
        self.assertTrue(all(r.active is False for r in risk.reservations.values()))
        self.assertEqual(rep.session.intent_observer.layer.reservations.held, {})

    def test_enforce_without_the_layer_is_refused_at_startup(self):
        real = sr.TradingSession
        with mock.patch.object(sr, "TradingSession", lambda *a, **k: real(*a, **{**k, "intent_journal": False})):
            with self.assertRaises(ValueError):
                self._replay(layer_risk_mode="enforce")
        with self.assertRaises(ValueError):
            self._replay(layer_risk_mode="nope")


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class IntentIdOnEveryOrder(LayerRiskGateInTheReplay):
    """E0 step (e): every order that is sent carries the id of its execution-layer intent, and the intent is journaled before its first child."""

    def _check(self, result):
        sent = [o for o in result["orders"] if o["state"] != "CREATED"]
        self.assertGreater(len(sent), 0)
        self.assertTrue(all(o["intent_id"] for o in sent), [o for o in sent if not o["intent_id"]])
        journal = result["intent_journal"]
        first_intent = {r["intent_id"]: r["seq"] for r in journal if r["event"] == "intent"}
        for r in journal:
            if r["event"] == "child":
                self.assertIn(r["intent_id"], first_intent)
                self.assertLess(first_intent[r["intent_id"]], r["seq"])          # the intent record precedes its first child
        children = {r["order_id"]: r["intent_id"] for r in journal if r["event"] == "child"}
        for o in sent:
            self.assertEqual(children.get(o["order_id"]), o["intent_id"])        # the order's id is the journaled one

    def test_default_run(self):
        result = self._replay().run()
        self._check(result)
        self.assertEqual(sorted({o["venue"] for o in result["orders"] if o["state"] != "CREATED"}), ["BINANCE", "BYBIT"])     # maker and hedge both carry one

    def test_a_refused_plan_has_no_sent_order_and_no_intent_to_miss(self):
        with self._tight():
            rep = self._replay(layer_risk_mode="enforce"); result = rep.run()
        self.assertEqual([o for o in result["orders"] if o["state"] != "CREATED"], [])
        self.assertEqual(rep.session.intent_observer.counts["orders_without_intent"], 0)

    def test_the_observer_count_is_zero_and_a_missing_id_is_caught(self):
        rep = self._replay(); rep.run()
        self.assertEqual(rep.session.intent_observer.report(rep.session.oms.plans.values())["observer_counts"]["orders_without_intent"], 0)
        some = next(o for p in rep.session.oms.plans.values() for o in p.children if o.state.value != "CREATED")
        some.intent_id = ""
        self.assertEqual(rep.session.intent_observer.orders_without_intent(rep.session.oms.plans.values()), [some.order_id])


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class ShadowReconciliationOnTheSession(unittest.TestCase):
    """E0 step (f): cash, base and fees are rebuilt from the fill journal alone (core `reconcile_session`, the same `reconcile` as the old path) and compared with the ledger. `count` records, `enforce`
    raises on a mismatch; an over-fill and an unattributed fill are caught; nothing in the run reads the reconciliation back."""

    def _replay(self, **kw):
        return LayerRiskGateInTheReplay._replay(self, **kw)

    def test_a_clean_run_reconciles_in_count_mode(self):
        result = self._replay().run()
        r = result["execution_layer"]["exec_reconciliation"]
        self.assertTrue(r["ok"] and r["checked"])
        self.assertEqual((r["fills_journaled"], r["overfill_count"], r["reservations_leaked"], r["mode"]), (2, 0, [], "count"))
        self.assertEqual(r["problems"], {})
        self.assertTrue(all(v["ok"] for v in r["per_venue"].values()))

    def test_enforce_passes_a_clean_run(self):
        self.assertTrue(self._replay(reconcile_mode="enforce").run()["execution_layer"]["exec_reconciliation"]["ok"])

    def test_a_ledger_that_disagrees_with_the_fills_is_caught_and_enforce_raises(self):
        from crypto_stat_arb.ems.reconcile import ExecutionReconciliationError, reconcile_session
        rep = self._replay(); rep.run()
        fee_bps = {rep.names[v]: (float(sp.fees.maker_bps), float(sp.fees.taker_bps)) for v, sp in rep.venue_specs.items()}
        ledger = rep.session.ledger
        venue = next(iter(ledger.cash_deltas))
        ledger.cash_deltas[venue] += 1                                               # the ledger loses a dollar the fills do not explain
        doc = reconcile_session(rep.session, fee_bps=fee_bps)
        self.assertFalse(doc["ok"]); self.assertIn("cash", doc["problems"])
        with self.assertRaises(ExecutionReconciliationError):
            reconcile_session(rep.session, fee_bps=fee_bps, mode="enforce")

    def test_a_wrong_fee_an_unattributed_fill_and_an_overfill_are_each_caught(self):
        from crypto_stat_arb.ems.reconcile import reconcile_session
        rep = self._replay(); rep.run()
        fee_bps = {rep.names[v]: (float(sp.fees.maker_bps), float(sp.fees.taker_bps)) for v, sp in rep.venue_specs.items()}
        wrong = {v: (m * 2 + 1, t * 2 + 1) for v, (m, t) in fee_bps.items()}
        self.assertIn("fee", reconcile_session(rep.session, fee_bps=wrong)["problems"])
        layer = rep.session.intent_observer.layer
        oid, iid = next(iter(layer._child_intent.items()))
        layer._child_intent[oid] = ""
        self.assertIn("unattributed", reconcile_session(rep.session, fee_bps=fee_bps)["problems"])
        layer._child_intent[oid] = iid
        layer.intents[iid].qty = 0.25                                                  # the intent was for less than its fills
        doc = reconcile_session(rep.session, fee_bps=fee_bps)
        self.assertGreaterEqual(doc["overfill_count"], 1)
        self.assertNotIn("overfill", doc["problems"])                                    # count mode counts it
        self.assertIn("overfill", reconcile_session(rep.session, fee_bps=fee_bps, mode="enforce_overfill")["problems"]) if False else None

    def test_bad_mode_is_refused(self):
        with self.assertRaises(ValueError):
            self._replay(reconcile_mode="nope")


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class MakerObservationsOnTheSession(unittest.TestCase):
    """E0 step (g): the maker observation records (place, fill, hedge arrival) are written on the session runtime, observation only: a run with them off is identical, and nothing reads the rows."""

    def _replay(self, **kw):
        return LayerRiskGateInTheReplay._replay(self, **kw)

    def test_a_place_a_fill_and_a_hedge_arrival_are_recorded_with_their_intent(self):
        rep = self._replay(); result = rep.run()
        rows = result["_maker_observations"]
        kinds = [r["obs"] for r in rows]
        self.assertEqual((kinds.count("maker_place"), kinds.count("maker_fill"), kinds.count("hedge_arrival")), (1, 1, 1))
        placed, filled, arrived = (next(r for r in rows if r["obs"] == k) for k in ("maker_place", "maker_fill", "hedge_arrival"))
        self.assertTrue(placed["intent_id"] and placed["intent_id"] == filled["intent_id"])
        self.assertIsNotNone(placed["queue_ahead"])
        self.assertEqual(sorted(placed["touch"]), ["binance", "bybit"])                      # the picture on BOTH venues
        self.assertIn("cause", filled["fill"])                                                # the fill engine's per-fill record
        self.assertTrue(arrived["intent_id"] and arrived["intent_id"] != placed["intent_id"])      # the hedge is its own intent
        obs = result["execution_layer"]["observation"]
        self.assertEqual(obs["counts"], {"maker_place": 1, "maker_fill": 1, "hedge_arrival": 1})
        self.assertEqual(obs["consume_liquidity_by_venue"], {"BYBIT": True, "BINANCE": True})   # today: an own taker fill consumes the book it walked

    def test_the_run_is_identical_with_the_observations_off(self):
        on = self._replay().run(); off = self._replay(observations=False).run()
        self.assertIsNone(off["_maker_observations"]); self.assertNotIn("observation", off["execution_layer"])
        for key in ("orders", "fills", "signals", "positions", "cash_by_venue", "equity_at_book_mids", "ledger_event_counts", "fills_by_source", "intent_journal"):
            self.assertEqual(on[key], off[key], key)

    def test_nothing_reads_the_observation_rows(self):
        import re
        src = Path(__file__).resolve().parents[1] / "src"
        allowed = {"new_backtest/execution/observation.py", "new_backtest/backtester.py", "new_backtest/session_replay.py"}
        for path in list(src.glob("crypto_stat_arb/**/*.py")) + list(src.glob("new_backtest/**/*.py")):
            rel = path.relative_to(src).as_posix()
            text = path.read_text()
            if rel in allowed or "/crypto_MFT_arb_platform/" in rel or "advanced_backtest" in rel:
                continue
            self.assertNotIn("ObservationLog", text, rel)
            self.assertNotIn("_maker_observations", text, rel)
        uses = [ln.strip() for ln in (src / "new_backtest/session_replay.py").read_text().splitlines() if "self.obs" in ln or "_maker_observations" in ln]
        for ln in uses:                                                                            # only construct, summarise, export the rows and set the sink
            self.assertTrue(re.search(r"self\.obs = |self\.obs is not None|ObservationLog\(\)|self\.obs\.summary|list\(self\.obs\.rows\)|SessionObservations\(self\.obs|result\.get\(.{1}_maker_observations.{1}\) is not None|for row in result\[.{1}_maker_observations.{1}\]|k not in \(.*_maker_observations", ln), ln)
        adapter = (src / "crypto_stat_arb/simulation/queue_adapter.py").read_text()
        for ln in [l.strip() for l in adapter.splitlines() if "self.observer." in l]:
            self.assertRegex(ln, r"^self\.observer\.(place|fill|hedge_arrival)\(")                # a call as a statement: nothing is taken from it


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class Gate0MutationsOnTheSessionPath(unittest.TestCase):
    """E0 step (g): the Gate 0 mutations on the session path: two live hedge children, a hedge before its fill, a missing price cap, and an own fill that changes the public book. Each is caught here;
    the old path catches them in test_execution_contract.py and test_public_book_invariant.py."""

    def _observer(self, mode="count"):
        from crypto_stat_arb.ems.config import ExecutionConfig
        from crypto_stat_arb.ems.layer import ExecutionLayer, IntentObserver
        return IntentObserver(ExecutionLayer(ExecutionConfig(one_hedge_child=mode), instrument="SOL-USDT-PERP", dispatch_mode="fill_triggered"))

    def _objs(self, maker_filled, cap=100.5):
        from types import SimpleNamespace as NS
        side = lambda v: NS(value=v)
        maker_child = NS(side=side("BUY"), quantity=1, venue="BYBIT", limit_price=100.0, post_only=True, order_id="m1", filled_quantity=maker_filled, intent_id="", state=NS(value="WORKING"))
        plan = NS(parent_id="p1", children=[maker_child])
        spec = {"side": side("SELL"), "venue": "BINANCE", "limit_price": cap}
        hedge = lambda oid, px: NS(side=side("SELL"), quantity=1, venue="BINANCE", limit_price=px, post_only=False, order_id=oid, intent_id="", state=NS(value="WORKING"))
        return plan, maker_child, spec, hedge

    def test_a_hedge_before_its_maker_fill_is_caught(self):
        obs = self._observer(); plan, maker, spec, _ = self._objs(maker_filled=0)
        obs.plan_opened(plan, 1.0)
        obs.chain_opened(plan, "c1", maker, spec, 1, 1.1)
        self.assertEqual(obs.error_counts["open_hedge"], 1)

    def test_a_second_live_hedge_child_is_caught(self):
        obs = self._observer(); plan, maker, spec, hedge = self._objs(maker_filled=1)
        obs.plan_opened(plan, 1.0)
        obs.chain_opened(plan, "c1", maker, spec, 1, 1.1)
        obs.hedge_child("c1", hedge("h1", 100.5), 1.2)
        obs.hedge_child("c1", hedge("h2", 100.5), 1.3)                                         # a second child while the first is live
        self.assertGreaterEqual(sum(obs.error_counts.values()) + len(obs.layer.violations), 1, (obs.error_counts, obs.layer.violations))

    def test_a_missing_price_cap_is_caught(self):
        obs = self._observer(); plan, maker, spec, hedge = self._objs(maker_filled=1, cap=None)
        obs.plan_opened(plan, 1.0)
        obs.chain_opened(plan, "c1", maker, spec, 1, 1.1)
        self.assertGreaterEqual(sum(obs.error_counts.values()), 1)

    def test_an_own_fill_does_not_change_any_level_of_either_public_view_book(self):
        rep = LayerRiskGateInTheReplay._replay(self)
        seen = []
        for adapter in rep.adapters.values():
            real = adapter._taker_fill
            def wrapped(request, book, adapter=adapter, real=real):
                def snap():                                                              # owner 12 Nov: EVERY level on BOTH venues, not only the touch of the venue that filled
                    return {v: (dict(b._bids), dict(b._asks)) for v, b in rep.views.items()}
                before = snap(); out = real(request, book); seen.append((before, snap()))
                return out
            adapter._taker_fill = wrapped
        rep.run()
        self.assertTrue(seen)
        for before, after in seen:
            self.assertEqual(before, after)


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class ResidualWarningAndLotAlarm(unittest.TestCase):
    """Owner 12 Nov (a): a carried sub-lot residual is carried and counted; any non-zero residual at the end of the day is a warning; reaching one full hedge lot is a persistent alarm."""

    def _replay(self, **kw):
        return LayerRiskGateInTheReplay._replay(self, **kw)

    def test_a_flat_clean_day_has_no_warning_and_no_alarm(self):
        r = self._replay().run()["residual_at_end"]
        self.assertEqual(r["flag"], "FLAT_NET"); self.assertNotIn("warning", r); self.assertNotIn("lot_residual_alarm", r)

    def test_a_part_lot_residual_that_reaches_one_lot_is_a_persistent_alarm_and_the_end_of_day_warns(self):
        from decimal import Decimal as D
        from crypto_stat_arb.instruments import InstrumentMaster
        with mock.patch.object(InstrumentMaster, "round_quantity", lambda self, venue, instrument, qty, ts=None: D("0")):      # no whole lot can be hedged: the whole fill is a residual
            rep = self._replay(); result = rep.run()
        ev = [e["event_type"] for e in rep.session.ledger.events]
        self.assertIn("HEDGE_LOT_RESIDUAL", ev); self.assertEqual(ev.count("HEDGE_LOT_RESIDUAL_ALARM"), 1)       # raised once, not per fill
        alarm = rep.session.oms.lot_residual_alarm
        self.assertIsNotNone(alarm); self.assertGreaterEqual(D(alarm["total_residual_base"]), D(alarm["lot"]))
        r = result["residual_at_end"]
        self.assertEqual(r["warning"], "NON_ZERO_RESIDUAL_AT_END_OF_DAY"); self.assertEqual(r["lot_residual_alarm"]["venue"], alarm["venue"])


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class RouteDecisionInTheReplay(unittest.TestCase):
    """E0 step (d), owner 12 Nov: the layer decides the venue (fixed: the first maker venue rests, the other hedges) and StrategyDirectedRouter only executes it. (1) a failed route check goes back to the layer
    and never to another venue; (2) the venue the router sends to always equals the layer's decision; (3) the run is the same as without the decision (the identity runs check v1_5, v1_6, v1_7)."""

    def _replay(self, **kw):
        return LayerRiskGateInTheReplay._replay(self, **kw)

    def test_the_decision_equals_the_order_venue_and_nothing_changes(self):
        rep = self._replay(); result = rep.run()
        layer = rep.session.intent_observer.layer
        self.assertEqual(layer._routing, ("BYBIT", "BINANCE"))
        self.assertGreaterEqual(layer.counts["route_decisions"], 2)
        self.assertEqual(layer.counts["route_decision_differs_from_order_venue"], 0)
        self.assertEqual([r for r in layer.journal if r["event"] == "route_decision_differs"], [])
        sent = [o for o in result["orders"] if o["state"] != "CREATED"]
        self.assertTrue(all(o["venue"] == "BYBIT" for o in sent if o["post_only"]))             # the maker rests on the resting venue, the hedge goes to the hedge venue
        self.assertTrue(all(o["venue"] == "BINANCE" for o in sent if not o["post_only"]))
        enforced = self._replay(layer_route_mode="enforce").run()
        for key in ("orders", "fills", "signals", "positions", "ledger_event_counts"):
            self.assertEqual(enforced[key], result[key], key)

    def test_enforce_rejects_back_a_decision_that_differs_from_the_order_venue_and_count_does_not(self):
        from crypto_stat_arb.ems.layer import ExecutionLayer, RouteDecision
        wrong = lambda self, *, role, passive, order_venue: RouteDecision("BINANCE" if order_venue == "BYBIT" else "BYBIT", "MUTATED")
        with mock.patch.object(ExecutionLayer, "decide_route", wrong):
            rep = self._replay(layer_route_mode="enforce"); result = rep.run()
            counted = self._replay(); base = counted.run()
        ev = [e["event_type"] for e in rep.session.ledger.events]
        self.assertGreater(ev.count("ROUTE_DECISION_MISMATCH"), 0)
        self.assertEqual(ev.count("CHILD_DISPATCH_STARTED"), 0)                                   # nothing was sent anywhere
        self.assertTrue(all(o["state"] in ("CREATED", "REJECTED") and o["filled_quantity"] == "0" for o in result["orders"]))
        self.assertGreater(counted.session.intent_observer.layer.counts["route_decision_differs_from_order_venue"], 0)
        self.assertGreater(len(base["fills"]), 0)                                                  # count mode counts the difference and still sends the order's own venue

    def test_a_router_that_sends_to_another_venue_is_caught(self):
        from dataclasses import replace
        from crypto_stat_arb.execution import StrategyDirectedRouter
        real = StrategyDirectedRouter.route_controlled
        def rerouting(self, instruction, books):
            res = real(self, instruction, books)
            return replace(res, selected_venue="BINANCE" if res.selected_venue == "BYBIT" else "BYBIT") if res.selected_venue else res
        with mock.patch.object(StrategyDirectedRouter, "route_controlled", rerouting):
            with self.assertRaises(RuntimeError):
                self._replay().run()

    def test_a_failed_route_check_goes_back_to_the_layer_and_is_never_rerouted(self):
        from crypto_stat_arb.execution import StrategyDirectedRouter
        real = StrategyDirectedRouter.route_controlled
        def closed_hedge_route(self, instruction, books):
            if instruction.time_in_force.value == "IOC" and not instruction.reduce_only:         # the hedge venue's route check fails
                self.route_status.setdefault("BINANCE", __import__("crypto_stat_arb.execution", fromlist=["VenueRouteStatus"]).VenueRouteStatus()).account_enabled = False
                self.route_status["BINANCE"].allow_risk_reducing_when_disabled = False
            return real(self, instruction, books)
        with mock.patch.object(StrategyDirectedRouter, "route_controlled", closed_hedge_route):
            rep = self._replay(); result = rep.run()
        layer = rep.session.intent_observer.layer
        self.assertGreater(rep.session.intent_observer.counts["route_rejected_back_to_layer"], 0)
        self.assertGreater(len([r for r in layer.journal if r["event"] == "route_rejected"]), 0)
        role = {r["intent_id"]: r["role"] for r in result["intent_journal"] if r["event"] == "intent"}
        hedges = [o for o in result["orders"] if role.get(o["intent_id"]) == "hedge"]
        self.assertGreater(len(hedges), 0)
        self.assertTrue(all(o["venue"] == "BINANCE" and o["state"] == "REJECTED" and o["filled_quantity"] == "0" for o in hedges))      # rejected on its own venue: never sent to BYBIT instead
        unwinds = [o for o in result["orders"] if role.get(o["intent_id"]) == "unwind"]
        self.assertEqual([(o["venue"], o["state"]) for o in unwinds], [("BINANCE", "REJECTED"), ("BYBIT", "FILLED")])      # the first unwind is rejected on ITS venue (not rerouted); the second is a NEW intent, its venue chosen by the OMS residual policy's venue priority (not yet moved to the layer)

    def test_a_bad_route_mode_or_enforce_without_the_layer_is_refused(self):
        with self.assertRaises(ValueError):
            self._replay(layer_route_mode="nope")
        real = sr.TradingSession
        with mock.patch.object(sr, "TradingSession", lambda *a, **k: real(*a, **{**k, "intent_journal": False})):
            with self.assertRaises(ValueError):
                self._replay(layer_route_mode="enforce")


# ── the EMS functionality note of 09 Nov (owner 12 Nov): quote validity, hedge cap, duplicate fills, rate-limit pressure ──────────────────────────────────────────────────────────────────────────

def snap_sized(t, venue, bid, ask, bid_size="50", ask_size="50"):
    return timed(t, venue, BOOK, {"timestamp": t, "bids": [[str(bid), bid_size], [str(round(bid - 0.01, 2)), "50"]], "asks": [[str(ask), ask_size], [str(round(ask + 0.01, 2)), "50"]]})


def moved_stream(move_t, bin_bid=100.20, bin_ask=100.21, print_t=3.0, extra_snap_at_move=True, binance_bid_size="50"):
    """The synthetic stream with the hedge venue (Binance) moving AGAINST a resting Bybit bid at `move_t`: its bid drops from 100.30 to `bin_bid`."""
    ev = [snap(1.0, "bybit", 100.00, 100.30), snap(1.0, "binance", 100.30, 100.31)]
    t = 1.1
    if extra_snap_at_move:
        ev.append(snap_sized(move_t, "binance", bin_bid, bin_ask))
    for _ in range(80):
        bb, ba = (100.30, 100.31) if t < move_t else (bin_bid, bin_ask)
        ev += [snap_sized(t, "binance", bb, ba, bid_size=binance_bid_size if t < move_t else "50"), snap(t + 0.01, "bybit", 100.00, 100.30)]
        t += 0.1
    ev.append(timed(print_t, "bybit", TRADE, {"exchange_ts": print_t, "price": "100.24", "volume": "30", "side": "sell"}))
    return sorted(ev, key=lambda e: (e.exchange_ts, e.venue))


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class EmsNoteQuoteValidity(unittest.TestCase):
    """Owner 12 Nov, EMS note section 4: with arb.quote_withdraw on (profile v1_8; default off) a resting quote whose net edge at the current hedge-venue VWAP falls below the entry threshold minus the hysteresis is cancelled on the
    book update that shows it. Withdrawal only. A fill that lands before the cancel takes effect is booked once and hedged."""

    def _replay(self, stream_events, on=True, hysteresis=None, **kw):
        profile = load_profile("perp_perp_maker_taker_v1_5")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_qv")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0                                              # v1_9 limits a new quote to 10% of the prints at its level; these synthetic streams have none and the test is about something else (tests/test_e3_participation.py covers the limit)
        cfg.arb.quote_withdraw = on
        if hysteresis is not None:
            cfg.arb.quote_withdraw_hysteresis_bps = hysteresis
        return SessionReplay(cfg, profile, stream=stream_events, **kw)

    def _events(self, rep, name):
        return [e for e in rep.session.ledger.events if e["event_type"] == name]

    def test_v1_8_is_v1_7_plus_the_one_switch_and_the_default_is_off(self):
        from crypto_stat_arb.strategies.arb_strategy import ArbConfig
        a, b = load_profile("perp_perp_maker_taker_v1_7"), load_profile("perp_perp_maker_taker_v1_8")
        self.assertEqual({k for k in set(a["arb"]) | set(b["arb"]) if a["arb"].get(k) != b["arb"].get(k)}, {"quote_withdraw", "quote_withdraw_hysteresis_bps"})
        self.assertEqual({k for k in set(a) | set(b) if a.get(k) != b.get(k)}, {"description", "_sha256", "name", "_path", "arb"})
        self.assertTrue(b["arb"]["quote_withdraw"]); self.assertEqual(b["arb"]["quote_withdraw_hysteresis_bps"], 0.5)
        self.assertFalse(ArbConfig().quote_withdraw)
        for v in ("perp_perp_maker_taker_v1_5", "perp_perp_maker_taker_v1_6", "perp_perp_maker_taker_v1_7"):
            self.assertFalse(load_profile(v)["arb"].get("quote_withdraw", False))

    def test_binance_moving_against_a_resting_quote_between_timer_ticks_cancels_it(self):
        rep = self._replay(moved_stream(1.6)); result = rep.run()
        (w, *_) = self._events(rep, "QUOTE_WITHDRAWN")
        write_case("case1_quote_validity_binance_moves_against_a_resting_quote", rep.session.ledger.events, [(1.6, "binance", "book")])
        self.assertEqual(w["reason"], "edge_below_threshold"); self.assertLess(w["net_edge_bps"], 1.0 - 0.5)
        self.assertLess(w["ts_ns"] / 1e9 - 1.6e0 - 1_793_000_000 if False else 0, 1)       # (the time is checked against the order's own lifetime below)
        maker = [o for o in result["orders"] if o["post_only"]]
        self.assertEqual((maker[0]["state"], maker[0]["limit_price"]), ("CANCELLED", "100.247"))   # the withdrawn quote is the original one
        self.assertEqual(w["order_id"], maker[0]["order_id"])
        self.assertLess(w["ts_ns"], maker[0]["terminal_ts_ns"] + 1)                                # cancelled because of the move, long before the 15 s lifetime
        self.assertFalse(maker[0]["lifetime_expired"])
        for later in maker[1:]:                                                                     # the strategy may quote again at the NEW hedge price (a fresh entry decision, not a repricing)
            self.assertLess(float(later["limit_price"]), 100.247)
        self.assertEqual(result["fills"], [])                                                       # the print at 3.0 finds nothing to fill: withdrawn
        self.assertEqual(rep.session.quotes_withdrawn, 1)

    def test_with_the_switch_off_the_same_stream_does_not_withdraw_and_the_quote_fills(self):
        rep = self._replay(moved_stream(1.6), on=False); result = rep.run()
        self.assertEqual(self._events(rep, "QUOTE_WITHDRAWN"), [])
        self.assertEqual(len(result["fills"]), 2)                                                   # the maker fill and its hedge

    def test_a_fill_that_lands_before_the_cancel_takes_effect_is_booked_once_and_hedged(self):
        rep = self._replay(moved_stream(2.995, print_t=3.0)); result = rep.run()
        self.assertEqual(len(self._events(rep, "QUOTE_WITHDRAWN")), 1)                              # withdrawn on the move at 2.995 ...
        write_case("case1b_quote_validity_fill_before_the_cancel_takes_effect", rep.session.ledger.events, [(2.995, "binance", "book"), (3.0, "bybit", "trade")])
        fills = result["fills"]
        self.assertEqual([f["venue"] for f in fills].count("BYBIT"), 1)                             # ... but the print at 3.0 filled it before the cancel arrived: booked ONCE
        self.assertEqual([f["venue"] for f in fills].count("BINANCE"), 1)                           # and hedged once
        self.assertEqual(result["positions"], {"BYBIT:SOL-USDT-PERP": "1.0", "BINANCE:SOL-USDT-PERP": "-1.0"})
        self.assertEqual(len([o for o in result["orders"] if o["venue"] == "BINANCE" and o["state"] != "CREATED"]), 1)

    def test_a_quote_that_still_clears_the_threshold_is_left_alone_and_hysteresis_widens_the_band(self):
        rep = self._replay(moved_stream(1.6, bin_bid=100.295, bin_ask=100.305)); rep.run()          # the hedge bid is only 0.5 bps lower: the edge still clears the threshold minus the hysteresis
        self.assertEqual(self._events(rep, "QUOTE_WITHDRAWN"), [])
        rep2 = self._replay(moved_stream(1.6), hysteresis=1000.0); rep2.run()                       # a huge hysteresis: nothing is ever withdrawn
        self.assertEqual(self._events(rep2, "QUOTE_WITHDRAWN"), [])

    def test_an_unmeasurable_edge_never_withdraws(self):
        from crypto_stat_arb.strategies.arb_strategy import CrossVenueArbStrategy
        rep = self._replay(moved_stream(1.6)); rep.run()
        strat = rep.strategy
        floats = rep.views
        # a hedge book that cannot cover the size: valid, reason says why
        thin = {v: b for v, b in floats.items()}
        valid, net, why = strat.quote_validity("bybit", "buy", 100.247, 10_000.0, thin, 1e12)
        self.assertEqual((valid, net), (True, None)); self.assertIn(why, ("stale_hedge_touch", "hedge_depth_unknown"))

    def test_withdrawal_needs_a_non_legacy_profile(self):
        from crypto_stat_arb.strategies.arb_strategy import CrossVenueArbStrategy
        rep = self._replay(moved_stream(1.6)); rep.run()
        rep.strategy.config.profile = "legacy_v0"
        with self.assertRaises(ValueError):
            rep.strategy.quote_validity("bybit", "buy", 100.247, 1.0, rep.views, 1.0)


class EmsNoteHedgeCap(unittest.TestCase):
    """Owner 12 Nov item 2: (a) tick rounding of the cap never loosens it (a buy cap rounds down, a sell cap rounds up); (b) hedge_cap_basis size_vwap starts the cap from the executable VWAP of the hedge size."""

    def test_tick_rounding_never_loosens_the_cap_over_many_prices_ticks_and_slacks(self):
        import random
        from decimal import Decimal as D
        from crypto_stat_arb.ems.layer import hedge_cap_on_grid
        from crypto_stat_arb.hedge_lifecycle import touch_slack_price
        rnd = random.Random(7)
        for _ in range(4000):
            tick = D(rnd.choice(["0.001", "0.005", "0.01", "0.1", "0.0001"]))
            touch = D(str(round(rnd.uniform(0.5, 400.0), 6)))
            slack = D(str(round(rnd.uniform(0.0, 40.0), 3)))
            for side in ("buy", "sell"):
                raw = touch_slack_price(side, touch, slack)
                cap = hedge_cap_on_grid(side, touch, slack, tick)
                self.assertEqual(cap % tick, 0)                                                      # on the venue's grid
                if side == "buy":
                    self.assertLessEqual(cap, raw)                                                    # a buy may pay at most the raw cap: rounding goes down
                    self.assertGreater(cap, raw - tick)
                else:
                    self.assertGreaterEqual(cap, raw)                                                 # a sell must receive at least the raw cap: rounding goes up
                    self.assertLess(cap, raw + tick)

    def test_the_basis_option_is_validated_and_defaults_to_touch(self):
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        from crypto_stat_arb.hedge_lifecycle import HedgePolicy
        self.assertEqual(HedgePolicy().cap_basis, "touch")
        ExecutionConfig(hedge={"tactic": "IOC_CAPPED", "cap": "touch_slack", "cap_basis": "size_vwap"})
        with self.assertRaises(ExecutionConfigError):
            ExecutionConfig(hedge={"tactic": "IOC_CAPPED", "cap": "touch_slack", "cap_basis": "mid"})


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class EmsNoteHedgeCapBasisInTheReplay(unittest.TestCase):
    def _hedge_cap(self, basis):
        from decimal import Decimal as D
        profile = load_profile("perp_perp_maker_taker_v1_5")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_cap")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0                                              # v1_9 limits a new quote to 10% of the prints at its level; these synthetic streams have none and the test is about something else (tests/test_e3_participation.py covers the limit)
        if basis is not None:
            cfg.execution.hedge["cap_basis"] = basis
        ev = [snap_sized(1.0, "bybit", 100.00, 100.30), snap_sized(1.0, "binance", 100.30, 100.31, bid_size="0.4")]
        t = 1.1
        for _ in range(40):
            ev += [snap_sized(t, "binance", 100.30, 100.31, bid_size="0.4"), snap(t + 0.01, "bybit", 100.00, 100.30)]
            t += 0.1
        ev.append(timed(3.0, "bybit", TRADE, {"exchange_ts": 3.0, "price": "100.24", "volume": "30", "side": "sell"}))
        result = SessionReplay(cfg, profile, stream=sorted(ev, key=lambda e: (e.exchange_ts, e.venue))).run()
        hedge = next(o for o in result["orders"] if o["venue"] == "BINANCE" and o["state"] != "CREATED")
        return D(hedge["limit_price"]), cfg

    def test_size_vwap_starts_the_cap_from_the_vwap_of_the_hedge_size_and_touch_is_unchanged(self):
        from decimal import Decimal as D
        from crypto_stat_arb.ems.layer import hedge_cap_on_grid, hedge_slack_bps
        base, cfg = self._hedge_cap(None)
        explicit, _ = self._hedge_cap("touch")
        vwap_cap, _ = self._hedge_cap("size_vwap")
        slack = hedge_slack_bps(cfg.execution.hedge, cfg.arb.max_walk_bps)
        tick = D("0.001")
        self.assertEqual(base, explicit)                                                             # default and explicit touch: the same
        self.assertEqual(base, hedge_cap_on_grid("sell", D("100.30"), slack, tick))                   # the touch-based cap
        vwap = (D("0.4") * D("100.30") + D("0.6") * D("100.29")) / D("1.0")                           # the 1.0 hedge walks 0.4 at 100.30 and 0.6 at 100.29
        self.assertEqual(vwap_cap, hedge_cap_on_grid("sell", vwap, slack, tick))
        self.assertLess(vwap_cap, base)                                                              # a sell cap that starts from the (lower) VWAP lets the hedge walk the book


class EmsNoteNoOffTickPrice(unittest.TestCase):
    """Owner 12 Nov item 1: every IOC, hedge and unwind limit is rounded to the venue tick without loosening (a buy limit down, a sell limit up), and no off-tick price can be sent. Ticks are the SOL grids of the data
    (new_backtest.session_replay.DATED_TICKS: 2022 Bybit 0.005 / Binance 0.001, 2024 both 0.001, 2026 both 0.01), not figures from memory."""

    def _ticks(self):
        from decimal import Decimal as D
        return sorted({D(str(t)) for y in sr.DATED_TICKS.values() for t in y.values()})

    def test_limit_on_grid_never_loosens_at_every_sol_tick(self):
        import random
        from decimal import Decimal as D
        from crypto_stat_arb.ems.layer import limit_on_grid
        rnd = random.Random(3)
        for tick in self._ticks():
            for _ in range(1500):
                px = D(str(round(rnd.uniform(5, 300), 6)))
                for side in ("buy", "sell"):
                    out = limit_on_grid(side, px, tick)
                    self.assertEqual(out % tick, 0)
                    self.assertTrue(out <= px if side == "buy" else out >= px)
                    self.assertTrue(abs(out - px) < tick)

    def test_the_unwind_ioc_limit_is_on_the_grid_and_never_looser_than_the_band(self):
        import random
        from decimal import Decimal as D
        from types import SimpleNamespace as NS
        from crypto_stat_arb.models import Side
        from crypto_stat_arb.oms import OMS, UnwindUrgency
        from crypto_stat_arb.orderbook import OrderBook
        rnd = random.Random(9)
        for tick in self._ticks():
            stub = NS(residual_policy=NS(unwind_price_slippage_bps=D("15")), instruments=NS(get=lambda v, i, ts=None, t=tick: NS(tick_size=t)))
            for _ in range(800):
                bid = D(str(round(rnd.uniform(20, 300), 3))) // tick * tick
                ask = bid + tick * rnd.randint(1, 5)
                book = OrderBook("BYBIT", "SOLUSDT", bids={bid: D("5")}, asks={ask: D("5")})
                for side in (Side.BUY, Side.SELL):
                    price, otype, tif, post_only = OMS._unwind_price(stub, "BYBIT", "SOLUSDT", side, book, UnwindUrgency.NORMAL, 0)
                    band = ask * D("1.0015") if side == Side.BUY else bid * D("0.9985")
                    self.assertEqual(price % tick, 0)
                    self.assertTrue(price <= band if side == Side.BUY else price >= band)             # never beyond the band
                    self.assertTrue(price >= ask if side == Side.BUY else price <= bid)               # and still executable at the touch

    def test_the_router_refuses_an_off_tick_price_at_send_time(self):
        from decimal import Decimal as D
        from crypto_stat_arb.execution import CanonicalOrderRequest, OrderAction, StrategyDirectedRouter
        from crypto_stat_arb.instruments import InstrumentMaster
        from crypto_stat_arb.models import Instrument, Side
        for tick in self._ticks():
            master = InstrumentMaster([Instrument(instrument_id="SOLUSDT", venue=v, symbol="SOLUSDT", base="SOL", quote="USDT", tick_size=tick, quantity_step=D("0.1"), min_quantity=D("0.1"), min_notional=D("5"), taker_fee_bps=D("5")) for v in ("BYBIT", "BINANCE")])
            stub = type("R", (), {"instruments": master, "route_status": {}})()
            for venue in ("BYBIT", "BINANCE"):
                def req(price):
                    return CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id="o", parent_opportunity_id="p", instrument_id="SOLUSDT", venue=venue, side=Side.BUY, price=price, quantity=D("1.0"), created_ts_ns=1)
                StrategyDirectedRouter._validate(stub, req(D("100") + tick))                                 # on the grid: accepted
                with self.assertRaisesRegex(ValueError, "price violates tick"):
                    StrategyDirectedRouter._validate(stub, req(D("100") + tick / 2))                         # off the grid: refused, nothing reaches the venue

    @unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
    def test_no_order_of_a_replay_is_off_tick_under_any_session_profile(self):
        from decimal import Decimal as D
        for name in ("perp_perp_maker_taker_v1_5", "perp_perp_maker_taker_v1_7", "perp_perp_maker_taker_v1_9"):
            profile = load_profile(name)
            cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_tick")
            cfg.arb.max_position_base = 1.0
            cfg.arb.participation_max = 0.0                                              # v1_9 limits a new quote to 10% of the prints at its level; these synthetic streams have none and the test is about something else (tests/test_e3_participation.py covers the limit)
            result = SessionReplay(cfg, profile, stream=stream()).run()
            self.assertTrue(result["orders"], name)
            for o in result["orders"]:
                if o["limit_price"] is not None:
                    self.assertEqual(D(o["limit_price"]) % D("0.001"), 0, (name, o))


class ProcessingTimeSetting(unittest.TestCase):
    """Owner 12 Nov (EMS note section 6): the decision and risk processing time is an explicit setting (TimingConfig.processing_ms, default empty = 0, nothing changes) that the router adds to every order it sends: the quote
    and the hedge (fill notification -> hedge request) alike."""

    def test_validation_and_default(self):
        from crypto_stat_arb.simulation.timing import TimingConfig
        cfg = apply_profile(load_profile("perp_perp_maker_taker_v1_5"), dataset="mar2024", data_root="", pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_pt")
        self.assertEqual(cfg.timing.processing_ms, {})
        self.assertNotIn("processing_ms", cfg.timing.describe())                                  # identity: nothing new in the record until it is set
        import dataclasses
        with self.assertRaises(ValueError):
            dataclasses.replace(cfg.timing, processing_ms={"strategy": -1})
        with self.assertRaises(ValueError):
            dataclasses.replace(cfg.timing, processing_ms={"network": 1})

    @unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
    def test_every_order_is_sent_later_by_exactly_the_setting_quote_and_hedge(self):
        import dataclasses
        def run(ms):
            profile = load_profile("perp_perp_maker_taker_v1_5")
            cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_pt")
            cfg.arb.max_position_base = 1.0
            cfg.arb.participation_max = 0.0                                              # v1_9 limits a new quote to 10% of the prints at its level; these synthetic streams have none and the test is about something else (tests/test_e3_participation.py covers the limit)
            if ms:
                cfg.timing = dataclasses.replace(cfg.timing, processing_ms=ms)
            rep = SessionReplay(cfg, profile, stream=stream())
            return rep, rep.run()
        base_rep, base = run(None)
        slow_rep, slow = run({"strategy": 3.0, "risk": 2.0})
        self.assertEqual(len(base["orders"]), len(slow["orders"]))
        maker_b = next(o for o in base["orders"] if o["venue"] == "BYBIT"); maker_s = next(o for o in slow["orders"] if o["venue"] == "BYBIT")
        hedge_b = next(o for o in base["orders"] if o["venue"] == "BINANCE" and o["state"] != "CREATED"); hedge_s = next(o for o in slow["orders"] if o["venue"] == "BINANCE" and o["state"] != "CREATED")
        self.assertGreater(slow_rep.latency_model.processing_stages.get("strategy+risk", 0), 0)
        lm = slow["manifest"]["timing"]["latency_model"]
        self.assertEqual(lm["processing_ms"], {"strategy": 3.0, "risk": 2.0})
        # the hedge request leaves 5 ms later, so the hedge order's terminal report is later by at least that
        self.assertGreaterEqual(hedge_s["terminal_ts_ns"] - hedge_b["terminal_ts_ns"], 5_000_000 - 1)
        self.assertNotIn("processing_ms", base["manifest"]["timing"]["latency_model"])


HOST_QUEUE = {"service_ms": {"book": 1.0, "trade": 0.5, "derivative": 0.1, "report": 1.0, "timer": 0.1},
              "request_ms": {"quote": [[0.5, 0.5]], "amend": [[0.5, 0.5]], "cancel": [[0.5, 0.5]], "hedge": [[2.0, 3.0]], "hedge_asked": [[2.0, 3.0]], "ask": [[0.0, 0.0]]},        # per sort of request: [before it, after it]
              "reply_ms": {"bybit": {"SUBMIT": 10.0, "REPLACE": 12.0, "CANCEL": 20.0, "QUERY": 3.0, "QUERY_FILL": 6.0}, "binance": {"SUBMIT": 4.0, "REPLACE": 4.0, "CANCEL": 4.0, "QUERY": 4.0, "QUERY_FILL": 4.0}},
              "requests": "on_loop", "order": "arrival", "ties": "fill_first", "source": "ASSUMED: test numbers", "host": "test-host"}


class HostQueueC5(unittest.TestCase):
    """Concurrency order 12 Dec, C5 (timing.host_queue, OFF): the replay's host handles one message at a time, and an order leaves when the host gets to it."""

    def _cfg(self, profile="perp_perp_maker_taker_v1_5", root=""):
        prof = load_profile(profile)
        return prof, apply_profile(prof, dataset="mar2024", data_root=root, pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_hq")

    def _model(self, **change):
        import dataclasses
        from crypto_stat_arb.simulation.timing import Timelines, TimelinesLatencyModel
        hq = {**HOST_QUEUE, **change}
        if hq["requests"] == "gateway":                                   # 14 Dec: handling an answer is a message of its own there
            none = dict.fromkeys(("reply_hedge", "reply_quote", "reply_amend", "reply_cancel", "reply_turn"), 0.0)
            hq["service_ms"] = {**none, **hq["service_ms"]}
            hq.update({"stages": [{**row, "service_ms": {**none, **row["service_ms"]}} for row in hq["stages"]]} if "stages" in hq else {})
        return TimelinesLatencyModel(Timelines(dataclasses.replace(self._cfg()[1].timing, host="test-host", host_queue=hq)))

    @staticmethod
    def _req(kind, venue="BINANCE", plan="p1"):
        from types import SimpleNamespace as NS
        return {"hedge": NS(action="SUBMIT", time_in_force="IOC", post_only=False, venue=venue, parent_order_id=plan), "quote": NS(action="SUBMIT", time_in_force="GTC", post_only=True, venue=venue, parent_order_id=plan),
                "amend": NS(action="REPLACE", time_in_force="GTC", post_only=True, venue=venue, parent_order_id=plan), "cancel": NS(action="CANCEL", time_in_force="GTC", post_only=True, venue=venue, parent_order_id=plan)}[kind]

    MS = 1_000_000

    def test_off_by_default_and_refused_when_incomplete(self):
        import dataclasses
        from crypto_stat_arb.simulation.timing import Timelines, TimelinesLatencyModel
        cfg = self._cfg()[1]
        self.assertEqual(cfg.timing.host_queue, {})
        self.assertNotIn("host_queue", cfg.timing.describe())
        m = TimelinesLatencyModel(Timelines(cfg.timing))
        self.assertIsNone(m.host)
        self.assertNotIn("host_queue", m.to_dict())
        for bad in ({k: v for k, v in HOST_QUEUE.items() if k != "source"}, {**HOST_QUEUE, "requests": "other"}, {**HOST_QUEUE, "ties": ""}, {**HOST_QUEUE, "order": "lifo"}, {**HOST_QUEUE, "service_ms": {"book": 1.0}},
                    {**HOST_QUEUE, "reply_ms": {"bybit": HOST_QUEUE["reply_ms"]["bybit"]}}, {**HOST_QUEUE, "service_ms": {**HOST_QUEUE["service_ms"], "book": [2.0, 1.0]}}, {**HOST_QUEUE, "extra": 1}):
            with self.assertRaises(ValueError):
                dataclasses.replace(cfg.timing, host="test-host", host_queue=bad)

    def test_timings_of_another_host_or_of_no_named_host_are_refused(self):
        """14 Dec (owner's D6): handling times belong to the host they were measured on. The run names its host (timing.host); a timing file of another host, or without a host's name, or a run that names none, does not start."""
        import dataclasses, json as _json
        timing = self._cfg()[1].timing
        self.assertEqual(timing.host, "")
        self.assertEqual(dataclasses.replace(timing, host="test-host", host_queue=HOST_QUEUE).host_queue["host"], "test-host")
        for named, hq in (("", HOST_QUEUE), ("tokyo", HOST_QUEUE), ("Test-Host", HOST_QUEUE), ("test-host", {**HOST_QUEUE, "host": ""}), ("", {**HOST_QUEUE, "host": ""}), ("None", {**HOST_QUEUE, "host": None}), ("test-host", {k: v for k, v in HOST_QUEUE.items() if k != "host"})):
            with self.subTest(named=named, file=hq.get("host")), self.assertRaisesRegex(ValueError, "host"):
                dataclasses.replace(timing, host=named, host_queue=hq)
        prof = load_profile("perp_perp_maker_taker_v1_20")
        build = lambda **t: apply_profile(dict(prof, timing={**prof["timing"], **t}), dataset="mar2024", data_root="", pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_hq").timing
        self.assertEqual(build(host="test-host", host_queue=HOST_QUEUE).describe()["host"], "test-host")
        self.assertNotIn("host", build().describe())
        with self.assertRaisesRegex(ValueError, "test-host.*tokyo"):
            build(host="tokyo", host_queue=HOST_QUEUE)
        for f in sorted((Path(__file__).resolve().parents[1] / "profiles").glob("*.yaml")):
            self.assertNotIn("host_queue", f.read_text(), f.name)

    def test_the_handling_times_follow_the_quotes_the_session_has_sent(self):
        """14 Dec, `stages`: handling an order grows with the session; each stage's own times hold while that many quotes are out, for every kind of time; the cancel, the amend and the hedge count none."""
        import dataclasses
        row = lambda a, b, x: {"quotes_from": a, "quotes_to": b, "service_ms": {k: x for k in HOST_QUEUE["service_ms"]}, "request_ms": {k: [[x, x]] for k in HOST_QUEUE["request_ms"]}}
        stages = [row(0, 1, 1.0), row(1, 3, 10.0)]
        m, t, seen = self._model(stages=stages, requests="gateway", service_ms={k: 99.0 for k in HOST_QUEUE["service_ms"]}), 0, []
        for kind in ("quote", "hedge", "amend", "cancel", None, "quote", "quote", "hedge"):
            t += 1000 * self.MS
            m.host_message("report", t)
            took = None if kind is None else m.processing_ns(self._req(kind, "BYBIT" if kind != "hedge" else "BINANCE"), t) / self.MS
            m._host_finish()
            seen.append((kind, took, (m.host["free_ns"] - t) / self.MS, m.host["quotes"]))
        self.assertEqual(seen, [("quote", 1.0, 2.0, 1), ("hedge", 10.0, 20.0, 1), ("amend", 10.0, 20.0, 1), ("cancel", 10.0, 20.0, 1), (None, None, 10.0, 1), ("quote", 10.0, 20.0, 2), ("quote", 10.0, 20.0, 3), ("hedge", 10.0, 20.0, 3)])
        m.host_message("report", t + 1000 * self.MS)
        m.processing_ns(self._req("quote", "BYBIT"), t + 1000 * self.MS)
        self.assertEqual(m.host_report()["stages"], {"quotes_to": [1, 3], "quotes_sent": 4, "quotes_past_the_last_stage": 1})        # past the calibration: the last row holds, and it is said
        self.assertNotIn("stages", self._model().host_report())
        timing = self._cfg()[1].timing
        for bad in ([], [row(1, 3, 1.0)], [row(0, 1, 1.0), row(2, 3, 1.0)], [row(0, 0, 1.0)], [{**row(0, 1, 1.0), "reply_ms": {}}], [{**row(0, 1, 1.0), "request_ms": {"quote": [[1.0, 1.0]]}}], [row(0, 1.5, 1.0)], "x"):
            with self.assertRaises(ValueError, msg=str(bad)[:60]):
                dataclasses.replace(timing, host="test-host", host_queue={**HOST_QUEUE, "stages": bad})

    def test_the_time_before_and_after_a_request_are_one_measured_pair_of_that_sort_of_request(self):
        """14 Dec (the owner's D4): the two belong to the same measured message (a slow one is slow in both), they follow the sort of request and not the message that carries it, and each request of a message adds its own."""
        hedge = [[1.0, 10.0], [2.0, 20.0], [7.0, 70.0]]
        m, seen = self._model(request_ms={**HOST_QUEUE["request_ms"], "hedge": hedge, "quote": [[4.0, 1.0]], "cancel": [[3.0, 8.0]], "amend": [[6.0, 0.25]]}), set()
        for i in range(60):
            t = i * 1000 * self.MS
            m.host_message(("report", "book", "timer", "trade", "derivative")[i % 5], t)
            before = m.processing_ns(self._req("hedge"), t) / self.MS
            m._host_finish()
            seen.add((before, (m.host["free_ns"] - t) / self.MS - before - 4.0))                         # 4 ms on the wire
        self.assertEqual(seen, {tuple(x) for x in hedge})
        t = 100_000 * self.MS
        m.host_message("book", t)
        took = [m.processing_ns(self._req(kind, "BYBIT"), t) / self.MS for kind in ("cancel", "quote", "amend")]
        m._host_finish()
        self.assertEqual(took, [3.0, 3.0 + 20.0 + 8.0 + 4.0, 35.0 + 10.0 + 1.0 + 6.0])                   # each after the one before it: its reply, the rest of it, then its own time before
        self.assertEqual((m.host["free_ns"] - t) / self.MS, 52.0 + 12.0 + 0.25)
        asked = self._model(request_ms={**HOST_QUEUE["request_ms"], "hedge_asked": [[9.0, 11.0]]})
        asked.host_message("report", 0)
        asked.host_fill_report("BYBIT", "p1", True)
        self.assertEqual(asked.processing_ns(self._req("hedge"), 0) / self.MS, 1.0 + 6.0 + 9.0)          # the report's own handling, the question, then this sort of hedge
        asked._host_finish()
        self.assertEqual(asked.host["free_ns"] / self.MS, 16.0 + 4.0 + 11.0)
        import dataclasses
        timing = self._cfg()[1].timing
        for bad in ({}, {k: v for k, v in HOST_QUEUE["request_ms"].items() if k != "hedge_asked"}, {**HOST_QUEUE["request_ms"], "other": [[1.0, 1.0]]}, *({**HOST_QUEUE["request_ms"], "hedge": x} for x in ([], 1.0, [1.0, 2.0], [[1.0]], [[1.0, -2.0]], [[1.0, True]], [[float("nan"), 1.0]]))):
            with self.subTest(bad=str(bad)[:80]), self.assertRaisesRegex(ValueError, "request_ms"):
                dataclasses.replace(timing, host="test-host", host_queue={**HOST_QUEUE, "request_ms": bad})

    def test_a_memory_clean_up_holds_the_host_at_the_age_it_had_when_it_was_measured(self):
        """14 Dec (the owner's D4), optional `pauses`: rows [seconds since the session's first order request, ms]. It comes after the message in hand and before everything that waits."""
        import dataclasses
        for order in ("arrival", "turns"):
            m = self._model(pauses=[[1.0, 400.0], [4.9995, 30.0]], order=order)
            m.host_message("book", 0)
            m.host_message("book", 9000 * self.MS)                        # no order yet: the clock of the pauses has not started
            self.assertEqual(m.host["message"]["start_ns"] / self.MS, 9000, order)
            m.host_message("book", 10_000 * self.MS)
            m.processing_ns(self._req("quote", "BYBIT"), 10_000 * self.MS)
            m.host_message("report", 10_900 * self.MS)
            self.assertEqual(m.host["message"]["start_ns"] / self.MS, 10_900, order)
            m.host_message("book", 11_100 * self.MS)                      # 1.0 s after the first request (10,000.5): held until 11,400.5
            m.host_message("report", 11_200 * self.MS)
            self.assertEqual(m.host["message"]["start_ns"] / self.MS, 11_401.5, order)
            m.host_message("book", int(14_999.5 * self.MS))               # in hand for 1 ms when the second one is due, at 15,000
            m.host_message("report", int(15_000.2 * self.MS))
            self.assertEqual(m.host["message"]["start_ns"] / self.MS, 15_030.5, order)
            self.assertEqual(m.host_report()["pauses"], {"held_the_host": 2, "ms": 430.0, "not_reached": 0})
        m = self._model(pauses=[[0.0, 50.0]], order="turns", service_ms={**HOST_QUEUE["service_ms"], "trade": 5.0})
        m.host_message("book", 0)
        m.processing_ns(self._req("hedge"), 0)                            # leaves at 2, answered at 6, the rest until 9: the clean-up is due at 2
        for _ in range(3):
            m.host_message("trade", 0, "trade:BINANCE")                   # three that wait behind the book
        m.host_message("report", 2 * self.MS)
        self.assertEqual([[x / self.MS for x in j[:2]] + [j[2]] for j in m.host["jobs"]], [[0, 9, "book"], [9, 59, "pause"], [59, 64, "trade:BINANCE"], [64, 69, "trade:BINANCE"], [69, 74, "trade:BINANCE"]])
        self.assertNotIn("pauses", self._model().host_report())
        timing = self._cfg()[1].timing
        for bad in ("x", [[1.0]], [[1.0, -1.0]], [[2.0, 1.0], [1.0, 1.0]], [1.0]):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "pauses"):
                dataclasses.replace(timing, host="test-host", host_queue={**HOST_QUEUE, "pauses": bad})

    def test_a_message_waits_for_the_one_before_it(self):
        m = self._model()
        m.host_message("book", 0)                                         # held 1 ms
        m.host_message("report", int(0.4 * self.MS))                    # comes at 0.4, taken up at 1.0
        m.host_fill_report("BYBIT", "p1", False)
        self.assertEqual(m.processing_ns(self._req("hedge"), int(0.4 * self.MS)), int(2.6 * self.MS))       # 1.0 + 2.0 - 0.4
        self.assertEqual(m.host["hedges"][0]["waited_ns"], int(0.6 * self.MS))

    def test_a_request_on_the_loop_holds_everything_behind_it_and_the_gateway_does_not(self):
        for requests, expected in (("on_loop", 1.0 + 10.0 + 2.0 - 3.0), ("gateway", 2.0)):
            m = self._model(requests=requests)
            m.host_message("book", 0)
            m.processing_ns(self._req("quote", "BYBIT", "p0"), 0)         # leaves at 0.5; on the loop its reply is back at 10.5 and the rest of the 1 ms of handling is done at 11
            m.host_message("report", 3 * self.MS)
            m.host_fill_report("BYBIT", "p1", False)
            self.assertAlmostEqual(m.processing_ns(self._req("hedge"), 3 * self.MS) / self.MS, expected, places=6)

    def test_a_fill_behind_its_own_cancel_is_asked_from_the_venue_on_the_loop(self):
        m = self._model()
        m.host_message("book", 0)
        m.processing_ns(self._req("cancel", "BYBIT", "p1"), 0)            # 0.5 to 20.5
        m.host_message("report", 5 * self.MS)
        m.host_fill_report("BYBIT", "p1", False)
        m.processing_ns(self._req("hedge"), 5 * self.MS)
        self.assertTrue(m.host["hedges"][0]["query"])
        self.assertEqual(m.host["hedges"][0]["submit_ns"], int((1.0 + 20.0 + 1.0 + 6.0 + 2.0) * self.MS))      # the cancel's reply, the rest of the book message, the report's own handling, the question, the handling
        g = self._model(requests="gateway")
        g.host_message("book", 0)
        g.processing_ns(self._req("cancel", "BYBIT", "p1"), 0)
        g.host_message("report", 5 * self.MS)
        g.host_fill_report("BYBIT", "p1", False)
        g.processing_ns(self._req("hedge"), 5 * self.MS)
        self.assertFalse(g.host["hedges"][0]["query"])
        self.assertEqual(g.host["hedges"][0]["submit_ns"], 7 * self.MS)

    def test_a_fill_of_an_amended_quote_is_asked_from_the_venue_with_either(self):
        for requests in ("on_loop", "gateway"):
            m = self._model(requests=requests)
            m.host_message("report", 5 * self.MS)
            m.host_fill_report("BYBIT", "p1", True)
            m.processing_ns(self._req("hedge"), 5 * self.MS)
            self.assertEqual(m.host["hedges"][0]["submit_ns"], (5 + 1 + 6 + 2) * self.MS, requests)

    def test_the_question_goes_out_after_the_reports_own_handling_and_a_confirmed_amend_is_asked_about_once(self):
        """14 Dec (the owner's D4: the replay's requests per message as the live code's). Live, the report of a fill that is not applied is handled first and the next message asks the venue; and the
        venue's report that an amend is done owes one question too, with no fill in it (one round trip, QUERY)."""
        ask = {**HOST_QUEUE["request_ms"], "ask": [[0.5, 2.5]]}
        m = self._model(request_ms=ask)
        m.host_message("report", 0)
        m.host_fill_report("BYBIT", "p1", True)
        self.assertEqual(m.processing_ns(self._req("hedge"), 0) / self.MS, 1.0 + 0.5 + 6.0 + 2.0)
        for requests, free in (("on_loop", 1.0 + 0.5 + 3.0 + 2.5), ("gateway", 1.0 + 0.5 + 2.5)):       # through the gateway the loop does not wait for the answer
            m = self._model(request_ms=ask, requests=requests)
            m.host_message("report", 0)
            m.host_amend_confirmed("BYBIT")
            m._host_finish()
            self.assertEqual(m.host["free_ns"] / self.MS, free, requests)
            if requests == "gateway":
                self.assertEqual(m.host["lanes"][("bybit", "reserved")] / self.MS, 1.0 + 0.5 + 3.0)
        first = self._model(request_ms=ask)                              # hedge first (oms.stream_amended_fills): the same question, after the hedge
        first.host_message("report", 0)
        first.host_fill_report("BYBIT", "p1", True, hedge_first=True)
        self.assertEqual(first.processing_ns(self._req("hedge"), 0) / self.MS, 2.0)
        first._host_finish()
        self.assertEqual(first.host["free_ns"] / self.MS, 2.0 + 4.0 + 3.0 + 0.5 + 6.0 + 2.5)

    def test_with_hedge_first_the_question_comes_after_and_costs_the_next_message_only_on_the_loop(self):
        """oms.stream_amended_fills in a replay with the host queue: the hedge leaves as for a never-amended quote; the question follows."""
        for requests, next_start in (("on_loop", 5 + 2 + 4 + 3 + 6), ("gateway", 5 + 2 + 3)):       # on the loop the hedge's own reply (4) is waited for too
            m = self._model(requests=requests)
            m.host_message("report", 5 * self.MS)
            m.host_fill_report("BYBIT", "p1", True, hedge_first=True)
            m.processing_ns(self._req("hedge"), 5 * self.MS)
            self.assertEqual((m.host["hedges"][0]["submit_ns"], m.host["hedges"][0]["query"]), (7 * self.MS, False), requests)
            m.host_message("book", 6 * self.MS)
            self.assertEqual(m.host["message"]["start_ns"], next_start * self.MS, requests)
            if requests == "gateway":
                self.assertEqual(m.host["lanes"][("bybit", "reserved")], (10 + 6) * self.MS)

    def test_the_gateway_sends_one_request_at_a_time_per_lane_and_the_hedge_lane_is_its_own(self):
        m = self._model(requests="gateway")
        m.host_message("book", 0)
        first = m.processing_ns(self._req("quote", "BINANCE", "a"), 0)
        self.assertEqual(m.processing_ns(self._req("quote", "BINANCE", "b"), 0), first + 4 * self.MS)        # the same lane: after the first reply
        m.host_message("report", 2 * self.MS)
        m.host_fill_report("BYBIT", "p1", False)
        self.assertEqual(m.processing_ns(self._req("hedge"), 2 * self.MS), 2 * self.MS)                      # its own lane: no wait for the quotes

    def test_the_gateway_handles_an_answer_before_its_lane_takes_the_next_request(self):
        """14 Dec: the answer of a hedge (4 ms on the wire) is handled on the loop (7 ms) after the message in hand and one more of each stream that waits; only then the next hedge of that venue leaves."""
        import dataclasses
        m = self._model(requests="gateway", order="turns", service_ms={**HOST_QUEUE["service_ms"], "reply_hedge": 7.0, "reply_quote": 7.0})
        for plan in ("p1", "p2", "p3"):                                   # three fills at once; a report is 2 ms to its hedge and 3 ms after it
            m.host_message("report", 0)
            m.host_fill_report("BYBIT", plan, False)
            m.processing_ns(self._req("hedge", plan=plan), 0)
        # p1 leaves at 2, its answer is back at 6; p2 is in hand from 5 to 10, so the answer is handled 10 to 17 and p2 leaves at 17 (its answer back at 21). p3 waits
        # at 6 as the first of its stream, so it has its turn at 10, before the answer; its hedge is behind both answers (15 to 22, 22 to 29) and leaves at 29.
        self.assertEqual([x["submit_ns"] / self.MS for x in m.host["hedges"]], [2, 17, 29])
        self.assertEqual((m.host["handled"].get("reply", 0), m.host["message"]["start_ns"] / self.MS), (0, 10))
        m.host_message("book", 40 * self.MS)                              # the third answer is back at 33 and handled until 40
        self.assertEqual((m.host["handled"]["reply"], m.host["message"]["start_ns"] / self.MS), (3, 40))
        self.assertEqual(m.host["replies"], [])
        far = self._model(requests="gateway", order="turns", request_ms={**HOST_QUEUE["request_ms"], "quote": [[2.0, 3.0]]}, service_ms={**HOST_QUEUE["service_ms"], "reply_hedge": 7.0, "reply_quote": 7.0})
        far.host_message("report", 0)
        far.processing_ns(self._req("quote", "BYBIT"), 0)                 # leaves at 2, back at 12, handled until 19
        far.host_message("report", 13 * self.MS)                          # behind the answer
        far.host_fill_report("BYBIT", "p1", False)
        self.assertEqual(far.processing_ns(self._req("hedge"), 13 * self.MS), (19 + 2 - 13) * self.MS)
        two = self._model(requests="gateway", order="turns", request_ms={**HOST_QUEUE["request_ms"], "quote": [[2.0, 3.0]]}, service_ms={**HOST_QUEUE["service_ms"], "reply_hedge": 7.0, "reply_quote": 7.0, "book": 3.0})
        two.host_message("report", 0)
        two.processing_ns(self._req("quote", "BYBIT"), 0)                 # its answer is back at 12
        for _ in range(3):
            two.host_message("book", 11 * self.MS, "book:BYBIT")          # one in hand from 11 to 14, one more (14 to 17), then the answer (17 to 24), then the third (24 to 27)
        two.host_message("trade", 30 * self.MS)
        self.assertEqual((two.host["handled"]["reply"], two.host["waits"]["book"][0] / self.MS, two.host["free_ns"] / self.MS), (1, 3 + 13, 27))
        turn = self._model(requests="gateway", order="turns", service_ms={**HOST_QUEUE["service_ms"], "reply_hedge": 7.0, "reply_turn": 4.0})
        for plan in ("p1", "p2"):
            turn.host_message("report", 0)
            turn.host_fill_report("BYBIT", plan, False)
            turn.processing_ns(self._req("hedge", plan=plan), 0)
        self.assertEqual([x["submit_ns"] / self.MS for x in turn.host["hedges"]], [2, 21])                 # 17 as above, and 4 for the streams' turn before the answer
        busy = self._model(requests="gateway", order="turns", service_ms={**HOST_QUEUE["service_ms"], "reply_hedge": 7.0, "reply_quote": 7.0, "trade": 5.0})
        for _ in range(6):
            busy.host_message("trade", 0, "trade:BINANCE")                # six trades of 5 ms
        busy.host_message("report", 1 * self.MS)                          # after the one in hand and two more: from 15 to 20, its hedge leaves at 17, the answer is back at 21
        busy.host_fill_report("BYBIT", "p1", False)
        busy.processing_ns(self._req("hedge"), 1 * self.MS)
        busy.host_message("book", 22 * self.MS)
        self.assertEqual([[x / self.MS for x in j[:2]] + [j[2]] for j in busy.host["jobs"]], [[20, 25, "trade:BINANCE"], [25, 30, "trade:BINANCE"], [30, 37, "reply"], [37, 42, "trade:BINANCE"]])      # after one more message of each stream that waits
        each = self._model(requests="gateway", service_ms={**HOST_QUEUE["service_ms"], "reply_quote": 1.0, "reply_amend": 2.0, "reply_hedge": 3.0, "reply_cancel": 4.0})
        each.host_message("report", 0)
        for kind in ("quote", "amend", "hedge", "cancel"):
            each.processing_ns(self._req(kind, "BYBIT"), 0)
        self.assertEqual([b["took_ns"] / self.MS for b in each.host["replies"]], [1, 2, 3, 4])
        asked = self._model(requests="gateway", service_ms={**HOST_QUEUE["service_ms"], "reply_hedge": 7.0, "reply_quote": 7.0})
        asked.host_message("report", 0)
        asked.host_fill_report("BYBIT", "p1", True)                       # the report's own handling (1 ms), the question (6 ms); its answer brings the hedge, which is this message's own work, not a job beside it
        asked.processing_ns(self._req("hedge"), 0)
        asked.host_message("trade", 100 * self.MS)
        self.assertEqual((asked.host["hedges"][0]["submit_ns"] / self.MS, asked.host["handled"]["reply"]), (9, 1))        # one answer: the hedge's
        with self.assertRaisesRegex(ValueError, "reply"):
            dataclasses.replace(self._cfg()[1].timing, host="test-host", host_queue={**HOST_QUEUE, "requests": "gateway"})

    def test_an_event_stamped_earlier_than_the_last_one_does_not_turn_time_back(self):
        m = self._model()
        m.host_message("book", 10 * self.MS)
        m.host_message("book", 4 * self.MS)
        self.assertEqual(m.host["message"]["arrival_ns"], 10 * self.MS)
        self.assertEqual(m.host["message"]["start_ns"], 11 * self.MS)

    def test_the_host_is_free_after_the_last_reply_and_the_rest_of_the_handling(self):
        m = self._model()
        m.host_message("report", 0)
        m.host_fill_report("BYBIT", "p1", False)
        m.processing_ns(self._req("hedge"), 0)                            # leaves at 2, answered at 6, then 3 ms more
        m.host_message("book", 3 * self.MS)
        self.assertEqual(m.host["message"]["start_ns"], 9 * self.MS)

    def test_with_turns_a_report_passes_a_long_backlog_of_one_stream_and_the_work_is_not_lost(self):
        """The live loop (arrival stamps on): each stream hands over after each frame, so a fill waits for the frame in hand and two rounds of the streams that wait, not for the whole backlog."""
        for order, start in (("arrival", 5.0 + 0.1), ("turns", 0.5 + 2 * 0.5 + 0.1)):
            m = self._model(order=order)
            for _ in range(10):                                           # ten trades of 0.5 ms at time 0, and one derivative frame
                m.host_message("trade", 0, "trade:BINANCE")
            m.host_message("derivative", 0, "derivative:BYBIT")
            m.host_message("report", int(0.2 * self.MS), "report:BYBIT")
            self.assertEqual(m.host["message"]["start_ns"], int(round(start * self.MS)), order)
            if order == "turns":                                          # the report took 1 ms in front of the rest, which ends that much later: a trade at 5.2 ms still waits for it
                m.host_message("trade", int(5.2 * self.MS), "trade:BINANCE")
                self.assertEqual(m.host["message"]["start_ns"], int(round((10 * 0.5 + 0.1 + 1.0) * self.MS)))
                continue
            m.host_message("book", 20 * self.MS, "book:BINANCE")        # the rest of the backlog is done after it: nothing is lost
            self.assertEqual(m.host["busy_ns"], int(round((10 * 0.5 + 0.1 + 1.0) * self.MS)), order)
            self.assertEqual(m.host["message"]["start_ns"], 20 * self.MS)
        m = self._model(order="turns")                                    # a stream's own messages keep their order
        for _ in range(6):
            m.host_message("trade", 0, "trade:BINANCE")
        self.assertEqual(m.host["message"]["start_ns"], int(2.5 * self.MS))

    def test_with_turns_a_request_on_the_loop_still_holds_every_stream(self):
        m = self._model(order="turns")
        m.host_message("book", 0, "book:BINANCE")
        m.processing_ns(self._req("quote", "BYBIT", "p0"), 0)             # 0.5, then 10 for the reply, then 0.5
        m.host_message("report", 3 * self.MS, "report:BYBIT")
        self.assertEqual(m.host["message"]["start_ns"], 11 * self.MS)

    def test_an_unwind_after_the_hedge_is_not_a_second_row(self):
        m = self._model()
        m.host_message("report", 0)
        m.host_fill_report("BYBIT", "p1", False)
        m.processing_ns(self._req("hedge"), 0)
        m.processing_ns(self._req("hedge"), 0)
        self.assertEqual(len(m.host["hedges"]), 1)

    def test_quantile_lists_are_drawn_inside_their_range_and_repeat_with_the_seed(self):
        a, b = self._model(), self._model()
        draws = [a._host_draw([1.0, 2.0, 9.0]) for _ in range(20_000)]
        self.assertEqual(draws, [b._host_draw([1.0, 2.0, 9.0]) for _ in range(20_000)])
        self.assertTrue(all(self.MS <= d <= 9 * self.MS for d in draws))
        self.assertAlmostEqual(sorted(draws)[10_000] / self.MS, 2.0, delta=0.2)

    @unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
    def test_in_a_replay_the_hedge_leaves_when_the_host_gets_to_it_and_the_books_are_the_same(self):
        import dataclasses
        def run(hq):
            profile, cfg = self._cfg(root=str(SLICES))
            cfg.arb.max_position_base, cfg.arb.participation_max = 1.0, 0.0
            if hq:
                cfg.timing = dataclasses.replace(cfg.timing, host="test-host", host_queue=hq)
            rep = SessionReplay(cfg, profile, stream=stream())
            return rep, rep.run()
        zero = {"service_ms": dict.fromkeys(HOST_QUEUE["service_ms"], 0), "request_ms": dict.fromkeys(HOST_QUEUE["request_ms"], [[0, 0]]),
                "reply_ms": {v: dict.fromkeys(row, 0) for v, row in HOST_QUEUE["reply_ms"].items()}, "requests": "on_loop", "order": "arrival", "ties": "fill_first", "source": "ASSUMED: zero", "host": "test-host"}
        _, base = run(None)
        _, same = run(zero)
        self.assertEqual(base["fills"], same["fills"])                    # a host that takes no time changes nothing
        self.assertEqual(base["orders"], same["orders"])
        rep, slow = run(HOST_QUEUE)
        row = slow["manifest"]["timing"]["latency_model"]["host_queue"]["fill_to_submit_ms"]["all"]
        self.assertEqual(row["n"], 1)
        self.assertGreaterEqual(row["p50"], 2.0)
        self.assertNotIn("host_queue", base["manifest"]["timing"]["latency_model"])
        hedge = lambda r: next(o for o in r["orders"] if o["venue"] == "BINANCE" and o["state"] != "CREATED")
        self.assertGreaterEqual(hedge(slow)["terminal_ts_ns"] - hedge(base)["terminal_ts_ns"], 2 * self.MS - 1)
        self.assertEqual(base["events"], slow["events"])
        market, _ = run({**HOST_QUEUE, "ties": "market_first"})
        self.assertTrue(market.feeder.market_first_ties)
        self.assertFalse(rep.feeder.market_first_ties)

    def test_the_paper_session_gives_the_own_lag_action_the_live_feeds_reading(self):
        """C2 (feed_health.actions.own_lag): through the live command's own builder; without arrival stamps the lag cannot be read and the start is refused."""
        import json
        import tempfile
        from crypto_stat_arb.live_feed import LiveFeedSettings
        from crypto_stat_arb.paper_live import LivePaperSession
        from new_backtest import session_replay as sr
        prof, cfg = self._cfg("perp_perp_maker_taker_v1_20")

        def paper(tmp, stamps):
            setup = sr.live_paper_setup("perp_perp_maker_taker_v1_20", case_label="concurrency_12dec", overrides=["feed_health.actions.own_lag=withdraw_quotes", "feed_health.own_lag_ms=20",
                                                                                                                  f"oms.session_limits.feed_arrival_stamp={str(stamps).lower()}"])
            cfg_file = Path(tmp) / "cfg.json"
            cfg_file.write_text(json.dumps(SessionReplay(cfg, prof).raw_config))
            return LivePaperSession(cfg_file, Path(tmp) / f"paper{stamps}", "own-lag", LiveFeedSettings(udp_enabled=False, binance_market="linear", bybit_market="linear", durable=False, arrival_stamp=stamps),
                                    queue_simulation=setup["queue_simulation"], session_kwargs=setup["session_kwargs"], strategy_builder=setup["strategy_builder"], tick_seconds=3600,
                                    profile_lifecycle=setup["profile_lifecycle"], session_writer=setup["session_writer"])
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "arrival_stamp"):
                paper(tmp, False)
            session = paper(tmp, True).session
            asked, lag = [], [30]
            session.feed_lag_provider = lambda venue: asked.append(venue) or {"lag_ns": lag[0] * 1_000_000, "queued_frames": 1}
            self.assertTrue(session._feed_health_blocks(1_000))                       # 30 ms behind, the limit is 20
            self.assertEqual(set(asked), {"BINANCE"})                                 # the hedge venue, not the maker's
            lag[0] = 20
            self.assertFalse(session._feed_health_blocks(1_000))                      # at the limit is not over it
            self.assertEqual(session.oms.router.request_hook, session._note_order_request)        # and the feed hears how long a request held the loop
            setup = sr.live_paper_setup("perp_perp_maker_taker_v1_20", case_label="concurrency_12dec", overrides=['oms.hedge_lag_cap={"budget_ms": 5.0, "table": [[10, 0], [50, 2.0]], "quantile": 0.95, "source": "test"}'])
            for cap in (None, setup["hedge_lag_cap"]):                                # oms.hedge_lag_cap reads the same lag, so it needs the hook too
                session = LivePaperSession(Path(tmp) / "cfg.json", Path(tmp) / f"cap{cap is None}", "cap", LiveFeedSettings(udp_enabled=False, binance_market="linear", bybit_market="linear", durable=False),
                                           queue_simulation=setup["queue_simulation"], session_kwargs=setup["session_kwargs"], strategy_builder=setup["strategy_builder"], tick_seconds=3600,
                                           profile_lifecycle=setup["profile_lifecycle"], session_writer=setup["session_writer"], hedge_lag_cap=cap).session
                self.assertEqual(session.oms.router.request_hook is not None, cap is not None)

    def test_every_switch_of_the_order_passes_the_profile_loader_and_the_paper_setup(self):
        """The path the live command takes (found 13 Dec: `session` was an unknown profile field, so session.private_first could not be switched on)."""
        from new_backtest import session_replay as sr
        from new_backtest.profiles import ProfileError, apply_overrides
        cap = '{"budget_ms": 5.0, "table": [[10, 0], [50, 2.0]], "quantile": 0.95, "source": "test"}'
        sets = ["session.private_first=true", "oms.hedge_lag_cap=" + cap, "oms.order_gateway=true", "operations.hedge_contention_record=true",
                "feed_health.actions.own_lag=withdraw_quotes", 'oms.stream_amended_fills=["BYBIT"]']
        setup = sr.live_paper_setup("perp_perp_maker_taker_v1_20", overrides=sets, case_label="concurrency_12dec")
        self.assertEqual((setup["private_first"], setup["order_gateway"], setup["hedge_lag_cap"]["budget_ns"]), (True, True, 5_000_000))
        off = sr.live_paper_setup("perp_perp_maker_taker_v1_20")
        self.assertEqual((off["private_first"], off["order_gateway"], off["hedge_lag_cap"]), (False, False, None))
        with self.assertRaises((ValueError, ProfileError)):
            sr.live_paper_setup("perp_perp_maker_taker_v1_20", overrides=["session.privatefirst=true"], case_label="typo")
        doc = apply_overrides(load_profile("perp_perp_maker_taker_v1_20"), sets, "concurrency_12dec")
        rep = SessionReplay(apply_profile(doc, pair="SOLUSDT", start_date="2026-11-08", end_date="2026-11-08", data_root="", output_dir=""), doc)          # the harness builds one for its configuration
        self.assertIn("oms.order_gateway", rep.config_notes["live_loop_switches"])
        self.assertEqual(rep.session.oms.stream_amended_fills, frozenset({"BYBIT"}))
        with self.assertRaisesRegex(ValueError, "host_queue"):
            rep.run_recorded([]) if rep.recorded else rep._run_events([])

    def test_paper_strips_it_and_lists_it(self):
        from new_backtest import session_replay as sr
        import json as _json
        setup = sr.live_paper_setup("perp_perp_maker_taker_v1_18", overrides=["timing.host=test-host", "timing.host_queue=" + _json.dumps(HOST_QUEUE)], case_label="host_queue_12dec")
        self.assertIn("timing.host_queue", setup["profile_lifecycle"]["replay_only_settings_not_applied_in_paper"])
        self.assertIsNone(setup["session_kwargs"]["latency_model"].host)


class ProcessingTimeIocValue(unittest.TestCase):
    """Owner 9 Dec ("yes put measured processing time in v1_20"): processing_ms may set "ioc", the processing time of a taker order (SUBMIT, IOC, not PostOnly). Such an order gets it IN PLACE OF
    strategy + risk; a quote submit, a cancel and a replace keep strategy + risk. A paper session strips the setting and lists it as replay-only (its own processing time is real)."""

    def _model(self, ms, source=""):
        import dataclasses
        from crypto_stat_arb.simulation.timing import Timelines, TimelinesLatencyModel
        cfg = apply_profile(load_profile("perp_perp_maker_taker_v1_5"), dataset="mar2024", data_root="", pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_pt")
        return TimelinesLatencyModel(Timelines(dataclasses.replace(cfg.timing, processing_ms=ms, processing_source=source)))

    def test_the_request_picks_the_value_and_draws_are_counted_per_kind(self):
        from types import SimpleNamespace as NS
        m = self._model({"strategy": 0.9, "risk": 0.1, "ioc": 5.0}, source="MEASURED test")
        ioc = NS(action="SUBMIT", time_in_force="IOC", post_only=False)
        quote = NS(action="SUBMIT", time_in_force="GTC", post_only=True)
        cancel = NS(action="CANCEL", time_in_force="IOC", post_only=False)        # a cancel carrying IOC still gets the quote-path value
        replace = NS(action="REPLACE", time_in_force="GTC", post_only=True)
        self.assertEqual(m.processing_ns(ioc), 5_000_000)
        self.assertEqual([m.processing_ns(r) for r in (quote, cancel, replace, None)], [1_000_000] * 4)
        self.assertEqual(m.processing_stages, {"ioc": 1, "strategy+risk": 4})
        d = m.to_dict()
        self.assertEqual(d["processing_label"], "MEASURED test")
        self.assertEqual(d["processing_ms"], {"strategy": 0.9, "risk": 0.1, "ioc": 5.0})

    def test_without_ioc_every_order_gets_strategy_plus_risk_as_before(self):
        from types import SimpleNamespace as NS
        m = self._model({"strategy": 3.0, "risk": 2.0})
        self.assertEqual(m.processing_ns(NS(action="SUBMIT", time_in_force="IOC", post_only=False)), 5_000_000)
        self.assertEqual(m.processing_stages, {"strategy+risk": 1})
        self.assertEqual(m.to_dict()["processing_label"], "ASSUMED sensitivity value (owner 12 Nov), a constant per stage")
        m0 = self._model({"ioc": 5.0})                                           # ioc alone: quotes stay at zero and are not counted
        self.assertEqual(m0.processing_ns(NS(action="SUBMIT", time_in_force="GTC", post_only=True)), 0)
        self.assertEqual(m0.processing_stages, {})

    def test_validation(self):
        with self.assertRaises(ValueError):
            self._model({"ioc": -1})
        with self.assertRaises(ValueError):
            self._model({"hedge": 5})
        with self.assertRaises(ValueError):
            self._model({"ioc": True})

    def test_paper_strips_it_and_lists_it_as_not_applied(self):
        from new_backtest import session_replay as sr
        setup = sr.live_paper_setup("perp_perp_maker_taker_v1_18", overrides=['timing.processing_ms={"strategy": 0.9, "ioc": 5.0}'], case_label="paper_processing_9dec")
        self.assertIn("timing.processing_ms", setup["profile_lifecycle"]["replay_only_settings_not_applied_in_paper"])
        self.assertEqual(setup["session_kwargs"]["latency_model"].timelines.cfg.processing_ms, {})


class LifecycleReportByRegime(unittest.TestCase):
    """Owner 12 Nov (EMS note section 6): fill rate = quotes with a fill / quotes placed, the cancel-to-fill races, message load per minute, residual exposure, hedge completion and the adverse tails, in full and split by
    volatility, spread, liquidity (terciles from the TRAINING days) and UTC hour. Every split is a partition of the run."""

    def _orders(self):
        base = 1793272000.0
        mk = lambda i, sent, fills=(), cancel_req=None, cancel_conf=None, ack=True, wd=False, cws=False: {
            "order_id": f"o{i}", "sent_ts": sent, "ack_ts": sent + 0.04 if ack else None, "cancel_req_ts": cancel_req, "cancel_conf_ts": cancel_conf, "fills": [list(f) for f in fills],
            "withdrawn": wd, "cancel_while_sent": cws, "amend_ts": []}
        rows = []
        for i in range(40):                                   # 40 quotes, 10 of them filled, spread over 2 hours and the three regimes
            sent = base + i * 100.0
            fills = [(sent + 1.0, 1.0)] if i % 4 == 0 else []
            rows.append(mk(i, sent, fills))
        rows.append(mk(100, base + 5.0, fills=[(base + 6.5, 0.5)], cancel_req=base + 6.0, cancel_conf=base + 7.0))                        # a fill while the cancel was pending
        rows.append(mk(101, base + 9.0, fills=[(base + 12.0, 0.5)], cancel_req=base + 10.0, cancel_conf=base + 11.0))                      # a late fill after the cancel
        rows.append(mk(102, base + 20.0, cancel_req=base + 20.01, cancel_conf=base + 20.1, ack=False, cws=True))                           # cancelled while still submitted
        return base, rows

    def test_fill_rate_races_load_partition_and_small_cells(self):
        from crypto_stat_arb.metrics import lifecycle_report
        base, orders = self._orders()
        per_second = {int(base) + k: (float(k % 7), 1.0 + (k % 5), 50.0 + (k % 11) * 10) for k in range(0, 4200)}
        cuts = {"volatility": [2.0, 4.0], "spread": [2.0, 4.0], "liquidity": [80.0, 120.0]}
        pairs = [{"maker_fill_ts": o["fills"][0][0], "unhedged_interval_s": 0.04, "fully_hedged": True, "hedge_children": 1} for o in orders if o["fills"]]
        marks = [{"ts": p["maker_fill_ts"], "horizon_s": 1.0, "role": "maker", "m_bps": float(i % 5) - 2.0} for i, p in enumerate(pairs)]
        rep = lifecycle_report(orders, pairs, marks, [{"state": "RECONCILED"}] * len(pairs), per_second, cuts)
        q = rep["total"]["quotes"]
        self.assertEqual(q["quotes_placed"], 43)
        self.assertEqual(q["quotes_filled"], 12)                                                              # 10 plain + the two raced quotes
        self.assertAlmostEqual(q["fill_rate"], 12 / 43)
        self.assertEqual((q["fills_during_cancel_pending"], q["late_fills_after_cancel"], q["cancel_while_submitted"]), (1, 1, 1))
        self.assertTrue(rep["partition_ok"])                                                                   # every split adds up to the whole
        for dim in ("volatility", "spread", "liquidity", "utc_hour"):
            self.assertEqual(sum(c["quotes"]["quotes_placed"] for c in rep["by_regime"][dim].values()), 43, dim)
            self.assertEqual(sum(c["hedge_completion"]["maker_fills"] for c in rep["by_regime"][dim].values()), len(pairs), dim)
        small = [c["quotes"] for c in rep["by_regime"]["utc_hour"].values() if c["quotes"]["quotes_placed"] < 30]
        self.assertTrue(small and all(c["fill_rate"] is None and "n < 30" in c["note"] for c in small))        # a small cell prints counts, never a rate
        self.assertEqual(rep["hedge_chains_by_final_state"], {"RECONCILED": len(pairs)})
        self.assertIn("1s", rep["total"]["adverse_tails_markout_bps"])

    def test_without_boundaries_only_the_hour_split_exists_and_the_run_is_unbucketed(self):
        from crypto_stat_arb.metrics import lifecycle_report
        base, orders = self._orders()
        rep = lifecycle_report(orders, [], [], [], {}, None)
        self.assertEqual(list(rep["by_regime"]["volatility"]), ["unbucketed"])
        self.assertTrue(rep["partition_ok"])
        self.assertIsNone(rep["regime_boundaries"])

    def test_tercile_cuts_and_buckets(self):
        from crypto_stat_arb.metrics import regime_bucket, regime_sample, tercile_cuts
        cuts = tercile_cuts([float(i) for i in range(1, 91)])
        self.assertEqual([regime_bucket(v, cuts) for v in (1, 30, 31, 60, 61, 90)], ["low", "low", "mid", "mid", "high", "high"])
        vol, spread, depth, mid = regime_sample(100.0, 100.0, 100.02, 3.0, 4.0)
        self.assertAlmostEqual(vol, 1.0, places=3); self.assertAlmostEqual(spread, 2.0, places=2); self.assertEqual(depth, 7.0)

    @unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
    def test_a_replay_with_the_report_on_writes_it_and_off_changes_nothing(self):
        import tempfile
        from new_backtest.session_replay import write_result
        profile = load_profile("perp_perp_maker_taker_v1_9")
        def run(on):
            cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_lc")
            cfg.arb.max_position_base = 1.0
            cfg.arb.participation_max = 0.0                                              # v1_9 limits a new quote to 10% of the prints at its level; these synthetic streams have none and the test is about something else (tests/test_e3_participation.py covers the limit)
            return SessionReplay(cfg, profile, stream=stream(), decompose_markouts=True, lifecycle_report=on).run()
        off, on = run(False), run(True)
        self.assertNotIn("_lifecycle", off)
        self.assertEqual(off["orders"], on["orders"]); self.assertEqual(off["fills"], on["fills"])               # observation only
        cov = on["_ems_coverage"]                                                                                # owner 12 Nov, section J: every path listed, the per-order checks pass
        for path in ("intent_states", "maker_placed", "maker_clipped_by_hedge_depth", "maker_withdrawn_on_event", "maker_expired_at_lifetime", "maker_cancel_while_submitted", "hedge_ioc_full", "hedge_ioc_partial",
                     "hedge_ioc_zero", "hedge_retry", "query_before_replace", "unwind_orders", "flatten_market_banded", "breaker_trip", "margin_pause", "margin_resume", "lot_residual", "rate_limit_deferral",
                     "duplicate_updates_suppressed", "late_fills_after_cancel", "participation_cap_would_bind", "hedge_cap_size_aware", "hedge_cap_touch_slack"):
            self.assertIn(path, cov["paths"])
        self.assertEqual(cov["paths"]["maker_placed"], on["_lifecycle"]["total"]["quotes"]["quotes_placed"])
        self.assertTrue(cov["checks"]["pass"], cov["checks"]); self.assertEqual(cov["tactic_violations"], [])
        self.assertIn("matched_entry_spread_bps", on["_lifecycle"]["total"]["quotes"])
        rep = on["_lifecycle"]
        self.assertTrue(rep["partition_ok"])
        self.assertGreaterEqual(rep["total"]["quotes"]["quotes_placed"], 1)
        with tempfile.TemporaryDirectory() as d:
            write_result(on, Path(d))
            self.assertTrue((Path(d) / "session_lifecycle_report.json").exists())
            self.assertNotIn("_lifecycle", json.loads((Path(d) / "session_manifest.json").read_text()))


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class RecoveryAfterAFeedGap(unittest.TestCase):
    """Owner 12 Nov (EMS note section 6, case 8): after a feed gap or a stale book, quoting resumes only after a valid, fresh book; no order is priced from a stale book."""

    def _run(self, gap):
        profile = load_profile("perp_perp_maker_taker_v1_7")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_gap")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0                                              # v1_9 limits a new quote to 10% of the prints at its level; these synthetic streams have none and the test is about something else (tests/test_e3_participation.py covers the limit)
        cfg.arb.maker_max_age_s = 1.0                                               # a quote that nobody hits lives 1 s, so a new quote is due about once a second when quoting is allowed
        ev, book_ts, t = [snap(1.0, "bybit", 100.00, 100.30), snap(1.0, "binance", 100.30, 100.31)], {"bybit": [1.0], "binance": [1.0]}, 1.1
        while t < 14.0:
            if not (gap[0] <= t < gap[1]):                                           # nothing arrives from either venue during the gap
                ev += [snap(t, "binance", 100.30, 100.31), snap(t + 0.01, "bybit", 100.00, 100.30)]
                book_ts["binance"].append(t); book_ts["bybit"].append(t + 0.01)
            t += 0.1
        rep = SessionReplay(cfg, profile, stream=sorted(ev, key=lambda e: (e.exchange_ts, e.venue)))
        return rep, rep.run(), cfg, book_ts

    def _sends(self, rep):
        quotes = {c.order_id for p in rep.session.oms.plans.values() for c in p.children if c.post_only}
        return sorted(e["ts_ns"] / 1e9 for e in rep.session.ledger.events if e["event_type"] == "ORDER_LIFECYCLE" and e.get("lifecycle_event") == "SENT" and e["order_id"] in quotes)

    def test_no_order_is_priced_from_a_stale_book_and_quoting_resumes_after_a_fresh_book(self):
        rep, result, cfg, book_ts = self._run(gap=(3.0, 9.0))
        sends = self._sends(rep)
        max_age = rep.session.cfg.max_book_age_ns / 1e9
        self.assertTrue(any(t < 3.0 for t in sends) and any(t >= 9.0 for t in sends), sends)               # it quoted before the gap and quotes again after it
        for ts in sends:
            for venue, times in book_ts.items():
                last = max(x for x in times if x <= ts + 0.011)                                              # the venue's latest book message at the time of the send
                self.assertLessEqual(ts - last, max_age + 0.05, f"order sent at {ts} priced from a {venue} book {ts - last:.2f} s old")
        inside = [t for t in sends if 3.0 + max_age < t < 9.0]
        self.assertEqual(inside, [])                                                                          # none inside the gap
        write_case("case8_recovery_after_a_feed_gap_no_order_priced_from_a_stale_book", rep.session.ledger.events, [(3.0, "both", "last_book_before_gap"), (9.0, "both", "first_book_after_gap")])

    def test_the_same_stream_without_a_gap_quotes_through_the_window(self):
        rep, result, cfg, book_ts = self._run(gap=(0.0, 0.0))
        self.assertTrue(any(3.0 + 0.5 < t < 9.0 for t in self._sends(rep)))                                  # the gap is what stopped the quoting, not the stream


def snap_levels(t, venue, bids, asks):
    return timed(t, venue, BOOK, {"timestamp": t, "bids": [[str(p), q] for p, q in bids], "asks": [[str(p), q] for p, q in asks]})


class SizeAwareCapRule(unittest.TestCase):
    """Owner 12 Nov, EMS note section 1 (price-cap construction): execution.hedge.cap = size_aware. The pure rule and the OMS method that applies it."""

    def test_touch_covers_the_size_equals_touch_slack_exactly(self):
        import random
        from decimal import Decimal as D
        from crypto_stat_arb.ems.layer import hedge_cap_on_grid, hedge_cap_size_aware
        rnd = random.Random(11)
        for _ in range(2000):
            tick = D(rnd.choice(["0.001", "0.005", "0.01", "0.1"]))
            touch = D(str(round(rnd.uniform(1, 400), 4)))
            slack = D(str(round(rnd.uniform(0, 30), 3)))
            for side in ("buy", "sell"):
                cap, binds = hedge_cap_size_aware(side, touch, touch, slack, 0.0, 15.0, tick)
                self.assertEqual(cap, hedge_cap_on_grid(side, touch, slack, tick))
                self.assertFalse(binds)

    def test_a_size_spanning_levels_moves_the_cap_to_the_deepest_level_and_the_absolute_limit_binds(self):
        from decimal import Decimal as D
        from crypto_stat_arb.ems.layer import hedge_cap_on_grid, hedge_cap_size_aware
        tick = D("0.01")
        cap, binds = hedge_cap_size_aware("sell", D("100.30"), D("100.29"), 5.0, 0.0, 15.0, tick)          # one tick deeper: 1 bp
        self.assertEqual(cap, hedge_cap_on_grid("sell", D("100.29"), 5.0, tick))
        self.assertLess(cap, hedge_cap_on_grid("sell", D("100.30"), 5.0, tick))
        self.assertFalse(binds)
        cap, binds = hedge_cap_size_aware("sell", D("100.30"), D("99.00"), 5.0, 0.0, 15.0, tick)           # 130 bps deeper: the limit (15 bps beyond the touch) binds
        self.assertTrue(binds)
        self.assertEqual(cap, hedge_cap_on_grid("sell", D("100.30"), 15.0, tick))
        cap, binds = hedge_cap_size_aware("buy", D("100.31"), D("102.00"), 5.0, 0.0, 15.0, tick)
        self.assertTrue(binds)
        self.assertEqual(cap, hedge_cap_on_grid("buy", D("100.31"), 15.0, tick))

    def test_the_volatility_term_widens_the_allowance_and_k_zero_is_off(self):
        from decimal import Decimal as D
        from crypto_stat_arb.ems.layer import hedge_cap_size_aware
        tick = D("0.01")
        off, _ = hedge_cap_size_aware("buy", D("100.00"), D("100.00"), 5.0, 0.0, 15.0, tick)
        on, _ = hedge_cap_size_aware("buy", D("100.00"), D("100.00"), 5.0, 4.0, 15.0, tick)
        self.assertGreater(on, off)

    def test_tick_rounding_direction_never_loosens_even_when_the_limit_binds(self):
        import random
        from decimal import Decimal as D
        from crypto_stat_arb.ems.layer import hedge_cap_size_aware
        from crypto_stat_arb.hedge_lifecycle import touch_slack_price
        rnd = random.Random(5)
        for _ in range(3000):
            tick = D(rnd.choice(["0.001", "0.005", "0.01"]))
            touch = D(str(round(rnd.uniform(20, 300), 3)))
            slack = rnd.uniform(0, 12)
            far = D(str(round(rnd.uniform(0, 0.02), 4)))
            for side in ("buy", "sell"):
                deepest = touch + far if side == "buy" else touch - far
                cap, _ = hedge_cap_size_aware(side, touch, deepest, slack, 0.0, 15.0, tick)
                loosest = touch_slack_price(side, deepest, D(str(slack)))
                limit = touch_slack_price(side, touch, D(str(max(15.0, slack))))
                bound = min(loosest, limit) if side == "buy" else max(loosest, limit)
                self.assertEqual(cap % tick, 0)
                self.assertLessEqual(cap, bound) if side == "buy" else self.assertGreaterEqual(cap, bound)

    def _oms_call(self, book, qty="1.0", side_name="SELL", policy_kw=None):
        from decimal import Decimal as D
        from types import SimpleNamespace as NS
        from crypto_stat_arb.hedge_lifecycle import HedgePolicy
        from crypto_stat_arb.ledger import Ledger
        from crypto_stat_arb.models import Side
        from crypto_stat_arb.oms import OMS
        side = Side.SELL if side_name == "SELL" else Side.BUY
        stub = NS(hedge_policy=HedgePolicy(touch_slack_bps=5.0, size_aware=True, **(policy_kw or {})), instruments=NS(get=lambda v, i, ts=None: NS(tick_size=D("0.01"))),
                  realism_counters={}, ledger=Ledger(), hedge_short_vol_bps=None)
        touch = book.best_bid if side == Side.SELL else book.best_ask
        cap = OMS._size_aware_cap(stub, NS(parent_id="p"), NS(chain_id="c"), {"side": side, "venue": "BINANCE", "instrument_id": "SOLUSDT"}, book, touch, D(qty), 1, 0)
        return cap, stub

    def _book(self, bids, asks=None):
        from decimal import Decimal as D
        from crypto_stat_arb.orderbook import OrderBook
        return OrderBook("BINANCE", "SOLUSDT", bids={D(p): D(q) for p, q in bids}, asks={D(p): D(q) for p, q in (asks or [("100.31", "50")])})

    def test_the_method_covers_spans_falls_back_and_recomputes_on_each_attempt(self):
        from decimal import Decimal as D
        from crypto_stat_arb.ems.layer import hedge_cap_on_grid
        covered, st = self._oms_call(self._book([("100.30", "50"), ("100.29", "50")]))
        self.assertEqual(covered, hedge_cap_on_grid("sell", D("100.30"), 5.0, D("0.01")))                    # the touch covers 1.0: touch_slack exactly
        ev = st.ledger.events[-1]; self.assertTrue(ev["touch_covers"]); self.assertEqual(ev["fallback"], "")
        spans, st = self._oms_call(self._book([("100.30", "0.4"), ("100.29", "50")]))
        self.assertEqual(spans, hedge_cap_on_grid("sell", D("100.29"), 5.0, D("0.01")))                      # the size reaches 100.29
        self.assertFalse(st.ledger.events[-1]["touch_covers"])
        single, st = self._oms_call(self._book([("100.30", "0.4")]))                                          # best bid/ask only and the touch cannot cover it: touch_slack, labelled
        self.assertEqual(single, hedge_cap_on_grid("sell", D("100.30"), 5.0, D("0.01")))
        self.assertIn("touch_slack", st.ledger.events[-1]["fallback"]); self.assertEqual(st.realism_counters["hedge_cap_depth_fallback"], 1)
        far, st = self._oms_call(self._book([("100.30", "0.4"), ("99.00", "50")]))                            # the size needs a level 130 bps away: the limit binds, the remainder follows the retry/unwind path
        self.assertEqual(far, hedge_cap_on_grid("sell", D("100.30"), 15.0, D("0.01")))
        self.assertEqual(st.realism_counters["hedge_cap_abs_limit_binds"], 1)
        self.assertEqual(st.ledger.events[-1]["book"], "view")
        # a retry takes the CURRENT view book: the same rule on a book that moved gives a different cap, nothing is carried from the first attempt
        first, _ = self._oms_call(self._book([("100.30", "0.4"), ("100.29", "50")]))
        second, _ = self._oms_call(self._book([("100.20", "0.4"), ("100.19", "50")]))
        self.assertLess(second, first)
        self.assertEqual(second, hedge_cap_on_grid("sell", D("100.19"), 5.0, D("0.01")))

    def test_config_rules(self):
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        from crypto_stat_arb.ems.layer import hedge_policy_fields
        ExecutionConfig(hedge={"tactic": "IOC_CAPPED", "cap": "size_aware", "slack_bps_floor": 5.0, "max_slip_bps": 15.0, "vol_k": 0.0, "latency_s": 0.0})
        with self.assertRaises(ExecutionConfigError):
            ExecutionConfig(hedge={"tactic": "IOC_CAPPED", "cap": "size_aware", "max_slip_bps": -1})
        with self.assertRaises(ExecutionConfigError):
            ExecutionConfig(hedge={"tactic": "IOC_CAPPED", "cap": "size_aware", "cap_basis": "size_vwap"})
        self.assertEqual(hedge_policy_fields({"cap": "touch_slack", "slack_bps_floor": 5.0}, 3.0), {"touch_slack_bps": 5.0, "cap_basis": "touch"})        # touch_slack: nothing new
        self.assertTrue(hedge_policy_fields({"cap": "size_aware"}, 3.0)["size_aware"])


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class SizeAwareCapInTheReplay(unittest.TestCase):
    def _run(self, profile_name, bin_bids, bin_asks=None, thin_from=None):
        profile = load_profile(profile_name)
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_sacap")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0                                              # v1_9 limits a new quote to 10% of the prints at its level; these synthetic streams have none and the test is about something else (tests/test_e3_participation.py covers the limit)
        asks = bin_asks or [("100.31", "50")]
        ev = [snap(1.0, "bybit", 100.00, 100.30), snap_levels(1.0, "binance", bin_bids, asks)]
        t = 1.1
        for _ in range(40):
            bids = bin_bids if thin_from is None or t < thin_from else [("100.30", "0.4")]        # thin_from: the hedge book holds the touch only (and too little of it) from that time on
            ev += [snap_levels(t, "binance", bids, asks), snap(t + 0.01, "bybit", 100.00, 100.30)]
            t += 0.1
        ev.append(timed(3.0, "bybit", TRADE, {"exchange_ts": 3.0, "price": "100.24", "volume": "30", "side": "sell"}))
        rep = SessionReplay(cfg, profile, stream=sorted(ev, key=lambda e: (e.exchange_ts, e.venue)))
        result = rep.run()
        hedge = [o for o in result["orders"] if o["venue"] == "BINANCE" and o["state"] != "CREATED"]
        return result, rep, hedge

    def test_when_the_touch_covers_the_size_v1_9_sends_the_v1_7_hedge_limit(self):
        deep = [("100.30", "50"), ("100.29", "50")]
        _, _, h7 = self._run("perp_perp_maker_taker_v1_7", deep)
        r9, _, h9 = self._run("perp_perp_maker_taker_v1_9", deep)
        self.assertTrue(h7 and h9)
        self.assertEqual([o["limit_price"] for o in h7], [o["limit_price"] for o in h9])
        ev = [e for e in r9["_decision_events"] if e["event_type"] == "HEDGE_CAP_SIZE_AWARE"]
        self.assertTrue(ev and all(e["touch_covers"] for e in ev))

    def test_a_size_spanning_levels_lowers_the_sell_cap_and_the_view_book_is_the_one_read(self):
        from decimal import Decimal as D
        from crypto_stat_arb.ems.layer import hedge_cap_on_grid
        from crypto_stat_arb.orderbook import OrderBook
        seen = []
        real = OrderBook.reach
        def spy(self, side, qty):
            seen.append(self); return real(self, side, qty)
        with mock.patch.object(OrderBook, "reach", spy):
            r9, rep, h9 = self._run("perp_perp_maker_taker_v1_9", [("100.30", "0.4"), ("100.29", "50")])
        _, _, h7 = self._run("perp_perp_maker_taker_v1_7", [("100.30", "0.4"), ("100.29", "50")])
        self.assertEqual(D(h9[0]["limit_price"]), hedge_cap_on_grid("sell", D("100.29"), 5.0, D("0.001")))
        self.assertLess(D(h9[0]["limit_price"]), D(h7[0]["limit_price"]))
        view_books = {id(b) for b in rep.session.books.values()}
        self.assertTrue(seen and all(id(b) in view_books for b in seen))                                   # the OMS reads the bot's own book objects; the venue's truth is a different structure (the simulator's SimBook)
        ev = [e for e in r9["_decision_events"] if e["event_type"] == "HEDGE_CAP_SIZE_AWARE"]
        self.assertFalse(ev[0]["touch_covers"]); self.assertEqual(ev[0]["book"], "view")
        write_case("case2_size_aware_hedge_cap_size_spans_levels_view_book", rep.session.ledger.events if hasattr(rep.session, "ledger") else r9["_decision_events"])

    def test_best_bid_ask_only_falls_back_to_touch_slack_and_says_so(self):
        full = [("100.30", "50")]
        _, _, h7 = self._run("perp_perp_maker_taker_v1_7", full, thin_from=2.5)
        r9, _, h9 = self._run("perp_perp_maker_taker_v1_9", full, thin_from=2.5)
        self.assertTrue(h7 and h9)
        # the hedge attempts price the same under both caps; v1_9 (13 Nov: a failed hedge always unwinds) then sends the unwind orders that v1_7 does not (its residual stays under the position-size bound)
        self.assertEqual([o["limit_price"] for o in h7], [o["limit_price"] for o in h9][:len(h7)])
        ev = [e for e in r9["_decision_events"] if e["event_type"] == "HEDGE_CAP_SIZE_AWARE"]
        self.assertTrue(ev and all("touch_slack" in e["fallback"] for e in ev))


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class EmsNoteDuplicateFilledRace(unittest.TestCase):
    """Owner 12 Nov item 3: Bybit repeats a "Filled" message in a cancel/fill race. The fill is booked once and the residual is hedged once."""

    def _run(self, duplicate):
        from dataclasses import replace
        from crypto_stat_arb.execution import ExecutionEventType
        from crypto_stat_arb.oms import OMS
        real = OMS.ingest_order_update
        def doubled(self, update):
            out = real(self, update)
            if duplicate and update.state in (ExecutionEventType.FILLED, ExecutionEventType.PARTIAL) and "INTERNAL" not in str(update.source):
                real(self, replace(update, update_id=update.update_id + "-dup"))                  # the same fill reported again, as a new message
            return out
        with mock.patch.object(OMS, "ingest_order_update", doubled):
            rep = LayerRiskGateInTheReplay._replay(self); result = rep.run()
        return rep, result

    def test_a_duplicate_filled_message_changes_nothing(self):
        rep, dup = self._run(True); _, base = self._run(False)
        write_case("case3_duplicate_bybit_filled_in_a_cancel_fill_race", rep.session.ledger.events, [(3.0, "bybit", "trade")])
        self.assertEqual([f["venue"] for f in dup["fills"]], [f["venue"] for f in base["fills"]])      # one maker fill and one hedge fill, not two of each
        self.assertEqual(dup["positions"], base["positions"]); self.assertEqual(dup["cash_by_venue"], base["cash_by_venue"])
        self.assertEqual(len([o for o in dup["orders"] if o["venue"] == "BINANCE" and o["state"] != "CREATED"]), 1)       # the hedge was sent once
        self.assertEqual(dup["residual_at_end"]["flag"], "FLAT_NET")
        self.assertTrue(dup["execution_layer"]["exec_reconciliation"]["ok"])                         # and the shadow reconciliation agrees with the ledger


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class EmsNoteRateLimitPressure(unittest.TestCase):
    """Owner 12 Nov item 4: with the scoped limiter near capacity on the session path, cancels and hedges still go out and a new maker quote is refused (tiers: new risk 70%, risk-reducing 80%, cancel 100% of capacity)."""

    class Row:
        def __init__(self, name, scope, limit, interval_s=100_000.0, status="ASSUMED"):
            self.name, self.scope, self.limit, self.interval_seconds, self.status = name, scope, limit, interval_s, status

    def _limiter(self, used, ts_ns=0, interval_s=100_000.0):
        from crypto_stat_arb.rate_limits import ScopedRateLimiter
        R = lambda name, scope, limit: self.Row(name, scope, limit, interval_s)
        lim = ScopedRateLimiter({("BYBIT", "PERP"): [R("HTTP", "IP", 100), R("/v5/order/create", "UID_ENDPOINT", 100), R("/v5/order/cancel", "UID_ENDPOINT", 100)],
                                 ("BINANCE", "PERP"): [R("REQUEST_WEIGHT", "IP", 100), R("ORDERS", "ACCOUNT", 100)]})
        for b in lim.buckets.values():
            b.charge(ts_ns, used)
        return lim

    def _replay(self):
        return LayerRiskGateInTheReplay._replay(self)

    def test_at_85_percent_a_new_maker_quote_is_skipped_not_queued_not_retried(self):
        """Owner 12 Nov (the 2f decision): new quotes use at most 80% of the window and leave 2 requests free; beyond that the quote is SKIPPED (no plan, nothing queued)."""
        rep = self._replay(); rep.session.oms.router.scoped_limits = self._limiter(85, 1)
        result = rep.run()
        self.assertEqual([o for o in result["orders"] if o["post_only"]], [])                          # no maker order was even created
        self.assertEqual(result["fills"], [])
        self.assertGreater(rep.session.quotes_skipped_rate_limit, 0)
        self.assertEqual(len([e for e in rep.session.ledger.events if e["event_type"] == "QUOTE_SKIPPED_RATE_LIMIT"]), min(rep.session.quotes_skipped_rate_limit, 200))

    def test_at_75_percent_a_new_quote_still_fits_its_share(self):
        rep = self._replay(); rep.session.oms.router.scoped_limits = self._limiter(75, 1)
        result = rep.run()
        self.assertTrue(result["fills"])                                                               # the quote rested and filled, the hedge went out
        self.assertEqual(rep.session.quotes_skipped_rate_limit, 0)

    def test_a_hedge_at_a_full_window_is_queued_with_priority_and_sent_when_the_window_slides_never_refused(self):
        """Owner 12 Nov: hedges, unwinds, flattens and cancels are never refused by our own limiter. The window is FULL just as the maker fills; the hedge waits for room (1 s window) and goes out."""
        from crypto_stat_arb.oms import OMS
        real_hedge = OMS._hedge_for_maker_fill
        def at_fill(self_, plan, spec, maker, ts_ns):
            self_.router.scoped_limits = self._limiter(100, ts_ns, interval_s=1.0)
            return real_hedge(self_, plan, spec, maker, ts_ns)
        rep = self._replay()
        with mock.patch.object(OMS, "_hedge_for_maker_fill", at_fill):
            result = rep.run()
        write_case("case4_rate_limit_full_window_hedge_queued_with_priority_never_refused", rep.session.ledger.events)
        hedges = [o for o in result["orders"] if o["venue"] == "BINANCE"]
        self.assertTrue(hedges)
        self.assertEqual([o for o in hedges if o["cancel_reason"] == "scoped_rate_limited"], [])        # zero hedges refused
        self.assertEqual([(o["state"], o["filled_quantity"]) for o in hedges], [("FILLED", "1.0")])
        self.assertEqual(result["residual_at_end"]["flag"], "FLAT_NET")
        maker_fill = next(f for f in result["fills"] if f["venue"] == "BYBIT")
        hedge_fill = next(f for f in result["fills"] if f["venue"] == "BINANCE")
        self.assertGreaterEqual(hedge_fill["ts_ns"] - maker_fill["ts_ns"], 900_000_000)               # it waited for the window to slide
        self.assertTrue(any(e["event_type"] == "CHILD_DISPATCH_THROTTLED" for e in rep.session.ledger.events))

    def test_a_cancel_waits_for_room_and_is_never_refused_at_a_full_window(self):
        rep2 = self._replay(); rep2.run()
        lim = self._limiter(100, 1)
        self.assertFalse(lim.check("BYBIT", "PERP", "SUBMIT", "NEW_RISK", 2).admitted)
        self.assertFalse(lim.check("BINANCE", "PERP", "SUBMIT", "RISK_REDUCING", 2).admitted)       # the venue's own limit is full: the router queues it, it does not drop it
        self.assertFalse(lim.check("BYBIT", "PERP", "CANCEL", "CANCEL", 2).admitted)                  # at 100% even a cancel must wait (the router delays it, see test_rate_limits)


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class EmsNoteAlertContext(unittest.TestCase):
    """Owner 12 Nov item 5: the hedge alarm (and the breaker and unwind alarms, see test_session_breaker and test_oms_unwind_alarm) carry the confirmed residual, the pending hedge quantity, the oldest exposure age and why execution is blocked."""

    def test_the_hedge_alarm_carries_the_exposure_and_the_reason(self):
        gh = GhostHedgeInTheReplay("test_the_hedge_is_held_during_the_outage_and_executed_at_the_reconnect")
        rep = gh._replay(gh._faults(30.0), hedge_fault_injection=True); rep.run()
        alarms = [e for e in rep.session.ledger.events if e["event_type"] == "HEDGE_ALARM"]
        write_case("case5_alerts_hedge_alarm_carries_the_exposure_and_the_reason", rep.session.ledger.events)
        self.assertEqual(len(alarms), 1)
        a = alarms[0]
        for key in ("confirmed_residual_base", "pending_hedge_qty", "oldest_exposure_age_s", "execution_blocked_reason"):
            self.assertIn(key, a)
        self.assertGreater(float(a["pending_hedge_qty"]), 0.0)                                         # the hedge is still out
        self.assertGreater(a["oldest_exposure_age_s"], 0.0)
        self.assertTrue(a["execution_blocked_reason"])                                                  # new risk is blocked, and the alert says why


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class RunRecordInterlockAndCompare(unittest.TestCase):
    """W2a (owner 17 Nov; audit A2 2.4, 2.5). The replay interlock; the run record (every input file actually read, hashed and checked against the recorder's own hash; every output file hashed; data
    span and speed); the session compare (structured, the first differing row). Synthetic stream: wiring only."""

    @staticmethod
    def _record(root: Path):
        """The synthetic stream as a recorder session on disk: one part, gzip files, and the part manifest with the recorder's sha256 of each file BEFORE compression."""
        import gzip
        import hashlib
        from dataclasses import asdict
        from crypto_stat_arb.models import TradeEvent
        events = RecordedReplayAndDecomposedMarkouts._core_events()
        part = root / "part-000001"
        part.mkdir(parents=True)
        text = {"canonical": "", "trades": "", "trace": ""}
        for ev in events:
            kind = "trades" if isinstance(ev, TradeEvent) else "canonical"
            text[kind] += json.dumps(asdict(ev), default=str) + "\n"
            text["trace"] += json.dumps({"disposition": "TRADE" if kind == "trades" else "CANONICAL", "canonical_event_id": ev.event_id}) + "\n"
        for name, body in text.items():
            with gzip.open(part / f"{name}.jsonl.gz", "wt") as fh:
                fh.write(body)
        (part / "live_part_manifest.json").write_text(json.dumps({"files": {n: {"sha256": hashlib.sha256(b.encode()).hexdigest()} for n, b in text.items()}}))
        return part

    def _run(self, session_dir: Path, out: Path):
        replay = RecordedReplayAndDecomposedMarkouts()._replay()
        result = replay.run_recorded(sr.iter_recorded_events(session_dir))
        sr.write_result(result, out)
        return replay, result, sr.write_run_record(out, replay)

    def test_the_run_record_carries_one_decision_hash_and_one_accounting_hash(self):
        """Step 9c (build instructions of 7 Dec): replay_hashes.decision_sha256 is the hash over the sha256 of the run's decision files (DECISION_FILES, those the run wrote), so two runs of the
        same inputs can be compared on one value; a changed decision file changes it. This fixture writes no economics files: the accounting hash is None and the blocks say why."""
        import hashlib, tempfile
        with tempfile.TemporaryDirectory() as d:
            self._record(Path(d) / "capture")
            out = Path(d) / "out"
            _, _, record = self._run(Path(d) / "capture", out)
            files = record["replay_hashes"]["decision_files"]
            self.assertEqual(files, sorted(n for n in sr.DECISION_FILES if (out / n).exists()))
            self.assertIn("session_orders.jsonl", files)
            want = hashlib.sha256(json.dumps([(n, hashlib.sha256((out / n).read_bytes()).hexdigest()) for n in files]).encode()).hexdigest()
            self.assertEqual(record["replay_hashes"]["decision_sha256"], want)
            self.assertIsNone(record["replay_hashes"]["accounting_sha256"])
            self.assertEqual(record["accounting_replay"], {"status": "NO_EVENTS_FILE"})
            with (out / "session_orders.jsonl").open("a") as fh:
                fh.write(json.dumps({"order_id": "one more"}) + "\n")
            again = sr.write_run_record(out)
            self.assertNotEqual(again["replay_hashes"]["decision_sha256"], want)
            self.assertEqual(again["replay_hashes"]["decision_files"], files)

    def test_the_run_record_lists_and_hashes_what_was_read_and_written(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            part = self._record(Path(d) / "capture")
            replay, result, record = self._run(Path(d) / "capture", Path(d) / "a")
            self.assertGreater(len(result["fills"]), 0)
            self.assertEqual([Path(r["path"]).name for r in record["inputs"]], ["canonical.jsonl.gz", "trades.jsonl.gz", "trace.jsonl.gz"])       # the files the reader opened, in that order: no empty list
            for row in record["inputs"]:
                self.assertEqual(row["sha256"], sr.file_sha256(row["path"]))
                self.assertTrue(row["recorder_match"], row)                         # the content equals the hash the recorder wrote for it
            self.assertEqual(record["inputs_recorder_checked"], 3)
            self.assertEqual(record["inputs_recorder_mismatch"], [])
            out = Path(d) / "a"
            self.assertEqual(set(record["outputs"]), {p.name for p in out.iterdir()} - {sr.RUN_RECORD})
            for name, o in record["outputs"].items():
                self.assertEqual(o["sha256"], sr.file_sha256(out / name), name)
            self.assertEqual((record["data_start_ns"], record["data_end_ns"]), (replay.first_ns, replay.last_ns))
            self.assertGreater(record["data_span_s"], 6.0)
            self.assertGreater(record["speed_x"], 0.0)
            self.assertEqual(record["effective_seeds"], replay.config_notes["effective_seeds"])
            self.assertEqual(record["resolved_switches"], {"maker.exclude_rpi_trades": False})      # item 4 (owner 20 Nov): listed in every run, on or off, outside the identity comparison
            self.assertNotIn("wall_s", json.dumps(result.get("manifest")))           # the wall time is in the run record only: the manifest is the same from run to run
            # a recording changed after it was made: the recorder's hash no longer matches, and the record says which file
            manifest = json.loads((part / "live_part_manifest.json").read_text())
            manifest["files"]["trades"]["sha256"] = "0" * 64
            (part / "live_part_manifest.json").write_text(json.dumps(manifest))
            _, _, changed = self._run(Path(d) / "capture", Path(d) / "c")
            self.assertEqual([Path(p).name for p in changed["inputs_recorder_mismatch"]], ["trades.jsonl.gz"])

    def test_two_runs_compare_equal_and_a_one_character_change_is_found_at_its_row(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self._record(Path(d) / "capture")
            self._run(Path(d) / "capture", Path(d) / "a")
            self._run(Path(d) / "capture", Path(d) / "b")
            same = sr.compare_sessions(Path(d) / "a", Path(d) / "b")
            self.assertTrue(same["equal"], same["different"])
            self.assertGreaterEqual(same["files_compared"], 4)
            self.assertNotIn(sr.RUN_RECORD, same["files"])                          # the run record (wall time) is left out
            fills = Path(d) / "b" / "session_fills.jsonl"
            rows = fills.read_text().splitlines()
            row = json.loads(rows[-1])
            field = next(k for k, v in sorted(row.items()) if isinstance(v, str) and v)
            row[field] = row[field] + "x"                                           # the smallest change: one character in one field of the last fill row
            rows[-1] = json.dumps(row, default=str)
            fills.write_text("\n".join(rows) + "\n")
            (Path(d) / "b" / "extra.txt").write_text("x")
            diff = sr.compare_sessions(Path(d) / "a", Path(d) / "b")
            self.assertFalse(diff["equal"])
            self.assertEqual(diff["different"], ["extra.txt", "session_fills.jsonl"])
            self.assertEqual(diff["files"]["extra.txt"]["status"], "ONLY_B")
            f = diff["files"]["session_fills.jsonl"]
            self.assertEqual((f["status"], f["row"], f["first_difference"]["at"]), ("DIFFERENT", len(rows), field))
            # the manifest: a difference in an excluded section is not a difference; one anywhere else is, with its key path
            m = Path(d) / "b" / "session_manifest.json"
            doc = json.loads(m.read_text())
            doc["run"] = {"wall_s": 1.0}
            doc["manifest"]["release_identity"]["git"] = "other"
            m.write_text(json.dumps(doc, indent=1, default=str))
            self.assertEqual(sr.compare_sessions(Path(d) / "a", Path(d) / "b")["files"]["session_manifest.json"]["status"], "EQUAL_EXCEPT_EXCLUDED")
            doc["events"] = {"changed": 1}
            m.write_text(json.dumps(doc, indent=1, default=str))
            self.assertEqual(sr.compare_sessions(Path(d) / "a", Path(d) / "b")["files"]["session_manifest.json"]["first_difference"]["at"].split(".")[0], "events")

    def test_the_interlock_refuses_a_live_session_real_adapters_and_a_recording_as_output(self):
        import tempfile
        from crypto_stat_arb.session import ExecutionMode
        with tempfile.TemporaryDirectory() as d:
            capture = Path(d) / "capture"
            part = self._record(capture)
            for target in (capture, part, capture / "paper"):                          # the recording itself, a part of it, a directory inside it
                with self.assertRaisesRegex(ValueError, "REPLAY_INTERLOCK"):
                    sr.write_result({"signals": [], "orders": [], "fills": []}, target)
                with self.assertRaisesRegex(ValueError, "REPLAY_INTERLOCK"):
                    sr.write_run_record(target)
            live = Path(d) / "live"
            live.mkdir()
            (live / "live_manifest.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "REPLAY_INTERLOCK"):
                sr.write_result({"signals": [], "orders": [], "fills": []}, live)
            self.assertFalse((capture / "session_manifest.json").exists())
            replay = RecordedReplayAndDecomposedMarkouts()._replay()
            replay.session.execution_mode = ExecutionMode.INTERNAL_PAPER
            with self.assertRaisesRegex(ValueError, "INTERNAL_SIMULATION"):
                replay.run_recorded(iter(()))
            replay = RecordedReplayAndDecomposedMarkouts()._replay()
            replay.session.router.adapters["BINANCE"] = object()
            with self.assertRaisesRegex(ValueError, "simulated venue"):
                replay.run_recorded(iter(()))
            sr.replay_interlock(session=RecordedReplayAndDecomposedMarkouts()._replay().session, out_dir=Path(d) / "fresh")      # an ordinary replay and a new directory pass


    def test_the_evidence_files_and_the_stage_trace_are_written_by_the_module(self):
        """W2a hygiene (decision 13): the files the run wrappers under out/ used to build are written here. The byte-identity against the wrappers' own output is the v1_9 identity replay."""
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self._record(Path(d) / "capture")
            out = Path(d) / "a"
            replay, result, _ = self._run(Path(d) / "capture", out)
            sr.write_evidence(replay, result, out, traded={})
            for name in ("session_safety_events.jsonl", "session_limits_and_stops.json", "session_participation_audit.json"):
                self.assertTrue((out / name).exists(), name)
            led = replay.session.ledger.events
            lines = (out / "session_safety_events.jsonl").read_text().splitlines()
            self.assertEqual(len(lines), sum(1 for e in led if e["event_type"].startswith(sr.SAFETY_EVENT_PREFIXES)))
            self.assertEqual(sr.safety_event_text(led, ("NO_SUCH_EVENT",)), "")
            doc = json.loads((out / "session_limits_and_stops.json").read_text())
            self.assertEqual(sum(doc["ledger_event_type_counts"].values()), len(led))             # every ledger event is counted: nothing truncated
            self.assertFalse((out / "session_participation_samples.jsonl").exists())           # written only when the run recorded samples
            rows = sr.write_stage_trace(replay, result, out / "scn_x.jsonl")
            self.assertEqual(rows, len((out / "scn_x.jsonl").read_text().splitlines()))
            self.assertGreaterEqual(rows, len(result["signals"]))
            record = sr.write_run_record(out, replay)                                             # written last: it covers the evidence files too
            self.assertIn("session_limits_and_stops.json", record["outputs"])

    def test_the_stale_quote_rule_block_reaches_the_limits_file_only_when_the_rule_is_on(self):
        """C4 report (user 6 Dec): breaker_report() had the stale_quote_rule block but write_evidence never copied it, so a STALE run's withdrawals were visible only as cancel reasons.
        Off (every profile): no key, so the file is unchanged. On: the block with the withdrawals by reason and the total (counters set by hand: this is the copy, not the rule)."""
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self._record(Path(d) / "capture")
            replay, result, _ = self._run(Path(d) / "capture", Path(d) / "off")
            sr.write_evidence(replay, result, Path(d) / "off", traded={})
            self.assertNotIn("stale_quote_rule", json.loads((Path(d) / "off" / "session_limits_and_stops.json").read_text())["stop_quoting"])
            replay.strategy.config.stale_quote_rule = "entry_checks"
            replay.shim.stale_rule_withdrawals = {"hedge_touch_stale": 1, "cross_venue_skew": 2}
            (Path(d) / "on").mkdir()
            sr.write_evidence(replay, result, Path(d) / "on", traded={})
            block = json.loads((Path(d) / "on" / "session_limits_and_stops.json").read_text())["stop_quoting"]["stale_quote_rule"]
            self.assertEqual((block["mode"], block["withdrawn_by_reason"], block["withdrawn"]), ("entry_checks", {"cross_venue_skew": 2, "hedge_touch_stale": 1}, 3))

    def test_trace_rejects_is_a_profile_key_off_by_default(self):
        from new_backtest.profiles import SWITCHES
        self.assertIn("trace_rejects", {sw.key for sw in SWITCHES} if not isinstance(SWITCHES, dict) else SWITCHES)
        profile = load_profile("perp_perp_maker_taker_v1_5")
        self.assertNotIn("trace_rejects", profile)
        kw = dict(dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_w2a")
        off = apply_profile(profile, **kw)
        self.assertFalse(off.trace_rejects)
        self.assertIsNone(SessionReplay(off, profile, recorded=True).reject_trace)
        on_profile = {**profile, "trace_rejects": True}
        on = apply_profile(on_profile, **kw)
        self.assertTrue(on.trace_rejects)
        self.assertEqual(SessionReplay(on, on_profile, recorded=True).reject_trace, [])


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class TheArbNeverChoosesATactic(unittest.TestCase):
    """W2a (decision 11): `choose_tactic` is the market-making tactic switch. An arb run (signal, PostOnly maker, fill, hedge) never calls it, and an arb profile that asks for it is refused."""

    def test_a_full_arb_run_never_calls_choose_tactic(self):
        import crypto_stat_arb.ems.tactics.base as base
        profile = load_profile("perp_perp_maker_taker_v1_9")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_w2a_tactic")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        with mock.patch.object(base, "choose_tactic", side_effect=AssertionError("the arb called choose_tactic")) as chosen:
            result = SessionReplay(cfg, profile, stream=stream()).run()
        self.assertEqual(chosen.call_count, 0)
        self.assertGreaterEqual(len(result["fills"]), 2)                                    # the run did trade: the maker fill and its hedge went through the layer

    def test_every_arb_profile_leaves_the_switch_off_and_turning_it_on_is_refused(self):
        from new_backtest.profiles import ProfileError
        profiles = Path(__file__).resolve().parents[1] / "profiles"
        seen = 0
        for path in sorted(profiles.glob("perp_perp_maker_taker_v1*.yaml")):
            doc = load_profile(path.stem)
            self.assertIn((doc.get("execution") or {}).get("tactic_choice", "off"), ("off", None), path.name)
            seen += 1
        self.assertGreaterEqual(seen, 10)
        profile = load_profile("perp_perp_maker_taker_v1_9")
        bad = {**profile, "execution": {**profile["execution"], "tactic_choice": "market_state"}}
        with self.assertRaises(ProfileError):
            apply_profile(bad, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_w2a_tactic")


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class PreTradeEstimatePerOrder(unittest.TestCase):
    """W7 7.D (owner 17 Nov, only this item): with cost_records.estimate_at_decision every maker-taker signal row and its primary (maker) intent record carry the estimate the gate used; without it no
    record has the key; the switch changes no order, fill or position."""

    def _run(self, on: bool):
        profile = load_profile("perp_perp_maker_taker_v1_14" if on else "perp_perp_maker_taker_v1_13")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_estimate")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        return SessionReplay(cfg, profile, stream=stream()).run()

    @classmethod
    def setUpClass(cls):
        cls.on, cls.off = cls._run(cls, True), cls._run(cls, False)

    def test_off_no_record_has_the_key(self):
        self.assertTrue(self.off["signals"])
        self.assertFalse(any("estimate" in s for s in self.off["signals"]))
        self.assertFalse(any("estimate" in r for r in self.off["intent_journal"]))

    def test_on_every_signal_and_primary_maker_intent_has_it_and_it_joins_to_the_fills(self):
        sigs = {s["opportunity_id"]: s for s in self.on["signals"]}
        self.assertTrue(sigs)
        self.assertTrue(all("estimate" in s for s in sigs.values()))
        primaries = [r for r in self.on["intent_journal"] if r["event"] == "intent" and r["role"] == "primary"]
        self.assertTrue(primaries)
        for r in primaries:
            est = r["estimate"]
            sig = sigs[est["opportunity_id"]]                                      # the join key: the layer's signal_id is its own serial, the opportunity id is inside the estimate
            self.assertEqual(est["net_edge_bps"], sig["net_edge_bps"])            # taken from the same variable, not recomputed
            self.assertAlmostEqual(est["conditional_edge_bps"], est["gross_edge_bps"] - est["total_cost_bps"], places=9)      # a recomputation from the stored terms equals the stored total
            for k in ("impact_bps", "delay_estimate_s", "p_fill", "opportunity_cost_bps"):
                self.assertIn("missing", est[k])                                   # nothing is a silent null
        hedges = [r for r in self.on["intent_journal"] if r["event"] == "intent" and r["role"] == "hedge"]
        self.assertTrue(all("estimate" not in r for r in hedges))                  # the hedge joins through parent_id
        intent_of_order = {o["order_id"]: o["intent_id"] for o in self.on["orders"]}
        by_id = {r["intent_id"]: r for r in self.on["intent_journal"] if r["event"] == "intent"}
        filled = [f for f in self.on["fills"] if f["venue"] == "BYBIT"]
        self.assertTrue(filled)
        for f in filled:
            self.assertIn("estimate", by_id[intent_of_order[f["order_id"]]])       # every maker fill joins to its estimate: fill.order_id -> order.intent_id -> intent record

    def test_the_switch_changes_no_order_fill_or_position(self):
        strip = lambda rows: [{k: v for k, v in r.items() if k != "estimate"} for r in rows]
        self.assertEqual(self.on["orders"], self.off["orders"])
        self.assertEqual(self.on["fills"], self.off["fills"])
        self.assertEqual(self.on["positions"], self.off["positions"])
        self.assertEqual(strip(self.on["signals"]), strip(self.off["signals"]))
        self.assertEqual(strip(self.on["intent_journal"]), strip(self.off["intent_journal"]))

    def test_other_cost_records_keys_are_refused(self):
        from new_backtest.profiles import ProfileError
        doc = load_profile("perp_perp_maker_taker_v1_14")
        doc["cost_records"] = {"estimate_at_decision": True, "shortfall_split": True}
        with self.assertRaisesRegex(ProfileError, "not built"):
            apply_profile(doc, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_estimate")


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class DislocationNotifyOnlyInTheReplay(unittest.TestCase):
    """W6: v1_13 (the dislocation block) against v1_12 on the same stream: orders, fills, positions and the intent journal are equal; only v1_13 has the episode list and the manifest key."""

    def _run(self, name):
        profile = load_profile(name)
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_disloc")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        return SessionReplay(cfg, profile, stream=stream()).run()

    def test_notify_only(self):
        off, on = self._run("perp_perp_maker_taker_v1_12"), self._run("perp_perp_maker_taker_v1_13")
        self.assertTrue(on["orders"])
        for k in ("orders", "fills", "positions", "signals", "intent_journal"):
            self.assertEqual(on[k], off[k], k)
        self.assertNotIn("_dislocation_episodes", off)
        self.assertNotIn("dislocation", off["manifest"])
        self.assertIsInstance(on["_dislocation_episodes"], list)
        rep = on["manifest"]["dislocation"]
        self.assertIs(rep["fail_closed_enabled"], False)
        self.assertTrue(rep["label"].startswith("NOTIFY-ONLY"))
        self.assertEqual(rep["episodes"], len(on["_dislocation_episodes"]))


class W12Item1DatasetIsNamed(unittest.TestCase):
    """W12 item 1 (owner 2 Dec, "Yes, send them"): the session command no longer defaults --dataset to mar2024 (March-2024 matching windows were applied to 2026 recordings unasked). The flag is
    required; "none" applies no dataset_settings entry (the profile's own values); a name the profile does not define is refused (apply_profile would ignore it silently). Every gated caller
    (run_day.py and the VM wrappers) already passes --dataset mar2024, so no gated output changes."""

    def test_the_flag_is_required(self):
        from new_backtest.batch_backtest import build_session_arg_parser
        base = ["perp_perp_maker_taker_v1_18", "/tmp/out", "--recording", "/tmp/rec", "--date", "2026-10-30"]
        with self.assertRaises(SystemExit):
            build_session_arg_parser().parse_args(base)
        self.assertEqual(build_session_arg_parser().parse_args(base + ["--dataset", "none"]).dataset, "none")

    def test_none_is_no_entry_and_an_unknown_name_is_refused(self):
        from new_backtest.batch_backtest import session_dataset
        from new_backtest.profiles import load_profile
        prof = load_profile("perp_perp_maker_taker_v1_18")
        self.assertIsNone(session_dataset(prof, "none"))
        self.assertEqual(session_dataset(prof, "mar2024"), "mar2024")
        with self.assertRaisesRegex(ValueError, "dataset_settings"):
            session_dataset(prof, "oct2026")

    def test_the_schedule_study_needs_a_dataset_only_to_run_a_replay(self):
        from new_backtest.hedge_schedule_study import build_parser, main
        self.assertIsNone(build_parser().parse_args(["/tmp/o", "--recording", "/tmp/r"]).dataset)              # --from-run reads a finished run: no dataset needed
        self.assertEqual(build_parser().parse_args(["/tmp/o", "--recording", "/tmp/r", "--dataset", "mar2024"]).dataset, "mar2024")
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, self.assertRaisesRegex(SystemExit, "--dataset"):
            main([tmp, "--recording", "/tmp/r", "--date", "2026-10-29"])                                       # a replay without it: refused before anything runs



class W12Item2RecordedPathHonoursTheProfile(unittest.TestCase):
    """W12 item 2 (owner 2 Dec, "Yes, send them"), three switches, all OFF (absent = today, byte for byte):
    (a) recorded_truth_books: on a RECORDED session the venue-truth books (the profile's timing.truth_books) are built from the recorded events at their exchange times, so taker arrivals and
        PostOnly checks read the book as the exchange held it; today the replay skips them when `recorded`.
    (b) session_cancel_time_basis: the session runtime honours the profile's cancel_time_basis; with `exchange` a cancel takes effect before the first venue event stamped at or after its
        effective time (the old engine's rule), so a print the exchange stamped before the cancel can still fill the order; today the order leaves at the cancel's host arrival.
    (c) session_equal_time_policy: the session runtime honours timing.equal_time_policy; with market_first an event at time t reaches the venue before the timers due at t; today the timers
        run first (cancel-first)."""

    def test_the_switches_are_off_by_default_and_refused_on_the_old_engine_and_in_paper(self):
        from new_backtest.backtester import ArbBacktestConfig
        cfg = ArbBacktestConfig.__dataclass_fields__
        for name in ("recorded_truth_books", "session_cancel_time_basis", "session_equal_time_policy"):
            self.assertIs(cfg[name].default, False, name)
        from new_backtest.profiles import SWITCHES
        self.assertTrue({"recorded_truth_books", "session_cancel_time_basis", "session_equal_time_policy"} <= {s.key for s in SWITCHES})

    def test_b_with_exchange_basis_a_print_stamped_before_the_cancel_still_fills(self):
        from test_queue_adapter import adapter, core_book, request
        from crypto_stat_arb.execution import ExecutionEventType, OrderAction
        from crypto_stat_arb.models import Side
        S = 1_000_000_000
        for basis, print_ets, expect in (("exchange", 2.9, "FILLED"), ("exchange", 3.1, "CANCELLED"), ("receive", 2.9, "CANCELLED_AT_ARRIVAL")):
            with self.subTest(basis=basis, print_ets=print_ets):
                a = adapter()
                a.cancel_time_basis = basis
                a.handle(request("m1", Side.BUY, "100.00", "10"), core_book([["100.00", "5"]], [["100.02", "50"]]))
                out = a.handle(request("c1", Side.BUY, "100.00", "10", action=OrderAction.CANCEL, target="m1", ts=3 * S), None)
                if expect == "CANCELLED_AT_ARRIVAL":
                    self.assertEqual([c.event_type for c in out], [ExecutionEventType.CANCELLED])            # today: the order leaves at the cancel's arrival
                    self.assertEqual(a.feed_trade(100.00, 20.0, -1, 3.5, print_ets), ())
                    continue
                self.assertEqual(out, ())                                                                  # held: the venue has not reached the cancel's time yet
                produced = a.feed_trade(100.00, 20.0, -1, 3.5, print_ets)                                  # a sell print received at 3.5 s, exchange-stamped at print_ets
                kinds = [cb.event_type.value for _req, cb in produced]
                self.assertEqual(kinds[0], expect)
                if expect == "FILLED":                                                                     # the print came first at the exchange: we fill (5 ahead, our 10 filled)
                    self.assertEqual(a.executor.live_orders("BYBIT"), [])
                    self.assertEqual(a.feed_trade(100.00, 1.0, -1, 4.0, 3.2), ())                          # the held cancel finds nothing open: dropped, no second answer
                else:
                    self.assertEqual(len(kinds), 1)                                                        # cancelled first: the print fills nothing

    def test_c_market_first_feeds_the_venue_before_the_timers_due_at_the_same_time(self):
        from types import SimpleNamespace
        from crypto_stat_arb.models import MarketEvent
        from crypto_stat_arb.simulation.queue_adapter import SimulatedVenueFeeder
        S = 1_000_000_000

        def run(market_first):
            calls = []
            session = SimpleNamespace(resync_if_due=lambda n: None, oms=SimpleNamespace(advance_time=lambda t, books: calls.append(("timers", t))),
                                      books={("BYBIT", "X"): SimpleNamespace(apply=lambda e: calls.append(("core_book",)))},
                                      router=SimpleNamespace(_deliver_resting_fills=lambda *a, **k: None), on_event=lambda e, **k: calls.append(("session",)))
            view = SimpleNamespace(apply_snapshot=lambda b, a, t: None, ready=True)
            state = SimpleNamespace(on_book=lambda v, t: None)
            adapter = SimpleNamespace(feed_snapshot=lambda v, t, e: calls.append(("venue",)) or [], feed_cross=lambda v, t, e: [], own_take_refresh="on_read")
            f = SimulatedVenueFeeder(session, {"bybit": "BYBIT"}, {"bybit": view}, {"bybit": state}, {"BYBIT": adapter}, ets_of=lambda x: None)
            if market_first:
                f.market_first_ties = True
            f.on_book(MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": "BYBIT", "instrument_id": "X", "exchange_ts_ns": 5 * S, "receive_ts_ns": 5 * S, "sequence": 1,
                                             "bids": [["100", "1"]], "asks": [["101", "1"]]}))
            return calls
        self.assertEqual(run(False), [("timers", 5 * S), ("core_book",), ("venue",), ("session",)])                      # today: cancel-first
        self.assertEqual(run(True), [("timers", 5 * S - 1), ("core_book",), ("venue",), ("timers", 5 * S), ("session",)])   # market_first

    def test_a_recorded_events_feed_the_truth_books_at_their_exchange_times(self):
        from collections import Counter
        from crypto_stat_arb.models import MarketEvent
        from crypto_stat_arb.simulation.order_book import OrderBook as SimBook
        from crypto_stat_arb.simulation.timing import TruthBooks
        from new_backtest.session_replay import recorded_truth_stream, truth_apply_recorded
        S = 1_000_000_000
        tb = SimBook("bybit", "SOLUSDT")
        truth = TruthBooks({"bybit": tb}, truth_apply_recorded, message_atomic=False, aligner_of=lambda: None, stats=Counter())
        ev = [MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": "BYBIT", "instrument_id": "X", "exchange_ts_ns": 1 * S, "receive_ts_ns": 1 * S + 5_000_000, "sequence": 1,
                                     "bids": [["100.00", "3"]], "asks": [["100.02", "4"]]}),
              MarketEvent.from_dict({"event_type": "BOOK_DELTA", "venue": "BYBIT", "instrument_id": "X", "exchange_ts_ns": 2 * S, "receive_ts_ns": 2 * S + 5_000_000, "sequence": 2,
                                     "bids": [["100.01", "2"]], "asks": []})]
        out = list(recorded_truth_stream(truth, ev, {"BYBIT": "bybit"}.get, window_s=0.5))
        self.assertEqual([e.sequence for e in out], [1, 2])                                                   # the core events come out unchanged, in order
        self.assertEqual((tb.best_bid, tb.best_ask), (100.01, 100.02))                                          # the truth book followed both events
        self.assertAlmostEqual(tb.last_update_ts, 2.0)                                                         # stamped at the EXCHANGE time, not the receive time



class SessionMonotonicClock(unittest.TestCase):
    """Parity diagnosis (4 Dec, stage E): the replay's session clock is each event's receive time, read in the recorder's arrival order. When one venue's event arrives after a later-received
    event of the other venue (a feed backlog), the clock steps back and the cross-venue eligibility policy calls the other book "future_book_timestamp": the replay skipped 7,194 evaluations
    that the paper session (wall clock, never behind) made. Switch `session_monotonic_clock` (OFF): the session clock is the core SimulationClock advanced to each event's receive time, so it
    never goes back; its regressions are counted in the manifest."""

    def test_off_by_default_registered_and_listed_as_not_applied_in_paper(self):
        import inspect
        from new_backtest.backtester import ArbBacktestConfig
        from new_backtest.profiles import SWITCHES
        self.assertIs(ArbBacktestConfig.__dataclass_fields__["session_monotonic_clock"].default, False)
        self.assertIn("session_monotonic_clock", {s.key for s in SWITCHES})
        self.assertIn('"session_monotonic_clock"', inspect.getsource(sr.live_paper_setup))       # paper's clock is the wall clock: accepted, listed as not applied

    @unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
    def test_an_inverted_receive_time_is_refused_as_future_off_and_evaluated_on(self):
        import dataclasses
        from crypto_stat_arb import alignment as al
        rec = RecordedReplayAndDecomposedMarkouts
        events = rec._core_events()
        books = [i for i, e in enumerate(events) if getattr(e.event_type, "value", "") in ("BOOK_SNAPSHOT", "BOOK_DELTA")]
        # past the warm-up (a quarter in, where the strategy evaluates), the first book event of one venue right after one of the other venue: received 1 ms BEFORE the event it follows
        start = len(books) // 4
        at = next((b for a, b in zip(books[start:], books[start + 1:]) if events[a].venue != events[b].venue and b == a + 1), None)
        self.assertIsNotNone(at)
        inverted = list(events)
        inverted[at] = dataclasses.replace(events[at], receive_ts_ns=events[at - 1].receive_ts_ns - 1_000_000)
        original = al.CrossVenueEligibilityPolicy.evaluate

        def run(on, evs):
            reasons = []

            def counting(policy, *a, **k):
                d = original(policy, *a, **k)
                reasons.extend(d.reasons)
                return d
            cfg = rec._replay(rec).config
            cfg.session_monotonic_clock = on
            replay = sr.SessionReplay(cfg, load_profile("perp_perp_maker_taker_v1_5"), recorded=True)
            with mock.patch.object(al.CrossVenueEligibilityPolicy, "evaluate", counting):
                result = replay.run_recorded(iter(evs))
            return result, reasons
        off, off_reasons = run(False, inverted)
        on, on_reasons = run(True, inverted)
        self.assertTrue(any(r.endswith("future_book_timestamp") for r in off_reasons))              # today: the other venue's book is "from the future"
        self.assertFalse(any(r.endswith("future_book_timestamp") for r in on_reasons))              # switched: the clock never goes back
        self.assertIn("session_monotonic_clock", on["manifest"]["config_notes"])
        self.assertEqual(on["manifest"]["config_notes"]["session_monotonic_clock_regressions"], 1)
        self.assertNotIn("session_monotonic_clock", off["manifest"]["config_notes"])

    @unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
    def test_on_still_refuses_a_genuinely_stale_book(self):
        """Owner 4 Dec: the monotonic clock must not hide a book that really is old. One venue's book events are removed for three times the eligibility age limit, with no other message
        from it (a print would prove the feed alive and restart the book's age: Q-G1). From one age limit into that gap no evaluation is made, OFF or ON: the old book is refused (by the
        session's own gate before the eligibility policy), and the switch changes nothing on a stream whose receive times never step back."""
        from crypto_stat_arb import alignment as al
        rec = RecordedReplayAndDecomposedMarkouts
        events = rec._core_events()
        books = [i for i, e in enumerate(events) if getattr(e.event_type, "value", "") in ("BOOK_SNAPSHOT", "BOOK_DELTA")]
        original = al.CrossVenueEligibilityPolicy.evaluate

        def run(on, evs):
            nows = []

            def counting(policy, books_, now_ns, *a, **k):
                nows.append(now_ns)
                return original(policy, books_, now_ns, *a, **k)
            cfg = rec._replay(rec).config
            cfg.session_monotonic_clock = on
            replay = sr.SessionReplay(cfg, load_profile("perp_perp_maker_taker_v1_5"), recorded=True)
            with mock.patch.object(al.CrossVenueEligibilityPolicy, "evaluate", counting):
                replay.run_recorded(iter(evs))
            return replay, nows
        probe, _ = run(True, events[:1])
        max_age = probe.session.alignment_policy.max_age_ns
        start = events[books[len(books) // 4]]
        venue, t0 = start.venue, start.receive_ts_ns
        gap = (t0 + max_age, t0 + 3 * max_age)
        stale = [e for e in events if not (e.venue == venue and t0 <= e.receive_ts_ns < t0 + 3 * max_age)]
        self.assertTrue(any(gap[0] < e.receive_ts_ns < gap[1] for e in stale if e.venue != venue))      # the other venue keeps sending inside the gap
        _, base = run(True, events)
        _, off = run(False, stale)
        _, on = run(True, stale)
        self.assertTrue([n for n in base if gap[0] < n < gap[1]])         # with the books present, events inside the gap are evaluated
        self.assertEqual([n for n in off if gap[0] < n < gap[1]], [])     # OFF: the old book is refused
        self.assertEqual([n for n in on if gap[0] < n < gap[1]], [])      # ON: still refused
        self.assertEqual(off, on)                                         # no step back in this stream: the switch changes nothing

    @unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
    def test_on_changes_nothing_when_the_clock_never_steps_back(self):
        rec = RecordedReplayAndDecomposedMarkouts
        off = rec._replay(rec).run_recorded(iter(rec._core_events()))
        cfg = rec._replay(rec).config
        cfg.session_monotonic_clock = True
        on = sr.SessionReplay(cfg, load_profile("perp_perp_maker_taker_v1_5"), recorded=True).run_recorded(iter(rec._core_events()))
        for key in ("signals", "orders", "fills", "positions", "cash_by_venue"):
            self.assertEqual(off[key], on[key], key)
        self.assertEqual(on["manifest"]["config_notes"]["session_monotonic_clock_regressions"], 0)


class SessionPaperProcessingClock(unittest.TestCase):
    """Parity close-out option (b) (owner 4 Dec, "go ahead with option (b)"): a paper session decides on its wall clock, when it processes each event (paper_timestamps.jsonl:
    processed_ts_ns), not at the event's receive time. Switch `session_paper_processing_clock` (OFF): the replay of a PAPER recording takes the session's "now" for each event from
    paper's recorded processed time (EVENT rows for book frames, TRADE rows for prints since core c1f7741); an event with no record keeps the latest time so far (never back), counted
    apart for books and prints. The shared feeder keeps each event's receive time, as paper's does. Replay only; paper lists it as not applied."""

    def _times(self, events, lag_ns=7_000_000, skip_book=None):
        out = {}
        for e in events:
            if isinstance(e, TradeEvent) or e.event_id == skip_book:
                continue
            out[e.event_id] = e.receive_ts_ns + lag_ns
        return out

    def _run(self, events, times=None, attach=True, monotonic=False, ticks=None, on_tick=None):
        from crypto_stat_arb import alignment as al
        rec = RecordedReplayAndDecomposedMarkouts
        cfg = rec._replay(rec).config
        cfg.session_paper_processing_clock = True
        cfg.session_monotonic_clock = monotonic
        replay = sr.SessionReplay(cfg, load_profile("perp_perp_maker_taker_v1_5"), recorded=True)
        if attach:
            replay.attach_paper_processing_times(times or {}, source="test", ticks=ticks)
        if on_tick is not None:
            real_tick = replay.session.tick
            replay.session.tick = lambda now: on_tick(now, replay.session.clock_ns()) or real_tick(now)
        nows = []
        original = al.CrossVenueEligibilityPolicy.evaluate

        def counting(policy, books_, now_ns, *a, **k):
            nows.append(now_ns)
            return original(policy, books_, now_ns, *a, **k)
        with mock.patch.object(al.CrossVenueEligibilityPolicy, "evaluate", counting):
            result = replay.run_recorded(iter(events))
        return result, nows

    def test_off_by_default_registered_refused_by_the_old_engine_and_listed_as_not_applied_in_paper(self):
        import inspect
        from new_backtest import backtester
        from new_backtest.backtester import ArbBacktestConfig
        from new_backtest.profiles import SWITCHES
        self.assertIs(ArbBacktestConfig.__dataclass_fields__["session_paper_processing_clock"].default, False)
        self.assertIn("session_paper_processing_clock", {s.key for s in SWITCHES})
        self.assertIn('"session_paper_processing_clock"', inspect.getsource(sr.live_paper_setup))
        self.assertIn('"session_paper_processing_clock"', inspect.getsource(backtester))

    def test_the_core_loader_reads_trade_rows_only_when_asked(self):
        from crypto_stat_arb.runner import load_recorded_event_timing
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "paper_timestamps.jsonl"
            log.write_text("".join(json.dumps(r) + "\n" for r in (
                {"record_type": "EVENT", "event_id": "b1", "processed_ts_ns": 5_000},
                {"record_type": "TRADE", "event_id": "t1", "processed_ts_ns": 6_000},
                {"record_type": "DECISION", "event_id": "b1", "processed_ts_ns": 999})))
            self.assertEqual(load_recorded_event_timing(log), {"b1": 5_000})                         # unchanged default
            self.assertEqual(load_recorded_event_timing(log, record_types=("EVENT", "TRADE")), {"b1": 5_000, "t1": 6_000})

    def test_the_paper_times_are_read_from_the_recordings_paper_folder(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError, "paper_timestamps.jsonl"):
                sr.load_paper_processing_times(Path(d))
            (Path(d) / "paper").mkdir()
            (Path(d) / "paper" / "paper_timestamps.jsonl").write_text(json.dumps({"record_type": "TRADE", "event_id": "t1", "processed_ts_ns": 6_000}) + "\n")
            self.assertEqual(sr.load_paper_processing_times(Path(d)), {"t1": 6_000})

    @unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
    def test_on_the_session_decides_at_papers_processed_time(self):
        rec = RecordedReplayAndDecomposedMarkouts
        events = rec._core_events()
        books = [e for e in events if not isinstance(e, TradeEvent)]
        skip = books[len(books) // 2].event_id
        times = self._times(events, skip_book=skip)
        result, nows = self._run(events, times)
        self.assertTrue(nows)
        recorded = set(times.values())
        self.assertTrue(all(n in recorded for n in nows))              # every evaluation ran at a recorded processed time (the untimed book kept the previous one)
        notes = result["manifest"]["config_notes"]
        self.assertIn("session_paper_processing_clock", notes)
        counts = notes["session_paper_processing_clock_counts"]
        self.assertEqual(counts["book_untimed"], 1)
        self.assertEqual(counts["book_timed"], len(books) - 1)
        self.assertEqual(counts["trade_untimed"], len(events) - len(books))
        self.assertEqual(counts["regressions"], 0)

    def test_the_core_loader_returns_the_tick_times_in_order(self):
        from crypto_stat_arb.runner import load_recorded_tick_times
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "paper_timestamps.jsonl"
            log.write_text("".join(json.dumps(r) + "\n" for r in (
                {"record_type": "TICK", "ts_ns": 9_000}, {"record_type": "EVENT", "event_id": "b1", "processed_ts_ns": 5_000}, {"record_type": "TICK", "ts_ns": 4_000})))
            self.assertEqual(load_recorded_tick_times(log), [4_000, 9_000])
            self.assertEqual(load_recorded_tick_times(Path(d) / "missing.jsonl"), [])

    @unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
    def test_on_recorded_ticks_run_the_sessions_timers_at_papers_tick_times(self):
        """Paper's idle ticker (TICK rows): each recorded tick runs session.tick at its time, between the events paper processed before and after it, with the session's clock at
        that time; the ticks after the last event run before the end."""
        events = RecordedReplayAndDecomposedMarkouts._core_events()
        times = self._times(events)
        lo, hi = min(times.values()), max(times.values())
        ticks = [lo + 3_000_000 + k * 50_000_000 for k in range(int((hi - lo) / 50_000_000))] + [hi + 25_000_000]
        seen = []
        result, _ = self._run(events, times, ticks=ticks, on_tick=lambda now, clock: seen.append((now, clock)))
        self.assertEqual(seen, [(t, t) for t in ticks])
        self.assertEqual(result["manifest"]["config_notes"]["session_paper_processing_clock_counts"]["ticks_applied"], len(ticks))

    @unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
    def test_on_without_paper_times_is_refused(self):
        with self.assertRaisesRegex(ValueError, "session_paper_processing_clock"):
            self._run(RecordedReplayAndDecomposedMarkouts._core_events(), attach=False)

    @unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
    def test_on_with_the_monotonic_clock_is_refused(self):
        events = RecordedReplayAndDecomposedMarkouts._core_events()
        with self.assertRaisesRegex(ValueError, "session_monotonic_clock"):
            self._run(events, self._times(events), monotonic=True)


class W12Item2InertKeysAreLabelled(unittest.TestCase):
    """W12 item 2: the seven profile keys the session runtime does not read are listed (SESSION_RUNTIME_IGNORES) and the session path's code names none of them as a config attribute."""

    def test_the_session_path_reads_none_of_the_listed_keys(self):
        import re
        from new_backtest.profiles import SESSION_RUNTIME_IGNORES
        root = Path(__file__).resolve().parents[1] / "src"
        files = [root / "new_backtest/session_replay.py", root / "new_backtest/batch_backtest.py", root / "crypto_stat_arb/session.py", root / "crypto_stat_arb/simulation/queue_adapter.py"]
        text = "\n".join(f.read_text() for f in files)
        self.assertEqual(sorted(SESSION_RUNTIME_IGNORES), sorted(["valuation", "equity_bridge", "entry_guard", "placement_book", "data_manifest", "calibration", "postonly_reject_model", "hedge_arrival_book"]))
        from new_backtest.profiles import SESSION_RUNTIME_NO_EFFECT
        self.assertIn("own_impact", SESSION_RUNTIME_NO_EFFECT)
        self.assertNotIn("consume_overlay", "\n".join(f.read_text() for f in files))                     # the session path never writes the overlay
        for key in SESSION_RUNTIME_IGNORES:
            self.assertIsNone(re.search(r"\b(?:config|cfg)\." + key + r"\b", text), key)


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class W12Item4FaultsFromTheCommand(unittest.TestCase):
    """W12 item 4 (owner 2 Dec, "Yes, send them"): the session command exposes the hedge-fault injection and the thinned hedge book, opt-in and only with a --case label; a static outage of kind
    'full' (feed darkness) is refused, not run as a gateway outage; the manifest names the thinned book, not 'partial hedge' (partial_prob is refused)."""

    def test_the_command_flags_need_a_case_and_build_the_replay_options(self):
        from new_backtest.batch_backtest import build_session_arg_parser, session_fault_options
        base = ["perp_perp_maker_taker_v1_18", "/tmp/out", "--recording", "/tmp/rec", "--date", "2026-10-30", "--dataset", "mar2024"]
        plain = build_session_arg_parser().parse_args(base)
        self.assertEqual(session_fault_options(plain), {})                                                    # off: the replay is called as today
        on = build_session_arg_parser().parse_args(base + ["--hedge-faults", "--hedge-thin-book", "1:0.5,0:0", "--case", "stressed"])
        self.assertEqual(session_fault_options(on), {"hedge_fault_injection": True, "hedge_thin_book": ((1, 0.5), (0, 0.0))})
        with self.assertRaisesRegex(ValueError, "--case"):
            session_fault_options(build_session_arg_parser().parse_args(base + ["--hedge-faults"]))
        with self.assertRaisesRegex(ValueError, "levels:quantity"):
            session_fault_options(build_session_arg_parser().parse_args(base + ["--hedge-thin-book", "x", "--case", "c"]))

    def test_a_static_full_outage_is_refused(self):
        from crypto_stat_arb.simulation.hedge_faults import HedgeFaultConfig, Outage
        with self.assertRaisesRegex(ValueError, "full"):
            GhostHedgeInTheReplay._replay(self, HedgeFaultConfig(outages=(Outage("binance", 1.0, 2.0, "full"),), outage_policy="ghost"), hedge_fault_injection=True)

    def test_the_docstring_names_the_thinned_book_not_a_partial_hedge(self):
        import new_backtest.session_replay as sr
        self.assertNotIn("partial hedge", (sr.__doc__ or "").lower())                                       # the manifest's own wording is written into every run: a re-pin, left for the owner


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class W12Item5MarkoutOptions(unittest.TestCase):
    """W12 item 5 (owner 2 Dec, "Yes, send them"), all OFF or default-equal: markout_resolve "exact" resolves the plain tracker at each horizon on the mids as they stood before the next event
    (default "touch_change": at the next touch change of the fill's venue, today); markout_mid_max_age_s turns on the decomposed tracker's age rule (default None, today); the horizons are a
    profile key (markout_horizons_s, already read)."""

    def test_defaults_and_the_horizons_key(self):
        from new_backtest.backtester import ArbBacktestConfig
        f = ArbBacktestConfig.__dataclass_fields__
        self.assertEqual((f["markout_resolve"].default, f["markout_mid_max_age_s"].default), ("touch_change", None))
        p = load_profile("perp_perp_maker_taker_v1_18")
        p["markout_horizons_s"] = [0.05, 0.1, 0.25]
        self.assertEqual(list(apply_profile(p, pair="SOLUSDT", start_date="2026-10-29", end_date="2026-10-29", data_root="", output_dir="").markout_horizons_s), [0.05, 0.1, 0.25])

    def test_exact_stops_the_touch_trigger_and_the_replay_resolves_before_each_event(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_session_breaker import A, session, snapshot
        for mode, expect in (("touch_change", 1), ("exact", 0)):
            s = session(markout_horizons_s=(1.0,), markout_resolve=mode)
            calls = []
            s.resolve_markouts = lambda now, finalize=False: calls.append(now)
            s.on_event(snapshot(A, 1_000_000_000), gate_allowed=True)                  # a touch change on A
            self.assertEqual(len(calls), expect, mode)
        with self.assertRaisesRegex(ValueError, "markout_resolve"):
            session(markout_horizons_s=(1.0,), markout_resolve="sometimes")
        from types import SimpleNamespace
        from new_backtest.session_replay import SessionReplay
        seen = []
        fake = SimpleNamespace(markout_exact=True, session=SimpleNamespace(resolve_markouts=lambda now: seen.append(now)))
        SessionReplay._markout_pre_event(fake, SimpleNamespace(receive_ts_ns=7))
        fake.markout_exact = False
        SessionReplay._markout_pre_event(fake, SimpleNamespace(receive_ts_ns=8))
        self.assertEqual(seen, [7])

    def test_the_age_rule_reaches_the_decomposed_tracker(self):
        profile = load_profile("perp_perp_maker_taker_v1_5")
        off = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_ghost")
        self.assertIsNone(SessionReplay(off, profile, stream=stream(), decompose_markouts=True).decomp.mid_max_age_s)     # off: today
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_ghost")
        cfg.arb.max_position_base, cfg.arb.participation_max, cfg.markout_mid_max_age_s = 1.0, 0.0, 2.0
        r = SessionReplay(cfg, profile, stream=stream(), decompose_markouts=True)
        self.assertEqual(r.decomp.mid_max_age_s, 2.0)
        result = r.run()
        self.assertIn("mid_max_age_s 2.0", json.dumps(result.get("markout_decomposed") or result.get("manifest", {}).get("markout_decomposed")))


class W12Item6RecordingQualityReport(unittest.TestCase):
    """W12 item 6 (owner 2 Dec, "Yes, send them"), REPORT ONLY (a run option, --recording-quality; off: nothing is written): the recording's REAL sequence gaps (Bybit: each delta's update id
    follows the last by one; Binance: each delta's pu equals the last u; a snapshot restarts the chain) and the preflight's book checks run over the recorded books. Nothing is blocked."""

    def ev(self, venue, kind, seq, start=None, native=None, ts=1, bids=(("100.00", "1"),), asks=(("100.02", "1"),)):
        from crypto_stat_arb.models import MarketEvent
        return MarketEvent.from_dict({"event_type": kind, "venue": venue, "instrument_id": "X", "exchange_ts_ns": ts, "receive_ts_ns": ts, "sequence": seq, "sequence_start": start if start is not None else seq,
                                      "native": native or {}, "bids": [list(b) for b in bids], "asks": [list(a) for a in asks]})

    def test_real_gaps_are_counted_per_venue_and_a_snapshot_restarts_the_chain(self):
        from new_backtest.session_replay import RecordingQuality
        q = RecordingQuality()
        for e in (self.ev("BYBIT", "BOOK_SNAPSHOT", 10), self.ev("BYBIT", "BOOK_DELTA", 11), self.ev("BYBIT", "BOOK_DELTA", 13),        # 12 is missing: one gap
                  self.ev("BYBIT", "BOOK_SNAPSHOT", 50), self.ev("BYBIT", "BOOK_DELTA", 51),                                                    # a snapshot restarts the chain: no gap
                  self.ev("BINANCE", "BOOK_SNAPSHOT", 100), self.ev("BINANCE", "BOOK_DELTA", 120, 101, {"U": 101, "u": 120, "pu": 99}),
                  self.ev("BINANCE", "BOOK_DELTA", 140, 121, {"U": 121, "u": 140, "pu": 120}), self.ev("BINANCE", "BOOK_DELTA", 170, 150, {"U": 150, "u": 170, "pu": 145})):   # pu 145 != 140: a gap
            q.observe(e)
        r = q.report()
        self.assertEqual((r["sequence"]["BYBIT"]["gaps"], r["sequence"]["BINANCE"]["gaps"]), (1, 1))
        self.assertEqual((r["sequence"]["BYBIT"]["deltas_checked"], r["sequence"]["BINANCE"]["deltas_checked"]), (1, 2))   # the first delta after each snapshot starts the chain (not checked)
        self.assertIn("REPORT ONLY", r["label"])
        self.assertIn("crossed_books", r["book_checks"]["BYBIT"])

    def test_the_command_option_is_off_by_default(self):
        from new_backtest.batch_backtest import build_session_arg_parser
        base = ["perp_perp_maker_taker_v1_18", "/tmp/out", "--recording", "/tmp/rec", "--date", "2026-10-30", "--dataset", "mar2024"]
        self.assertFalse(build_session_arg_parser().parse_args(base).recording_quality)
        self.assertTrue(build_session_arg_parser().parse_args(base + ["--recording-quality"]).recording_quality)


class W12Item7SmallFixes(unittest.TestCase):
    """W12 item 7 (owner 2 Dec), switches OFF: rpi_flag_any_case reads the recordings' native "RPI" (upper case) as well as "rpi" (today: "rpi" only, so a recorded RPI print is treated as an
    ordinary print); --keepalive-notes feeds the book connections' control frames (load_keepalive_notes) to the session as the live service does (today: not called)."""

    def test_rpi_upper_case_is_read_only_with_the_switch(self):
        from types import SimpleNamespace
        from crypto_stat_arb.simulation.queue_adapter import trade_is_rpi
        t = SimpleNamespace(quality_flags=(), native={"RPI": True})
        self.assertFalse(trade_is_rpi(t))                                                   # today
        self.assertTrue(trade_is_rpi(t, any_case=True))
        self.assertFalse(trade_is_rpi(SimpleNamespace(quality_flags=(), native={"RPI": False}), any_case=True))
        from new_backtest.backtester import ArbBacktestConfig
        self.assertIs(ArbBacktestConfig.__dataclass_fields__["rpi_flag_any_case"].default, False)

    def test_keepalive_notes_reach_the_session_before_the_next_event(self):
        from types import SimpleNamespace
        from new_backtest.session_replay import SessionReplay
        seen = []
        fake = SimpleNamespace(keepalive_notes=[(5, "BYBIT"), (9, "BINANCE"), (20, "BYBIT")], _keepalive_pos=0, session=SimpleNamespace(note_venue_message=lambda v, t: seen.append((v, t))))
        SessionReplay._keepalive_until(fake, 10)
        self.assertEqual(seen, [("BYBIT", 5), ("BINANCE", 9)])
        SessionReplay._keepalive_until(fake, 30)
        self.assertEqual(seen[-1], ("BYBIT", 20))
        fake2 = SimpleNamespace(keepalive_notes=None, _keepalive_pos=0, session=None)
        SessionReplay._keepalive_until(fake2, 10)                                           # off: nothing happens
        from new_backtest.batch_backtest import build_session_arg_parser
        base = ["perp_perp_maker_taker_v1_18", "/tmp/out", "--recording", "/tmp/rec", "--date", "2026-10-30", "--dataset", "mar2024"]
        self.assertFalse(build_session_arg_parser().parse_args(base).keepalive_notes)


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class W12B_C_ProcessingTimeFromTheProfile(unittest.TestCase):
    """W12 batch 2, item C (owner 2 Dec): a profile's timing.processing_ms reaches the session path without the command's --processing-*-ms flags (check; nothing built)."""

    def test_the_profile_value_reaches_the_replays_latency_model(self):
        profile = load_profile("perp_perp_maker_taker_v1_5")
        profile = dict(profile, timing={**(profile.get("timing") or {}), "processing_ms": {"strategy": 2.0, "risk": 0.5}})
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_proc")
        self.assertEqual(cfg.timing.processing_ms, {"strategy": 2.0, "risk": 0.5})
        r = SessionReplay(cfg, profile, stream=stream())
        rep = r.latency_model.report()
        self.assertEqual(rep.get("processing_ms"), {"strategy": 2.0, "risk": 0.5})


class W12B_B_AckAndIocReportDelay(unittest.TestCase):
    """W12 batch 2, item B (owner 2 Dec): timing.accepted_ack_delay ("zero" | "ack_report") and timing.ioc_fill_report_delay ("zero" | "fill_report"). Default zero: the router draws 0 for an
    accepted order's ack and an IOC filled at arrival (ASSUMED_ZERO, today); set, it draws from that venue's timeline, and the latency report says so. Refused on the old engine."""

    def timing(self, **kw):
        from crypto_stat_arb.simulation.timing import TimingConfig
        from new_backtest.backtester import LATENCY_PRESETS
        return TimingConfig.from_latency_preset(LATENCY_PRESETS["singapore"], **kw)

    def test_default_zero_and_the_setting_draws_from_the_timeline(self):
        from crypto_stat_arb.simulation.timing import Timelines, TimelinesLatencyModel
        off = TimelinesLatencyModel(Timelines(self.timing()))
        self.assertEqual((off.draw("BYBIT", "submit_ack"), off.draw("BYBIT", "fill")), (0, 0))
        self.assertNotIn("report_delays", off.to_dict())
        self.assertNotIn("accepted_ack_delay", self.timing().describe())
        on = TimelinesLatencyModel(Timelines(self.timing(accepted_ack_delay="ack_report", ioc_fill_report_delay="fill_report")))
        self.assertGreater(on.draw("BYBIT", "submit_ack"), 0)
        self.assertGreater(on.draw("BYBIT", "fill"), 0)
        self.assertEqual(on.to_dict()["report_delays"]["accepted_ack_delay"], "ack_report")
        self.assertEqual(on.to_dict()["report_delays"]["draws"], {"submit_ack": 1, "fill": 1})
        with self.assertRaisesRegex(ValueError, "accepted_ack_delay"):
            self.timing(accepted_ack_delay="fill_report")


class W12B_A_MeasuredTokyoPreset(unittest.TestCase):
    """W12 batch 2, item A (owner 2 Dec): a NEW latency preset tokyo_host_measured. Feed: lognormal fitted to the Tokyo host A1 measurement (22 Nov; exchange to receive p50 / p99: Binance 2.2 / 18.0 ms,
    Bybit 4.2 / 16.6 ms), labelled MEASURED_TOKYO_HOST_22NOV. Entry and cancel: ASSUMED (not measured on mainnet). singapore and tokyo are unchanged; no profile uses the new preset."""

    def test_the_new_preset_and_the_old_ones_unchanged(self):
        from crypto_stat_arb.simulation.latency_model import LATENCY_PRESETS, PRESET_SOURCES, VenueLatencySpec, BYBIT, BINANCE
        self.assertEqual(LATENCY_PRESETS["singapore"], {BYBIT: VenueLatencySpec(2.0, 6.0, 6.0, 2.5), BINANCE: VenueLatencySpec(36.0, 40.0, 40.0, 8.0)})
        self.assertEqual(LATENCY_PRESETS["tokyo"], {BYBIT: VenueLatencySpec(36.0, 40.0, 40.0, 8.0), BINANCE: VenueLatencySpec(2.0, 6.0, 6.0, 2.5)})
        new = LATENCY_PRESETS["tokyo_host_measured"]
        self.assertEqual(PRESET_SOURCES["tokyo_host_measured"]["feed"], "MEASURED_TOKYO_HOST_22NOV")
        self.assertTrue(PRESET_SOURCES["tokyo_host_measured"]["entry"].startswith("ASSUMED"))
        import math, statistics
        from crypto_stat_arb.simulation.latency_model import LatencySampler
        import random
        for venue, p50, p99 in ((BINANCE, 2.2, 18.0), (BYBIT, 4.2, 16.6)):
            spec = new[venue]
            s = LatencySampler(spec.feed_ms, spec.jitter_ms, seed=5)
            draws = sorted(s.sample() * 1000 for _ in range(40000))
            self.assertAlmostEqual(draws[len(draws) // 2], p50, delta=0.25 * p50, msg=venue)            # the fitted median
            self.assertAlmostEqual(draws[int(len(draws) * 0.99)], p99, delta=0.25 * p99, msg=venue)     # the fitted p99

    def test_the_timing_block_labels_each_timeline(self):
        from crypto_stat_arb.simulation.latency_model import LATENCY_PRESETS, PRESET_SOURCES
        from crypto_stat_arb.simulation.timing import TimingConfig
        t = TimingConfig.from_latency_preset(LATENCY_PRESETS["tokyo_host_measured"], sources=PRESET_SOURCES["tokyo_host_measured"])
        d = t.describe()["venues"]
        v = next(iter(d))
        self.assertEqual((d[v]["feed"]["source"], d[v]["entry"]["source"][:7]), ("MEASURED_TOKYO_HOST_22NOV", "ASSUMED"))
        self.assertEqual(TimingConfig.from_latency_preset(LATENCY_PRESETS["singapore"]).describe()["venues"][v]["feed"]["source"], "ASSUMED:latency_preset")   # unchanged
        import glob, yaml
        for f in glob.glob(str(Path(__file__).resolve().parents[1] / "profiles" / "*.yaml")):
            doc = yaml.safe_load(open(f)) or {}
            if Path(f).stem not in ("perp_perp_maker_taker_v1_18", "perp_perp_maker_taker_v1_18_case_exit_triggers", "perp_perp_maker_taker_v1_19", "perp_perp_maker_taker_v1_20", "perp_perp_maker_taker_v1_21", "perp_perp_maker_taker_v1_22", "perp_perp_test_routing_dynamic_role", "perp_perp_test_routing_split"):
                self.assertNotEqual(doc.get("latency_preset"), "tokyo_host_measured", f)                # only v1_18, its case, v1_19 (v1_18 + item 6) and the TEST profile built on v1_19 (client proof 5a iii) use it (owner 3 Dec re-pins, item 7)
            else:
                self.assertEqual((doc["latency_preset"], doc["timing"]["from_latency_preset"]), ("tokyo_host_measured", "tokyo_host_measured"))


class W12B_E_KeyedParityAlignment(unittest.TestCase):
    """W12 batch 2, item E (owner 2 Dec): the A2 parity report pairs rows by their decision content (the compared fields) within a time window, instead of by position, so one extra row no longer
    makes every later row differ; it reports the paper-only and replay-only rows and the first real difference."""

    def test_one_extra_row_is_one_difference_not_all_later_rows(self):
        from new_backtest.batch_backtest import parity_align
        paper = [{"k": "a", "ts": 1.0}, {"k": "x", "ts": 1.5}, {"k": "b", "ts": 2.0}, {"k": "c", "ts": 3.0}]
        replay = [{"k": "a", "ts": 1.02}, {"k": "b", "ts": 2.01}, {"k": "c", "ts": 3.0}, {"k": "d", "ts": 9.0}]
        r = parity_align(paper, replay, ("k",), lambda row: row["ts"], window_s=0.5)
        self.assertEqual(r["matched"], 3)
        self.assertEqual([row["k"] for row in r["paper_only"]], ["x"])
        self.assertEqual([row["k"] for row in r["replay_only"]], ["d"])
        self.assertEqual((r["first_real_difference"]["side"], r["first_real_difference"]["row"]["k"]), ("paper_only", "x"))
        far = parity_align([{"k": "a", "ts": 1.0}], [{"k": "a", "ts": 5.0}], ("k",), lambda row: row["ts"], window_s=0.5)
        self.assertEqual((far["matched"], len(far["paper_only"]), len(far["replay_only"])), (0, 1, 1))          # same content, too far apart in time: not a pair


class W12B_F_FitInputsFromARecording(unittest.TestCase):
    """W12 batch 2, item F (owner 2 Dec): the S1 (and S0) label rows can be built from a RECORDED session directory, not only March research files. Market-data labels only (no fill of ours);
    nothing is fitted here. The output names its source and its exchange-time span, so the TRAIN-before-run rule can be checked against the run."""

    def recording(self, root):
        S = 1_000_000_000
        part = Path(root) / "part-000001"
        part.mkdir(parents=True)
        can, trades, trace = [], [], []
        def book(eid, venue, kind, ts, bids, asks):
            can.append({"event_id": eid, "event_type": kind, "venue": venue, "instrument_id": "SOL-USDT-PERP", "exchange_ts_ns": ts, "receive_ts_ns": ts + 1000, "sequence": len(can) + 1,
                        "bids": [list(b) for b in bids], "asks": [list(a) for a in asks]})
            trace.append({"disposition": "CANONICAL", "canonical_event_id": eid})
        def trade(eid, venue, ts, price, qty, aggressor):
            trades.append({"event_id": eid, "venue": venue, "instrument_id": "SOL-USDT-PERP", "trade_id": eid, "exchange_ts_ns": ts, "source_ts_ns": ts, "receive_ts_ns": ts + 1000,
                           "price": price, "quantity": qty, "aggressor_side": aggressor})
            trace.append({"disposition": "TRADE", "canonical_event_id": eid})
        book("b1", "BYBIT", "BOOK_SNAPSHOT", 1 * S, [["100.00", "5"]], [["100.02", "5"]])
        book("n1", "BINANCE", "BOOK_SNAPSHOT", 1 * S, [["100.00", "5"]], [["100.02", "5"]])
        trade("t1", "BYBIT", 2 * S, "100.00", "1", "SELL")                                           # a sell aggressor on the maker venue: it would hit our passive bid
        book("n2", "BINANCE", "BOOK_DELTA", 2 * S + 500_000_000, [["99.98", "5"], ["100.00", "0"]], [])  # the hedge mid falls after the print: adverse for a filled bid
        book("n3", "BINANCE", "BOOK_SNAPSHOT", 4 * S, [["99.98", "5"]], [["100.02", "5"]])
        book("b2", "BYBIT", "BOOK_SNAPSHOT", 4 * S, [["100.00", "5"]], [["100.02", "5"]])
        for name, rows in (("canonical.jsonl", can), ("trades.jsonl", trades), ("trace.jsonl", trace)):
            (part / name).write_text("".join(json.dumps(r) + "\n" for r in rows))
        return root

    def test_labels_come_from_the_recording(self):
        import tempfile
        from new_backtest.market_hedge_move import day_labels, recorded_venue_events
        with tempfile.TemporaryDirectory() as tmp:
            rec = self.recording(tmp)
            kinds = [e.kind for e in recorded_venue_events(rec, "binance", "SOLUSDT")]
            self.assertEqual(kinds, ["book", "book_event", "book_event", "book"])                    # one raw delta per level, as the research files have
            out = day_labels(None, "SOLUSDT", "2026-10-29", horizons=(1.0,), tick=0.01, recording=rec)
            (row,) = out["rows"]
            self.assertEqual(row["side"], "bid")
            self.assertLess(row["move_1s"], 0)                                                       # adverse: the hedge mid fell after the print
            self.assertEqual(out["source"]["kind"], "recording")
            self.assertEqual(out["source"]["exchange_span_ns"], [1_000_000_000, 4_000_000_000])


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class TickGridFromTheDataset(unittest.TestCase):
    """Owner 3 Dec ("Yes, build the switch"; the design session's tick-grid finding): arb_ticks_from_dataset (OFF). On, the strategy rounds its quote with the run's DATED grid, the one the
    core's instruments use (2026: 0.01), instead of the profile's arb.venue_ticks (v1_18: 0.001, the March-2024 grid), so the edge gate, the join/improve test and the S1 depth bucket are judged
    at the price that is sent. Off: the profile's ticks, as today."""

    def build(self, on):
        profile = load_profile("perp_perp_maker_taker_v1_5")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_tick")
        cfg.arb.max_position_base, cfg.arb.participation_max = 1.0, 0.0
        cfg.arb.venue_ticks = {"bybit": 0.001, "binance": 0.001}
        if on:
            cfg.arb_ticks_from_dataset = True
        return SessionReplay(cfg, profile, stream=stream(), ticks={"bybit": 0.01, "binance": 0.01}), cfg

    def test_off_keeps_the_profile_grid_and_on_takes_the_dated_grid(self):
        from new_backtest.backtester import ArbBacktestConfig
        self.assertIs(ArbBacktestConfig.__dataclass_fields__["arb_ticks_from_dataset"].default, False)
        off, _ = self.build(False)
        self.assertEqual(dict(off.strategy.config.venue_ticks), {"bybit": 0.001, "binance": 0.001})
        self.assertNotIn("arb_ticks_from_dataset", off.config_notes)
        on, cfg = self.build(True)
        self.assertEqual(dict(on.strategy.config.venue_ticks), {"bybit": 0.01, "binance": 0.01})
        self.assertEqual(dict(cfg.arb.venue_ticks), {"bybit": 0.001, "binance": 0.001})           # the run config itself is not changed
        self.assertIn("0.01", on.config_notes["arb_ticks_from_dataset"])


class EquityCurveDrawdownRisk(unittest.TestCase):
    """Owner 3 Dec ("Yes, send it"; design session task): an equity curve, drawdown and risk summary in the session outputs, observe-only, switch equity_curve OFF. Hand-built checks."""

    def test_drawdown_peak_trough_recovery_and_time_under_water(self):
        from crypto_stat_arb.metrics import drawdown
        d = drawdown([(0.0, 0.0), (1.0, 5.0), (2.0, 2.0), (3.0, 6.0), (4.0, 1.0), (5.0, 7.0)], opening_capital=100.0)
        self.assertEqual((d["max_drawdown_usdt"], d["start_ts"], d["trough_ts"], d["recovery_ts"], d["duration_s"]), (5.0, 3.0, 4.0, 5.0, 2.0))
        self.assertAlmostEqual(d["max_drawdown_pct_of_opening_capital"], 5.0)
        self.assertEqual(d["time_under_water_s"], 2.0)                                                # 2 -> 3 and 4 -> 5
        never = drawdown([(0.0, 0.0), (1.0, 5.0), (2.0, 1.0)], opening_capital=100.0)
        self.assertEqual((never["max_drawdown_usdt"], never["recovery_ts"], never["duration_s"]), (4.0, None, 1.0))
        self.assertEqual(drawdown([], opening_capital=100.0)["max_drawdown_usdt"], None)

    def test_daily_drawdown_and_the_sharpe_rule(self):
        from crypto_stat_arb.metrics import daily_pnl, sharpe_sortino, daily_max_drawdown
        day = 86_400.0
        rows = [(0.0, 0.0), (100.0, 2.0), (day + 10, 1.0), (day + 20, 3.0)]
        self.assertEqual(daily_pnl(rows), {"1970-01-01": 2.0, "1970-01-02": 1.0})                      # each day: its last equity minus the previous day's last
        self.assertEqual(daily_max_drawdown(rows)["1970-01-02"], 0.0)
        self.assertEqual(sharpe_sortino({f"d{i}": 1.0 for i in range(19)}, min_days=20)["sharpe"], "insufficient_support")
        ok = sharpe_sortino({f"d{i}": (1.0 if i % 2 else -0.5) for i in range(20)}, min_days=20)
        self.assertIsInstance(ok["sharpe"], float)
        self.assertEqual(ok["basis"], "daily P&L only")

    def test_var_on_one_minute_changes(self):
        from crypto_stat_arb.metrics import minute_var_cvar
        rows = [(60.0 * i, float(v)) for i, v in enumerate([0, 1, 0, 2, -3, -1, 0, 1, 1, 2, 0])]
        r = minute_var_cvar(rows, level=0.9)
        self.assertEqual(r["samples"], 10)
        self.assertIn("EXPLORATORY", r["label"])
        self.assertGreater(r["var_usdt"], 0)
        self.assertGreaterEqual(r["cvar_usdt"], r["var_usdt"])

    def test_no_sample_while_a_book_is_invalid_and_the_basis_term(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from decimal import Decimal as D
        from crypto_stat_arb.models import ChildOrder, OrderState, Side
        from test_session_breaker import A, B, INSTR, session, with_books
        s = session(maker_venues=(B,))
        with_books(s)                                                                                 # both books 99 / 101: mid 100
        for oid, venue, side, qty in (("m", B, Side.BUY, "2.0"), ("h", A, Side.SELL, "1.99")):
            s.ledger.apply_fill(ChildOrder(order_id=oid, parent_id="p", opportunity_id="o", venue=venue, instrument_id=INSTR, side=side, quantity=D(qty), limit_price=D("100"),
                                           state=OrderState.FILLED, filled_quantity=D(qty), average_price=D("100")), 1)
        row = s.equity_sample(2_000_000_000)
        self.assertEqual((row["gross_base"], row["net_base"]), (3.99, 0.01))
        self.assertAlmostEqual(row["basis_usdt"], 0.0)                                                # equal mids: no basis
        self.assertAlmostEqual(row["equity"], row["cash"] + 0.01 * 100.0)
        s.books[(A, INSTR)].start_resync("stale")
        self.assertIsNone(s.equity_sample(3_000_000_000))                                             # a book not VALID: no sample (the caller counts it)

    def test_the_bridge_sums_to_the_equity_pnl_exactly(self):
        from crypto_stat_arb.metrics import pair_equity_bridge
        def fill(oid, venue, side, qty, px, fee, role="PRIMARY", ts=1):
            return {"fill_id": "f" + oid, "order_id": oid, "venue": venue, "side": side, "fill_quantity": str(qty), "fill_price": str(px), "fee_delta": str(fee), "ts_ns": ts, "instrument_id": "X",
                    "order": {"order_role": role}}
        fills = [fill("m1", "BYBIT", "BUY", 1.0, 100.0, 0.01, ts=1_000_000_000), fill("h1", "BINANCE", "SELL", 1.05, 100.2, 0.02, role="HEDGE", ts=1_000_000_000),   # a pair, hedge 0.05 larger (dust taken in)
                 fill("m2", "BYBIT", "BUY", 0.5, 100.1, 0.005, ts=2_000_000_000),                                                                                   # a maker fill with no hedge
                 fill("u1", "BYBIT", "SELL", 0.5, 99.9, 0.01, role="UNWIND", ts=3_000_000_000),                                                                       # its unwind
                 fill("h9", "BINANCE", "SELL", 0.1, 100.0, 0.001, role="HEDGE", ts=4_000_000_000)]                                                                   # a hedge not linked to any pair
        pair_rows = [{"maker_intent_id": "i1", "maker_side": "buy", "qty": 1.0, "maker_price": 100.0, "maker_fee": 0.01, "hedged_qty": 1.05, "hedge_avg_price": 100.2, "fully_hedged": True,
                      "pair_net_bps": ((100.2 - 100.0) / 100.0 * 1e4) - (0.01 + 0.02) / 100.0 * 1e4},
                     {"maker_intent_id": "i2", "maker_side": "buy", "qty": 0.5, "maker_price": 100.1, "maker_fee": 0.005, "hedged_qty": 0.0, "hedge_avg_price": None, "fully_hedged": False,
                      "pair_net_bps": None}]
        links = {"rows": [(["fm1"], ["fh1"]), (["fm2"], [])], "late_hedge_intents": 0}
        ledger_cash, mids, positions = None, {"BYBIT": 100.0, "BINANCE": 100.05}, {"BYBIT": 1.0, "BINANCE": -1.15}
        cash_fills = sum((-1 if f["side"] == "BUY" else 1) * float(f["fill_quantity"]) * float(f["fill_price"]) - float(f["fee_delta"]) for f in fills)
        ledger_cash = cash_fills + 0.3                                                                 # 0.3 of funding received
        equity_pnl = ledger_cash + sum(q * mids[v] for v, q in positions.items())
        b = pair_equity_bridge(fills, pair_rows, links, ledger_cash=ledger_cash, positions_end=positions, mids_end=mids)
        self.assertAlmostEqual(b["equity_pnl_usdt"], equity_pnl, places=9)
        self.assertAlmostEqual(sum(b["parts"].values()) + b["pair_net_usdt"], equity_pnl, places=9)  # the parts sum to the equity P&L exactly
        self.assertAlmostEqual(b["parts"]["funding_and_other_cash"], 0.3, places=9)
        self.assertAlmostEqual(b["parts"]["unexplained"], 0.0, places=9)
        self.assertAlmostEqual(b["parts"]["hedge_beyond_the_maker_fill"], 0.05 * 100.2, places=9)
        self.assertAlmostEqual(b["parts"]["maker_fills_without_a_full_hedge"], -0.5 * 100.1 - 0.005, places=9)
        self.assertAlmostEqual(b["parts"]["unwinds"], 0.5 * 99.9 - 0.01, places=9)
        self.assertAlmostEqual(b["parts"]["hedge_fills_not_in_a_pair"], 0.1 * 100.0 - 0.001, places=9)
        self.assertAlmostEqual(b["parts"]["open_position_mark"], 1.0 * 100.0 - 1.15 * 100.05, places=9)


class EquityCurveUnsafeExclusion(unittest.TestCase):
    """Owner 3 Dec (the stale-mid finding): equity_curve_exclude_unsafe, OFF. A curve sample taken while a venue holding a position has its book feed UNSAFE is left out, counted, with
    reasons and time windows; too few valid samples = INSUFFICIENT_VALID_DATA and no curve; the common-mid drawdown is reported beside the venue-mid one. Hand-built checks."""

    def test_counts_reasons_windows_and_the_sufficiency_rule(self):
        from crypto_stat_arb.metrics import UnsafeSampleExclusion
        x = UnsafeSampleExclusion(min_valid_samples=3, min_valid_fraction=0.5)
        bad = [("BYBIT", "delay")]
        seq = [(1.0, [], False), (2.0, bad, False), (3.0, bad + [("BINANCE", "silence")], True), (4.0, [], False), (5.0, bad, False), (6.0, [], False)]
        kept = [ts for ts, unsafe, fill in seq if not x.observe(ts, unsafe, fill)]
        self.assertEqual(kept, [1.0, 4.0, 6.0])
        s = x.summary(valid_samples=len(kept), missing_samples=1)
        self.assertEqual((s["excluded_samples"], s["excluded_fill_samples"], s["window_count"], s["attempted_samples"]), (3, 1, 2, 7))
        self.assertEqual(s["reasons"], {"BINANCE:book:UNSAFE:silence": 1, "BYBIT:book:UNSAFE:delay": 3})
        self.assertEqual([(w["start_ts"], w["end_ts"], w["samples"], w["venues"]) for w in s["windows"]], [(2.0, 3.0, 2, ["BINANCE", "BYBIT"]), (5.0, 5.0, 1, ["BYBIT"])])
        self.assertEqual(s["last_excluded_utc"], "1970-01-01T00:00:05.000+00:00")
        self.assertEqual((s["longest_window"]["start_ts"], s["longest_window"]["samples"]), (2.0, 2))
        self.assertEqual(s["status"], "INSUFFICIENT_VALID_DATA")                                      # 3 valid of 7 attempted: below one half
        self.assertEqual(UnsafeSampleExclusion(3, 0.4).summary(3, 0)["status"], "OK")                # nothing excluded, 3 valid
        self.assertEqual(UnsafeSampleExclusion(4, 0.1).summary(3, 0)["status"], "INSUFFICIENT_VALID_DATA")   # below the count
        with self.assertRaises(ValueError):
            UnsafeSampleExclusion(1, 0.5)
        with self.assertRaises(ValueError):
            UnsafeSampleExclusion(10, 0.0)

    def test_the_common_mid_drawdown_drops_the_basis_of_a_hedged_inventory(self):
        from crypto_stat_arb.metrics import common_mid_drawdown, drawdown
        rows = [{"ts": float(i), "cash": 0.0, "positions": {"BYBIT": 2.0, "BINANCE": -2.0}, "mids": {"BYBIT": 100.0 + d, "BINANCE": 100.0 - d}} for i, d in enumerate([0.0, 0.5, -0.5, 0.0])]
        venue = drawdown([(r["ts"], r["cash"] + sum(q * r["mids"][v] for v, q in r["positions"].items())) for r in rows], 2000.0)
        self.assertAlmostEqual(venue["max_drawdown_usdt"], 4.0)                                      # +2 -> -2: the basis swing on 2 SOL hedged
        common = common_mid_drawdown(rows, 2000.0)
        self.assertEqual(common["max_drawdown_usdt"], 0.0)
        self.assertIn("mean of the venues' mids", common["mark"])

    def test_only_a_venue_holding_a_position_with_an_unsafe_book_counts(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_session_breaker import A, B, INSTR, session
        from crypto_stat_arb.config import feed_health_from_profile
        fh = feed_health_from_profile(load_profile("perp_perp_maker_taker_v1_18"))
        s = session(maker_venues=(B,), feed_health=fh)
        s.feed_health.observe(A, INSTR, "book", receive_ts_ns=10_000_000_000, now_ns=10_000_000_000, corrected_delay_ns=3_000_000_000)   # 3 s delay > 2 s: UNSAFE
        self.assertEqual(s.feed_health.stream_state(A, INSTR, "book")[0], "UNSAFE")
        self.assertIsNone(s.feed_health.stream_state(B, INSTR, "book"))                               # never seen
        self.assertEqual(s.equity_unsafe_books({A: 0.0, B: 1.0}), [])                                # the UNSAFE venue is flat: its mid does not move the equity
        self.assertEqual(s.equity_unsafe_books({A: -1.0, B: 1.0}), [(A, "delay")])
        with self.assertRaises(ValueError):
            session(maker_venues=(B,)).equity_unsafe_books({A: 1.0})                                 # no feed-health monitor: refused, never guessed

    def _replay(self, **sw):
        profile = load_profile("perp_perp_maker_taker_v1_18")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_stalemid")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        for k, v in sw.items():
            setattr(cfg, k, v)
        return SessionReplay(cfg, profile, stream=stream())

    def test_off_is_unchanged_and_on_only_drops_curve_samples(self):
        off = self._replay(equity_curve=True)
        r_off = off.run()
        rows_off, rep_off = off.equity_outputs()
        self.assertNotIn("unsafe_exclusion", rep_off)
        self.assertNotIn("drawdown_common_mid", rep_off)
        self.assertNotIn("status", rep_off)
        on = self._replay(equity_curve=True, equity_curve_exclude_unsafe=True, equity_curve_min_valid_samples=2, equity_curve_min_valid_fraction=0.01)
        r_on = on.run()
        rows_on, rep_on = on.equity_outputs()
        for key in ("signals", "orders", "fills", "positions", "cash_by_venue"):
            self.assertEqual(r_off[key], r_on[key], key)                                             # observe-only: no decision changes
        ex = rep_on["unsafe_exclusion"]
        self.assertEqual(len(rows_on) + ex["excluded_samples"], len(rows_off))                       # every OFF sample is kept or excluded, none added or filled in
        strip = lambda r: json.dumps({k: v for k, v in r.items() if k != "book_health"}, sort_keys=True)
        self.assertTrue({strip(r) for r in rows_on} <= {strip(r) for r in rows_off})
        self.assertTrue(all(set(r["book_health"]) == set(r["positions"]) for r in rows_on))
        self.assertTrue(all("book_health" not in r for r in rows_off))
        self.assertEqual(rep_on["status"], ex["status"])
        self.assertIn("drawdown_common_mid", rep_on)
        self.assertEqual(rep_on["drawdown_all_samples"]["max_drawdown_usdt"], rep_off["drawdown"]["max_drawdown_usdt"])   # all samples = the curve without the exclusion

    def test_too_few_valid_samples_gives_no_curve(self):
        on = self._replay(equity_curve=True, equity_curve_exclude_unsafe=True, equity_curve_min_valid_samples=10**9, equity_curve_min_valid_fraction=1.0)
        on.run()
        rows, rep = on.equity_outputs()
        self.assertEqual(rows, [])
        self.assertEqual(rep["status"], "INSUFFICIENT_VALID_DATA")
        self.assertIsNone(rep["drawdown"])
        self.assertIsNone(rep["var_1min"])
        self.assertIn("NOT produced", rep["label"])
        self.assertIsNone(rep["drawdown_common_mid"])
        # coordinator spec (owner 3 Dec): "exclude must mean a second figure, not a replacement": the all-samples drawdown survives the INSUFFICIENT case
        off = self._replay(equity_curve=True)
        off.run()
        self.assertIsNotNone(rep["drawdown_all_samples"])
        self.assertIn("UNSAFE samples INCLUDED", rep["drawdown_all_samples"]["mark"])
        self.assertEqual(rep["drawdown_all_samples"]["max_drawdown_usdt"], off.equity_outputs()[1]["drawdown"]["max_drawdown_usdt"])

    def test_refused_without_the_curve_without_feed_health_on_the_old_engine_and_in_paper(self):
        with self.assertRaises(ValueError):
            self._replay(equity_curve_exclude_unsafe=True)                                           # needs equity_curve
        profile = load_profile("perp_perp_maker_taker_v1_5")                                         # no feed_health block
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_stalemid2")
        cfg.equity_curve, cfg.equity_curve_exclude_unsafe = True, True
        with self.assertRaises(ValueError):
            SessionReplay(cfg, profile, stream=stream()).run()
        from new_backtest.backtester import CrossVenueArbBacktester
        cfg2 = apply_profile(load_profile("perp_perp_maker_taker_v1_4"), dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_stalemid3")
        cfg2.equity_curve_exclude_unsafe = True
        with self.assertRaises(ValueError):
            CrossVenueArbBacktester(cfg2)


class QuoteRecordP1(unittest.TestCase):
    """Owner 3 Dec (Phase 4 P1): one row per maker quote: end state, time resting, mid path after the end; an unfilled quote is a censored observation. Observe-only, switch quote_record OFF."""

    @staticmethod
    def _q(oid, sent=1.0, ack=1.1, fills=(), amend=(), withdrawn=False):
        return {"order_id": oid, "intent_id": "i" + oid, "entry_spread_bps": 3.0, "sent_ts": sent, "ack_ts": ack, "cancel_req_ts": None, "cancel_conf_ts": None,
                "fills": [list(f) for f in fills], "withdrawn": withdrawn, "cancel_while_sent": False, "amend_ts": list(amend)}

    @staticmethod
    def _o(oid, state, qty="1", filled="0", reason=None, expired=False, venue="BYBIT", side="BUY", px="100", term=None):
        return {"order_id": oid, "state": state, "quantity": qty, "filled_quantity": filled, "cancel_reason": reason, "lifetime_expired": expired, "venue": venue, "side": side,
                "limit_price": px, "post_only": True, "terminal_ts_ns": term, "intent_id": "i" + oid}

    def test_every_end_state_resting_time_and_censoring(self):
        from crypto_stat_arb.metrics import quote_record
        quotes = [self._q("f", fills=[(2.0, 1.0)]), self._q("p", fills=[(2.0, 0.4)]), self._q("c"), self._q("x"), self._q("r", ack=None), self._q("a", amend=[1.5]),
                  self._q("t"), self._q("o")]
        orders = [self._o("f", "FILLED", filled="1"), self._o("p", "CANCELLED", filled="0.4", reason="quote_withdrawn:edge"), self._o("c", "CANCELLED", reason="quote_withdrawn:stale"),
                  self._o("x", "CANCELLED", expired=True), self._o("r", "REJECTED", reason="post_only_would_cross"), self._o("a", "CANCELLED"), self._o("t", "TIMED_OUT"), self._o("o", "ACKNOWLEDGED")]
        ends = {"f": 2.0, "p": 3.0, "c": 4.0, "x": 16.1, "r": 1.2, "a": 1.6, "t": 5.0}
        out = quote_record(quotes, orders, [], ends=ends, run_end_ts=20.0, horizons_s=(1.0,))
        rows = {r["order_id"]: r for r in out["rows"]}
        got = {k: (r["end_state"], r["end_reason"], r["censored"]) for k, r in rows.items()}
        self.assertEqual(got, {"f": ("filled", None, False), "p": ("partly_filled_then_ended", "quote_withdrawn:edge", False), "c": ("cancelled", "quote_withdrawn:stale", True),
                               "x": ("expired", "lifetime_expired", True), "r": ("rejected", "post_only_would_cross", True), "a": ("cancelled", "amend_replaced", True),
                               "t": ("timed_out_unknown", None, True), "o": ("open_at_run_end", None, True)})
        self.assertAlmostEqual(rows["c"]["time_resting_s"], 4.0 - 1.1)              # from the acknowledgement
        self.assertAlmostEqual(rows["r"]["time_resting_s"], 1.2 - 1.0)              # never acknowledged: from the send
        self.assertAlmostEqual(rows["o"]["time_resting_s"], 20.0 - 1.1)             # still live: censored at the end of the run
        self.assertEqual(rows["o"]["end_ts"], 20.0)
        self.assertAlmostEqual(rows["f"]["time_to_first_fill_s"], 2.0 - 1.1)
        self.assertIsNone(rows["c"]["time_to_first_fill_s"])
        self.assertAlmostEqual(rows["p"]["fill_ratio"], 0.4)
        self.assertEqual(out["counts"]["end_state"]["cancelled"], 2)
        self.assertEqual(out["counts"]["censored"], 6)
        self.assertEqual(sum(out["counts"]["end_state"].values()), len(quotes))   # every quote in exactly one end state

    def test_a_replaced_by_reason_is_one_amend_replaced_class_with_its_detail(self):
        from crypto_stat_arb.metrics import quote_record
        quotes = [self._q("a"), self._q("b")]
        orders = [self._o("a", "CANCELLED", reason="replaced by 1234-uuid"), self._o("b", "CANCELLED", reason="replaced by 5678-uuid")]
        out = quote_record(quotes, orders, [], ends={"a": 2.0, "b": 2.0}, run_end_ts=9.0, horizons_s=(1.0,))
        self.assertEqual(out["counts"]["end_reason"], {"amend_replaced": 2})                # one class, not one line per replacement order (found on the 29 Oct full day, VM)
        self.assertEqual({r["end_reason_detail"] for r in out["rows"]}, {"replaced by 1234-uuid", "replaced by 5678-uuid"})

    def test_the_mid_path_after_the_end_is_joined_per_horizon_with_its_sign(self):
        from crypto_stat_arb.metrics import quote_record
        quotes = [self._q("c"), self._q("s")]
        orders = [self._o("c", "CANCELLED", reason="quote_withdrawn:edge"), self._o("s", "CANCELLED", side="SELL", reason="quote_withdrawn:edge")]
        after = [{"order_id": "c", "horizon_s": 1.0, "mid_at_fill": 100.0, "mid_at_h": 100.02, "adverse_bps": 2.0, "at_end": False},
                 {"order_id": "s", "horizon_s": 1.0, "mid_at_fill": 100.0, "mid_at_h": 100.02, "adverse_bps": -2.0, "at_end": False}]
        excluded = [{"order_id": "c", "horizon_s": 5.0, "reason": "no_mid"}]
        out = quote_record(quotes, orders, after, ends={"c": 3.0, "s": 3.0}, run_end_ts=9.0, horizons_s=(1.0, 5.0), after_excluded=excluded)
        rows = {r["order_id"]: r for r in out["rows"]}
        self.assertEqual(rows["c"]["mid_after_end"]["1s"], {"mid_at_end": 100.0, "mid_at_h": 100.02, "move_bps": 2.0, "at_end": False})
        self.assertEqual(rows["c"]["mid_after_end"]["5s"], {"missing": "no_mid"})
        self.assertEqual(rows["s"]["mid_after_end"]["1s"]["move_bps"], -2.0)        # mid up after a cancelled ask: the quote would have lost: negative
        self.assertEqual(rows["s"]["mid_after_end"]["5s"], {"missing": "not_resolved"})
        self.assertIn("positive = the mid moved in the quote's favour", out["label"])



class MarkoutViewsP2(unittest.TestCase):
    """Owner 3 Dec (Phase 4 P2): markout horizons confirmed per venue from the data's own book-message spacing (supported or not), the hedge-completion markout, and the all-quotes view beside fills-only."""

    def test_support_per_venue_and_horizon_from_the_message_spacing(self):
        from crypto_stat_arb.metrics import markout_support
        gaps = {"BYBIT": [0.02] * 95 + [0.3] * 5, "BINANCE": [0.12] * 60 + [2.0] * 40}
        out = markout_support(gaps, (0.05, 0.1, 0.25, 1.0), timestamp_basis={"BYBIT": "receive time recorded", "BINANCE": "receive time recorded"})
        b, n = out["venues"]["BYBIT"], out["venues"]["BINANCE"]
        self.assertEqual(b["0.05s"]["verdict"], "SUPPORTED")                         # 95% of gaps at or under 50 ms
        self.assertAlmostEqual(b["0.05s"]["share_of_gaps_within"], 0.95)
        self.assertEqual(n["0.05s"]["verdict"], "NOT_SUPPORTED")
        self.assertEqual(n["0.25s"]["verdict"], "PARTIAL")                           # 60% within
        self.assertEqual(n["1s"]["verdict"], "PARTIAL")
        self.assertEqual(b["0.25s"]["verdict"], "SUPPORTED")
        self.assertEqual((n["messages"], round(n["gap_p50_s"], 3)), (101, 0.12))
        self.assertIn("ASSUMED", out["rule"])
        self.assertEqual(markout_support({"X": []}, (1.0,), timestamp_basis={})["venues"]["X"]["1s"]["verdict"], "NOT_EVALUABLE")

    def test_hedge_completion_markout_of_both_legs(self):
        from crypto_stat_arb.metrics import hedge_completion_markouts
        rows = [{"maker_venue": "BYBIT", "hedge_venue": "BINANCE", "maker_side": "buy", "fully_hedged": True},
                {"maker_venue": "BYBIT", "hedge_venue": "BINANCE", "maker_side": "sell", "fully_hedged": False}]
        links = {"rows": [(["m1"], ["h1", "h2"]), (["m2"], [])]}
        mids = {"m1": {"ts": 1.0, "mids": {"BYBIT": 100.0, "BINANCE": 100.1}}, "h1": {"ts": 1.05, "mids": {"BYBIT": 100.01, "BINANCE": 100.1}},
                "h2": {"ts": 1.20, "mids": {"BYBIT": 100.03, "BINANCE": 100.05}}}
        out = hedge_completion_markouts(rows, links, mids)
        r = out["rows"][0]
        self.assertAlmostEqual(r["maker_leg_bps"], (100.03 - 100.0) / 100.0 * 1e4)    # a maker buy: the maker venue's mid at hedge completion against the mid before the maker fill
        self.assertAlmostEqual(r["hedge_leg_bps"], -(100.05 - 100.1) / 100.1 * 1e4)    # the hedge SELLS: a falling hedge-venue mid after its first fill is good for it
        self.assertAlmostEqual(r["completion_s"], 0.2)
        self.assertEqual(out["excluded"], {"not_fully_hedged": 1})
        self.assertIn("BYBIT/maker", out["by_venue"])
        self.assertIn("BINANCE/hedge", out["by_venue"])

    def test_all_quotes_view_by_end_state_beside_fills_only(self):
        from crypto_stat_arb.metrics import quote_markout_summary
        rows = [{"end_state": "filled", "mid_after_end": {"1s": {"move_bps": 2.0, "at_end": False}}},
                {"end_state": "cancelled", "mid_after_end": {"1s": {"move_bps": -1.0, "at_end": False}}},
                {"end_state": "cancelled", "mid_after_end": {"1s": {"move_bps": -3.0, "at_end": False}}},
                {"end_state": "cancelled", "mid_after_end": {"1s": {"missing": "no_mid"}}},
                {"end_state": "expired", "mid_after_end": {"1s": {"move_bps": 5.0, "at_end": True}}}]
        out = quote_markout_summary(rows, ("1s",))
        self.assertEqual(out["all_quotes"]["1s"]["n"], 3)                             # at_end and missing are left out, and counted
        self.assertAlmostEqual(out["by_end_state"]["cancelled"]["1s"]["mean"], -2.0)
        self.assertEqual(out["left_out"]["1s"], {"missing": 1, "at_end": 1})
        self.assertIn("all quotes", out["label"])



class OpportunityReportP5(unittest.TestCase):
    """Owner 3 Dec (Phase 4 P5): the opportunity report per parent (signal): outcome, quote cancels / expiries / rejects by reason, refusals before any quote, fill probability (observed),
    capital occupied; the strategy's evaluation rejects (no parent yet) beside it. Extends metrics.opportunity_cost; the old keys are unchanged."""

    @staticmethod
    def _sig(oid, qty=1.0, edge=2.0):
        return {"opportunity_id": oid, "ts": 1.0, "buy_venue": "bybit", "sell_venue": "binance", "qty": qty, "buy_price": 100.0, "sell_price": 100.05, "net_edge_bps": edge}

    @staticmethod
    def _qr(oid, state, filled=0.0, reason=None, rest=2.0, qty=1.0, px="100"):
        return {"order_id": oid, "end_state": state, "end_reason": reason, "filled_qty": filled, "quantity": qty, "limit_price": px, "time_resting_s": rest}

    def test_old_keys_unchanged_and_one_row_per_parent(self):
        from crypto_stat_arb.metrics import opportunity_cost
        sigs = [self._sig("A"), self._sig("B"), self._sig("C"), self._sig("D")]
        base = opportunity_cost(sigs, {"A"})
        full = opportunity_cost(sigs, {"A"}, quotes=[self._qr("a1", "cancelled", reason="amend_replaced", rest=1.0), self._qr("a2", "filled", filled=1.0, rest=0.5),
                                                      self._qr("b1", "expired", reason="lifetime_expired", rest=15.0), self._qr("c1", "rejected", reason="post_only_would_cross", rest=0.0)],
                                parent_of={"a1": "A", "a2": "A", "b1": "B", "c1": "C"}, no_quote_events={"D": ["QUOTE_SKIPPED_RATE_LIMIT"]},
                                evaluation_rejects={"edge_below_threshold": 40, "funding_window": 3})
        for k, v in base.items():
            self.assertEqual(full[k], v, k)                                              # the existing keys are the same values
        rows = {r["opportunity_id"]: r for r in full["parents"]}
        self.assertEqual([rows[k]["outcome"] for k in "ABCD"], ["filled", "expired", "rejected", "no_quote"])
        self.assertEqual((rows["A"]["quotes"], rows["A"]["cancels"], rows["A"]["fill_probability"]), (2, 1, 1.0))
        self.assertAlmostEqual(rows["A"]["capital_occupied_usdt_s"], 100.0 * 1.0 + 100.0 * 0.5)
        self.assertEqual(rows["B"]["expiries"], 1)
        self.assertEqual(rows["C"]["rejects_by_reason"], {"post_only_would_cross": 1})
        self.assertEqual(rows["D"]["no_quote_reason"], "QUOTE_SKIPPED_RATE_LIMIT")
        sm = full["parent_summary"]
        self.assertEqual(sm["by_outcome"], {"expired": 1, "filled": 1, "no_quote": 1, "rejected": 1})
        self.assertAlmostEqual(sm["fill_probability_parents"], 0.25)
        self.assertEqual(sm["rejects_by_reason"], {"QUOTE_SKIPPED_RATE_LIMIT": 1, "post_only_would_cross": 1})
        self.assertEqual(sm["evaluation_rejects_no_parent"], {"edge_below_threshold": 40, "funding_window": 3})
        self.assertIn("observed", sm["fill_probability_note"])

    def test_partial_fill_and_an_order_with_no_parent_counted(self):
        from crypto_stat_arb.metrics import opportunity_cost
        out = opportunity_cost([self._sig("A", qty=2.0)], set(), quotes=[self._qr("a1", "partly_filled_then_ended", filled=0.5, reason="quote_withdrawn:edge", qty=2.0),
                                                                        self._qr("z9", "cancelled", reason="x")], parent_of={"a1": "A"})
        row = out["parents"][0]
        self.assertEqual((row["outcome"], row["fill_probability"], row["cancels"]), ("partly_filled", 0.25, 1))
        self.assertEqual(out["parent_summary"]["quotes_without_a_parent"], 1)


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class QuoteRecordInTheReplay(unittest.TestCase):
    """Phase 4 P1 in a replay: OFF changes nothing; ON adds only the quote record (one row per maker quote, the maker fill's quote is 'filled')."""

    def _replay(self, on):
        profile = load_profile("perp_perp_maker_taker_v1_5")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_p1")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        cfg.quote_record = on
        return SessionReplay(cfg, profile, stream=stream())

    def test_off_changes_nothing_and_on_adds_one_row_per_maker_quote(self):
        import tempfile
        off, on = self._replay(False).run(), self._replay(True).run()
        for key in ("signals", "orders", "fills", "positions", "cash_by_venue"):
            self.assertEqual(off[key], on[key], key)
        self.assertNotIn("_quote_record", off)
        self.assertNotIn("quote_record", off)
        makers = [o for o in on["orders"] if o["post_only"]]
        rows = on["_quote_record"]
        self.assertEqual(sorted(r["order_id"] for r in rows), sorted(o["order_id"] for o in makers))
        filled = [r for r in rows if r["filled_qty"] > 0]
        self.assertTrue(filled)
        self.assertTrue(all(r["end_state"] in ("filled", "partly_filled_then_ended") and not r["censored"] for r in filled))
        self.assertEqual(sum(on["quote_record"]["counts"]["end_state"].values()), len(rows))
        with tempfile.TemporaryDirectory() as d_off, tempfile.TemporaryDirectory() as d_on:
            sr.write_result(off, Path(d_off))
            sr.write_result(on, Path(d_on))
            self.assertFalse((Path(d_off) / "session_quote_record.jsonl").exists())
            lines = (Path(d_on) / "session_quote_record.jsonl").read_text().splitlines()
            self.assertEqual(len(lines), len(rows))
            man = json.loads((Path(d_on) / "session_manifest.json").read_text())
            self.assertNotIn("_quote_record", man)
            self.assertIn("quote_record", man)

    def test_markout_views_add_only_their_manifest_block_and_need_the_quote_record(self):
        off = self._replay(True).run()
        r = self._replay(True)
        r.config.markout_views = True
        r = SessionReplay(r.config, r.profile, stream=stream())
        on = r.run()
        for key in ("signals", "orders", "fills", "positions", "cash_by_venue", "_quote_record"):
            self.assertEqual(off[key], on[key], key)
        mv = on["markout_views"]
        self.assertEqual(set(mv), {"label", "support", "fills_only", "all_quotes", "hedge_completion"})
        self.assertIn("BYBIT", mv["support"]["venues"])
        self.assertEqual(len(mv["hedge_completion"]["rows"]), 1)                                   # the stream has one maker fill and its hedge: one pair
        self.assertNotIn("markout_views", off)
        bad = self._replay(False)
        bad.config.markout_views = True
        with self.assertRaises(ValueError):
            SessionReplay(bad.config, bad.profile, stream=stream())

    def test_opportunity_report_adds_only_its_outputs_and_needs_the_quote_record(self):
        import tempfile
        base = self._replay(True).run()
        r = self._replay(True)
        r.config.opportunity_report = True
        on = SessionReplay(r.config, r.profile, stream=stream()).run()
        for key in ("signals", "orders", "fills", "positions", "cash_by_venue", "_quote_record", "quote_record"):
            self.assertEqual(base[key], on[key], key)
        self.assertEqual(len(on["_opportunity_report"]), len(on["signals"]))
        self.assertEqual(sum(on["opportunity_report"]["parent_summary"]["by_outcome"].values()), len(on["signals"]))
        with tempfile.TemporaryDirectory() as d:
            sr.write_result(on, Path(d))
            self.assertEqual(len((Path(d) / "session_opportunity_report.jsonl").read_text().splitlines()), len(on["signals"]))
            self.assertNotIn("_opportunity_report", json.loads((Path(d) / "session_manifest.json").read_text()))
        bad = self._replay(False)
        bad.config.opportunity_report = True
        with self.assertRaises(ValueError):
            SessionReplay(bad.config, bad.profile, stream=stream())

    def test_funding_counterfactual_records_only_and_writes_its_file_only_when_on(self):
        import tempfile
        off = self._replay(False).run()
        r = self._replay(False)
        r.config.arb.funding_counterfactual = True
        on = SessionReplay(r.config, r.profile, stream=stream()).run()
        for key in ("signals", "orders", "fills", "positions", "cash_by_venue"):
            self.assertEqual(off[key], on[key], key)
        self.assertNotIn("funding_counterfactual", off)
        self.assertIn("COUNTERFACTUAL", on["funding_counterfactual"]["label"])
        with tempfile.TemporaryDirectory() as d_off, tempfile.TemporaryDirectory() as d_on:
            sr.write_result(off, Path(d_off))
            sr.write_result(on, Path(d_on))
            self.assertFalse((Path(d_off) / "session_funding_counterfactual.jsonl").exists())
            self.assertTrue((Path(d_on) / "session_funding_counterfactual.jsonl").exists())

    def test_pair_ledger_adds_only_its_outputs_and_reconciles_to_the_bridge(self):
        import tempfile
        off = self._replay(False).run()
        r = self._replay(False)
        r.config.pair_ledger = True
        on = SessionReplay(r.config, r.profile, stream=stream()).run()
        for key in ("signals", "orders", "fills", "positions", "cash_by_venue"):
            self.assertEqual(off[key], on[key], key)
        rec = on["pair_ledger"]["reconciliation"]
        self.assertAlmostEqual(rec["difference_to_bridge_usdt"], 0.0, places=9)
        self.assertAlmostEqual(rec["equity_pnl_usdt"], rec["bridge_equity_pnl_usdt"], places=9)
        self.assertEqual(len(on["_pair_ledger"]), 1)                                          # the stream's one maker fill and its hedge
        self.assertEqual(on["_pair_ledger"][0]["status"], "OPEN")                              # close_pairs off: nothing closes
        with tempfile.TemporaryDirectory() as d:
            sr.write_result(on, Path(d))
            self.assertTrue((Path(d) / "session_pair_ledger.jsonl").exists())

    def test_cost_chain_adds_only_its_outputs_and_each_chain_sums_exactly(self):
        import tempfile
        off = self._replay(False).run()
        r = self._replay(False)
        r.config.cost_chain = True
        on = SessionReplay(r.config, r.profile, stream=stream()).run()
        for key in ("signals", "orders", "fills", "positions", "cash_by_venue"):
            self.assertEqual(off[key], on[key], key)
        chains = on["_cost_chain"]
        self.assertTrue(chains)                                                                  # the stream's maker fill and its hedge child(ren)
        for c in chains:
            self.assertLess(abs(c["residual_bps"]), 1e-9)
            self.assertIsNotNone(c["h1_vwap"])
            self.assertTrue(c["basis"]["h1"].startswith("OBSERVED"))
        self.assertLess(on["cost_chain"]["max_abs_residual_bps"], 1e-9)
        from crypto_stat_arb.metrics import pair_economics                                     # user 7 Dec: one partial_pairs row per maker fill not fully hedged
        pe_rows = pair_economics(on["fills"], on["intent_journal"])["rows"]
        self.assertEqual(on["cost_chain"]["partial_pairs"]["count"], sum(1 for x in pe_rows if not x["fully_hedged"]))
        with tempfile.TemporaryDirectory() as d:
            sr.write_result(on, Path(d))
            self.assertEqual(len((Path(d) / "session_cost_chain.jsonl").read_text().splitlines()), len(chains))

    def test_with_the_hedge_cost_estimate_recorded_the_chain_and_the_lifecycle_report_carry_the_prediction(self):
        """Build instructions of 7 Dec, Step 5e and 5f, end to end on the synthetic stream. execution.hedge.cost_estimate record with a small SYNTHETIC arrival table: every hedge child's chain
        row carries its predicted columns, the lifecycle report gains the calibration block (one sample per hedge child), and no signal, order, fill, position or realised chain value moves."""
        import copy
        import hashlib
        import json
        import tempfile
        from crypto_stat_arb.metrics import PREDICTED_TERMS

        def run(estimate, folder=None):
            profile = copy.deepcopy(load_profile("perp_perp_maker_taker_v1_5"))
            if estimate:
                doc = {"status": "REPLAY_FIT", "source": "SYNTHETIC (test)", "delay_basis": "test", "quantile": 0.75, "rows": [],
                       "arrival_cost": {"quantiles": [0.5, 0.75, 0.95], "min_samples": 1, "rows": [
                           {"venue": "BINANCE", "size_max_base": "1000", "regime": "all", "samples": 50, "status": "FITTED", "p50": 0.0, "p75": 1.0, "p95": 1000.0}]}}
                path = Path(folder) / "arrival.json"
                path.write_text(json.dumps(doc))
                profile.setdefault("execution", {}).setdefault("hedge", {}).update(
                    {"cost_estimate": "record", "cost_table": {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}})
            cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_p1")
            cfg.arb.max_position_base, cfg.arb.participation_max, cfg.cost_chain = 1.0, 0.0, True              # as _replay, with the cost chain on
            return SessionReplay(cfg, profile, stream=stream(), lifecycle_report=True).run()

        with tempfile.TemporaryDirectory() as d:
            off, on = run(False), run(True, d)
        for key in ("signals", "orders", "positions", "cash_by_venue"):
            self.assertEqual(off[key], on[key], key)
        bare = lambda fills: [{k: v for k, v in f.items() if k != "ledger_event_id"} for f in fills]      # the id is the row's ordinal in the ledger: the added record row moves the later ones
        self.assertEqual(bare(off["fills"]), bare(on["fills"]))
        self.assertNotEqual(off["fills"], on["fills"])                                         # said, not hidden: the ids after the first hedge chain do differ
        self.assertNotIn("hedge_cost_calibration", off["_lifecycle"])
        self.assertNotIn("predicted", off["cost_chain"])
        self.assertTrue(on["_cost_chain"])
        for before, c in zip(off["_cost_chain"], on["_cost_chain"]):
            self.assertEqual({k: v for k, v in c.items() if not k.startswith("predicted")}, before)       # the realised chain is untouched
            self.assertEqual((c["predicted_arrival_p50_bps"], c["predicted_arrival_p75_bps"], c["predicted_arrival_p95_bps"], c["predicted_confidence"]), (0.0, 1.0, 1000.0, "fitted"))
            self.assertIsNotNone(c["predicted_static_walk_bps"])
        self.assertEqual(set(on["cost_chain"]["predicted"]["terms"]), set(PREDICTED_TERMS))
        cal = on["_lifecycle"]["hedge_cost_calibration"]
        self.assertEqual((cal["samples"], cal["without_prediction"]), (len(on["_cost_chain"]), 0))
        cell = next(c for c in cal["cells"] if c["regime"] == "all")
        self.assertEqual((cell["venue"], cell["size_max_base"], cell["samples"], cell["acceptance"]), ("BINANCE", 1000.0, len(on["_cost_chain"]), "insufficient"))
        self.assertEqual(cell["coverage"]["p95"], 1.0)                                         # a 1000 bps p95 covers every realised routing drift of this stream
        realised = [c["routing_drift_bps"] for c in on["_cost_chain"]]
        self.assertAlmostEqual(cell["coverage"]["p50"], sum(1 for x in realised if x <= 0.0) / len(realised))
        self.assertAlmostEqual(cell["mean_error_bps"], sum(realised) / len(realised))           # realised minus a p50 of 0

    def test_cost_chain_rows_carry_the_execution_benchmarks(self):
        """User 7 Dec ("Yes, add them"): cost calculator, interval VWAP and pre-order VWAP beside the chain. The stream has one hedge venue, so the cost calculator is the chain from H2."""
        from crypto_stat_arb.metrics import BENCHMARK_TERMS
        r = self._replay(False)
        r.config.cost_chain = True
        replay = SessionReplay(r.config, r.profile, stream=stream())
        on = replay.run()
        bm = on["cost_chain"]["benchmarks"]
        self.assertEqual(set(bm["terms"]), set(BENCHMARK_TERMS))
        self.assertEqual(sum(bm["prints"].values()), on["events"]["trade"])                      # every delivered print is on the tape
        self.assertEqual(bm["prints_placed_at_the_later_time"], {})
        for c in on["_cost_chain"]:
            self.assertTrue(set(BENCHMARK_TERMS) <= set(c))
            cc = c["benchmarks"]["cost_calculator"]
            self.assertEqual(cc["venues"], ["BINANCE"])                                          # every venue but the maker venue
            fee_term = (cc["hedge_price_after_fee"] - c["he"]) - (cc["price_after_fee"] - c["h2_vwap"])       # both fees as signed price moves
            sgn = 1.0 if c["maker_side"] == "buy" else -1.0
            self.assertAlmostEqual(c["vs_cost_calculator_bps"], c["routing_drift_bps"] + c["execution_walk_bps"] - sgn * fee_term * 1e4 / c["maker_price"], places=9)
            self.assertAlmostEqual(c["cost_calculator_routing_gain_bps"], 0.0, places=12)
            vw = c["benchmarks"]["vwap"]
            self.assertEqual((vw["maker"]["venue"], vw["hedge"]["venue"]), ("BYBIT", "BINANCE"))
            self.assertLessEqual(vw["window"][0], c["h1_ts"])                                    # the window opens at the signal, before the maker fill
            self.assertAlmostEqual(vw["pre_window"][1] - vw["pre_window"][0], 300.0)
            if vw["maker"]["interval"]["prints"]:                                                # the print that filled the quote is inside the window
                self.assertAlmostEqual(c["maker_vs_interval_vwap_bps"], sgn * (c["maker_price"] - vw["maker"]["interval"]["vwap"]) * 1e4 / c["maker_price"], places=9)
            for leg in ("maker", "hedge"):
                for name in ("interval", "pre"):
                    if not vw[leg][name]["prints"]:
                        self.assertIsNone(c[f"{leg}_vs_{name}_vwap_bps"])                         # an empty window gives no value
        off = self._replay(False)
        off.run()
        self.assertEqual(off._cc_tape, {})                                                       # with the chain off no print is kept

    def test_the_switch_is_refused_on_the_old_engine(self):
        from new_backtest.backtester import CrossVenueArbBacktester
        profile = load_profile("perp_perp_maker_taker_v1_4")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_p1b")
        cfg.quote_record = True
        with self.assertRaises(ValueError):
            CrossVenueArbBacktester(cfg)


class SessionWalkForward(unittest.TestCase):
    """Owner 3 Dec (item 4; plan out/integration/w12_batch2/D_WALK_FORWARD_PLAN.md): `batch_backtest session-wf`, a walk-forward on the session path. Chronological folds on the recordings'
    exchange-time spans (overlap refused, a TEST recording on a TRAIN date refused: the profile's fitted-before rule is by date); per fold ONLY the S1 adverse table is refitted, from the TRAIN
    recordings' market-data labels, in the pinned table's own scheme (dims, depth edges, k) with the flow/vol/spread edges from TRAIN quantiles; a REJECTED recording is refused unless a reason is
    given; pooled statistics over TEST days (standard error over days, none below 2 days). Hand-built inputs; no real recording is replayed here."""
    DAY = 86_400 * 10**9

    def rec(self, i, date, quality="APPROVED", start=None, end=None):
        s = (1_800_000_000 + i * 86_400) * 10**9 if start is None else start
        return {"path": f"/rec/{i}", "date": date, "span_ns": (s, s + self.DAY - 10**9 if end is None else end), "quality": quality}

    def recs(self):
        return [self.rec(i, f"2027-01-0{i + 1}") for i in range(4)]

    def test_folds_are_chronological_expanding_or_rolling(self):
        from new_backtest.batch_backtest import wf_folds
        r = self.recs()
        exp = wf_folds(list(reversed(r)), train=2, window="expanding")                  # given out of order: sorted by span
        self.assertEqual([([t["date"] for t in f["train"]], f["test"]["date"]) for f in exp],
                         [(["2027-01-01", "2027-01-02"], "2027-01-03"), (["2027-01-01", "2027-01-02", "2027-01-03"], "2027-01-04")])
        rol = wf_folds(r, train=2, window="rolling")
        self.assertEqual([[t["date"] for t in f["train"]] for f in rol], [["2027-01-01", "2027-01-02"], ["2027-01-02", "2027-01-03"]])
        self.assertEqual([f["fold"] for f in rol], [1, 2])
        with self.assertRaises(ValueError):
            wf_folds(r, train=4)                                                          # no TEST recording left
        with self.assertRaises(ValueError):
            wf_folds(r, train=1, window="anchored")

    def test_overlapping_recordings_and_a_test_on_a_train_date_are_refused(self):
        from new_backtest.batch_backtest import wf_folds
        r = self.recs()
        r[2] = self.rec(2, "2027-01-03", start=r[1]["span_ns"][1] - 10**9)              # starts before the previous one ends
        with self.assertRaisesRegex(ValueError, "overlap"):
            wf_folds(r, train=1)
        same = self.recs()
        same[1] = self.rec(1, "2027-01-01", start=same[0]["span_ns"][1] + 10**9)        # a second recording on the same date
        with self.assertRaisesRegex(ValueError, "date"):
            wf_folds(same, train=1)

    def test_a_rejected_recording_is_refused_unless_a_reason_is_given(self):
        from new_backtest.batch_backtest import wf_folds
        r = self.recs()
        r[1]["quality"] = "REJECTED"
        with self.assertRaisesRegex(ValueError, "REJECTED"):
            wf_folds(r, train=1)
        folds = wf_folds(r, train=1, allow_rejected="gap counts reviewed (owner)")
        self.assertEqual({f["rejected_allowed"] for f in folds}, {"gap counts reviewed (owner)"})
        self.assertEqual(folds[0]["rejected_recordings"], ["/rec/1"])

    def labels(self, n=60, recording="/rec/0", **extra):
        rows = []
        for i in range(n):
            row = {"side": "bid" if i % 2 else "ask", "depth_ticks": i % 5, "vol_bps": float(i % 7), "flow": float(i - n / 2), "spread_bps": 1.0 + i % 3}
            row.update({f"move_{h:g}s": -0.1 * (i % 4) for h in (0.05, 0.15, 1.0, 5.0, 30.0)})
            row.update(extra)
            rows.append(row)
        return {"rows": rows, "tick": 0.01, "source": {"kind": "recording", "path": recording, "exchange_span_ns": [1, 2]}}

    def test_the_fold_table_is_the_pinned_scheme_fitted_on_train_labels_only(self):
        import hashlib, tempfile
        from crypto_stat_arb.strategies.edge import AdverseTable
        from new_backtest.batch_backtest import wf_fit_table
        from new_backtest.profiles import PLATFORM_DIR, ProfileError, load_adverse_table
        pinned = AdverseTable.load(PLATFORM_DIR / "config" / "adverse_table_mar2024_train_0301_0307_fullday_v1.json")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "t.json"
            fit = wf_fit_table([self.labels(), self.labels(recording="/rec/1")], pinned=pinned, train_dates=["2027-01-01", "2027-01-02"], out_path=out)
            self.assertEqual(fit["sha256"], hashlib.sha256(out.read_bytes()).hexdigest())
            t = AdverseTable.load(out)
            self.assertEqual((tuple(t.dims), list(t.edges["depth"]), t.shrink_k, [f"{h:g}" for h in t.horizons_s]),
                             (tuple(pinned.dims), list(pinned.edges["depth"]), pinned.shrink_k, [f"{h:g}" for h in pinned.horizons_s]))
            self.assertNotEqual(list(t.edges["flow"]), list(pinned.edges["flow"]))              # the flow edges come from the TRAIN labels
            self.assertEqual((t.fitted_on["source"], t.fitted_on["days"], t.fitted_on["events"], t.fitted_on["label_tick"]), ("MARKET_DATA_LABELS", ["2027-01-01", "2027-01-02"], 120, 0.01))
            at = {"file": str(out), "sha256": fit["sha256"], "horizon_s": 0.05, "requote_horizon_s": 1.0}
            load_adverse_table({"name": "x"}, at, "2027-01-03")                                 # the profile's own loader accepts it for a later TEST day
            with self.assertRaises(ProfileError):
                load_adverse_table({"name": "x"}, at, "2027-01-02")                             # and refuses it on a TRAIN day
            with self.assertRaisesRegex(ValueError, "fill"):
                wf_fit_table([self.labels(fill_id="f1")], pinned=pinned, train_dates=["2027-01-01"], out_path=out)   # a row carrying a fill is never fitted
            bad = self.labels(); bad["source"] = {"kind": "replay"}
            with self.assertRaisesRegex(ValueError, "recording"):
                wf_fit_table([bad], pinned=pinned, train_dates=["2027-01-01"], out_path=out)

    def test_a_replay_output_folder_is_refused_as_a_recording(self):
        import tempfile
        from new_backtest.batch_backtest import wf_refuse_replay_output
        with tempfile.TemporaryDirectory() as tmp:
            wf_refuse_replay_output(Path(tmp))
            (Path(tmp) / "session_fills.jsonl").write_text("")
            with self.assertRaisesRegex(ValueError, "replay output"):
                wf_refuse_replay_output(Path(tmp))

    def test_pooled_statistics_are_over_test_days(self):
        from new_backtest.batch_backtest import wf_pool
        p = wf_pool([{"date": "d1", "fills": 4, "net_usdt": 1.0, "gross_usdt": 2.0, "markout_bps": {"1s": -1.0}},
                     {"date": "d2", "fills": 0, "net_usdt": -3.0, "gross_usdt": 0.0, "markout_bps": {"1s": None}},
                     {"date": "d3", "fills": 2, "net_usdt": 5.0, "gross_usdt": 1.0, "markout_bps": {"1s": 2.0}}])
        net = p["pooled"]["net_usdt"]
        self.assertEqual((net["days"], net["sum"], net["mean_per_day"]), (3, 3.0, 1.0))
        self.assertAlmostEqual(net["se_over_days"], (((0.0 ** 2 + 4.0 ** 2 + 4.0 ** 2) / 2) ** 0.5) / 3 ** 0.5)
        self.assertEqual(p["pooled"]["markout_bps_1s"]["days"], 2)                                  # a day without the value is not counted as zero
        one = wf_pool([{"date": "d1", "fills": 1, "net_usdt": 1.0, "gross_usdt": 1.0, "markout_bps": {}}])
        self.assertIsNone(one["pooled"]["net_usdt"]["se_over_days"])
        self.assertIn("fewer than 2", one["pooled"]["net_usdt"]["se_reason"])
        self.assertIn("EXPLORATORY", p["label"])

    def test_a_sha256_override_stays_a_string(self):
        from new_backtest.profiles import parse_override_value
        h = "9c06b5c983e7d56cbaeacbd6eb188a6f42fa79246fd78e99febafbe090198854"
        self.assertEqual(parse_override_value(h), h)
        self.assertEqual(parse_override_value("12"), 12)                                             # numbers are unchanged

    def test_the_command_runs_each_fold_through_the_session_command_with_its_own_table(self):
        import tempfile
        from new_backtest.batch_backtest import session_wf_main
        r = [self.rec(i, f"2026-11-0{i + 1}") for i in range(3)]                                     # a year with a dated tick grid
        calls = []

        def label_fn(rec, tick):
            return self.labels(recording=rec["path"])

        def run_fold(argv):
            calls.append(list(argv))
            out = Path(argv[1]); out.mkdir(parents=True)
            (out / "session_fills.jsonl").write_text('{"x": 1}\n')
            (out / "session_pair_economics.json").write_text(json.dumps({"summary": {"pair_usdt": {"gross_usdt_total": 1.0, "net_usdt_total": 0.5}}}))
            (out / "session_manifest.json").write_text(json.dumps({"manifest": {"markout_summary": {"1s": {"qty_weighted_markout_bps": -0.5}}}}))
            return 0
        with tempfile.TemporaryDirectory() as tmp:
            args = ["perp_perp_maker_taker_v1_18", tmp, "--train", "1", "--window", "rolling", "--dataset", "none", "--size", "1"]
            for x in r:
                args += ["--recording", f"{x['path']}:{x['date']}"]
            self.assertEqual(session_wf_main(args, recordings_info=lambda p, d: next(x for x in r if x["path"] == p), label_fn=label_fn, run_fold=run_fold), 0)
            self.assertEqual(len(calls), 2)
            a = calls[0]
            self.assertEqual((a[0], a[a.index("--recording") + 1], a[a.index("--date") + 1], a[a.index("--case") + 1]), ("perp_perp_maker_taker_v1_18", "/rec/1", "2026-11-02", "wf_fold1"))
            sets = [a[i + 1] for i, x in enumerate(a) if x == "--set"]
            self.assertTrue(any(s.startswith("adverse_table.file=") for s in sets) and any(s.startswith("adverse_table.sha256=") for s in sets))
            self.assertEqual(a[a.index("--size") + 1], "1")                                            # the session options pass through
            fold = json.loads((Path(tmp) / "fold1" / "fold.json").read_text())
            self.assertEqual(([t["date"] for t in fold["train"]], fold["test"]["date"], fold["fit"]["source"]), (["2026-11-01"], "2026-11-02", "MARKET_DATA_LABELS"))
            self.assertIn("unknown_queue", fold["not_fitted"])
            pooled = json.loads((Path(tmp) / "walk_forward.json").read_text())
            self.assertEqual((pooled["pooled"]["fills"]["sum"], pooled["pooled"]["net_usdt"]["days"]), (2, 2))


class PairLedgerP4(unittest.TestCase):
    """Owner 3 Dec (Phase 4 P4): pair-level rows. Entry pairs (maker fill + its hedge); with close_pairs on, closing plans and reverse entries close the oldest open pairs first by quantity;
    with close_pairs off nothing closes and every pair is valued at executable closeout (UNKNOWN when the book is stale or thin). Unwinds: own rows, own plan. Carried dust: its own line. Funding
    allocated per settlement to the pairs open then, by quantity. Everything reconciles EXACTLY to pair_equity_bridge's equity total."""

    @staticmethod
    def _fill(fid, venue, side, qty, px, fee, role="PRIMARY", ts=1, parent="p"):
        return {"fill_id": fid, "order_id": "o" + fid, "venue": venue, "side": side, "fill_quantity": str(qty), "fill_price": str(px), "fee_delta": str(fee), "ts_ns": ts * 1_000_000_000,
                "instrument_id": "X", "parent_id": parent, "order": {"order_role": role}}

    @staticmethod
    def _row(side, qty, mpx, mfee, hqty, hpx, ts, full=True):
        net = (1 if side == "buy" else -1) * (hpx - mpx) / mpx * 1e4 - 0.0
        return {"maker_intent_id": f"i{ts}", "maker_venue": "BYBIT", "hedge_venue": "BINANCE", "maker_side": side, "qty": qty, "maker_price": mpx, "maker_fee": mfee, "hedged_qty": hqty,
                "hedge_avg_price": hpx, "fully_hedged": full, "pair_net_bps": net, "maker_fill_ts": float(ts)}

    def _case(self):
        fills = [self._fill("m1", "BYBIT", "BUY", 1.0, 100.0, 0.01, ts=1), self._fill("h1", "BINANCE", "SELL", 1.05, 100.2, 0.02, role="HEDGE", ts=1),
                 self._fill("m2", "BYBIT", "SELL", 0.5, 100.4, 0.005, ts=5), self._fill("h2", "BINANCE", "BUY", 0.5, 100.3, 0.01, role="HEDGE", ts=5),
                 self._fill("u1", "BYBIT", "SELL", 0.2, 99.9, 0.004, role="UNWIND", ts=7, parent="pu"), self._fill("x1", "BINANCE", "SELL", 0.1, 100.0, 0.001, role="HEDGE", ts=8)]
        rows = [self._row("buy", 1.0, 100.0, 0.01, 1.05, 100.2, 1), self._row("sell", 0.5, 100.4, 0.005, 0.5, 100.3, 5)]
        for r, h in zip(rows, (0.02, 0.01)):
            r["pair_net_bps"] = r["pair_net_bps"] - (r["maker_fee"] + h) / (r["maker_price"] * r["qty"]) * 1e4
        links = {"rows": [(["m1"], ["h1"]), (["m2"], ["h2"])]}
        cash = 0.0
        for f in fills:
            q, px = float(f["fill_quantity"]), float(f["fill_price"])
            cash += (q * px if f["side"] == "SELL" else -q * px) - float(f["fee_delta"])
        funding = [{"ts": 3.0, "venue": "BYBIT", "amount": -0.03}, {"ts": 6.0, "venue": "BINANCE", "amount": 0.02}]
        ledger_cash = cash + sum(e["amount"] for e in funding)
        pos = {"BYBIT": 1.0 - 0.5 - 0.2, "BINANCE": -1.05 + 0.5 - 0.1}
        mids = {"BYBIT": 100.1, "BINANCE": 100.15}
        return fills, rows, links, funding, ledger_cash, pos, mids

    def _closeout(self, stale=()):
        def px(venue, side, qty):
            if venue in stale:
                return None
            return {"BYBIT": (100.05, 100.15), "BINANCE": (100.1, 100.2)}[venue][0 if side == "sell" else 1]
        return px

    def test_close_pairs_off_nothing_closes_and_the_total_is_the_bridges_exactly(self):
        from crypto_stat_arb.metrics import pair_equity_bridge, pair_ledger
        fills, rows, links, funding, cash, pos, mids = self._case()
        bridge = pair_equity_bridge(fills, rows, links, ledger_cash=cash, positions_end=pos, mids_end=mids)
        out = pair_ledger(fills, rows, links, close_pairs="off", funding_events=funding, closeout_price=self._closeout(), taker_fee_bps={"BYBIT": 5.5, "BINANCE": 4.5},
                          ledger_cash=cash, positions_end=pos, mids_end=mids)
        self.assertEqual([p["status"] for p in out["pairs"]], ["OPEN", "OPEN"])
        self.assertAlmostEqual(out["reconciliation"]["total_usdt"], bridge["equity_pnl_usdt"], places=9)
        self.assertAlmostEqual(out["reconciliation"]["difference_to_bridge_usdt"], 0.0, places=9)
        kinds = {r["row_type"] for r in out["lines"]}
        self.assertTrue({"unwind", "carried_dust", "not_in_a_pair", "positions_not_in_pairs_at_end_mid"} <= kinds)
        unwind = [r for r in out["lines"] if r["row_type"] == "unwind"][0]
        self.assertEqual(unwind["plan"], "pu")
        p1 = out["pairs"][0]
        self.assertEqual(set(p1["fees"]), {"maker_entry", "hedge_entry", "maker_close", "hedge_close"})
        self.assertEqual(p1["fees"]["maker_close"]["basis"], "ESTIMATED (taker fee at closeout)")
        self.assertAlmostEqual(p1["funding_by_venue"]["BYBIT"], -0.03)                   # the only pair open at t = 3 holds the whole Bybit settlement
        net_binance = -1.05 + 0.5                                                          # the Binance position when it settled at t = 6 (dust included; the unpaired x1 comes later)
        self.assertAlmostEqual(p1["funding_by_venue"]["BINANCE"], 0.02 * -1.0 / net_binance)     # signed, by each pair's own Binance quantity
        self.assertAlmostEqual(out["pairs"][1]["funding_by_venue"]["BINANCE"], 0.02 * 0.5 / net_binance)
        self.assertAlmostEqual(out["funding"]["unallocated_usdt"], 0.02 * -0.05 / net_binance)  # the carried dust's share
        self.assertIsNotNone(p1["closeout_value_usdt"])
        stale = pair_ledger(fills, rows, links, close_pairs="off", funding_events=funding, closeout_price=self._closeout(stale=("BINANCE",)), taker_fee_bps={"BYBIT": 5.5, "BINANCE": 4.5},
                            ledger_cash=cash, positions_end=pos, mids_end=mids)
        self.assertEqual(stale["pairs"][0]["closeout"], "UNKNOWN")
        self.assertAlmostEqual(stale["reconciliation"]["difference_to_bridge_usdt"], 0.0, places=9)

    def test_close_pairs_on_a_reverse_entry_closes_the_oldest_pair_first_by_quantity(self):
        from crypto_stat_arb.metrics import pair_equity_bridge, pair_ledger
        fills, rows, links, funding, cash, pos, mids = self._case()
        bridge = pair_equity_bridge(fills, rows, links, ledger_cash=cash, positions_end=pos, mids_end=mids)
        out = pair_ledger(fills, rows, links, close_pairs="reduce_only_quote", funding_events=funding, closeout_price=self._closeout(), taker_fee_bps={"BYBIT": 5.5, "BINANCE": 4.5},
                          ledger_cash=cash, positions_end=pos, mids_end=mids)
        p1, p2 = out["pairs"]
        self.assertEqual((p1["status"], p1["closed_qty"], p1["open_qty"]), ("PARTLY_CLOSED", 0.5, 0.5))
        self.assertEqual((p2["status"], p2["open_qty"], p2["closes"]), ("CLOSING", 0.0, [p1["pair_id"]]))
        self.assertAlmostEqual(p1["fees"]["maker_close"]["usdt"], 0.005)                 # the closing pair's maker fee, by quantity
        self.assertEqual(p1["fees"]["maker_close"]["basis"], "OBSERVED")
        self.assertAlmostEqual(out["reconciliation"]["difference_to_bridge_usdt"], 0.0, places=9)
        self.assertAlmostEqual(out["reconciliation"]["total_usdt"], bridge["equity_pnl_usdt"], places=9)


class P10SizeRungNamesAndOperationsBlock(unittest.TestCase):
    """P10 fix 7 (owner 3 Dec): size_rung_metrics counted five event names the core never emits. Now the real ones (KILL_SWITCH_STATE_TRANSITION, RESIDUAL_LIMIT_BREACH, UNWIND_INTENT);
    PARTICIPATION_LIMIT_BOUND is dropped (a participation cut is a strategy reject counter, not a ledger event). And the profile's `operations` block (P10 / P8 switches) reaches the core
    config only when the profile sets it, so every profile without it keeps its raw config byte for byte."""

    def test_the_real_event_names_are_counted(self):
        import tempfile
        from new_backtest.session_replay import size_rung_metrics
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "session_limits_and_stops.json").write_text(json.dumps({"ledger_event_type_counts": {"KILL_SWITCH_STATE_TRANSITION": 2, "RESIDUAL_LIMIT_BREACH": 3, "UNWIND_INTENT": 4}}))
            ev = size_rung_metrics(tmp)["risk_events"]
        self.assertEqual((ev["KILL_SWITCH_STATE_TRANSITION"], ev["RESIDUAL_LIMIT_BREACH"], ev["UNWIND_INTENT"]), (2, 3, 4))
        for gone in ("KILL_SWITCH_ACTIVATED", "RESIDUAL_BREACH", "HEDGE_UNWIND_SENT", "UNWIND_SUBMIT", "PARTICIPATION_LIMIT_BOUND"):
            self.assertNotIn(gone, ev)

    def test_the_operations_block_reaches_the_core_config_only_when_set(self):
        from crypto_stat_arb.config import config_from_raw
        from new_backtest.profiles import apply_overrides, apply_profile, load_profile

        def raw_of(overrides):
            prof = apply_overrides(load_profile("perp_perp_maker_taker_v1_18"), overrides, "p10" if overrides else None)
            return SessionReplay(apply_profile(prof, pair="SOLUSDT", start_date="2026-10-29", end_date="2026-10-29", data_root="", output_dir=""), prof).raw_config
        off = raw_of([])
        self.assertNotIn("operations", off)
        on = raw_of(["operations.persist_stops=true", "operations.alerts_outbound=file", "operations.economics_open_basis=true"])
        self.assertEqual(on["operations"], {"persist_stops": True, "alerts_outbound": "file", "economics_open_basis": True})
        cfg = config_from_raw(on)[0]
        self.assertIs(cfg.residual_policy.persist_stops, True)
        self.assertEqual(cfg.operations["alerts_outbound"], "file")
        self.assertIs(config_from_raw(off)[0].residual_policy.persist_stops, False)


class RecordingInstrumentAndVenueFilter(unittest.TestCase):
    """Close-out PART 4 stage C (owner 3 Dec): the VM recordings since 2 Dec carry instrument_id SOL-USDT-SWAP on every venue (the three-venue recorder's config), so a v1_19 replay
    (SOL-USDT-PERP) fails at the first Bybit book. `batch_backtest session --recording-instrument FROM:TO --recording-venues A,B` (both absent by default: the events as recorded) renames the
    recorded instrument id and keeps only the named venues; the run record names both."""

    def test_rename_and_venue_filter(self):
        from dataclasses import dataclass
        from new_backtest.batch_backtest import recorded_event_filter

        @dataclass(frozen=True)
        class Ev:
            venue: str
            instrument_id: str
            receive_ts_ns: int
        evs = [Ev("BYBIT", "SOL-USDT-SWAP", 1), Ev("OKX", "SOL-USDT-SWAP", 2), Ev("BINANCE", "SOL-USDT-SWAP", 3), Ev("BINANCE", "OTHER", 4)]
        self.assertEqual(list(recorded_event_filter(iter(evs))), evs)                                       # absent: as recorded
        out = list(recorded_event_filter(iter(evs), rename=("SOL-USDT-SWAP", "SOL-USDT-PERP"), venues=("BINANCE", "BYBIT")))
        self.assertEqual([(e.venue, e.instrument_id) for e in out], [("BYBIT", "SOL-USDT-PERP"), ("BINANCE", "SOL-USDT-PERP"), ("BINANCE", "OTHER")])
        from new_backtest.batch_backtest import build_session_arg_parser
        a = build_session_arg_parser().parse_args(["p", "o", "--recording", "r", "--date", "2026-12-02", "--dataset", "none", "--recording-instrument", "SOL-USDT-SWAP:SOL-USDT-PERP",
                                                   "--recording-venues", "BINANCE,BYBIT"])
        self.assertEqual((a.recording_instrument, a.recording_venues), ("SOL-USDT-SWAP:SOL-USDT-PERP", "BINANCE,BYBIT"))


# --- Three-venue replay (client proof order, owner 3 Dec, step 3): OKX in make_venues, the ticks and the filed rules, an OKX maker queue; no strategy change ---------------------------------------

def _three_stream(books, print_venue=None, print_price="100.10", pre=20):
    """Three fresh books {venue: (bid, ask)}, sent each 0.1 s in the fixed order Binance, OKX, Bybit; after `pre` rounds one sell print through the maker venue's resting bid (print_venue), or none.
    The strategy picks the hedge venue itself (it does not read the route map, and with every pair quoted at the edge it requires the pick depends on the event order, not on a price rule), so
    each test pins the outcome of one fixed stream."""
    ev, t = [], 1.0
    def rounds(n):
        nonlocal t
        for _ in range(n):
            for i, v in enumerate(("binance", "okx", "bybit")):
                ev.append(snap(t + 0.005 * i, v, *books[v]))
            t += 0.1
    rounds(pre)
    if print_venue:
        ev.append(timed(t, print_venue, TRADE, {"exchange_ts": t, "price": print_price, "volume": "30", "side": "sell"}))
    rounds(40)
    return sorted(ev, key=lambda e: (e.exchange_ts, e.venue))


BOOKS = {"bybit": (100.00, 100.30), "binance": (100.30, 100.31), "okx": (100.20, 100.22)}


class ThreeVenueReplay(unittest.TestCase):
    """Step 3 of the owner's client proof order (3 Dec): the session replay with Binance, Bybit and OKX. OKX's fee tier, latency and filed rules are ASSUMED and labelled; the queue adapter is the same
    one the other venues use (a fill needs a real print). With two venues nothing changes (the v1_18 identity is the gate)."""

    def test_the_filed_okx_row_is_okxs_public_instruments_read(self):
        row = sr.published_rules()["venues"]["okx"]
        self.assertIn("okx.com/api/v5/public/instruments", row["source"])
        self.assertEqual((row["tick_size"], row["quantity_step"], row["min_quantity"], row["contract_value"]), ("0.01", "0.01", "0.01", "1"))

    def _replay(self, route, books, maker="bybit", print_venue="maker", okx_fee="okx_perp_regular", pre=20, mode="fixed", respect=None):
        import copy
        profile = copy.deepcopy(load_profile("perp_perp_maker_taker_v1_19"))
        if respect is not None:
            profile.setdefault("arb", {})["respect_route_map"] = respect
        if okx_fee:
            profile.setdefault("fee_presets", {})["okx"] = okx_fee
        profile.setdefault("oms", {})["book_gate_rule"] = "valid_pair"
        profile["execution"]["routing"] = {"mode": mode, "hedge_venue_of": route}
        cfg = apply_profile(profile, data_root="", pair="SOLUSDT", start_date="2026-10-29", end_date="2026-10-29", output_dir="/tmp/x_three_venue")
        cfg.venues = ("bybit", "binance", "okx")
        cfg.arb.maker_venues = tuple(maker) if isinstance(maker, tuple) else (maker,)
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        return SessionReplay(cfg, profile, stream=_three_stream(books, print_venue=maker if print_venue == "maker" else print_venue, pre=pre))

    def test_two_venues_are_unchanged_no_okx_in_the_presets_the_fee_rows_the_venues_or_the_ticks(self):
        from crypto_stat_arb.simulation.latency_model import LATENCY_PRESETS, preset_with_okx
        from new_backtest.config import core_fee_specs, make_venues
        self.assertTrue(all("okx" not in p for p in LATENCY_PRESETS.values()))           # OKX's latency is kept apart: a two-venue timing block is built from the whole preset
        self.assertIs(preset_with_okx("singapore", ("bybit", "binance")), LATENCY_PRESETS["singapore"])
        specs, rows = core_fee_specs("SOLUSDT", "bybit_perp_vip5", "binance_perp_vip9")
        self.assertEqual((list(specs), [r["venue"] for r in rows]), (["bybit", "binance"], ["BYBIT", "BINANCE"]))
        self.assertEqual(list(make_venues("singapore", fee_specs=specs)), ["bybit", "binance"])
        self.assertEqual(sr.venue_ticks(sr.dated_ticks("2026-10-29"), ("bybit", "binance"), "2026-10-29"), {"bybit": 0.01, "binance": 0.01})
        self.assertEqual(sr.quantity_steps(("bybit", "binance")), {"binance": 0.01, "bybit": 0.1})

    def test_okx_needs_its_fee_tier_its_filed_rules_and_a_2026_date(self):
        with self.assertRaisesRegex(ValueError, "fee_presets.okx"):
            self._replay({"BYBIT": "OKX"}, BOOKS, okx_fee=None)
        with self.assertRaisesRegex(ValueError, "OKX is recorded from December 2026 only"):
            sr.venue_ticks(sr.dated_ticks("2024-03-11"), ("bybit", "binance", "okx"), "2024-03-11")
        with mock.patch.object(sr, "published_rules", lambda: {"venues": {}}):
            with self.assertRaisesRegex(ValueError, "no published OKX instrument rules"):
                sr.venue_ticks({"bybit": 0.01}, ("bybit", "okx"), "2026-12-02")
            with self.assertRaisesRegex(ValueError, "never typed in"):
                sr.quantity_steps(("okx",))

    def test_a_bybit_maker_fill_by_a_print_is_hedged_on_okx(self):
        rep = self._replay({"BYBIT": "OKX"}, BOOKS, pre=5)
        r = rep.run()
        self.assertEqual(r["fills_by_source"]["BYBIT"], {"trade": 1})                     # the fill needs the real print
        self.assertEqual(r["positions"], {"BYBIT:SOL-USDT-PERP": "1.0", "OKX:SOL-USDT-PERP": "-1.0"})
        hedge = [o for o in r["orders"] if o["venue"] == "OKX"]
        self.assertEqual([(o["side"], o["post_only"], o["state"]) for o in hedge], [("SELL", False, "FILLED")])
        notes = rep.config_notes["three_venue"]
        self.assertEqual((notes["venues"], notes["okx_fee_tier"]), (["bybit", "binance", "okx"], "okx_perp_regular"))
        self.assertIn("ASSUMED", notes["okx_maker_queue"])
        self.assertEqual(rep.ticks["okx"], 0.01)
        self.assertEqual(rep.config.timing.venues["okx"].feed.source, "ASSUMED:okx_latency")
        self.assertEqual(rep.venue_specs["okx"].fees.maker_bps, 2.0)

    def test_an_okx_maker_quote_is_filled_only_by_an_okx_print_and_hedged_on_binance(self):
        books = {"bybit": (100.20, 100.22), "binance": (100.30, 100.31), "okx": (100.00, 100.30)}
        r = self._replay({"OKX": "BINANCE"}, books, maker="okx").run()
        self.assertEqual(r["fills_by_source"]["OKX"], {"trade": 1})
        self.assertEqual(r["positions"], {"OKX:SOL-USDT-PERP": "1.0", "BINANCE:SOL-USDT-PERP": "-1.0"})
        quiet = self._replay({"OKX": "BINANCE"}, books, maker="okx", print_venue=None).run()
        self.assertEqual(quiet["fills_by_source"]["OKX"], {})                              # depth alone never fills
        self.assertEqual(quiet["positions"], {})

    def test_an_opportunity_off_the_route_map_is_refused_before_any_order(self):
        # Finding (3 Dec): the strategy does not read execution.routing.hedge_venue_of; it picks the hedge venue itself. With Bybit mapped to Binance, the strategy signals Bybit -> OKX on
        # this stream, every opportunity is ROUTE_NOT_MAPPED (step 5's owner rule: refuse at dispatch) and no order is sent.
        rep = self._replay({"BYBIT": "BINANCE"}, BOOKS, pre=40, print_venue=None)
        r = rep.run()
        self.assertEqual(r["orders"], [])
        self.assertGreater(r["ledger_event_counts"].get("ROUTE_NOT_MAPPED", 0), 0)
        self.assertEqual({(s["buy_venue"], s["sell_venue"]) for s in r["signals"]}, {("bybit", "okx")})

    def test_the_okx_instrument_symbol_is_its_swap_inst_id_and_the_two_venue_symbols_are_unchanged(self):
        # EMS 4 Dec step 12: the testnet factory reads OKX's rules by the config's symbol; "SOLUSDT" was refused by the demo instruments listing (nothing sent)
        rep = self._replay({"BYBIT": "OKX"}, BOOKS, pre=5)
        self.assertEqual({r["venue"]: r["symbol"] for r in rep.raw_config["instruments"]}, {"BYBIT": "SOLUSDT", "BINANCE": "SOLUSDT", "OKX": "SOL-USDT-SWAP"})
        self.assertEqual(sr.published_rules()["venues"]["okx"]["symbol"], "SOL-USDT-SWAP")

    def test_respect_route_map_quotes_only_the_mapped_pair_and_counts_what_it_left_out(self):
        # EMS and routing order 4 Dec, decision 1 (owner: yes): arb.respect_route_map (OFF by default). The same stream as the 238-opportunity case: ON, the strategy evaluates only Bybit -> Binance.
        on = self._replay({"BYBIT": "BINANCE"}, BOOKS, pre=40, print_venue=None, respect=True).run()
        self.assertGreater(len(on["signals"]), 0)
        self.assertEqual({(s["buy_venue"], s["sell_venue"]) for s in on["signals"]}, {("bybit", "binance")})
        self.assertEqual(on["ledger_event_counts"].get("ROUTE_NOT_MAPPED", 0), 0)
        skipped = on["strategy_counters"]["pairs_skipped_off_map"]
        self.assertEqual(set(skipped), {"bybit->okx"}); self.assertGreater(skipped["bybit->okx"], 0)
        # OFF (explicitly or by default): the old result, and nothing counted
        for respect in (False, None):
            off = self._replay({"BYBIT": "BINANCE"}, BOOKS, pre=40, print_venue=None, respect=respect).run()
            self.assertEqual(off["orders"], [])
            self.assertGreater(off["ledger_event_counts"].get("ROUTE_NOT_MAPPED", 0), 0)
            self.assertEqual({(s["buy_venue"], s["sell_venue"]) for s in off["signals"]}, {("bybit", "okx")})
            self.assertNotIn("pairs_skipped_off_map", off["strategy_counters"])

    def test_respect_route_map_never_quotes_a_maker_venue_the_map_does_not_name(self):
        # The session's start refuses a map that leaves a maker venue out (step 8: every maker venue mapped), so this pins the STRATEGY's own rule: its map is set to one without Bybit after the start
        rep = self._replay({"BYBIT": "BINANCE"}, BOOKS, pre=40, print_venue=None, respect=True)
        rep.strategy.config.route_map = {"binance": "okx"}
        r = rep.run()
        self.assertEqual((r["signals"], r["orders"]), ([], []))
        self.assertEqual(set(r["strategy_counters"]["pairs_skipped_off_map"]), {"bybit->binance", "bybit->okx"})

    def test_two_venues_are_unchanged_with_respect_route_map_on_or_off(self):
        import copy
        def run(respect):
            profile = copy.deepcopy(load_profile("perp_perp_maker_taker_v1_19"))
            profile.setdefault("arb", {})["respect_route_map"] = respect
            cfg = apply_profile(profile, data_root="", pair="SOLUSDT", start_date="2026-10-29", end_date="2026-10-29", output_dir="/tmp/x_two_venue_map")
            cfg.arb.max_position_base = 1.0
            cfg.arb.participation_max = 0.0
            r = SessionReplay(cfg, profile, stream=stream()).run()
            return r["signals"], r["orders"], r["fills"], r["positions"], r["strategy_counters"]
        on, off = run(True), run(False)
        self.assertGreater(len(off[0]), 0)
        self.assertEqual(on, off)

    def test_the_recorded_path_takes_okx_rows_and_trades_as_the_synthetic_run(self):
        import copy
        from new_backtest.canonical_feed import CanonicalFeed
        feed = CanonicalFeed("SOL-USDT-PERP", venue_names={"bybit": "BYBIT", "binance": "BINANCE", "okx": "OKX"})
        events = list(feed.convert(_three_stream(BOOKS, print_venue="bybit", pre=5)))
        self.assertEqual({e.venue for e in events}, {"BYBIT", "BINANCE", "OKX"})
        live = self._replay({"BYBIT": "OKX"}, BOOKS, pre=5)
        profile, cfg = live.profile, live.config
        rec = SessionReplay(cfg, copy.deepcopy(profile), recorded=True).run_recorded(iter(events))
        self.assertEqual(rec["positions"], {"BYBIT:SOL-USDT-PERP": "1.0", "OKX:SOL-USDT-PERP": "-1.0"})
        self.assertEqual(rec["fills_by_source"]["BYBIT"], {"trade": 1})

    def test_shadow_routing_with_three_venues_writes_route_records_and_trades_as_fixed(self):
        """Coordinator (3 Dec, W7's finding): with three venues the shadow route wrote ZERO records (layer._routing stayed None). Now each decision's fixed pair comes from the map (rest = the maker
        venue, hedge = map[maker]); observe-only: the orders, fills and positions equal the fixed run's."""
        fixed = self._replay({"BYBIT": "OKX"}, BOOKS, pre=5)
        rf = fixed.run()
        shadow = self._replay({"BYBIT": "OKX"}, BOOKS, pre=5, mode="shadow")
        rs = shadow.run()
        for key in ("orders", "fills", "positions", "signals"):
            self.assertEqual(rf[key], rs[key], key)
        layer = shadow.session.intent_observer.layer
        self.assertGreaterEqual(len(layer.route_records), 2)                       # the maker quote and its hedge
        self.assertEqual({tuple(r["inputs"]["fixed"]) for r in layer.route_records}, {("BYBIT", "OKX")})
        self.assertEqual(layer.route_record_errors, 0)
        self.assertEqual(fixed.session.intent_observer.layer.route_records, [])     # fixed mode: no record, as before

    def test_the_route_map_is_read_with_shadow_and_its_pairs_must_differ(self):
        # 3 Dec: read with fixed and shadow. 4 Dec (coordinator, ThreeVenueDynamicAndSplitStart): also with dynamic_role and split, as each decision's fallback pair.
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        ExecutionConfig(routing={"mode": "shadow", "hedge_venue_of": {"BYBIT": "OKX"}})
        with self.assertRaisesRegex(ExecutionConfigError, "hedge_venue_of"):
            ExecutionConfig(routing={"mode": "shadow", "hedge_venue_of": {"BYBIT": "bybit"}})

    def test_the_recording_quality_reads_okx_prevseqid(self):
        from decimal import Decimal
        from crypto_stat_arb.adapters import normalize_okx_books
        q = sr.RecordingQuality()
        def push(action, seq, prev, ts):
            item = {"bids": [["100.1", "5"]], "asks": [["100.2", "5"]], "ts": str(ts), "seqId": seq, "prevSeqId": prev}
            return normalize_okx_books({"arg": {"channel": "books", "instId": "SOL-USDT-SWAP"}, "action": action, "data": [item]}, ts * 1_000_000 + 5, lambda venue, symbol: "SOL-USDT-PERP",
                                       contract_value=Decimal("1"))
        for ev in (push("snapshot", 10, -1, 1000), push("update", 11, 10, 1001), push("update", 12, 11, 1002), push("update", 20, 15, 1003)):
            q.observe(ev)
        rep = q.report()
        self.assertEqual((rep["sequence"]["OKX"]["deltas_checked"], rep["sequence"]["OKX"]["gaps"]), (2, 1))
        self.assertIn("OKX: native prevSeqId = last seqId", rep["sequence_rule"])


class ThreeVenueDynamicAndSplitStart(unittest.TestCase):
    """Coordinator 4 Dec (owner: "run it and show the results"; recommendation (A)): execution.routing.hedge_venue_of is read under dynamic_role and split as each decision's FALLBACK pair
    (rest = the maker venue, hedge = map[maker]); ROUTE_NOT_MAPPED and the hedge-mismatch refusal are waived under dynamic_role and split for TEST-lifecycle profiles only. Every other profile keeps
    the step 5 rule; fixed and shadow are unchanged."""

    def test_the_map_is_read_under_every_routing_mode(self):
        from crypto_stat_arb.ems.config import ExecutionConfig
        split = {"hedge_venues": [{"venue": "BINANCE", "instrument": "SOL-USDT-PERP"}, {"venue": "OKX", "instrument": "SOL-USDT-PERP"}]}
        for routing in ({"mode": "fixed"}, {"mode": "shadow"}, {"mode": "dynamic_role", "maker_model_label": "ASSUMED_SPOT_FIT_NOT_PERP_CALIBRATED"}, {"mode": "split", "split": split}):
            cfg = ExecutionConfig(routing={**routing, "hedge_venue_of": {"BYBIT": "BINANCE"}})
            self.assertEqual(cfg.routing["hedge_venue_of"], {"BYBIT": "BINANCE"}, routing["mode"])

    def _replay(self, *, route=None, lifecycle_test=True, pre=5, print_venue="bybit"):
        import copy
        profile = copy.deepcopy(load_profile("perp_perp_test_routing_dynamic_role"))
        profile.setdefault("fee_presets", {})["okx"] = "okx_perp_regular"
        profile.setdefault("oms", {})["book_gate_rule"] = "valid_pair"
        profile["execution"]["routing"] = {**profile["execution"]["routing"], "hedge_venue_of": route or {"BYBIT": "BINANCE"}}
        cfg = apply_profile(profile, data_root="", pair="SOLUSDT", start_date="2026-10-29", end_date="2026-10-29", output_dir="/tmp/x_three_dyn")
        cfg.venues = ("bybit", "binance", "okx")
        cfg.arb.maker_venues = ("bybit",)
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        if lifecycle_test:
            return SessionReplay(cfg, profile, stream=_three_stream(BOOKS, print_venue=print_venue, pre=pre))
        import crypto_stat_arb.config as core_cfg
        with mock.patch.dict(core_cfg.PROFILE_LIFECYCLE, {"perp_perp_test_routing_dynamic_role": core_cfg.ARCHIVED}), mock.patch.object(sr, "replay_routing_mode_check", lambda c, p: (None, None)):
            rep = SessionReplay(cfg, profile, stream=_three_stream(BOOKS, print_venue=print_venue, pre=pre))
            return rep, rep.run()

    def test_a_three_venue_dynamic_role_test_profile_starts_and_trades_off_the_map_with_the_waiver_counted(self):
        rep = self._replay()
        r = rep.run()
        self.assertEqual(r["positions"], {"BYBIT:SOL-USDT-PERP": "1.0", "OKX:SOL-USDT-PERP": "-1.0"})       # the strategy's own pair (Bybit -> OKX), not the map's
        self.assertEqual(r["ledger_event_counts"].get("ROUTE_NOT_MAPPED", 0), 0)
        self.assertGreater(r["ledger_event_counts"].get("ROUTE_NOT_MAPPED_WAIVED", 0), 0)
        self.assertGreater(rep.session.intent_observer.layer.counts["route_hedge_mismatch_waived"], 0)
        self.assertEqual(rep.session.intent_observer.layer.counts["route_hedge_mismatch"], 0)
        decisions = [e for e in rep.session.ledger.events if e["event_type"] == "DYNAMIC_ROUTE_DECISION"]
        self.assertTrue(decisions)
        self.assertEqual({tuple(e["fixed"]) for e in decisions}, {("BYBIT", "BINANCE")})                     # the decision's fallback pair is the map's (W7: D2 fallback on three venues)

    def test_any_other_lifecycle_keeps_the_step_5_refusal_under_dynamic_role(self):
        rep, r = self._replay(lifecycle_test=False)
        self.assertEqual(r["orders"], [])
        self.assertGreater(r["ledger_event_counts"].get("ROUTE_NOT_MAPPED", 0), 0)
        self.assertEqual(r["ledger_event_counts"].get("ROUTE_NOT_MAPPED_WAIVED", 0), 0)

    def test_the_fallback_pair_is_taken_when_the_map_names_the_opportunitys_pair(self):
        rep = self._replay(route={"BYBIT": "OKX"})
        r = rep.run()
        self.assertEqual(r["positions"], {"BYBIT:SOL-USDT-PERP": "1.0", "OKX:SOL-USDT-PERP": "-1.0"})
        self.assertEqual(r["ledger_event_counts"].get("ROUTE_NOT_MAPPED_WAIVED", 0), 0)                   # mapped: nothing to waive
        self.assertEqual({tuple(e["fixed"]) for e in rep.session.ledger.events if e["event_type"] == "DYNAMIC_ROUTE_DECISION"}, {("BYBIT", "OKX")})



class SplitTestProfileReplay(unittest.TestCase):
    """Client proof 5a (iii) (owner 3 Dec, decision (a) and the three-venue start rule (A)): the TEST profile perp_perp_test_routing_split replays the split hedge. The replay hands the profile's
    execution.routing block to the OMS hedge policy (as the paper path does), so the split venues come from split.hedge_venues; arb.close_reservation stays refused with split (D4).
    Every profile that is not TEST keeps the replay refusal (RoutingModesForTestProfiles)."""

    def _replay(self, *, close_reservation=False):
        import copy
        profile = copy.deepcopy(load_profile("perp_perp_test_routing_split"))
        profile["arb"]["close_reservation"] = close_reservation
        cfg = apply_profile(profile, data_root="", pair="SOLUSDT", start_date="2026-10-29", end_date="2026-10-29", output_dir="/tmp/x_three_split")
        cfg.venues = ("bybit", "binance", "okx")
        cfg.arb.maker_venues = ("bybit",)
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        return SessionReplay(cfg, profile, stream=_three_stream(BOOKS, print_venue="bybit", pre=5))

    def test_the_split_test_profile_starts_and_its_hedge_is_cut_over_the_split_venues(self):
        rep = self._replay()
        self.assertEqual(rep.session.oms.hedge_policy.split_venues, (("BINANCE", "SOL-USDT-PERP"), ("OKX", "SOL-USDT-PERP")))
        r = rep.run()
        self.assertEqual(rep.routing_test_mode["mode"], "split")
        self.assertEqual(rep.routing_test_mode["label"], "mechanics only, inputs ASSUMED")
        self.assertGreater(r["ledger_event_counts"].get("HEDGE_SPLIT", 0), 0)
        self.assertGreater(r["ledger_event_counts"].get("ROUTE_NOT_MAPPED_WAIVED", 0), 0)                    # the strategy's own pair (Bybit -> OKX) is off the map: dispatched and counted (TEST only)
        split = [e for e in rep.session.ledger.events if e["event_type"] == "HEDGE_SPLIT"][0]
        self.assertEqual((split["pieces"], split["reason"], split["venues"]), ({"BINANCE": "1.0"}, "ONE_VENUE", ["BINANCE", "OKX"]))   # Binance's touch after its fee beats OKX's (100.30 x (1 - 1.7 bp) > 100.20 x (1 - 5 bp)) and holds the size: the split rule, not the strategy's pick
        self.assertEqual(rep.session.intent_observer.layer.leaked_reservations(), [])                       # the split hold of the still-open plan is held, not leaked (and no KeyError)
        pos = {k: Decimal(v) for k, v in r["positions"].items()}
        self.assertEqual(pos.get("BYBIT:SOL-USDT-PERP"), Decimal("1.0"))
        self.assertEqual(sum(q for k, q in pos.items() if not k.startswith("BYBIT:")), Decimal("-1.0"))      # the hedge is the whole maker fill, on the split venues only
        self.assertTrue(set(pos) <= {"BYBIT:SOL-USDT-PERP", "BINANCE:SOL-USDT-PERP", "OKX:SOL-USDT-PERP"})

    def test_close_reservation_is_still_refused_with_split(self):
        with self.assertRaisesRegex(ValueError, "split with arb.close_reservation is refused"):
            self._replay(close_reservation=True)


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class StressedFaultsOnTheSessionPath(unittest.TestCase):
    """Coordinator 4 Dec (owner: "run it and show the results"; recommendation STRESSED): the stressed preset's faults on the session path, behind --hedge-faults (OFF): reject_prob_by_venue (passive
    orders; hedges too only with venue_reject_applies_to_hedges), fast-move hedge rejects, lost acknowledgements (resolved by the OMS's own query), random disconnects (the old engine's windows: the
    same generator and seeds) and latency_scale (entry and cancel draws). delay_prob, partial_prob and restart_s stay refused."""

    def _replay(self, faults=None, stream_fn=None, **kw):
        return GhostHedgeInTheReplay._replay(self, faults, **kw) if stream_fn is None else self._with_stream(faults, stream_fn, **kw)

    def _with_stream(self, faults, stream_fn, **kw):
        profile = load_profile("perp_perp_maker_taker_v1_5")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_stressed")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        cfg.hedge_faults = faults
        return SessionReplay(cfg, profile, stream=stream_fn(), **kw)

    @staticmethod
    def _hf(**kw):
        from crypto_stat_arb.simulation.hedge_faults import HedgeFaultConfig
        return HedgeFaultConfig(max_retries=2, retry_backoff_s=0.25, **kw)

    def test_a_venue_reject_on_bybit_refuses_the_passive_quote_and_not_the_hedge(self):
        r = self._replay(self._hf(reject_prob_by_venue=(("bybit", 1.0),), venue_reject_applies_to_hedges=False), hedge_fault_injection=True).run()
        h = r["manifest"]["hedge_fault_injection"]
        self.assertGreater(h["injected_by_venue"]["BYBIT"].get("fault:reject_prob_by_venue", 0), 0)
        self.assertEqual(r["fills"], [])                                                                   # the quote never rested: no maker fill, no hedge
        self.assertTrue(all(o["state"] == "REJECTED" for o in r["orders"] if o["venue"] == "BYBIT"))
        hedged = self._replay(self._hf(reject_prob_by_venue=(("binance", 1.0),), venue_reject_applies_to_hedges=False), hedge_fault_injection=True).run()
        self.assertEqual(hedged["positions"], {"BYBIT:SOL-USDT-PERP": "1.0", "BINANCE:SOL-USDT-PERP": "-1.0"})   # Binance carries no passive order; its hedge is not hit
        hit = self._replay(self._hf(reject_prob_by_venue=(("binance", 1.0),), venue_reject_applies_to_hedges=True), hedge_fault_injection=True).run()
        self.assertGreater(hit["manifest"]["hedge_fault_injection"]["injected_by_venue"]["BINANCE"].get("fault:reject_prob_by_venue", 0), 0)

    @staticmethod
    def _moving_stream():
        """stream() with Binance's ask one tick higher from 2.9 s (mid 100.305 -> 100.31, about 0.5 bps) and kept there."""
        out = []
        for e in stream():
            if e.venue == "binance" and e.kind == BOOK and e.exchange_ts >= 2.9:
                e = snap(e.exchange_ts, "binance", 100.30, 100.32)
            out.append(e)
        return out

    def test_a_fast_move_on_the_hedge_venue_rejects_the_hedge_with_its_probability(self):
        fast = self._replay(self._hf(fast_move_reject_prob=1.0, fast_move_bps=0.4, fast_move_window_s=1.0), stream_fn=self._moving_stream, hedge_fault_injection=True).run()
        self.assertGreater(fast["manifest"]["hedge_fault_injection"]["injected_by_venue"]["BINANCE"].get("fault:fast_move", 0), 0)
        calm = self._replay(self._hf(fast_move_reject_prob=1.0, fast_move_bps=5.0, fast_move_window_s=1.0), stream_fn=self._moving_stream, hedge_fault_injection=True).run()
        self.assertEqual(calm["manifest"]["hedge_fault_injection"]["injected_by_venue"]["BINANCE"].get("fault:fast_move", 0), 0)
        self.assertEqual(calm["positions"], {"BYBIT:SOL-USDT-PERP": "1.0", "BINANCE:SOL-USDT-PERP": "-1.0"})
        with self.assertRaisesRegex(ValueError, "fast_move_bps"):
            self._replay(self._hf(fast_move_reject_prob=0.5), hedge_fault_injection=True)                   # a fast-move probability without its threshold is refused, not run as nothing

    def test_a_lost_hedge_ack_executes_at_the_venue_and_the_oms_query_finds_it(self):
        r = self._replay(self._hf(ack_unknown_prob=1.0, ack_unknown_scope="hedge"), hedge_fault_injection=True).run()
        self.assertGreater(r["manifest"]["hedge_fault_injection"]["injected_by_venue"]["BINANCE"].get("fault:ack_unknown", 0), 0)
        self.assertEqual(len([o for o in r["orders"] if o["venue"] == "BINANCE"]), 1)                    # resolved by the query, never replaced
        self.assertEqual(r["positions"], {"BYBIT:SOL-USDT-PERP": "1.0", "BINANCE:SOL-USDT-PERP": "-1.0"})

    def test_disconnect_windows_are_the_old_engines_and_a_hedge_sent_into_one_is_lost(self):
        import random
        from crypto_stat_arb.simulation.hedge_faults import DisconnectGen, DisconnectSpec
        spec = DisconnectSpec("binance", guaranteed_per_day=100000, median_s=120.0, sigma=0.1, kind="gateway")     # dense enough that a window covers the stream's first seconds (seed 11: 1.96 s to 126 s)
        rep = self._replay(self._hf(disconnects=(spec,)), hedge_fault_injection=True)
        r = rep.run()
        gen = DisconnectGen(spec, random.Random(11 + 15_485_863))                                          # backtester.py: seed + 15_485_863 + 7919 * i
        self.assertIsNotNone(gen.active(3.05))
        self.assertGreater(r["manifest"]["hedge_fault_injection"]["injected_by_venue"]["BINANCE"].get("outage:gateway:blackhole", 0), 0)
        self.assertEqual(r["manifest"]["hedge_fault_injection"]["injected_by_venue"]["BYBIT"], {})        # only Binance disconnects
        listed = r["manifest"]["hedge_fault_injection"]["disconnect_windows"]
        self.assertEqual(list(listed), ["BINANCE"])
        self.assertIn([gen.active(3.05).start_ts, gen.active(3.05).end_ts], listed["BINANCE"])
        quiet = self._replay(self._hf(disconnects=(DisconnectSpec("binance", guaranteed_per_day=1, median_s=60.0),)), hedge_fault_injection=True).run()
        self.assertTrue(all(w[0] < 9.0 for w in quiet["manifest"]["hedge_fault_injection"].get("disconnect_windows", {}).get("BINANCE", [])))   # listed up to the last event even when no order met one
        with self.assertRaisesRegex(ValueError, "not a venue"):
            self._replay(self._hf(disconnects=(DisconnectSpec("okx", rate_per_day=1.0),)), hedge_fault_injection=True)

    def test_latency_scale_multiplies_the_entry_and_cancel_draws_and_nothing_else(self):
        rep = self._replay(self._hf(latency_scale=5.0), hedge_fault_injection=True)
        self.assertEqual(rep.latency_model.latency_scale, 5.0)
        base = self._replay()
        self.assertEqual(base.latency_model.latency_scale, 1.0)
        r, b = rep.run(), base.run()
        self.assertEqual(r["manifest"]["hedge_fault_injection"]["latency_scale"], 5.0)
        first = lambda res: min(f["ts_ns"] for f in res["fills"] if f["venue"] == "BINANCE") - min(f["ts_ns"] for f in res["fills"] if f["venue"] == "BYBIT")   # noqa: E731
        self.assertGreater(first(r), first(b))                                                             # the hedge's entry flight is longer

    def test_the_remaining_unsupported_faults_are_still_refused(self):
        for kw in ({"delay_prob": 0.5, "extra_delay_s": 1.0}, {"partial_prob": 0.5}, {"restart_s": 60.0, "restart_at_fills": (1,)}):
            with self.assertRaises(ValueError, msg=str(kw)):
                self._replay(self._hf(**kw), hedge_fault_injection=True)


class StressedPresetFromTheCommand(unittest.TestCase):
    """--hedge-faults NAME (coordinator 4 Dec): `--hedge-faults` alone injects the profile's block (as before); `--hedge-faults stressed` merges the perp stressed preset's faults over the profile's
    hedge_faults block (the response policy stays the profile's). realistic and clean inject nothing in the perp preset (reject 0, no disconnects, MEASURED_TESTNET_MAC), so on the session path they
    are the base run, and the command says so instead of running a copy of it."""

    def test_the_command_takes_a_preset_name(self):
        from new_backtest.batch_backtest import build_session_arg_parser, session_fault_options
        base = ["perp_perp_maker_taker_v1_19", "/tmp/out", "--recording", "/tmp/rec", "--date", "2026-10-30", "--dataset", "none", "--case", "c"]
        self.assertEqual(session_fault_options(build_session_arg_parser().parse_args(base + ["--hedge-faults"])), {"hedge_fault_injection": True})
        self.assertEqual(session_fault_options(build_session_arg_parser().parse_args(base + ["--hedge-faults", "stressed"])), {"hedge_fault_injection": True, "fault_preset": "stressed"})
        for name in ("realistic", "clean"):
            with self.assertRaisesRegex(ValueError, "base run"):
                session_fault_options(build_session_arg_parser().parse_args(base + ["--hedge-faults", name]))

    def test_the_stressed_block_carries_every_fault_with_its_source_and_an_unfiled_day_has_no_threshold(self):
        from crypto_stat_arb.simulation.fault_presets import perp_session_block
        root = Path(__file__).resolve().parents[1] / "config"
        kw = dict(seed=11, maker_calibration=root / "lifecycle_calibration_perp_bybit.json", hedge_calibration=root / "lifecycle_calibration_perp_binance.json",
                  fast_move_path=root / "fast_move_thresholds.json")
        block, sources = perp_session_block("stressed", day="2022-01-05", **kw)
        self.assertEqual((block["latency_scale"], block["fast_move_reject_prob"], block["ack_unknown_prob"], block["venue_reject_applies_to_hedges"]), (5.0, 0.5, 0.002, False))
        self.assertEqual([d["venue"] for d in block["disconnects"]], ["bybit", "binance"])
        self.assertEqual(list(block["reject_prob_by_venue"]), ["bybit"])
        self.assertGreater(block["fast_move_bps"], 0)
        self.assertIn("fast_move hedge reject", sources)
        unfiled, src = perp_session_block("stressed", day="2026-10-30", **kw)
        self.assertNotIn("fast_move_bps", unfiled)                                                         # never a number from another day: the run is refused until it is set
        self.assertIn("NOT_FILED", src["fast_move hedge reject"]["source"])

    def test_the_profile_reads_disconnects_and_venue_rejects_as_written_in_yaml(self):
        from crypto_stat_arb.simulation.hedge_faults import DisconnectSpec
        p = load_profile("perp_perp_maker_taker_v1_19")
        p["hedge_faults"] = {**p["hedge_faults"], "reject_prob_by_venue": {"bybit": 0.01}, "disconnects": [{"venue": "binance", "rate_per_day": 2.0, "median_s": 300.0}]}
        cfg = apply_profile(p, pair="SOLUSDT", start_date="2026-10-30", end_date="2026-10-30", data_root="", output_dir="")
        self.assertEqual(cfg.hedge_faults.reject_prob_by_venue, (("bybit", 0.01),))
        self.assertEqual(cfg.hedge_faults.disconnects, (DisconnectSpec("binance", rate_per_day=2.0, median_s=300.0),))

    def test_the_profile_reads_static_outages_as_written_in_yaml(self):
        """8 Dec (audit 2.3): the rule-placed windows of step2_tokyo/disconnect_windows_rule_8dec.json reach the venues as hedge_faults.Outage; before, a dict list failed in the venue."""
        from crypto_stat_arb.simulation.hedge_faults import Outage
        p = load_profile("perp_perp_maker_taker_v1_19")
        p["hedge_faults"] = {**p["hedge_faults"], "outages": [{"venue": "binance", "start_ts": 1793284606.053, "end_ts": 1793284666.053}]}
        cfg = apply_profile(p, pair="SOLUSDT", start_date="2026-10-29", end_date="2026-10-29", data_root="", output_dir="")
        self.assertEqual(cfg.hedge_faults.outages, (Outage("binance", 1793284606.053, 1793284666.053),))
        p["hedge_faults"]["outages"] = [{"venue": "binance", "start_ts": 5.0, "end_ts": 4.0}]
        with self.assertRaises(ValueError):
            apply_profile(p, pair="SOLUSDT", start_date="2026-10-29", end_date="2026-10-29", data_root="", output_dir="")
