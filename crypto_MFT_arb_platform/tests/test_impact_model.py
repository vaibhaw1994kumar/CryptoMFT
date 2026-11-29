"""Owner 14 Nov, execution cost model step C: the impact interface (levels 1 to 3). Hand-calculated values; SYNTHETIC numbers, tests only, nothing here is a profit figure."""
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
        # Observed, not decided: Python's round() sends a tie to the EVEN tick, so 1.5 ticks -> 2 but 2.5 ticks -> 2 (the docstring says "nearest; half a tick or less rounds to zero").
        self.assertEqual([ticks(1.5), ticks(2.5)], [2, 2])


class UnsafeLevelsRefusedAtStartup(unittest.TestCase):
    """Owner 29 Nov, impact audit item 3: level 3 is refused at startup (R-1 double sale, R-2 two frames) and levels 2 and 3 on the backtester runtime (R-6: it would ignore them). The overlay's own
    mechanics stay testable (the classes below build SessionReplay directly); every run entry point refuses."""

    def test_the_rule(self):
        from crypto_stat_arb.simulation.impact import refuse_unsafe_impact
        for cfg in (None, ImpactConfig(), ImpactConfig(level=1)):
            refuse_unsafe_impact(cfg, runtime="session")
            refuse_unsafe_impact(cfg, runtime="backtester")
        refuse_unsafe_impact(ImpactConfig(level=2), runtime="session")                                     # level 2 is journal only on the session: allowed
        with self.assertRaisesRegex(ValueError, "R-1.*R-2"):
            refuse_unsafe_impact(ImpactConfig(level=3), runtime="session")
        for level in (2, 3):
            with self.assertRaisesRegex(ValueError, "R-6"):
                refuse_unsafe_impact(ImpactConfig(level=level), runtime="backtester")

    def test_the_session_command_refuses_impact_level_3_before_reading_any_data(self):
        import json
        import tempfile
        from new_backtest.batch_backtest import session_main
        with tempfile.TemporaryDirectory() as tmp:
            imp = Path(tmp) / "level3.json"
            imp.write_text(json.dumps({"level": 3, "form": "volume", "y": 0.1, "sigma_daily_bps": 500.0, "daily_volume": 1e7, "delta_volume": 0.5, "tau_s": 10.0}))
            with self.assertRaisesRegex(ValueError, "level 3 is refused"):
                session_main(["perp_perp_maker_taker_v1_18", str(Path(tmp) / "out"), "--recording", str(Path(tmp) / "no_such_recording"), "--date", "2026-10-30", "--impact", str(imp)])
            self.assertFalse((Path(tmp) / "out").exists())                                                # nothing was written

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
        self.assertEqual(o.counts, {"orders": 2, "orders_without_peak": 1})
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
        on, res = self.run_replay(ImpactConfig(cross_bybit_to_binance=0.0, cross_binance_to_bybit=0.0, **self.BIG))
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
    @unittest.expectedFailure
    def test_4_R1_level3_must_not_sell_the_same_level_twice(self):
        """R-1 (impact audit, reproduced): each taker walk runs on a fresh shifted copy of the book; every copy has the (1, 0) snapshot marker, so withheld takes stay keyed by shifted prices and
        point at the wrong levels once the shift changes. Level 3 is refused at startup (item 3); this pins the defect until R-1 is fixed."""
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
        self.assertEqual(real_prices([0, -1, 0], True), [100.0, 99.99, 99.99])               # TODAY: [100.0, 100.0, 100.0]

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
    @unittest.expectedFailure
    def test_8_each_level_of_a_refill_walk_fills_a_whole_number_of_lots(self):
        """Audit section 4 row 8: the refill ledger removes a FRACTIONAL size (50 e^-1 = 18.394), so the walk fills 31.606 at 100.00 and 8.394 at 99.99. The order total is a lot multiple; the
        per-level pieces are not, which no venue would print. Expected to fail until the refill walk is floored to the lot."""
        tq, a = OwnConsumptionTakerWalk.build(3.5)
        book = tq.core_book(*self.BOOK)
        self.order(tq, a, book, "a", "sell", "60", 2.0)
        q, px = self.order(tq, a, book, "b", "sell", "40", 5.5)                              # two levels: the piece at 100.00 follows from the average
        piece = (px - Decimal("99.99")) * q / Decimal("0.01")
        lot = Decimal("0.001")                                                               # the finest SOL lot of either venue
        self.assertEqual(piece % lot, 0, piece)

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
