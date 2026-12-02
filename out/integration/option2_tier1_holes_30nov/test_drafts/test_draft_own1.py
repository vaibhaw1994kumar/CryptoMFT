"""Draft (option2-tier1-holes session, 2 Dec; NOT in tests/): OWN-1 prerequisite. The adapter refreshes its withheld takes only when it is read (a taker walk or available()), never on a book
event (session path: the feeder is driver_fed, so on_book_update returns at once). So what a take becomes depends on WHEN the next walk happens, not only on the event stream. Shown on the A2 test
harness (fake books: bids 100.00 x 50, 99.99 x 100; we sold 30 at 100.00).

These tests pin TODAY's behaviour (they pass now). If the refresh is made event-driven (OWN1_PROPOSAL.md, T0, a separate switch), the "no read" values change from 20 to 50. OWN-1 itself (a copy-based read) changes neither. Run from crypto_MFT_arb_platform/:
    python3.12 -I -B -m pytest -p no:cacheprovider ../out/integration/option2_tier1_holes_30nov/test_drafts/test_draft_own1.py -q
"""
import sys
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4] / "crypto_MFT_arb_platform"
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import test_impact_model as _tim  # noqa: E402  (module import: binding the class here would make pytest collect it too)


class LazyRefreshDependsOnReadTiming(unittest.TestCase):
    _A2 = vars(_tim)["OwnTakeProvablyGone"]                          # not a module-level name, so pytest does not collect the A2 class again
    setUp = _A2.setUp  # noqa
    build, delta, sell30, snapshot = _A2.build, _A2.delta, _A2.sell30, _A2.snapshot
    start, left = _A2.start, _A2.left

    def test_provably_gone_misses_an_emptying_that_no_walk_saw(self):
        # Read in between (the A2 test's path): the emptying is seen and the take released -> 50.
        a, book = self.start()
        self.delta(book, 2, bids=[("100.00", "0")])
        self.left(a, book)
        self.delta(book, 3, bids=[("100.00", "50")])
        self.assertEqual(self.left(a, book), Decimal("50"))
        # Same events, no read in between (a replay with no walk between the two events): the take is kept -> 20.
        a, book = self.start()
        self.delta(book, 2, bids=[("100.00", "0")])
        self.delta(book, 3, bids=[("100.00", "50")])
        self.assertEqual(self.left(a, book), Decimal("20"))

    def test_reflected_rule_also_depends_on_read_timing(self):
        # Today's rule (v1_18): 50 -> 20 -> 50. With a read at 20 the drop is taken as reflecting our 30 (take gone) -> 50 after.
        a, book = self.start(rule="reflected")
        self.delta(book, 2, bids=[("100.00", "20")])
        self.left(a, book)
        self.delta(book, 3, bids=[("100.00", "50")])
        self.assertEqual(self.left(a, book), Decimal("50"))
        # No read at 20: the adapter sees 50 -> 50, no decrease, and keeps the take -> 20.
        a, book = self.start(rule="reflected")
        self.delta(book, 2, bids=[("100.00", "20")])
        self.delta(book, 3, bids=[("100.00", "50")])
        self.assertEqual(self.left(a, book), Decimal("20"))


if __name__ == "__main__":
    unittest.main()
