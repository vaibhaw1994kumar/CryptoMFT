"""Track A item 1 (owner 11 Nov): the circuit breaker and the pre-send risk gate on TradingSession. Off by default. Scripted time, no replay: PAUSE versus TRIP, no new risk while paused or tripped, the cancel and the
net flatten on a trip priced at the touch plus the unwind band, the persistent alarm, the manual reset, the breaker fed from the hedge-chain events of the ledger, and the gate's count and enforce modes."""
from __future__ import annotations

import sys
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from crypto_stat_arb.circuit_breaker import CircuitBreakerConfig
from crypto_stat_arb.config import load_config
from crypto_stat_arb.ems.risk_gate import GateLimits
from crypto_stat_arb.models import MarketEvent, Opportunity
from crypto_stat_arb.session import ExecutionMode, TradingSession

S = 10 ** 9
CFG, _ = load_config(Path(__file__).resolve().parents[1] / "config/perp_research.json")
A, B = CFG.venues                                    # BINANCE, BYBIT
INSTR = CFG.instrument_id


def session(breaker=None, **kw):
    return TradingSession(CFG, execution_mode=ExecutionMode.INTERNAL_SIMULATION, breaker_config=breaker, **kw)


def snapshot(venue, ts_ns, bid="99.0", ask="101.0", seq=1):
    return MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": venue, "instrument_id": INSTR, "exchange_ts_ns": ts_ns, "receive_ts_ns": ts_ns, "sequence": seq, "bids": [[bid, "5"]], "asks": [[ask, "5"]]})


def with_books(s, bid="99.0", ask="101.0"):
    for v in CFG.venues:
        s.books[(v, INSTR)].apply(snapshot(v, 1, bid, ask))
    s.oms._books.update(s.books)


def opp(qty="0.3", buy=A, sell=B):
    return Opportunity(opportunity_id="op-1", strategy_id="s-1", instrument_id=INSTR, observed_ts_ns=2, buy_venue=buy, sell_venue=sell, buy_price=Decimal("100.0"), sell_price=Decimal("100.1"),
                       quantity=Decimal(qty), gross_edge_bps=Decimal("10"), estimated_net_edge_bps=Decimal("2"), source_event_ids=("a", "b"))


class Fake:
    strategy_id = "fake"

    def __init__(self):
        self.calls = 0

    def evaluate(self, books, now):
        self.calls += 1
        return None


def events(s, *names):
    return [e for e in s.ledger.events if e["event_type"] in names]


class OffByDefault(unittest.TestCase):
    def test_nothing_runs_and_the_report_has_no_breaker_key(self):
        s = session()
        self.assertIsNone(s.breaker)
        s._breaker_step(5 * S)
        self.assertEqual(s.ledger.events and [e["event_type"] for e in s.ledger.events if e["event_type"].startswith("BREAKER")], [])
        self.assertNotIn("breaker_and_gate", s.strategy_report())
        self.assertEqual(s.risk_gate_mode, "off")

    def test_a_bad_gate_mode_and_a_reset_without_a_breaker_are_refused(self):
        with self.assertRaises(ValueError):
            session(risk_gate_mode="maybe")
        with self.assertRaises(ValueError):
            session().reset_breaker(S)


class PauseVersusTrip(unittest.TestCase):
    cfg = CircuitBreakerConfig(trip_on_gateway_down=True, pause_on_gateway_down_when_flat=True, heartbeat_timeout_s=2.0)

    def test_a_silent_gateway_while_flat_pauses_blocks_new_signals_and_resumes_by_itself(self):
        fake = Fake()
        s = session(self.cfg, strategies=[fake])
        with_books(s)
        s.on_event(snapshot(A, 1 * S), gate_allowed=True)                     # both venues are graced at the first step
        self.assertEqual(s.breaker.state(), "OK")
        calls = fake.calls
        s.on_event(snapshot(A, 5 * S), gate_allowed=True)                     # BYBIT has said nothing for 4 s: the gateway looks down, the book is flat
        self.assertEqual(s.breaker.state(), "PAUSED")
        self.assertEqual((fake.calls, s.signals_blocked_by_breaker), (calls, 1))
        s.on_event(snapshot(B, 6 * S), gate_allowed=True)                     # it speaks again, nothing is open to reconcile
        self.assertEqual(s.breaker.state(), "OK")
        self.assertEqual(fake.calls, calls + 1)
        self.assertEqual([(e["previous_state"], e["state"]) for e in events(s, "BREAKER_STATE_TRANSITION")], [("OK", "PAUSED"), ("PAUSED", "OK")])

    def test_a_silent_gateway_with_exposure_trips_cancels_flattens_at_the_touch_band_and_stays_until_a_manual_reset(self):
        s = session(self.cfg)
        with_books(s, "99.0", "101.0")
        s._breaker_step(1 * S)
        s.ledger.positions[(A, INSTR)] = Decimal("5")
        s._breaker_step(20 * S)
        self.assertEqual(s.breaker.state(), "TRIPPED")
        (trip,) = events(s, "BREAKER_TRIP")
        self.assertIn("gateway_down", trip["cause"])
        for key in ("confirmed_residual_base", "pending_hedge_qty", "oldest_exposure_age_s", "execution_blocked_reason"):                                                    # owner 12 Nov: an alert carries the exposure and why execution is blocked
            self.assertIn(key, trip)
        self.assertEqual(trip["execution_blocked_reason"], "breaker:TRIPPED")
        (flat,) = events(s, "BREAKER_FLATTEN")
        self.assertEqual((flat["venue"], flat["side"], flat["quantity"], flat["tactic"]), (A, "sell", Decimal("5"), "MARKET_BANDED"))
        self.assertAlmostEqual(flat["worst_price"], 99.0 * (1 - 15 / 1e4))            # the touch the sell crosses (the bid), less the unwind band: 15 bps
        (plan,) = [p for p in s.oms.plans.values() if p.inherited_base]
        (unwind,) = plan.children
        self.assertEqual((unwind.order_role, unwind.side.value, unwind.quantity, unwind.limit_price), ("UNWIND", "SELL", Decimal("5"), Decimal("98.90")))      # on the 0.1 tick, never looser than the band (owner 12 Nov: a sell limit rounds UP; 98.8515 -> 98.90, it was 98.80 before)
        for v in CFG.venues:                                                          # everything is back up: a TRIP does not resume by itself
            s.note_venue_message(v, 25 * S)
        s._breaker_step(25 * S)
        self.assertEqual(s.breaker.state(), "TRIPPED")
        self.assertFalse(s.breaker.allow_signal(25.0, 5.0))
        s.reset_breaker(30 * S, "operator-1")
        self.assertEqual((s.breaker.state(), s.breaker.summary()["manual_resets"]), ("OK", 1))
        self.assertEqual(events(s, "BREAKER_RESET")[0]["operator_id"], "operator-1")

    def test_a_trip_with_no_valid_book_to_flatten_on_is_a_persistent_alarm_once(self):
        s = session(self.cfg)                                                         # no books at all: nothing can be flattened on
        s._breaker_step(1 * S)
        s.ledger.positions[(A, INSTR)] = Decimal("5")
        s._breaker_step(20 * S)
        s._breaker_step(25 * S)
        self.assertEqual(events(s, "BREAKER_FLATTEN"), [])
        self.assertEqual([a["reason"] for a in s.breaker_alarms], ["NO_AVAILABLE_VENUE_TO_FLATTEN_ON"])
        self.assertEqual(len(events(s, "BREAKER_ALARM")), 1)
        for key in ("confirmed_residual_base", "pending_hedge_qty", "oldest_exposure_age_s", "execution_blocked_reason"):
            self.assertIn(key, events(s, "BREAKER_ALARM")[0])
        self.assertEqual(s.breaker_report()["breaker_alarms"][0]["quantity"], 5.0)


class DustAndFlattenRules(unittest.TestCase):
    """Owner 13 Nov. (1) The net-exposure trigger ignores a residual below one lot of the hedge venue (untradeable dust: still counted, shown in the summary); one lot or more held past the time limit trips as before.
    (2) After a trip, a flatten remainder below the venue minimum is DUST: recorded once, not retried, the trip stays latched until a manual reset; a venue that is unavailable is retried with a backoff (1 s doubling to 30 s)
    and logged once per state change plus a counter, never once per event."""
    net_cfg = CircuitBreakerConfig(net_exposure_s=5.0)

    def test_the_trigger_ignores_dust_and_trips_at_one_lot(self):
        from crypto_stat_arb.circuit_breaker import CircuitBreaker
        b = CircuitBreaker(self.net_cfg, A, B)
        for t in range(0, 40):
            b.on_net_update(float(t), 0.0076, 0, dust_below=0.01)                       # 0.0076 SOL carried for 40 s: no trip
        self.assertFalse(b.is_tripped())
        self.assertEqual((b.dust_base, b.max_dust_base), (0.0076, 0.0076))
        self.assertEqual(b.summary()["dust_residual_base"], 0.0076)                       # counted in the exposure report
        b2 = CircuitBreaker(self.net_cfg, A, B)
        for t in (0.0, 3.0, 5.0):
            b2.on_net_update(t, 0.01, 0, dust_below=0.01)
        self.assertFalse(b2.is_tripped())                                                 # not yet past the 5 s limit
        b2.on_net_update(6.0, 0.01, 0, dust_below=0.01)
        self.assertTrue(b2.is_tripped())                                                  # 0.01 SOL (one lot) held past the limit trips
        self.assertIn("net_exposure", b2.trips[-1].cause)
        b3 = CircuitBreaker(self.net_cfg, A, B)
        b3.on_net_update(0.0, 0.0076, 0)
        b3.on_net_update(6.0, 0.0076, 0)
        self.assertTrue(b3.is_tripped())                                                  # without a dust threshold the old rule stands
        self.assertNotIn("dust_residual_base", CircuitBreaker(self.net_cfg, A, B).summary())      # every older result keeps its exact keys

    def test_in_the_session_a_part_lot_net_does_not_trip_and_one_lot_does(self):
        s = session(self.net_cfg)
        with_books(s)
        s._breaker_step(1 * S)
        s.ledger.positions[(A, INSTR)] = Decimal("0.0004")                                # below the hedge venue's lot (0.001)
        for t in range(2, 30):
            s._breaker_step(t * S)
        self.assertEqual(s.breaker.state(), "OK")
        s.ledger.positions[(A, INSTR)] = Decimal("0.001")                                 # one lot
        s._breaker_step(30 * S)
        s._breaker_step(36 * S)
        self.assertEqual(s.breaker.state(), "TRIPPED")
        self.assertIn("net_exposure", events(s, "BREAKER_TRIP")[0]["cause"])

    def test_carried_hedge_dust_does_not_trip_the_net_trigger_but_an_uncarried_lot_does(self):
        """Owner 16 Nov (hedge dust carry): exposure recorded as carried dust is not what the net-exposure trigger reads, however large it is against the lot; anything not carried still trips."""
        from crypto_stat_arb.hedge_lifecycle import HedgePolicy
        s = session(self.net_cfg, hedge_policy=HedgePolicy(dust_carry="next_hedge"))
        with_books(s)
        s._breaker_step(1 * S)
        s.oms._dust[(A, INSTR)] = {"exposure": Decimal("0.04"), "since_ns": 1 * S, "alarmed": False, "host": None}      # 0.04 carried: four lots of 0.01, 3.96 USDT, below the 5 USDT minimum
        s.ledger.positions[(B, INSTR)] = Decimal("0.04")
        for t in range(2, 40):
            s._breaker_step(t * S)
        self.assertEqual(s.breaker.state(), "OK")                                          # carried dust: no trip, however long it is held
        s.ledger.positions[(B, INSTR)] = Decimal("0.041")                                   # one lot (0.001) that is NOT carried
        s._breaker_step(40 * S)
        s._breaker_step(46 * S)
        self.assertEqual(s.breaker.state(), "TRIPPED")
        self.assertIn("net_exposure", events(s, "BREAKER_TRIP")[0]["cause"])

    def test_the_same_dust_without_the_switch_trips_as_before(self):
        s = session(self.net_cfg)
        with_books(s)
        s._breaker_step(1 * S)
        s.ledger.positions[(B, INSTR)] = Decimal("0.04")
        s._breaker_step(2 * S)
        s._breaker_step(8 * S)
        self.assertEqual(s.breaker.state(), "TRIPPED")

    def test_a_flatten_remainder_below_the_minimum_is_dust_recorded_once_never_retried_and_latched_until_reset(self):
        cfg = CircuitBreakerConfig(trip_on_gateway_down=True, pause_on_gateway_down_when_flat=True, heartbeat_timeout_s=2.0)
        s = session(cfg)
        with_books(s)
        s._breaker_step(1 * S)
        s.ledger.positions[(A, INSTR)] = Decimal("0.0004")
        for k in range(0, 400):                                                           # every 100 ms for 40 s: an event-rate retry would show here
            s._breaker_step(20 * S + k * S // 10)
        self.assertEqual(s.breaker.state(), "TRIPPED")
        self.assertEqual(len(events(s, "BREAKER_FLATTEN_DUST")), 1)
        dust = events(s, "BREAKER_FLATTEN_DUST")[0]
        self.assertEqual((dust["venue"], dust["residual_base"]), (A, "0.0004"))
        for key in ("min_quantity", "min_notional", "lot"):
            self.assertIn(key, dust)
        self.assertEqual(events(s, "BREAKER_FLATTEN", "RISK_FLATTEN_OPENED", "UNWIND_VENUE_SKIPPED", "BREAKER_ALARM"), [])      # no flatten plan, no per-event skip, no alarm for dust
        self.assertEqual(s.breaker_flatten_counters["dust_recorded"], 1)
        self.assertEqual(events(s, "BREAKER_TRIP")[0]["dust_residual_base"], 0.0004)
        self.assertEqual(s.breaker_report()["breaker_flatten"]["dust_now"]["residual_base"], "0.0004")      # shown in the report
        s.reset_breaker(70 * S, "operator-1")
        self.assertIsNone(s._breaker_dust)                                                # a manual reset clears it

    def test_an_unavailable_venue_is_retried_with_a_doubling_backoff_and_the_alarm_is_logged_once(self):
        cfg = CircuitBreakerConfig(trip_on_gateway_down=True, pause_on_gateway_down_when_flat=True, heartbeat_timeout_s=2.0, tripped_unwind_retries=50)
        s = session(cfg)                                                                  # no books: no venue can be flattened on
        s._breaker_step(1 * S)
        s.ledger.positions[(A, INSTR)] = Decimal("5")
        times = []
        for k in range(0, 1200):                                                          # every 100 ms from 20 s to 140 s
            t = 20 * S + k * S // 10
            before = s.breaker_flatten_counters["unavailable_retries"]
            s._breaker_step(t)
            if s.breaker_flatten_counters["unavailable_retries"] != before:
                times.append(round((t - 20 * S) / S, 1))
        gaps = [round(b - a, 1) for a, b in zip(times, times[1:])]
        self.assertEqual(gaps[:5], [1.0, 2.0, 4.0, 8.0, 16.0])                            # 1 s doubling
        self.assertTrue(all(g <= 30.1 for g in gaps) and 30.0 in gaps)                    # capped at 30 s
        self.assertLess(len(times), 15)                                                   # not on every event (1200 steps)
        self.assertEqual(len(events(s, "BREAKER_ALARM")), 1)

    def test_an_unavailable_flatten_venue_logs_one_event_per_state_change_not_one_per_event(self):
        s = session()
        s.oms.open_flatten_plan(A, INSTR, Decimal("5"), 10 * S, "test")                    # no book on A
        self.assertEqual(len(events(s, "UNWIND_VENUE_SKIPPED")), 1)
        for k in range(1, 3000):                                                          # a retry on every book event for 3 s
            s.oms.retry_flatten(A, 10 * S + k * S // 1000)
        self.assertEqual(len(events(s, "UNWIND_VENUE_SKIPPED")), 1)
        self.assertEqual(s.oms.realism_counters["unwind_venue_skips"], 1)
        self.assertGreater(s.oms.realism_counters["unwind_venue_skip_retries_suppressed"], 2000)
        (key,) = [k for k in s.oms._unwind_skip]
        delays = []
        for _ in range(8):                                                                # retried when due: the delay doubles, capped at 30 s
            due = s.oms._unwind_skip[key]["next_ns"]
            s.oms.retry_flatten(A, due)
            delays.append(s.oms._unwind_skip[key]["delay_ns"] // S)
        self.assertEqual(delays, [4, 8, 16, 30, 30, 30, 30, 30])           # (the retries due inside the 3 s loop already took it 1 s -> 2 s -> 4 s)
        self.assertEqual(len(events(s, "UNWIND_VENUE_SKIPPED")), 1)                       # still one: the state did not change
        with_books(s)                                                                     # the venue is back
        s.oms.retry_flatten(A, s.oms._unwind_skip[key]["next_ns"])
        self.assertEqual(len(events(s, "UNWIND_VENUE_AVAILABLE")), 1)
        self.assertTrue(any(o.order_role == "UNWIND" for p in s.oms.plans.values() for o in p.children))

    def test_a_flatten_plan_below_every_minimum_is_dust_once_and_is_not_retried(self):
        s = session()
        with_books(s)
        plan = s.oms.open_flatten_plan(A, INSTR, Decimal("0.0004"), 10 * S, "test")
        self.assertEqual(len(events(s, "UNWIND_DUST")), 1)
        self.assertEqual(events(s, "UNWIND_VENUE_SKIPPED"), [])
        self.assertEqual(s.oms.realism_counters["unwind_dust_plans"], 1)
        for k in range(1, 500):
            s.oms.retry_flatten(A, 10 * S + k * S // 100)
        self.assertEqual((len(events(s, "UNWIND_DUST")), len(events(s, "UNWIND_VENUE_SKIPPED"))), (1, 0))
        self.assertEqual([o for o in plan.children if o.order_role == "UNWIND"], [])


class FedFromTheHedgeEvents(unittest.TestCase):
    def hedge(self, s, chain, to, frm="SUBMITTED", ts=2 * S):
        s.ledger.record("HEDGE_STATE", ts, parent_id="p", chain_id=chain, from_state=frm, to_state=to, reason="test")

    def test_two_failed_chains_in_a_row_trip_and_a_success_in_between_does_not(self):
        s = session(CircuitBreakerConfig(consecutive_failures=2))
        s._breaker_step(1 * S)
        self.hedge(s, "c1", "REJECTED")
        self.hedge(s, "c1", "HEDGED", "RETRYING")                                    # a retry that succeeds is still the failure it began as: counted once
        s._breaker_step(3 * S)
        self.assertEqual(s.breaker.state(), "OK")
        self.hedge(s, "c2", "HEDGED", ts=4 * S)                                      # a clean chain resets the run
        self.hedge(s, "c3", "REJECTED", ts=5 * S)
        s._breaker_step(6 * S)
        self.assertEqual(s.breaker.state(), "OK")
        self.hedge(s, "c4", "ESCALATED", ts=7 * S)
        s._breaker_step(8 * S)
        self.assertEqual(s.breaker.state(), "TRIPPED")

    def test_an_exhausted_unwind_trips_when_configured(self):
        s = session(CircuitBreakerConfig(trip_on_failed_unwind=True))
        s._breaker_step(1 * S)
        s.ledger.record("UNWIND_EXHAUSTED_ALARM", 2 * S, parent_id="p")
        s._breaker_step(3 * S)
        self.assertEqual(s.breaker.state(), "TRIPPED")

    def test_a_no_unwind_venue_alarm_trips_the_failed_unwind_rule(self):
        """Owner 30 Nov / 2 Dec (H04 case B, R1): UNWIND_NO_VENUE_ALARM also trips the breaker's failed-unwind rule, like an exhausted unwind; not when the rule is off."""
        s = session(CircuitBreakerConfig(trip_on_failed_unwind=True))
        s._breaker_step(1 * S)
        s.ledger.record("UNWIND_NO_VENUE_ALARM", 2 * S, parent_id="p")
        s._breaker_step(3 * S)
        self.assertEqual(s.breaker.state(), "TRIPPED")
        s = session(CircuitBreakerConfig(trip_on_failed_unwind=False))
        s._breaker_step(1 * S)
        s.ledger.record("UNWIND_NO_VENUE_ALARM", 2 * S, parent_id="p")
        s._breaker_step(3 * S)
        self.assertNotEqual(s.breaker.state(), "TRIPPED")

    def test_a_hedge_unknown_for_too_long_trips_and_is_cleared_when_resolved(self):
        s = session(CircuitBreakerConfig(unknown_order_s=5.0))
        s._breaker_step(1 * S)
        self.hedge(s, "c1", "UNKNOWN", ts=2 * S)
        s._breaker_step(4 * S)
        self.assertEqual(s.breaker.state(), "OK")
        self.hedge(s, "c1", "HEDGED", "UNKNOWN", ts=5 * S)
        s._breaker_step(20 * S)
        self.assertEqual(s.breaker.state(), "OK")                                     # resolved before the limit: no trip
        self.hedge(s, "c2", "UNKNOWN", ts=21 * S)
        s._breaker_step(30 * S)
        self.assertEqual(s.breaker.state(), "TRIPPED")


class RiskGateModes(unittest.TestCase):
    limits = GateLimits(net_ceiling=1.0, fill_headroom=0.1, venue_cap=1.5, band_bps=15.0)

    def test_count_logs_what_it_would_refuse_and_sends_enforce_refuses(self):
        for mode, sends in (("count", True), ("enforce", False)):
            s = session(risk_gate_mode=mode, gate_limits=self.limits)
            with_books(s)
            s.ledger.positions[(A, INSTR)] = Decimal("0.9")                           # 0.9 filled + 0.3 more is 1.2 > ceiling 1.0 + headroom 0.1
            self.assertEqual(s._risk_gate_allows(opp("0.3"), A, 5 * S), sends, mode)
            self.assertEqual(s.gate_counts, {"NET_CEILING": 1})
            self.assertEqual(len(events(s, "RISK_GATE_REFUSED" if mode == "enforce" else "RISK_GATE_WOULD_REFUSE")), 1)
            self.assertTrue(s._risk_gate_allows(opp("0.1"), A, 6 * S))                # 1.0 is inside the ceiling
            self.assertEqual(s.breaker_report()["risk_gate_refusals_by_reason"], {"NET_CEILING": 1})

    def test_a_refused_dispatch_never_reaches_the_oms_and_off_never_asks_the_gate(self):
        s = session(risk_gate_mode="enforce", gate_limits=self.limits)
        with_books(s)
        s.ledger.positions[(A, INSTR)] = Decimal("0.9")
        with mock.patch.object(s.oms, "execute") as execute:
            self.assertIsNone(s._dispatch(Fake(), opp("0.3"), 5 * S, s.wall_ns()))
            execute.assert_not_called()
        off = session()
        with mock.patch.object(off, "_risk_gate_allows") as gate, mock.patch.object(off.oms, "execute", return_value=mock.Mock(parent_id="p", state=mock.Mock(value="CREATED"))):
            off._dispatch(Fake(), opp("0.3"), 5 * S, off.wall_ns())
            gate.assert_not_called()

    def test_a_tripped_breaker_blocks_new_risk_at_the_gate_and_resting_primary_orders_count_as_reachable_exposure(self):
        s = session(CircuitBreakerConfig(trip_on_failed_unwind=True), risk_gate_mode="enforce", gate_limits=self.limits)
        with_books(s)
        s._breaker_step(1 * S)
        s.ledger.record("UNWIND_EXHAUSTED_ALARM", 2 * S, parent_id="p")
        s._breaker_step(3 * S)
        self.assertEqual(s.breaker.state(), "TRIPPED")
        self.assertFalse(s._risk_gate_allows(opp("0.1"), A, 4 * S))
        self.assertEqual(s.gate_counts, {"BREAKER_TRIPPED": 1})


class MarginMarks(unittest.TestCase):
    """Owner 11 Nov: the margin check marks a position with the venue's own mark when a fresh one arrived, else the mid of a VALID book, and keeps the last good mark for mark_max_age (5 s, ASSUMED)."""

    def test_a_valid_book_gives_its_mid_a_stale_one_keeps_the_last_good_mid_for_five_seconds(self):
        s = session()
        with_books(s)
        marks = s._margin_marks(5 * S)
        self.assertEqual(marks, {(A, INSTR): Decimal("100"), (B, INSTR): Decimal("100")})
        s.books[(A, INSTR)].start_resync("test")                                                      # the book is no longer VALID
        self.assertEqual(s._margin_marks(7 * S)[(A, INSTR)], Decimal("100"))                         # 2 s old: still the last good mark
        self.assertEqual(set(s._margin_marks(11 * S)), {(B, INSTR)})                                 # 6 s old: missing

    def test_a_fresh_exchange_mark_survives_a_stale_book_and_wins_over_the_mid_an_old_one_is_ignored(self):
        from crypto_stat_arb.derivatives import DerivativeTicker
        s = session()
        with_books(s)
        tick = lambda v, ts, mark: DerivativeTicker(event_id=f"d-{v}-{ts}", venue=v, instrument_id=INSTR, symbol="X", exchange_ts_ns=ts, source_ts_ns=ts, receive_ts_ns=ts, mark_price=Decimal(mark),
                                                    index_price=None, funding_rate=None, next_funding_ts_ns=None)
        s.on_derivative(tick(A, 4 * S, "100.3"))                                                      # funding is not configured: the mark is still kept
        self.assertEqual(s._margin_marks(5 * S)[(A, INSTR)], Decimal("100.3"))                       # wins over the book mid 100
        s.books[(A, INSTR)].start_resync("test")
        self.assertEqual(s._margin_marks(5 * S)[(A, INSTR)], Decimal("100.3"))                       # the book is stale, the mark is still there
        self.assertNotIn((A, INSTR), s._margin_marks(15 * S))                                         # 11 s old: not used


def margin_session(action="pause"):
    """A session with one short BINANCE position so that a missing BINANCE price is an unpriced liability (the day-1 case)."""
    from dataclasses import replace
    from crypto_stat_arb.models import ChildOrder, OrderState, Side
    s = TradingSession(replace(CFG, margin=replace(CFG.margin, missing_price_action=action)), execution_mode=ExecutionMode.INTERNAL_SIMULATION)
    q = Decimal("0.1")
    s.ledger.apply_fill(ChildOrder(order_id="f1", parent_id="p", opportunity_id="o", venue=A, instrument_id=INSTR, side=Side.SELL, quantity=q, limit_price=Decimal("100"), state=OrderState.FILLED,
                                   filled_quantity=q, average_price=Decimal("100")), 1)
    with_books(s)
    return s


class MissingMarginPrice(unittest.TestCase):
    """Owner 11 Nov: a missing price pauses new risk and resumes by itself; it never latches the kill switch. Only a real shortfall with a fresh price trips it."""

    def test_a_500_ms_stale_binance_book_causes_no_breach(self):
        s = margin_session()
        s._evaluate_margin(5 * S)
        s.books[(A, INSTR)].start_resync("stale")                                                     # the book is STALE from here
        s._evaluate_margin(5 * S + S // 2)
        self.assertFalse(s.risk.kill_switch)
        self.assertFalse(s.margin_price_paused)
        self.assertEqual(s.risk.margin_states[A].value, "HEALTHY")

    def test_a_ten_second_missing_price_pauses_then_resumes_and_never_trips(self):
        s = margin_session()
        s._evaluate_margin(5 * S)
        s.books[(A, INSTR)].start_resync("stale")
        s._evaluate_margin(11 * S)                                                                    # last good mark is 6 s old: the price is missing
        self.assertTrue(s.margin_price_paused)
        self.assertFalse(s.risk.kill_switch)
        fake = Fake()
        s.strategies = [fake]
        s._margin_due_ns = 10 ** 18                                                                   # no margin evaluation inside this event: the pause stands
        s.on_event(snapshot(B, 12 * S, seq=2), now_ns=12 * S, gate_allowed=True)
        self.assertEqual(fake.calls, 0)                                                               # no new risk while paused
        self.assertEqual(s.signals_blocked_by_margin_price, 1)
        s._margin_due_ns = None
        s.books[(A, INSTR)].apply(snapshot(A, 15 * S, seq=3))                                         # a fresh price is back
        s.oms._books.update(s.books)
        s._evaluate_margin(16 * S)
        self.assertFalse(s.margin_price_paused)
        self.assertFalse(s.risk.kill_switch)
        self.assertEqual([e["event_type"] for e in events(s, "MARGIN_PRICE_PAUSE", "MARGIN_PRICE_RESUME")], ["MARGIN_PRICE_PAUSE", "MARGIN_PRICE_RESUME"])
        pause, resume = events(s, "MARGIN_PRICE_PAUSE", "MARGIN_PRICE_RESUME")
        for key in ("confirmed_residual_base", "pending_hedge_qty", "oldest_exposure_age_s", "execution_blocked_reason"):                  # owner 12 Nov: the pause is an alert and says why new risk stops
            self.assertIn(key, pause)
            self.assertNotIn(key, resume)                                                                                              # the resume is not
        self.assertEqual(pause["execution_blocked_reason"], "margin_price_missing")

    def test_a_real_shortfall_with_a_fresh_price_still_trips_the_kill_switch(self):
        from crypto_stat_arb.derivatives import DerivativeTicker
        s = margin_session()
        s.on_derivative(DerivativeTicker(event_id="d1", venue=A, instrument_id=INSTR, symbol="X", exchange_ts_ns=5 * S, source_ts_ns=5 * S, receive_ts_ns=5 * S, mark_price=Decimal("5000000"),
                                         index_price=None, funding_rate=None, next_funding_ts_ns=None))
        s._evaluate_margin(5 * S)
        self.assertFalse(s.margin_price_paused)
        self.assertEqual(s.risk.margin_states[A].value, "BREACH")
        self.assertTrue(s.risk.kill_switch)
        trip = events(s, "KILL_SWITCH_STATE_TRANSITION")[0]                                                                              # owner 12 Nov: the kill switch event carries the alert fields
        for key in ("confirmed_residual_base", "pending_hedge_qty", "oldest_exposure_age_s", "execution_blocked_reason"):
            self.assertIn(key, trip)
        self.assertTrue(trip["execution_blocked_reason"].startswith("kill_switch:"))

    def test_the_old_rule_is_the_default_without_the_pause_setting(self):
        s = margin_session(action="breach")
        s._evaluate_margin(5 * S)
        s.books[(A, INSTR)].start_resync("stale")
        s._evaluate_margin(11 * S)
        self.assertEqual(s.risk.margin_states[A].value, "BREACH")                                     # missing price: fail closed, as before
        self.assertTrue(s.risk.kill_switch)


class Phase2Step3BreakerOverEveryVenue(unittest.TestCase):
    """K3B phase 2 step 3 (owner 2 Dec; PHASE2_PLAN_CHECK.md R1, C1): the breaker takes a venue tuple, one connectivity monitor per venue, and a session refuses fewer than two venues. Two venues:
    the same monitors in the same order as the old two-argument call (a pure refactor)."""

    def test_one_monitor_per_venue_in_order_and_the_old_call_unchanged(self):
        from crypto_stat_arb.circuit_breaker import CircuitBreaker
        cfg = CircuitBreakerConfig(heartbeat_timeout_s=5.0)
        old, new = CircuitBreaker(cfg, "BYBIT", "BINANCE"), CircuitBreaker(cfg, ("BYBIT", "BINANCE"))
        self.assertEqual(list(old.connectivity), ["BYBIT", "BINANCE"])
        self.assertEqual(list(new.connectivity), list(old.connectivity))
        self.assertEqual((new.venue_a, new.venue_b, new.venues), ("BYBIT", "BINANCE", ("BYBIT", "BINANCE")))
        three = CircuitBreaker(cfg, ("BYBIT", "BINANCE", "OKX"))
        self.assertEqual(list(three.connectivity), ["BYBIT", "BINANCE", "OKX"])

    def test_a_third_venue_down_is_seen_by_the_breaker(self):
        from crypto_stat_arb.circuit_breaker import CircuitBreaker
        cfg = CircuitBreakerConfig(heartbeat_timeout_s=5.0, pause_on_gateway_down_when_flat=True)
        b = CircuitBreaker(cfg, ("BYBIT", "BINANCE", "OKX"))
        for v in ("BYBIT", "BINANCE"):
            b.connectivity[v].record_heartbeat(100.0)
        b.connectivity["OKX"].record_heartbeat(90.0)                          # 10 s silent at 100: past the 5 s timeout
        b.on_gateway_status(100.0, 0.0, 0)
        self.assertTrue(b.pauses and "OKX" in b.pauses[-1].cause)

    def test_fewer_than_two_venues_or_a_repeat_is_refused(self):
        from crypto_stat_arb.circuit_breaker import CircuitBreaker
        cfg = CircuitBreakerConfig()
        with self.assertRaisesRegex(ValueError, "at least two"):
            CircuitBreaker(cfg, ("BYBIT",))
        with self.assertRaisesRegex(ValueError, "twice"):
            CircuitBreaker(cfg, ("BYBIT", "BYBIT"))


if __name__ == "__main__":
    unittest.main()


class V1_10Rules(unittest.TestCase):
    """Owner 16 Nov (v1_10): the 5 s mark rule by the mark's own timestamp (boundary 4.9 / 5.0 / 5.1 s), the real-order amend guard, and the 1 s no-requote after a validity withdrawal."""

    def sess(self, stamp):
        from dataclasses import replace
        s = session()
        s.margin_config = replace(s.margin_config, mark_stamp=stamp)
        return s

    def test_a_mark_older_than_5_s_by_its_own_timestamp_is_missing_4_9_5_0_5_1(self):
        for age_s, usable in ((4.9, True), (5.0, True), (5.1, False)):
            s = self.sess("own_timestamp")
            s.exchange_marks[(A, INSTR)] = (10 * S, Decimal("100"))
            now = 10 * S + int(age_s * S)
            marks = s._margin_marks(now)
            self.assertEqual((A, INSTR) in marks, usable, age_s)

    def test_nothing_is_restamped_so_a_mark_never_outlives_5_s_by_its_own_time(self):
        s = self.sess("own_timestamp")
        s.exchange_marks[(A, INSTR)] = (10 * S, Decimal("100"))
        self.assertIn((A, INSTR), s._margin_marks(10 * S + int(4.9 * S)))       # seen at 4.9 s ...
        self.assertNotIn((A, INSTR), s._margin_marks(10 * S + int(9.8 * S)))     # ... and gone at 9.8 s: the legacy rule re-stamped it at 4.9 s and kept it to 9.9 s

    def test_the_legacy_rule_still_restamps_and_is_labelled_legacy(self):
        s = self.sess("restamp")
        s.exchange_marks[(A, INSTR)] = (10 * S, Decimal("100"))
        s._margin_marks(10 * S + int(4.9 * S))
        self.assertIn((A, INSTR), s._margin_marks(10 * S + int(9.8 * S)))        # lives 9.8 s: what every profile up to v1_9 does
        from crypto_stat_arb.margin import MarginConfig
        self.assertEqual(MarginConfig().mark_stamp, "restamp")                    # the default: frozen profiles keep it

    def test_a_newer_mark_replaces_the_older_one(self):
        s = self.sess("own_timestamp")
        s.exchange_marks[(A, INSTR)] = (10 * S, Decimal("100"))
        s._margin_marks(11 * S)
        s.exchange_marks[(A, INSTR)] = (14 * S, Decimal("101"))
        self.assertEqual(s._margin_marks(18 * S)[(A, INSTR)], Decimal("101"))

    def test_the_amend_guard_blocks_real_orders_until_both_proofs_are_recorded(self):
        from crypto_stat_arb.config import amend_guard_from_profile
        from crypto_stat_arb.session import ExecutionMode
        from crypto_stat_arb.ems.tactics.passive import RepriceConfig
        prof = {"execution": {"primary": {"reprice": {"enabled": True, "amend_first": True}}}, "decision_status": {"case2i_passed": True}}
        guard = amend_guard_from_profile(prof)
        self.assertEqual(guard["recorded"], {"case2i_passed": True, "testnet_amend_drill_passed": False})
        s = session()
        s._reprice_cfg = RepriceConfig(enabled=True, band_down_bps=1.0, min_interval_ms=1000.0, max_age_s=15.0, amend_first=True)
        s.oms.amend_enabled = True
        s._apply_amend_guard(guard, ExecutionMode.INTERNAL_SIMULATION)             # a replay is not restricted
        self.assertIsNone(s.amend_guard_state)
        s._apply_amend_guard(guard, ExecutionMode.VENUE_TESTNET)
        self.assertEqual(s.amend_guard_state["missing"], ["testnet_amend_drill_passed"])
        self.assertFalse(s._reprice_cfg.amend_first)                                # every reprice is a cancel and a fresh quote
        self.assertEqual(s.oms.request_amend("x", Decimal("1"), 1), "REFUSED:amend_guard:testnet_amend_drill_passed")
        self.assertEqual(s.oms.realism_counters["amend_refused_real_order_guard"], 1)
        both = amend_guard_from_profile({**prof, "decision_status": {"case2i_passed": True, "testnet_amend_drill_passed": True}})
        s2 = session()
        s2._reprice_cfg = RepriceConfig(enabled=True, band_down_bps=1.0, min_interval_ms=1000.0, max_age_s=15.0, amend_first=True)
        s2._apply_amend_guard(both, ExecutionMode.VENUE_TESTNET)
        self.assertIsNone(s2.amend_guard_state)
        self.assertTrue(s2._reprice_cfg.amend_first)
        self.assertIsNone(amend_guard_from_profile({"execution": {"primary": {"reprice": {"enabled": False}}}}))

    def test_a_validity_withdrawal_blocks_the_same_venue_and_side_for_the_delay_and_is_counted(self):
        from types import SimpleNamespace
        from crypto_stat_arb.strategies.arb_strategy import ArbSessionStrategy
        st = ArbSessionStrategy.__new__(ArbSessionStrategy)
        sig = SimpleNamespace(maker_venue="bybit", buy_venue="bybit", close_pair=False)               # a passive bid on bybit
        st.strategy = SimpleNamespace(evaluate=lambda *a, **k: sig, config=SimpleNamespace(count_pending_exposure=False, requote_delay_after_withdraw_s=1.0))
        st.eligibility_policy, st.entry_gate, st.view_books = None, None, (lambda: {})
        st.pending_and_live_makers = lambda: (None, 0)
        st.inventory = lambda: None
        st.to_opportunity = lambda *a, **k: SimpleNamespace(opportunity_id="o1")
        st.signals, st.last_signal = {}, None
        st._no_requote_until_ns, st.requote_blocked_after_withdraw, st.withdrawn_by_validity = {}, 0, 0
        st.close_pair_ids, st.close_pair_signals = set(), 0
        st.states = {}
        self.assertIsNotNone(st.evaluate({}, 5 * S))                                  # nothing withdrawn yet
        st.note_quote_withdrawn({"venue_feed": "bybit", "side": "buy"}, 10 * S)
        self.assertIsNone(st.evaluate({}, 10 * S + 999_000_000))                      # 0.999 s later: blocked
        self.assertIsNotNone(st.evaluate({}, 11 * S))                                 # 1.0 s later: quoting again
        self.assertEqual((st.requote_blocked_after_withdraw, st.withdrawn_by_validity), (1, 1))
        st.strategy.config.requote_delay_after_withdraw_s = 0.0                       # off: a later withdrawal starts no delay
        st.note_quote_withdrawn({"venue_feed": "bybit", "side": "buy"}, 20 * S)
        self.assertIsNotNone(st.evaluate({}, 20 * S + 1))


# ---- Order 3 session limits (owner 16 Nov): A1 order rate, A2 daily loss stop, A3 clock-offset gate, A4 margin WARNING stop, A5 missing marks ---------------------------------------------------------------
def limits(**kw):
    base = {"clip_base": 1.0}
    base.update(kw)
    return base


class SessionLimitsOffByDefault(unittest.TestCase):
    def test_a_session_without_the_block_builds_nothing_and_reports_nothing(self):
        s = session()
        self.assertIsNone(s._limits)
        self.assertIsNone(s.clock_gate)
        self.assertTrue(s._order_rate_ok(A, S, "quote"))
        self.assertIsNone(s._new_quote_stop(S))
        s._limits_step(S) if s._limits else None
        self.assertNotIn("session_limits", s.breaker_report())
        self.assertEqual([e for e in s.ledger.events if e["event_type"] == "LIMIT_STATE"], [])


class A1OrderRate(unittest.TestCase):
    def test_the_bucket_admits_a_burst_of_five_then_two_per_second_and_never_queues(self):
        from crypto_stat_arb.rate_limits import OrderRateBucket
        b = OrderRateBucket(2.0, 5)
        self.assertEqual([b.take(0) for _ in range(6)], [True] * 5 + [False])                     # burst 5, the sixth is skipped
        self.assertTrue(b.take(500_000_000))                                                       # 0.5 s later one token is back
        self.assertFalse(b.take(500_000_000))
        self.assertEqual([b.take(3 * S) for _ in range(6)], [True] * 5 + [False])                  # idle time refills to the burst, never beyond
        self.assertEqual((b.taken, b.skipped), (11, 3))

    def test_a_skipped_order_is_counted_the_state_change_is_recorded_once_and_clears_on_recovery(self):
        s = session(session_limits=limits(order_rate={"per_s": 2.0, "burst": 2}))
        self.assertEqual([s._order_rate_ok(A, 0, "quote"), s._order_rate_ok(A, 0, "quote"), s._order_rate_ok(A, 0, "quote"), s._order_rate_ok(A, 0, "amend"), s._order_rate_ok(A, 0, "quote")], [True, True, False, False, False])
        self.assertEqual(s.limit_counters["order_rate_skipped_quote"], 2)
        self.assertEqual(s.limit_counters["order_rate_skipped_amend"], 1)
        self.assertTrue(s._order_rate_ok(B, 0, "quote"))                                          # the other venue has its own bucket
        changes = events(s, "LIMIT_STATE")
        self.assertEqual([(e["limit"], e["state"]) for e in changes], [(f"order_rate:{A}", "ACTIVE")])   # once, not per skip
        self.assertTrue(s._order_rate_ok(A, S, "quote"))                                          # a second later: tokens are back
        self.assertEqual([(e["limit"], e["state"]) for e in events(s, "LIMIT_STATE")], [(f"order_rate:{A}", "ACTIVE"), (f"order_rate:{A}", "CLEARED")])
        rep = s.limits_report()
        self.assertEqual(rep["order_rate"][A]["skipped"], 3)

    def test_an_amend_is_skipped_by_the_controller_when_the_bucket_is_empty(self):
        from types import SimpleNamespace
        s = session(session_limits=limits(order_rate={"per_s": 2.0, "burst": 1}))
        counters = {}
        fake = SimpleNamespace(_limits=s._limits, _order_rate_ok=s._order_rate_ok, router=SimpleNamespace(quote_has_room=lambda *a: True), reprice_counters=counters,
                               _count_reprice=lambda k: counters.__setitem__(k, counters.get(k, 0) + 1), oms=SimpleNamespace(instruments=s.oms.instruments))
        from crypto_stat_arb.session import TradingSession as TS
        d = SimpleNamespace(price=100.0, reason="adverse_move")
        c = {"venue": A, "instrument_id": INSTR, "order_id": "o", "parent_id": "p", "side": "buy"}
        s._order_rate_ok(A, 0, "quote")                                                           # the only token is gone
        TS._amend_for_reprice(fake, c, SimpleNamespace(), 0.0, 0, d)
        self.assertEqual(counters, {"amend_skipped_order_rate": 1})                                # skipped before anything was requested

    def test_a_quote_at_a_bad_price_is_withdrawn_when_the_journal_refuses_its_amend(self):
        """23 Dec (F4a): an amend is never sent in an outage. A quote the hedge venue moved against is stale and is cancelled instead; one that could only be improved stays."""
        from types import SimpleNamespace
        from crypto_stat_arb.session import TradingSession as TS
        s = session()
        for outcome, reason, cancelled in (("REFUSED:journal_save_failed", "adverse_move", ["reprice:adverse_move"]), ("REFUSED:journal_save_failed", "favourable_move", []), ("REFUSED:amend_query_owed", "adverse_move", [])):
            with self.subTest(outcome=outcome, reason=reason):
                counters, out = {}, []
                oms = SimpleNamespace(instruments=s.oms.instruments, request_amend=lambda *a: outcome, withdraw_quote=lambda oid, ts, why, _: out.append(why) or True)
                fake = SimpleNamespace(_limits=None, router=SimpleNamespace(quote_has_room=lambda *a: True), quotes_withdrawn=0, oms=oms, _count_reprice=lambda k: counters.__setitem__(k, counters.get(k, 0) + 1))
                fake._cancel_for_reprice = lambda *a: TS._cancel_for_reprice(fake, *a)
                TS._amend_for_reprice(fake, {"venue": A, "instrument_id": INSTR, "order_id": "o", "parent_id": "p", "side": "buy"}, SimpleNamespace(), 0.0, 0, SimpleNamespace(price=100.0, reason=reason))
                self.assertEqual((out, fake.quotes_withdrawn), (cancelled, len(cancelled)))
                self.assertEqual(counters["amend_" + outcome.replace(":", "_").lower()], 1)


class F06DustBoundStopsNewQuotes(unittest.TestCase):
    """F06 (owner 20 Nov): while the aggregate dust bound is reached the session asks the strategy for no new signal (counted on the OMS), and a quote strategy is told `dust_bound`. It LATCHES in a session:
    with no new quote there is no maker fill to take the carried dust in, so it clears only by a price move that makes the balance sendable, an opposite fill, or a manual step (contract)."""

    def test_no_new_signal_while_the_bound_is_reached_and_the_strategy_runs_again_once_it_clears(self):
        fake = Fake()
        s = session(strategies=[fake])
        with_books(s)
        s.on_event(snapshot(A, 1 * S), gate_allowed=True)
        calls = fake.calls
        s.oms.dust_bound = {"since_ns": 1 * S, "reasons": ["age"]}
        s.on_event(snapshot(A, 2 * S), gate_allowed=True)
        self.assertEqual(fake.calls, calls)
        self.assertEqual(s.oms.dust_bound_stats["signals_blocked"], 1)
        self.assertEqual(s._quote_new_risk_block(2 * S), "dust_bound")
        s.oms.dust_bound = None
        s.on_event(snapshot(A, 3 * S), gate_allowed=True)
        self.assertEqual(fake.calls, calls + 1)
        self.assertIsNone(s._quote_new_risk_block(3 * S))


class F06AggregateDustLetsOnlyReducingQuotesThrough(unittest.TestCase):
    """Phase 2 F06 change (owner 20 Nov, dust_bound_rule "aggregate"): the strategy IS asked while the bound is active; its opportunity goes out only when its maker fill's hedge reduces the carried dust."""

    class Opp:
        strategy_id = "fake"

        def __init__(self, buy, sell):
            self.calls, self.buy, self.sell = 0, buy, sell

        def evaluate(self, books, now):
            from dataclasses import replace as _r
            self.calls += 1
            from crypto_stat_arb.models import Opportunity
            return Opportunity(opportunity_id=f"o{self.calls}", strategy_id="fake", instrument_id=INSTR, observed_ts_ns=now, buy_venue=self.buy, sell_venue=self.sell, buy_price=Decimal("100"),
                               sell_price=Decimal("101"), quantity=Decimal("1"), gross_edge_bps=Decimal("1"), estimated_net_edge_bps=Decimal("1"), source_event_ids=("x",))

    def run_one(self, buy, sell, dust):
        strat = self.Opp(buy, sell)
        s = session(strategies=[strat], maker_venues=(A,))
        with_books(s)
        s.oms.dust_bound_on = s.oms.dust_aggregate = True
        s.oms._dust[(B, INSTR)] = {"exposure": Decimal(dust), "since_ns": 1 * S, "alarmed": False, "host": None}
        s.oms.dust_bound = {"since_ns": 1 * S, "reasons": ["notional_long" if Decimal(dust) > 0 else "notional_short"]}
        dispatched = []
        s._dispatch = lambda strategy, opp, now, decided, event=None: dispatched.append(opp)
        s.on_event(snapshot(A, 2 * S), gate_allowed=True)
        return strat, s, dispatched

    def test_long_dust_a_maker_buy_goes_out_a_maker_sell_is_blocked(self):
        strat, s, sent = self.run_one(A, B, "0.04")                           # maker BUYS on A: hedged by a SELL on B: reduces long dust
        self.assertEqual((strat.calls, len(sent)), (1, 1))
        self.assertEqual(s.oms.dust_agg_stats["dust_reducing_allowed"], 1)
        strat, s, sent = self.run_one(B, A, "0.04")                           # maker SELLS on A: hedged by a BUY: adds to it
        self.assertEqual((strat.calls, len(sent)), (1, 0))
        self.assertEqual((s.oms.dust_agg_stats["opportunities_blocked"], s.oms.dust_agg_stats["loop_passes_while_active"], s.oms.dust_bound_stats["signals_blocked"]), (1, 1, 0))

    def test_short_dust_the_other_way_round(self):
        _, _, sent = self.run_one(B, A, "-0.04")
        self.assertEqual(len(sent), 1)
        _, _, sent = self.run_one(A, B, "-0.04")
        self.assertEqual(len(sent), 0)


class A2DailyLossStop(unittest.TestCase):
    def loss_session(self, limit="-5.0", clip=1.0):
        s = session(session_limits=limits(clip_base=clip, daily_loss_stop={"usdt_per_sol_of_clip": float(limit) / clip, "limit_usdt": float(limit)}))
        with_books(s)
        from crypto_stat_arb.models import ChildOrder, OrderState, Side
        s.ledger.apply_fill(ChildOrder(order_id="f1", parent_id="p", opportunity_id="o", venue=A, instrument_id=INSTR, side=Side.BUY, quantity=Decimal("10"), limit_price=Decimal("100"), state=OrderState.FILLED,
                                       filled_quantity=Decimal("10"), average_price=Decimal("100")), 1)
        return s

    def test_realised_plus_marked_loss_at_the_limit_trips_a_latched_kill_switch_once(self):
        s = self.loss_session()
        s._limits_step(2 * S)                                                                       # the baseline: equity at the session start
        self.assertFalse(s.risk.kill_switch)
        for v in CFG.venues:
            s.books[(v, INSTR)].apply(snapshot(v, 3 * S, "98.0", "100.0", seq=5))                    # the mid falls from 100 to 99: -10 marked on a long of 10
        s.oms._books.update(s.books)
        s._limits_step(4 * S)
        self.assertTrue(s.risk.kill_switch)
        self.assertTrue(s.risk.kill_switch_reason.startswith("daily loss stop"))
        s._limits_step(6 * S)
        s._limits_step(8 * S)
        trips = [e for e in events(s, "LIMIT_STATE") if e["limit"] == "daily_loss_stop"]
        self.assertEqual([e["state"] for e in trips], ["ACTIVE"])                                   # once per state change
        self.assertEqual(s.limit_counters["daily_loss_stop_trips"], 1)
        self.assertLessEqual(Decimal(s.limits_report()["daily_loss"]["min_pnl_usdt"]), Decimal("-5"))
        at = s.limits_report()["daily_loss"]["min_pnl_at"]                                          # when the low point was, the two mids and the positions then
        self.assertEqual((at["ts_ns"], at["mids"], at["positions"]), (4 * S, {A: "99.0", B: "99.0"}, {A: "10"}))
        self.assertTrue(events(s, "KILL_SWITCH_CANCEL_ALL_COMPLETE")[-1]["risk_reducing_orders_kept"])   # hedges in flight finish

    def test_a_loss_inside_the_limit_does_not_trip_and_the_limit_scales_with_the_clip(self):
        s = self.loss_session(limit="-25.0", clip=5.0)
        s._limits_step(2 * S)
        for v in CFG.venues:
            s.books[(v, INSTR)].apply(snapshot(v, 3 * S, "98.0", "100.0", seq=5))
        s.oms._books.update(s.books)
        s._limits_step(4 * S)
        self.assertFalse(s.risk.kill_switch)                                                        # -10 against -25 at a 5 SOL clip
        from crypto_stat_arb.config import session_limits_from_profile
        prof = {"oms": {"session_limits": {"daily_loss_stop_usdt_per_sol_of_clip": -5.0}}}
        self.assertEqual(session_limits_from_profile(prof, 1.0)["daily_loss_stop"]["limit_usdt"], -5.0)
        self.assertEqual(session_limits_from_profile(prof, 5.0)["daily_loss_stop"]["limit_usdt"], -25.0)

    def test_the_baseline_is_the_start_of_the_utc_day_and_a_reset_clears_the_latch_with_a_log(self):
        s = self.loss_session()
        s._limits_step(2 * S)
        first = s._loss_baseline
        s._limits_step(2 * S + 86_400 * S)                                                          # the next UTC day: the baseline is taken again
        self.assertEqual(s._loss_day, (2 * S + 86_400 * S) // 86_400_000_000_000)
        for v in CFG.venues:
            s.books[(v, INSTR)].apply(snapshot(v, 3 * S, "98.0", "100.0", seq=5))
        s.oms._books.update(s.books)
        s._limits_step(3 * S + 86_400 * S)
        self.assertTrue(s.risk.kill_switch)
        s.risk.kill_switch = False                                                                  # the operator's logged reset (oms.recover_kill_switch, with its approved reconciliation, is tested in test_oms): the limit sees the latch gone
        self.assertFalse(s.risk.kill_switch)
        s._limits_step(5 * S + 86_400 * S)
        states = [e["state"] for e in events(s, "LIMIT_STATE") if e["limit"] == "daily_loss_stop"]
        self.assertEqual(states, ["ACTIVE", "CLEARED"])
        self.assertFalse(s.risk.kill_switch)                                                        # re-based at the reset: not tripped again by the same loss


class A3ClockGate(unittest.TestCase):
    def gated(self, live):
        lim = limits(clock_offset={"max_uncertainty_ms": 5.0, "max_age_s": 900.0})
        return TradingSession(CFG, execution_mode=ExecutionMode.INTERNAL_PAPER, live_data=True, session_limits=lim) if live else session(session_limits=lim)

    def test_best_probe_is_the_lowest_round_trip_with_uncertainty_half_of_it(self):
        from crypto_stat_arb.time_integrity import best_probe
        m = best_probe([(0, 10_000_000, 8_000_000), (100, 10_004_000, 3_000_100), (5, 0, 4)], source="t")
        self.assertEqual((m.uncertainty_ns, m.offset_ns, m.samples), (1_500_000, 1_500_100 - 10_004_000, 2))        # the 3 ms probe wins; the third has no server time and is dropped

    def test_a_replay_with_no_measured_clock_is_not_evaluable_counted_and_never_blocks(self):
        s = self.gated(live=False)
        self.assertIsNone(s._new_quote_stop(S))
        self.assertIsNone(s._new_quote_stop(2 * S))
        self.assertEqual(s.limit_counters["clock_not_evaluable"], 2)
        self.assertEqual(events(s, "LIMIT_STATE"), [])

    def test_unknown_or_uncertain_blocks_new_quotes_once_and_a_good_measurement_clears_it(self):
        from crypto_stat_arb.time_integrity import ClockMeasurement
        s = self.gated(live=True)
        self.assertEqual(s._new_quote_stop(S), "clock_unknown")                                     # no measurement in a live session: no new quotes
        self.assertEqual(s._new_quote_stop(2 * S), "clock_unknown")
        s.clock_gate.update(ClockMeasurement(offset_ns=1_000_000, uncertainty_ns=6_000_000, measured_ts_ns=2 * S, source="probe"))
        self.assertEqual(s._new_quote_stop(3 * S), "clock_uncertain")                               # 6 ms above 5 ms
        s.clock_gate.update(ClockMeasurement(offset_ns=1_000_000, uncertainty_ns=5_000_000, measured_ts_ns=4 * S, source="probe"))
        self.assertIsNone(s._new_quote_stop(5 * S))                                                  # exactly 5 ms is allowed
        self.assertEqual([(e["limit"], e["state"]) for e in events(s, "LIMIT_STATE")], [("clock_offset", "ACTIVE"), ("clock_offset", "CLEARED")])   # once per change
        self.assertEqual(s.limit_blocks, {"clock_unknown": 2, "clock_uncertain": 1})
        self.assertIsNone(s._new_quote_stop(4 * S + 899 * S))
        self.assertEqual(s._new_quote_stop(4 * S + 901 * S), "clock_unknown")                       # a measurement older than max_age counts as unknown

    def test_the_gate_stops_the_strategy_but_not_the_event_flow(self):
        s = self.gated(live=True)
        fake = Fake()
        s.strategies = [fake]
        with_books(s)
        s.on_event(snapshot(B, 5 * S, seq=2), now_ns=5 * S, gate_allowed=True)
        self.assertEqual(fake.calls, 0)
        self.assertEqual(s.signals_blocked_by_limits, 1)


class F03ClockOffsetLimit(unittest.TestCase):
    """Phase 2 F03 (owner 20 Nov): the gate checks the offset and the uncertainty SEPARATELY (max_offset_ms, ASSUMED, the owner sets it; the 5 ms uncertainty and the 900 s age stay). States: ok, unknown,
    uncertain, and "offset" (|offset| above its limit). The offset is checked first (the chrony uncertainty contains |offset|). Both numbers are recorded with every evaluation (counters per state, the newest
    in `last`, and on every state change). With the host-offset correction on, the limit applies to the residual after it, and the report says so."""

    def gated(self, max_offset_ms=5.0, correct=False):
        from dataclasses import replace
        cfg = replace(CFG, time_policy=replace(CFG.time_policy, correct_host_offset=correct))
        lim = limits(clock_offset={"max_uncertainty_ms": 5.0, "max_age_s": 900.0, "max_offset_ms": max_offset_ms})
        return TradingSession(cfg, execution_mode=ExecutionMode.INTERNAL_PAPER, live_data=True, session_limits=lim)

    def m(self, off_ms, unc_ms, ts):
        from crypto_stat_arb.time_integrity import ClockMeasurement
        return ClockMeasurement(offset_ns=int(off_ms * 1e6), uncertainty_ns=int(unc_ms * 1e6), measured_ts_ns=ts, source="t")

    def test_a_tight_measurement_with_a_large_offset_is_blocked_as_offset(self):
        s = self.gated()
        s.clock_gate.update(self.m(20.0, 1.0, S))
        self.assertEqual(s._new_quote_stop(2 * S), "clock_offset")
        (ev,) = [e for e in events(s, "LIMIT_STATE") if e["limit"] == "clock_offset"]
        self.assertEqual((ev["state"], ev["offset_ms"], ev["uncertainty_ms"]), ("ACTIVE", 20.0, 1.0))      # both numbers on the state change
        self.assertIn("offset 20.00 ms", ev["detail"])

    def test_a_small_offset_with_a_wide_uncertainty_is_blocked_as_uncertain(self):
        s = self.gated()
        s.clock_gate.update(self.m(1.0, 20.0, S))
        self.assertEqual(s._new_quote_stop(2 * S), "clock_uncertain")

    def test_offset_wins_when_both_are_above_and_every_evaluation_is_counted_with_both_numbers(self):
        s = self.gated()
        s.clock_gate.update(self.m(-30.0, 40.0, S))
        self.assertEqual(s._new_quote_stop(2 * S), "clock_offset")
        s.clock_gate.update(self.m(1.0, 2.0, 3 * S))
        self.assertIsNone(s._new_quote_stop(4 * S))
        self.assertIsNone(s._new_quote_stop(5 * S))
        ev = s.clock_gate.report()["evaluations"]
        self.assertEqual((ev["offset"]["n"], ev["offset"]["max_abs_offset_ms"], ev["offset"]["max_uncertainty_ms"], ev["ok"]["n"]), (1, 30.0, 40.0, 2))
        self.assertEqual(s.clock_gate.report()["last"], {"state": "ok", "offset_ms": 1.0, "uncertainty_ms": 2.0})
        self.assertEqual(s.limits_report()["clock_gate"]["offset_limit"]["max_offset_label"], "ASSUMED (owner to set)")

    def test_with_the_host_offset_correction_the_limit_applies_to_the_residual_and_the_report_says_so(self):
        s = self.gated(correct=True)
        s.time_monitor.clock_offset_estimate_ns = -18_000_000                       # the correction in force: -18 ms
        s.clock_gate.update(self.m(-20.0, 1.0, S))                                  # measured -20 ms: residual -2 ms
        self.assertIsNone(s._new_quote_stop(2 * S))
        self.assertEqual(s.clock_gate.last["offset_ms"], -2.0)
        self.assertIn("residual after the host-offset correction", s.clock_gate.report()["offset_checked"])
        s.time_monitor.clock_offset_estimate_ns = None                              # no estimate yet: nothing is subtracted
        self.assertEqual(s._new_quote_stop(3 * S), "clock_offset")
        self.assertNotIn("residual", self.gated().clock_gate.report()["offset_checked"])

    def test_without_the_offset_limit_the_a3_gate_is_unchanged(self):
        lim = limits(clock_offset={"max_uncertainty_ms": 5.0, "max_age_s": 900.0})
        s = TradingSession(CFG, execution_mode=ExecutionMode.INTERNAL_PAPER, live_data=True, session_limits=lim)
        s.clock_gate.update(self.m(500.0, 1.0, S))
        self.assertIsNone(s._new_quote_stop(2 * S))                                 # A3 alone does not look at the offset
        self.assertEqual(s.clock_gate.evaluations, {})
        self.assertNotIn("offset_limit", s.limits_report()["clock_gate"])

    def test_an_invalidated_source_is_unknown_at_once_and_a_session_clock_gap_counts_as_offset(self):
        s = self.gated()
        s.clock_gate.update(self.m(1.0, 1.0, S))
        s.clock_gate.invalidate("chrony: not synchronised")
        state, detail = s.clock_gate.evaluate(2 * S)
        self.assertEqual((state, detail), ("unknown", "chrony: not synchronised"))
        s.clock_gate.update(self.m(1.0, 1.0, 3 * S))
        s.clock_gate.session_gap_of = lambda: 10_000_000                            # the wall clock stepped back 10 ms under the monotonic session clock
        self.assertEqual(s.clock_gate.evaluate(4 * S)[0], "offset")


class A4MarginWarningStop(unittest.TestCase):
    def warn_session(self, capital):
        from dataclasses import replace
        from crypto_stat_arb.margin import MarginConfig
        s = session(session_limits=limits(margin_warning={"free_margin_multiple": 10.0, "resume_hysteresis_s": 5.0}))
        with_books(s)
        return s

    def report(self, state="HEALTHY", available="1000", price_missing=False):
        from types import SimpleNamespace
        row = SimpleNamespace(venue=A, state=SimpleNamespace(value=state), margin_enabled=True, details={"price_missing": price_missing}, available_margin=Decimal(available))
        return SimpleNamespace(venues=[row])

    def test_a_real_warning_stops_new_quotes_once_and_resumes_after_the_hysteresis(self):
        s = self.warn_session(1000)
        marks = {(A, INSTR): Decimal("100"), (B, INSTR): Decimal("100")}
        s._margin_warning_step(self.report("WARNING"), marks, 10 * S)
        self.assertEqual(s._new_quote_stop(10 * S), "margin_warning")
        s._margin_warning_step(self.report("WARNING"), marks, 11 * S)                              # still bad: no second event
        s._margin_warning_step(self.report("HEALTHY"), marks, 12 * S)                              # clear, but only just
        self.assertEqual(s._new_quote_stop(12 * S), "margin_warning")                              # hysteresis: still held
        s._margin_warning_step(self.report("HEALTHY"), marks, 17 * S)                              # 5 s clear
        self.assertIsNone(s._new_quote_stop(17 * S))
        self.assertEqual([(e["limit"], e["state"]) for e in events(s, "LIMIT_STATE")], [("margin_warning", "ACTIVE"), ("margin_warning", "CLEARED")])

    def test_a_warning_that_only_means_a_missing_price_is_not_counted_here(self):
        s = self.warn_session(1000)
        s._margin_warning_step(self.report("WARNING", price_missing=True), {(A, INSTR): Decimal("100")}, 10 * S)
        self.assertIsNone(s._new_quote_stop(10 * S))                                                 # the margin price pause (and A5) own that case

    def test_free_margin_below_ten_times_the_initial_margin_at_the_hard_cap_stops_new_quotes(self):
        s = self.warn_session(1000)
        cap = s._gate_limits().venue_cap                                                            # base units
        sched = s.margin_config.venues[A].tiers[INSTR]
        need = sched.initial(Decimal(str(cap)) * Decimal("100")) * 10
        s._margin_warning_step(self.report("HEALTHY", available=str(need - 1)), {(A, INSTR): Decimal("100")}, 10 * S)
        self.assertEqual(s._new_quote_stop(10 * S), "margin_warning")
        self.assertIn("free_margin", s.limit_events[0]["venues"])
        s2 = self.warn_session(1000)
        s2._margin_warning_step(self.report("HEALTHY", available=str(need)), {(A, INSTR): Decimal("100")}, 10 * S)
        self.assertIsNone(s2._new_quote_stop(10 * S))                                                # exactly 10x is enough


class F02StressedHeadroom(A4MarginWarningStop):
    """Phase 2 F02 c (owner 20 Nov): margin_warning.stressed_move_bps: no new entry unless EACH venue funds, without a transfer, the initial margin of the hard cap plus every resting maker quote filling,
    and its exit at the stressed move (ASSUMED). The need per venue is reported. Off (absent key): A4 as before."""

    def stressed(self, move=190.0):
        return session(session_limits=limits(margin_warning={"free_margin_multiple": 1.0, "resume_hysteresis_s": 5.0, "stressed_move_bps": move}))

    def test_below_the_stressed_need_stops_new_entries_and_at_it_they_go_on(self):
        s = self.stressed()
        with_books(s)
        cap = Decimal(str(s._gate_limits().venue_cap))
        sched = s.margin_config.venues[A].tiers[INSTR]
        notional = cap * Decimal("100")
        need = sched.initial(notional) + notional * Decimal("190") / Decimal("10000")
        s._margin_warning_step(self.report("HEALTHY", available=str(need - Decimal("0.01"))), {(A, INSTR): Decimal("100")}, 10 * S)
        self.assertEqual(s._new_quote_stop(10 * S), "margin_warning")
        self.assertIn("stressed_headroom", s.limit_events[0]["venues"])
        self.assertEqual(Decimal(s.limits_report()["stressed_headroom_need_usdt"][A]), need)
        s2 = self.stressed()
        with_books(s2)
        s2._margin_warning_step(self.report("HEALTHY", available=str(need)), {(A, INSTR): Decimal("100")}, 10 * S)
        self.assertIsNone(s2._new_quote_stop(10 * S))

    def test_the_key_parses_and_is_absent_from_earlier_profiles(self):
        from crypto_stat_arb.config import session_limits_from_profile
        out = session_limits_from_profile({"oms": {"session_limits": {"margin_warning": {"free_margin_multiple": 10.0, "stressed_move_bps": 190}}}})
        self.assertEqual(out["margin_warning"]["stressed_move_bps"], 190.0)
        self.assertNotIn("stressed_move_bps", session_limits_from_profile({"oms": {"session_limits": {"margin_warning": {"free_margin_multiple": 10.0}}}})["margin_warning"])
        with self.assertRaises(ValueError):
            session_limits_from_profile({"oms": {"session_limits": {"margin_warning": {"free_margin_multiple": 10.0, "stressed_move_bps": 0}}}})
        self.assertNotIn("stressed_headroom_need_usdt", self.warn_session(1000).limits_report())

    def test_open_items_5_and_6_live_resting_and_beyond_tier_reason(self):
        """SOR open items 5 and 6 (owner 5 Dec "fix all these"): margin_warning.resting_live_only leaves a never-sent CREATED child of a CLOSED plan out of the stressed resting sum
        (oms.order_may_be_live); margin_warning.beyond_tiers_reason names a hard cap past the tier table cap_beyond_tier_table (the same stop). Both OFF = as before; both parse as bools."""
        from types import SimpleNamespace
        from crypto_stat_arb.config import session_limits_from_profile
        from crypto_stat_arb.models import OrderState, PlanState
        ghost = SimpleNamespace(state=PlanState.CLOSED, children=[SimpleNamespace(order_role="PRIMARY", post_only=True, state=OrderState.CREATED, quantity=Decimal("5"), filled_quantity=Decimal("0"))])
        def run(**flags):
            s = session(session_limits=limits(margin_warning={"free_margin_multiple": 1.0, "resume_hysteresis_s": 5.0, "stressed_move_bps": 190.0, **flags}))
            with_books(s)
            s.oms.plans["ghost"] = ghost
            cap = Decimal(str(s._gate_limits().venue_cap))
            notional = cap * Decimal("100")
            need = s.margin_config.venues[A].tiers[INSTR].initial(notional) + notional * Decimal("190") / Decimal("10000")
            s._margin_warning_step(self.report("HEALTHY", available=str(need)), {(A, INSTR): Decimal("100")}, 10 * S)
            return s
        self.assertEqual(run()._new_quote_stop(10 * S), "margin_warning")                         # OFF: the ghost's 5 SOL count as a resting quote
        self.assertIsNone(run(resting_live_only=True)._new_quote_stop(10 * S))                     # ON: it was never sent
        for flags, reason in (({}, "free_margin"), ({"beyond_tiers_reason": True}, "cap_beyond_tier_table")):
            s = session(session_limits=limits(margin_warning={"free_margin_multiple": 10.0, "resume_hysteresis_s": 5.0, **flags}))
            with_books(s)
            with mock.patch.dict(s.margin_config.venues[A].tiers, {INSTR: SimpleNamespace(initial=lambda _n: None)}):    # the cap's notional is past the table (the config is shared: restored)
                s._margin_warning_step(self.report("HEALTHY", available="1000000"), {(A, INSTR): Decimal("100")}, 10 * S)
            self.assertEqual(s._new_quote_stop(10 * S), "margin_warning")                         # the same decision
            self.assertEqual(s.limit_events[0]["venues"], f"{A}:{reason}")
        base = {"free_margin_multiple": 10.0}
        self.assertEqual(session_limits_from_profile({"oms": {"session_limits": {"margin_warning": {**base, "resting_live_only": True, "beyond_tiers_reason": False}}}})["margin_warning"],
                         {"free_margin_multiple": 10.0, "resume_hysteresis_s": 5.0, "resting_live_only": True})
        with self.assertRaises(ValueError):
            session_limits_from_profile({"oms": {"session_limits": {"margin_warning": {**base, "resting_live_only": "yes"}}}})


class A5MissingMarks(unittest.TestCase):
    def test_a_pause_longer_than_sixty_seconds_trips_a_latched_kill_switch_once(self):
        s = session(session_limits=limits(missing_marks_kill_s=60.0))
        s.margin_price_paused = True
        s._price_pause_since = 10 * S
        s._limits_step(70 * S)                                                                       # exactly 60 s: not longer
        self.assertFalse(s.risk.kill_switch)
        s._limits_step(70 * S + 1)
        self.assertTrue(s.risk.kill_switch)
        s._limits_step(80 * S)
        self.assertEqual([(e["limit"], e["state"]) for e in events(s, "LIMIT_STATE")], [("missing_marks", "ACTIVE")])
        self.assertEqual(s.limit_counters["missing_marks_trips"], 1)

    def test_a_pause_that_ends_in_time_never_trips_and_the_timer_follows_the_pause(self):
        s = margin_session()
        s._limits = limits(missing_marks_kill_s=60.0)
        s._evaluate_margin(5 * S)
        s.books[(A, INSTR)].start_resync("stale")
        s._evaluate_margin(11 * S)
        self.assertEqual(s._price_pause_since, 11 * S)
        s.books[(A, INSTR)].apply(snapshot(A, 15 * S, seq=3))
        s.oms._books.update(s.books)
        s._evaluate_margin(16 * S)
        self.assertIsNone(s._price_pause_since)
        s._limits_step(200 * S)
        self.assertFalse(s.risk.kill_switch)


class LateFillAfterTrip(unittest.TestCase):
    """Follow-up item 1c (owner 23 Nov; FOLLOWUP_ITEMS_1_2_23NOV.md): a maker fill that arrives AFTER a breaker trip, while the hedge venue's book is stale. Fake venues only. Expected and checked: the chain opens,
    the hedge is HELD (stale book), the 5 s residual clock escalates it on the session's own timer (`session.tick`, no market event), the unwind goes out on the maker venue, and the end is flat (or the
    unwind-exhausted alarm with the exposure stated). New signals stay blocked by the trip throughout."""

    def build(self, unwind_script=("fill",)):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_fill_triggered import Venue
        from crypto_stat_arb.execution import DispatchPolicy
        from crypto_stat_arb.hedge_lifecycle import HedgePolicy

        class SilentCancelVenue(Venue):                         # the cancel sent on the trip is not answered: the order stays CANCEL_PENDING and its fill can still come
            def handle(self, req, book):
                from crypto_stat_arb.execution import OrderAction
                if req.action == OrderAction.CANCEL:
                    self.cancels += 1
                    return ()
                return super().handle(req, book)

        self.maker_venue = SilentCancelVenue(B, ["ack", *unwind_script], price="60060.1")
        self.hedge_venue = Venue(A, [], price="60000.0")
        cfg = CircuitBreakerConfig(trip_on_gateway_down=True, heartbeat_timeout_s=2.0)
        s = session(cfg, adapters={A: self.hedge_venue, B: self.maker_venue}, dispatch_policy=DispatchPolicy.FILL_TRIGGERED, maker_venues=(B,),
                    hedge_policy=HedgePolicy(max_book_age_ns=2 * S))
        with_books(s, "59999.9", "60000.0")
        s._breaker_step(1 * S)
        self.s = s
        from dataclasses import replace
        for v in CFG.venues:                                     # both books fresh at 2 s, when the quote goes out
            bid, ask = ("59999.9", "60000.0") if v == A else ("60060.0", "60060.1")
            s.books[(v, INSTR)].apply(snapshot(v, 2 * S, bid, ask, seq=2))
        s.oms._books.update(s.books)
        o = replace(opp("0.01"), buy_price=Decimal("60000.0"), sell_price=Decimal("60060.1"))     # 0.01 BTC at 60,000: above the minimum notional, inside the position limit
        fp = s.oms.eligibility_policy.evaluate(s.books, 2 * S).fingerprint if s.oms.eligibility_policy is not None else None
        o = replace(o, observed_ts_ns=2 * S, source_event_ids=(s.books[(o.buy_venue, INSTR)].last_event_id or "", s.books[(o.sell_venue, INSTR)].last_event_id or ""), **({"eligibility_fingerprint": fp} if fp else {}))
        self.plan = s.oms.execute(o, s.books, dispatch_ts_ns=2 * S, maker_venue=B)        # an opportunity on the current books (the eligibility rule checks it)
        (self.maker,) = self.plan.children
        return s

    def maker_fill(self, cum, ts):
        from crypto_stat_arb.execution import CanonicalOrderUpdate, ExecutionEventType, OrderUpdateSource
        self.s.oms.advance_time(ts, self.s.books)
        self.s.oms.ingest_order_update(CanonicalOrderUpdate(update_id=f"late-{cum}-{ts}", source=OrderUpdateSource.PRIVATE_STREAM, parent_order_id=self.plan.parent_id,
                                                            order_id=self.maker.order_id, venue=B, instrument_id=INSTR, state=ExecutionEventType.PARTIAL, event_ts_ns=ts, observed_ts_ns=ts,
                                                            cumulative_filled_quantity=Decimal(cum), average_price=Decimal("60060.1")))

    def tick_until(self, start, stop, step=S // 2):
        t = start
        while t <= stop:
            self.s.note_venue_message(B, t)                      # the maker venue keeps talking; the hedge venue (A) is silent: its gateway looks down and its book goes stale
            self.s.tick(t)
            t += step

    def chain_states(self):
        return [e["state"] for e in events(self.s, "HEDGE_STATE")]

    def test_a_late_maker_fill_after_a_trip_is_held_escalated_at_5_s_by_the_session_timer_and_closed_net_flat(self):
        from crypto_stat_arb.hedge_lifecycle import HedgeState as H
        s = self.build()
        self.s.note_venue_message(B, 10 * S)
        s._breaker_step(10 * S)                                  # A silent for 9 s with an open own order: TRIP (not a pause)
        self.assertEqual(s.breaker.state(), "TRIPPED")
        self.assertEqual(self.maker.state.value, "CANCEL_PENDING")         # the trip cancelled the resting quote; the venue has not answered
        self.maker_fill("0.01", 11 * S)                          # the fill the cancel raced
        (chain,) = s.oms.hedge_chains[self.plan.parent_id].values()
        self.assertEqual([e["reason"] for e in events(s, "HEDGE_DISPATCH_HELD")], ["hedge_book_stale"])
        self.assertEqual(self.hedge_venue.submits, [])           # HELD: nothing sent while the hedge book is stale
        self.tick_until(11 * S + S // 2, 15 * S + S // 2)
        self.assertNotEqual(chain.state, H.ESCALATED)            # not before the 5 s residual age
        self.tick_until(16 * S, 20 * S)
        (esc,) = [e for e in events(s, "HEDGE_STATE") if e.get("reason") == "residual age limit"]
        self.assertLessEqual(abs(esc["ts_ns"] - 16 * S), 1_000)   # escalated (1 ns execution step after the deadline) at fill + 5 s by the session's own tick (no market event in between)
        self.assertEqual(self.plan.state.value, "CLOSED")
        net = sum(s.ledger.positions.values(), Decimal(0))
        self.assertEqual(net, Decimal(0))                        # net flat
        # FINDING (reported, not changed): the deterministic unwind keeps the venue priority (owner, item 3) and completes the hedge on the HEDGE venue, although that venue's book is stale and its
        # gateway looks down; this fake venue fills it. Result: a hedged pair, not a flat maker leg.
        self.assertEqual([e["venue"] for e in events(s, "UNWIND_INTENT")], [A])
        self.assertEqual((s.ledger.positions[(B, INSTR)], s.ledger.positions[(A, INSTR)]), (Decimal("-0.01"), Decimal("0.01")))
        self.assertFalse(s.breaker.allow_signal(20.0, 0.0))      # the trip stays latched: no new risk until a manual reset

    def test_when_both_venues_refuse_the_unwind_the_plan_ends_in_the_alarm_with_the_exposure_stated(self):
        s = self.build(unwind_script=(("reject", "bybit 110007: insufficient margin"),) * 10)
        self.hedge_venue.script = [("reject", "binance -2019: Margin is insufficient.")] * 10
        self.s.note_venue_message(B, 10 * S)
        s._breaker_step(10 * S)
        self.maker_fill("0.01", 11 * S)
        self.tick_until(11 * S + S // 2, 60 * S)
        self.assertIn(self.plan.parent_id, s.oms.unwind_exhausted_alarms)
        self.assertEqual(sum(s.ledger.positions.values(), Decimal(0)), Decimal("-0.01"))  # the maker leg is still open, and on record


class Phase2Step7BookGateAndLossStop(unittest.TestCase):
    """K3B phase 2 step 7 (owner 2 Dec), two switches, both OFF by default.
    book_gate_rule valid_pair: the session's gate hides an invalid book while two are valid (two venues: one invalid still suspends, as today).
    oms.session_limits.loss_stop_last_mid_s (5 s, ASSUMED): the daily loss stop values a venue that HOLDS a position at its last valid mid for up to that long; then the mid is missing: no evaluation,
    new entries blocked (LIMIT_STATE loss_stop_mid ACTIVE, recorded, never silent) until a valid mid is back. A venue with zero position needs no mid (owner); its cash still counts. The missing-marks
    kill is unchanged."""

    def test_the_gate_rule_reaches_the_session_gate(self):
        self.assertIsNone(session().book_gate.min_valid_books)
        s = session(book_gate_rule="valid_pair")
        self.assertEqual(s.book_gate.min_valid_books, 2)
        with self.assertRaisesRegex(ValueError, "book_gate_rule"):
            session(book_gate_rule="any")
        with_books(s)
        self.assertEqual(s._hidden_venues(), ())
        s.books[(A, INSTR)].start_resync("stale")
        self.assertEqual(s._hidden_venues(), (A,))
        self.assertEqual(session()._hidden_venues(), ())                                           # off: nothing is ever hidden
        self.assertFalse(s.book_gate.allow(tuple(s.books.values()), 5 * S))                       # two venues, one invalid: suspended, as today

    def loss_session(self, hold=5.0, venue=None):
        from crypto_stat_arb.models import ChildOrder, OrderState, Side
        s = session(session_limits=limits(daily_loss_stop={"usdt_per_sol_of_clip": -50.0, "limit_usdt": -50.0}, **({} if hold is None else {"loss_stop_last_mid_s": hold})), strategies=[Fake()])
        with_books(s)
        s.ledger.apply_fill(ChildOrder(order_id="f1", parent_id="p", opportunity_id="o", venue=venue or A, instrument_id=INSTR, side=Side.BUY, quantity=Decimal("10"), limit_price=Decimal("100"),
                                       state=OrderState.FILLED, filled_quantity=Decimal("10"), average_price=Decimal("100")), 1)
        return s

    def test_a_held_venue_uses_its_last_mid_for_five_seconds_then_new_entries_stop_until_it_is_back(self):
        s = self.loss_session()
        s._limits_step(2 * S)
        self.assertIsNotNone(s._loss_baseline)
        s.books[(A, INSTR)].start_resync("stale")                                                  # the venue holding the long: no valid book
        s._limits_step(3 * S)                                                                      # 3 s after its last update: the last mid stands in
        self.assertEqual(s.limit_counters.get("loss_stop_last_mid_used"), 1)
        self.assertIsNone(s._new_quote_stop(3 * S))
        s._limits_step(6 * S + 1)                                                                  # more than 5 s: missing
        self.assertEqual(s._new_quote_stop(6 * S + 1), "loss_stop_mid_missing")
        self.assertEqual([(e["limit"], e["state"]) for e in events(s, "LIMIT_STATE") if e["limit"] == "loss_stop_mid"], [("loss_stop_mid", "ACTIVE")])
        self.assertEqual(s.limit_counters.get("loss_stop_skipped_evaluations"), 1)
        calls = s.strategies[0].calls
        s.on_event(snapshot(B, 6 * S + 2, seq=2), gate_allowed=True)
        self.assertEqual(s.strategies[0].calls, calls)                                             # no new entry asked for
        self.assertFalse(s.risk.kill_switch)                                                       # not a kill: the missing-marks kill is its own rule
        s.books[(A, INSTR)].apply(snapshot(A, 8 * S, seq=3))
        s._limits_step(9 * S)
        self.assertIsNone(s._new_quote_stop(9 * S))
        self.assertEqual([e["state"] for e in events(s, "LIMIT_STATE") if e["limit"] == "loss_stop_mid"], ["ACTIVE", "CLEARED"])

    def test_a_venue_with_no_position_needs_no_mid(self):
        s = self.loss_session(venue=A)
        s._limits_step(2 * S)
        s.books[(B, INSTR)].start_resync("stale")                                                  # B holds nothing
        s._limits_step(20 * S)
        self.assertIsNone(s._new_quote_stop(20 * S))
        self.assertIsNone(s.limit_counters.get("loss_stop_skipped_evaluations"))

    def test_an_invalid_third_venue_book(self):
        import dataclasses
        from crypto_stat_arb.models import ChildOrder, OrderState, Side
        from crypto_stat_arb.orderbook import OrderBook
        s = self.loss_session()
        s.cfg = dataclasses.replace(s.cfg, venues=tuple(s.cfg.venues) + ("OKX",))                  # step 0 refuses a three-venue session at start: the third venue is added after it, test only
        s.books[("OKX", INSTR)] = OrderBook("OKX", INSTR)
        s.books[("OKX", INSTR)].apply(snapshot("OKX", 1))
        s._limits_step(2 * S)
        s.books[("OKX", INSTR)].start_resync("stale")
        s._limits_step(20 * S)                                                                     # OKX holds nothing: no block
        self.assertIsNone(s._new_quote_stop(20 * S))
        s.ledger.positions[("OKX", INSTR)] = Decimal("-1")                                        # a short on OKX (set directly: OKX is not in this test's instrument master)
        s._limits_step(22 * S)                                                                     # OKX now holds a short and its last valid mid is 22 s old
        self.assertEqual(s._new_quote_stop(22 * S), "loss_stop_mid_missing")

    def test_off_by_default_today_skips_as_before(self):
        s = self.loss_session(hold=None)
        s._limits_step(2 * S)
        s.books[(A, INSTR)].start_resync("stale")
        s._limits_step(20 * S)
        self.assertIsNone(s._new_quote_stop(20 * S))                                               # today: the evaluation is skipped, nothing else
        self.assertNotIn("loss_stop_last_mid_s", s.limits_report()["config"])
        self.assertEqual([e for e in events(s, "LIMIT_STATE") if e["limit"] == "loss_stop_mid"], [])

    def test_the_profile_key(self):
        from crypto_stat_arb.config import session_limits_from_profile
        prof = {"oms": {"session_limits": {"daily_loss_stop_usdt_per_sol_of_clip": -5.0}}}
        self.assertNotIn("loss_stop_last_mid_s", session_limits_from_profile(prof, 1.0))
        prof["oms"]["session_limits"]["loss_stop_last_mid_s"] = 5
        self.assertEqual(session_limits_from_profile(prof, 1.0)["loss_stop_last_mid_s"], 5.0)
        prof["oms"]["session_limits"]["loss_stop_last_mid_s"] = 0
        with self.assertRaisesRegex(ValueError, "loss_stop_last_mid_s"):
            session_limits_from_profile(prof, 1.0)


class P10StopsPersistAndOperatorResets(unittest.TestCase):
    """P10 fixes 2, 3, 5 plus the coordinator's reset rules (owner 3 Dec). operations.persist_stops (ResidualPolicy.persist_stops, OFF): a latched kill switch and a TRIPPED breaker are saved
    in the plan store and come back latched after a restart (source RESTART_RESTORE), so the session stays stopped until an operator reset. TradingSession.operator_action: the three resets
    with who / why recorded (OPERATOR_ACTION), refused while the trigger still holds (an open net position for the breaker, the plan's residual for an unwind alarm, the kill switch's own
    reconciliation checks)."""
    cfg = CircuitBreakerConfig(trip_on_gateway_down=True, pause_on_gateway_down_when_flat=True, heartbeat_timeout_s=2.0)

    def persistent(self, tmp, name="plans.sqlite"):
        from dataclasses import replace
        from crypto_stat_arb.plan_store import ParentPlanStore
        cfg = replace(CFG, residual_policy=replace(CFG.residual_policy, persist_stops=True))
        return TradingSession(cfg, execution_mode=ExecutionMode.INTERNAL_SIMULATION, breaker_config=self.cfg, plan_store=ParentPlanStore(Path(tmp) / name))

    def trip(self, s):
        with_books(s, "99.0", "101.0")
        s._breaker_step(1 * S)
        s.ledger.positions[(A, INSTR)] = Decimal("5")
        s._breaker_step(20 * S)
        self.assertEqual(s.breaker.state(), "TRIPPED")

    def test_off_by_default(self):
        from crypto_stat_arb.execution import ResidualPolicy
        self.assertIs(ResidualPolicy.__dataclass_fields__["persist_stops"].default, False)

    def test_a_tripped_breaker_and_a_kill_switch_survive_a_restart(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            s1 = self.persistent(tmp)
            self.trip(s1)
            s1.oms.risk.activate_kill_switch(now_ns=21 * S, reason="test stop", source="TEST", ledger=s1.ledger)
            s1.oms.plan_store.close()
            s2 = self.persistent(tmp)
            self.assertEqual(s2.breaker.state(), "TRIPPED")
            self.assertTrue(s2.oms.risk.kill_switch)
            restored = [e for e in s2.ledger.events if e["event_type"] == "KILL_SWITCH_STATE_TRANSITION"]
            self.assertEqual(restored[-1]["source"], "RESTART_RESTORE")
            self.assertTrue(events(s2, "STOP_RESTORED_AFTER_RESTART"))
            s2.oms.plan_store.close()

    def test_without_the_switch_a_restart_starts_clear_as_before(self):
        import tempfile
        from crypto_stat_arb.plan_store import ParentPlanStore
        with tempfile.TemporaryDirectory() as tmp:
            s1 = TradingSession(CFG, execution_mode=ExecutionMode.INTERNAL_SIMULATION, breaker_config=self.cfg, plan_store=ParentPlanStore(Path(tmp) / "p.sqlite"))
            self.trip(s1)
            s1.oms.plan_store.close()
            s2 = TradingSession(CFG, execution_mode=ExecutionMode.INTERNAL_SIMULATION, breaker_config=self.cfg, plan_store=ParentPlanStore(Path(tmp) / "p.sqlite"))
            self.assertEqual(s2.breaker.state(), "OK")
            s2.oms.plan_store.close()

    def test_operator_resets_are_ledgered_and_refused_while_the_trigger_holds(self):
        s = session(self.cfg)
        self.trip(s)
        r = s.operator_action("reset_breaker", operator_id="ops-1", reason="checked the venues", now_ns=30 * S)
        self.assertEqual((r["result"], s.breaker.state()), ("refused", "TRIPPED"))
        self.assertIn("net", r["why"])
        s.ledger.positions[(A, INSTR)] = Decimal("0")
        r = s.operator_action("reset_breaker", operator_id="ops-1", reason="flat again", now_ns=31 * S)
        self.assertEqual((r["result"], s.breaker.state()), ("done", "OK"))
        rows = events(s, "OPERATOR_ACTION")
        self.assertEqual([(e["action"], e["result"], e["operator_id"], e["reason"]) for e in rows],
                         [("reset_breaker", "refused", "ops-1", "checked the venues"), ("reset_breaker", "done", "ops-1", "flat again")])
        self.assertEqual(s.operator_action("reset_breaker", operator_id="ops-1", reason="again", now_ns=32 * S)["result"], "refused")   # not tripped
        with self.assertRaisesRegex(ValueError, "operator"):
            s.operator_action("reset_breaker", operator_id="", reason="x", now_ns=33 * S)
        with self.assertRaisesRegex(ValueError, "unknown"):
            s.operator_action("flatten_everything", operator_id="ops-1", reason="x", now_ns=33 * S)
        self.assertEqual(s.operator_action("reset_kill_switch", operator_id="ops-1", reason="x", now_ns=34 * S)["result"], "refused")      # not active
        self.assertEqual(s.operator_action("reset_unwind_exhausted_alarm", operator_id="ops-1", reason="x", now_ns=35 * S)["result"], "refused")   # none held

    def test_an_operators_action_in_an_outage_of_the_journal_stops_its_repeated_alarm(self):
        """23 Dec, F4b. An action that was refused has done nothing: the alarm goes on."""
        s = session(self.cfg)
        s.oms._journal_down = {"since_ns": 1 * S, "tried_ns": 1 * S, "error": "disk I/O error"}
        s.operator_action("reset_kill_switch", operator_id="ops-1", reason="x", now_ns=2 * S)
        self.assertNotIn("operator", s.oms._journal_down)
        self.assertEqual(s.operator_action("flatten", operator_id="ops-1", reason="x", now_ns=3 * S)["result"], "done")
        self.assertEqual(s.oms._journal_down["operator"], "flatten")

    def test_an_unwind_alarm_reset_is_refused_while_its_residual_is_open(self):
        from types import SimpleNamespace
        s = session(self.cfg)
        s.oms.plans["p-1"] = SimpleNamespace(residual_base=Decimal("0.3"))
        s.oms.unwind_exhausted_alarms["p-1"] = {"alarm": "UNWIND_EXHAUSTED_ALARM"}
        r = s.operator_action("reset_unwind_exhausted_alarm", operator_id="ops-1", reason="x", now_ns=1 * S, parent_id="p-1")
        self.assertEqual(r["result"], "refused"); self.assertIn("residual", r["why"])
        s.oms.plans["p-1"] = SimpleNamespace(residual_base=Decimal("0"))
        self.assertEqual(s.operator_action("reset_unwind_exhausted_alarm", operator_id="ops-1", reason="x", now_ns=2 * S, parent_id="p-1")["result"], "done")
        self.assertNotIn("p-1", s.oms.unwind_exhausted_alarms)

    def test_step1d_the_liquidation_alarm_is_cleared_by_a_named_operator_and_refused_while_the_position_is_open(self):
        """Build instructions of 7 Dec, Step 1d: clear_liquidation_alarm is an operator action. Refused with no private stream, with no alarm held and while the net position is open;
        done when flat: the router's own clear runs (LIQUIDATION_ALARM_CLEARED) and new risk is no longer blocked."""
        from crypto_stat_arb.private_stream import PrivateStreamRouter
        self.assertIn("clear_liquidation_alarm", TradingSession.OPERATOR_ACTIONS)
        s = session(self.cfg)
        act = lambda t: s.operator_action("clear_liquidation_alarm", operator_id="ops-1", reason="flattened by hand", now_ns=t * S)
        r = act(1)
        self.assertEqual(r["result"], "refused"); self.assertIn("no private stream", r["why"])
        s.private_stream = PrivateStreamRouter(s.oms, (A, B), forward_account=True)
        s.private_stream.state.update({A: "UP", B: "UP"})                    # both streams connected, so only the alarm can block
        self.assertFalse(s.private_stream.blocks_new_risk(B))
        r = act(2)
        self.assertEqual(r["result"], "refused"); self.assertIn("no liquidation alarm", r["why"])
        s.private_stream.liquidation_alarms[A] = 3 * S
        self.assertTrue(s.private_stream.blocks_new_risk(B))                 # an alarm on one venue blocks every venue
        s.ledger.positions[(A, INSTR)] = Decimal("5")                        # the pair is one-legged: 5 on A, 0 on B
        r = act(4)
        self.assertEqual(r["result"], "refused"); self.assertIn("net position 5", r["why"])
        self.assertEqual(sorted(s.private_stream.liquidation_alarms), [A])
        s.ledger.positions[(A, INSTR)] = Decimal("0")
        r = act(5)
        self.assertEqual((r["result"], dict(s.private_stream.liquidation_alarms)), ("done", {}))
        self.assertFalse(s.private_stream.blocks_new_risk(B))
        cleared = events(s, "LIQUIDATION_ALARM_CLEARED")
        self.assertEqual([(e["venues"], e["operator"], e["ts_ns"]) for e in cleared], [([A], "ops-1", 5 * S)])
        self.assertEqual([(e["result"]) for e in events(s, "OPERATOR_ACTION")], ["refused", "refused", "refused", "done"])
        self.assertEqual(act(6)["result"], "refused")                        # nothing held any more

    def test_step9b_a_named_operator_can_latch_the_kill_switch_and_flatten_a_running_session(self):
        """Build instructions of 7 Dec, Step 9b (the kill and flatten runbooks need a command): two operator actions beside the four resets. activate_kill_switch latches the existing kill
        switch (source OPERATOR) and is refused when it is already active; flatten calls the session's own enter_flatten (entries stopped, each strategy's force_exit asked once) and is refused
        when the session is already flattening. Both are recorded as OPERATOR_ACTION with who and why, and both keep the session running."""
        self.assertTrue({"activate_kill_switch", "flatten"} <= set(TradingSession.OPERATOR_ACTIONS))

        class Exits:
            strategy_id, allow_entries, asked = "exits", True, 0

            def evaluate(self, books, now):
                return None

            def force_exit(self, books, now):
                Exits.asked += 1
                return None                                                  # nothing open: no closing order

        strat = Exits()
        s = session(self.cfg, strategies=[strat])
        with self.assertRaises(ValueError):
            s.operator_action("flatten", operator_id=" ", reason="x", now_ns=1 * S)             # an operator must be named
        r = s.operator_action("flatten", operator_id="ops-1", reason="venue maintenance at 12:00", now_ns=2 * S)
        self.assertEqual((r["result"], s.flattening, strat.allow_entries, Exits.asked), ("done", True, False, 1))
        self.assertIn("0 closing order(s) sent", r["why"])
        r = s.operator_action("flatten", operator_id="ops-1", reason="again", now_ns=3 * S)
        self.assertEqual(r["result"], "refused"); self.assertIn("already flattening", r["why"])
        self.assertEqual(Exits.asked, 1)
        self.assertFalse(s.oms.risk.kill_switch)                                                # a flatten is not a kill
        r = s.operator_action("activate_kill_switch", operator_id="ops-2", reason="unexplained position on the venue", now_ns=4 * S)
        self.assertEqual((r["result"], s.oms.risk.kill_switch), ("done", True))
        kill = events(s, "KILL_SWITCH_STATE_TRANSITION")[-1]
        self.assertEqual((kill["source"], kill["operator_id"]), ("OPERATOR", "ops-2"))
        self.assertIn("unexplained position on the venue", kill["reason"])
        r = s.operator_action("activate_kill_switch", operator_id="ops-2", reason="again", now_ns=5 * S)
        self.assertEqual(r["result"], "refused"); self.assertIn("already active", r["why"])
        self.assertEqual([(e["action"], e["operator_id"], e["result"]) for e in events(s, "OPERATOR_ACTION")],
                         [("flatten", "ops-1", "done"), ("flatten", "ops-1", "refused"), ("activate_kill_switch", "ops-2", "done"), ("activate_kill_switch", "ops-2", "refused")])

    def test_step9b_the_operator_command_writes_and_the_session_applies_a_kill_request(self):
        import tempfile
        from crypto_stat_arb.paper_live import poll_operator_requests, write_operator_request
        s = session(self.cfg)
        with tempfile.TemporaryDirectory() as d:
            path = write_operator_request(d, "activate_kill_switch", operator_id="ops-1", reason="runbook 1", now_s=100.0)
            self.assertTrue(path.name.endswith("_activate_kill_switch.json"))
            got = poll_operator_requests(d, s, now_ns=101 * S)
            self.assertEqual([(g["action"], g["result"]) for g in got], [("activate_kill_switch", "done")])
            self.assertTrue(path.with_suffix(".done").exists())
        self.assertTrue(s.oms.risk.kill_switch)


class Step1fAbsoluteLossStop(unittest.TestCase):
    """Build instructions of 7 Dec, Step 1f. oms.session_limits.loss_stop_abs_usdt {session, per_venue}: a loss stop in USDT beside the per-SOL daily stop, in the same once-a-second
    evaluation, with the same latched kill switch. Session = equity against the session's FIRST evaluation (not taken again at 00:00 UTC); per venue = that venue's cash plus its position
    at its mid against the same first evaluation. Every figure here is ASSUMED (build session, 7 Dec): the owner sets the real ones."""

    def held(self, abs_stop, short_on_b=False):
        s = session(session_limits=limits(loss_stop_abs=abs_stop))
        with_books(s)                                                                               # both mids 100
        from crypto_stat_arb.models import ChildOrder, OrderState, Side
        fill = lambda oid, venue, side: s.ledger.apply_fill(ChildOrder(order_id=oid, parent_id="p", opportunity_id="o", venue=venue, instrument_id=INSTR, side=side, quantity=Decimal("10"),
                                                                    limit_price=Decimal("100"), state=OrderState.FILLED, filled_quantity=Decimal("10"), average_price=Decimal("100")), 1)
        fill("f1", A, Side.BUY)                                                                     # long 10 on A
        if short_on_b:
            fill("f2", B, Side.SELL)                                                                # and short 10 on B: a hedged pair
        return s

    def fall(self, s, t):
        for v in CFG.venues:
            s.books[(v, INSTR)].apply(snapshot(v, t, "98.0", "100.0", seq=5))                       # the mid falls from 100 to 99
        s.oms._books.update(s.books)

    def test_a_session_loss_at_the_limit_trips_the_latched_kill_switch_once(self):
        s = self.held({"session_usdt": -8.0, "per_venue_usdt": {}})
        s._limits_step(2 * S)                                                                       # the baseline
        self.assertFalse(s.risk.kill_switch)
        self.fall(s, 3 * S)                                                                         # long 10, mid -1: -10 against the -8 limit
        s._limits_step(4 * S)
        self.assertTrue(s.risk.kill_switch)
        self.assertTrue(s.risk.kill_switch_reason.startswith("session loss stop"))
        s._limits_step(6 * S)
        rows = [e for e in events(s, "LIMIT_STATE") if e["limit"] == "session_loss_stop"]
        self.assertEqual([(e["state"], Decimal(e["pnl_usdt"]), e["limit_usdt"]) for e in rows], [("ACTIVE", Decimal("-10"), -8.0)])
        rep = s.limits_report()["absolute_loss"]
        self.assertEqual((Decimal(rep["session"]["min_pnl_usdt"]), rep["session"]["limit_usdt"]), (Decimal("-10"), -8.0))
        self.assertEqual({v: Decimal(x["min_pnl_usdt"]) for v, x in rep["per_venue"].items()}, {A: Decimal("-10"), B: Decimal("0")})
        self.assertNotIn("daily_loss_stop", s._limit_kills)                                         # the per-SOL stop is not configured here: untouched

    def test_a_venue_stop_trips_on_that_venues_loss_even_when_the_hedged_pair_is_flat(self):
        s = self.held({"session_usdt": -8.0, "per_venue_usdt": {A: -8.0, B: -8.0}}, short_on_b=True)
        s._limits_step(2 * S)
        self.fall(s, 3 * S)                                                                         # A: long 10 x -1 = -10; B: short 10 x -1 = +10; the pair: 0
        s._limits_step(4 * S)
        self.assertTrue(s.risk.kill_switch)
        self.assertEqual(sorted(s._limit_kills), ["venue_loss_stop"])                               # the session stop (-8) did not trip: the pair's P&L is 0
        (row,) = [e for e in events(s, "LIMIT_STATE") if e["limit"] == "venue_loss_stop"]
        self.assertEqual((row["venue"], Decimal(row["pnl_usdt"]), row["limit_usdt"]), (A, Decimal("-10"), -8.0))
        rep = s.limits_report()["absolute_loss"]
        self.assertEqual(Decimal(rep["session"]["min_pnl_usdt"]), Decimal("0"))
        self.assertEqual({v: Decimal(x["min_pnl_usdt"]) for v, x in rep["per_venue"].items()}, {A: Decimal("-10"), B: Decimal("0")})

    def test_inside_the_limits_nothing_trips_and_the_session_baseline_is_not_taken_again_at_midnight(self):
        s = self.held({"session_usdt": -12.0, "per_venue_usdt": {A: -12.0}})
        s._limits_step(2 * S)
        base = s._loss_abs_base
        self.fall(s, 3 * S)
        s._limits_step(4 * S)
        self.assertFalse(s.risk.kill_switch)                                                        # -10 against -12
        s._limits_step(4 * S + 86_400 * S)                                                          # the next UTC day
        self.assertIs(s._loss_abs_base, base)                                                       # still the session's first evaluation
        self.assertEqual(Decimal(s.limits_report()["absolute_loss"]["session"]["min_pnl_usdt"]), Decimal("-10"))

    def test_an_operator_reset_clears_the_latch_and_takes_the_baseline_again(self):
        s = self.held({"session_usdt": -8.0, "per_venue_usdt": {}})
        s._limits_step(2 * S)
        self.fall(s, 3 * S)
        s._limits_step(4 * S)
        self.assertTrue(s.risk.kill_switch)
        s.risk.kill_switch = False                                                                  # the operator's logged reset (tested in test_oms)
        s._limits_step(6 * S)
        self.assertEqual([e["state"] for e in events(s, "LIMIT_STATE") if e["limit"] == "session_loss_stop"], ["ACTIVE", "CLEARED"])
        s._limits_step(8 * S)
        self.assertFalse(s.risk.kill_switch)                                                        # re-based at the reset: the same loss does not trip again

    def test_the_block_is_validated_and_absent_means_off(self):
        from crypto_stat_arb.config import session_limits_from_profile
        from new_backtest.profiles import load_profile
        prof = lambda v: {"oms": {"session_limits": {"loss_stop_abs_usdt": v}}}
        self.assertEqual(session_limits_from_profile(prof({"session": -50, "per_venue": {"bybit": -30, "BINANCE": -40.5}}), 1.0)["loss_stop_abs"],
                         {"session_usdt": -50.0, "per_venue_usdt": {"BYBIT": -30.0, "BINANCE": -40.5}})
        self.assertEqual(session_limits_from_profile(prof({"session": -50}), 1.0)["loss_stop_abs"], {"session_usdt": -50.0, "per_venue_usdt": {}})
        for bad in ({"session": 50}, {"session": 0}, {"per_venue": {"bybit": 1}}, {}, {"session": -5, "daily": -1}, -50, {"per_venue": {}}):
            with self.assertRaisesRegex(ValueError, "loss_stop_abs_usdt"):
                session_limits_from_profile(prof(bad), 1.0)
        for name in ("perp_perp_maker_taker_v1_18", "perp_perp_maker_taker_v1_20", "perp_perp_maker_taker_v1_21", "perp_perp_maker_taker_v1_22"):
            self.assertNotIn("loss_stop_abs", session_limits_from_profile(load_profile(name), 1.0), name)
        s = session(session_limits=limits())
        self.assertNotIn("absolute_loss", s.limits_report())                                        # the report as before without the key


class P10MonitorStateAndControlFiles(unittest.TestCase):
    """P10 fixes 4 and 2 (owner 3 Dec). session.monitor_state(): kill switch, breaker and open residual for the live 1 s monitor (the feed service takes it through
    monitor_state_provider, set by paper only with operations.monitor_session_state; None = the monitor as before). The control path: an operator file <run_dir>/control/<name>.json
    (written by write_operator_request, the cli command), read by poll_operator_requests, applied through operator_action and renamed .done or .refused with the result."""

    def test_monitor_state(self):
        s = session(PauseVersusTrip.cfg)
        st = s.monitor_state()
        self.assertEqual((st["kill_switch"]["state"], st["breaker"]["state"]), ("INACTIVE", "OK"))
        self.assertIn("open_residual_base", st["residual"])

    def test_incident_risk_state_is_the_monitor_state_plus_exposure_aggregates_and_no_order_ids(self):
        """User 7 Dec (status item 15): what an incident capture keeps of the session at each mark. Aggregates only."""
        s = session(PauseVersusTrip.cfg)
        st = s.incident_risk_state(2_000_000_000)
        self.assertEqual(st["sampled_ts_ns"], 2_000_000_000)
        self.assertEqual({k: st[k] for k in ("kill_switch", "breaker", "residual", "alarms_held")}, s.monitor_state())
        self.assertEqual(st["alert_context"], s.alert_context(2_000_000_000))
        self.assertEqual(set(st["positions_base"]), set(s.cfg.venues))
        self.assertEqual(st["open_orders"], {"total": 0, "by_venue": {}})
        self.assertNotIn("order_id", str(st))
        from types import SimpleNamespace
        from crypto_stat_arb.models import OrderState, PlanState
        child = lambda venue, state: SimpleNamespace(venue=venue, state=state)
        plans = {"open": SimpleNamespace(state=PlanState.DISPATCHED, children=[child("BYBIT", OrderState.ACKNOWLEDGED), child("BYBIT", OrderState.FILLED), child("BINANCE", OrderState.SENT)]),
                 "refused": SimpleNamespace(state=PlanState.CLOSED, children=[child("BYBIT", OrderState.CREATED)])}       # never sent: not live (oms.order_may_be_live)
        with mock.patch.object(s.oms, "plans", plans), mock.patch.object(s, "monitor_state", return_value={}), mock.patch.object(s, "alert_context", return_value={}):
            self.assertEqual(s.incident_risk_state(1)["open_orders"], {"total": 2, "by_venue": {"BINANCE": 1, "BYBIT": 1}})

    def test_the_live_monitor_uses_the_provider_only_when_set(self):
        from crypto_stat_arb.live_feed import LiveOrderBookService
        self.assertIsNone(getattr(LiveOrderBookService, "monitor_state_provider", "absent"))

    def test_control_files_round_trip(self):
        import json, tempfile
        from crypto_stat_arb.paper_live import poll_operator_requests, write_operator_request
        s = session(PauseVersusTrip.cfg)
        with tempfile.TemporaryDirectory() as tmp:
            f = write_operator_request(Path(tmp), "reset_breaker", operator_id="ops-1", reason="flat", now_s=1.0)
            self.assertEqual(f.parent.name, "control")
            with self.assertRaisesRegex(ValueError, "action"):
                write_operator_request(Path(tmp), "launch", operator_id="ops-1", reason="x")
            out = poll_operator_requests(Path(tmp), s, now_ns=5 * S)
            self.assertEqual([r["result"] for r in out], ["refused"])                       # the breaker is not tripped
            self.assertFalse(list((Path(tmp) / "control").glob("*.json")))
            done = list((Path(tmp) / "control").glob("*.refused"))
            self.assertEqual(json.loads(done[0].read_text())["result"]["why"], out[0]["why"])
            self.assertEqual(poll_operator_requests(Path(tmp), s, now_ns=6 * S), [])          # nothing pending


class BreakerCountsPerMakerOrder(unittest.TestCase):
    """Owner 3 Dec ("yes, use your recommendations for all decisions"; coordinator decision 1; measure29_3dec/FOLLOWUP_3DEC.md): one 1 SOL maker fill in 4 parts opened 4 hedge chains,
    and their 4 REJECTED first outcomes counted as 4 consecutive failures (limit 3: TRIP at 20:54:13). Switch breaker.count_per_maker_order (OFF): the breaker counts at most one
    failure per maker order (parent), and a success only while nothing was counted for that parent. Off: one count per hedge chain, as before."""
    cfg = CircuitBreakerConfig(consecutive_failures=3)

    def drive(self, per_parent):
        from dataclasses import replace
        s = session(replace(self.cfg, count_per_maker_order=True) if per_parent else self.cfg)
        with_books(s)
        s._breaker_step(1 * S)
        for i in range(4):                                                                  # one maker order (p-1), four partial-fill hedge chains, each REJECTED first
            s.ledger.record("HEDGE_STATE", 2 * S + i, chain_id=f"c{i}", parent_id="p-1", from_state="HEDGE_PENDING", to_state="REJECTED")
        s._breaker_step(3 * S)
        return s

    def test_one_maker_order_is_one_failure_with_the_switch(self):
        self.assertIs(CircuitBreakerConfig.__dataclass_fields__["count_per_maker_order"].default, False)
        self.assertEqual(self.drive(False).breaker.state(), "TRIPPED")                       # today: 4 chains = 4 failures >= 3
        on = self.drive(True)
        self.assertEqual((on.breaker.state(), on.breaker._consecutive_failures), ("OK", 1))

    def test_three_separate_maker_orders_still_trip(self):
        from dataclasses import replace
        s = session(replace(self.cfg, count_per_maker_order=True))
        with_books(s)
        s._breaker_step(1 * S)
        for i in range(3):
            s.ledger.record("HEDGE_STATE", 2 * S + i, chain_id=f"c{i}", parent_id=f"p-{i}", from_state="HEDGE_PENDING", to_state="REJECTED")
        s._breaker_step(3 * S)
        self.assertEqual(s.breaker.state(), "TRIPPED")

    def test_the_profile_key_reaches_the_breaker(self):
        from new_backtest.session_replay import profile_safety_values
        block = {"consecutive_failures": 3, "failure_rate_window_n": None, "failure_rate_thresh": None, "trip_on_failed_unwind": True, "net_exposure_s": 5.0, "unknown_order_s": 2.0,
                 "trip_on_gateway_down": True, "heartbeat_timeout_s": 10.0, "tripped_unwind_retries": 10}
        self.assertIs(profile_safety_values({"breaker": block}, True)[1].count_per_maker_order, False)
        self.assertIs(profile_safety_values({"breaker": {**block, "count_per_maker_order": True}}, True)[1].count_per_maker_order, True)

    def test_the_reset_key_reaches_the_breaker(self):
        """Owner 5 Dec (labelled simulated breaker reset for 3 Dec): the replay passes breaker.simulated_operator_reset_s to the breaker; absent = None (a trip stays)."""
        from new_backtest.session_replay import profile_safety_values
        block = {"consecutive_failures": 3, "failure_rate_window_n": 20, "failure_rate_thresh": 0.05, "trip_on_failed_unwind": True, "net_exposure_s": 5.0, "unknown_order_s": 2.0,
                 "trip_on_gateway_down": True, "heartbeat_timeout_s": 10.0, "tripped_unwind_retries": 10}
        self.assertIsNone(profile_safety_values({"breaker": block}, True)[1].simulated_operator_reset_s)
        self.assertIsNone(profile_safety_values({"breaker": {**block, "simulated_operator_reset_s": None}}, True)[1].simulated_operator_reset_s)
        self.assertEqual(profile_safety_values({"breaker": {**block, "simulated_operator_reset_s": 300}}, True)[1].simulated_operator_reset_s, 300.0)
