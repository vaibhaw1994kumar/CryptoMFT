"""DRAFT tests (30 Nov, option2_tier1_holes_30nov), Part 4 item 4: MR02 / MR04 for what is ON in v1_18 (own_impact overlay = the adapter's withheld takes,
execution.py `_consumed`; no refill ledger, no level 3). Two overlapping own orders must not consume the same depth through the own-take shadow, on BOTH book classes the
replay's taker walk reads:
  class R  the real core book (recorded live sessions: no truth books, session_replay.py:229 `not recorded`): every walk reads the SAME object.
  class T  a fresh venue-truth copy per arrival (research data with hedge_arrival_book truth, queue_adapter.py `_truth_book` -> core_book_from_float): every walk reads a NEW
           object whose (snapshots, resyncs) marker is always (1, 0), so `_refresh` never releases on it (audit B-2).
  class T1 the same as T with a best-bid/ask-only book (Binance in March 2024).
Existing: test_impact_model.py::OwnConsumptionTakerWalk::test_two_orders_in_a_row_cannot_take_the_same_liquidity covers class R only (sequential orders, same book object, refill
ledger and the overlay control). Not covered: class T / T1, two parents in the same nanosecond, and a second order that only PARTLY overlaps the first one's levels.
NOT covered here (the 30 Nov order's A1 / A2, cited, not redone): level 3 (refused at start), and when a withheld take counts as refilled (a published level shrinking, a snapshot).
Run read-only from crypto_MFT_arb_platform/:
    python3.12 -I -B -m pytest -p no:cacheprovider ../out/integration/option2_tier1_holes_30nov/test_drafts/test_draft_mr02_mr04.py -q
"""
from __future__ import annotations

import sys
import unittest
from decimal import Decimal
from pathlib import Path

TESTS = Path("/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/tests")
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS.parent / "src"))

import test_queue_adapter as tq                                                         # noqa: E402
from crypto_stat_arb.execution import CanonicalOrderRequest, OrderAction, OrderType, TimeInForce   # noqa: E402
from crypto_stat_arb.models import Side                                                  # noqa: E402

FULL = ([["100.00", "50"], ["99.99", "100"], ["99.80", "100"]], [["100.02", "50"], ["100.03", "100"]])
BBO = ([["100.00", "50"]], [["100.02", "50"]])


def sell(a, book, order_id, parent, qty, ts_ns):
    r = CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id=order_id, parent_opportunity_id="op-" + parent, parent_order_id=parent, instrument_id=tq.INSTR, venue=tq.VENUE,
                                     side=Side.SELL, price=Decimal("99.50"), quantity=Decimal(qty), order_type=OrderType.LIMIT, time_in_force=TimeInForce.IOC, post_only=False, created_ts_ns=ts_ns)
    cb = a.handle(r, book)[-1]
    return cb.cumulative_filled_quantity, cb.average_price


class OverlappingOwnOrdersOnBothBookClasses(unittest.TestCase):
    def books(self, cls, levels):
        """A callable giving the book each walk reads: the same object (R) or a fresh copy per arrival (T, T1)."""
        if cls == "R":
            one = tq.core_book(*levels)
            return lambda: one
        return lambda: tq.core_book(*levels)

    def test_two_parents_in_the_same_nanosecond_never_share_a_level(self):
        for cls, levels in (("R", FULL), ("T", FULL)):
            a, get = tq.adapter(), self.books(cls, FULL)
            q1, p1 = sell(a, get(), "h1", "parent-1", "30", 2 * tq.S)
            q2, p2 = sell(a, get(), "h2", "parent-2", "40", 2 * tq.S)                    # same ns, another parent: 20 left at 100.00, then 99.99
            self.assertEqual((q1, p1), (Decimal("30"), Decimal("100.00")), cls)
            self.assertEqual(q2, Decimal("40"), cls)
            self.assertEqual(p2, (Decimal("20") * Decimal("100.00") + Decimal("20") * Decimal("99.99")) / 40, cls)
            q3, p3 = sell(a, get(), "h3", "parent-3", "100", 2 * tq.S + 1)
            self.assertEqual((q3, p3), (Decimal("100"), (Decimal("80") * Decimal("99.99") + Decimal("20") * Decimal("99.80")) / 100), cls)   # 180 taken of 250, each unit once

    def test_total_taken_never_exceeds_the_displayed_depth_inside_the_limit(self):
        for cls, levels, shown in (("R", FULL, Decimal("250")), ("T", FULL, Decimal("250")), ("T1", BBO, Decimal("50"))):
            a, get = tq.adapter(), self.books(cls, levels)
            total = Decimal("0")
            for k in range(8):
                q, _ = sell(a, get(), f"o{k}", f"p{k}", "40", 2 * tq.S + k)
                total += q
            self.assertEqual(total, shown, cls)                                          # 8 x 40 asked; exactly the displayed size inside 99.50 is ever filled

    def test_the_real_book_and_every_copy_are_never_mutated(self):
        a = tq.adapter()
        real = tq.core_book(*FULL)
        before = dict(real.bids)
        sell(a, real, "x1", "p1", "60", 2 * tq.S)
        copy = tq.core_book(*FULL)
        sell(a, copy, "x2", "p2", "60", 2 * tq.S)
        self.assertEqual((dict(real.bids), dict(copy.bids)), (before, before))          # the shadow lives in the adapter, never in a book


if __name__ == "__main__":
    unittest.main()
