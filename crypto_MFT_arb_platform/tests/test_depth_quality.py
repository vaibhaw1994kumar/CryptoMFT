"""Owner 14 Nov (integration session): the depth-quality tracker in the core VenueState (gap depth and flicker per side), OFF by default.
SYNTHETIC books and prints, tests only: nothing here is a profit figure. The flicker split is cross-checked against the depletion ledger (MakerExecutor, depletion_ledger=True) on the same sequence."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from qv2_support import delta, make_book, make_executor, place, sell_print

from crypto_stat_arb.simulation.order_book import OrderBook
from crypto_stat_arb.simulation.venue_state import VenueState, VenueStateConfig


def state(**kw):
    return VenueState("bybit", VenueStateConfig(depth_quality=True, **kw))


def book(bids, asks, ts=0.0):
    b = OrderBook("bybit", "SOLUSDT")
    b.apply_snapshot([list(x) for x in bids], [list(x) for x in asks], ts)
    return b


LADDER = [(101.00, 5.0), (101.01, 3.0), (101.02, 2.0), (103.00, 50.0)]       # a 196 bps hole after 10 base
DENSE = [(101.0 + 0.01 * i, 1.0) for i in range(30)]


class Off(unittest.TestCase):
    def test_off_by_default_nothing_is_tracked_and_nothing_is_returned(self):
        st = VenueState("bybit")
        b = book([(100.0, 5.0)], LADDER)
        st.on_book(b, 1.0)
        st.on_trade(1.0, 101.0, 1.0, 1)
        self.assertFalse(st._dq_on)
        self.assertFalse(hasattr(st, "_dq_prev"))
        self.assertIsNone(st.depth_quality(b, 1.0))
        self.assertIsNone(st.flicker("bid", 1.0))
        self.assertEqual(st.gap_depth(b, "ask", 1.0)["status"], "NOT_EVALUABLE")

    def test_new_backtest_shares_the_one_class(self):
        import new_backtest.venue_state as nb
        self.assertIs(nb.VenueState, VenueState)


class GapDepth(unittest.TestCase):
    def test_the_size_before_the_first_hole_and_where_it_starts(self):
        g = state().gap_depth(book([(100.0, 5.0)], LADDER), "ask", 1.0)
        self.assertEqual(g["status"], "GAP")
        self.assertAlmostEqual(g["depth"], 10.0)
        self.assertAlmostEqual(g["distance_bps"], 0.02 / 101.0 * 1e4, places=6)

    def test_a_dense_ladder_has_no_gap_and_the_book_edge_is_not_a_cliff(self):
        g = state().gap_depth(book([(100.0, 5.0)], DENSE), "ask", 1.0)
        self.assertEqual(g["status"], "NO_GAP_WITHIN_CAPTURE")
        self.assertIsNone(g["depth"])
        self.assertAlmostEqual(g["captured_depth"], 30.0)

    def test_one_level_is_not_evaluable(self):
        g = state().gap_depth(book([(100.0, 5.0)], [(101.0, 5.0)]), "ask", 1.0)
        self.assertEqual((g["status"], g["depth"]), ("NOT_EVALUABLE", None))

    def test_the_threshold_is_in_bps_so_the_venue_tick_does_not_matter(self):
        coarse = [(101.00, 5.0), (101.10, 5.0), (101.20, 5.0)]               # 10 bps steps on a 0.1 tick
        fine = [(101.000, 5.0), (101.001, 5.0), (101.002, 5.0), (101.003, 5.0)]
        self.assertEqual(state().gap_depth(book([(100.0, 1.0)], coarse), "ask", 1.0)["status"], "GAP")             # 10 bps > 3 bps
        self.assertEqual(state().gap_depth(book([(100.0, 1.0)], fine), "ask", 1.0)["status"], "NO_GAP_WITHIN_CAPTURE")
        self.assertEqual(state(dq_gap_stretch_bps=11.0).gap_depth(book([(100.0, 1.0)], coarse), "ask", 1.0)["status"], "NO_GAP_WITHIN_CAPTURE")

    def test_thin_ticks_make_a_gap_only_with_the_venue_tick_and_a_run_of_m(self):
        asks = [(101.00, 5.0), (101.01, 0.01), (101.02, 0.01), (101.05, 5.0)]                              # 2 thin levels + 2 absent ticks = a run of 4
        st = state(dq_gap_level_size=0.5)                                                                    # warm-up rule: absolute, no medians yet
        self.assertEqual(st.gap_depth(book([(100.0, 1.0)], asks), "ask", 1.0)["status"], "NO_GAP_WITHIN_CAPTURE")      # no tick known: the thin-run rule cannot run; no 3 bps jump between displayed levels
        st.set_tick(0.01)
        g = st.gap_depth(book([(100.0, 1.0)], asks), "ask", 1.0)
        self.assertEqual(g["status"], "GAP")
        self.assertAlmostEqual(g["depth"], 5.0)                                                              # the size before the stretch starts (the thin levels are inside it)
        st2 = state(dq_gap_level_size=0.5, dq_gap_min_ticks=5)
        st2.set_tick(0.01)
        self.assertEqual(st2.gap_depth(book([(100.0, 1.0)], asks), "ask", 1.0)["status"], "NO_GAP_WITHIN_CAPTURE")      # a run of 4 is below m = 5

    def test_bid_side_walks_downward(self):
        bids = [(100.00, 4.0), (99.99, 4.0), (98.00, 40.0)]
        g = state().gap_depth(book(bids, [(101.0, 1.0), (101.01, 1.0)]), "bid", 1.0)
        self.assertEqual((g["status"], g["depth"]), ("GAP", 8.0))

    def test_a_gap_that_coincides_with_a_sequence_gap_is_a_feed_fault_not_a_cliff(self):
        st, b = state(), book([(100.0, 5.0)], LADDER)
        st.note_feed_gap(10.0)
        near = st.gap_depth(b, "ask", 11.0)
        self.assertEqual((near["status"], near["depth"]), ("FEED_FAULT", None))
        far = st.gap_depth(b, "ask", 13.0)                                    # past dq_feed_fault_window_s (2 s)
        self.assertEqual(far["status"], "GAP")

    def test_a_recovering_book_is_a_feed_fault(self):
        st, b = state(), book([(100.0, 5.0)], LADDER)
        b.state = "recovering"
        self.assertEqual(st.gap_depth(b, "ask", 1.0)["status"], "FEED_FAULT")

    def test_note_feed_gap_is_a_no_op_when_off(self):
        st = VenueState("bybit")
        st.note_feed_gap(1.0)
        self.assertFalse(hasattr(st, "_dq_last_feed_gap_ts"))


def _feed_flicker(st, b, steps):
    """steps: ("book", side, price, size, ts) or ("print", price, volume, ts) (a sell aggressor, hits bids)."""
    for s in steps:
        if s[0] == "book":
            _, side, price, size, ts = s
            b.apply_delta(side, price, size, "modify", ts)
            st.on_book(b, ts)
        else:
            _, price, vol, ts = s
            st.on_trade(ts, price, vol, -1)


class Flicker(unittest.TestCase):
    def setUp(self):
        self.st = state(dq_flicker_window_s=10.0)
        self.b = book([(100.0, 10.0), (99.0, 100.0)], [(101.0, 10.0), (102.0, 100.0)])
        self.st.on_book(self.b, 0.0)

    def test_none_before_one_window_of_data(self):
        _feed_flicker(self.st, self.b, [("book", "bid", 100.0, 4.0, 1.0)])
        self.assertIsNone(self.st.flicker("bid", 5.0))

    def test_a_decrease_no_print_explains_is_flicker_over_the_traded_floor(self):
        _feed_flicker(self.st, self.b, [("book", "bid", 100.0, 4.0, 1.0), ("print", 99.0, 2.0, 3.0)])        # 6 vanished, 2 printed elsewhere
        self.assertAlmostEqual(self.st.flicker("bid", 10.5), 6.0 / 2.0)
        self.assertEqual(self.st.flicker("ask", 10.5), 0.0)                                                   # nothing happened on the ask side

    def test_a_print_that_explains_the_decrease_leaves_zero_flicker(self):
        _feed_flicker(self.st, self.b, [("print", 100.0, 6.0, 1.000), ("book", "bid", 100.0, 4.0, 1.010)])    # trade-first
        _feed_flicker(self.st, self.b, [("book", "bid", 100.0, 1.0, 2.000), ("print", 100.0, 3.0, 2.010)])    # book-first
        self.assertAlmostEqual(self.st.flicker("bid", 10.5), 0.0)

    def test_a_print_outside_the_match_window_does_not_explain(self):
        _feed_flicker(self.st, self.b, [("book", "bid", 100.0, 4.0, 1.0), ("print", 100.0, 6.0, 1.5)])
        self.assertAlmostEqual(self.st.flicker("bid", 10.5), 6.0 / 6.0)

    def test_the_traded_volume_floor_keeps_a_pure_pull_defined(self):
        _feed_flicker(self.st, self.b, [("book", "bid", 100.0, 4.0, 1.0)])                                    # 6 pulled, nothing printed
        self.assertAlmostEqual(self.st.flicker("bid", 10.5), 6.0 / 1.0)                                       # floor = dq_flicker_min_volume 1.0

    def test_a_print_hitting_the_ask_side_key_does_not_explain_a_bid_decrease(self):
        st = state(dq_flicker_window_s=10.0)
        b = book([(100.0, 10.0), (99.0, 100.0)], [(101.0, 10.0), (102.0, 100.0)])
        st.on_book(b, 0.0)
        b.apply_delta("bid", 100.0, 4.0, "modify", 1.0)
        st.on_book(b, 1.0)
        st.on_trade(1.01, 100.0, 6.0, +1)                       # a BUY aggressor cannot deplete a bid
        self.assertAlmostEqual(st.flicker("bid", 10.5), 6.0 / 1.0)

    def test_only_the_top_n_levels_count(self):
        st = state(dq_top_levels=2, dq_flicker_window_s=10.0)
        b = book([(100.0, 10.0), (99.0, 10.0), (98.0, 100.0)], [(101.0, 10.0), (102.0, 10.0)])
        st.on_book(b, 0.0)
        b.apply_delta("bid", 98.0, 1.0, "modify", 1.0)          # the third level: outside the window
        st.on_book(b, 1.0)
        self.assertAlmostEqual(st.flicker("bid", 10.5), 0.0)

    def test_a_level_that_leaves_the_window_because_the_touch_moved_is_not_a_decrease(self):
        st = state(dq_top_levels=2, dq_flicker_window_s=10.0)
        b = book([(100.0, 10.0), (99.0, 10.0), (98.0, 10.0)], [(101.0, 10.0), (102.0, 10.0)])
        st.on_book(b, 0.0)
        b.apply_delta("bid", 100.0, 10.0, "modify", 1.0)
        b.apply_delta("bid", 100.5, 10.0, "modify", 1.0)        # a new better bid pushes 99 out of the top 2
        st.on_book(b, 1.0)
        self.assertAlmostEqual(st.flicker("bid", 10.5), 0.0)


class AgreesWithTheDepletionLedger(unittest.TestCase):
    """The tracker's explained volumes equal the ledger's on the same sequence at a resting level (the fill engine is not shared or changed: this is a cross-check)."""
    BASE = dict(cancel_model="proportional", fill_evidence="off", dedupe_trade_depth=True, share_trade_volume=True, exchange_time_eligibility=True,
                dedupe_window_s=0.05, dedupe_time_basis="exchange", depletion_ledger=True)

    def run_both(self, steps):
        ex = make_executor(**self.BASE)
        eb = make_book(bids=[(100.0, 10.0), (99.0, 100.0)])
        place(ex, eb, price=100.0, size=10.0)
        tb = book([(100.0, 10.0), (99.0, 100.0)], [(101.0, 50.0), (102.0, 100.0)])
        st = state(dq_match_window_s=0.05)
        st.on_book(tb, 0.0)
        for s in steps:
            if s[0] == "book":
                _, size, ts = s
                delta(ex, eb, "bid", 100.0, size, ts)
                tb.apply_delta("bid", 100.0, size, "modify", ts)
                st.on_book(tb, ts)
            else:
                _, vol, ts = s
                sell_print(ex, eb, 100.0, vol, ts)
                st.on_trade(ts, 100.0, vol, -1)
        return ex.ledger_stats, st.dq_stats

    def check(self, steps):
        led, dq = self.run_both(steps)
        for k in ("print_volume_netted", "decrease_volume_netted"):
            self.assertAlmostEqual(dq.get(k, 0.0), led.get(k, 0.0), places=9, msg=(k, led, dq))
        return led, dq

    def test_book_first(self):
        led, dq = self.check([("book", 6.0, 2.000), ("print", 4.0, 2.010)])
        self.assertAlmostEqual(dq["print_volume_netted"], 4.0)

    def test_trade_first(self):
        led, dq = self.check([("print", 4.0, 2.000), ("book", 6.0, 2.010)])
        self.assertAlmostEqual(dq["decrease_volume_netted"], 4.0)

    def test_print_larger_than_the_decrease(self):
        led, dq = self.check([("book", 0.0, 2.000), ("print", 12.0, 2.010)])
        self.assertAlmostEqual(dq["print_volume_netted"], 10.0)

    def test_outside_the_window_nothing_nets(self):
        led, dq = self.check([("book", 6.0, 2.000), ("print", 4.0, 2.200)])
        self.assertEqual((led.get("print_volume_netted", 0.0), dq.get("print_volume_netted", 0.0)), (0.0, 0.0))

    def test_two_decreases_one_print(self):
        self.check([("book", 8.0, 2.000), ("book", 5.0, 2.010), ("print", 4.0, 2.020)])


def ladder(side, n=10, size=10.0, thin=(), top=100.0, tick=0.01, skip=()):
    """n levels from the touch outward; `thin` = distances (in ticks) whose size is 1; `skip` = distances with no level at all."""
    sgn = -1 if side == "bid" else 1
    return [(round(top + sgn * k * tick, 6), 1.0 if k in thin else size) for k in range(n) if k not in skip]


class StepBGaps(unittest.TestCase):
    """Step B: a tick is thin when its level is absent or below g x the rolling median level size at that distance; a gap is m or more consecutive thin ticks or a jump between displayed levels."""

    def trained(self, **kw):
        st = state(dq_median_min_samples=5, dq_median_eta=0.02, dq_gap_scan_levels=50, **kw)
        st.set_tick(0.01)
        warm = book(ladder("bid", 20), ladder("ask", 20, top=100.01))
        for _ in range(40):
            st._dq_update_medians(warm)
        return st

    def test_the_median_tracker_settles_near_the_typical_size_at_each_distance(self):
        st = self.trained()
        for key, (m, n) in st._dq_med.items():
            self.assertGreaterEqual(n, 5)
            self.assertAlmostEqual(m, 10.0, delta=1.0, msg=key)

    def test_three_thin_ticks_in_a_row_are_a_gap_and_two_are_not(self):
        st = self.trained()
        three = book(ladder("bid", 20), ladder("ask", 20, top=100.01, thin=(4, 5, 6)))
        g = st.gap_depth(three, "ask", 1.0)
        self.assertEqual(g["status"], "GAP")
        self.assertAlmostEqual(g["depth"], 40.0)                                      # the four solid levels before the thin run
        self.assertAlmostEqual(g["distance_bps"], 0.03 / 100.01 * 1e4, places=5)
        two = book(ladder("bid", 20), ladder("ask", 20, top=100.01, thin=(4, 5)))
        self.assertEqual(st.gap_depth(two, "ask", 1.0)["status"], "NO_GAP_WITHIN_CAPTURE")

    def test_absent_ticks_count_as_thin_and_a_size_at_the_threshold_is_not_thin(self):
        st = self.trained()
        gone = book(ladder("bid", 20), ladder("ask", 20, top=100.01, skip=(4, 5, 6)))
        self.assertEqual(st.gap_depth(gone, "ask", 1.0)["status"], "GAP")
        edge = book(ladder("bid", 20), [(p, 2.6 if k in (4, 5, 6) else 10.0) for k, (p, _) in enumerate(ladder("ask", 20, top=100.01))])       # 2.6 > 0.25 x ~10
        self.assertEqual(st.gap_depth(edge, "ask", 1.0)["status"], "NO_GAP_WITHIN_CAPTURE")

    def test_count_within_n_bps_and_the_asymmetry(self):
        st = self.trained()
        b = book(ladder("bid", 20, thin=(3, 4, 5, 10, 11, 12)), ladder("ask", 20, top=100.01, thin=(8, 9, 10)))
        dq = st.depth_quality(b, 1.0)
        self.assertEqual((dq["gap"]["bid"]["count_within_bps"], dq["gap"]["ask"]["count_within_bps"]), (2, 1))
        self.assertAlmostEqual(dq["gap_asymmetry"], (2 - 1) / 3)
        none = book(ladder("bid", 20), ladder("ask", 20, top=100.01))
        self.assertIsNone(st.depth_quality(none, 1.0)["gap_asymmetry"])
        small = self.trained(dq_gap_within_bps=2.5)
        self.assertEqual(small.depth_quality(b, 1.0)["gap"]["bid"]["count_within_bps"], 1)       # the first bid gap starts 2 bps out, the second 9 bps out

    def test_persistence_classes_by_age_and_closed_lifetimes_are_counted(self):
        st = self.trained()
        gap = book(ladder("bid", 20), ladder("ask", 20, top=100.01, thin=(4, 5, 6)))
        for i in range(0, 25):
            st.on_book(gap, i * 0.5)
        self.assertEqual(st.gap_depth(gap, "ask", 0.3)["persistence"], "<1s")
        self.assertEqual(st.gap_depth(gap, "ask", 5.0)["persistence"], "1-10s")
        self.assertEqual(st.gap_depth(gap, "ask", 12.0)["persistence"], "10-60s")
        self.assertEqual(st.gap_depth(gap, "ask", 200.0)["persistence"], ">60s")
        healed = book(ladder("bid", 20), ladder("ask", 20, top=100.01))
        st.on_book(healed, 13.0)
        self.assertGreaterEqual(st.dq_stats.get("gap_closed_10-60s", 0.0), 1.0)


class GapMinBps(unittest.TestCase):
    def test_a_run_of_ticks_is_a_price_distance_when_dq_gap_min_bps_is_set(self):
        asks = [(101.000, 5.0), (101.003, 5.0), (101.010, 5.0)]                    # a 3-tick hole then a 7-tick hole on a 0.001 grid (0.3 and 0.7 bps)
        tiny = state(dq_gap_level_size=0.0)
        tiny.set_tick(0.001)
        self.assertEqual(tiny.gap_depth(book([(100.0, 1.0)], asks), "ask", 1.0)["status"], "GAP")             # m = 3 ticks: a "gap" 0.2 bps wide (the defect)
        scaled = state(dq_gap_min_bps=3.0)
        scaled.set_tick(0.001)
        self.assertEqual(scaled.gap_depth(book([(100.0, 1.0)], asks), "ask", 1.0)["status"], "NO_GAP_WITHIN_CAPTURE")   # 3 bps = 31 ticks here
        wide = [(101.000, 5.0), (101.050, 5.0)]
        self.assertEqual(scaled.gap_depth(book([(100.0, 1.0)], wide), "ask", 1.0)["status"], "GAP")           # 5 bps
        off = state()
        off.set_tick(0.01)
        self.assertEqual(off._dq_scan(book([(100.0, 1.0)], wide), "ask") is not None, True)


class StepBSurvival(unittest.TestCase):
    def test_any_decrease_counts_and_growth_does_not(self):
        st = state(dq_survival_min_samples=3, dq_survival_levels=3)
        b = book([(100.0, 10.0), (99.99, 10.0), (99.98, 10.0)], [(100.01, 10.0), (100.02, 10.0)])
        st.on_book(b, 0.0)
        b.apply_delta("bid", 100.0, 5.0, "modify", 0.1)                                # the touch halves: a cancel or a print, it does not matter
        st.on_book(b, 0.1)
        s = st.survival("bid", 0.2)
        self.assertEqual(s["n"], 3)
        self.assertAlmostEqual(s["mean"], (0.5 + 1 + 1) / 3)
        self.assertAlmostEqual(s["median"], 1.0)
        self.assertAlmostEqual(s["p10"], 0.5)
        b.apply_delta("bid", 99.99, 0.0, "modify", 0.2)                                # a level leaves: size at the next update is 0
        b.apply_delta("bid", 99.98, 40.0, "modify", 0.2)                               # growth is not a decrease
        st.on_book(b, 0.2)
        s = st.survival("bid", 0.3)
        self.assertAlmostEqual(s["p10"], 0.0)

    def test_none_before_enough_samples_and_the_window_rolls(self):
        st = state(dq_survival_min_samples=3, dq_survival_levels=1, dq_survival_window_s=1.0)
        b = book([(100.0, 10.0)], [(100.01, 10.0), (100.02, 10.0)])
        for t in (0.0, 0.1, 0.2):
            st.on_book(b, t)
        self.assertIsNone(st.survival("bid", 0.25))                                    # only 2 samples
        st.on_book(b, 0.3)
        self.assertIsNotNone(st.survival("bid", 0.35))
        self.assertIsNone(st.survival("bid", 5.0))                                     # all older than the 1 s window


class StepBSpike(unittest.TestCase):
    def test_a_value_far_outside_its_own_baseline_is_a_spike_and_a_feed_fault_is_not(self):
        st = state(dq_baseline_tau_s=100.0, dq_baseline_every_s=0.0)
        vals = {"c2t": 5.0, "surv": 0.9}
        st.flicker = lambda side, now: vals["c2t"]
        st.survival = lambda side, now: {"median": vals["surv"]}
        b = book([(100.0, 10.0), (99.99, 10.0)], [(100.01, 10.0), (100.02, 10.0)])
        for i in range(120):
            vals["c2t"], vals["surv"] = 5.0 + 0.1 * (i % 5), 0.9 + 0.005 * (i % 3)
            st._dq_baselines(float(i))
        self.assertEqual(st.spike(b, "bid", 120.0)["status"], "NORMAL")
        vals["c2t"] = 5000.0
        st._dq_baselines(120.0)
        self.assertEqual(st.spike(b, "bid", 120.0)["status"], "SPIKE")
        st.note_feed_gap(119.5)
        self.assertEqual(st.spike(b, "bid", 120.0)["status"], "FEED_FAULT")
        self.assertEqual(st.spike(b, "bid", 125.0)["status"], "SPIKE")                 # past the 2 s fault window
        vals["c2t"], vals["surv"] = 5.0, 0.2
        st._dq_baselines(130.0)
        self.assertLessEqual(st.spike(b, "bid", 130.0)["survival_z"], -4.0)

    def test_warmup_before_the_baseline_has_60_samples(self):
        st = state(dq_baseline_every_s=0.0)
        st.flicker = lambda side, now: 3.0
        st.survival = lambda side, now: {"median": 1.0}
        b = book([(100.0, 10.0), (99.99, 10.0)], [(100.01, 10.0), (100.02, 10.0)])
        for i in range(10):
            st._dq_baselines(float(i))
        self.assertEqual(st.spike(b, "ask", 10.0)["status"], "WARMUP")

    def test_depth_quality_carries_every_step_b_field_and_cancel_to_trade_is_the_flicker_number(self):
        st = state()
        b = book([(100.0, 10.0), (99.99, 10.0)], [(100.01, 10.0), (100.02, 10.0)])
        st.on_book(b, 0.0)
        dq = st.depth_quality(b, 100.0, "bid")
        for key in ("approx", "gap", "gap_asymmetry", "flicker", "cancel_to_trade", "survival", "spike"):
            self.assertIn(key, dq)
        self.assertEqual(dq["flicker"], dq["cancel_to_trade"])
        for key in ("depth", "distance_bps", "count_within_bps", "persistence", "status"):
            self.assertIn(key, dq["gap"]["bid"])


class TacticGap(unittest.TestCase):
    """choose_tactic with gap_aware: a market-style answer is capped when the size before the gap is smaller than the order; flicker discounts the executable depth; OFF by default, and an unknown field changes nothing."""

    @staticmethod
    def st(**kw):
        from crypto_stat_arb.ems.tactics import MarketState
        base = dict(book_age_s=0.1, spread_bps=2.0, volatility_bucket="normal", inventory_age_s=0.0, inventory_pressure=0.2, time_to_limit_s=1.0, breaker_flatten=False, order_qty=10.0)
        base.update(kw)
        return MarketState(**base)

    @staticmethod
    def pick(state, **cfg):
        from crypto_stat_arb.ems.tactics import TacticChoiceConfig, choose_tactic
        c = choose_tactic(state, TacticChoiceConfig(**cfg), allow_market_banded=True)
        return c.tactic, c.reason

    GAP = dict(depth_to_first_gap=4.0, gap_status="GAP", gap_distance_bps=2.0)

    def test_off_by_default_the_gap_fields_are_not_read(self):
        self.assertEqual(self.pick(self.st(**self.GAP)), ("MARKET_BANDED", "TIME_TO_LIMIT_FLATTEN"))
        with_fields = self.st(inventory_pressure=0.7, time_to_limit_s=None, executable_depth_within_cap=10.0, flicker=0.9, **self.GAP)
        without = self.st(inventory_pressure=0.7, time_to_limit_s=None, executable_depth_within_cap=10.0)
        self.assertEqual(self.pick(with_fields, liquidity_aware=True), self.pick(without, liquidity_aware=True))

    def test_a_gap_smaller_than_the_order_caps_the_emergency_market_order(self):
        self.assertEqual(self.pick(self.st(**self.GAP), gap_aware=True), ("IOC_CAPPED", "GAP_NO_MARKET_HEDGE"))

    def test_a_gap_that_holds_the_whole_order_changes_nothing(self):
        self.assertEqual(self.pick(self.st(depth_to_first_gap=10.0, gap_status="GAP"), gap_aware=True), ("MARKET_BANDED", "TIME_TO_LIMIT_FLATTEN"))

    def test_unknown_statuses_never_block(self):
        for status, depth in (("FEED_FAULT", None), ("NO_GAP_WITHIN_CAPTURE", None), ("NOT_EVALUABLE", None), (None, None), ("FEED_FAULT", 1.0)):
            self.assertEqual(self.pick(self.st(gap_status=status, depth_to_first_gap=depth), gap_aware=True), ("MARKET_BANDED", "TIME_TO_LIMIT_FLATTEN"), (status, depth))
        self.assertEqual(self.pick(self.st(gap_status="GAP", depth_to_first_gap=4.0, order_qty=None), gap_aware=True), ("MARKET_BANDED", "TIME_TO_LIMIT_FLATTEN"))

    def test_the_breaker_flatten_is_exempt_unless_the_owner_says_otherwise(self):
        brk = self.st(breaker_flatten=True, **self.GAP)
        self.assertEqual(self.pick(brk, gap_aware=True), ("MARKET_BANDED", "BREAKER_FLATTEN"))
        self.assertEqual(self.pick(brk, gap_aware=True, gap_exempt_breaker=False), ("IOC_CAPPED", "GAP_NO_MARKET_HEDGE"))

    def test_the_gap_rule_never_makes_a_market_order_where_there_was_none(self):
        self.assertEqual(self.pick(self.st(time_to_limit_s=None, inventory_pressure=0.0, **self.GAP), gap_aware=True), ("PASSIVE", "DEFAULT_PASSIVE"))

    def test_flicker_discounts_the_executable_depth(self):
        base = dict(inventory_pressure=0.7, time_to_limit_s=None, order_qty=10.0, executable_depth_within_cap=12.0)
        from crypto_stat_arb.ems.tactics import TacticChoiceConfig, choose_tactic
        cfg = TacticChoiceConfig(liquidity_aware=True, gap_aware=True, flicker_weight=1.0)
        self.assertEqual(choose_tactic(self.st(**base), cfg).reason, "LQ_DEPTH_COVERS")
        c = choose_tactic(self.st(flicker=0.5, **base), cfg)                           # 12 x (1 - 0.5) = 6 of 10
        self.assertEqual((c.tactic, c.reason), ("IOC_CAPPED", "LQ_DEPTH_LIMITED"))
        self.assertAlmostEqual(c.covered_qty, 6.0)
        self.assertAlmostEqual(c.residual_qty, 4.0)
        full = choose_tactic(self.st(flicker=5.0, **base), cfg)                        # the discount never goes below nothing
        self.assertEqual((full.tactic, full.reason, full.covered_qty), ("PASSIVE", "LQ_DEPTH_LIMITED", 0.0))

    def test_the_covered_quantity_never_exceeds_the_size_before_the_gap(self):
        from crypto_stat_arb.ems.tactics import TacticChoiceConfig, choose_tactic
        c = choose_tactic(self.st(inventory_pressure=0.7, time_to_limit_s=None, executable_depth_within_cap=50.0, **self.GAP), TacticChoiceConfig(liquidity_aware=True, gap_aware=True))
        self.assertEqual((c.tactic, c.reason), ("IOC_CAPPED", "LQ_DEPTH_LIMITED"))
        self.assertAlmostEqual(c.covered_qty, 4.0)

    def test_with_gap_aware_on_and_every_new_field_none_the_answer_is_the_old_answer(self):
        import itertools
        from crypto_stat_arb.ems.tactics import TacticChoiceConfig, choose_tactic
        for age, spread, pressure, ttl, brk, qty, depth in itertools.product((0.1, 0.6), (2.0, 20.0, 40.0), (0.0, 0.3, 0.7, 1.2), (None, 5.0), (False, True), (None, 10.0), (None, 4.0, 12.0)):
            s = self.st(book_age_s=age, spread_bps=spread, inventory_pressure=pressure, time_to_limit_s=ttl, breaker_flatten=brk, order_qty=qty, executable_depth_within_cap=depth)
            for mm in (True, False):
                self.assertEqual(choose_tactic(s, TacticChoiceConfig(liquidity_aware=True, gap_aware=True), allow_market_banded=mm),
                                 choose_tactic(s, TacticChoiceConfig(liquidity_aware=True), allow_market_banded=mm), (s, mm))

    def test_gap_aware_never_adds_a_market_banded_outside_the_emergency_reasons(self):
        import itertools
        from crypto_stat_arb.ems.tactics import MARKET_BANDED_REASONS, TacticChoiceConfig, choose_tactic
        for pressure, ttl, brk, status, depth, flick in itertools.product((0.0, 0.7, 1.2), (None, 5.0), (False, True), ("GAP", "FEED_FAULT", None), (None, 2.0, 50.0), (None, 0.0, 0.9)):
            s = self.st(inventory_pressure=pressure, time_to_limit_s=ttl, breaker_flatten=brk, gap_status=status, depth_to_first_gap=depth, flicker=flick, executable_depth_within_cap=20.0)
            c = choose_tactic(s, TacticChoiceConfig(liquidity_aware=True, gap_aware=True), allow_market_banded=True)
            if c.tactic == "MARKET_BANDED":
                self.assertIn(c.reason, MARKET_BANDED_REASONS, s)

    def test_bad_values_are_refused(self):
        from crypto_stat_arb.ems.tactics import TacticChoiceConfig, choose_tactic
        for kw in (dict(flicker=-0.1), dict(depth_to_first_gap=float("nan")), dict(gap_status="CLIFF"), dict(gap_distance_bps=True)):
            with self.assertRaises(ValueError, msg=kw):
                choose_tactic(self.st(**kw))
        with self.assertRaises(ValueError):
            choose_tactic(self.st(), TacticChoiceConfig(gap_aware="yes"))
        with self.assertRaises(ValueError):
            choose_tactic(self.st(), TacticChoiceConfig(gap_aware=True, flicker_weight=-1.0))


class JournalEvidence(unittest.TestCase):
    """Routing evidence (item 3): with a provider the layer journals gap depth and flicker with every intent and child; without one the records have no such key (every existing journal is unchanged)."""

    @staticmethod
    def layer():
        from new_backtest.execution import ExecutionConfig, ExecutionLayer
        return ExecutionLayer(ExecutionConfig(), instrument="SOLUSDT")

    @staticmethod
    def open(xl, side="buy"):
        from new_backtest.execution import Role
        return xl.open_intent(role=Role.PRIMARY, side=side, qty=2.0, venues=("BYBIT",), worst_price=100.0, now=1.0, signal_id=7, reason="maker leg")

    def test_no_provider_no_key(self):
        xl = self.layer()
        it = self.open(xl)
        xl.child_sent(it, 11, 11, "PASSIVE", 1.0)
        self.assertTrue(all("depth_quality" not in j for j in xl.journal))

    def test_a_provider_adds_the_evidence_for_the_side_the_order_consumes(self):
        xl, calls = self.layer(), []

        def provider(venue, side, now, qty=None):
            calls.append((venue, side, now, qty))
            return {"depth_quality": {"gap": {side: {"status": "GAP", "depth": 4.0}}, "flicker": {side: 0.2}}, "impact": {"peak_bps": 0.7}}
        xl.set_evidence_provider(provider)
        it = self.open(xl, "buy")
        xl.child_sent(it, 11, 11, "PASSIVE", 1.5)
        rows = {j["event"]: j for j in xl.journal if j["event"] in ("intent", "child")}
        self.assertEqual(rows["intent"]["depth_quality"]["BYBIT"]["gap"]["ask"]["depth"], 4.0)          # a buy consumes the asks
        self.assertEqual(rows["child"]["depth_quality"]["BYBIT"]["flicker"]["ask"], 0.2)
        self.assertEqual(rows["intent"]["impact"], {"BYBIT": {"peak_bps": 0.7}})                         # every evidence name the provider returns gets its own key
        self.assertEqual(calls, [("BYBIT", "ask", 1.0, 2.0), ("BYBIT", "ask", 1.5, 2.0)])               # the order's quantity is passed
        sell = self.open(xl, "sell")
        self.assertEqual(calls[-1][1], "bid")
        self.assertIsNotNone(sell)

    def test_a_provider_with_nothing_to_say_adds_nothing(self):
        xl = self.layer()
        xl.set_evidence_provider(lambda *a: None)
        self.open(xl)
        self.assertTrue(all("depth_quality" not in j for j in xl.journal))


from test_session_replay import SLICES, stream            # noqa: E402  (the synthetic replay stream the other session tests use)


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class ReplayEvidence(unittest.TestCase):
    """With VenueStateConfig.depth_quality the replay journals the evidence and the run itself is unchanged (observation only)."""

    def run_replay(self, on):
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay
        profile = load_profile("perp_perp_maker_taker_v1_9")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_dq")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        cfg.venue_state.depth_quality = on
        replay = SessionReplay(cfg, profile, stream=stream())
        result = replay.run()
        return replay, result

    def test_the_run_is_identical_and_the_journal_carries_the_evidence_only_when_on(self):
        off_r, off = self.run_replay(False)
        on_r, on = self.run_replay(True)
        for key in ("fills", "orders", "signals", "positions", "cash_by_venue", "ledger_event_counts"):
            self.assertEqual(off[key], on[key], key)
        off_j, on_j = off_r.session.intent_observer.layer.journal, on_r.session.intent_observer.layer.journal
        self.assertTrue(all("depth_quality" not in j for j in off_j))
        self.assertEqual([{k: v for k, v in j.items() if k != "depth_quality"} for j in on_j], off_j)
        tagged = [j for j in on_j if "depth_quality" in j]
        self.assertTrue(tagged)
        self.assertTrue(all(j["event"] in ("intent", "child") for j in tagged))
        ev = next(iter(tagged[0]["depth_quality"].values()))
        self.assertIn("APPROXIMATE", ev["approx"])
        self.assertEqual(len(ev["gap"]), 1)                       # one side: the one the order consumes


    def test_hole_rule_scan_cache_changes_no_decision_and_counts_hits(self):
        """HOLE RULE COST (owner 5 Dec): v1_20 (depth_quality + hole_policy size_to_gap) with the scan cache off and on: the same run; the counts only when on."""
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay
        out = {}
        for on in (False, True):
            profile = load_profile("perp_perp_maker_taker_v1_20")
            cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_dq_cache")
            cfg.arb.max_position_base = 1.0
            cfg.venue_state.dq_scan_cache = on
            replay = SessionReplay(cfg, profile, stream=stream())
            out[on] = (replay, replay.run())
        (off_r, off), (on_r, on) = out[False], out[True]
        for key in ("fills", "orders", "signals", "positions", "cash_by_venue", "ledger_event_counts"):
            self.assertEqual(off[key], on[key], key)
        self.assertEqual(dict(off_r.strategy.rejects), dict(on_r.strategy.rejects))
        self.assertNotIn("dq_scan_cache_counts", off_r.config_notes)
        counts = on_r.config_notes["dq_scan_cache_counts"]
        self.assertTrue(sum(c["hits"] for c in counts.values()) > 0)

class FeedGapHook(unittest.TestCase):
    """The session tells the owner of the VenueStates when a venue's core book counts a sequence gap (once per gap), and does nothing when no hook is set."""

    def make(self):
        from crypto_stat_arb.config import load_config
        from crypto_stat_arb.session import ExecutionMode, TradingSession
        cfg, _ = load_config(Path(__file__).resolve().parents[1] / "config/perp_research.json")
        return cfg, TradingSession(cfg, execution_mode=ExecutionMode.INTERNAL_SIMULATION, strategies=[])

    @staticmethod
    def ev(cfg, venue, seq, kind):
        from crypto_stat_arb.models import MarketEvent
        return MarketEvent.from_dict({"event_type": kind, "venue": venue, "instrument_id": cfg.instrument_id, "exchange_ts_ns": seq * 1_000_000_000, "receive_ts_ns": seq * 1_000_000_000,
                                      "sequence": seq, "bids": [["100.0", "2"]], "asks": [["101.0", "2"]]})

    def test_the_hook_fires_once_per_sequence_gap_with_the_time_in_seconds(self):
        cfg, session = self.make()
        venue = cfg.venues[0]
        calls = []
        session.feed_gap_hook = lambda v, now_s: calls.append((v, now_s))
        session.on_event(self.ev(cfg, venue, 10, "BOOK_SNAPSHOT"))
        session.on_event(self.ev(cfg, venue, 11, "BOOK_DELTA"))
        self.assertEqual(calls, [])
        session.on_event(self.ev(cfg, venue, 15, "BOOK_DELTA"))                       # 12..14 never arrived
        self.assertEqual(calls, [(venue, 15.0)])
        session.on_event(self.ev(cfg, venue, 16, "BOOK_DELTA"))                       # the book is waiting for a snapshot: no second count
        self.assertEqual(len(calls), 1)

    def test_with_no_hook_nothing_is_called_or_stored(self):
        cfg, session = self.make()
        venue = cfg.venues[0]
        session.on_event(self.ev(cfg, venue, 10, "BOOK_SNAPSHOT"))
        session.on_event(self.ev(cfg, venue, 15, "BOOK_DELTA"))
        self.assertIsNone(session.feed_gap_hook)
        self.assertEqual(session._seen_gaps, {})


class Part3HolePolicy(unittest.TestCase):
    """Owner 2 Dec (option2_tier1_holes_30nov PART3_PLAN items 1-3 and 5; owner decisions: H02 persistence 1 s ASSUMED, a gap seen in a feed fault is never a hole, a truncated snapshot never
    blocks: beyond the last captured level the status is NO_GAP_WITHIN_CAPTURE, never a hole). arb.hole_policy off | size_to_gap, OFF in v1_18. SYNTHETIC books, tests only."""
    NOW = 100.0

    # item 1: the gap record
    def test_item1_the_gap_record_carries_width_side_ticks_notional_and_data_quality(self):
        st = state()
        st.set_tick(0.01)
        g = st.gap_depth(book([(100.0, 5.0)], LADDER), "ask", 1.0)                   # 101.00, 101.01, 101.02, then 103.00
        self.assertEqual((g["status"], g["side"]), ("GAP", "ask"))
        self.assertEqual(g["distance_ticks"], 2)
        self.assertEqual(g["width_ticks"], 197)                                          # the ticks strictly between 101.02 and 103.00
        self.assertAlmostEqual(g["width_bps"], 1.98 / 101.00 * 1e4, places=6)
        self.assertIsNone(g["missing_notional"])                                        # no median level size yet: never invented
        self.assertEqual(g["data_quality"], {"book_state": "valid", "feed_fault": False, "captured_depth_reached": False})
        n = state(dq_median_min_samples=1)
        n.set_tick(0.01)
        n._dq_update_medians(book(ladder("bid", 20), ladder("ask", 20, top=101.00, size=4.0)))
        g = n.gap_depth(book([(100.0, 5.0)], LADDER), "ask", 1.0)
        self.assertGreater(g["missing_notional"], 0)
        self.assertEqual(g["missing_notional_label"], "APPROXIMATE")
        e = state().gap_depth(book([(100.0, 5.0)], DENSE), "ask", 1.0)
        self.assertEqual((e["status"], e["side"], e["data_quality"]["captured_depth_reached"]), ("NO_GAP_WITHIN_CAPTURE", "ask", True))

    # item 2: the live decision path builds and wires the tracker as the replay does
    def test_item2_core_config_live_views_and_the_session_hook(self):
        import json
        from crypto_stat_arb.config import config_from_raw, load_config
        from crypto_stat_arb.session import ExecutionMode, TradingSession
        from crypto_stat_arb.simulation.queue_adapter import build_live_views
        path = Path(__file__).resolve().parents[1] / "config/perp_research.json"
        raw = json.loads(path.read_text())
        self.assertFalse(config_from_raw(raw)[0].depth_quality)                           # absent: off
        on = config_from_raw({**raw, "venue_state": {"depth_quality": True}})[0]
        self.assertTrue(on.depth_quality)
        _, states = build_live_views(on)
        self.assertTrue(all(s._dq_on for s in states.values()))
        _, off_states = build_live_views(config_from_raw(raw)[0])
        self.assertFalse(any(s._dq_on for s in off_states.values()))
        session = TradingSession(on, execution_mode=ExecutionMode.INTERNAL_SIMULATION, strategies=[])
        session.attach_depth_quality(states)
        venue = on.venues[0]
        session.on_event(FeedGapHook.ev(on, venue, 10, "BOOK_SNAPSHOT"))
        session.on_event(FeedGapHook.ev(on, venue, 15, "BOOK_DELTA"))
        self.assertEqual(states[venue]._dq_last_feed_gap_ts, 15.0)

    # item 2, the live-path gap (owner 5 Dec: "This is a gap, close it"): paper and live trackers must EQUAL the replay's (config, venue tick, feed gap hook) on the CANDIDATE
    def _v120_replay_and_paper(self, tmp):
        import json
        from crypto_stat_arb.live_feed import LiveFeedSettings
        from crypto_stat_arb.paper_live import LivePaperSession
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay, live_paper_setup
        name = "perp_perp_maker_taker_v1_20"
        profile = load_profile(name)
        rep = SessionReplay(apply_profile(profile, pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", data_root="", output_dir=""), profile)
        (tmp / "cfg").mkdir(parents=True)
        cfg_file = tmp / "cfg" / "cfg.json"
        cfg_file.write_text(json.dumps(rep.raw_config))
        setup = live_paper_setup(name)
        paper = LivePaperSession(cfg_file, tmp / "paper", "dq-live-path", LiveFeedSettings(udp_enabled=False, binance_market="linear", bybit_market="linear", durable=False),
                                 queue_simulation=setup["queue_simulation"], session_kwargs=setup["session_kwargs"], strategy_builder=setup["strategy_builder"], tick_seconds=3600,
                                 profile_lifecycle=setup["profile_lifecycle"], session_writer=setup["session_writer"])
        return rep, paper

    def _assert_same_tracker(self, rep, states, cfg):
        from dataclasses import asdict
        for v, n in rep.names.items():
            want, got = rep.states[v], states[n]
            self.assertTrue(want._dq_on and got._dq_on, n)
            self.assertEqual(asdict(got.config), asdict(want.config), n)                           # the profile's whole venue_state block, not depth_quality alone
            self.assertIsNotNone(want._dq_tick, n)
            self.assertEqual(got._dq_tick, want._dq_tick, n)                                       # the venue tick: the thin-tick run rule is on, as in the replay
            self.assertEqual(got._dq_tick, float(cfg.instruments.get(n, cfg.instrument_id).tick_size), n)

    def test_item2_v1_20_paper_tracker_equals_the_replays(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            rep, paper = self._v120_replay_and_paper(Path(tmp))
            self.assertTrue(paper.cfg.depth_quality)
            self.assertEqual(paper.session.strategy.strategy.config.hole_policy, "size_to_gap")      # the rule that reads the tracker is on in the candidate
            self._assert_same_tracker(rep, paper._states, paper.cfg)
            n = paper.cfg.venues[0]
            paper.session.feed_gap_hook(n, 42.0)                                                   # the session's one feed gap hook reaches this tracker
            self.assertEqual(paper._states[n]._dq_last_feed_gap_ts, 42.0)

    def test_item2_v1_20_real_order_views_equal_the_replays(self):
        import json, tempfile
        from crypto_stat_arb.config import config_from_raw
        from crypto_stat_arb.simulation.queue_adapter import build_live_views
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay
        profile = load_profile("perp_perp_maker_taker_v1_20")
        rep = SessionReplay(apply_profile(profile, pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", data_root="", output_dir=""), profile)
        cfg = config_from_raw(json.loads(json.dumps(rep.raw_config)))[0]
        _, states = build_live_views(cfg)                                                          # the real-order session's builder (paper_live, venue adapters, no simulated venue)
        self._assert_same_tracker(rep, states, cfg)

    def test_item2_a_profiles_other_venue_state_keys_reach_the_live_tracker(self):
        import json
        from crypto_stat_arb.config import config_from_raw
        from crypto_stat_arb.simulation.queue_adapter import build_live_views
        raw = json.loads((Path(__file__).resolve().parents[1] / "config/perp_research.json").read_text())
        cfg = config_from_raw({**raw, "venue_state": {"depth_quality": True, "dq_gap_min_ticks": 5, "dq_gap_min_bps": 2.0}})[0]
        _, states = build_live_views(cfg)
        self.assertTrue(all((s.config.dq_gap_min_ticks, s.config.dq_gap_min_bps) == (5, 2.0) for s in states.values()))
        with self.assertRaises(Exception):
            config_from_raw({**raw, "venue_state": {"depth_quality": True, "dq_no_such_key": 1}})   # an unknown key is still refused at start

    def test_item2_the_schema_lists_every_venue_state_field(self):
        from dataclasses import fields
        from crypto_stat_arb.config_schema import SCHEMA
        self.assertEqual(set(SCHEMA["venue_state"]), {f.name for f in fields(VenueStateConfig)})

    def test_item2_a_thin_tick_run_is_a_gap_on_the_live_tracker_as_on_the_replays(self):
        import json
        from crypto_stat_arb.config import config_from_raw
        from crypto_stat_arb.simulation.queue_adapter import build_live_views
        raw = json.loads((Path(__file__).resolve().parents[1] / "config/perp_research.json").read_text())
        cfg = config_from_raw({**raw, "venue_state": {"depth_quality": True}})[0]
        _, states = build_live_views(cfg)
        n = cfg.venues[0]
        tick = float(cfg.instruments.get(n, cfg.instrument_id).tick_size)
        replay = state()
        replay.set_tick(tick)                                                                       # what the replay does
        top = 20000.0                                                                               # far enough that a few missing ticks are well under the 3 bps jump rule
        asks = [(top, 5.0), (top + 4 * tick, 5.0)] + [(top + (5 + i) * tick, 5.0) for i in range(20)]   # three absent ticks after the touch, then a dense ladder
        bids = [(top - (1 + i) * tick, 5.0) for i in range(20)]
        self.assertLess(4 * tick / top * 1e4, 3.0)
        want = replay.gap_depth(book(bids, asks), "ask", 1.0)
        got = states[n].gap_depth(book(bids, asks), "ask", 1.0)
        self.assertEqual(want["status"], "GAP")                                                    # the run rule (m = 3 thin ticks) needs the tick
        self.assertEqual(got, want)

    # HOLE RULE COST (owner 5 Dec): the scan cache, venue_state.dq_scan_cache (OFF). Reuse a scan ONLY when venue + book update id + own-take state (+ median version, tick) match; never by age.
    def _cached(self, on=True, **kw):
        st = state(dq_scan_cache=on, **kw)
        st.set_tick(0.01)
        return st

    def test_cache_is_off_by_default_and_absent_in_every_profile(self):
        import glob
        import yaml
        self.assertFalse(VenueStateConfig().dq_scan_cache)
        st = state()
        b = book([(100.0, 5.0)], LADDER)
        st.gap_depth(b, "ask", 1.0)
        st.gap_depth(b, "ask", 1.0)
        self.assertEqual(st.dq_scan_cache_stats, {"hits": 0, "misses": 0, "uncacheable": 0})       # off: nothing is cached or counted
        for f in glob.glob(str(Path(__file__).resolve().parents[1] / "profiles/*.yaml")):
            doc = yaml.safe_load(open(f)) or {}
            on = Path(f).stem in ("perp_perp_maker_taker_v1_20", "perp_perp_maker_taker_v1_21", "perp_perp_maker_taker_v1_22")   # owner 10 Dec ("Everything built"): on in v1_20, v1_21 and v1_22
            self.assertEqual((doc.get("venue_state") or {}).get("dq_scan_cache"), True if on else None, f)

    def test_an_unchanged_book_is_a_hit_and_the_record_is_the_uncached_one(self):
        on, off = self._cached(True), self._cached(False)
        b = book([(100.0, 5.0)], LADDER)
        first = on.gap_depth(b, "ask", 1.0)
        again = on.gap_depth(b, "ask", 1.0)
        self.assertEqual(first, off.gap_depth(b, "ask", 1.0))
        self.assertEqual(again, first)
        self.assertEqual(on.dq_scan_cache_stats, {"hits": 1, "misses": 1, "uncacheable": 0})

    def test_never_by_age_the_same_book_later_is_a_hit_and_the_age_is_recomputed(self):
        on, off = self._cached(True), self._cached(False)
        b = book([(100.0, 5.0)], LADDER)
        for st in (on, off):
            st.on_book(b, 1.0)                                                   # the tracker records the gap's first sight at t = 1
        for t in (1.05, 1.5, 30.0):                                              # no book change: the scan is reused at any age, the gap's age is read at `now`
            self.assertEqual(on.gap_depth(b, "ask", t), off.gap_depth(b, "ask", t))
        self.assertEqual(on.gap_depth(b, "ask", 30.0)["first_gap_age_s"], 29.0)
        self.assertEqual(on.dq_scan_cache_stats["misses"], 2)                    # one per side in on_book; every later read hits
        self.assertGreaterEqual(on.dq_scan_cache_stats["hits"], 3)

    def test_each_part_of_the_key_forces_a_new_scan(self):
        on = self._cached(True)
        b = book([(100.0, 5.0)], LADDER)
        on.gap_depth(b, "ask", 1.0)
        misses = lambda: on.dq_scan_cache_stats["misses"]
        b.apply_delta("ask", 101.01, 0.0, "delete", 2.0)                         # book update id
        self.assertEqual(misses(), 1); on.gap_depth(b, "ask", 2.0); self.assertEqual(misses(), 2)
        b.apply_snapshot([(100.0, 5.0)], LADDER, 3.0)                            # a snapshot, even with the same levels
        on.gap_depth(b, "ask", 3.0); self.assertEqual(misses(), 3)
        on._dq_update_medians(b)                                                 # the median tracker moved: a thin tick may have changed
        on.gap_depth(b, "ask", 3.0); self.assertEqual(misses(), 4)
        on.set_tick(0.001)                                                       # the venue tick
        on.gap_depth(b, "ask", 3.0); self.assertEqual(misses(), 5)
        other = book([(100.0, 5.0)], LADDER)                                     # another book object with the same levels: another key
        on.gap_depth(other, "ask", 3.0); self.assertEqual(misses(), 6)
        on.gap_depth(other, "ask", 3.0); self.assertEqual(misses(), 6)

    def test_own_take_state_is_part_of_the_key(self):
        from decimal import Decimal
        from crypto_stat_arb.simulation.order_book import NetView
        on, off = self._cached(True), self._cached(False)
        b = book([(100.0, 5.0)], LADDER)
        taken = {"bid": {}, "ask": {}}
        net = NetView(b, lambda side: taken[side], 0.01)
        on.gap_depth(b, "ask", 1.0)
        self.assertEqual(on.gap_depth(net, "ask", 1.0), off.gap_depth(net, "ask", 1.0))          # the net view is never the plain view's key
        self.assertEqual(on.dq_scan_cache_stats["misses"], 2)
        taken["ask"] = {Decimal("101.00"): 5.0}                                   # our own take empties the touch: a new own-take state, a new scan
        self.assertEqual(on.gap_depth(net, "ask", 1.0), off.gap_depth(net, "ask", 1.0))
        self.assertEqual(on.dq_scan_cache_stats["misses"], 3)
        on.gap_depth(net, "ask", 1.0)
        self.assertEqual(on.dq_scan_cache_stats["hits"], 1)

    def test_a_book_without_an_update_id_is_never_cached(self):
        from types import SimpleNamespace
        on = self._cached(True)
        b = book([(100.0, 5.0)], LADDER)
        plain = SimpleNamespace(levels=b.levels, state="valid")                   # no scan_key: no exact update id
        on.gap_depth(plain, "ask", 1.0); on.gap_depth(plain, "ask", 1.0)
        self.assertEqual(on.dq_scan_cache_stats, {"hits": 0, "misses": 0, "uncacheable": 2})

    def test_cached_and_uncached_agree_over_a_random_sequence_of_book_changes(self):
        import random
        rng = random.Random(7)
        on, off = self._cached(True, dq_median_min_samples=3), self._cached(False, dq_median_min_samples=3)
        b = book(ladder("bid", 40, top=99.99), ladder("ask", 40, top=100.00))
        t = 0.0
        for i in range(3000):
            t += rng.choice((0.0, 0.01, 0.05, 0.2))
            r = rng.random()
            side = rng.choice(("bid", "ask"))
            px = round(100.0 + (rng.randint(0, 40) * 0.01 if side == "ask" else -rng.randint(1, 41) * 0.01), 2)
            if r < 0.45:
                b.apply_delta(side, px, rng.choice((0.0, 0.5, 3.0, 10.0)), "update", t)
            elif r < 0.5:
                b.on_trade(px, 1.0, 1 if side == "ask" else -1, t)
            elif r < 0.52:
                b.apply_snapshot(ladder("bid", 40, top=99.99, skip=(3, 4, 5)), ladder("ask", 40, top=100.00, skip=(2, 3, 4)), t)
            elif r < 0.54:
                b.consume(side, 2.0)
            for st in (on, off):
                st.on_book(b, t)
            if rng.random() < 0.5:
                for s in ("bid", "ask"):
                    self.assertEqual(on.gap_depth(b, s, t), off.gap_depth(b, s, t), (i, s))
        self.assertEqual(on._dq_gaps, off._dq_gaps)
        self.assertGreater(on.dq_scan_cache_stats["hits"], 0)
        self.assertGreater(on.dq_scan_cache_stats["misses"], 0)

    def test_the_switch_reaches_the_live_tracker_and_the_profile_loader(self):
        import json
        from crypto_stat_arb.config import config_from_raw
        from crypto_stat_arb.simulation.queue_adapter import build_live_views
        from new_backtest.profiles import apply_overrides, apply_profile, load_profile
        raw = json.loads((Path(__file__).resolve().parents[1] / "config/perp_research.json").read_text())
        cfg = config_from_raw({**raw, "venue_state": {"depth_quality": True, "dq_scan_cache": True}})[0]
        _, states = build_live_views(cfg)
        self.assertTrue(all(s.config.dq_scan_cache for s in states.values()))
        prof = apply_overrides(load_profile("perp_perp_maker_taker_v1_20"), ["venue_state.dq_scan_cache=true"], "scan-cache-test")
        self.assertTrue(apply_profile(prof, pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", data_root="", output_dir="").venue_state.dq_scan_cache)

    # item 5: end to end, a sequence gap -> FEED_FAULT -> the gate refuses, and the hole policy never reads it as a hole
    def test_item5_a_sequence_gap_is_a_feed_fault_the_gate_blocks_and_no_hole_is_cut(self):
        import json
        from crypto_stat_arb.config import config_from_raw
        from crypto_stat_arb.session import ExecutionMode, TradingSession
        from crypto_stat_arb.simulation.queue_adapter import build_live_views
        raw = json.loads((Path(__file__).resolve().parents[1] / "config/perp_research.json").read_text())
        cfg = config_from_raw({**raw, "venue_state": {"depth_quality": True}})[0]
        _, states = build_live_views(cfg)
        session = TradingSession(cfg, execution_mode=ExecutionMode.INTERNAL_SIMULATION, strategies=[])
        session.attach_depth_quality(states)
        venue = cfg.venues[0]
        session.on_event(FeedGapHook.ev(cfg, venue, 10, "BOOK_SNAPSHOT"))
        session.on_event(FeedGapHook.ev(cfg, venue, 11, "BOOK_DELTA"))
        session.on_event(FeedGapHook.ev(cfg, venue, 15, "BOOK_DELTA"))                 # 12..14 never arrived: the core book counts a gap
        required = tuple(session.books[(v, cfg.instrument_id)] for v in cfg.venues)
        self.assertFalse(session.book_gate.allow(required, 15 * 10**9))               # no decision while a required core book is not VALID
        st = states[venue]
        holed = book([(100.0, 5.0)], LADDER)
        self.assertEqual(st.gap_depth(holed, "ask", 16.0)["status"], "FEED_FAULT")       # within 2 s of the sequence gap
        strat = self.strategy(hole_policy="size_to_gap")
        self.assertEqual(strat._hole_size(holed, "ask", 8.0, st, 16.0), 8.0)              # a feed fault is never a hole: no cut
        self.assertEqual(strat.rejects.get("hole_feed_fault_ignored"), 1)

    # item 3: the size rule
    def strategy(self, **kw):
        from types import SimpleNamespace
        from crypto_stat_arb.strategies.arb_strategy import ArbConfig, CrossVenueArbStrategy
        venues = {"bybit": SimpleNamespace(fees=SimpleNamespace(maker_bps=-0.5, taker_bps=5.5)), "binance": SimpleNamespace(fees=SimpleNamespace(maker_bps=2.0, taker_bps=5.0))}
        cfg = dict(mode="maker_taker", maker_venues=("bybit",), profile="perp_perp_maker_taker_v1", entry_hedge_price="vwap", max_clip_base=100.0, max_position_base=100.0, depth_utilisation=0.5,
                   max_walk_bps=5.0, safety_buffer_bps=0.5, min_net_edge_bps=1.0, max_touch_age_s=600.0, venue_ticks={"bybit": 0.01, "binance": 0.01})
        cfg.update(kw)
        return CrossVenueArbStrategy("SOLUSDT", venues, ArbConfig(**cfg))

    HEDGE_BIDS = [(100.33, 2.0), (100.29, 4.0), (100.10, 50.0)]           # a 3.99 bps jump after the touch: a gap with 2.0 before it, inside the 5 bps band (bound 100.2798)

    def books(self, hedge_bids=None):
        from crypto_stat_arb.simulation.order_book import float_mirror
        hb = dict(hedge_bids or self.HEDGE_BIDS)
        return {"bybit": float_mirror("bybit", "SOLUSDT", {100.20: 10.0, 100.19: 10.0}, {100.30: 10.0, 100.31: 10.0}, self.NOW),
                "binance": float_mirror("binance", "SOLUSDT", hb, {100.40: 10.0, 100.41: 10.0}, self.NOW)}

    def signal(self, strat, books, hedge_state):
        from crypto_stat_arb.strategies.arb_strategy import InventoryBook
        states = {"bybit": VenueState("bybit"), "binance": hedge_state}
        return strat._evaluate_maker_taker("bybit", "binance", books, states, InventoryBook(), self.NOW)

    def hedge_state(self, first_seen):
        """The hedge venue's tracker with the gap first seen at `first_seen` (persistence tracking as the book updates would leave it)."""
        st = VenueState("binance", VenueStateConfig(depth_quality=True))
        b = self.books()["binance"]
        st._dq_track("bid", st._dq_scan(b, "bid"), first_seen)
        return st

    def counted(self, s):
        return {k: v for k, v in s.rejects.items() if k.startswith("hole") and v}

    def test_h02_a_persistent_hole_inside_the_size_cuts_it_to_the_depth_before_it(self):
        off = self.strategy()
        self.assertEqual(self.signal(off, self.books(), self.hedge_state(self.NOW - 2.0)).qty, 3.0)     # off: 0.5 x (2 + 4) inside the band
        on = self.strategy(hole_policy="size_to_gap")
        self.assertEqual(self.signal(on, self.books(), self.hedge_state(self.NOW - 2.0)).qty, 1.0)      # 2 s old (>= 1 s): 0.5 x the 2.0 before the hole
        self.assertEqual(self.counted(on), {"hole_inside_size_cut": 1})

    def test_h02_a_transient_hole_is_only_counted(self):
        on = self.strategy(hole_policy="size_to_gap")
        self.assertEqual(self.signal(on, self.books(), self.hedge_state(self.NOW - 0.5)).qty, 3.0)      # 0.5 s old: below the 1 s threshold
        self.assertEqual(self.counted(on), {"hole_transient_counted": 1})

    def test_h02_below_the_minimum_the_quote_is_withheld(self):
        on = self.strategy(hole_policy="size_to_gap", min_clip_notional=150.0)
        self.assertIsNone(self.signal(on, self.books(), self.hedge_state(self.NOW - 2.0)))
        self.assertEqual(on.rejects.get("hole_inside_size"), 1)

    def test_h01_a_hole_beyond_the_needed_size_does_not_veto_and_is_counted(self):
        on = self.strategy(hole_policy="size_to_gap", max_clip_base=1.5)                                  # needs 1.5: the hole starts after 2.0
        self.assertEqual(self.signal(on, self.books(), self.hedge_state(self.NOW - 2.0)).qty, 1.5)
        self.assertEqual(self.counted(on), {"hole_beyond_size": 1})

    def test_a_truncated_50_level_snapshot_ending_inside_the_needed_size_gives_no_cut(self):
        """Owner 2 Dec: beyond the last captured level the status is NO_GAP_WITHIN_CAPTURE, never a hole. 50 dense levels of 0.2 (10 SOL captured) and a needed size above it."""
        levels = [(round(100.33 - 0.001 * k, 3), 0.2) for k in range(50)]
        b = self.books(levels)
        st = VenueState("binance", VenueStateConfig(depth_quality=True))
        st._dq_track("bid", st._dq_scan(b["binance"], "bid"), self.NOW - 5.0)
        self.assertEqual(st.gap_depth(b["binance"], "bid", self.NOW)["status"], "NO_GAP_WITHIN_CAPTURE")
        on, off = self.strategy(hole_policy="size_to_gap", depth_utilisation=1.0), self.strategy(depth_utilisation=1.0)
        a, z = self.signal(on, b, st), self.signal(off, b, VenueState("binance"))
        self.assertEqual(a.qty, z.qty)                                                                    # no H02 cut
        self.assertNotIn("hole_inside_size_cut", self.counted(on))

    def test_the_switch_values_and_v1_18_off(self):
        with self.assertRaises(ValueError):
            self.strategy(hole_policy="veto")
        with self.assertRaises(ValueError):
            self.strategy(hole_policy="size_to_gap", hole_persistence_s=0.0)
        from new_backtest.profiles import ProfileError, apply_overrides, apply_profile, load_profile
        cfg = apply_profile(load_profile("perp_perp_maker_taker_v1_18"), dataset="mar2024", data_root="unused", pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/unused")
        self.assertEqual((cfg.arb.hole_policy, cfg.arb.hole_persistence_s), ("off", 1.0))
        doc = apply_overrides(load_profile("perp_perp_maker_taker_v1_18"), ["arb.hole_policy=size_to_gap"], "part3-test")
        with self.assertRaisesRegex(ProfileError, "depth_quality"):
            apply_profile(doc, dataset="mar2024", data_root="unused", pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/unused")


class Step5aOrderFlowImbalance(unittest.TestCase):
    """Build instructions of 7 Dec, Step 5a: the order-flow imbalance (signed changes at the best bid and ask, Cont / Kukanov / Stoikov) on the venue-state tracker, venue_state.ofi_window_s
    (0 = off). Per book update: bid part + q_b when the bid price did not fall, - q_b' when it did not rise; ask part - q_a when the ask price did not rise, + q_a' when it did not fall."""

    def feed(self, st):
        for ts, bid, ask in ((0.0, (100.0, 5.0), (100.1, 4.0)),          # the first update: no change is known yet
                             (1.0, (100.0, 7.0), (100.1, 4.0)),          # bid same price 7 - 5 = +2; ask same price -4 + 4 = 0            -> +2
                             (2.0, (100.1, 3.0), (100.2, 6.0)),          # bid up: + 3; ask up: + the 4 that left                          -> +7
                             (3.0, (100.0, 2.0), (100.1, 9.0))):         # bid down: - the 3 that left; ask down: - 9                      -> -12
            st.on_book(book([bid], [ask], ts), ts)

    def test_the_hand_calculated_sequence_over_two_windows(self):
        st = VenueState("bybit", VenueStateConfig(ofi_window_s=10.0))
        self.feed(st)
        self.assertAlmostEqual(st.signed_volume_within(3.0, 10.0, source="book"), -3.0)        # 2 + 7 - 12
        self.assertAlmostEqual(st.signed_volume_within(3.0, 1.5, source="book"), -5.0)         # the updates at 2 s and 3 s: 7 - 12
        self.assertAlmostEqual(st.signed_volume_within(1.0, 10.0, source="book"), 2.0)         # as of 1 s

    def test_unknown_is_none_never_zero(self):
        off = VenueState("bybit", VenueStateConfig())
        self.feed(off)
        self.assertEqual(VenueStateConfig().ofi_window_s, 0.0)
        self.assertIsNone(off.signed_volume_within(3.0, 10.0, source="book"))                  # the window is off: nothing is tracked
        st = VenueState("bybit", VenueStateConfig(ofi_window_s=10.0))
        self.assertIsNone(st.signed_volume_within(0.0, 10.0, source="book"))                   # no book update yet
        st.on_book(book([(100.0, 5.0)], [(100.1, 4.0)], 0.0), 0.0)
        self.assertIsNone(st.signed_volume_within(0.0, 10.0, source="book"))                   # one update: no change is known
        self.feed(st)
        self.assertIsNone(st.signed_volume_within(20.0, 1.0, source="book"))                   # a window that holds no update
        with self.assertRaises(ValueError):
            st.signed_volume_within(3.0, 1.0, source="quotes")

    def test_the_trade_flow_read_is_unchanged_and_the_window_drops_old_updates(self):
        st = VenueState("bybit", VenueStateConfig(ofi_window_s=1.5, flow_window_s=10.0))
        self.feed(st)
        st.on_trade(2.5, 100.1, 3.0, 1)
        self.assertAlmostEqual(st.signed_volume_within(3.0, 10.0), 3.0)                        # trades, as before
        self.assertAlmostEqual(st.signed_volume_within(3.0, 10.0, source="trades"), 3.0)
        self.assertAlmostEqual(st.signed_volume_within(3.0, 10.0, source="book"), -5.0)        # only 1.5 s are held: the +2 at 1 s is gone

    def test_the_key_is_known_to_the_schema_and_set_in_no_profile(self):
        from crypto_stat_arb.config_schema import SCHEMA
        self.assertIn("ofi_window_s", SCHEMA["venue_state"])
        from pathlib import Path
        for f in sorted((Path(__file__).resolve().parents[1] / "profiles").glob("*.yaml")):
            on = f.stem in ("perp_perp_maker_taker_v1_20", "perp_perp_maker_taker_v1_21", "perp_perp_maker_taker_v1_22")   # owner 10 Dec ("Everything built"): on in v1_20, v1_21 and v1_22 (1.0, the Step 5 value)
            self.assertEqual("ofi_window_s: 1.0" in f.read_text(), on, f.name)


if __name__ == "__main__":
    unittest.main()
