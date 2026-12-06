"""Owner 14 Nov, execution cost model step C: the impact interface (levels 1 to 3). Hand-calculated values; SYNTHETIC numbers, tests only, nothing here is a profit figure."""
import dataclasses
import math
import sys
from decimal import Decimal
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from crypto_stat_arb.simulation.impact import CurveImpact, DisplayedDepthImpact, ImpactConfig, ImpactModel, ImpactOverlay, avg_cost_bps_of_total, notional_usdt, total_cost_usdt

TICKS = {"bybit": 0.01, "binance": 0.01}


class Level1(unittest.TestCase):
    LEVELS = [(100.0, 5.0), (100.1, 5.0), (100.3, 10.0)]

    def test_vwap_cost_on_displayed_depth_is_exact(self):
        m = DisplayedDepthImpact()
        self.assertAlmostEqual(m.vwap(self.LEVELS, 8.0), (5 * 100.0 + 3 * 100.1) / 8)                     # 100.0375
        self.assertAlmostEqual(m.vwap_cost_bps(self.LEVELS, 8.0), 3.75)

    def test_survival_scales_every_level_and_can_make_the_size_unfillable(self):
        m = DisplayedDepthImpact()
        self.assertAlmostEqual(m.vwap(self.LEVELS, 8.0, survival=0.5), (2.5 * 100.0 + 2.5 * 100.1 + 3.0 * 100.3) / 8)
        self.assertAlmostEqual(m.vwap_cost_bps(self.LEVELS, 8.0, survival=0.5), 14.375)
        self.assertIsNone(m.vwap(self.LEVELS, 11.0, survival=0.5))                                         # 10 effective < 11
        with self.assertRaises(ValueError):
            m.vwap(self.LEVELS, 1.0, survival=1.5)
        with self.assertRaises(ValueError):
            m.vwap(self.LEVELS, 0.0)

    def test_effective_depth_within_the_cap_for_a_buy_and_a_sell(self):
        m = DisplayedDepthImpact()
        self.assertAlmostEqual(m.effective_depth_within_cap(self.LEVELS, 100.1, True, survival=0.5), 5.0)
        self.assertAlmostEqual(m.effective_depth_within_cap(self.LEVELS, 100.1, True), 10.0)
        bids = [(100.0, 4.0), (99.9, 4.0), (99.0, 8.0)]
        self.assertAlmostEqual(m.effective_depth_within_cap(bids, 99.9, False, survival=0.75), 6.0)
        self.assertAlmostEqual(m.effective_depth_within_cap(bids, 101.0, False), 0.0)

    def test_with_survival_one_the_effective_depth_is_the_displayed_depth(self):
        m = DisplayedDepthImpact()
        self.assertEqual(m.effective_levels(self.LEVELS, 1.0), self.LEVELS)

    def test_the_effective_depth_feeds_choose_tactic(self):
        from crypto_stat_arb.ems.tactics import MarketState, TacticChoiceConfig, choose_tactic
        m = DisplayedDepthImpact()
        st = lambda surv: MarketState(book_age_s=0.1, spread_bps=2.0, volatility_bucket="normal", inventory_age_s=0.0, inventory_pressure=0.7, order_qty=10.0,
                                      executable_depth_within_cap=m.effective_depth_within_cap(self.LEVELS, 100.3, True, survival=surv))
        cfg = TacticChoiceConfig(liquidity_aware=True)
        self.assertEqual(choose_tactic(st(1.0), cfg).reason, "LQ_DEPTH_COVERS")                           # 20 effective >= 10
        self.assertEqual(choose_tactic(st(0.4), cfg).reason, "LQ_PARTIAL_RESIDUAL")                       # 8 effective < 10


class Level2(unittest.TestCase):
    def test_form_a(self):
        m = CurveImpact(ImpactConfig(level=2, form="depth", a_bps=0.5, b_bps=2.0, delta=0.5))
        self.assertAlmostEqual(m.cost_bps(25.0, depth_k=100.0), 0.5 + 2.0 * math.sqrt(0.25))             # 1.5
        self.assertIsNone(m.cost_bps(25.0))                                                                # no depth: no answer
        self.assertIsNone(m.cost_bps(25.0, depth_k=0.0))

    def test_form_b(self):
        m = CurveImpact(ImpactConfig(level=2, form="volume", y=0.8, sigma_daily_bps=200.0, daily_volume=1_000_000.0, delta_volume=0.5))
        self.assertAlmostEqual(m.cost_bps(10_000.0), 0.8 * 200.0 * 0.1)                                    # 16
        self.assertAlmostEqual(m.cost_bps(10_000.0, daily_volume=4_000_000.0), 0.8 * 200.0 * 0.05)
        self.assertIsNone(CurveImpact(ImpactConfig(level=2, form="volume")).cost_bps(1.0))

    def test_inversion_returns_the_size_that_gives_the_peak(self):
        m = CurveImpact(ImpactConfig(level=2, form="depth", a_bps=0.5, b_bps=2.0, delta=0.5))
        self.assertAlmostEqual(m.size_for_peak_bps(1.5, depth_k=100.0), 25.0)
        self.assertIsNone(m.size_for_peak_bps(0.4, depth_k=100.0))                                         # below the intercept
        b = CurveImpact(ImpactConfig(level=2, form="volume", y=0.8, sigma_daily_bps=200.0, daily_volume=1e6, delta_volume=0.5))
        self.assertAlmostEqual(b.size_for_peak_bps(16.0), 10_000.0)


class UnitsAndNames(unittest.TestCase):
    """Owner 29 Nov, impact audit item 1 (U-1, U-3, F10, T-1 boundaries): the two quantities have their own names, the old `cost_bps` still answers as before, and an average cost converts to a
    total in USDT. No behaviour change."""
    LEVELS = [(100.0, 5.0), (100.1, 5.0), (100.3, 10.0)]
    CURVE = ImpactConfig(level=2, form="depth", a_bps=0.0, b_bps=2.0, delta=0.5)

    def test_each_level_names_what_it_predicts_and_cost_bps_is_the_old_alias(self):
        l1, l2 = DisplayedDepthImpact(), CurveImpact(self.CURVE)
        self.assertEqual(l1.avg_exec_cost_bps(6.0, levels=self.LEVELS), l1.cost_bps(6.0, levels=self.LEVELS))
        self.assertIsNone(l1.peak_mid_move_bps(6.0, levels=self.LEVELS))                                   # level 1 predicts no mid move
        self.assertEqual(l2.peak_mid_move_bps(25.0, depth_k=100.0), l2.cost_bps(25.0, depth_k=100.0))
        self.assertIsNone(l2.avg_exec_cost_bps(25.0, depth_k=100.0))                                       # level 2 is a peak, not an execution cost
        self.assertIsNone(ImpactModel().peak_mid_move_bps(1.0))

    def test_the_overlay_refuses_a_level_one_model_and_reads_the_peak(self):
        with self.assertRaisesRegex(ValueError, "peak mid move"):
            ImpactOverlay(ImpactConfig(level=3, tau_s=10.0), TICKS, model=DisplayedDepthImpact())
        o = ImpactOverlay(ImpactConfig(level=3, form="depth", a_bps=0.5, b_bps=2.0, delta=0.5, tau_s=10.0), TICKS)
        self.assertAlmostEqual(o.add_order("bybit", 0.0, "buy", 25.0, depth_k=100.0), 1.5)

    def test_conversions_between_bps_notional_and_usdt(self):
        self.assertAlmostEqual(notional_usdt(2.5, 100.0), 250.0)
        self.assertAlmostEqual(total_cost_usdt(250.0, 4.0), 0.1)                                          # 4 bps of 250 USDT
        self.assertAlmostEqual(avg_cost_bps_of_total(0.1, 250.0), 4.0)
        for notional, bps in ((1.0, 0.0), (1234.5, 7.25), (5e6, 0.01)):
            self.assertAlmostEqual(avg_cost_bps_of_total(total_cost_usdt(notional, bps), notional), bps)
        with self.assertRaises(ValueError):
            avg_cost_bps_of_total(1.0, 0.0)

    def test_the_level_one_average_times_the_touch_notional_is_the_walk_cost_in_usdt(self):
        l1 = DisplayedDepthImpact()
        for q in (4.0, 5.0, 6.0, 12.5, 20.0):
            vwap = l1.vwap(self.LEVELS, q)
            self.assertAlmostEqual(total_cost_usdt(notional_usdt(q, 100.0), l1.avg_exec_cost_bps(q, levels=self.LEVELS)), q * (vwap - 100.0))
        self.assertAlmostEqual(total_cost_usdt(notional_usdt(6.0, 100.0), l1.avg_exec_cost_bps(6.0, levels=self.LEVELS)), 0.1)       # 1 SOL one level up, 0.1 worse

    def test_f10_a_sublinear_average_is_not_a_sublinear_total(self):
        m = CurveImpact(self.CURVE)                                                                       # a = 0, delta = 0.5
        q, d, px = 10.0, 100.0, 100.0
        avg1, avg2 = m.peak_mid_move_bps(q, depth_k=d), m.peak_mid_move_bps(2 * q, depth_k=d)
        tot1, tot2 = total_cost_usdt(notional_usdt(q, px), avg1), total_cost_usdt(notional_usdt(2 * q, px), avg2)
        self.assertAlmostEqual(avg2 / avg1, 2 ** 0.5)                                                     # x 1.414
        self.assertAlmostEqual(tot2 / tot1, 2 ** 1.5)                                                     # x 2.828
        self.assertAlmostEqual(round(avg2 / avg1, 3), 1.414)
        self.assertAlmostEqual(round(tot2 / tot1, 3), 2.828)

    def test_level_one_below_at_and_above_each_depth_boundary(self):
        l1 = DisplayedDepthImpact()
        cost = lambda q, s=1.0: l1.avg_exec_cost_bps(q, levels=self.LEVELS, survival=s)
        self.assertAlmostEqual(cost(4.0), 0.0)                                                            # inside the touch level
        self.assertAlmostEqual(cost(5.0), 0.0)                                                            # qty = touch depth: still all at the touch
        self.assertAlmostEqual(cost(6.0), (5 * 100.0 + 1 * 100.1) / 6 / 100.0 * 1e4 - 1e4)               # one unit past it: 1.667 bps
        self.assertAlmostEqual(cost(20.0), 17.5)                                                          # qty = the whole displayed depth: VWAP 100.175
        self.assertIsNone(cost(20.000001))                                                                # just above: cannot be filled
        self.assertAlmostEqual(cost(10.0, 0.5), 17.5)                                                     # survival 0.5: qty = the whole effective depth
        self.assertIsNone(cost(10.000001, 0.5))

    def test_level_two_at_qty_equal_to_depth_gives_a_plus_b(self):
        m = CurveImpact(ImpactConfig(level=2, form="depth", a_bps=0.5, b_bps=2.0, delta=0.5))
        self.assertAlmostEqual(m.peak_mid_move_bps(100.0, depth_k=100.0), 2.5)
        self.assertLess(m.peak_mid_move_bps(99.0, depth_k=100.0), 2.5)
        self.assertGreater(m.peak_mid_move_bps(101.0, depth_k=100.0), 2.5)

    def test_level_three_exactly_half_a_tick_is_no_shift(self):
        def ticks(shift_in_ticks):                                                                        # 1 bps of 100 = 0.01 = one tick; phi = 1, so the shift is the peak
            o = ImpactOverlay(ImpactConfig(level=3, permanent_fraction=1.0, kernel="exp", tau_s=10.0), {"bybit": 0.01})
            o.add_order("bybit", 0.0, "buy" if shift_in_ticks > 0 else "sell", 1.0, peak_bps=abs(shift_in_ticks))
            return o.shift_ticks("bybit", 5.0, 100.0)
        self.assertEqual([ticks(x) for x in (0.4999, 0.5, 0.5001, -0.5, -0.5001)], [0, 0, 1, 0, -1])
        # Owner 2 Dec ("accepted as proposed"): one rule, round half TOWARD ZERO, symmetric for buys and sells. Until then Python's round() sent a tie to the EVEN tick (1.5 -> 2, 2.5 -> 2).
        self.assertEqual([ticks(x) for x in (0.5, 1.5, 2.5)], [0, 1, 2])
        self.assertEqual([ticks(x) for x in (-0.5, -1.5, -2.5)], [0, -1, -2])
        self.assertEqual([ticks(x) for x in (0.49, 0.51, -0.49, -0.51)], [0, 1, 0, -1])


class UnsafeLevelsRefusedAtStartup(unittest.TestCase):
    """Owner 29 Nov, impact audit item 3, as amended by Part D (owner 1 Dec): Level 3 is no longer refused on the session runtime (A1-A5 and B2 are in; see PartDLevel3Gate). Levels 2 and 3 stay refused
    on the backtester runtime (R-6: it would ignore them)."""

    def test_the_rule(self):
        from crypto_stat_arb.simulation.impact import refuse_unsafe_impact
        for cfg in (None, ImpactConfig(), ImpactConfig(level=1)):
            refuse_unsafe_impact(cfg, runtime="session")
            refuse_unsafe_impact(cfg, runtime="backtester")
        refuse_unsafe_impact(ImpactConfig(level=2), runtime="session")                                     # level 2 is journal only on the session: allowed
        refuse_unsafe_impact(ImpactConfig(level=3), runtime="session")                                     # Part D: allowed through --impact
        for level in (2, 3):
            with self.assertRaisesRegex(ValueError, "R-6"):
                refuse_unsafe_impact(ImpactConfig(level=level), runtime="backtester")

    def test_the_backtester_runtime_refuses_levels_2_and_3_and_keeps_level_1_and_none(self):
        from new_backtest.backtester import ArbBacktestConfig, CrossVenueArbBacktester
        from new_backtest.arb_strategy import MAKER_TAKER, ArbConfig
        from new_backtest.fill_engine import MakerConfig
        def cfg(impact):
            return ArbBacktestConfig(data_root="unused", venues=("bybit", "binance"), pair="BTCUSDT", start_date="2026-10-01", end_date="2026-10-01",
                                     latency_preset="colocated_both", bybit_fee_preset="bybit_perp_mm", binance_fee_preset="binance_perp_vip0",
                                     maker=MakerConfig(min_queue_ahead=0.5, cancel_model="proportional"), arb=ArbConfig(mode=MAKER_TAKER, maker_max_age_s=10.0), impact=impact)
        for level in (2, 3):
            with self.assertRaisesRegex(ValueError, "R-6"):
                CrossVenueArbBacktester(cfg(ImpactConfig(level=level)))
        CrossVenueArbBacktester(cfg(None))
        CrossVenueArbBacktester(cfg(ImpactConfig(level=1)))


class Overlay(unittest.TestCase):
    def overlay(self, **kw):
        cfg = ImpactConfig(level=3, permanent_fraction=0.25, kernel="exp", tau_s=10.0, **kw)
        return ImpactOverlay(cfg, TICKS)

    def test_a_single_order_follows_the_permanent_plus_decay_curve_exactly(self):
        o = self.overlay()
        self.assertEqual(o.add_order("bybit", 100.0, "buy", 5.0, peak_bps=4.0), 4.0)
        self.assertEqual(o.own_shift_bps("bybit", 100.0), 0.0)                                             # the order itself fills at the price it found
        self.assertEqual(o.own_shift_bps("bybit", 99.0), 0.0)
        for age in (1.0, 10.0, 30.0, 200.0):
            self.assertAlmostEqual(o.own_shift_bps("bybit", 100.0 + age), 4.0 * (0.25 + 0.75 * math.exp(-age / 10.0)), places=12)
        self.assertAlmostEqual(o.own_shift_bps("bybit", 100.0 + 10.0), 2.103638323514327, places=9)       # 4 x (0.25 + 0.75 / e)
        self.assertAlmostEqual(o.own_shift_bps("bybit", 10_000.0), 1.0, places=9)                          # phi x peak stays for good

    def test_a_sell_moves_prices_down_and_the_power_kernel_matches_its_formula(self):
        o = ImpactOverlay(ImpactConfig(level=3, permanent_fraction=0.0, kernel="power", tau_s=10.0, beta=0.5), TICKS)
        o.add_order("bybit", 0.0, "sell", 5.0, peak_bps=6.0)
        self.assertAlmostEqual(o.own_shift_bps("bybit", 30.0), -6.0 * 4.0 ** -0.5)                          # (1 + 30/10) ^ -0.5 = 0.5
        self.assertAlmostEqual(o.own_shift_bps("bybit", 0.0 + 1e-9), -6.0, places=6)

    def test_two_orders_add_and_each_decays_from_its_own_time(self):
        o = self.overlay()
        o.add_order("bybit", 100.0, "buy", 5.0, peak_bps=4.0)
        o.add_order("bybit", 105.0, "sell", 5.0, peak_bps=2.0)
        t = 110.0
        want = 4.0 * (0.25 + 0.75 * math.exp(-1.0)) - 2.0 * (0.25 + 0.75 * math.exp(-0.5))
        self.assertAlmostEqual(o.own_shift_bps("bybit", t), want, places=12)
        self.assertAlmostEqual(o.own_shift_bps("bybit", 102.0), 4.0 * (0.25 + 0.75 * math.exp(-0.2)), places=12)       # the second order is still in the future
        self.assertAlmostEqual(o.own_shift_bps("bybit", 100_000.0), 4.0 * 0.25 - 2.0 * 0.25, places=9)

    def test_the_fast_path_and_the_exact_path_agree_and_queries_in_any_order_are_right(self):
        o = self.overlay()
        times = [(100.0, "buy", 4.0), (101.0, "buy", 3.0), (160.0, "sell", 5.0), (400.0, "buy", 1.0)]
        for ts, side, peak in times:
            o.add_order("bybit", ts, side, 1.0, peak_bps=peak)
        def exact(t):
            return sum((1 if s == "buy" else -1) * p * (0.25 + 0.75 * math.exp(-(t - ts) / 10.0)) for ts, s, p in times if ts < t)
        for t in (450.0, 500.0, 120.0, 99.0, 700.0, 450.0, 2000.0):
            self.assertAlmostEqual(o.own_shift_bps("bybit", t), exact(t), places=9, msg=t)

    def test_an_order_on_one_venue_shifts_the_other_by_the_cross_coefficient_and_nothing_else(self):
        o = self.overlay(cross_bybit_to_binance=0.4, cross_binance_to_bybit=0.1)
        o.add_order("bybit", 100.0, "buy", 5.0, peak_bps=4.0)
        own = 4.0 * (0.25 + 0.75 * math.exp(-1.0))
        self.assertAlmostEqual(o.shift_bps("bybit", 110.0), own, places=12)
        self.assertAlmostEqual(o.shift_bps("binance", 110.0), 0.4 * own, places=12)
        self.assertEqual(o.own_shift_bps("binance", 110.0), 0.0)                                           # the other venue has no order of its own
        o.add_order("binance", 105.0, "sell", 5.0, peak_bps=2.0)
        own_b = -2.0 * (0.25 + 0.75 * math.exp(-0.5))
        self.assertAlmostEqual(o.shift_bps("bybit", 110.0), own + 0.1 * own_b, places=12)
        self.assertAlmostEqual(o.shift_bps("binance", 110.0), own_b + 0.4 * own, places=12)

    def test_zero_cross_coefficient_moves_nothing_on_the_other_venue(self):
        o = self.overlay()
        o.add_order("bybit", 100.0, "buy", 5.0, peak_bps=4.0)
        self.assertEqual(o.shift_bps("binance", 150.0), 0.0)

    def test_ticks_are_the_nearest_whole_tick_of_the_venues_own_grid(self):
        o = self.overlay()
        o.add_order("bybit", 0.0, "buy", 1.0, peak_bps=4.0 / 0.25)                                         # permanent part 4 bps after the transient is gone
        self.assertEqual(o.shift_ticks("bybit", 1e6, 100.0), 4)                                            # 4 bps of 100 = 0.04 = 4 ticks of 0.01
        o2 = self.overlay()
        o2.add_order("bybit", 0.0, "buy", 1.0, peak_bps=1.4 / 0.25)
        o3 = self.overlay()
        o3.add_order("bybit", 0.0, "buy", 1.0, peak_bps=0.4 / 0.25)
        self.assertEqual((o2.shift_ticks("bybit", 1e6, 100.0), o3.shift_ticks("bybit", 1e6, 100.0)), (1, 0))      # under half a tick is no shift at all

    def test_the_peak_comes_from_the_model_and_an_order_it_cannot_price_moves_nothing(self):
        cfg = ImpactConfig(level=3, form="depth", a_bps=0.5, b_bps=2.0, delta=0.5, permanent_fraction=0.25, tau_s=10.0)
        o = ImpactOverlay(cfg, TICKS)
        self.assertAlmostEqual(o.add_order("bybit", 100.0, "buy", 25.0, depth_k=100.0), 1.5)
        self.assertIsNone(o.add_order("bybit", 101.0, "buy", 25.0))                                         # no depth_k: no peak
        self.assertEqual(o.counts, {"orders": 2, "orders_without_peak": 1, "orders_peak_within_depletion": 0, "depletion_bps_total": 0.0})
        self.assertEqual(len(o.orders), 1)
        with self.assertRaises(ValueError):
            o.add_order("kraken", 1.0, "buy", 1.0, peak_bps=1.0)

    def test_the_config_is_off_by_default_and_refuses_bad_values(self):
        self.assertEqual(ImpactConfig().level, 0)
        for kw in (dict(level=4), dict(kernel="gauss"), dict(form="x"), dict(permanent_fraction=1.2), dict(tau_s=0.0), dict(delta=-1.0), dict(b_bps=float("nan"))):
            with self.assertRaises(ValueError, msg=kw):
                ImpactConfig(**kw)


class TakerWalkShift(unittest.TestCase):
    """The taker walk reads a COPY of the core book moved by the whole ticks the overlay has applied to its venue; the real book is never touched; no shift = the same object."""

    @staticmethod
    def adapter(ticks):
        from crypto_stat_arb.simulation.queue_adapter import QueueAwareVenueAdapter
        a = QueueAwareVenueAdapter.__new__(QueueAwareVenueAdapter)
        a.impact = ImpactOverlay(ImpactConfig(level=3), TICKS)
        a.impact.applied_ticks["binance"] = ticks
        a.tick_size, a.feed_venue, a._arrival_ns = 0.01, "binance", 1_000
        return a

    @staticmethod
    def core_book():
        from decimal import Decimal
        from crypto_stat_arb.models import EventType, Level, MarketEvent, stable_id
        from crypto_stat_arb.orderbook import OrderBook
        b = OrderBook("BINANCE", "SOL-USDT-PERP")
        b.apply(MarketEvent(event_id=stable_id("t", "b"), event_type=EventType.BOOK_SNAPSHOT, venue="BINANCE", instrument_id="SOL-USDT-PERP", exchange_ts_ns=1, receive_ts_ns=1, sequence=1, source_ts_ns=1,
                            sequence_start=1, raw_ref="t", adapter_version="t", bids=(Level(Decimal("100.00"), Decimal("5")), Level(Decimal("99.99"), Decimal("7"))), asks=(Level(Decimal("100.01"), Decimal("4")),)))
        return b

    def test_the_copy_is_moved_by_whole_ticks_and_the_original_is_not(self):
        from decimal import Decimal
        book = self.core_book()
        moved = self.adapter(-3)._impact_shifted(book)
        self.assertEqual(sorted(moved.bids.items(), reverse=True), [(Decimal("99.97"), Decimal("5")), (Decimal("99.96"), Decimal("7"))])
        self.assertEqual(list(moved.asks.items()), [(Decimal("99.98"), Decimal("4"))])
        self.assertEqual(sorted(book.bids.items(), reverse=True), [(Decimal("100.00"), Decimal("5")), (Decimal("99.99"), Decimal("7"))])
        self.assertEqual(list(book.asks.items()), [(Decimal("100.01"), Decimal("4"))])

    def test_no_shift_returns_the_same_book_object(self):
        book = self.core_book()
        self.assertIs(self.adapter(0)._impact_shifted(book), book)


sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_session_replay import SLICES, stream            # noqa: E402  (the synthetic replay stream the session tests use)


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class ReplayOverlay(unittest.TestCase):
    """Level 3 in the session replay: off = identical, on = the feed of the venue (and, by the coefficient, the other one) is shifted after our taker fill; the core books are not."""

    def run_replay(self, impact):
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay
        profile = load_profile("perp_perp_maker_taker_v1_9")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_impact")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        cfg.impact = impact
        replay = SessionReplay(cfg, profile, stream=stream())
        return replay, replay.run()

    BIG = dict(level=3, form="volume", y=1.0, sigma_daily_bps=1000.0, daily_volume=10_000.0, delta_volume=0.5, permanent_fraction=1.0, kernel="exp", tau_s=10.0)

    def test_off_is_identical_whether_the_key_is_absent_or_level_zero(self):
        _, a = self.run_replay(None)
        _, b = self.run_replay(ImpactConfig(level=0, y=5.0))
        for key in ("fills", "orders", "signals", "positions", "cash_by_venue", "ledger_event_counts", "equity_at_book_mids"):
            self.assertEqual(a[key], b[key], key)

    def test_a_taker_fill_is_recorded_and_the_later_prices_of_its_venue_move_by_whole_ticks(self):
        off, _ = self.run_replay(None)
        on, res = self.run_replay(ImpactConfig(one_market_state=False, cross_bybit_to_binance=0.0, cross_binance_to_bybit=0.0, **self.BIG))     # A5 switched off explicitly (on by default under level 3 since 2 Dec)
        self.assertIsNone(off.impact)
        self.assertGreaterEqual(len(on.impact.orders), 1)
        o = on.impact.orders[0]
        self.assertEqual((o.venue, o.sign), ("binance", -1))                                              # the hedge sold on the hedge venue
        k = on.impact.applied_ticks["binance"]
        self.assertEqual(k, -100)                                                                          # 10 bps of ~100.3 = 0.1003 = 100 ticks of the replay's own 0.001 grid (March dated ticks), once
        core = on.session.books[("BINANCE", on.instrument_id)]
        view = on.views["binance"]
        self.assertAlmostEqual(float(core.best_bid) + k * on.ticks["binance"], view.best_bid, places=6)                  # the view carries the shift; the core book does not
        self.assertEqual(on.impact.applied_ticks["bybit"], 0)                                              # no cross coefficient: the other venue is untouched
        self.assertAlmostEqual(float(on.session.books[("BYBIT", on.instrument_id)].best_bid), on.views["bybit"].best_bid, places=6)

    def test_the_cross_coefficient_moves_the_other_venue(self):
        on, _ = self.run_replay(ImpactConfig(cross_binance_to_bybit=0.5, **self.BIG))
        kb, ky = on.impact.applied_ticks["binance"], on.impact.applied_ticks["bybit"]
        self.assertLess(kb, 0)
        self.assertLess(ky, 0)
        self.assertLessEqual(abs(ky), abs(kb))
        self.assertAlmostEqual(ky, round(0.5 * kb), delta=1)


from crypto_stat_arb.simulation.impact import ImpactConfig   # noqa: E402




class FillRangeRule(unittest.TestCase):
    """Owner 15 Nov, CR-LQ fill range: hand-calculated; off = today's answers."""
    LEVELS = [(100.0, 5.0), (100.1, 5.0), (100.3, 10.0)]

    def st(self, **kw):
        from crypto_stat_arb.ems.tactics import MarketState
        base = dict(book_age_s=0.1, spread_bps=2.0, volatility_bucket="normal", inventory_age_s=0.0, inventory_pressure=0.7, order_qty=10.0, executable_depth_within_cap=20.0)
        base.update(kw)
        return MarketState(**base)

    def cfg(self, **kw):
        from crypto_stat_arb.ems.tactics import TacticChoiceConfig
        return TacticChoiceConfig(liquidity_aware=True, fill_range=True, **kw)

    def test_totals_at_the_three_cases(self):
        from crypto_stat_arb.simulation.impact import fill_range_totals
        r = fill_range_totals(14.0, 0.9)                                          # 14 x 0.72, 14 x 0.9, 14 x min(1, 1.08)
        self.assertAlmostEqual(r.low, 10.08)
        self.assertAlmostEqual(r.expected, 12.6)
        self.assertAlmostEqual(r.high, 14.0)
        self.assertAlmostEqual(r.expected_fill(10.0), 10.0)
        self.assertAlmostEqual(r.expected_fill(20.0), 12.6)
        r2 = fill_range_totals(14.0, 0.9, 0.5)
        self.assertAlmostEqual(r2.low, 9.58)
        self.assertAlmostEqual(fill_range_totals(1.0, 1.0, 5.0).low, 0.0)           # never below zero
        with self.assertRaises(ValueError):
            fill_range_totals(14.0, 1.2)
        with self.assertRaises(ValueError):
            fill_range_totals(14.0, 0.9, low=1.5)

    def test_own_take_refills_as_one_minus_exp(self):
        from crypto_stat_arb.simulation.impact import own_unrefilled
        self.assertAlmostEqual(own_unrefilled([(0.0, 4.0)], 0.0, 3.5), 4.0)         # just taken: all missing
        self.assertAlmostEqual(own_unrefilled([(0.0, 4.0)], 3.5, 3.5), 4.0 * math.exp(-1.0))
        self.assertAlmostEqual(own_unrefilled([(0.0, 4.0), (1.0, 2.0)], 2.0, 2.0), 4.0 * math.exp(-1.0) + 2.0 * math.exp(-0.5))
        self.assertAlmostEqual(own_unrefilled([(5.0, 4.0)], 2.0, 3.5), 0.0)         # a take in the future is ignored
        self.assertAlmostEqual(own_unrefilled([(0.0, 4.0)], 100.0, None), 4.0)      # no tau: never refills

    def test_method_on_levels_matches_the_totals(self):
        m = DisplayedDepthImpact()
        r = m.fill_range(self.LEVELS, 100.1, True, 0.9, own_takes=[(0.0, 1.0)], now=0.0, tau_s=3.5)       # 10 displayed in the cap, 1.0 missing
        self.assertAlmostEqual(r.low, 10 * 0.72 - 1.0)
        self.assertAlmostEqual(r.expected, 9.0 - 1.0)
        self.assertAlmostEqual(r.high, 10.0 - 1.0)

    def test_a_sweep_only_if_the_pessimistic_case_covers(self):
        from crypto_stat_arb.ems.tactics import choose_tactic
        c = choose_tactic(self.st(displayed_depth_in_cap=14.0, survival_mean=1.0), self.cfg())          # 14 x 0.8 = 11.2 >= 10
        self.assertEqual((c.tactic, c.reason), ("IOC_CAPPED", "LQ_DEPTH_COVERS"))
        self.assertAlmostEqual(c.fill_range[0], 11.2)
        c = choose_tactic(self.st(displayed_depth_in_cap=14.0, survival_mean=0.9, own_unrefilled_qty=0.5), self.cfg())
        self.assertEqual((c.tactic, c.reason), ("IOC_CAPPED", "LQ_PARTIAL_RESIDUAL"))                    # 14 x 0.72 - 0.5 = 9.58 < 10
        self.assertAlmostEqual(c.covered_qty, 9.58)
        self.assertAlmostEqual(c.residual_qty, 0.42)
        self.assertAlmostEqual(c.fill_range[1], 12.1)
        self.assertAlmostEqual(c.fill_range[2], 13.5)

    def test_nothing_available_in_the_pessimistic_case_is_passive_with_the_whole_order_as_residual(self):
        from crypto_stat_arb.ems.tactics import choose_tactic
        c = choose_tactic(self.st(displayed_depth_in_cap=2.0, survival_mean=1.0, own_unrefilled_qty=5.0), self.cfg())
        self.assertEqual((c.tactic, c.reason, c.covered_qty, c.residual_qty), ("PASSIVE", "LQ_PARTIAL_RESIDUAL", 0.0, 10.0))

    def test_never_a_market_banded_and_the_first_gap_still_caps(self):
        from crypto_stat_arb.ems.tactics import choose_tactic
        c = choose_tactic(self.st(displayed_depth_in_cap=100.0, survival_mean=1.0, gap_status="GAP", depth_to_first_gap=6.0), self.cfg(gap_aware=True))
        self.assertEqual((c.tactic, c.reason), ("IOC_CAPPED", "LQ_DEPTH_LIMITED"))
        self.assertAlmostEqual(c.covered_qty, 6.0)
        for qty in (1.0, 10.0, 1000.0):
            self.assertNotEqual(choose_tactic(self.st(order_qty=qty, displayed_depth_in_cap=50.0, survival_mean=0.5), self.cfg()).tactic, "MARKET_BANDED")

    def test_the_flicker_discount_is_not_applied_with_the_range(self):
        from crypto_stat_arb.ems.tactics import choose_tactic
        kw = dict(displayed_depth_in_cap=14.0, survival_mean=1.0, flicker=1.0)
        with_range = choose_tactic(self.st(**kw), self.cfg(gap_aware=True, flicker_weight=1.0))
        self.assertEqual(with_range.reason, "LQ_DEPTH_COVERS")                                          # the flicker would have taken the whole depth away
        from crypto_stat_arb.ems.tactics import TacticChoiceConfig
        old = choose_tactic(self.st(executable_depth_within_cap=14.0, flicker=1.0), TacticChoiceConfig(liquidity_aware=True, gap_aware=True, flicker_weight=1.0))
        self.assertEqual((old.tactic, old.reason), ("PASSIVE", "LQ_DEPTH_LIMITED"))

    def test_off_is_todays_answer_and_missing_inputs_change_nothing(self):
        from crypto_stat_arb.ems.tactics import TacticChoiceConfig, choose_tactic
        plain = TacticChoiceConfig(liquidity_aware=True)
        for depth in (0.0, 4.0, 10.0, 20.0):
            a = choose_tactic(self.st(executable_depth_within_cap=depth), plain)
            b = choose_tactic(self.st(executable_depth_within_cap=depth, displayed_depth_in_cap=3.0, survival_mean=0.1, own_unrefilled_qty=9.0), plain)   # fields given, switch off
            c = choose_tactic(self.st(executable_depth_within_cap=depth), self.cfg())                                                                    # switch on, fields missing
            self.assertEqual(a, b)
            self.assertEqual(a, c)
            self.assertIsNone(a.fill_range)

    def test_bad_inputs_are_refused(self):
        from crypto_stat_arb.ems.tactics import TacticChoiceConfig, choose_tactic
        for kw in (dict(survival_mean=1.5), dict(survival_mean=-0.1), dict(displayed_depth_in_cap=-1.0), dict(own_unrefilled_qty=float("nan"))):
            with self.assertRaises(ValueError):
                choose_tactic(self.st(**kw), self.cfg())
        with self.assertRaises(ValueError):
            choose_tactic(self.st(), TacticChoiceConfig(liquidity_aware=True, fill_range=True, fill_range_low=1.5))


class OwnConsumptionLedger(unittest.TestCase):
    """Owner 15 Nov, step 2: our own takes are missing from the book and refill as 1 - exp(-t / tau). Hand-calculated; SYNTHETIC."""

    def test_the_ledger_follows_the_exponential_refill_and_adds_takes(self):
        from crypto_stat_arb.simulation.impact import OwnTakeLedger
        led = OwnTakeLedger(3.5)
        led.record("ask", 100.0, 4.0, 0.0)
        self.assertAlmostEqual(led.missing("ask", 100.0, 0.0), 4.0)                         # just taken: all of it missing
        self.assertAlmostEqual(led.missing("ask", 100.0, 3.5), 4.0 * math.exp(-1.0))
        self.assertAlmostEqual(led.missing("ask", 100.0, 3.5 * math.log(2)), 2.0)           # half refilled after tau ln 2
        led.record("ask", 100.0, 1.0, 3.5)
        self.assertAlmostEqual(led.missing("ask", 100.0, 3.5), 4.0 * math.exp(-1.0) + 1.0)
        self.assertEqual(led.missing("bid", 100.0, 0.0), 0.0)                               # the other side is untouched
        self.assertEqual(led.missing("ask", 100.1, 0.0), 0.0)
        self.assertEqual(led.missing_by_price("ask", 1000.0), {})                           # long after: refilled, and the entry is dropped
        with self.assertRaises(ValueError):
            OwnTakeLedger(0.0)
        with self.assertRaises(ValueError):
            led.record("mid", 100.0, 1.0, 0.0)

    def test_float_orderbook_refill_survives_a_public_update_and_the_overlay_does_not(self):
        from crypto_stat_arb.simulation.order_book import OrderBook
        for tau, survives in ((3.5, True), (None, False)):
            b = OrderBook("X", "P", own_overlay=True, own_refill_tau=tau)
            b.apply_snapshot([[99.9, 5.0]], [[100.0, 5.0], [100.1, 5.0]], 0.0)
            w = b.consume_overlay("ask", 4.0, None, 0.0)
            self.assertAlmostEqual(w.filled_qty, 4.0)
            self.assertAlmostEqual(b.walk("ask", 5.0, None, None, 0.0).vwap, (1.0 * 100.0 + 4.0 * 100.1) / 5.0)       # only 1 left at 100.0
            b.apply_delta("ask", 100.0, 5.0, "modify", 1.0)                                                          # a public update of that level
            vw = b.walk("ask", 5.0, None, None, 1.0).vwap
            if survives:
                missing = 4.0 * math.exp(-1.0 / 3.5)
                self.assertAlmostEqual(vw, ((5.0 - missing) * 100.0 + missing * 100.1) / 5.0)                        # still missing, partly refilled
            else:
                self.assertAlmostEqual(vw, 100.0)                                                                    # the overlay was cleared by the update
            b.apply_snapshot([[99.9, 5.0]], [[100.0, 5.0], [100.1, 5.0]], 2.0)
            vs = b.walk("ask", 5.0, None, None, 2.0).vwap
            self.assertEqual(vs > 100.0 + 1e-9, survives)                                                            # a snapshot does not reset the refill ledger either

    def test_refill_needs_the_overlay_and_a_zero_default_changes_nothing(self):
        from crypto_stat_arb.simulation.order_book import OrderBook
        with self.assertRaises(ValueError):
            OrderBook("X", "P", own_overlay=False, own_refill_tau=3.5)
        b = OrderBook("X", "P", own_overlay=True)
        self.assertIsNone(b.own_ledger)


class OwnConsumptionTakerWalk(unittest.TestCase):
    """The taker walk of the queue adapter reads a COPY of the core book with our recent takes removed; the real book is never touched; two orders cannot take the same liquidity."""
    BOOK = ([["100.00", "50"], ["99.99", "100"], ["99.80", "100"]], [["100.02", "50"], ["100.03", "100"]])

    @staticmethod
    def build(tau):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import test_queue_adapter as tq
        a = tq.adapter()
        if tau:
            from crypto_stat_arb.simulation.impact import OwnTakeLedger
            a.own_ledger = OwnTakeLedger(tau)
            a.consume_liquidity = False                                                        # what the replay driver does in refill mode: the ledger REPLACES the base adapter's withheld-liquidity mechanism
        return tq, a

    @staticmethod
    def sell(tq, a, book, order_id, qty, ts_s):
        from crypto_stat_arb.execution import CanonicalOrderRequest, OrderAction, OrderType, TimeInForce
        from crypto_stat_arb.models import Side
        from decimal import Decimal
        r = CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id=order_id, parent_opportunity_id="op", parent_order_id="p" + order_id, instrument_id=tq.INSTR, venue=tq.VENUE, side=Side.SELL,
                                         price=Decimal("99.90"), quantity=Decimal(qty), order_type=OrderType.LIMIT, time_in_force=TimeInForce.IOC, post_only=False, created_ts_ns=int(ts_s * 1e9))
        return a.handle(r, book)[-1]

    def test_one_order_removes_exactly_its_size_and_refills_on_the_curve(self):
        tq, a = self.build(3.5)
        book = tq.core_book(*self.BOOK)
        first = self.sell(tq, a, book, "a", "60", 2.0)                                         # 50 at 100.00 and 10 at 99.99
        self.assertEqual(first.cumulative_filled_quantity, Decimal("60"))
        self.assertAlmostEqual(a.own_ledger.missing("bid", 100.0, 2.0), 50.0)
        self.assertAlmostEqual(a.own_ledger.missing("bid", 99.99, 2.0), 10.0)
        self.assertAlmostEqual(a.own_ledger.missing("bid", 99.8, 2.0), 0.0)
        self.assertEqual(dict(book.bids), {Decimal("100.00"): Decimal("50"), Decimal("99.99"): Decimal("100"), Decimal("99.80"): Decimal("100")})    # the real book is not touched
        # 3.5 s later: 50 e^-1 = 18.394 still missing at 100.00, 10 e^-1 = 3.679 at 99.99: a 40 sell gets 31.606 at 100.00 and 8.394 at 99.99
        second = self.sell(tq, a, book, "b", "40", 5.5)
        miss0, miss1 = 50 * math.exp(-1.0), 10 * math.exp(-1.0)
        want = ((50 - miss0) * 100.00 + (40 - (50 - miss0)) * 99.99) / 40
        self.assertEqual(second.cumulative_filled_quantity, Decimal("40"))
        self.assertAlmostEqual(float(second.average_price), want, places=6)

    def test_two_orders_in_a_row_cannot_take_the_same_liquidity(self):
        tq, a = self.build(3.5)
        book = tq.core_book(*self.BOOK)
        self.sell(tq, a, book, "a", "50", 2.0)                                                 # takes the whole 100.00 level
        second = self.sell(tq, a, book, "b", "5", 2.0)                                         # the same instant: 100.00 is gone, the next level is the price
        self.assertEqual(second.average_price, Decimal("99.99"))
        tq2, off = self.build(None)                                                            # control: today's adapter already withholds a take until the published level shrinks or a snapshot arrives ...
        book2 = tq2.core_book(*self.BOOK)
        self.sell(tq2, off, book2, "a", "50", 2.0)
        self.assertEqual(self.sell(tq2, off, book2, "b", "5", 2.0).average_price, Decimal("99.99"))
        later = self.sell(tq2, off, book2, "c", "5", 60.0)                                     # ... and NEVER refills: a minute later the 100.00 level is still withheld
        self.assertEqual(later.average_price, Decimal("99.99"))
        self.sell(tq, a, book, "c", "5", 60.0)
        self.assertEqual(self.sell(tq, a, book, "d", "5", 100.0).average_price, Decimal("100.00"))     # with the ledger a minute and more later the level has refilled (50 e^-17 missing)

    def test_the_ledger_records_the_unshifted_frame_under_an_impact_shift(self):
        tq, a = self.build(3.5)
        a.impact = ImpactOverlay(ImpactConfig(level=3), {"bybit": 0.01, "binance": 0.01})
        a.impact.applied_ticks["bybit"] = -3                                                   # every price the walk sees is 0.03 lower
        book = tq.core_book(*self.BOOK)
        last = self.sell(tq, a, book, "a", "60", 2.0)                                          # shifted bids: 99.97 x 50, 99.96 x 100 (limit 99.90 in the shifted frame)
        self.assertEqual(last.cumulative_filled_quantity, Decimal("60"))
        self.assertAlmostEqual(a.own_ledger.missing("bid", 100.0, 2.0), 50.0)                  # recorded where the book really is
        self.assertAlmostEqual(a.own_ledger.missing("bid", 99.99, 2.0), 10.0)


class ValidationScenarios(unittest.TestCase):
    """Owner 29 Nov, impact audit item 4: the section 4 scenarios that had no test (1-3, 5, 7, 8, 10, 11; 12 is in OwnConsumptionReplay). SYNTHETIC books, tests only. A test that exposes a real
    defect is marked expectedFailure with the finding's id and is NOT fixed here.
    Book (OwnConsumptionTakerWalk.BOOK): bids 100.00 x 50, 99.99 x 100, 99.80 x 100; asks 100.02 x 50, 100.03 x 100. Mid 100.01."""
    BOOK = OwnConsumptionTakerWalk.BOOK
    MID = Decimal("100.01")

    @staticmethod
    def order(tq, a, book, order_id, side, qty, ts_s):
        from crypto_stat_arb.execution import CanonicalOrderRequest, OrderAction, OrderType, TimeInForce
        from crypto_stat_arb.models import Side
        buy = side == "buy"
        r = CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id=order_id, parent_opportunity_id="op", parent_order_id="p" + order_id, instrument_id=tq.INSTR, venue=tq.VENUE,
                                         side=Side.BUY if buy else Side.SELL, price=Decimal("100.20") if buy else Decimal("99.70"), quantity=Decimal(qty), order_type=OrderType.LIMIT,
                                         time_in_force=TimeInForce.IOC, post_only=False, created_ts_ns=int(ts_s * 1e9))
        cb = a.handle(r, book)[-1]
        return cb.cumulative_filled_quantity, cb.average_price

    @staticmethod
    def real_book(book):
        return dict(book.bids), dict(book.asks)

    def round_trip(self, tq, a, book, first, qty, ts_s, fee_bps=Decimal("0")):
        """first leg `first`, then the opposite leg of the same size; cash, inventory, walk cost against the mid, fees, P&L (marked at the static mid)."""
        second = "sell" if first == "buy" else "buy"
        cash = inv = walk = fees = Decimal("0")
        for k, side in enumerate((first, second)):
            q, px = self.order(tq, a, book, f"{first}{ts_s}{k}", side, qty, ts_s + k * 1e-3)
            sign = 1 if side == "buy" else -1
            inv += sign * q
            cash -= sign * q * px
            walk += (px - self.MID) * q * sign                                               # >= 0: a buy at or above the mid, a sell at or below it
            fees += q * px * fee_bps / Decimal(10_000)
        pnl = cash + inv * self.MID - fees
        return {"inv": inv, "cash": cash, "walk_usdt": walk, "fee_usdt": fees, "pnl": pnl}

    # 1 and 2: buy then sell, sell then buy; book, inventory, cash, cost and P&L together
    def test_1_buy_then_sell_and_2_sell_then_buy(self):
        for first in ("buy", "sell"):
            tq, a = OwnConsumptionTakerWalk.build(3.5)
            book = tq.core_book(*self.BOOK)
            before = self.real_book(book)
            r = self.round_trip(tq, a, book, first, "60", 2.0)
            self.assertEqual(self.real_book(book), before, first)                            # the real book is never touched
            self.assertEqual(r["inv"], 0, first)                                             # flat
            self.assertAlmostEqual(r["walk_usdt"], Decimal("1.4"), delta=Decimal("1e-18"), msg=first)      # 50 x 0.01 + 10 x 0.02 on each side (the venue's average price is a repeating decimal)
            self.assertAlmostEqual(r["pnl"], -r["walk_usdt"], delta=Decimal("1e-18"), msg=first)           # P&L = minus the cost, nothing else
            self.assertEqual(r["pnl"], r["cash"], first)

    # 3: round trips on a static book give no artificial profit (both own-consumption modes)
    def test_3_repeated_round_trips_never_make_money_on_a_static_book(self):
        fresh = Decimal("1.4")                                                               # the cost of one round trip of 60 on the fresh book
        for tau in (None, 3.5):
            tq, a = OwnConsumptionTakerWalk.build(tau)
            book = tq.core_book(*self.BOOK)
            total = Decimal("0")
            for n in range(6):
                r = self.round_trip(tq, a, book, ("buy", "sell")[n % 2], "60", 2.0 + n * 0.5)
                self.assertLessEqual(r["pnl"], 0, (tau, n))                                  # never a profit, marked at the static mid
                if r["inv"] == 0 and r["cash"] != 0:
                    self.assertLessEqual(r["pnl"], -fresh + Decimal("1e-18"), (tau, n))      # a full round trip is never cheaper than on the fresh book: our own takes only make it worse
                total += r["pnl"]
            self.assertLessEqual(total, -fresh, tau)
            # without a refill (tau None) a static book runs dry: 150 on the ask side, so the later buys fill less or nothing; that is the default mode's "never refills" (OwnConsumptionTakerWalk)

    # 5: delayed refill, and the snapshot release (B-2)
    def test_5_a_take_is_still_missing_shortly_after_and_refills_on_the_curve(self):
        tq, a = OwnConsumptionTakerWalk.build(3.5)
        book = tq.core_book(*self.BOOK)
        self.order(tq, a, book, "a", "sell", "50", 2.0)                                      # the whole 100.00 level
        q, px = self.order(tq, a, book, "b", "sell", "10", 2.1)                              # 0.1 s later: 50 e^(-0.1/3.5) = 48.59 still missing, 1.41 back
        back = 50 * (1 - math.exp(-0.1 / 3.5))
        self.assertAlmostEqual(float(px), (back * 100.00 + (10 - back) * 99.99) / 10, places=6)

    @unittest.expectedFailure
    def test_5_B2_a_historical_snapshot_must_not_bring_our_take_back_at_once(self):
        """B-2 (impact audit): in the default own-consumption mode a withheld take is released by ANY new snapshot. A recorded snapshot never reflects a simulated take, so the size we took
        reappears at once. Expected to fail until the B-2 switch is on."""
        from crypto_stat_arb.models import MarketEvent
        tq, a = OwnConsumptionTakerWalk.build(None)
        book = tq.core_book(*self.BOOK)
        self.order(tq, a, book, "a", "sell", "50", 2.0)                                      # takes the 100.00 level
        bids, asks = self.BOOK
        book.apply(MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": tq.VENUE, "instrument_id": tq.INSTR, "exchange_ts_ns": int(2.5e9), "receive_ts_ns": int(2.5e9), "sequence": 2,
                                          "bids": bids, "asks": asks}))                     # the same historical book again: it knows nothing of our take
        q, px = self.order(tq, a, book, "b", "sell", "5", 2.6)
        self.assertEqual(px, Decimal("99.99"))                                               # TODAY: 100.00, the level we already sold

    def test_5_B2_switch_keeps_our_take_through_a_historical_snapshot(self):
        """B-2 switch (owner 29 Nov, off by default): with release_withheld_on_snapshot False the take survives a snapshot that does not reflect it, and still leaves by the ordinary rule."""
        from crypto_stat_arb.models import MarketEvent
        bids, asks = self.BOOK

        def snap(book, tq, seq, bids_):
            book.apply(MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": tq.VENUE, "instrument_id": tq.INSTR, "exchange_ts_ns": int(seq * 1e9), "receive_ts_ns": int(seq * 1e9),
                                              "sequence": seq, "bids": bids_, "asks": asks}))

        def after(bids_after, switch_off=True):
            tq, a = OwnConsumptionTakerWalk.build(None)
            a.release_withheld_on_snapshot = not switch_off
            book = tq.core_book(*self.BOOK)
            self.order(tq, a, book, "a", "sell", "50", 2.0)                                  # takes the 100.00 level
            snap(book, tq, 3, bids_after)
            return self.order(tq, a, book, "b", "sell", "5", 3.1)[1]
        self.assertEqual(after(bids), Decimal("99.99"))                                      # the same historical book: our take is still missing
        self.assertEqual(after(bids, switch_off=False), Decimal("100.00"))                   # the default: released at once (today's rule)
        tq, a = OwnConsumptionTakerWalk.build(None)                                          # the in-memory release counters (observation only)
        book = tq.core_book(*self.BOOK)
        self.order(tq, a, book, "a", "sell", "50", 2.0)
        snap(book, tq, 3, bids)
        self.order(tq, a, book, "b", "sell", "5", 3.1)
        st = a.release_stats
        self.assertEqual((st["releases"], st["takes_released"], st["qty_released"], st["walk_takes_on_released"], st["qty_used_from_released"]), (1, 1, Decimal("50"), 1, Decimal("5")))
        self.assertEqual(after([["100.00", "20"], ["99.99", "100"], ["99.80", "100"]]), Decimal("99.99"))       # the level shrank by 30: read as reflecting 30 of our 50, so 20 - 20 = 0 left
        self.assertEqual(after([["100.00", "80"], ["99.99", "100"], ["99.80", "100"]]), Decimal("100.00"))      # the level grew: 80 - 50 = 30 of other size there to take
        self.assertEqual(after([["99.99", "100"], ["99.80", "100"]]), Decimal("99.99"))                      # the level vanished: the take is dropped, nothing to sell there

    @unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
    def test_5_B2_the_profile_key_reaches_every_replay_adapter_and_is_off_by_default(self):
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay
        profile = load_profile("perp_perp_maker_taker_v1_9")
        for value, expect in ((None, True), (True, True), (False, False)):
            cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_b2")
            if value is not None:
                cfg.own_take_snapshot_release = value
            replay = SessionReplay(cfg, profile, stream=stream())
            self.assertEqual({a.release_withheld_on_snapshot for a in replay.adapters.values()}, {expect}, value)
            self.assertEqual("own_take_snapshot_release" in replay.config_notes, not expect)

    # 4 (R-1): under level 3 the same liquidity is sold more than once
    def test_4_R1_level3_must_not_sell_the_same_level_twice(self):
        """R-1 (impact audit): FIXED 30 Nov (order A1; Level3ConsumptionFrame has the full set): the walk runs on the raw book, so a change of shift no longer moves or resets our withheld takes.
        Level 3 stays refused at startup (item 3)."""
        def real_prices(shifts, level3):
            tq, a = OwnConsumptionTakerWalk.build(None)
            a.view_book = None
            if level3:
                a.impact = ImpactOverlay(ImpactConfig(level=3), {"bybit": 0.01, "binance": 0.01})
            book = tq.core_book(*self.BOOK)
            out = []
            for i, k in enumerate(shifts):
                if level3:
                    a.impact.applied_ticks[a.feed_venue] = k
                q, px = self.order(tq, a, book, f"o{i}", "sell", "50", 2.0 + i)
                out.append(round(float(px) - k * 0.01, 2))                                   # back to the real frame
            return out
        self.assertEqual(real_prices([0, 0, 0], False), [100.0, 99.99, 99.99])               # control
        self.assertEqual(real_prices([0, 0, 0], True), [100.0, 99.99, 99.99])                # a constant shift is right
        self.assertEqual(real_prices([0, -1, 0], True), [100.0, 99.99, 99.99])               # until 30 Nov: [100.0, 100.0, 100.0]

    # 7: the cross-venue response at several horizons, both directions and both venue orders
    def test_7_cross_venue_shift_at_several_horizons_both_directions(self):
        cfg = ImpactConfig(level=3, permanent_fraction=0.25, kernel="exp", tau_s=10.0, cross_bybit_to_binance=0.6, cross_binance_to_bybit=0.3)
        for src, dst, k in (("bybit", "binance", 0.6), ("binance", "bybit", 0.3)):
            for side, sign in (("buy", 1), ("sell", -1)):
                o = ImpactOverlay(cfg, TICKS)
                o.add_order(src, 0.0, side, 1.0, peak_bps=8.0)
                for h in (0.5, 5.0, 30.0, 300.0):
                    own = sign * 8.0 * (0.25 + 0.75 * math.exp(-h / 10.0))
                    self.assertAlmostEqual(o.shift_bps(src, h), own, msg=(src, side, h))
                    self.assertAlmostEqual(o.shift_bps(dst, h), k * own, msg=(dst, side, h))
                self.assertEqual(o.shift_bps(dst, 0.0), 0.0)                                 # nothing at the order's own time

    # 8: lot-multiple fill quantities on the refill walk
    def test_8_each_level_of_a_refill_walk_fills_a_whole_number_of_lots(self):
        """Audit section 4 row 8 (fixed 2 Dec, owner: "close all open items of 29th Nov"): the refill ledger removes a FRACTIONAL size (50 e^-1 = 18.394...), so the walk filled 31.606... at 100.00
        and 8.393... at 99.99, pieces no venue would print. With the venue's lot (adapter.lot_size, the quantity step; the replay sets it) each level's size left is floored to the lot, the walk
        carries the remainder to the next level, and the order's total is unchanged."""
        tq, a = OwnConsumptionTakerWalk.build(3.5)
        a.lot_size = 0.001                                                                   # the finest SOL lot of either venue
        book = tq.core_book(*self.BOOK)
        self.order(tq, a, book, "a", "sell", "60", 2.0)
        q, px = self.order(tq, a, book, "b", "sell", "40", 5.5)                              # two levels: the piece at 100.00 follows from the average
        self.assertEqual(q, Decimal("40"))                                                   # the total is unchanged
        piece = (px - Decimal("99.99")) * q / Decimal("0.01")
        lot = Decimal("0.001")
        self.assertEqual(piece % lot, 0, piece)
        self.assertEqual((q - piece) % lot, 0)                                               # and the rest at 99.99 too
        self.assertEqual(piece, Decimal("31.606"))                                           # 50 - 18.3939... floored to the lot; the 0.000...06 goes to the next level
        b, b2 = OwnConsumptionTakerWalk.build(3.5)
        book2 = b.core_book(*self.BOOK)
        self.order(b, b2, book2, "a", "sell", "60", 2.0)
        q2, px2 = self.order(b, b2, book2, "b", "sell", "40", 5.5)                           # no lot set (every other caller): today's fractional walk, unchanged
        self.assertNotEqual(((px2 - Decimal("99.99")) * q2 / Decimal("0.01")) % lot, 0)

    # 10: walk + fee = total, in USDT, against the conversion helpers
    def test_10_walk_plus_fee_is_the_total_cost_in_usdt(self):
        from crypto_stat_arb.simulation.impact import notional_usdt, total_cost_usdt
        tq, a = OwnConsumptionTakerWalk.build(3.5)
        book = tq.core_book(*self.BOOK)
        fee = Decimal("1.7")                                                                 # a taker fee in bps (v1_18's assumed Binance VIP9 rate), SYNTHETIC here
        r = self.round_trip(tq, a, book, "buy", "60", 2.0, fee_bps=fee)
        self.assertAlmostEqual(r["pnl"], -(r["walk_usdt"] + r["fee_usdt"]), delta=Decimal("1e-18"))      # the whole loss is the walk plus the fees
        q1, p1 = Decimal("60"), (50 * Decimal("100.02") + 10 * Decimal("100.03")) / 60
        q2, p2 = Decimal("60"), (50 * Decimal("100.00") + 10 * Decimal("99.99")) / 60
        walk_bps = [(p1 - self.MID) / self.MID * 10_000, (self.MID - p2) / self.MID * 10_000]
        via_bps = sum(total_cost_usdt(notional_usdt(float(q), float(self.MID)), float(b)) for q, b in ((q1, walk_bps[0]), (q2, walk_bps[1])))
        fee_via = total_cost_usdt(notional_usdt(float(q1), float(p1)), float(fee)) + total_cost_usdt(notional_usdt(float(q2), float(p2)), float(fee))
        self.assertAlmostEqual(via_bps, float(r["walk_usdt"]), places=9)
        self.assertAlmostEqual(fee_via, float(r["fee_usdt"]), places=9)

    # 11: stress: many seeded orders, refill on, a degraded cross-venue response
    def test_11_stress_invariants_hold_over_many_orders(self):
        import random
        rng = random.Random(7)
        tq, a = OwnConsumptionTakerWalk.build(3.5)
        book = tq.core_book(*self.BOOK)
        before = self.real_book(book)
        cash = inv = Decimal("0")
        t = 2.0
        for i in range(300):
            t += rng.choice((0.0, 0.001, 0.05, 0.5, 3.0))
            side = rng.choice(("buy", "sell"))
            qty = Decimal(rng.choice(("0.5", "5", "25", "60", "150", "400")))
            q, px = self.order(tq, a, book, f"s{i}", side, qty, t)
            self.assertLessEqual(q, qty)
            self.assertGreaterEqual(q, 0)
            if q:
                lo, hi = (Decimal("100.02"), Decimal("100.03")) if side == "buy" else (Decimal("99.80"), Decimal("100.00"))
                self.assertTrue(lo <= px <= hi, (i, side, px))                               # inside the levels the limit allows
            sign = 1 if side == "buy" else -1
            inv += sign * q
            cash -= sign * q * px
            for s_, p_ in (("bid", 100.0), ("bid", 99.99), ("bid", 99.8), ("ask", 100.02), ("ask", 100.03)):
                m = a.own_ledger.missing(s_, p_, t)
                self.assertGreaterEqual(m, -1e-9)
            self.assertLessEqual(cash + inv * self.MID, Decimal("1e-12"))                     # marked at the static mid: never a profit
        self.assertEqual(self.real_book(book), before)
        degraded = ImpactOverlay(ImpactConfig(level=3, permanent_fraction=0.5, tau_s=10.0, cross_bybit_to_binance=0.0, cross_binance_to_bybit=0.0), TICKS)
        for i in range(200):
            degraded.add_order("bybit", float(i), "buy" if i % 3 else "sell", 1.0, peak_bps=float(rng.random() * 5))
            self.assertEqual(degraded.shift_bps("binance", float(i) + 0.5), 0.0)              # no cross response: the other venue never moves
        self.assertIsNone(ImpactOverlay(ImpactConfig(level=3, form="depth", tau_s=10.0), TICKS).add_order("bybit", 0.0, "buy", 1.0))    # no depth_k: no peak, no shift, no error


class Level3ConsumptionFrame(unittest.TestCase):
    """Order 30 Nov, A1 (impact audit R-1): Level 3 must not sell the same liquidity more than once. Three states kept apart: (1) the raw market book, as the venue reported it; (2) the shifted
    execution view, the prices the overlay moves; (3) our consumed liquidity, what we took and the venue has not genuinely refilled. Changing or reverting the shift never resets (3); only a market
    event adds, changes or removes external liquidity. SYNTHETIC books, tests only (Level 3 stays refused at startup: refuse_unsafe_impact).
    Cause found (30 Nov, scratch diagnostic before the fix): the walk ran on a shifted COPY of the book, so each withheld take was keyed by the price of the frame it was walked in, and the next walk's
    refresh read a frame change as a market event: under shift -1 the take at 100.00 had no level there ("level gone": dropped); under shift +1 the key fell on another real level; and a real book
    with more than one snapshot has another marker than the copy's (1, 0), so every frame switch released every take (counted as a B-2 snapshot release)."""

    def setUp(self):
        from crypto_stat_arb.models import MarketEvent, Side
        self.MarketEvent, self.Side = MarketEvent, Side
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import test_queue_adapter as tq
        self.tq = tq

    def build(self, tick=0.01):
        a = self.tq.adapter()
        a.view_book = None
        a.tick_size = tick
        a.impact = ImpactOverlay(ImpactConfig(level=3), {"bybit": tick, "binance": tick})
        return a

    def ioc(self, a, book, oid, side, qty, limit, ts_s, shift):
        """An IOC at `limit` (a price in the frame the strategy sees: the shifted one) sent while the overlay holds `shift` whole ticks; (filled, average price in the shifted frame)."""
        from crypto_stat_arb.execution import CanonicalOrderRequest, OrderAction, OrderType, TimeInForce
        a.impact.applied_ticks[a.feed_venue] = shift
        r = CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id=oid, parent_opportunity_id="op", parent_order_id="p" + oid, instrument_id=self.tq.INSTR, venue=self.tq.VENUE,
                                         side=self.Side.BUY if side == "buy" else self.Side.SELL, price=Decimal(limit), quantity=Decimal(qty), order_type=OrderType.LIMIT,
                                         time_in_force=TimeInForce.IOC, post_only=False, created_ts_ns=int(ts_s * 1e9))
        cb = a.handle(r, book)[-1]
        return cb.cumulative_filled_quantity, cb.average_price

    def left(self, a, book, side, prices):
        """What we may still take at each RAW price (state 1 minus state 3), read on the raw book."""
        s = self.Side.BUY if side == "buy" else self.Side.SELL
        return [a.available(book, s, Decimal(p)) for p in prices]

    def delta(self, book, seq, bids=(), asks=()):
        book.apply(self.MarketEvent.from_dict({"event_type": "BOOK_DELTA", "venue": self.tq.VENUE, "instrument_id": self.tq.INSTR, "exchange_ts_ns": seq * 10**9, "receive_ts_ns": seq * 10**9,
                                               "sequence": seq, "bids": [list(x) for x in bids], "asks": [list(x) for x in asks]}))

    def test_order_example_buy_080_then_shift_down_and_back(self):
        """The order's exact case: asks 100,000 x 0.50, 100,001 x 0.80, 100,002 x 1.50; buy 0.80: 0.50 at 100,000 and 0.30 at 100,001; after: 0, 0.50, 1.50. Then shift -1 tick and back to 0,
        with an order under each shift (the refresh runs only inside a walk): 100,000 stays at 0 until a market event adds to it."""
        a = self.build(tick=1.0)
        book = self.tq.core_book([["99999", "5"]], [["100000", "0.50"], ["100001", "0.80"], ["100002", "1.50"]])
        asks = ("100000", "100001", "100002")
        q, px = self.ioc(a, book, "b1", "buy", "0.80", "100010", 2.0, 0)
        self.assertEqual(q, Decimal("0.80"))
        self.assertEqual(px, (Decimal("0.50") * 100000 + Decimal("0.30") * 100001) / Decimal("0.80"))
        self.assertEqual(self.left(a, book, "buy", asks), [Decimal("0"), Decimal("0.50"), Decimal("1.50")])
        q, _ = self.ioc(a, book, "x1", "buy", "1", "99000", 3.0, -1)                          # under shift -1: an IOC that cannot fill, so the refresh runs in that frame
        self.assertEqual(q, 0)
        self.assertEqual(self.left(a, book, "buy", asks), [Decimal("0"), Decimal("0.50"), Decimal("1.50")])
        q, _ = self.ioc(a, book, "x2", "buy", "1", "99000", 4.0, 0)                           # back to shift 0
        self.assertEqual(self.left(a, book, "buy", asks), [Decimal("0"), Decimal("0.50"), Decimal("1.50")])
        q, px = self.ioc(a, book, "b2", "buy", "0.50", "100010", 5.0, 0)                      # the next buy starts at 100,001: 100,000 was taken and nothing refilled it
        self.assertEqual((q, px), (Decimal("0.50"), Decimal("100001")))
        self.delta(book, 2, asks=[("100000", "0.90")])                                          # a market event: 100,000 grows from 0.50 to 0.90 (0.40 of new size)
        self.assertEqual(self.left(a, book, "buy", asks)[0], Decimal("0.40"))

    def sells(self, shifts, real_book_snapshots=1, qty="50"):
        """50-lot IOC sells on bids 100.00 x 50, 99.99 x 100, 99.80 x 100, one per shift; the prices back in the raw frame, the B-2 releases counted, and what is left at each raw bid."""
        a = self.build()
        bids, asks = OwnConsumptionTakerWalk.BOOK
        book = self.tq.core_book(bids, asks)
        for n in range(1, real_book_snapshots):                                               # a real book that has seen more than one snapshot (its marker differs from a fresh copy's)
            book.apply(self.MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": self.tq.VENUE, "instrument_id": self.tq.INSTR, "exchange_ts_ns": (n + 1) * 10**9,
                                                   "receive_ts_ns": (n + 1) * 10**9, "sequence": n + 1, "bids": bids, "asks": asks}))
        out = []
        for i, k in enumerate(shifts):
            q, px = self.ioc(a, book, f"s{i}", "sell", qty, str(Decimal("99.70") + k * Decimal("0.01")), 10.0 + i, k)
            out.append((q, px - k * Decimal("0.01")))
        return out, a.release_stats["releases"], self.left(a, book, "sell", ("100.00", "99.99", "99.80"))

    def test_shifts_in_both_directions_and_back_never_sell_a_level_twice(self):
        control, _, left0 = self.sells([0, 0, 0, 0])
        self.assertEqual([p for _, p in control], [Decimal("100.00"), Decimal("99.99"), Decimal("99.99"), Decimal("99.80")])
        self.assertEqual(left0, [Decimal("0"), Decimal("0"), Decimal("50")])
        for shifts in ([0, -1, 0, 0], [0, 1, 0, 0], [-1, 0, -1, 0], [1, -1, 1, 0], [-1, -1, -1, -1], [2, -3, 0, 1]):
            got, releases, left = self.sells(shifts)
            self.assertEqual(got, control, shifts)                                            # the same raw levels and sizes as with no shift at all
            self.assertEqual(left, left0, shifts)
            self.assertEqual(releases, 0, shifts)

    def test_a_real_book_with_several_snapshots_keeps_our_takes_through_a_shift(self):
        control, _, left0 = self.sells([0, 0, 0, 0], real_book_snapshots=3)
        got, releases, left = self.sells([0, -1, 0, 1], real_book_snapshots=3)
        self.assertEqual((got, left, releases), (control, left0, 0))

    def test_buy_side_and_a_partial_fill_consume_exactly_what_was_executed(self):
        a = self.build()
        bids, asks = OwnConsumptionTakerWalk.BOOK                                             # asks 100.02 x 50, 100.03 x 100
        book = self.tq.core_book(bids, asks)
        q, px = self.ioc(a, book, "p1", "buy", "200", "100.02", 2.0, -1)                      # shifted frame: asks 100.01 x 50, 100.02 x 100; the cap 100.02 takes both: 150 of 200
        self.assertEqual(q, Decimal("150"))
        self.assertEqual(self.left(a, book, "buy", ("100.02", "100.03")), [Decimal("0"), Decimal("0")])
        q, _ = self.ioc(a, book, "p2", "buy", "10", "100.10", 3.0, 0)                        # nothing left on the ask side inside 100.10
        self.assertEqual(q, 0)
        self.delta(book, 2, asks=[("100.03", "130")])                                           # 30 of new size at 100.03
        q, px = self.ioc(a, book, "p3", "buy", "40", "100.11", 4.0, 1)                        # shifted frame +1: the 30 shows at 100.04
        self.assertEqual((q, px), (Decimal("30"), Decimal("100.04")))
        self.assertEqual(self.left(a, book, "buy", ("100.02", "100.03")), [Decimal("0"), Decimal("0")])

    def test_the_same_sequence_replayed_gives_the_same_fills(self):
        seq = [0, -1, 0, 1, -2, 0]
        self.assertEqual(self.sells(seq), self.sells(seq))
        self.assertEqual(self.sells(seq, qty="37"), self.sells(seq, qty="37"))

    def test_the_reported_price_is_the_shifted_one_the_view_shows(self):
        got = []
        a = self.build()
        book = self.tq.core_book(*OwnConsumptionTakerWalk.BOOK)
        for i, k in enumerate((-1, 0, 2)):
            got.append(self.ioc(a, book, f"r{i}", "sell", "50", "99.00", 2.0 + i, k))
        self.assertEqual(got, [(Decimal("50"), Decimal("99.99")), (Decimal("50"), Decimal("99.99")), (Decimal("50"), Decimal("100.01"))])     # raw 100.00, 99.99, 99.99 moved by -1, 0, +2 ticks


class OwnTakeClearingRule(unittest.TestCase):
    """Order 30 Nov, A2 (owner: "no count; prove the own-take clearing rule with fake-book tests"). The rule v1_18's session hedges run: the core adapter's withheld takes
    (DeterministicVenueAdapter._consume / _refresh, through QueueAwareVenueAdapter; no Level 3 here). `own_impact: overlay` (OrderBook.consume_overlay, cleared by ANY public update of the level)
    is used only by the old engine's TakerExecutor (backtester.py, REFERENCE profiles); nothing on the session runtime calls it.
    Each case: bids 100.00 x 50, 99.99 x 100; we sell 30 at 100.00 (published 50 when taken); then ONE market event at 100.00, then we read what is left at 100.00.
    These tests pin TODAY's rule; they are not a statement that it is right (see the results file, A2 proposal)."""
    setUp, build, delta = Level3ConsumptionFrame.setUp, Level3ConsumptionFrame.build, Level3ConsumptionFrame.delta     # the helpers only, not the other class's tests

    def taken_then(self, after_qty=None, snapshot=False, switch_off=False):
        a = self.build()
        a.impact = None
        if switch_off:
            a.release_withheld_on_snapshot = False
        book = self.tq.core_book([["100.00", "50"], ["99.99", "100"]], [["100.02", "50"]])
        q, px = self.sell30(a, book)
        self.assertEqual((q, px), (Decimal("30"), Decimal("100.00")))
        self.assertEqual(a.available(book, self.Side.SELL, Decimal("100.00")), Decimal("20"))       # straight after: 50 - 30
        if snapshot:
            book.apply(self.MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": self.tq.VENUE, "instrument_id": self.tq.INSTR, "exchange_ts_ns": 3 * 10**9, "receive_ts_ns": 3 * 10**9,
                                                   "sequence": 3, "bids": [["100.00", str(after_qty)], ["99.99", "100"]], "asks": [["100.02", "50"]]}))
        elif after_qty is not None:
            self.delta(book, 2, bids=[("100.00", str(after_qty))])
        return a.available(book, self.Side.SELL, Decimal("100.00")), a

    def sell30(self, a, book):
        from crypto_stat_arb.execution import CanonicalOrderRequest, OrderAction, OrderType, TimeInForce
        r = CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id="t", parent_opportunity_id="op", parent_order_id="pt", instrument_id=self.tq.INSTR, venue=self.tq.VENUE,
                                         side=self.Side.SELL, price=Decimal("99.90"), quantity=Decimal("30"), order_type=OrderType.LIMIT, time_in_force=TimeInForce.IOC, post_only=False,
                                         created_ts_ns=2 * 10**9)
        cb = a.handle(r, book)[-1]
        return cb.cumulative_filled_quantity, cb.average_price

    def test_same_size_keeps_the_whole_take(self):
        self.assertEqual(self.taken_then(50)[0], Decimal("20"))                                  # 50 shown again: the venue has not reflected us, 30 stay withheld

    def test_a_larger_size_is_new_size_on_top_of_our_take(self):
        self.assertEqual(self.taken_then(80)[0], Decimal("50"))                                  # 80 - 30: the 30 of growth is read as new sellers, our 30 stay withheld

    def test_a_smaller_size_is_read_as_reflecting_our_take(self):
        self.assertEqual(self.taken_then(40)[0], Decimal("20"))                                  # down 10: read as 10 of our 30 reflected, 20 still withheld: 40 - 20
        self.assertEqual(self.taken_then(20)[0], Decimal("20"))                                  # down 30: all of our take read as reflected, the take is dropped: 20 left
        self.assertEqual(self.taken_then(5)[0], Decimal("5"))                                    # down 45 (more than we took): dropped, 5 left

    def test_a_vanished_level_drops_the_take(self):
        left, a = self.taken_then(0)
        self.assertEqual(left, Decimal("0"))
        self.assertEqual(a._consumed, {})

    def test_a_snapshot_releases_the_take_by_default_and_keeps_it_with_the_switch_off(self):
        self.assertEqual(self.taken_then(50, snapshot=True)[0], Decimal("50"))                   # default (B-2, v1_18 today): released at once, 50 shown, 50 left
        self.assertEqual(self.taken_then(50, snapshot=True, switch_off=True)[0], Decimal("20"))  # own_take_snapshot_release false: kept, the ordinary rule applies
        self.assertEqual(self.taken_then(40, snapshot=True, switch_off=True)[0], Decimal("20"))  # ... and a smaller size in the snapshot is read as before

    def test_the_view_overlay_rule_clears_on_any_update_but_is_not_on_the_session_path(self):
        from crypto_stat_arb.simulation.order_book import OrderBook
        ob = OrderBook("bybit", "SOLUSDT", "absolute", own_overlay=True)
        ob.apply_snapshot([[100.00, 50.0], [99.99, 100.0]], [[100.02, 50.0]], 1.0)
        ob.consume_overlay("bid", 30.0, 99.90, 2.0)
        self.assertAlmostEqual(ob.overlay_bid.get(100.0, 0.0), 30.0)
        ob.apply_delta("bid", 100.00, 50.0, "modify", 3.0)                                       # the same size again: the overlay entry is still cleared
        self.assertNotIn(100.0, ob.overlay_bid)
        import inspect
        from crypto_stat_arb.simulation import queue_adapter
        self.assertNotIn("consume_overlay", inspect.getsource(queue_adapter))                    # the session runtime's venue adapter never writes the view overlay


class OwnTakeThroughResync(unittest.TestCase):
    """Order 30 Nov, A3: a restored historical snapshot or a resync must not bring back what our simulated hedge took. Built as the B-2 switch (own_take_snapshot_release false; OFF by default,
    so v1_18 is unchanged). Here: take, a sequence gap (the book stops being valid), a recovery snapshot that cannot reflect our simulated take (a resync), then a later plain snapshot.
    Record: no snapshot fell near the C4 hedges of 30 Oct, so this did not affect them; it stays a stress case for larger orders and more frequent hedging."""
    setUp, build, delta = Level3ConsumptionFrame.setUp, Level3ConsumptionFrame.build, Level3ConsumptionFrame.delta
    sell30 = OwnTakeClearingRule.sell30

    def snapshot(self, book, seq):
        book.apply(self.MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": self.tq.VENUE, "instrument_id": self.tq.INSTR, "exchange_ts_ns": seq * 10**9, "receive_ts_ns": seq * 10**9,
                                               "sequence": seq, "bids": [["100.00", "50"], ["99.99", "100"]], "asks": [["100.02", "50"]]}))

    def run_case(self, switch_off):
        a = self.build()
        a.impact = None
        a.release_withheld_on_snapshot = not switch_off
        book = self.tq.core_book([["100.00", "50"], ["99.99", "100"]], [["100.02", "50"]])
        self.assertEqual(self.sell30(a, book), (Decimal("30"), Decimal("100.00")))
        left = [a.available(book, self.Side.SELL, Decimal("100.00"))]
        self.delta(book, 5, bids=[("99.99", "90")])                                            # sequence 1 -> 5: a gap, the delta is held back, the book is not valid
        gap = (book.stats.gaps, book.state.value)
        self.snapshot(book, 6)                                                                  # the recovery snapshot (a resync): the same historical 50 at 100.00
        left.append(a.available(book, self.Side.SELL, Decimal("100.00")))
        resync = (book.stats.snapshots, book.stats.resyncs)
        self.snapshot(book, 7)                                                                  # another plain snapshot, still the historical 50
        left.append(a.available(book, self.Side.SELL, Decimal("100.00")))
        return left, gap, resync, a.release_stats["takes_released"]

    def test_with_the_switch_off_the_take_stays_consumed_through_gap_resync_and_snapshot(self):
        left, gap, resync, released = self.run_case(switch_off=True)
        self.assertEqual(gap[0], 1)
        self.assertEqual(resync, (2, 1))                                                        # the recovery snapshot counted as a resync
        self.assertEqual(left, [Decimal("20"), Decimal("20"), Decimal("20")])                  # 50 - 30 throughout: nothing came back
        self.assertEqual(released, 0)

    def test_the_default_releases_it_at_the_resync_today(self):
        left, _gap, _resync, released = self.run_case(switch_off=False)
        self.assertEqual(left, [Decimal("20"), Decimal("50"), Decimal("50")])                  # v1_18 today (B-2): the resync brings our 30 back at once
        self.assertEqual(released, 1)


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class OneMarketState(unittest.TestCase):
    """Order 30 Nov A5, built 1 Dec (owner: "go ahead"; impact.one_market_state; since 2 Dec ON by default under level 3, which Part D allows through --impact). The Level 3 shift is applied ONCE, in the session's core books:
    the strategy's view, the eligibility policy, the OMS hedge cap, PostOnly, valuation at book mids and the gates all read raw + shift; the venue's fill walk reads a raw copy (A1: our withheld
    takes stay keyed by raw prices). The shift is timed by exchange time (receive time, counted, before the clock aligner has a sample; owner 1 Dec) and our own shift is visible from the fill's
    arrival (Q-T1 kept at 0, owner 1 Dec). Each core book's last_event_id carries the shift it was read with (the market-data version every decision records)."""
    run_replay = ReplayOverlay.run_replay
    BIG = ReplayOverlay.BIG

    def one_state(self, **kw):
        return ImpactConfig(one_market_state=True, cross_bybit_to_binance=0.0, cross_binance_to_bybit=0.0, **{**self.BIG, **kw})

    def test_the_switch_defaults_on_under_level_3_and_an_explicit_false_is_kept(self):
        """Owner 2 Dec (R-2): an absent key means ON under level 3 and off at every other level; an explicit true or false is kept."""
        self.assertTrue(ImpactConfig(level=3).one_market_state)
        self.assertEqual([ImpactConfig(level=n).one_market_state for n in (0, 1, 2)], [False, False, False])
        self.assertFalse(ImpactConfig(level=3, one_market_state=False).one_market_state)
        off, _ = self.run_replay(ImpactConfig(one_market_state=False, cross_bybit_to_binance=0.0, cross_binance_to_bybit=0.0, **self.BIG))
        self.assertIsNone(off.raw_books)
        self.assertIsNone(off.feeder.raw_books)
        on, _ = self.run_replay(ImpactConfig(cross_bybit_to_binance=0.0, cross_binance_to_bybit=0.0, **self.BIG))
        self.assertIsNotNone(on.raw_books)

    def test_core_books_carry_the_same_shift_as_the_view_while_the_raw_copy_does_not(self):
        on, _ = self.run_replay(self.one_state())
        k = on.impact.applied_ticks["binance"]
        self.assertLess(k, 0)
        dp = Decimal(repr(round(k * on.ticks["binance"], 12)))
        core, raw, view = on.session.books[("BINANCE", on.instrument_id)], on.raw_books[("BINANCE", on.instrument_id)], on.views["binance"]
        self.assertEqual(core.best_bid, raw.best_bid + dp)
        self.assertEqual(core.best_ask, raw.best_ask + dp)
        self.assertAlmostEqual(float(core.best_bid), view.best_bid, places=6)                  # the strategy's view and the core book agree (until 1 Dec: the core book was raw)
        self.assertIn("|shift", core.last_event_id)
        self.assertEqual(on.impact.applied_ticks["bybit"], 0)
        self.assertEqual(on.session.books[("BYBIT", on.instrument_id)].best_bid, on.raw_books[("BYBIT", on.instrument_id)].best_bid)

    def test_after_every_book_event_core_view_and_raw_agree_on_the_shift(self):
        on, _ = None, None
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay
        profile = load_profile("perp_perp_maker_taker_v1_9")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_a5")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        cfg.impact = self.one_state()
        on = SessionReplay(cfg, profile, stream=stream())
        inner, checked, shifted = on.feeder.on_book, [], []
        def spy(event, **kw):
            out = inner(event, **kw)
            key = (event.venue, event.instrument_id)
            core, raw = on.session.books[key], on.raw_books[key]
            if core.bids and raw.bids and core.asks and raw.asks:
                fv = on._feed_venue(event.venue)
                dp = Decimal(repr(round(on.impact.applied_ticks[fv] * on.ticks[fv], 12)))
                self.assertEqual((core.best_bid, core.best_ask), (raw.best_bid + dp, raw.best_ask + dp), event.event_id)
                if on.views[fv].ready:
                    self.assertAlmostEqual(float(core.best_bid), on.views[fv].best_bid, places=6)
                checked.append(1)
                if dp:
                    shifted.append(1)
            return out
        on.feeder.on_book = spy
        on.run()
        self.assertGreater(len(checked), 0)
        self.assertGreater(len(shifted), 0)                                                     # the check ran while a shift was on

    def test_the_hedge_cap_postonly_and_the_fill_read_one_frame(self):
        """The order's case: raw best ask 100, shift +1 tick: the core book (what the strategy, the cap and PostOnly read) shows 101; a buy priced at 101 fills at 101; the take is withheld at
        the RAW 100; a post-only buy at 101 is refused (it would cross the 101 the venue shows)."""
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import test_queue_adapter as tq
        from crypto_stat_arb.execution import CanonicalOrderRequest, OrderAction, OrderType, TimeInForce
        from crypto_stat_arb.models import Side
        a = tq.adapter()
        a.view_book = None
        a.tick_size = 1.0
        a.impact = ImpactOverlay(ImpactConfig(level=3, one_market_state=True), {"bybit": 1.0, "binance": 1.0})
        a.impact.applied_ticks[a.feed_venue] = +1
        raw = tq.core_book([["99", "10"]], [["100", "10"], ["101", "10"]])
        core = tq.core_book([["100", "10"]], [["101", "10"], ["102", "10"]])                    # the session's book: raw + 1 tick
        a.raw_books = {(core.venue, core.instrument_id): raw}
        def send(oid, side, price, tif=TimeInForce.IOC, post_only=False):
            r = CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id=oid, parent_opportunity_id="op", parent_order_id="p" + oid, instrument_id=tq.INSTR, venue=tq.VENUE,
                                             side=Side.BUY if side == "buy" else Side.SELL, price=Decimal(price), quantity=Decimal("1"), order_type=OrderType.LIMIT,
                                             time_in_force=tif, post_only=post_only, created_ts_ns=2 * 10**9)
            return r
        cb = a.handle(send("b", "buy", str(core.best_ask)), core)[-1]                          # the strategy and the cap price at the ask they see: 101
        self.assertEqual((cb.cumulative_filled_quantity, cb.average_price), (Decimal("1"), Decimal("101")))
        self.assertEqual(a.available(raw, Side.BUY, Decimal("100")), Decimal("9"))             # withheld at the raw price
        self.assertEqual(a._place_check(send("q", "buy", "101", TimeInForce.GTC, True), core).reason, "postonly_would_take_liquidity")
        self.assertIsNone(a._place_check(send("q2", "buy", "100", TimeInForce.GTC, True), core))

    def test_the_shift_is_timed_by_exchange_time_with_a_counted_receive_time_fallback(self):
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay
        profile = load_profile("perp_perp_maker_taker_v1_9")
        def build(one_state):
            cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_a5t")
            cfg.impact = ImpactConfig(**{**self.BIG, "one_market_state": one_state, "cross_bybit_to_binance": 0.0, "cross_binance_to_bybit": 0.0})
            r = SessionReplay(cfg, profile, stream=stream())
            r.views["binance"].apply_snapshot([[100.0, 10.0]], [[100.1, 10.0]], 9.0)
            r.impact.add_order("binance", 10.0, "sell", 1.0, peak_bps=10.0)                    # our sell arrived at 10.0 (host clock)
            return r
        on = build(True)
        self.assertEqual(on._impact_sync("binance", 10.5, 9.9), 0.0)                           # received after our order, executed at the exchange BEFORE it: not shifted
        self.assertLess(on._impact_sync("binance", 10.6, 10.2), 0.0)                           # executed after it: shifted
        self.assertEqual(on.impact_timing["exchange_time"], 2)
        on2 = build(True)
        self.assertLess(on2._impact_sync("binance", 10.5, None), 0.0)                          # no clock sample yet: receive time, counted
        self.assertEqual(on2.impact_timing["receive_time_fallback"], 1)
        off = build(False)
        self.assertLess(off._impact_sync("binance", 10.5, 9.9), 0.0)                           # switch off (today, R-3): receive time, so it is shifted


class StrategyAndVenueSeeOneMarket(unittest.TestCase):
    """Order 30 Nov, A5 (impact audit R-2): with Level 3 the strategy, the hedge cap and PostOnly read the RAW core book (session.books), while the simulated venue fills on the SHIFTED frame.
    The order's case: raw best ask 100, shifted ask 101 (one tick up after our own buying); the strategy prices its hedge limit at 100 from what it sees. SYNTHETIC; tests only. The two
    expectedFailure tests state the rule (the price the strategy acts on and the price the venue fills at are in one frame); the other tests pin what happens TODAY, by order type and side.
    Level 3 stays refused at startup, so no run reaches this. BUILT 1 Dec behind impact.one_market_state (OFF): these tests are the switch-OFF case (the adapter is given the raw core
    book), so the two rule tests stay expectedFailure here; OneMarketState has the same case with the switch on, where it holds."""
    setUp, build, ioc = Level3ConsumptionFrame.setUp, Level3ConsumptionFrame.build, Level3ConsumptionFrame.ioc

    def market(self):
        a = self.build(tick=1.0)
        book = self.tq.core_book([["99", "10"], ["98", "10"]], [["100", "10"], ["101", "10"]])      # raw: bid 99, ask 100
        return a, book

    def strategy_limits(self, book):
        return book.best_ask, book.best_bid                                                     # what the strategy and the OMS hedge cap read: the raw core book

    @unittest.expectedFailure
    def test_A5_a_buy_priced_at_the_ask_the_strategy_sees_fills_at_that_ask(self):
        a, book = self.market()
        ask, _ = self.strategy_limits(book)
        self.assertEqual(self.ioc(a, book, "b", "buy", "1", str(ask), 2.0, +1), (Decimal("1"), ask))       # TODAY: (0, 0): the IOC expires, the shifted ask is 101

    @unittest.expectedFailure
    def test_A5_a_sell_priced_at_the_bid_the_strategy_sees_fills_at_that_bid(self):
        a, book = self.market()
        _, bid = self.strategy_limits(book)
        self.assertEqual(self.ioc(a, book, "s", "sell", "1", str(bid), 2.0, +1), (Decimal("1"), bid))      # TODAY: fills at 100, a bid the strategy never saw

    def test_today_by_order_type_and_side(self):
        a, book = self.market()
        ask, bid = self.strategy_limits(book)
        self.assertEqual((ask, bid), (Decimal("100"), Decimal("99")))
        rows = {
            "IOC buy at the seen ask, shift +1": self.ioc(a, book, "1", "buy", "1", str(ask), 2.0, +1),     # expires: the shifted ask is 101
            "IOC sell at the seen bid, shift +1": self.ioc(a, book, "2", "sell", "1", str(bid), 3.0, +1),   # fills at 100: one tick better than the strategy expected
            "IOC buy at the seen ask, shift -1": self.ioc(a, book, "3", "buy", "1", str(ask), 4.0, -1),     # fills at 99: one tick better
            "IOC sell at the seen bid, shift -1": self.ioc(a, book, "4", "sell", "1", str(bid), 5.0, -1),   # expires: the shifted bid is 98
        }
        self.assertEqual(rows, {
            "IOC buy at the seen ask, shift +1": (Decimal("0"), Decimal("0")),
            "IOC sell at the seen bid, shift +1": (Decimal("1"), Decimal("100")),
            "IOC buy at the seen ask, shift -1": (Decimal("1"), Decimal("99")),
            "IOC sell at the seen bid, shift -1": (Decimal("0"), Decimal("0")),
        })

    def test_today_a_market_order_fills_at_the_shifted_touch(self):
        from crypto_stat_arb.execution import CanonicalOrderRequest, OrderAction, OrderType, TimeInForce
        a, book = self.market()
        a.impact.applied_ticks[a.feed_venue] = +1
        r = CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id="m", parent_opportunity_id="op", parent_order_id="pm", instrument_id=self.tq.INSTR, venue=self.tq.VENUE,
                                         side=self.Side.BUY, price=None, quantity=Decimal("1"), order_type=OrderType.MARKET, time_in_force=TimeInForce.IOC, post_only=False,
                                         created_ts_ns=2 * 10**9)
        cb = a.handle(r, book)[-1]
        self.assertEqual((cb.cumulative_filled_quantity, cb.average_price), (Decimal("1"), Decimal("101")))     # the strategy saw 100

    def test_today_post_only_is_judged_on_the_raw_book(self):
        from crypto_stat_arb.execution import CanonicalOrderRequest, OrderAction, OrderType, TimeInForce
        a, book = self.market()
        a.impact.applied_ticks[a.feed_venue] = +1
        r = CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id="q", parent_opportunity_id="op", parent_order_id="pq", instrument_id=self.tq.INSTR, venue=self.tq.VENUE,
                                         side=self.Side.SELL, price=Decimal("99"), quantity=Decimal("1"), order_type=OrderType.LIMIT, time_in_force=TimeInForce.GTC, post_only=True,
                                         created_ts_ns=2 * 10**9)
        self.assertEqual(a._place_check(r, book).reason, "postonly_would_take_liquidity")      # a sell post-only at 99 crosses the RAW bid 99; on the shifted book (bid 100) it would cross too
        r2 = dataclasses.replace(r, price=Decimal("100"), order_id="q2")
        self.assertIsNone(a._place_check(r2, book))                                             # 100 passes on the raw book (ask 100), though the shifted bid is 100: it would rest crossed in the shifted queue view


class RoundTripMoney(unittest.TestCase):
    """Order 30 Nov, A7: round trips through the venue simulator's taker walk (QueueAwareVenueAdapter, the session runtime's adapter) BOOKED in the core Ledger, with inventory, cash, fees, funding
    and realised P&L asserted at the end of each, and the ledger checked against the execution records (the callbacks). SYNTHETIC book: bids 100.00 x 50, 99.99 x 100, 99.80 x 100; asks
    100.02 x 50, 100.03 x 100. Taker fee 1.7 bps (v1_18's ASSUMED Binance VIP9 rate). Not covered here (covered elsewhere or not at all, see the results file): the risk engine's position
    limit (tests/test_pending_exposure_limits.py and the risk tests); the cross-venue response (ValidationScenarios test_7)."""
    setUp, build, ioc, delta = Level3ConsumptionFrame.setUp, Level3ConsumptionFrame.build, Level3ConsumptionFrame.ioc, Level3ConsumptionFrame.delta
    FEE_BPS = Decimal("1.7")
    INSTR = "SOL-USDT-PERP"

    def harness(self, level3=False):
        from crypto_stat_arb.ledger import Ledger
        a = self.build()
        if not level3:
            a.impact = None
        return a, self.tq.core_book(*OwnConsumptionTakerWalk.BOOK), Ledger(), []

    def trade(self, h, oid, side, qty, limit, ts_s, shift=0, parent=None):
        """One IOC through the adapter, booked in the ledger as the OMS books a fill (ChildOrder with the callback's cumulative quantity and average price, fee = notional x fee bps)."""
        from crypto_stat_arb.execution import CanonicalOrderRequest, OrderAction, OrderType, TimeInForce
        from crypto_stat_arb.models import ChildOrder
        a, book, ledger, records = h
        if a.impact is not None:
            a.impact.applied_ticks[a.feed_venue] = shift
        r = CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id=oid, parent_opportunity_id="op", parent_order_id=parent or "p" + oid, instrument_id=self.tq.INSTR, venue=self.tq.VENUE,
                                         side=self.Side.BUY if side == "buy" else self.Side.SELL, price=Decimal(limit), quantity=Decimal(qty), order_type=OrderType.LIMIT,
                                         time_in_force=TimeInForce.IOC, post_only=False, created_ts_ns=int(ts_s * 1e9))
        cb = a.handle(r, book)[-1]
        q, px = cb.cumulative_filled_quantity, cb.average_price
        records.append((side, q, px))
        if q:
            fee = q * px * self.FEE_BPS / Decimal(10_000)
            ledger.apply_fill(ChildOrder(order_id=oid, parent_id=r.parent_order_id, opportunity_id="op", venue=self.tq.VENUE, instrument_id=self.tq.INSTR, side=r.side, quantity=Decimal(qty),
                                         limit_price=Decimal(limit), filled_quantity=q, average_price=px, fee=fee, fee_source="ASSUMED", liquidity="TAKER"), int(ts_s * 1e9))
        return q, px

    def funding(self, h, ts_s, rate, mark):
        from crypto_stat_arb.economics import EconomicEvent, EconomicEventType, Posting
        a, book, ledger, _ = h
        position = ledger.positions.get((self.tq.VENUE, self.tq.INSTR), Decimal("0"))
        amount = -position * Decimal(mark) * Decimal(rate)
        ledger.apply_funding(EconomicEvent(event_type=EconomicEventType.FUNDING, idempotency_key=f"funding|test|{ts_s}", ts_ns=int(ts_s * 1e9), effective_ts_ns=int(ts_s * 1e9),
                                           postings=(Posting(self.tq.VENUE, "main", "USDT", amount),), venue=self.tq.VENUE, instrument_id=self.tq.INSTR,
                                           reporting_value=amount, valuation_price=Decimal(mark), valuation_source="test"))
        return amount

    def check_money(self, h, mark="100.01", funding=Decimal("0")):
        """The ledger against the execution records: position = signed filled quantity; cash = sell notional - buy notional - fees + funding; fees = sum of fee; realised P&L of a flat book =
        sell notional - buy notional; equity = realised + unrealised - fees + funding."""
        a, book, ledger, records = h
        buys = [(q, p) for s, q, p in records if s == "buy" and q]
        sells = [(q, p) for s, q, p in records if s == "sell" and q]
        bq, bn = sum((q for q, _ in buys), Decimal("0")), sum((q * p for q, p in buys), Decimal("0"))
        sq, sn = sum((q for q, _ in sells), Decimal("0")), sum((q * p for q, p in sells), Decimal("0"))
        fees = (bn + sn) * self.FEE_BPS / Decimal(10_000)
        state = ledger.recalculate_account_state(mark_prices={(self.tq.VENUE, self.tq.INSTR): Decimal(mark)})
        row = state["venues"][self.tq.VENUE]
        tol = Decimal("1e-18")
        self.assertEqual(ledger.positions.get((self.tq.VENUE, self.tq.INSTR), Decimal("0")), bq - sq)
        self.assertAlmostEqual(Decimal(row["cash_delta"]), sn - bn - fees + funding, delta=tol)
        self.assertAlmostEqual(Decimal(row["fees"]), fees, delta=tol)
        self.assertAlmostEqual(Decimal(row["funding"]), funding, delta=tol)
        if bq == sq:
            self.assertAlmostEqual(Decimal(row["realized_pnl"]), sn - bn, delta=tol)
            self.assertEqual(Decimal(row["unrealized_pnl"]), 0)
        self.assertAlmostEqual(Decimal(row["equity"]), Decimal(row["realized_pnl"]) + Decimal(row["unrealized_pnl"]) - Decimal(row["fees"]) + Decimal(row["funding"]), delta=tol)
        return row

    def test_buy_then_sell_with_a_funding_settlement_in_between(self):
        h = self.harness()
        self.assertEqual(self.trade(h, "b", "buy", "60", "100.10", 2.0), (Decimal("60"), (50 * Decimal("100.02") + 10 * Decimal("100.03")) / 60))
        paid = self.funding(h, 3.0, "0.0001", "100.01")                                            # long 60 at a positive rate pays: -60 x 100.01 x 0.0001
        self.assertEqual(paid, Decimal("-0.600060"))
        self.assertEqual(self.trade(h, "s", "sell", "60", "99.90", 4.0), (Decimal("60"), (50 * Decimal("100.00") + 10 * Decimal("99.99")) / 60))
        row = self.check_money(h, funding=paid)
        self.assertLess(Decimal(row["equity"]), 0)                                                   # a round trip on a static book loses the spread, the walk, the fees and the funding

    def test_sell_then_buy_stays_inside_a_position_limit_of_60(self):
        h = self.harness()
        limit, path = Decimal("60"), []
        for oid, side, qty, cap in (("s1", "sell", "40", "99.90"), ("s2", "sell", "20", "99.90"), ("b1", "buy", "60", "100.10")):
            self.trade(h, oid, side, qty, cap, 2.0 + len(path))
            path.append(h[2].positions.get((self.tq.VENUE, self.tq.INSTR), Decimal("0")))
        self.assertEqual(path, [Decimal("-40"), Decimal("-60"), Decimal("0")])
        self.assertTrue(all(abs(p) <= limit for p in path))
        self.check_money(h)

    def test_a_partial_fill_moves_only_the_executed_quantity(self):
        h = self.harness()
        q, px = self.trade(h, "p", "buy", "200", "100.02", 2.0)                                   # only 50 inside the cap
        self.assertEqual((q, px), (Decimal("50"), Decimal("100.02")))
        row = self.check_money(h)
        self.assertEqual(Decimal(row["cash_delta"]), -(50 * Decimal("100.02")) * (1 + self.FEE_BPS / Decimal(10_000)))
        self.assertEqual(h[2].positions[(self.tq.VENUE, self.tq.INSTR)], Decimal("50"))

    def test_two_parent_orders_at_the_same_instant_cannot_use_the_same_liquidity(self):
        h = self.harness()
        first = self.trade(h, "x", "buy", "50", "100.02", 2.0, parent="parentA")
        second = self.trade(h, "y", "buy", "50", "100.02", 2.0, parent="parentB")                 # the same nanosecond, another parent
        self.assertEqual((first, second), ((Decimal("50"), Decimal("100.02")), (Decimal("0"), Decimal("0"))))
        self.check_money(h)

    def test_liquidity_comes_back_only_by_a_market_event(self):
        h = self.harness()
        self.trade(h, "b1", "buy", "50", "100.02", 2.0)
        self.assertEqual(self.trade(h, "b2", "buy", "10", "100.02", 3.0), (Decimal("0"), Decimal("0")))      # nothing refilled it: no fill
        self.delta(h[1], 2, asks=[("100.02", "70")])                                                           # a market event: 20 of new size
        self.assertEqual(self.trade(h, "b3", "buy", "30", "100.02", 4.0), (Decimal("20"), Decimal("100.02")))
        self.check_money(h)

    def test_level3_round_trip_money_does_not_depend_on_shift_changes(self):
        """A1 in money terms: the same sells under shifts 0, -1, 0 and with no shift give the same position, cash, fees and P&L (in the raw frame). Fails if the double sale returns.
        Cross-venue values used: 0 and 0 (ImpactConfig(level=3) defaults; one venue only, so the cross rule cannot enter). The cross-venue cases are test_level3_buy_then_reverse_*."""
        def run(shifts):
            h = self.harness(level3=True)
            for i, k in enumerate(shifts):
                self.trade(h, f"s{i}", "sell", "50", str(Decimal("99.70") + k * Decimal("0.01")), 2.0 + i, shift=k)
            h[3][:] = [(s, q, p - k * Decimal("0.01")) for (s, q, p), k in zip(h[3], shifts)]             # the records back in the raw frame
            return h
        flat, moved = run([0, 0, 0]), run([0, -1, 0])
        self.assertEqual(flat[3], moved[3])
        self.assertEqual(flat[2].positions, moved[2].positions)
        self.check_money(flat)

    def reverse_round_trip(self, cross_bb, cross_bn, buy_venue, sell_venue):
        """Owner 2 Dec, step 1c: buy 30 SOL on one venue, reverse it 1 s later on `sell_venue`, both through the session runtime's taker walk with ONE level-3 overlay (fixed peak 20 bps, phi = 1, so
        the shift does not decay). Both books: bids 100.00 x 50, 99.99 x 100, 99.80 x 100; asks 100.02 x 50, 100.03 x 100; taker fee 1.7 bps. The buy takes 30 of the 50 at the touch, so B2's
        depletion is 0. Returns (buy price, sell price, round-trip P&L in USDT after fees)."""
        from crypto_stat_arb.execution import CanonicalOrderRequest, OrderAction, OrderType, TimeInForce
        from crypto_stat_arb.models import MarketEvent
        from crypto_stat_arb.orderbook import OrderBook
        from crypto_stat_arb.simulation.fill_engine import MakerConfig, MakerExecutor
        from crypto_stat_arb.simulation.queue_adapter import QueueAwareVenueAdapter
        from new_backtest.fill_model import EmpiricalFillModel
        overlay = ImpactOverlay(ImpactConfig(level=3, permanent_fraction=1.0, cross_bybit_to_binance=cross_bb, cross_binance_to_bybit=cross_bn), {"bybit": 0.01, "binance": 0.01},
                                model=_PeakStub(20.0))
        bids, asks = OwnConsumptionTakerWalk.BOOK
        venues = {}
        for v in ("BYBIT", "BINANCE"):
            a = QueueAwareVenueAdapter(v, MakerExecutor(EmpiricalFillModel(), MakerConfig(fill_evidence="trade_confirm")), tick_size=0.01, maker_fee_bps=-0.5, pair="SOLUSDT")
            a.view_book, a.impact = None, overlay
            book = OrderBook(v, self.INSTR)
            book.apply(MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": v, "instrument_id": self.INSTR, "exchange_ts_ns": 10**9, "receive_ts_ns": 10**9, "sequence": 1,
                                              "bids": bids, "asks": asks}))
            venues[v] = (a, book)

        def ioc(v, side, limit, ts):
            a, book = venues[v]
            overlay.applied_ticks[a.feed_venue] = overlay.shift_ticks(a.feed_venue, ts, 100.01)       # what the replay's driver sets at each event
            r = CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id=f"{v}{side}", parent_opportunity_id="op", parent_order_id=f"p{v}{side}", instrument_id=self.INSTR, venue=v,
                                             side=self.Side.BUY if side == "buy" else self.Side.SELL, price=Decimal(limit), quantity=Decimal("30"), order_type=OrderType.LIMIT,
                                             time_in_force=TimeInForce.IOC, post_only=False, created_ts_ns=int(ts * 1e9))
            cb = a.handle(r, book)[-1]
            self.assertEqual(cb.cumulative_filled_quantity, Decimal("30"))
            return cb.average_price
        buy = ioc(buy_venue, "buy", "100.50", 2.0)
        sell = ioc(sell_venue, "sell", "99.50", 3.0)
        pnl = Decimal("30") * (sell - buy) - Decimal("30") * (buy + sell) * self.FEE_BPS / Decimal(10_000)
        return buy, sell, pnl

    def test_level3_buy_then_reverse_at_cross_zero_and_at_the_fitted_values(self):
        """Owner 2 Dec, step 1c. Cross-venue values used: 0 / 0 and the fitted 0.78 (Bybit -> Binance) / 0.22 (Binance -> Bybit), which are OBSERVATIONAL (same-moment co-movement), not our causal
        effect. The 20 bps peak at 100.01 is 20 ticks on the venue we bought on; the other venue moves by cross x 20 bps: 0.78 -> 15.6 bps = 16 ticks, 0.22 -> 4.4 bps = 4 ticks.
        Round-trip P&L of 30 SOL (USDT, after 1.7 bps taker fees on both legs), SYNTHETIC, no run:
          reverse on the same venue (either cross)        sell 100.20: 30 x 0.18 - 1.021122 fees = +4.378878
          Bybit buy, Binance sell, cross 0                sell 100.00: 30 x -0.02 - 1.020102 fees = -1.620102
          Bybit buy, Binance sell, cross 0.78             sell 100.16: 30 x 0.14 - 1.020918 fees = +3.179082
          Binance buy, Bybit sell, cross 0                sell 100.00: -1.620102
          Binance buy, Bybit sell, cross 0.22             sell 100.04: 30 x 0.02 - 1.020306 fees = -0.420306
        The cross value alone moves the cross-venue round trip by 30 x 16 ticks = 4.80 USDT (0.78) and 30 x 4 ticks = 1.20 USDT (0.22): an assumed, not a measured, effect of our trade."""
        fee = lambda b, s: Decimal("30") * (b + s) * Decimal("1.7") / Decimal(10_000)
        cases = {("same", 0.0, 0.0): ("BYBIT", "BYBIT", "100.20"), ("same", 0.78, 0.22): ("BYBIT", "BYBIT", "100.20"),
                 ("bb->bn", 0.0, 0.0): ("BYBIT", "BINANCE", "100.00"), ("bb->bn", 0.78, 0.22): ("BYBIT", "BINANCE", "100.16"),
                 ("bn->bb", 0.0, 0.0): ("BINANCE", "BYBIT", "100.00"), ("bn->bb", 0.78, 0.22): ("BINANCE", "BYBIT", "100.04")}
        for (name, k1, k2), (bv, sv, sell_expected) in cases.items():
            buy, sell, pnl = self.reverse_round_trip(k1, k2, bv, sv)
            self.assertEqual(buy, Decimal("100.02"), (name, k1))
            self.assertEqual(sell, Decimal(sell_expected), (name, k1))
            self.assertEqual(pnl, Decimal("30") * (sell - buy) - fee(buy, sell), (name, k1))
        self.assertEqual(self.reverse_round_trip(0.78, 0.22, "BYBIT", "BINANCE")[2], Decimal("3.179082"))
        self.assertEqual(self.reverse_round_trip(0.0, 0.0, "BYBIT", "BINANCE")[2], Decimal("-1.620102"))
        self.assertEqual(self.reverse_round_trip(0.78, 0.22, "BINANCE", "BYBIT")[2], Decimal("-0.420306"))
        self.assertEqual(self.reverse_round_trip(0.0, 0.0, "BYBIT", "BYBIT")[2], Decimal("4.378878"))


class OwnTakeProvablyGone(unittest.TestCase):
    """A2 option 2 (owner, 1 Dec; switch own_take_release: provably_gone, OFF in every profile, so v1_18 is unchanged). Per venue, side and price: what we may take = max(0, recorded size -
    our outstanding take); size above the recorded level counts as new and adds on top. A take is released ONLY when the original orders are provably gone: a trade THROUGH the price, or the level
    shows zero while the same side still shows a deeper level (it emptied; it did not leave the captured window). NOT a release: a size drop, a trade AT the price, a level leaving the window,
    a snapshot, a resync after a gap. The execution walk only (the decision books are a separate owner item). Fake books: bids 100.00 x 50, 99.99 x 100; we sell 30 at 100.00."""
    setUp, build, delta = Level3ConsumptionFrame.setUp, Level3ConsumptionFrame.build, Level3ConsumptionFrame.delta
    sell30 = OwnTakeClearingRule.sell30
    snapshot = OwnTakeThroughResync.snapshot

    def start(self, bids=(("100.00", "50"), ("99.99", "100")), rule="provably_gone"):
        a = self.build()
        a.impact = None
        a.own_take_rule = rule
        book = self.tq.core_book([list(b) for b in bids], [["100.02", "50"], ["100.03", "100"]])
        self.assertEqual(self.sell30(a, book), (Decimal("30"), Decimal("100.00")))
        return a, book

    def left(self, a, book, price="100.00", side="sell"):
        return a.available(book, self.Side.SELL if side == "sell" else self.Side.BUY, Decimal(price))

    def print_(self, a, price, aggressor):
        a.feed_trade(float(price), 5.0, 1 if aggressor == "buy" else -1, 3.0, None)

    def test_every_row_of_the_A2_table_under_option_2(self):
        rows = {"50": Decimal("20"), "80": Decimal("50"), "40": Decimal("10"), "20": Decimal("0"), "5": Decimal("0")}
        for shown, want in rows.items():
            a, book = self.start()
            self.delta(book, 2, bids=[("100.00", shown)])
            self.assertEqual(self.left(a, book), want, shown)                                    # a size drop is not a release: the 30 stay withheld against what is shown
            self.assertEqual(len(a._consumed), 1, shown)
        a, book = self.start()
        self.snapshot(book, 2)                                                                  # a snapshot with the same historical 50
        self.assertEqual(self.left(a, book), Decimal("20"))

    def test_a_trade_at_the_price_releases_nothing(self):
        a, book = self.start()
        self.print_(a, "100.00", "sell")
        self.assertEqual(self.left(a, book), Decimal("20"))

    def test_a_trade_through_the_price_releases_the_take(self):
        a, book = self.start()
        self.print_(a, "99.99", "sell")                                                         # a sell printed below 100.00: every bid at 100.00 traded
        self.assertEqual(self.left(a, book), Decimal("50"))
        self.assertEqual(a._consumed, {})

    def test_a_buy_print_does_not_release_a_bid_take_and_the_ask_side_mirrors(self):
        a, book = self.start()
        self.print_(a, "100.05", "buy")                                                         # the other side traded: our bid take stays
        self.assertEqual(self.left(a, book), Decimal("20"))
        from crypto_stat_arb.execution import CanonicalOrderRequest, OrderAction, OrderType, TimeInForce
        r = CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id="b", parent_opportunity_id="op", parent_order_id="pb", instrument_id=self.tq.INSTR, venue=self.tq.VENUE,
                                         side=self.Side.BUY, price=Decimal("100.02"), quantity=Decimal("20"), order_type=OrderType.LIMIT, time_in_force=TimeInForce.IOC, post_only=False,
                                         created_ts_ns=4 * 10**9)
        a.handle(r, book)
        self.assertEqual(self.left(a, book, "100.02", "buy"), Decimal("30"))
        self.print_(a, "100.02", "buy")                                                         # at the price: nothing
        self.assertEqual(self.left(a, book, "100.02", "buy"), Decimal("30"))
        self.print_(a, "100.03", "buy")                                                         # through: released
        self.assertEqual(self.left(a, book, "100.02", "buy"), Decimal("50"))

    def test_a_level_that_empties_with_a_deeper_level_shown_releases_the_take(self):
        a, book = self.start()
        self.delta(book, 2, bids=[("100.00", "0")])                                             # 99.99 is still shown: 100.00 emptied
        self.assertEqual(self.left(a, book), Decimal("0"))
        self.assertEqual(a._consumed, {})
        self.delta(book, 3, bids=[("100.00", "50")])                                            # new orders at 100.00 are new size
        self.assertEqual(self.left(a, book), Decimal("50"))

    def test_a_level_that_leaves_the_window_and_returns_is_not_a_release(self):
        a, book = self.start(bids=(("100.00", "50"),))                                          # 100.00 is the deepest level shown on the bid side
        self.delta(book, 2, bids=[("100.00", "0")])                                             # zero with no deeper level shown: it left the captured window
        self.assertEqual(self.left(a, book), Decimal("0"))                                      # read while it is out (the refresh runs on every read)
        self.assertEqual(len(a._consumed), 1)
        self.delta(book, 3, bids=[("100.00", "50")])
        self.assertEqual(self.left(a, book), Decimal("20"))

    def test_a_resync_after_a_gap_is_not_a_release(self):
        a, book = self.start()
        self.delta(book, 5, bids=[("99.99", "90")])                                             # a gap: 1 -> 5
        self.snapshot(book, 6)                                                                  # the recovery snapshot
        self.assertEqual(book.stats.resyncs, 1)
        self.assertEqual(self.left(a, book), Decimal("20"))

    def test_today_rule_is_unchanged_when_the_switch_is_off(self):
        for shown, want in {"50": Decimal("20"), "80": Decimal("50"), "40": Decimal("20"), "20": Decimal("20"), "5": Decimal("5")}.items():
            a, book = self.start(rule="reflected")
            self.delta(book, 2, bids=[("100.00", shown)])
            self.assertEqual(self.left(a, book), want, shown)
        a, book = self.start(rule="reflected")
        self.print_(a, "99.99", "sell")                                                         # today a print never touches a withheld take
        self.assertEqual(self.left(a, book), Decimal("20"))

    def test_observe_only_records_what_today_rule_would_have_left_per_walk(self):
        a, book = self.start()
        self.delta(book, 2, bids=[("100.00", "40")])                                            # today: read as 10 of ours reflected (20 left); option 2: 10 left
        from crypto_stat_arb.execution import CanonicalOrderRequest, OrderAction, OrderType, TimeInForce
        r = CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id="t2", parent_opportunity_id="op", parent_order_id="pt2", instrument_id=self.tq.INSTR, venue=self.tq.VENUE,
                                         side=self.Side.SELL, price=Decimal("100.00"), quantity=Decimal("25"), order_type=OrderType.LIMIT, time_in_force=TimeInForce.IOC, post_only=False,
                                         created_ts_ns=5 * 10**9)
        cb = a.handle(r, book)[-1]
        self.assertEqual(cb.cumulative_filled_quantity, Decimal("10"))
        row = a.own_take_observe[-1]
        self.assertEqual((row["requested"], row["filled"], row["filled_today_rule"]), (Decimal("25"), Decimal("10"), Decimal("20")))
        a2, book2 = self.start(rule="reflected")
        self.assertEqual(a2.own_take_observe, [])                                               # switch off: nothing observed, nothing written

    def test_level3_compares_a_shifted_print_in_the_raw_frame(self):
        a, book = self.start()
        a.impact = ImpactOverlay(ImpactConfig(level=3), {"bybit": 0.01, "binance": 0.01})
        a.impact.applied_ticks[a.feed_venue] = -1                                               # the feed carries -1 tick: a raw 100.00 prints as 99.99
        self.print_(a, "99.99", "sell")                                                         # raw 100.00: AT our price, no release
        self.assertEqual(self.left(a, book), Decimal("20"))
        self.print_(a, "99.98", "sell")                                                         # raw 99.99: through
        self.assertEqual(self.left(a, book), Decimal("50"))

    def test_the_profile_key_reaches_every_replay_adapter_is_off_by_default_and_is_validated(self):
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay
        profile = load_profile("perp_perp_maker_taker_v1_18")
        self.assertNotIn("own_take_release", profile)                                           # v1_18 does not set it: today's rule
        for value, expect in ((None, "reflected"), ("reflected", "reflected"), ("provably_gone", "provably_gone")):
            cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_a2")
            if value is not None:
                cfg.own_take_release = value
            replay = SessionReplay(cfg, profile, stream=stream())
            self.assertEqual({a.own_take_rule for a in replay.adapters.values()}, {expect}, value)
            self.assertEqual("own_take_release" in replay.config_notes, expect != "reflected")
        cfg.own_take_release = "sometimes"
        with self.assertRaises(ValueError):
            SessionReplay(cfg, profile, stream=stream())

    @unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
    def test_a_replay_writes_the_observe_only_walks_only_with_the_switch_on(self):
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay
        from test_session_replay import FundingRateFilesInTheReplay
        profile = load_profile("perp_perp_maker_taker_v1_5")
        out = {}
        for value in ("reflected", "provably_gone"):
            cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_a2_run")
            cfg.arb.max_position_base = 1.0
            cfg.arb.participation_max = 0.0
            cfg.own_take_release = value
            replay = SessionReplay(cfg, profile, recorded=True)
            out[value] = replay.run_recorded(iter(FundingRateFilesInTheReplay._shifted_core_events()))
        self.assertNotIn("own_take_release", out["reflected"]["manifest"])                     # switch off: nothing written (v1_18's outputs unchanged)
        block = out["provably_gone"]["manifest"]["own_take_release"]
        self.assertEqual(block["rule"], "provably_gone")
        self.assertGreaterEqual(len(block["walks"]), 1)                                         # the synthetic stream has one hedge walk
        self.assertTrue(all({"filled", "filled_today_rule", "venue"} <= set(w) for w in block["walks"]))
        self.assertEqual(out["reflected"]["fills"], out["provably_gone"]["fills"])             # one hedge on a fresh book: both rules fill the same

    def test_the_backtester_runtime_refuses_it(self):
        from new_backtest.backtester import ArbBacktestConfig
        import dataclasses as dc
        self.assertIn("own_take_release", {f.name for f in dc.fields(ArbBacktestConfig)})
        self.assertEqual(ArbBacktestConfig.__dataclass_fields__["own_take_release"].default, "reflected")



@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class OwnConsumptionReplay(unittest.TestCase):
    def run_replay(self, own_impact, impact):
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay
        profile = load_profile("perp_perp_maker_taker_v1_9")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_refill")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        cfg.own_impact = own_impact
        cfg.impact = impact
        replay = SessionReplay(cfg, profile, stream=stream())
        return replay, replay.run()

    def test_refill_without_an_impact_block_is_refused(self):
        with self.assertRaisesRegex(ValueError, "impact"):
            self.run_replay("refill", None)

    def test_12_a_repeat_run_with_refill_on_is_identical(self):
        """Impact audit section 4, scenario 12: the same replay with own_impact refill twice gives the same orders, fills, cash and ledger counts."""
        first, a = self.run_replay("refill", ImpactConfig(level=0, own_refill_tau_s=3.5))
        second, b = self.run_replay("refill", ImpactConfig(level=0, own_refill_tau_s=3.5))
        for key in ("signals", "orders", "fills", "positions", "cash_by_venue", "ledger_event_counts"):
            self.assertEqual(a[key], b[key], key)
        self.assertEqual([ad.own_ledger.recorded for ad in first.adapters.values()], [ad.own_ledger.recorded for ad in second.adapters.values()])

    def test_refill_records_every_aggressive_fill_and_the_default_is_untouched(self):
        base, a = self.run_replay("overlay", None)
        on, b = self.run_replay("refill", ImpactConfig(level=0, own_refill_tau_s=3.5))
        self.assertGreaterEqual(sum(ad.own_ledger.recorded for ad in on.adapters.values()), 1)
        self.assertTrue(all(ad.own_ledger is None for ad in base.adapters.values()))
        for key in ("signals", "orders"):
            self.assertEqual(a[key], b[key], key)
        self.assertEqual(ImpactConfig().own_refill_tau_s, 3.5)
        with self.assertRaises(ValueError):
            ImpactConfig(own_refill_tau_s=0.0)


if __name__ == "__main__":
    unittest.main()


class _PeakStub(ImpactModel):
    """A level-2 model with a fixed peak (bps): the T-2 tests need a known peak, not a fitted one."""
    level = 2

    def __init__(self, peak):
        self.peak = peak

    def peak_mid_move_bps(self, qty, **_):
        return self.peak


class BCorrectness(unittest.TestCase):
    """Order 30 Nov Part B (owner 1-2 Dec), B2 to B5: costs in total USDT in one place and no double charge between Level 1 and Level 3 (B2), the intercept (B3), the calibrated size range (B4)
    and the cross-venue rule per direction and horizon (B5). SYNTHETIC numbers, tests only, nothing here is a profit figure."""

    # B2: the order's exact case
    def test_b2_the_orders_walk_cost_in_total_usdt(self):
        """asks 200.00 x 40, 200.10 x 30, 200.20 x 30; buy 100 SOL: executed notional 20,009 against 20,000 at the touch: 9 USDT extra in total, 0.09 USDT per SOL, 4.5 bps average."""
        from crypto_stat_arb.simulation.impact import WalkCost
        w = DisplayedDepthImpact().walk_cost([(200.00, 40.0), (200.10, 30.0), (200.20, 30.0)], 100.0)
        self.assertIsInstance(w, WalkCost)
        self.assertAlmostEqual(w.executed_notional, 20_009.0, places=9)
        self.assertAlmostEqual(w.reference_notional, 20_000.0, places=9)
        self.assertAlmostEqual(w.extra_usdt, 9.0, places=9)
        self.assertAlmostEqual(w.extra_per_unit, 0.09, places=12)
        self.assertAlmostEqual(w.avg_bps, 4.5, places=9)
        # one place: the total is the average rate times ITS matching notional (the touch notional for a touch-relative rate), never the executed notional
        self.assertAlmostEqual(total_cost_usdt(w.reference_notional, w.avg_bps), 9.0, places=9)
        self.assertNotAlmostEqual(total_cost_usdt(w.executed_notional, w.avg_bps), 9.0, places=3)      # 9.0045: the wrong pairing
        self.assertIsNone(DisplayedDepthImpact().walk_cost([(200.00, 40.0)], 100.0))                    # cannot be filled on the shown depth

    def t2_adapter(self, peak, consume=True):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import test_queue_adapter as tq
        a = tq.adapter()
        a.view_book = None
        a.consume_liquidity = consume
        a.impact = ImpactOverlay(ImpactConfig(level=3, permanent_fraction=1.0), {"bybit": 0.01, "binance": 0.01}, model=_PeakStub(peak))
        book = tq.core_book([["199.90", "100"]], [["200.00", "40"], ["200.10", "30"], ["200.20", "30"]])
        return tq, a, book

    def t2_buy(self, tq, a, book, qty, oid="b1", ts=2.0):
        from crypto_stat_arb.execution import CanonicalOrderRequest, OrderAction, OrderType, TimeInForce
        from crypto_stat_arb.models import Side
        r = CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id=oid, parent_opportunity_id="op", parent_order_id="p" + oid, instrument_id=tq.INSTR, venue=tq.VENUE, side=Side.BUY,
                                         price=Decimal("200.50"), quantity=Decimal(qty), order_type=OrderType.LIMIT, time_in_force=TimeInForce.IOC, post_only=False, created_ts_ns=int(ts * 1e9))
        return a.handle(r, book)[-1]

    def test_b2_level3_never_charges_again_what_the_level1_walk_charged(self):
        """Audit T-2, owner 2 Dec: the fitted peak is a MID move that already contains the run eating levels. Our walk's depletion stays withheld, so Level 3 records the peak LESS the mid move our
        own depletion caused. Buy 70: 200.00 and 200.10 emptied, ask 200.00 -> 200.20, bid 199.90: mid 199.95 -> 200.05, d = 0.10 / 199.95 = 5.0013 bps."""
        d = 0.10 / 199.95 * 1e4
        tq, a, book = self.t2_adapter(8.0)
        self.assertEqual(self.t2_buy(tq, a, book, "70").cumulative_filled_quantity, Decimal("70"))
        self.assertAlmostEqual(a.impact.orders[-1].peak_bps, 8.0 - d, places=9)
        self.assertAlmostEqual(a.impact.counts["depletion_bps_total"], d, places=9)
        self.assertEqual(a.impact.shift_ticks(a.feed_venue, 3.0, 200.20), 6)                               # 2.9987 bps of 200.20 = 6 ticks, not the 16 a full 8 bps would give
        tq, a, book = self.t2_adapter(4.0)                                                             # a peak no larger than the depletion: no shift at all, counted
        self.t2_buy(tq, a, book, "70")
        self.assertEqual(a.impact.orders, [])
        self.assertEqual(a.impact.counts["orders_peak_within_depletion"], 1)
        tq, a, book = self.t2_adapter(8.0)                                                             # inside the touch level: the touch does not move, nothing to take out
        self.t2_buy(tq, a, book, "20")
        self.assertAlmostEqual(a.impact.orders[-1].peak_bps, 8.0, places=12)
        tq, a, book = self.t2_adapter(8.0, consume=False)                                              # no withheld takes: the next order sees no depletion, so the whole peak applies
        self.t2_buy(tq, a, book, "70")
        self.assertAlmostEqual(a.impact.orders[-1].peak_bps, 8.0, places=12)

    # B3: the intercept
    def test_b3_a_negative_intercept_is_refused_with_its_reason_and_never_clipped(self):
        from crypto_stat_arb.simulation.impact import curve_rejects
        with self.assertRaisesRegex(ValueError, r"B3.*negative intercept.*not admissible"):
            ImpactConfig(level=2, form="depth", a_bps=-0.3, b_bps=2.0, delta=0.5)
        self.assertEqual(ImpactConfig(level=2, a_bps=0.0, b_bps=2.0).a_bps, 0.0)                       # the boundary: 0 is admissible
        self.assertEqual(ImpactConfig(level=2, a_bps=1e-12, b_bps=2.0).a_bps, 1e-12)
        for bad in ({"delta": 0.0}, {"delta_volume": 0.0}, {"b_bps": -1.0}, {"a_bps": float("nan")}, {"a_bps": float("inf")}):
            with self.assertRaises(ValueError, msg=bad):
                ImpactConfig(level=2, **bad)
        # the fit's check is the loader's check (one function): a rejected fit is reported by name, never clipped to 0
        self.assertEqual(curve_rejects(a_bps=0.5, b_bps=2.0, delta=0.5), [])
        reasons = curve_rejects(a_bps=-0.3, b_bps=2.0, delta=0.5)
        self.assertEqual(len(reasons), 1)
        self.assertIn("a_bps", reasons[0])
        self.assertEqual(len(curve_rejects(a_bps=-0.3, b_bps=-1.0, delta=0.0)), 3)

    # B4: the calibrated size range
    def test_b4_a_prediction_outside_the_fitted_range_is_counted_and_labelled_scenario(self):
        cfg = ImpactConfig(level=2, form="depth", a_bps=0.0, b_bps=2.0, delta=0.5, calibrated_q_over_d_range=[0.0001, 0.05], calibrated_q_max_base=300.0)
        m = CurveImpact(cfg)
        self.assertEqual(m.range_label, "NO_PREDICTION")
        m.peak_mid_move_bps(10.0, depth_k=1000.0)                                                      # Q/D 0.01, Q 10: inside
        self.assertEqual((m.range_counts["in_range"], m.range_label), (1, "IN_CALIBRATED_RANGE"))
        m.peak_mid_move_bps(200.0, depth_k=1000.0)                                                     # Q/D 0.2: outside, still answered (warn)
        m.peak_mid_move_bps(400.0, depth_k=100_000.0)                                                  # Q/D 0.004 inside, but Q 400 > 300
        self.assertEqual(m.range_counts["out_of_range"], 2)
        self.assertEqual(m.range_label, "SCENARIO")
        self.assertAlmostEqual(m.peak_mid_move_bps(200.0, depth_k=1000.0), 2.0 * 0.2 ** 0.5)             # the value itself is unchanged; only the label says what it is
        r = CurveImpact(dataclasses.replace(cfg, out_of_range="refuse"))
        r.peak_mid_move_bps(10.0, depth_k=1000.0)
        with self.assertRaisesRegex(ValueError, "outside the calibrated range"):
            r.peak_mid_move_bps(200.0, depth_k=1000.0)

    def test_b4_volume_form_range_no_range_and_invalid_settings(self):
        v = CurveImpact(ImpactConfig(level=2, form="volume", y=0.8, sigma_daily_bps=200.0, daily_volume=1e6, delta_volume=0.5, calibrated_q_over_v_range=[1e-6, 1e-3]))
        v.peak_mid_move_bps(100.0)                                                                     # Q/V 1e-4
        v.peak_mid_move_bps(5000.0)                                                                    # Q/V 5e-3
        self.assertEqual((v.range_counts["in_range"], v.range_counts["out_of_range"]), (1, 1))
        u = CurveImpact(ImpactConfig(level=2, form="depth", b_bps=2.0))                                # no recorded range: every prediction is UNCALIBRATED_RANGE
        u.peak_mid_move_bps(10.0, depth_k=100.0)
        self.assertEqual((u.range_counts["uncalibrated"], u.range_label), (1, "UNCALIBRATED_RANGE"))
        self.assertIsNone(u.peak_mid_move_bps(10.0))                                                   # no depth: no prediction, nothing counted
        self.assertEqual(u.range_counts["uncalibrated"], 1)
        for bad in ({"calibrated_q_over_d_range": [0.5, 0.1]}, {"calibrated_q_over_d_range": [-0.1, 0.1]}, {"calibrated_q_over_v_range": [0.1]}, {"calibrated_q_max_base": 0.0},
                    {"out_of_range": "maybe"}):
            with self.assertRaises(ValueError, msg=bad):
                ImpactConfig(level=2, **bad)

    # B5: cross-venue response per direction and horizon
    TABLE = {"bybit->binance": {"0": 0.25, "1": 0.60, "10": 0.84, "60": 0.95}, "binance->bybit": {"0": 0.16, "1": 0.86, "10": 1.00, "60": 1.02}}

    def test_b5_the_other_venue_moves_by_the_horizon_coefficient_of_each_orders_age(self):
        """Owner 2 Dec: k(age) linear between 0, 1, 10 and 60 s and held after 60 s; each order's cross term is k(age) x that order's own term. OBSERVATIONAL (co-movement), default 0."""
        o = ImpactOverlay(ImpactConfig(level=3, permanent_fraction=0.25, tau_s=10.0, cross_by_horizon=self.TABLE), TICKS)
        o.add_order("bybit", 0.0, "buy", 1.0, peak_bps=8.0)
        own = lambda u: 8.0 * (0.25 + 0.75 * math.exp(-u / 10.0))
        for u, k in ((0.5, 0.25 + 0.5 * 0.35), (5.0, 0.60 + 4.0 / 9.0 * 0.24), (10.0, 0.84), (35.0, 0.84 + 0.5 * 0.11), (100.0, 0.95), (5000.0, 0.95)):
            self.assertAlmostEqual(o.shift_bps("bybit", u), own(u), msg=u)
            self.assertAlmostEqual(o.shift_bps("binance", u), k * own(u), msg=u)
        self.assertEqual(o.cross_label, "OBSERVATIONAL")
        p = ImpactOverlay(ImpactConfig(level=3, permanent_fraction=1.0, cross_by_horizon=self.TABLE), TICKS)   # the other direction reads its own row
        p.add_order("binance", 0.0, "sell", 1.0, peak_bps=4.0)
        self.assertAlmostEqual(p.shift_bps("bybit", 5.0), -4.0 * (0.86 + 4.0 / 9.0 * 0.14))
        self.assertEqual(p.shift_bps("bybit", 0.0), 0.0)                                              # nothing at the order's own time
        self.assertIsNone(ImpactOverlay(ImpactConfig(level=3), TICKS).cross_label)                    # default: no cross at all

    def test_b5_many_orders_fast_path_equals_the_exact_sum(self):
        o = ImpactOverlay(ImpactConfig(level=3, permanent_fraction=0.25, tau_s=10.0, cross_by_horizon=self.TABLE), TICKS)
        for i in range(40):
            o.add_order("bybit", 7.0 * i, "buy" if i % 3 else "sell", 1.0, peak_bps=1.0 + i % 5)
        exact = lambda t: sum((1 if od.sign > 0 else -1) * od.peak_bps * (0.25 + 0.75 * math.exp(-(t - od.ts) / 10.0)) * o.cross_k("bybit", "binance", t - od.ts) for od in o.orders if od.ts < t)
        for t in (280.5, 300.0, 333.3, 1000.0):
            self.assertAlmostEqual(o.shift_bps("binance", t), exact(t), places=9, msg=t)

    def test_b5_invalid_cross_settings_are_refused(self):
        for bad in ({"cross_by_horizon": {"bybit->okx": {"0": 0.1}}}, {"cross_by_horizon": {"bybit->binance": {"1": 0.6, "10": 0.8}}}, {"cross_by_horizon": {"bybit->binance": {"0": -0.1}}},
                    {"cross_by_horizon": {"bybit->binance": {"0": 0.2}}, "cross_bybit_to_binance": 0.2}, {"cross_by_horizon": {"bybit->binance": {"x": 0.2}}}):
            with self.assertRaises(ValueError, msg=bad):
                ImpactConfig(level=3, **bad)


class PartDLevel3Gate(unittest.TestCase):
    """Order 30 Nov Part D (owner 1 Dec, "Level 3 should not refuse now"): Level 3 is no longer refused at startup on the session runtime. It stays OFF in every profile (a profile's impact block
    may not set level 3; it is used only through an explicit --impact, labelled EXPLORATORY). R-6 stays: levels 2 and 3 are refused on the old backtester engine."""

    def test_the_rule(self):
        from crypto_stat_arb.simulation.impact import refuse_unsafe_impact
        refuse_unsafe_impact(ImpactConfig(level=3), runtime="session")                                 # --impact level 3: allowed
        with self.assertRaisesRegex(ValueError, "explicit --impact"):
            refuse_unsafe_impact(ImpactConfig(level=3), runtime="session", source="profile")
        for level in (2, 3):
            with self.assertRaisesRegex(ValueError, "R-6"):
                refuse_unsafe_impact(ImpactConfig(level=level), runtime="backtester")

    def test_the_session_command_no_longer_refuses_impact_level_3(self):
        import json
        import tempfile
        from new_backtest.batch_backtest import session_main
        with tempfile.TemporaryDirectory() as tmp:
            imp = Path(tmp) / "level3.json"
            imp.write_text(json.dumps({"level": 3, "form": "volume", "y": 0.1, "sigma_daily_bps": 500.0, "daily_volume": 1e7, "delta_volume": 0.5, "tau_s": 10.0}))
            args = ["perp_perp_maker_taker_v1_18", str(Path(tmp) / "out"), "--recording", str(Path(tmp) / "no_such_recording"), "--date", "2026-10-30", "--dataset", "mar2024", "--impact", str(imp)]
            with self.assertRaisesRegex(ValueError, "--impact run needs a case label"):              # owner 2 Dec, step 1a: refused before anything runs
                session_main(args)
            self.assertFalse((Path(tmp) / "out").exists())
            # with --case it runs (an absent recording path gives an empty run today: a separate, older issue) and writes the overlay summary labelled EXPLORATORY, with B4's and B5's labels
            self.assertEqual(session_main(args + ["--case", "level3-test"]), 0)
            summary = json.loads((Path(tmp) / "out" / "session_impact.json").read_text())
            self.assertTrue(summary["label"].startswith("EXPLORATORY"))
            self.assertEqual((summary["range_label"], summary["cross_label"]), ("NO_PREDICTION", None))
            self.assertEqual(summary["cross_venue_values"], {"bybit->binance": 0.0, "binance->bybit": 0.0})            # step 1b
            self.assertEqual(summary["cross_venue_note"], "cross-venue response OBSERVATIONAL (same-moment co-movement), not our causal effect")
            ident = json.loads((Path(tmp) / "out" / "session_manifest.json").read_text())["manifest"]["release_identity"]["impact_settings"]
            import hashlib
            self.assertEqual(ident, {"path": str(imp.resolve()), "sha256": hashlib.sha256(imp.read_bytes()).hexdigest(), "case_label": "level3-test"})     # step 1a

    def test_every_level3_output_names_the_cross_values_and_says_not_causal(self):
        from crypto_stat_arb.simulation.impact import CROSS_VENUE_NOTE, cross_venue_values
        self.assertEqual(CROSS_VENUE_NOTE, "cross-venue response OBSERVATIONAL (same-moment co-movement), not our causal effect")
        self.assertEqual(cross_venue_values(ImpactConfig(level=3, cross_bybit_to_binance=0.78, cross_binance_to_bybit=0.22)), {"bybit->binance": 0.78, "binance->bybit": 0.22})
        table = {"bybit->binance": {"0": 0.25, "60": 0.95}}
        self.assertEqual(cross_venue_values(ImpactConfig(level=3, cross_by_horizon=table)), {"bybit->binance": {"0": 0.25, "60": 0.95}, "binance->bybit": 0.0})


class OwnTakeDecisions(unittest.TestCase):
    """OWN-1 (owner 2 Dec: "Approve, build later", then "start OWN-1 build now"; option2_tier1_holes_30nov OWN1_PROPOSAL.md): one own-take rule for the decisions and the execution walk. The rule
    stays in the venue adapter (own_take_release); a PURE copy-based query, withheld(book, side), gives what the next walk would see; sizing, C3, the edge, the hedge cap and the residual unwind's
    touch read books NET of it (a fully taken touch moves the touch); the execution walk, the maker fill engine, PostOnly and valuation keep reading the public books. Switch own_take_decisions, OFF.
    Fake books: bids 100.00 x 50, 99.99 x 100; asks 100.02 x 50, 100.03 x 100; we sell 30 at 100.00."""
    setUp, build, delta = Level3ConsumptionFrame.setUp, Level3ConsumptionFrame.build, Level3ConsumptionFrame.delta
    sell30 = OwnTakeClearingRule.sell30

    def start(self, rule="provably_gone"):
        a = self.build()
        a.impact = None
        a.own_take_rule = rule
        book = self.tq.core_book([["100.00", "50"], ["99.99", "100"]], [["100.02", "50"], ["100.03", "100"]])
        self.assertEqual(self.sell30(a, book), (Decimal("30"), Decimal("100.00")))
        return a, book

    def state(self, a):
        import copy
        return copy.deepcopy((a._consumed, a._book_marker, a._consumed_today, a._book_marker_today, a.release_stats, a.own_take_stats, a._released))

    def view(self, bids=None, tick=0.01):
        from crypto_stat_arb.simulation.order_book import float_mirror
        return float_mirror("bybit", "SOLUSDT", bids or {100.00: 50.0, 99.99: 100.0}, {100.02: 50.0, 100.03: 100.0}, 1.0)

    def nets(self, a, book, dp=Decimal("0"), tick=0.01, view=None):
        from crypto_stat_arb.orderbook import NetBook
        from crypto_stat_arb.simulation.order_book import NetView
        from crypto_stat_arb.simulation.queue_adapter import withheld_in_frame
        core = NetBook(book, lambda side: withheld_in_frame(a, book, side, Decimal("0")))
        v = NetView(view if view is not None else self.view(), lambda side: withheld_in_frame(a, book, self.Side.BUY if side == "ask" else self.Side.SELL, dp), tick)
        return core, v

    # 1 and 7: the query is what a walk would see at that moment, and it is pure
    def test_1_7_the_query_is_what_a_walk_would_see_and_never_changes_the_adapter(self):
        for rule, steps in (("provably_gone", ("0", "50")), ("reflected", ("20", "50"))):
            a, book = self.start(rule)
            for seq, shown in enumerate(steps, start=2):
                self.delta(book, seq, bids=[("100.00", shown)])
                before = self.state(a)
                for _ in range(1000):
                    w = a.withheld(book, self.Side.SELL)
                self.assertEqual(self.state(a), before, (rule, shown))                       # 1,000 reads: takes, markers and counters unchanged
                left = a.available(book, self.Side.SELL, Decimal("100.00"))                    # a walk-equivalent read at the same moment (it refreshes the adapter)
                self.assertEqual(left, max(Decimal("0"), book.bids.get(Decimal("100.00"), Decimal("0")) - w.get(Decimal("100.00"), Decimal("0"))), (rule, shown))
        for rule, mid in (("provably_gone", "0"), ("reflected", "20")):                       # the drafts' "no read between" case: reads by withheld() are not reads
            a, book = self.start(rule)
            self.delta(book, 2, bids=[("100.00", mid)])
            a.withheld(book, self.Side.SELL)
            self.delta(book, 3, bids=[("100.00", "50")])
            self.assertEqual(a.available(book, self.Side.SELL, Decimal("100.00")), Decimal("20"), rule)       # the same 20 as with no read: OWN-1 changes no execution timing

    # 2: one rule, five readers
    def test_2_one_take_and_every_reader_agrees_with_the_execution_walk(self):
        a, book = self.start()
        core, view = self.nets(a, book)
        s = OwnTakeDecisions.strategy()
        self.assertAlmostEqual(view.depth_within("bid", 99.99), 20.0 + 100.0)                  # net of our 30
        self.assertAlmostEqual(s._tradeable_depth(view, "bid", view.best_bid), 0.5 * 120.0)    # sizing: 2 bps band from 100.00 reaches 99.99
        self.assertIsNone(s._hedge_depth_at_cap(view, "bid", 120.0))                           # C3 on the net depth
        self.assertEqual(s._hedge_depth_at_cap(view, "bid", 130.0), "unknown")                 # public depth 150 would fit 130; the net 120 does not
        edge = view.walk("bid", 50.0)
        deepest, covered, _n = core.reach(self.Side.SELL, Decimal("50"))
        filled, avg, takes = a._walk(book, self.Side.SELL, Decimal("50"), Decimal("99.90"))
        self.assertEqual(filled, Decimal("50"))
        self.assertAlmostEqual(edge.vwap, float(avg), places=12)                               # the edge's VWAP is the execution walk's
        self.assertEqual(deepest, takes[-1][0])                                                # the cap's deepest level is the walk's worst price
        self.assertEqual(covered, Decimal("50"))

    @staticmethod
    def strategy(**kw):
        from types import SimpleNamespace
        from crypto_stat_arb.strategies.arb_strategy import ArbConfig, CrossVenueArbStrategy
        venues = {"bybit": SimpleNamespace(fees=SimpleNamespace(maker_bps=-0.5, taker_bps=5.5)), "binance": SimpleNamespace(fees=SimpleNamespace(maker_bps=2.0, taker_bps=5.0))}
        cfg = dict(mode="maker_taker", maker_venues=("bybit",), profile="perp_perp_maker_taker_v1", entry_hedge_price="vwap", max_walk_bps=2.0, depth_utilisation=0.5,
                   entry_hedge_depth_check="refuse_short", entry_hedge_depth_cap_bps=15.0, venue_ticks={"bybit": 0.01, "binance": 0.01})
        cfg.update(kw)
        return CrossVenueArbStrategy("SOLUSDT", venues, ArbConfig(**cfg))

    # 3: a fully taken touch moves the touch for every reader
    def test_3_a_fully_taken_touch_moves_the_touch(self):
        a, book = self.start()
        from crypto_stat_arb.execution import CanonicalOrderRequest, OrderAction, OrderType, TimeInForce
        r = CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id="t2", parent_opportunity_id="op", parent_order_id="pt2", instrument_id=self.tq.INSTR, venue=self.tq.VENUE,
                                         side=self.Side.SELL, price=Decimal("99.90"), quantity=Decimal("20"), order_type=OrderType.LIMIT, time_in_force=TimeInForce.IOC, post_only=False,
                                         created_ts_ns=3 * 10**9)
        self.assertEqual(a.handle(r, book)[-1].average_price, Decimal("100.00"))               # the last 20 of the 100.00 level
        core, view = self.nets(a, book)
        self.assertEqual((core.best_bid, view.best_bid), (Decimal("99.99"), 99.99))             # every reader sees the next level
        self.assertEqual(view.levels("bid", 1), [(99.99, 100.0)])
        self.assertEqual(book.best_bid, Decimal("100.00"))                                     # the public book is untouched
        self.assertEqual(a._walk(book, self.Side.SELL, Decimal("1"), Decimal("99.90"))[1], Decimal("99.99"))     # and so does the execution walk

    # 4: a release is seen by every reader on the same event
    def test_4_after_a_release_every_reader_sees_the_full_level(self):
        a, book = self.start()
        core, view = self.nets(a, book)
        self.assertAlmostEqual(view.best_bid_size, 20.0)
        a.release_traded_through(Decimal("99.99"), self.Side.SELL)                            # a sell print below 100.00: our take's orders are provably gone
        self.assertEqual((core.bids[Decimal("100.00")], view.best_bid_size), (Decimal("50"), 50.0))

    # 5: Level 3 frames
    def test_5_a_raw_take_is_withheld_in_the_shifted_frame(self):
        from crypto_stat_arb.simulation.queue_adapter import withheld_in_frame
        a, book = self.start()
        self.assertEqual(withheld_in_frame(a, book, self.Side.SELL, Decimal("0.01")), {Decimal("100.01"): Decimal("30")})
        _, view = self.nets(a, book, dp=Decimal("0.01"), view=self.view({100.01: 50.0, 100.00: 100.0}))
        self.assertAlmostEqual(view.best_bid_size, 20.0)                                       # the shifted view's 100.01 is the raw 100.00

    # 6: float against Decimal on the 0.01 and the 0.001 grid
    def test_6_float_levels_match_decimal_takes_in_whole_ticks(self):
        from crypto_stat_arb.simulation.order_book import NetView
        for tick, price in ((0.01, "100.01"), (0.001, "100.001")):
            view = self.view({100.0 + float(Decimal(price) - Decimal("100")): 5.0, 99.0: 1.0})          # a float built by arithmetic, as a shifted view's price is
            net = NetView(view, lambda side, p=price: {Decimal(p): Decimal("2")} if side == "bid" else {}, tick)
            self.assertAlmostEqual(net.best_bid_size, 3.0, msg=tick)

    # 8: off and no takes
    def test_8_no_takes_reads_exactly_as_the_public_books(self):
        from crypto_stat_arb.orderbook import NetBook
        from crypto_stat_arb.simulation.order_book import NetView
        view = self.view()
        net = NetView(view, lambda side: {}, 0.01)
        for side in ("bid", "ask"):
            self.assertEqual(net.levels(side, 5), view.levels(side, 5))
            self.assertEqual(net.depth_within(side, 99.0 if side == "bid" else 101.0), view.depth_within(side, 99.0 if side == "bid" else 101.0))
            self.assertEqual(net.walk(side, 60.0), view.walk(side, 60.0))
        self.assertEqual((net.best_bid, net.best_ask, net.mid, net.spread_bps), (view.best_bid, view.best_ask, view.mid, view.spread_bps))
        book = self.tq.core_book([["100.00", "50"], ["99.99", "100"]], [["100.02", "50"]])
        nb = NetBook(book, lambda side: {})
        self.assertEqual((nb.best_bid, nb.best_ask, nb.reach(self.Side.SELL, Decimal("60"))), (book.best_bid, book.best_ask, book.reach(self.Side.SELL, Decimal("60"))))

    # 10: refusals
    def test_10_refused_on_the_old_engine(self):
        from new_backtest.backtester import ArbBacktestConfig, CrossVenueArbBacktester
        from new_backtest.arb_strategy import MAKER_TAKER, ArbConfig
        from new_backtest.fill_engine import MakerConfig
        cfg = ArbBacktestConfig(data_root="unused", venues=("bybit", "binance"), pair="BTCUSDT", start_date="2026-10-01", end_date="2026-10-01", latency_preset="colocated_both",
                                bybit_fee_preset="bybit_perp_mm", binance_fee_preset="binance_perp_vip0", maker=MakerConfig(min_queue_ahead=0.5, cancel_model="proportional"),
                                arb=ArbConfig(mode=MAKER_TAKER, maker_max_age_s=10.0), own_take_decisions=True)
        with self.assertRaisesRegex(ValueError, "own_take_decisions"):
            CrossVenueArbBacktester(cfg)

    # 11: the residual unwind prices from the net touch
    def test_11_an_unwind_after_a_hedge_took_the_whole_touch_prices_from_the_next_level(self):
        from crypto_stat_arb.orderbook import NetBook
        from crypto_stat_arb.simulation.queue_adapter import withheld_in_frame
        a, book = self.start()
        a.withheld(book, self.Side.SELL)
        from crypto_stat_arb.execution import CanonicalOrderRequest, OrderAction, OrderType, TimeInForce
        r = CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id="t3", parent_opportunity_id="op", parent_order_id="pt3", instrument_id=self.tq.INSTR, venue=self.tq.VENUE,
                                         side=self.Side.SELL, price=Decimal("99.90"), quantity=Decimal("20"), order_type=OrderType.LIMIT, time_in_force=TimeInForce.IOC, post_only=False,
                                         created_ts_ns=3 * 10**9)
        a.handle(r, book)                                                                       # the whole 100.00 level is ours now
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_core_hedge_scenarios import INSTR as SC_INSTR, Scenario
        sc = Scenario("run")
        sc.build()
        oms = sc.oms
        oms.net_book = lambda b: NetBook(b, lambda side: withheld_in_frame(a, b, side, Decimal("0")))
        self.assertEqual(oms._decision_book(book).best_bid, Decimal("99.99"))                    # the touch the unwind prices from (best bid less the band): the next level
        self.assertEqual(book.best_bid, Decimal("100.00"))                                      # today: the level we already took
        # and the residual unwind really reads its book through the hook: H04 case A (hedge book stale, the maker venue valid), the unwind on BYBIT at the residual deadline
        from test_core_hedge_scenarios import S as SC_S
        from crypto_stat_arb.execution import ExecutionEventType, ResidualPolicy
        sc2 = Scenario("run")
        sc2.build(hedge=[("fill", None)], residual=ResidualPolicy(max_residual_base=Decimal("0.002"), max_residual_age_ns=5 * SC_S, kill_after_ns=30 * SC_S, hedge_venue_priority=("BINANCE", "BYBIT"), max_unwind_attempts=3))
        sc2.bybit.script = [("fill", None)]
        sc2.books[("BINANCE", SC_INSTR)].start_resync("stale")
        seen = []
        sc2.oms.net_book = lambda b: (seen.append(b.venue), b)[1]
        sc2.maker_fill("2.0", 5 * SC_S, ExecutionEventType.FILLED)
        sc2.oms.advance_time(11 * SC_S)
        self.assertTrue(sc2.unwinds())
        self.assertIn("BYBIT", seen)
        self.assertIs(type(oms._decision_book(book)), NetBook)
        oms.net_book = None
        self.assertIs(oms._decision_book(book), book)                                           # off: the public book, unchanged

    # Fix A (owner 6 Dec, "Yes, build fix A"; OWN1_PAPER_MEASURE.md "Trace"): under hedge_arrival_book truth every hedge walks a throwaway truth copy (core_book_from_float: one snapshot,
    # marker (1, 0)) and the adapter stores that marker; OWN-1 reads the session's own book, whose marker differs, so the query's copy released every take at once (29 Oct: 122,987 of 122,987
    # reads). Switch own_take_query_marker: "always" (default, today) | "same_book" (the marker test only on the book the marker came from; elsewhere the level tests decide alone).
    def fixa_session_book(self, n_snapshots, ask100="50"):
        from crypto_stat_arb.models import EventType, Level, MarketEvent, stable_id
        from crypto_stat_arb.orderbook import OrderBook as CoreBook
        b = CoreBook("BINANCE", "SOLUSDT")
        for i in range(n_snapshots):
            asks = ((Level(Decimal("100.0"), Decimal(ask100)),) if Decimal(ask100) > 0 else ()) + (Level(Decimal("100.1"), Decimal("50")),)
            b.apply(MarketEvent(event_id=stable_id("fixa", i), event_type=EventType.BOOK_SNAPSHOT, venue="BINANCE", instrument_id="SOLUSDT", exchange_ts_ns=10 + i, receive_ts_ns=10 + i,
                                sequence=1 + i, source_ts_ns=10 + i, sequence_start=1 + i, raw_ref="t", adapter_version="t", bids=(Level(Decimal("99.9"), Decimal("50")),), asks=asks))
        return b

    def fixa_take(self, mode, walk_book=None, qty="30"):
        from crypto_stat_arb.execution import DeterministicVenueAdapter
        from crypto_stat_arb.simulation.order_book import OrderBook as SimBook, core_book_from_float
        if walk_book is None:
            sim = SimBook("BINANCE", "SOLUSDT")
            sim.apply_snapshot([(99.9, 50.0)], [(100.0, 50.0), (100.1, 50.0)], 0.0)
            walk_book = core_book_from_float("BINANCE", "SOLUSDT", sim, 20)                     # the throwaway truth copy a truth-arrival hedge walks
        a = DeterministicVenueAdapter("BINANCE")
        a.own_take_query_marker = mode
        filled, _, takes = a._walk(walk_book, self.Side.BUY, Decimal(qty), Decimal("100.0"))
        a._consume(walk_book, self.Side.BUY, takes)
        self.assertEqual(filled, Decimal(qty))
        return a, walk_book

    def test_fixa_1_today_a_truth_copy_take_is_invisible_on_the_session_book(self):
        a, truth = self.fixa_take("always")
        self.assertEqual((truth.stats.snapshots, truth.stats.resyncs), (1, 0))
        self.assertEqual(a.withheld(self.fixa_session_book(2), self.Side.BUY), {})                         # the 29 Oct case: marker (2, 1) on the session book, every take released
        self.assertEqual(a.withheld(self.fixa_session_book(1), self.Side.BUY), {Decimal("100.0"): Decimal("30")})   # same marker by chance: seen

    def test_fixa_2_same_book_sees_the_take_and_changes_nothing(self):
        a, truth = self.fixa_take("same_book")
        session = self.fixa_session_book(2)
        before = self.state(a)
        for _ in range(100):
            self.assertEqual(a.withheld(session, self.Side.BUY), {Decimal("100.0"): Decimal("30")})
        self.assertEqual(self.state(a), before)                                                  # pure: takes, markers and counters unchanged
        self.assertEqual(a.withheld(session, self.Side.SELL), {})                                # the other side: nothing taken
        fills = []
        for mode in ("always", "same_book"):                                                      # the execution: the next walk on a fresh truth copy is the same in both modes
            b, _ = self.fixa_take(mode)
            b.withheld(session, self.Side.BUY)
            _, nxt = self.fixa_take(mode)                                                      # a fresh truth copy for the next walk
            sim_walk = b._walk(nxt, self.Side.BUY, Decimal("40"), Decimal("100.1"))
            fills.append((sim_walk, dict(b._consumed), dict(b._book_marker)))
        self.assertEqual(fills[0][0], fills[1][0])
        self.assertEqual(fills[0][1:], fills[1][1:])

    def test_fixa_3_on_another_book_the_level_tests_still_decide(self):
        for shown, expect in (("0", {}), ("15", {}), ("40", {Decimal("100.0"): Decimal("20")}), ("50", {Decimal("100.0"): Decimal("30")}), ("70", {Decimal("100.0"): Decimal("30")})):
            a, _ = self.fixa_take("same_book")
            self.assertEqual(a.withheld(self.fixa_session_book(2, ask100=shown), self.Side.BUY), expect, shown)   # gone; shrunk by 35 >= 30; by 10; equal; grown (new size on top)

    def test_fixa_4_on_the_walk_book_itself_a_snapshot_still_releases(self):
        for mode in ("always", "same_book"):
            book = self.fixa_session_book(1)
            a, _ = self.fixa_take(mode, walk_book=book)
            a._refresh(book)                                                                       # the stored marker now comes from this very book
            self.assertEqual(a.withheld(book, self.Side.BUY), {Decimal("100.0"): Decimal("30")}, mode)
            from crypto_stat_arb.models import EventType, Level, MarketEvent, stable_id
            book.apply(MarketEvent(event_id=stable_id("fixa", "again"), event_type=EventType.BOOK_SNAPSHOT, venue="BINANCE", instrument_id="SOLUSDT", exchange_ts_ns=99, receive_ts_ns=99,
                                   sequence=50, source_ts_ns=99, sequence_start=50, raw_ref="t", adapter_version="t", bids=(Level(Decimal("99.9"), Decimal("50")),),
                                   asks=(Level(Decimal("100.0"), Decimal("50")), Level(Decimal("100.1"), Decimal("50")))))
            self.assertEqual(a.withheld(book, self.Side.BUY), {}, mode)                          # a new snapshot on the SAME book: today's B-2 rule, unchanged

    def test_fixa_5_refused_on_the_old_engine(self):
        from new_backtest.backtester import ArbBacktestConfig, CrossVenueArbBacktester
        from new_backtest.arb_strategy import MAKER_TAKER, ArbConfig
        from new_backtest.fill_engine import MakerConfig
        cfg = ArbBacktestConfig(data_root="unused", venues=("bybit", "binance"), pair="BTCUSDT", start_date="2026-10-01", end_date="2026-10-01", latency_preset="colocated_both",
                                bybit_fee_preset="bybit_perp_mm", binance_fee_preset="binance_perp_vip0", maker=MakerConfig(min_queue_ahead=0.5, cancel_model="proportional"),
                                arb=ArbConfig(mode=MAKER_TAKER, maker_max_age_s=10.0), own_take_query_marker="same_book")
        with self.assertRaisesRegex(ValueError, "own_take_query_marker"):
            CrossVenueArbBacktester(cfg)


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class OwnTakeDecisionsReplay(unittest.TestCase):
    """OWN-1 in the session replay (switch own_take_decisions): off = the replay as today; on = the strategy reads net views and the OMS a net core book; refused with own_impact refill."""
    run_replay = ReplayOverlay.run_replay

    def test_off_is_identical_on_runs_and_says_so(self):
        _, a = self.run_replay(None)
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay
        from crypto_stat_arb.simulation.order_book import NetView
        def run(on):
            profile = load_profile("perp_perp_maker_taker_v1_9")
            cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_own1")
            cfg.arb.max_position_base = 1.0
            cfg.arb.participation_max = 0.0
            cfg.own_take_decisions = on
            r = SessionReplay(cfg, profile, stream=stream())
            return r, r.run()
        off_r, off = run(False)
        for key in ("fills", "orders", "signals", "positions", "cash_by_venue", "ledger_event_counts"):
            self.assertEqual(a[key], off[key], key)
        self.assertIs(off_r._decision_views(), off_r.views)
        self.assertIsNone(off_r.session.oms.net_book)
        on_r, on = run(True)
        self.assertIn("own_take_decisions", on_r.config_notes)
        self.assertTrue(all(isinstance(v, NetView) for v in on_r._decision_views().values()))
        self.assertIsNotNone(on_r.session.oms.net_book)

    def test_refused_with_own_impact_refill(self):
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay
        profile = load_profile("perp_perp_maker_taker_v1_9")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_own1")
        cfg.own_impact = "refill"
        cfg.impact = ImpactConfig(level=0)
        cfg.own_take_decisions = True
        with self.assertRaisesRegex(ValueError, "own_take_decisions"):
            SessionReplay(cfg, profile, stream=stream())


    def test_fixa_query_marker_wiring(self):
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay
        def build(decisions, marker):
            profile = load_profile("perp_perp_maker_taker_v1_9")
            cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_own1")
            cfg.own_take_decisions = decisions
            if marker is not None:
                cfg.own_take_query_marker = marker
            return SessionReplay(cfg, profile, stream=stream())
        off = build(True, None)
        self.assertTrue(all(a.own_take_query_marker == "always" for a in off.adapters.values()))
        self.assertNotIn("own_take_query_marker", off.config_notes)
        on = build(True, "same_book")
        self.assertTrue(all(a.own_take_query_marker == "same_book" for a in on.adapters.values()))
        self.assertIn("own_take_query_marker", on.config_notes)
        with self.assertRaisesRegex(ValueError, "own_take_query_marker"):
            build(False, "same_book")                                                            # no reader without OWN-1
        with self.assertRaisesRegex(ValueError, "own_take_query_marker"):
            build(True, "sometimes")


class OwnTakeRefreshOnBookEvent(unittest.TestCase):
    """The A2 refresh gap (owner 2 Dec, "fix A2 gap"; found by the OWN-1 work, option2_tier1_holes_30nov/test_drafts/test_draft_own1.py): the adapter re-checks its withheld takes only when a
    walk or an availability read happens, never on a book event (the feeder is driver_fed), so what a take becomes depends on WHEN the next walk happens. Switch own_take_refresh: on_read (default,
    today) | on_book_event: the shared feeder re-checks the takes on every book event, on the book the adapter walks. Fake books: bids 100.00 x 50, 99.99 x 100; we sell 30 at 100.00."""
    setUp, build, delta = Level3ConsumptionFrame.setUp, Level3ConsumptionFrame.build, Level3ConsumptionFrame.delta
    sell30 = OwnTakeClearingRule.sell30

    def start(self, rule, refresh):
        a = self.build()
        a.impact = None
        a.own_take_rule = rule
        a.own_take_refresh = refresh
        book = self.tq.core_book([["100.00", "50"], ["99.99", "100"]], [["100.02", "50"], ["100.03", "100"]])
        self.assertEqual(self.sell30(a, book), (Decimal("30"), Decimal("100.00")))
        return a, book

    def event(self, a, book, seq, shown):
        """A book event as the feeder delivers it: the book applies it, then (switch on) the adapter re-checks its takes on that book."""
        self.delta(book, seq, bids=[("100.00", shown)])
        a.refresh_on_book(book)

    def left(self, a, book):
        return a.available(book, self.Side.SELL, Decimal("100.00"))

    def test_reflected_50_20_50_no_longer_depends_on_read_timing(self):
        a, book = self.start("reflected", "on_book_event")
        self.event(a, book, 2, "20")                                       # no walk between the two events
        self.event(a, book, 3, "50")
        self.assertEqual(self.left(a, book), Decimal("50"))                # as if a read had happened at 20 (the draft's "read between" value)
        self.assertEqual(a.refresh_stats["calls"], 1)                     # the drop to 20 released the whole take; at 50 nothing was left to re-check

    def test_provably_gone_sees_an_emptying_no_walk_saw(self):
        a, book = self.start("provably_gone", "on_book_event")
        self.event(a, book, 2, "0")                                        # emptied while 99.99 is shown: released on that event
        self.event(a, book, 3, "50")
        self.assertEqual(self.left(a, book), Decimal("50"))

    def test_off_is_todays_lazy_rule(self):
        for rule, mid in (("reflected", "20"), ("provably_gone", "0")):
            a, book = self.start(rule, "on_read")
            self.event(a, book, 2, mid)
            self.event(a, book, 3, "50")
            self.assertEqual(self.left(a, book), Decimal("20"), rule)       # the drafts' "no read between" value: unchanged
            self.assertEqual(a.refresh_stats["calls"], 0, rule)

    def test_no_takes_no_work(self):
        a = self.build()
        a.impact = None
        a.own_take_refresh = "on_book_event"
        book = self.tq.core_book([["100.00", "50"]], [["100.02", "50"]])
        a.refresh_on_book(book)
        self.assertEqual(a.refresh_stats["calls"], 0)                        # nothing withheld: nothing to re-check

    def test_refused_on_the_old_engine_and_an_invalid_value(self):
        from new_backtest.backtester import ArbBacktestConfig, CrossVenueArbBacktester
        from new_backtest.arb_strategy import MAKER_TAKER, ArbConfig
        from new_backtest.fill_engine import MakerConfig
        cfg = ArbBacktestConfig(data_root="unused", venues=("bybit", "binance"), pair="BTCUSDT", start_date="2026-10-01", end_date="2026-10-01", latency_preset="colocated_both",
                                bybit_fee_preset="bybit_perp_mm", binance_fee_preset="binance_perp_vip0", maker=MakerConfig(min_queue_ahead=0.5, cancel_model="proportional"),
                                arb=ArbConfig(mode=MAKER_TAKER, maker_max_age_s=10.0), own_take_refresh="on_book_event")
        with self.assertRaisesRegex(ValueError, "own_take_refresh"):
            CrossVenueArbBacktester(cfg)


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class OwnTakeRefreshReplay(unittest.TestCase):
    """The switch reaches the adapters through the replay, and the shared feeder calls the re-check on every book event only when it is on."""

    def replay(self, refresh):
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay
        profile = load_profile("perp_perp_maker_taker_v1_9")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_t0")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        if refresh is not None:
            cfg.own_take_refresh = refresh
        r = SessionReplay(cfg, profile, stream=stream())
        return r, r.run()

    def test_off_is_identical_and_on_re_checks_on_book_events(self):
        absent_r, absent = self.replay(None)
        off_r, off = self.replay("on_read")
        for key in ("fills", "orders", "signals", "positions", "cash_by_venue", "ledger_event_counts"):
            self.assertEqual(absent[key], off[key], key)
        self.assertTrue(all(a.refresh_stats["calls"] == 0 for a in off_r.adapters.values()))
        on_r, _ = self.replay("on_book_event")
        self.assertIn("own_take_refresh", on_r.config_notes)
        self.assertTrue(all(a.own_take_refresh == "on_book_event" for a in on_r.adapters.values()))
        with self.assertRaisesRegex(ValueError, "own_take_refresh"):
            self.replay("sometimes")


class TierDefinitions(unittest.TestCase):
    """Owner 2 Dec ("Yes, approve all"; impact_audit_29nov/TIER_DEFINITIONS.md): Tier 1 = Level 1, the walk (cost against the TOUCH at arrival; the half-spread reported as its own line);
    Tier 2 = Levels 2 and 3, the response beyond the walk (temporary and persistent parts). No renaming: a `tier` field on the outputs. The handoff max(0, peak - depletion_bps) is continuous and
    is 0 at and above the boundary. The handoff limit (depletion subtracted once, for the shift's whole life) is accepted as flagged, not fixed."""

    def overlay(self, phi=0.25):
        return ImpactOverlay(ImpactConfig(level=3, permanent_fraction=phi, tau_s=10.0), TICKS, model=_PeakStub(8.0))

    def test_the_handoff_below_at_and_above_the_peak_with_no_jump(self):
        rows = {}
        for d in (7.9, 8.0 - 1e-9, 8.0, 8.1, 12.0):
            o = self.overlay()
            o.add_order("bybit", 0.0, "buy", 1.0, depth_k=1.0, depletion_bps=d)
            rows[d] = o.tier2[-1]
        self.assertAlmostEqual(rows[7.9]["peak_used_bps"], 0.1, places=12)                     # below: the part of the peak beyond the walk
        self.assertAlmostEqual(rows[8.0 - 1e-9]["peak_used_bps"], 1e-9, places=15)             # just below: tiny, no jump
        self.assertEqual((rows[8.0]["peak_used_bps"], rows[8.1]["peak_used_bps"], rows[12.0]["peak_used_bps"]), (0.0, 0.0, 0.0))     # at and above: Tier 2 is 0
        for d, r in rows.items():
            self.assertEqual((r["tier"], r["peak_fitted_bps"]), (2, 8.0), d)
            self.assertAlmostEqual(r["persistent_bps"], 0.25 * r["peak_used_bps"], places=15)
            self.assertAlmostEqual(r["temporary_bps"], 0.75 * r["peak_used_bps"], places=15)
        self.assertLess(abs(rows[8.0 - 1e-9]["peak_used_bps"] - rows[8.0]["peak_used_bps"]), 1e-8)

    def test_tier1_is_the_walk_against_the_touch_and_the_half_spread_is_its_own_line(self):
        from crypto_stat_arb.simulation.impact import WalkCost
        self.assertEqual(DisplayedDepthImpact().walk_cost([(200.00, 40.0), (200.10, 30.0), (200.20, 30.0)], 100.0).tier, 1)
        self.assertEqual(WalkCost(1.0, 1.0, 0.0, 0.0, 0.0).tier, 1)
        b = BCorrectness("test_b2_the_orders_walk_cost_in_total_usdt")
        for consume in (True, False):
            tq, a, book = b.t2_adapter(8.0, consume=consume)              # bid 199.90 x 100; asks 200.00 x 40, 200.10 x 30, 200.20 x 30
            b.t2_buy(tq, a, book, "70")
            (t1,) = a.impact.tier1
            vwap = (40 * 200.00 + 30 * 200.10) / 70
            self.assertEqual(t1["tier"], 1)
            self.assertAlmostEqual(t1["avg_bps"], (vwap - 200.00) / 200.00 * 1e4, places=9)        # 2.142857 bps against the touch
            self.assertAlmostEqual(t1["total_usdt"], 70 * (vwap - 200.00), places=9)               # 3.0 USDT
            self.assertAlmostEqual(t1["half_spread_bps"], 0.05 / 199.95 * 1e4, places=9)           # (200.00 - 199.90) / 2 at the mid 199.95: a separate line
            self.assertEqual(len(a.impact.tier2), 1)

    def test_the_summary_shows_each_line_separately(self):
        o = self.overlay()
        o.record_tier1("bybit", 1.0, "buy", 10.0, avg_bps=2.0, total_usdt=0.2, reference_notional=1000.0, half_spread_bps=0.5)
        o.record_tier1("bybit", 2.0, "sell", 10.0, avg_bps=4.0, total_usdt=0.4, reference_notional=1000.0, half_spread_bps=1.5)
        o.add_order("bybit", 3.0, "buy", 1.0, depth_k=1.0, depletion_bps=2.0)                 # used 6.0: persistent 1.5, temporary 4.5
        s = o.tier_summary()
        self.assertEqual((s["tier_1"]["orders"], s["tier_1"]["total_usdt"]), (2, 0.6000000000000001))
        self.assertAlmostEqual(s["tier_1"]["avg_bps"], 0.6 / 2000.0 * 1e4)                      # 3.0 bps: total over the touch notional
        self.assertAlmostEqual(s["half_spread"]["mean_bps"], 1.0)
        self.assertEqual(s["tier_2"]["orders"], 1)
        self.assertAlmostEqual(s["tier_2"]["persistent_bps_mean"], 1.5)
        self.assertAlmostEqual(s["tier_2"]["temporary_bps_mean"], 4.5)
        self.assertIn("accepted as flagged", s["handoff_limit"])
        self.assertIn("OBSERVATIONAL", s["tier_2"]["label"])


@unittest.skipUnless(SLICES.is_dir(), "March slices not available (the profile needs a data root)")
class TierOutputsInTheReplay(unittest.TestCase):
    """The run's outputs carry the tiers and the Level-3 state only when Level 3 is on; with it off (every profile, v1_18) nothing is added."""
    run_replay = ReplayOverlay.run_replay
    BIG = ReplayOverlay.BIG

    def test_on_carries_tiers_and_the_level3_state_off_adds_nothing(self):
        _, off = self.run_replay(None)
        self.assertNotIn("impact_level3", off)
        on, res = self.run_replay(ImpactConfig(cross_bybit_to_binance=0.0, cross_binance_to_bybit=0.0, **self.BIG))
        self.assertEqual(res["impact_level3"]["on"], True)
        self.assertIn("no with-versus-without difference", res["impact_level3"]["note"])
        tiers = on.impact.tier_summary()
        self.assertGreaterEqual(tiers["tier_1"]["orders"], 1)
        self.assertGreaterEqual(tiers["tier_2"]["orders"], 1)


class OwnTakeDecisionsPaper(unittest.TestCase):
    """OWN-1 for paper (owner 5 Dec: "wire OWN-1 for paper and run the measurement"). One core function, queue_adapter.own_take_decision_books, gives the decisions' net views and the OMS's net
    book for the replay and for paper alike. A paper session on the simulated venue (QueueAwareVenueAdapter) is wired; one on real venue adapters is not (the public feed shows our takes)."""
    start = OwnTakeDecisions.start
    setUp, build, delta = Level3ConsumptionFrame.setUp, Level3ConsumptionFrame.build, Level3ConsumptionFrame.delta
    sell30 = OwnTakeClearingRule.sell30
    view = OwnTakeDecisions.view

    def test_the_shared_helper_nets_the_views_and_the_core_book_and_counts_decisions(self):
        from crypto_stat_arb.simulation.queue_adapter import own_take_decision_books
        a, book = self.start()
        stats = {}
        net_views, net_core = own_take_decision_books({self.tq.VENUE: a}, {(self.tq.VENUE, self.tq.INSTR): book}, self.tq.INSTR, {self.tq.VENUE: 0.01}, stats=stats)
        v = net_views({"bybit": self.view()}, {"bybit": self.tq.VENUE}.get)
        self.assertAlmostEqual(v["bybit"].best_bid_size, 20.0)                                  # 50 shown less our 30
        self.assertEqual(net_core(book).bids[Decimal("100.00")], Decimal("20"))
        self.assertEqual((stats["decisions"], stats["decisions_nonzero"]), (1, 1))
        a.release_traded_through(Decimal("99.99"), self.Side.SELL)
        v = net_views({"bybit": self.view()}, {"bybit": self.tq.VENUE}.get)
        self.assertAlmostEqual(v["bybit"].best_bid_size, 50.0)
        self.assertEqual((stats["decisions"], stats["decisions_nonzero"]), (2, 1))
        other = self.tq.core_book([["50.00", "1"]], [["50.10", "1"]])
        other.venue = "OKX"
        self.assertIs(net_core(other), other)                                                  # a venue with no simulated adapter: the public book

    def paper(self, real: bool):
        from types import SimpleNamespace
        from crypto_stat_arb.config import config_from_raw, raw_config_from_profile
        from crypto_stat_arb.session import ExecutionMode, TradingSession
        from crypto_stat_arb.simulation.queue_adapter import build_queue_simulation
        from new_backtest.profiles import load_profile
        raw, _ = raw_config_from_profile(load_profile("perp_perp_maker_taker_v1_18"), pair="SOLUSDT", venues=("bybit", "binance"), ticks={"bybit": 0.01, "binance": 0.01},
                                         quantity_steps={"bybit": 0.1, "binance": 0.01}, size_base=1.0, seed=7)
        cfg = config_from_raw(raw)[0]
        adapters, views, states, _ex = build_queue_simulation(cfg)
        session = TradingSession(cfg, execution_mode=ExecutionMode.INTERNAL_SIMULATION, adapters=adapters, strategies=[])
        if real:
            session.router.adapters = {k: SimpleNamespace(venue=k) for k in adapters}                # stand-ins for real venue adapters: no withheld()
        return SimpleNamespace(session=session, _views=views, _states=states, cfg=cfg)

    def test_paper_wires_the_simulated_venue_and_not_a_real_one(self):
        from crypto_stat_arb.orderbook import NetBook
        from crypto_stat_arb.simulation.order_book import NetView
        from new_backtest.session_replay import live_paper_setup
        setup = live_paper_setup("perp_perp_maker_taker_v1_18", overrides=["own_take_decisions=true"], case_label="own1-paper-test")      # no longer refused
        p = self.paper(real=False)
        (strategy,) = setup["strategy_builder"](p)
        self.assertTrue(all(isinstance(v, NetView) for v in strategy.view_books().values()))
        self.assertIsNotNone(p.session.oms.net_book)
        name, book = next(iter(p.session.books.items()))
        self.assertIsInstance(p.session.oms.net_book(book), NetBook)
        r = self.paper(real=True)
        (strategy,) = setup["strategy_builder"](r)
        self.assertFalse(any(isinstance(v, NetView) for v in strategy.view_books().values()))      # a real venue: the public feed already shows our takes
        self.assertIsNone(r.session.oms.net_book)
        off = live_paper_setup("perp_perp_maker_taker_v1_18")
        q = self.paper(real=False)
        (strategy,) = off["strategy_builder"](q)
        self.assertIsNone(q.session.oms.net_book)
        self.assertFalse(any(isinstance(v, NetView) for v in strategy.view_books().values()))      # switch absent: today

    def test_fixa_paper_sets_the_query_marker_on_the_simulated_venue(self):
        from new_backtest.session_replay import live_paper_setup
        setup = live_paper_setup("perp_perp_maker_taker_v1_18", overrides=["own_take_decisions=true", "own_take_query_marker=same_book"], case_label="own1-fixa-paper-test")
        p = self.paper(real=False)
        setup["strategy_builder"](p)
        self.assertTrue(all(a.own_take_query_marker == "same_book" for a in p.session.router.adapters.values() if hasattr(a, "withheld")))
        q = self.paper(real=False)
        live_paper_setup("perp_perp_maker_taker_v1_18", overrides=["own_take_decisions=true"], case_label="own1-paper-test")["strategy_builder"](q)
        self.assertTrue(all(a.own_take_query_marker == "always" for a in q.session.router.adapters.values() if hasattr(a, "withheld")))
        with self.assertRaisesRegex(ValueError, "own_take_query_marker"):
            live_paper_setup("perp_perp_maker_taker_v1_18", overrides=["own_take_query_marker=same_book"], case_label="own1-fixa-paper-test")
