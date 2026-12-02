"""DRAFT tests (30 Nov, option2_tier1_holes_30nov). Not in tests/: the build session adds them later. Run read-only from crypto_MFT_arb_platform/:
    python3.12 -I -B -m pytest -p no:cacheprovider ../out/integration/option2_tier1_holes_30nov/test_drafts/test_draft_b06_h04.py -q
(the file puts tests/ and src/ on sys.path itself).

B06  an IOC hedge that fills part: the fill is booked ONCE, the remainder is the chain's open exposure on the SAME residual clock (opened at the maker fill, not at the partial), and a
     submission alone books nothing. Existing coverage: test_fill_triggered.py::...::test_a_partly_filled_hedge_retries_only_the_remainder asserts only the retry QUANTITY.
H04  the hedge is HELD while its book is not valid. Existing: test_core_hedge_scenarios.py::HedgeOnANonValidBook (held -> sent; held -> 5 s -> unwound on a valid maker book) and
     ::FailureCasesFromTheReportsNotInH01ToH40OrS1ToS19::test_u2_... (one unwind venue down, the next valid). NOT covered: EVERY unwind venue untradable. The last test pins
     today's behaviour (observed 30 Nov with scripts/h04_trace.py): no order, the exposure stays open, no unwind attempt is ever counted, the kill switch trips 30 s after the breach.
     It is a CHARACTERISATION test: if the owner approves a recovery step, its assertions change.
Residual policy: v1_18's values read through the profile loader on 30 Nov (max_residual_age 5 s, kill_after 30 s, hedge_venue_priority BINANCE then BYBIT, 3 unwind attempts); the
residual bound is 0.002 here because the scenario instrument's lot is 0.001 (v1_18: 0.01 SOL).
"""
from __future__ import annotations

import sys
import unittest
from decimal import Decimal
from pathlib import Path

TESTS = Path("/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/tests")
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS.parent / "src"))

from crypto_stat_arb.execution import ExecutionEventType, ResidualPolicy        # noqa: E402
from crypto_stat_arb.hedge_lifecycle import HedgePolicy, HedgeState as H         # noqa: E402
from test_core_hedge_scenarios import INSTR, MS, S, Scenario                     # noqa: E402


def v118_residual():
    return ResidualPolicy(max_residual_base=Decimal("0.002"), max_residual_age_ns=5 * S, kill_after_ns=30 * S, hedge_venue_priority=("BINANCE", "BYBIT"), max_unwind_attempts=3)


class B06PartialIocBookedOnceRemainderOnTheClock(Scenario):
    def hedge_orders(self):
        return [o for o in self.plan.children if o.order_role == "HEDGE"]

    def hedge_fill_events(self):
        ids = {o.order_id for o in self.hedge_orders()}
        return [e for e in self.ledger.events if e["event_type"] == "FILL" and e.get("order_id") in ids]

    def test_a_submission_alone_books_nothing(self):
        self.build(hedge=["ack"], residual=v118_residual())                     # the venue acknowledges and never fills
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        self.assertEqual(len(self.hedge_orders()), 1)
        self.assertEqual(self.chain.state, H.SUBMITTED)
        self.assertEqual(self.chain.hedged_qty, 0.0)
        self.assertEqual(self.position("BINANCE"), 0.0)                          # submitted is not filled
        self.assertEqual(self.hedge_fill_events(), [])

    def test_the_partial_is_booked_once_and_the_remainder_keeps_the_makers_clock(self):
        self.build(hedge=[("ioc_partial", "1.2"), ("fill", None)], policy=HedgePolicy(retry_limit=1, retry_backoff_ns=50 * MS), residual=v118_residual())
        self.bybit.script = [("fill", None)]                                    # an unwind on the maker venue fills
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        c = self.chain
        opened = c.opened_ts
        self.assertEqual(self.position("BINANCE"), -1.2)                         # the partial, once
        self.assertEqual(len(self.hedge_fill_events()), 1)
        self.assertAlmostEqual(c.exposure_qty - c.hedged_qty, 0.8)               # the remainder is open exposure
        self.books[("BINANCE", INSTR)].start_resync("stale")                    # the retry is now held on a non-valid book
        self.oms.advance_time(5 * S + 60 * MS)
        self.assertEqual(len(self.hedge_orders()), 1)                            # held, not sent blind
        self.assertEqual(c.opened_ts, opened)                                   # the partial did not restart the residual clock
        self.oms.advance_time(5 * S + 4_900 * MS)
        self.assertNotIn("ESCALATED", [e["to"] for e in c.events])              # still inside 5 s of the MAKER fill
        self.oms.advance_time(10 * S + 100 * MS)
        self.assertIn("ESCALATED", [e["to"] for e in c.events])                 # 5 s after the maker fill
        self.assertEqual([(o.venue, o.quantity) for o in self.unwinds()], [("BYBIT", Decimal("0.8"))])     # only the remainder is unwound (BINANCE skipped: not valid)
        self.assertEqual(len(self.hedge_fill_events()), 1)                       # the partial was never booked again
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (1.2, -1.2))


class H04HeldHedgeWhenEveryUnwindVenueIsDown(Scenario):
    def test_characterisation_no_order_exposure_open_kill_at_30_s_after_the_breach(self):
        self.build(hedge=[("fill", None)], residual=v118_residual())
        self.bybit.script = [("fill", None)]
        self.books[("BINANCE", INSTR)].start_resync("stale")
        self.books[("BYBIT", INSTR)].start_resync("stale")
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        self.oms.advance_time(int(9.9 * S))
        self.assertEqual((self.chain.state, len(self.plan.children)), (H.HEDGE_PENDING, 1))        # held: only the maker order exists
        self.oms.advance_time(int(10.1 * S))
        self.assertEqual(self.chain.state, H.UNWINDING)                                            # the residual deadline (5 s) escalated it
        skipped = [e for e in self.ledger.events if e["event_type"] == "UNWIND_VENUE_SKIPPED"]
        self.assertEqual([e["venue"] for e in skipped], ["BINANCE", "BYBIT"])                     # both venues refused once, then retried with a backoff
        for t in (20, 39):
            self.oms.advance_time(t * S)
            self.assertFalse(self.oms.risk.kill_switch)
        self.oms.advance_time(41 * S)
        self.assertTrue(self.oms.risk.kill_switch)                                                 # 30 s after the breach at 10 s
        self.assertTrue(any(e["event_type"] == "RESIDUAL_BREACH_KILL_ESCALATION" for e in self.ledger.events))
        self.oms.advance_time(300 * S)
        self.assertEqual(self.unwinds(), [])                                                       # no order was ever sent
        self.assertEqual(self.plan.unwind_attempts, 0)                                             # a skipped venue never consumes an attempt ...
        self.assertNotIn(self.plan.parent_id, self.oms.unwind_exhausted_alarms)                    # ... so the unwind-exhausted alarm never fires
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (2.0, 0.0))           # the exposure is still fully open at 300 s

    def test_the_exposure_closes_when_one_venue_comes_back(self):
        from test_fill_triggered import book_at
        self.build(hedge=[("fill", None)], residual=v118_residual())
        self.bybit.script = [("fill", None)]
        self.books[("BINANCE", INSTR)].start_resync("stale")
        self.books[("BYBIT", INSTR)].start_resync("stale")
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        self.oms.advance_time(20 * S)
        fresh = book_at("BYBIT", "99.0", "101.0", 59 * S)
        self.oms._books[("BYBIT", INSTR)] = fresh
        self.oms.on_book_update("BYBIT", INSTR, 60 * S)
        self.oms.advance_time(60 * S)
        self.assertEqual([(o.venue, o.filled_quantity) for o in self.unwinds()], [("BYBIT", Decimal("2.0"))])
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (0.0, 0.0))


if __name__ == "__main__":
    unittest.main()
