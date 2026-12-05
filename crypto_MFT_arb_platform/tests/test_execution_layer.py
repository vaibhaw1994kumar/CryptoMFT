"""Canonical execution layer, phase 0 acceptance: intents, journal-before-send, mandatory price cap, hedge only after a fill,
one live hedge child, profile switches. The mutation checks at the bottom are the ones gate 0 names: each mutation must be REFUSED
(a test here fails if the mutated engine were accepted)."""
from __future__ import annotations

import dataclasses
import unittest

import pytest

from new_backtest.arb_strategy import ArbLeg
from new_backtest.execution import ExecutionConfig, ExecutionConfigError, ExecutionLayer, IntentError, IntentState, Role
from new_backtest.hedge_faults import HedgeFaultConfig
from new_backtest.profiles import ProfileError, apply_profile, load_profile

from test_maker_order_lifetime import BINANCE, BYBIT, Harness


def layer(**kw) -> ExecutionLayer:
    cfg = ExecutionConfig(**kw.pop("cfg", {}))
    return ExecutionLayer(cfg, instrument="SOLUSDT", **kw)


def primary(xl: ExecutionLayer, qty=2.0):
    return xl.open_intent(role=Role.PRIMARY, side="buy", qty=qty, venues=(BYBIT,), worst_price=100.0, now=1.0, signal_id=7, reason="maker leg")


def hedge_leg(qty=2.0, px=99.0, venue=BINANCE, side="sell") -> ArbLeg:
    return ArbLeg(venue=venue, side=side, qty=qty, limit_price=px, is_taker=True, expected_price=px, fee_bps=5.0)


class IntentTests(unittest.TestCase):
    def test_intent_ids_are_deterministic_and_the_journal_holds_the_intent_before_any_child(self):
        xl = layer()
        p = primary(xl)
        self.assertEqual(p.intent_id, "sig7-P1")
        self.assertEqual([j["event"] for j in xl.journal], ["intent"])             # journaled at open, before the first child exists
        xl.child_sent(p, 11, 11, "PASSIVE", 1.0)
        self.assertEqual([j["event"] for j in xl.journal if j["event"] != "state"], ["intent", "child"])
        self.assertEqual(p.state, IntentState.WORKING)
        h = xl.open_intent(role=Role.HEDGE, side="sell", qty=2.0, venues=(BINANCE,), worst_price=98.0, now=2.0, signal_id=7,
                           parent=p, parent_filled_qty=2.0)
        self.assertEqual((h.intent_id, h.parent_id), ("sig7-H1", "sig7-P1"))

    def test_a_full_journal_counts_what_it_drops_and_says_so_in_the_report(self):
        """W2a (owner 17 Nov; audit A2 0.2d): the journal stopped at 200,000 records without a word. It still stops there; every record not kept is counted and the report carries a flag.
        A run that stays under the cap has neither key (its report is unchanged). A sink, when set, receives each record as it is appended."""
        from unittest import mock
        import crypto_stat_arb.ems.layer as layer_module
        xl = layer()
        primary(xl)
        self.assertNotIn("journal_truncated", xl.report())
        self.assertNotIn("journal_records_dropped", xl.report())
        streamed = []
        xl.journal.sink = streamed.append
        with mock.patch.object(layer_module, "JOURNAL_MAX", 3):
            xl2 = layer()
            xl2.journal.sink = streamed.append
            for n in range(5):
                xl2.open_intent(role=Role.PRIMARY, side="buy", qty=1.0, venues=(BYBIT,), worst_price=100.0, now=float(n), signal_id=100 + n, reason="maker leg")
            rep = xl2.report()
            self.assertEqual(len(xl2.journal), 3)
            self.assertEqual((rep["journal_entries"], rep["journal_truncated"], rep["journal_records_dropped"]), (3, True, 2))
            self.assertEqual(len(xl2.intents), 5)                                  # the intents themselves are all there: only the journal is capped
        self.assertEqual(streamed, list(xl2.journal))                              # the sink saw exactly the records the journal kept, in order

    def test_bad_intents_are_refused(self):
        xl = layer()
        with self.assertRaises(Exception):
            xl.open_intent(role="bogus", side="buy", qty=1.0, venues=(BYBIT,), worst_price=1.0, now=0.0, signal_id=1)
        with self.assertRaises(Exception):
            xl.open_intent(role=Role.PRIMARY, side="buy", qty=0.0, venues=(BYBIT,), worst_price=1.0, now=0.0, signal_id=1)

    def test_state_follows_fills(self):
        xl = layer()
        p = primary(xl, qty=2.0)
        xl.child_sent(p, 11, 11, "PASSIVE", 1.0)
        xl.note_filled(p, 0.5)
        self.assertEqual(p.state, IntentState.PARTIALLY_DONE)
        xl.note_filled(p, 1.5)
        self.assertEqual(p.state, IntentState.DONE)


class RiskRuleTests(unittest.TestCase):
    def test_a_hedge_exists_only_for_a_quantity_already_filled(self):
        xl = layer()
        p = primary(xl)
        with self.assertRaises(IntentError):
            xl.open_intent(role=Role.HEDGE, side="sell", qty=2.0, venues=(BINANCE,), worst_price=98.0, now=1.0, signal_id=7, parent=p,
                           parent_filled_qty=0.0)
        with self.assertRaises(IntentError):                                        # a hedge needs its parent
            xl.open_intent(role=Role.HEDGE, side="sell", qty=2.0, venues=(BINANCE,), worst_price=98.0, now=1.0, signal_id=7)
        sim = layer(dispatch_mode="simultaneous")                                    # Method B hedges before the fill on purpose
        sim.open_intent(role=Role.HEDGE, side="sell", qty=2.0, venues=(BINANCE,), worst_price=98.0, now=1.0, signal_id=7,
                        parent=primary(sim), parent_filled_qty=0.0)

    def test_the_price_cap_is_mandatory_and_every_child_stays_inside_it(self):
        xl = layer()
        p = primary(xl)
        with self.assertRaises(IntentError):
            xl.open_intent(role=Role.HEDGE, side="sell", qty=2.0, venues=(BINANCE,), worst_price=None, now=1.0, signal_id=7, parent=p,
                           parent_filled_qty=2.0)
        h = xl.open_intent(role=Role.HEDGE, side="sell", qty=2.0, venues=(BINANCE,), worst_price=98.0, now=1.0, signal_id=7, parent=p,
                           parent_filled_qty=2.0)
        xl.check(h, hedge_leg(px=98.0))                                              # at the cap: fine
        xl.check(h, hedge_leg(px=98.5))                                              # inside the cap (sell above worst): fine
        with self.assertRaises(IntentError):
            xl.check(h, hedge_leg(px=0.0))                                           # an uncapped sell is refused
        buy = xl.open_intent(role=Role.HEDGE, side="buy", qty=2.0, venues=(BINANCE,), worst_price=101.0, now=1.0, signal_id=7, parent=p,
                             parent_filled_qty=2.0)
        with self.assertRaises(IntentError):
            xl.check(buy, hedge_leg(px=float("inf"), side="buy"))                    # an uncapped buy is refused

    def test_wrong_side_venue_or_size_is_refused(self):
        xl = layer()
        p = primary(xl)
        h = xl.open_intent(role=Role.HEDGE, side="sell", qty=2.0, venues=(BINANCE,), worst_price=98.0, now=1.0, signal_id=7, parent=p,
                           parent_filled_qty=2.0)
        for bad in (hedge_leg(side="buy", px=99.0), hedge_leg(venue=BYBIT), hedge_leg(qty=3.0)):
            with self.assertRaises(IntentError):
                xl.check(h, bad)

    def test_one_live_hedge_child_is_counted_or_refused(self):
        for mode, refuses in (("count", False), ("enforce", True)):
            xl = layer(cfg={"one_hedge_child": mode})
            p = primary(xl)
            h = xl.open_intent(role=Role.HEDGE, side="sell", qty=2.0, venues=(BINANCE,), worst_price=98.0, now=1.0, signal_id=7, parent=p,
                               parent_filled_qty=2.0)
            xl.check(h, hedge_leg(px=98.5))
            xl.child_sent(h, 21, 21, "IOC_CAPPED", 1.0)
            if refuses:
                with self.assertRaises(IntentError):
                    xl.check(h, hedge_leg(px=98.5))
            else:
                xl.check(h, hedge_leg(px=98.5))
                self.assertEqual(xl.counts["one_hedge_child_violations"], 1)
            xl.child_closed(21)
            xl.check(h, hedge_leg(px=98.5))                                          # the first child is closed: a retry is fine
            self.assertEqual(xl.counts["one_hedge_child_violations"], 1)             # enforce counts the refused attempt too; no new one after the close

    def test_a_ghost_stays_live_after_the_strategy_wrote_it_off(self):
        xl = layer()
        p = primary(xl)
        h = xl.open_intent(role=Role.HEDGE, side="sell", qty=2.0, venues=(BINANCE,), worst_price=98.0, now=1.0, signal_id=7, parent=p,
                           parent_filled_qty=2.0)
        xl.child_sent(h, 21, 21, "IOC_CAPPED", 1.0)
        xl.child_closed(21)                                                          # _hedge_failed
        xl.child_ghosted(21)                                                         # ...but a copy is delivered at reconnect
        xl.check(h, hedge_leg(px=98.5))                                              # the retry goes out: two children live
        self.assertEqual(xl.counts["one_hedge_child_violations"], 1)
        self.assertEqual(xl.violations[0]["ghost"], [21])

    def test_retarget_moves_the_cap_only_under_the_touch_slack_rule(self):
        xl = layer()
        p = primary(xl)
        h = xl.open_intent(role=Role.HEDGE, side="sell", qty=2.0, venues=(BINANCE,), worst_price=98.0, now=1.0, signal_id=7, parent=p,
                           parent_filled_qty=2.0)
        xl.retarget(h, 97.0, qty=1.0, reason="retry")
        self.assertEqual(h.worst_price, 97.0)
        fixed = layer(cfg={"hedge": {"tactic": "IOC_CAPPED", "cap": "conditional_edge_breakeven"}})      # a cap rule fixed for the intent (Phase 3 Part 3: an unknown value such as "fixed" is now refused at load)
        q = primary(fixed)
        f = fixed.open_intent(role=Role.HEDGE, side="sell", qty=2.0, venues=(BINANCE,), worst_price=98.0, now=1.0, signal_id=7, parent=q,
                              parent_filled_qty=2.0)
        with self.assertRaises(IntentError):
            fixed.retarget(f, 97.0, qty=1.0, reason="retry")

class ConfigTests(unittest.TestCase):
    def test_unknown_keys_and_bad_values_are_errors(self):
        with self.assertRaises(ExecutionConfigError):
            ExecutionConfig(pairing="bogus")
        with self.assertRaises(ExecutionConfigError):
            ExecutionConfig(hedge={"tactic": "IOC_CAPPED", "bogus": 1})
        with self.assertRaises(ExecutionConfigError):
            ExecutionConfig(one_hedge_child="sometimes")

    def test_pairing_must_match_the_arb_mode_and_maker_maker_waits_for_phase_3(self):
        with self.assertRaises(NotImplementedError):
            Harness(cfg_kw={"execution": ExecutionConfig(pairing="maker_maker")})
        with self.assertRaises(ValueError):
            Harness(cfg_kw={"execution": ExecutionConfig(pairing="taker_taker")})


    def test_pairing_none_is_a_market_making_quote_and_needs_the_inventory_cap(self):
        """Owner 13 Nov, CR-MQ part 2: pairing none has one post-only child and no hedge; it needs execution.quote.inventory_cap_base and nothing else may carry a quote block."""
        ok = ExecutionConfig(pairing="none", quote={"inventory_cap_base": 5})
        self.assertEqual(ok.as_dict()["quote"], {"inventory_cap_base": 5})
        for bad in (dict(pairing="none"), dict(pairing="none", quote={"inventory_cap_base": 0}), dict(pairing="none", quote={"inventory_cap_base": True}),
                    dict(pairing="none", quote={"inventory_cap_base": 5, "other": 1}), dict(pairing="maker_taker", quote={"inventory_cap_base": 5})):
            with self.assertRaises(ExecutionConfigError, msg=str(bad)):
                ExecutionConfig(**bad)

    def test_an_arb_config_has_no_quote_key_so_its_identity_is_unchanged(self):
        """Every existing profile's execution hash must not move: the new key is absent from as_dict unless set."""
        for pairing in ("maker_taker", "taker_taker", "maker_maker"):
            self.assertNotIn("quote", ExecutionConfig(pairing=pairing).as_dict())

    def test_the_quote_gate_counts_filled_plus_resting_per_side_and_never_refuses_a_reducing_leg(self):
        from crypto_stat_arb.ems.risk import ReservationBook
        book = ReservationBook()
        self.assertEqual(book.quote_breach(10.0, [("V", "buy", 10.0)], 0.0), "")                       # exactly at the cap
        self.assertEqual(book.quote_breach(10.0, [("V", "buy", 10.5)], 0.0), "inventory_cap")
        self.assertEqual(book.quote_breach(10.0, [("V", "buy", 1.0)], 9.5), "inventory_cap")           # filled 9.5 + 1.0
        self.assertEqual(book.quote_breach(10.0, [("V", "sell", 5.0)], 9.5), "")                       # a sell reduces it
        self.assertEqual(book.quote_breach(10.0, [("V", "sell", 20.0)], 9.5), "inventory_cap")         # but not through to below -cap (9.5 - 20 = -10.5)
        book.reserve("i1", "V", "buy", 8.0)
        self.assertEqual(book.quote_breach(10.0, [("V", "buy", 3.0)], 0.0), "inventory_cap")           # resting 8 + 3
        self.assertEqual(book.quote_breach(10.0, [("V", "sell", 3.0)], 0.0), "")                       # the other side has its own room


class ProfileTests(unittest.TestCase):
    def _doc(self, name="perp_perp_maker_taker_v1", **execution):
        doc = load_profile(name)
        doc["execution"] = {**(doc.get("execution") or {}), **execution}
        return doc

    def _apply(self, doc):
        return apply_profile(doc, data_root="data", pair="SOLUSDT", start_date="2022-01-05", end_date="2022-01-05", latency_sensitivity="test")

    def test_both_profiles_carry_the_block_and_differ_only_in_the_two_enforcement_switches(self):
        a, b = self._apply(self._doc("legacy_v0")), self._apply(self._doc())
        da, db = a.execution.as_dict(), b.execution.as_dict()
        self.assertEqual((da["primary"].pop("price_rule"), db["primary"].pop("price_rule")), ("naive_edge", "conditional_edge"))
        self.assertEqual((da["primary"]["tactic"], da["primary"]["placement"]), ("PASSIVE", "deep"))     # both rest at the edge-required price
        self.assertEqual((da.pop("one_hedge_child"), da.pop("risk_reservation")), ("count", "count"))       # legacy: behaviour kept
        self.assertEqual((db.pop("one_hedge_child"), db.pop("risk_reservation")), ("enforce", "enforce"))   # canonical contract
        self.assertEqual(da, db)
        self.assertEqual(b.execution.pairing, b.arb.mode)
        self.assertIn("config_sha256", b.release_identity["execution"])              # recorded in the release identity

    def test_the_one_hedge_child_and_risk_reservation_rules_cannot_be_switched_off_in_perp(self):
        with self.assertRaises(ProfileError):
            self._apply(self._doc(one_hedge_child="off"))
        with self.assertRaises(ProfileError):
            self._apply(self._doc(risk_reservation="off"))
        self._apply(self._doc("legacy_v0", one_hedge_child="off"))                   # the comparison baseline is exempt by name

    def test_the_price_cap_switch_is_calibrated_until_the_cap_decision_and_is_on_in_both_profiles(self):
        from new_backtest.profiles import switch_table
        for name in ("legacy_v0", "perp_perp_maker_taker_v1"):
            doc = self._doc(name)
            row = next(r for r in switch_table(doc) if r["switch"] == "execution.price_cap_required")
            self.assertEqual((row["class"], row["value"]), ("CALIBRATED", True), name)
            self.assertTrue(self._apply(doc).execution.price_cap_required)
        off = self._apply(self._doc(price_cap_required=False))                       # allowed while CALIBRATED; recorded in the switch table
        self.assertFalse(off.execution.price_cap_required)

    def test_pairing_none_is_refused_in_an_arb_profile(self):
        with self.assertRaises(ProfileError) as cm:
            self._apply(self._doc(pairing="none", quote={"inventory_cap_base": 5}))
        self.assertIn("never an arb profile", str(cm.exception))
        with self.assertRaises(ProfileError):
            self._apply(self._doc("legacy_v0", pairing="none", quote={"inventory_cap_base": 5}))

    def test_a_bad_block_is_a_profile_error(self):
        with self.assertRaises(ProfileError):
            self._apply(self._doc(bogus_key=1))


def maker_filled(h: Harness):
    h.book(0.5, BYBIT)
    h.book(0.5, BINANCE)
    h.send_maker(1.0)
    h.sell_trade(5.0, BYBIT, volume=2.5)                                             # fills the maker bid (2.0) -> the hedge is sent


class EngineIntegrationTests(unittest.TestCase):
    def test_maker_fill_creates_a_hedge_intent_for_the_filled_quantity_and_children_carry_intent_ids(self):
        h = Harness()
        maker_filled(h)
        xl = h.bt.xl
        p, hed = xl.intents["sig1-P1"], xl.intents["sig1-H1"]
        self.assertEqual((p.role, hed.role, hed.parent_id), ("primary", "hedge", "sig1-P1"))
        self.assertEqual(hed.qty, 2.0)
        self.assertEqual(p.state, IntentState.DONE)                                  # the maker order filled in full
        orders = {o.order_id: o for o in h.bt.pending.in_flight()}
        hedge_orders = [o for o in orders.values() if o.is_hedge]
        self.assertEqual([o.intent_id for o in hedge_orders], ["sig1-H1"])
        # the journal holds each intent before its first child
        seq = [(j["event"], j.get("intent_id")) for j in xl.journal]
        self.assertLess(seq.index(("intent", "sig1-P1")), seq.index(("child", "sig1-P1")))
        self.assertLess(seq.index(("intent", "sig1-H1")), seq.index(("child", "sig1-H1")))
        self.assertLess(seq.index(("child", "sig1-P1")), seq.index(("intent", "sig1-H1")))          # the hedge intent appears only after the maker child
        # the cap is the hedge-venue touch moved by max(max_walk_bps, 5) bps, computed independently of the strategy's limit
        touch = h.bt.books[BINANCE].best_bid
        self.assertAlmostEqual(hed.worst_price, touch - touch * max(h.bt.config.arb.max_walk_bps, 5.0) / 10_000.0, places=9)
        self.assertAlmostEqual(hedge_orders[0].limit_price, hed.worst_price, places=9)
        self.assertEqual(h.bt.xl.counts["one_hedge_child_violations"], 0)

    def test_the_result_carries_the_execution_report(self):
        h = Harness()
        maker_filled(h)
        rep = h.bt.xl.report()
        self.assertEqual(rep["intents"], 2)
        self.assertEqual(rep["counts"]["children_PASSIVE"], 1)
        self.assertEqual(rep["counts"]["children_IOC_CAPPED"], 1)
        self.assertEqual(rep["one_hedge_child_mode"], "count")

    # ── gate 0 mutation checks: each mutated engine must be refused ──
    def test_mutation_removing_the_price_cap_is_refused(self):
        h = Harness()
        h.book(0.5, BYBIT)
        h.book(0.5, BINANCE)
        real = h.bt.strategy.hedge_leg
        h.bt.strategy.hedge_leg = lambda sig, qty, book: dataclasses.replace(real(sig, qty, book), limit_price=0.0)   # an uncapped sell
        h.send_maker(1.0)
        with self.assertRaises(IntentError):
            h.sell_trade(5.0, BYBIT, volume=2.5)

    def test_mutation_creating_a_hedge_before_the_fill_is_refused(self):
        h = Harness()
        h.book(0.5, BYBIT)
        h.book(0.5, BINANCE)
        sig = h.send_maker(1.0)
        parent = h.bt._primary_intent[sig.signal_id]
        with self.assertRaises(IntentError):
            h.bt.xl.open_intent(role=Role.HEDGE, side="sell", qty=2.0, venues=(BINANCE,), worst_price=98.0, now=1.0, signal_id=sig.signal_id,
                                parent=parent, parent_filled_qty=parent.filled_qty)         # nothing filled yet

    def test_mutation_two_live_hedge_children_is_refused_in_enforce_mode(self):
        h = Harness(cfg_kw={"execution": ExecutionConfig(one_hedge_child="enforce")})
        maker_filled(h)
        hed = h.bt.xl.intents["sig1-H1"]
        leg = hedge_leg(px=hed.worst_price)
        with self.assertRaises(IntentError):
            h.bt._send_leg(leg, h.bt._trackers[1].signal, 5.0, is_hedge=True, intent=hed)    # a second child while the first is live

    def test_sending_without_an_intent_is_impossible(self):
        h = Harness()
        h.book(0.5, BYBIT)
        with self.assertRaises(TypeError):
            h.bt._send_leg(hedge_leg(), None, 1.0)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class TacticChoiceTests(unittest.TestCase):
    """Gap F: choose_tactic is one pure function with a reason code per branch; the switch is the single tactic switch for every strategy, off by default, refused with the arb pairing;
    MARKET_BANDED is for the market-making pairing only and only for the emergency reasons (time to limit, breaker flatten)."""

    def state(self, **kw):
        from crypto_stat_arb.ems.tactics import MarketState
        base = dict(book_age_s=0.1, spread_bps=2.0, volatility_bucket="normal", inventory_age_s=0.0, inventory_pressure=0.0, time_to_limit_s=None, breaker_flatten=False)
        base.update(kw)
        return MarketState(**base)

    def pick(self, mm=True, **kw):
        from crypto_stat_arb.ems.tactics import choose_tactic
        c = choose_tactic(self.state(**kw), allow_market_banded=mm)
        return c.tactic, c.reason

    def test_breaker_flatten_is_a_banded_market_order_and_is_not_blocked_by_book_age(self):
        self.assertEqual(self.pick(breaker_flatten=True, inventory_pressure=0.4), ("MARKET_BANDED", "BREAKER_FLATTEN"))
        self.assertEqual(self.pick(breaker_flatten=True, book_age_s=3.0), ("MARKET_BANDED", "BREAKER_FLATTEN"))

    def test_stale_book_never_gets_an_aggressive_tactic_unless_the_breaker_orders_flat(self):
        self.assertEqual(self.pick(book_age_s=0.6, inventory_pressure=1.5, time_to_limit_s=1.0), ("PASSIVE", "BOOK_STALE_NO_AGGRESSION"))

    def test_time_to_limit_with_inventory_flattens_with_a_banded_market_order(self):
        self.assertEqual(self.pick(inventory_pressure=0.2, time_to_limit_s=20.0), ("MARKET_BANDED", "TIME_TO_LIMIT_FLATTEN"))

    def test_time_to_limit_on_a_very_wide_spread_uses_the_capped_ioc(self):
        self.assertEqual(self.pick(inventory_pressure=0.2, time_to_limit_s=5.0, spread_bps=40.0), ("IOC_CAPPED", "TIME_TO_LIMIT_WIDE_SPREAD_CAPPED"))

    def test_time_to_limit_without_inventory_has_nothing_to_flatten_and_before_the_lead_does_not_flatten(self):
        self.assertEqual(self.pick(inventory_pressure=0.0, time_to_limit_s=1.0), ("PASSIVE", "DEFAULT_PASSIVE"))
        self.assertEqual(self.pick(inventory_pressure=0.2, time_to_limit_s=20.5), ("PASSIVE", "DEFAULT_PASSIVE"))

    def test_inventory_at_the_limit_is_a_normal_exit_and_gets_a_capped_ioc_never_a_market_order(self):
        for kw in (dict(inventory_pressure=1.0), dict(inventory_pressure=1.4, spread_bps=25.0), dict(inventory_pressure=1.0, spread_bps=45.0)):
            self.assertEqual(self.pick(**kw), ("IOC_CAPPED", "INVENTORY_AT_LIMIT_CAPPED"), kw)

    def test_a_wide_spread_keeps_every_soft_reason_passive(self):
        for kw in (dict(inventory_pressure=0.7), dict(inventory_pressure=0.3, inventory_age_s=120.0), dict(inventory_pressure=0.4, volatility_bucket="high")):
            self.assertEqual(self.pick(spread_bps=10.5, **kw), ("PASSIVE", "SPREAD_WIDE_STAY_PASSIVE"), kw)

    def test_soft_pressure_aged_inventory_and_high_volatility_reduce_with_a_capped_ioc(self):
        self.assertEqual(self.pick(inventory_pressure=0.6), ("IOC_CAPPED", "INVENTORY_PRESSURE_REDUCE"))
        self.assertEqual(self.pick(inventory_pressure=0.59), ("PASSIVE", "DEFAULT_PASSIVE"))
        self.assertEqual(self.pick(inventory_pressure=0.1, inventory_age_s=60.0), ("IOC_CAPPED", "INVENTORY_AGED"))
        self.assertEqual(self.pick(inventory_pressure=0.0, inventory_age_s=600.0), ("PASSIVE", "DEFAULT_PASSIVE"))
        self.assertEqual(self.pick(inventory_pressure=0.25, volatility_bucket="high"), ("IOC_CAPPED", "HIGH_VOL_WITH_INVENTORY"))
        self.assertEqual(self.pick(inventory_pressure=0.24, volatility_bucket="high"), ("PASSIVE", "DEFAULT_PASSIVE"))

    def test_default_is_passive(self):
        self.assertEqual(self.pick(), ("PASSIVE", "DEFAULT_PASSIVE"))

    def test_every_reason_code_is_reachable_and_documented(self):
        from crypto_stat_arb.ems.tactics import TACTIC_CHOICE_REASONS
        seen = {self.pick(breaker_flatten=True)[1], self.pick(mm=False, breaker_flatten=True)[1], self.pick(book_age_s=0.6)[1], self.pick(inventory_pressure=0.2, time_to_limit_s=1.0)[1],
                self.pick(inventory_pressure=0.2, time_to_limit_s=1.0, spread_bps=40.0)[1], self.pick(mm=False, inventory_pressure=0.2, time_to_limit_s=1.0)[1],
                self.pick(inventory_pressure=1.0)[1], self.pick(spread_bps=11.0)[1], self.pick(inventory_pressure=0.7)[1], self.pick(inventory_pressure=0.1, inventory_age_s=61.0)[1],
                self.pick(inventory_pressure=0.3, volatility_bucket="high")[1], self.pick()[1]}
        from crypto_stat_arb.ems.tactics import TacticChoiceConfig, choose_tactic
        lq = TacticChoiceConfig(liquidity_aware=True)
        seen |= {choose_tactic(self.state(inventory_pressure=0.7, expected_fill_time_s=5.0, expected_wait_cost_bps=0.1), lq).reason,
                 choose_tactic(self.state(inventory_pressure=0.7, order_qty=10.0, executable_depth_within_cap=10.0), lq).reason,
                 choose_tactic(self.state(inventory_pressure=0.7, order_qty=10.0, executable_depth_within_cap=4.0), lq).reason}
        gap = TacticChoiceConfig(liquidity_aware=True, gap_aware=True, flicker_weight=1.0)                              # owner 14 Nov: the two depth-quality reasons (gap_aware, default off)
        seen |= {choose_tactic(self.state(inventory_pressure=0.2, time_to_limit_s=1.0, order_qty=10.0, depth_to_first_gap=4.0, gap_status="GAP"), gap, allow_market_banded=True).reason,
                 choose_tactic(self.state(inventory_pressure=0.7, order_qty=10.0, executable_depth_within_cap=10.0, flicker=0.5), gap).reason}
        seen |= {choose_tactic(self.state(inventory_pressure=0.7, order_qty=10.0, split_market_qty=4.0, split_limit_qty=6.0), TacticChoiceConfig(order_split=True)).reason}        # step E
        self.assertEqual(seen, set(TACTIC_CHOICE_REASONS))

    def grid(self):
        import itertools
        for age, spread, vol, inv_age, pressure, ttl, brk in itertools.product((0.0, 0.4, 0.6), (1.0, 10.0, 20.0, 35.0), ("low", "normal", "high"), (0.0, 30.0, 90.0),
                                                                              (0.0, 0.1, 0.3, 0.7, 1.0, 1.6), (None, 100.0, 20.0, 3.0), (False, True)):
            yield self.state(book_age_s=age, spread_bps=spread, volatility_bucket=vol, inventory_age_s=inv_age, inventory_pressure=pressure, time_to_limit_s=ttl, breaker_flatten=brk)

    def test_limit_market_banded_only_for_the_emergency_reasons_over_every_state(self):
        from crypto_stat_arb.ems.tactics import MARKET_BANDED_REASONS, choose_tactic
        self.assertEqual(set(MARKET_BANDED_REASONS), {"TIME_TO_LIMIT_FLATTEN", "BREAKER_FLATTEN"})
        n = 0
        for st in self.grid():
            c = choose_tactic(st, allow_market_banded=True)
            if c.tactic == "MARKET_BANDED":
                n += 1
                self.assertIn(c.reason, MARKET_BANDED_REASONS, st)
                self.assertTrue(st.breaker_flatten or (st.time_to_limit_s is not None and st.time_to_limit_s <= 20.0 and st.inventory_pressure > 0), st)
        self.assertGreater(n, 0)

    def test_limit_market_banded_never_when_it_is_not_allowed(self):
        from crypto_stat_arb.ems.tactics import choose_tactic
        for st in self.grid():
            self.assertNotEqual(choose_tactic(st).tactic, "MARKET_BANDED", st)                                   # the default is not allowed
            self.assertNotEqual(choose_tactic(st, allow_market_banded=False).tactic, "MARKET_BANDED", st)

    def test_limit_normal_exits_and_quotes_never_get_a_market_order(self):
        from crypto_stat_arb.ems.tactics import choose_tactic
        for st in self.grid():
            if st.breaker_flatten or (st.time_to_limit_s is not None and st.time_to_limit_s <= 20.0 and st.inventory_pressure > 0):
                continue                                              # the two emergencies
            self.assertIn(choose_tactic(st, allow_market_banded=True).tactic, ("PASSIVE", "IOC_CAPPED"), st)
            if st.inventory_pressure == 0.0:
                self.assertEqual(choose_tactic(st, allow_market_banded=True).tactic, "PASSIVE", st)            # flat: only quotes

    def test_bad_input_is_refused_not_answered(self):
        from crypto_stat_arb.ems.tactics import choose_tactic
        for kw in (dict(volatility_bucket="extreme"), dict(book_age_s=-0.1), dict(spread_bps=float("nan")), dict(inventory_pressure=-1.0), dict(inventory_age_s=True),
                   dict(time_to_limit_s=float("nan")), dict(breaker_flatten="yes")):
            with self.assertRaises(ValueError, msg=str(kw)):
                choose_tactic(self.state(**kw))

    def test_the_switch_is_off_by_default_and_leaves_the_config_identity_unchanged(self):
        from crypto_stat_arb.ems.config import ExecutionConfig
        cfg = ExecutionConfig()
        self.assertEqual(cfg.tactic_choice, "off")
        self.assertNotIn("tactic_choice", cfg.as_dict())
        self.assertEqual(set(cfg.as_dict()), {"pairing", "primary", "hedge", "maker_maker", "unwind", "price_cap_required", "one_hedge_child", "risk_reservation"})

    def test_limit_the_switch_is_refused_with_the_arb_pairing_and_on_a_bad_value(self):
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        with self.assertRaises(ExecutionConfigError):
            ExecutionConfig(pairing="maker_taker", tactic_choice="market_state")
        with self.assertRaises(ExecutionConfigError):
            ExecutionConfig(pairing="maker_maker", tactic_choice="sometimes")
        self.assertEqual(ExecutionConfig(pairing="maker_maker", tactic_choice="market_state").as_dict()["tactic_choice"], "market_state")

    def test_no_arb_profile_sets_the_switch(self):
        from pathlib import Path
        for path in sorted((Path(__file__).parents[1] / "profiles").glob("*.yaml")):
            self.assertNotIn("tactic_choice", path.read_text(), path.name)

    def test_limit_the_layer_allows_the_market_order_to_the_market_making_pairing_only(self):
        from crypto_stat_arb.ems.config import ExecutionConfig
        from crypto_stat_arb.ems.layer import ExecutionLayer
        emergency = self.state(breaker_flatten=True, inventory_pressure=0.5)
        off = ExecutionLayer(ExecutionConfig(pairing="maker_maker"), instrument="SOLUSDT")
        self.assertIsNone(off.suggest_tactic(emergency))
        mm = ExecutionLayer(ExecutionConfig(pairing="maker_maker", tactic_choice="market_state"), instrument="SOLUSDT")
        got = mm.suggest_tactic(emergency)
        self.assertEqual((got.tactic, got.reason), ("MARKET_BANDED", "BREAKER_FLATTEN"))
        other = ExecutionLayer(ExecutionConfig(pairing="taker_taker", tactic_choice="market_state"), instrument="SOLUSDT")
        got = other.suggest_tactic(emergency)
        self.assertEqual((got.tactic, got.reason), ("IOC_CAPPED", "BREAKER_FLATTEN_MARKET_NOT_ALLOWED"))
        self.assertEqual(other.suggest_tactic(self.state(inventory_pressure=1.2)).tactic, "IOC_CAPPED")


class TacticLiquidityAwareTests(unittest.TestCase):
    """CR-LQ (owner 11 Nov): choose_tactic with TacticChoiceConfig.liquidity_aware (default False) reads the book depth in the IOC cap and the expected wait of a resting order on the soft rules only.
    Off, or with the new fields None, every answer is the old one; MARKET_BANDED stays emergency-only."""

    LQ = None

    def setUp(self):
        from crypto_stat_arb.ems.tactics import TacticChoiceConfig
        self.LQ = TacticChoiceConfig(liquidity_aware=True)

    def state(self, **kw):
        return TacticChoiceTests.state(self, **kw)

    def grid(self):
        return TacticChoiceTests.grid(self)

    def pick(self, cfg=None, mm=True, **kw):
        from crypto_stat_arb.ems.tactics import choose_tactic
        return choose_tactic(self.state(**kw), cfg or self.LQ, allow_market_banded=mm)

    def test_the_switch_is_off_by_default(self):
        from crypto_stat_arb.ems.tactics import TacticChoiceConfig
        self.assertFalse(TacticChoiceConfig().liquidity_aware)

    def test_off_gives_the_old_answer_on_the_whole_grid_even_with_the_new_fields_set(self):
        from crypto_stat_arb.ems.tactics import TacticChoice, TacticChoiceConfig, choose_tactic
        off = TacticChoiceConfig()
        n = 0
        for st in self.grid():
            old = choose_tactic(st, off, allow_market_banded=True)
            self.assertIsInstance(old, TacticChoice)
            self.assertIsNone(old.covered_qty)
            self.assertIsNone(old.residual_qty)
            from dataclasses import replace
            rich = replace(st, order_qty=10.0, executable_depth_within_cap=1.0, expected_fill_time_s=1.0, expected_wait_cost_bps=0.0)
            self.assertEqual(choose_tactic(rich, off, allow_market_banded=True), old, st)
            n += 1
        self.assertGreater(n, 1000)

    def test_on_with_the_new_fields_unknown_gives_the_old_answer_on_the_whole_grid(self):
        from crypto_stat_arb.ems.tactics import TacticChoiceConfig, choose_tactic
        off = TacticChoiceConfig()
        for st in self.grid():
            for mm in (True, False):
                self.assertEqual(choose_tactic(st, self.LQ, allow_market_banded=mm), choose_tactic(st, off, allow_market_banded=mm), st)

    def test_a_cheap_short_wait_stays_passive_with_lq_wait_cheaper(self):
        # crossing cost = 2.0 / 2 + 5.5 - 2.0 = 4.5 bps
        for kw in (dict(inventory_pressure=0.7), dict(inventory_pressure=0.1, inventory_age_s=90.0), dict(inventory_pressure=0.4, volatility_bucket="high"), dict(inventory_pressure=0.0)):
            c = self.pick(expected_fill_time_s=10.0, expected_wait_cost_bps=4.4, **kw)
            self.assertEqual((c.tactic, c.reason), ("PASSIVE", "LQ_WAIT_CHEAPER"), kw)

    def test_a_long_or_costly_wait_is_not_cheaper(self):
        c = self.pick(inventory_pressure=0.7, expected_fill_time_s=31.0, expected_wait_cost_bps=0.0)
        self.assertEqual((c.tactic, c.reason), ("IOC_CAPPED", "INVENTORY_PRESSURE_REDUCE"))
        c = self.pick(inventory_pressure=0.7, expected_fill_time_s=30.0, expected_wait_cost_bps=4.5)       # equal to the crossing cost: not cheaper
        self.assertEqual((c.tactic, c.reason), ("IOC_CAPPED", "INVENTORY_PRESSURE_REDUCE"))
        c = self.pick(inventory_pressure=0.7, expected_fill_time_s=30.0, expected_wait_cost_bps=4.4)       # exactly max_wait_s is allowed
        self.assertEqual((c.tactic, c.reason), ("PASSIVE", "LQ_WAIT_CHEAPER"))
        c = self.pick(inventory_pressure=0.7, expected_fill_time_s=5.0)                                    # only one of the two wait fields: unknown
        self.assertEqual(c.reason, "INVENTORY_PRESSURE_REDUCE")

    def test_an_ioc_that_the_book_covers_is_lq_depth_covers(self):
        for kw in (dict(inventory_pressure=0.7), dict(inventory_pressure=0.1, inventory_age_s=90.0), dict(inventory_pressure=0.4, volatility_bucket="high")):
            c = self.pick(order_qty=10.0, executable_depth_within_cap=10.0, **kw)
            self.assertEqual((c.tactic, c.reason, c.covered_qty, c.residual_qty), ("IOC_CAPPED", "LQ_DEPTH_COVERS", None, None), kw)

    def test_the_depth_margin_is_applied(self):
        from crypto_stat_arb.ems.tactics import TacticChoiceConfig
        cfg = TacticChoiceConfig(liquidity_aware=True, depth_margin=1.5)
        self.assertEqual(self.pick(cfg, inventory_pressure=0.7, order_qty=10.0, executable_depth_within_cap=15.0).reason, "LQ_DEPTH_COVERS")
        c = self.pick(cfg, inventory_pressure=0.7, order_qty=10.0, executable_depth_within_cap=12.0)
        self.assertEqual((c.tactic, c.reason, c.covered_qty, c.residual_qty), ("IOC_CAPPED", "LQ_PARTIAL_RESIDUAL", 8.0, 2.0))

    def test_partial_depth_returns_the_covered_part_and_the_residual_state(self):
        c = self.pick(inventory_pressure=0.7, order_qty=10.0, executable_depth_within_cap=4.0)
        self.assertEqual((c.tactic, c.reason, c.covered_qty, c.residual_qty), ("IOC_CAPPED", "LQ_PARTIAL_RESIDUAL", 4.0, 6.0))

    def test_no_depth_at_all_is_not_an_ioc(self):
        c = self.pick(inventory_pressure=0.7, order_qty=10.0, executable_depth_within_cap=0.0)
        self.assertEqual((c.tactic, c.reason, c.covered_qty, c.residual_qty), ("PASSIVE", "LQ_PARTIAL_RESIDUAL", 0.0, 10.0))

    def test_depth_without_the_order_size_is_unknown(self):
        self.assertEqual(self.pick(inventory_pressure=0.7, executable_depth_within_cap=0.0).reason, "INVENTORY_PRESSURE_REDUCE")

    def test_a_passive_default_is_never_made_aggressive(self):
        c = self.pick(order_qty=10.0, executable_depth_within_cap=100.0, expected_fill_time_s=500.0, expected_wait_cost_bps=50.0)
        self.assertEqual((c.tactic, c.reason), ("PASSIVE", "DEFAULT_PASSIVE"))

    def test_the_emergency_stale_book_and_inventory_at_limit_rules_do_not_read_the_new_fields(self):
        from crypto_stat_arb.ems.tactics import TacticChoiceConfig, choose_tactic
        off = TacticChoiceConfig()
        rich = dict(order_qty=10.0, executable_depth_within_cap=0.0, expected_fill_time_s=1.0, expected_wait_cost_bps=0.0)
        for kw in (dict(breaker_flatten=True), dict(book_age_s=0.6, inventory_pressure=1.5), dict(inventory_pressure=0.2, time_to_limit_s=10.0), dict(inventory_pressure=0.2, time_to_limit_s=5.0, spread_bps=40.0),
                   dict(inventory_pressure=1.2), dict(spread_bps=11.0, inventory_pressure=0.7)):
            for mm in (True, False):
                self.assertEqual(choose_tactic(self.state(**kw, **rich), self.LQ, allow_market_banded=mm), choose_tactic(self.state(**kw), off, allow_market_banded=mm), kw)

    def test_market_banded_is_never_returned_for_a_non_emergency_reason_over_every_state_and_depth(self):
        from dataclasses import replace
        from crypto_stat_arb.ems.tactics import MARKET_BANDED_REASONS, choose_tactic
        seen = set()
        for st in self.grid():
            for extra in (dict(), dict(order_qty=10.0, executable_depth_within_cap=0.0), dict(order_qty=10.0, executable_depth_within_cap=4.0), dict(order_qty=10.0, executable_depth_within_cap=50.0),
                          dict(expected_fill_time_s=1.0, expected_wait_cost_bps=0.0), dict(expected_fill_time_s=100.0, expected_wait_cost_bps=100.0)):
                c = choose_tactic(replace(st, **extra), self.LQ, allow_market_banded=True)
                seen.add(c.reason)
                if c.tactic == "MARKET_BANDED":
                    self.assertIn(c.reason, MARKET_BANDED_REASONS, (st, extra))
                if c.reason.startswith("LQ_"):
                    self.assertIn(c.tactic, ("PASSIVE", "IOC_CAPPED"))
        self.assertTrue({"LQ_WAIT_CHEAPER", "LQ_DEPTH_COVERS", "LQ_PARTIAL_RESIDUAL"} <= seen)

    def test_bad_new_inputs_are_refused(self):
        from crypto_stat_arb.ems.tactics import TacticChoiceConfig, choose_tactic
        for kw in (dict(order_qty=-1.0), dict(executable_depth_within_cap=float("nan")), dict(expected_fill_time_s=True), dict(expected_wait_cost_bps="0")):
            with self.assertRaises(ValueError, msg=str(kw)):
                choose_tactic(self.state(**kw), self.LQ)
        for bad in (dict(liquidity_aware=1), dict(liquidity_aware=True, depth_margin=0.0), dict(liquidity_aware=True, max_wait_s=-1.0), dict(liquidity_aware=True, taker_fee_bps=float("nan"))):
            with self.assertRaises(ValueError, msg=str(bad)):
                choose_tactic(self.state(), TacticChoiceConfig(**bad))


class PreTradeEstimateRecordShape(unittest.TestCase):
    """W7 7.D: the intent record gains `estimate` only when one is given; without it the record has no such key at all (so no earlier journal byte changes)."""

    def test_record_key_only_when_set(self):
        layer = ExecutionLayer(ExecutionConfig(), instrument="SOL-USDT-PERP")
        plain, = layer.open_primary_group([dict(side="buy", qty=1.0, venues=("BYBIT",), worst_price=100.0)], now=1.0, signal_id=1)
        est = {"net_edge_bps": 1.5, "opportunity_id": "o1"}
        with_est, = layer.open_primary_group([dict(side="buy", qty=1.0, venues=("BYBIT",), worst_price=100.0, estimate=est)], now=2.0, signal_id=2)
        self.assertNotIn("estimate", plain.as_record())
        self.assertEqual(with_est.as_record()["estimate"], est)
        recs = [r for r in layer.journal if r["event"] == "intent"]
        self.assertEqual(["estimate" in r for r in recs], [False, True])


class ParentOrderPart1(unittest.TestCase):
    """SOR AND DESK ORDER (owner 5 Dec) part 1: the parent order is an ExecutionIntent with parent fields; purpose sets the gate permission and the rate tier."""

    def _parent(self, xl, qty, purpose="entry", mid=200.0, cap=None, deadline=100.0):
        return xl.open_intent(role=Role.PRIMARY, side="buy", qty=qty, venues=(BYBIT, BINANCE), worst_price=201.0, now=1.0, signal_id=900, deadline_ts=deadline,
                              sor={"is_parent": True, "purpose": purpose, "underlying": "SOL", "product": "linear_perp", "hedge_ratio": -1.0,
                                   "start_check": {"mid": mid, "participation_qty": cap, "entry_min_usd": 20000.0}})

    def test_no_parent_field_on_a_plain_intent(self):
        rec = primary(layer()).as_record()
        self.assertFalse({"purpose", "is_parent", "parent_order", "signed_target"} & set(rec))

    def test_entry_minimum_and_participation_pass_reduce_decline(self):
        from crypto_stat_arb.ems.intent import RiskRefused
        xl = layer()
        with self.assertRaisesRegex(RiskRefused, "BELOW_BUSINESS_MINIMUM"):
            self._parent(xl, 50.0)                                        # USD 10k entry
        p = self._parent(xl, 500.0, cap=300.0)                           # USD 100k, 5% cap 300: reduced
        self.assertEqual((p.qty, p.is_parent, p.as_record()["signed_target"]), (300.0, True, 300.0))
        with self.assertRaisesRegex(RiskRefused, "BELOW_BUSINESS_MINIMUM"):
            self._parent(xl, 500.0, cap=60.0)                            # reduced to USD 12k: declined
        h = self._parent(xl, 500.0, purpose="hedge", cap=60.0)           # a hedge is never declined for size
        e = self._parent(xl, 10.0, purpose="exit")                       # nor an exit under the minimum
        self.assertEqual((h.qty, e.qty), (500.0, 10.0))
        self.assertEqual((xl.counts["parents_reduce"], xl.counts["parents_declined"], xl.counts["parents_stretch"]), (1, 2, 1))

    def test_increments_roll_up_expiry_and_amend_in_place(self):
        from crypto_stat_arb.ems.intent import RiskRefused
        xl = layer()
        p = self._parent(xl, 200.0)
        c1 = xl.open_intent(role=Role.PRIMARY, side="buy", qty=120.0, venues=(BYBIT,), worst_price=201.0, now=2.0, signal_id=1, sor={"parent_order": p.intent_id, "purpose": "entry"})
        with self.assertRaises(IntentError):                             # 120 working + 100 > the 200 target
            xl.open_intent(role=Role.PRIMARY, side="buy", qty=100.0, venues=(BYBIT,), worst_price=201.0, now=2.0, signal_id=2, sor={"parent_order": p.intent_id})
        xl.child_sent(c1, 11, 11, "PASSIVE", 2.5)
        xl.note_filled(c1, 120.0, 3.0)
        st = xl.parent_status(p.intent_id)
        self.assertEqual((st["filled"], st["remaining"], st["state"]), (120.0, 80.0, "partially_done"))
        xl.retarget(p, 202.0, qty=150.0, reason="amend")                  # one standing parent, amended in place
        self.assertEqual((p.qty, p.worst_price, xl.parent_status(p.intent_id)["remaining"]), (150.0, 202.0, 30.0))
        with self.assertRaisesRegex(RiskRefused, "PARENT_EXPIRED"):
            xl.open_intent(role=Role.PRIMARY, side="buy", qty=10.0, venues=(BYBIT,), worst_price=201.0, now=101.0, signal_id=3, sor={"parent_order": p.intent_id})
        self.assertEqual([r["parent_id"] for r in xl.report()["parents"]], [p.intent_id])

    def test_purpose_sets_gate_permission_and_rate_tier(self):
        from types import SimpleNamespace
        from crypto_stat_arb.ems.risk_gate import ExposureView, GateChild, GateContext, GateLimits, evaluate
        from crypto_stat_arb.execution import CanonicalOrderRequest, OrderAction, StrategyDirectedRouter
        from crypto_stat_arb.models import Side
        ctx = GateContext("PAUSED", ExposureView(), GateLimits(net_ceiling=10, fill_headroom=0, venue_cap=10))
        g = lambda role, purpose: evaluate(GateChild(role, "PASSIVE", "BYBIT", "buy", 1.0, "i", limit_price=1.0, purpose=purpose), ctx)
        self.assertEqual([g("PRIMARY", "").allowed, g("PRIMARY", "exit").allowed, g("HEDGE", "").allowed, g("HEDGE", "entry").allowed], [False, True, True, False])
        req = lambda purpose: CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id="o", parent_opportunity_id="p", instrument_id="SOLUSDT", venue="BYBIT",
                                                            side=Side.BUY, price=None, quantity=1, created_ts_ns=1, purpose=purpose)
        tier = lambda r: StrategyDirectedRouter._request_tier(SimpleNamespace(_risk_reducing_requests=set()), r)
        self.assertEqual([tier(req("")), tier(req("entry")), tier(req("residual")), tier(req("rebalance"))], ["NEW_RISK", "NEW_RISK", "RISK_REDUCING", "NEW_RISK"])
        self.assertNotIn("purpose", req("").to_dict())
        self.assertEqual(req("hedge").to_dict()["purpose"], "hedge")
