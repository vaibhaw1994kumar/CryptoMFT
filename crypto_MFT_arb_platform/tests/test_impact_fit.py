"""Order 30 Nov, Part C (C1-C4): the impact-curve calibration moved from out/integration/cost/ into new_backtest (owner, 1 Dec), and the integrity rules of the fit.
Written BEFORE the modules (the failing first run is kept in out/integration/sim_integrity_30nov/partC/tests_before_build.log).

- C4: the repeat test on fake books, through the real taker walk of the replay's adapter (owner's corrected figures: total 200,023, average 100,011.50), and the sweep script's settings reference.
- C2: the definition of D recorded with every fit, Q and D in the same units, and the sampler's book-validity filter (one-sided, crossed, stale, incomplete band).
- C1: the register of dates already examined; March 2024 and the 29 Oct 2026 capture are DEBUGGING data only; sigma and V must come from the fit's own windows (no holdout leakage).
- C3: the fast block-bootstrap fit equals the plain grid fit; a negative intercept is REJECTED (owner, B3), never clipped or set to zero; boundary and fallback flags.
- B3/B4 contract with the build session: the settings keys calibrated_q_over_d_range, calibrated_q_over_v_range, calibrated_q_max_base, out_of_range "warn".
SYNTHETIC numbers only; no profit figure."""
import json
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from crypto_stat_arb.execution import CanonicalOrderRequest, OrderAction, OrderType, TimeInForce  # noqa: E402
from crypto_stat_arb.models import MarketEvent, Side  # noqa: E402
from crypto_stat_arb.orderbook import OrderBook as CoreBook  # noqa: E402
from crypto_stat_arb.simulation.fill_engine import MakerConfig, MakerExecutor  # noqa: E402
from crypto_stat_arb.simulation.order_book import OrderBook as FloatBook  # noqa: E402
from crypto_stat_arb.simulation.queue_adapter import QueueAwareVenueAdapter  # noqa: E402
from new_backtest.fill_model import EmpiricalFillModel  # noqa: E402

INSTR, VENUE, S = "BTC-USDT-PERP", "BINANCE", 1_000_000_000
ASKS = [["100000", "0.5"], ["100010", "0.7"], ["100020", "1.0"]]
BIDS = [["99990", "5"]]


def fake_book():
    book = CoreBook(VENUE, INSTR)
    book.apply(MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": VENUE, "instrument_id": INSTR, "exchange_ts_ns": S, "receive_ts_ns": S, "sequence": 1, "bids": BIDS, "asks": ASKS}))
    return book


def fresh_adapter():
    return QueueAwareVenueAdapter(VENUE, MakerExecutor(EmpiricalFillModel(), MakerConfig(fill_evidence="trade_confirm")), tick_size=10.0, maker_fee_bps=0.0, pair="BTCUSDT")


def buy_ioc(adapter, book, oid, qty="2", limit="100100"):
    r = CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id=oid, parent_opportunity_id="op", parent_order_id="p" + oid, instrument_id=INSTR, venue=VENUE, side=Side.BUY,
                                     price=Decimal(limit), quantity=Decimal(qty), order_type=OrderType.LIMIT, time_in_force=TimeInForce.IOC, post_only=False, created_ts_ns=2 * S)
    cb = adapter.handle(r, book)[-1]
    return cb.cumulative_filled_quantity, cb.average_price


class C4RepeatOnFakeBooks(unittest.TestCase):
    """C4: the same order on the same fresh book gives the same fill, twice. Owner's corrected figures (30 Nov): 0.5 x 100,000 + 0.7 x 100,010 + 0.8 x 100,020 = 200,023; 200,023 / 2 = 100,011.50."""

    def test_buy_2_walks_three_levels_total_200023_average_100011_50(self):
        q, avg = buy_ioc(fresh_adapter(), fake_book(), "a1")
        self.assertEqual(q, Decimal("2"))
        self.assertEqual(q * avg, Decimal("200023"))
        self.assertEqual(avg, Decimal("100011.50"))

    def test_a_second_run_on_a_fresh_book_and_adapter_is_identical(self):
        first = buy_ioc(fresh_adapter(), fake_book(), "a1")
        second = buy_ioc(fresh_adapter(), fake_book(), "a1")
        self.assertEqual(first, second)
        self.assertEqual(second, (Decimal("2"), Decimal("100011.50")))

    def test_a_reused_adapter_inherits_its_consumption_so_scenarios_must_not_share_one(self):
        """A source of difference between scenarios, recorded: the adapter withholds what it took until the book reflects it, so a second scenario run on the SAME adapter and book sees
        only 0.2 left at 100,020 (1.0 - 0.8). Each scenario needs its own book and adapter."""
        a, book = fresh_adapter(), fake_book()
        buy_ioc(a, book, "a1")
        q, avg = buy_ioc(a, book, "a2")
        self.assertEqual((q, avg), (Decimal("0.2"), Decimal("100020")))

    def test_a_reused_book_with_a_fresh_adapter_is_unchanged_because_the_walk_never_mutates_the_book(self):
        """The other half: the walk never writes into the book (our takes live in the adapter), so reusing the BOOK alone does not change the fill."""
        book = fake_book()
        buy_ioc(fresh_adapter(), book, "a1")
        self.assertEqual(buy_ioc(fresh_adapter(), book, "a2"), (Decimal("2"), Decimal("100011.50")))


class C4SweepScriptReference(unittest.TestCase):
    """C4 / audit P-1: the 14 Nov sweep script must point at the settings its three on-runs really used (impact_overlay_settings_first_fit.json), not the file overwritten at 16:59."""

    SCRIPT = ROOT.parent / "out" / "integration" / "cost" / "run_impact_sweep.sh"

    def test_every_impact_argument_names_the_first_fit_settings(self):
        if not self.SCRIPT.exists():
            self.skipTest("the sweep script is not in this tree")
        text = self.SCRIPT.read_text()
        refs = [part.split()[0].rstrip(";)&") for part in text.split("--impact ")[1:]]
        self.assertEqual(len(refs), 3)
        for ref in refs:
            self.assertTrue(ref.endswith("impact_overlay_settings_first_fit.json"), ref)


class C2BookValidity(unittest.TestCase):
    """C2 / audit K-7: the sampler used to require only two non-empty sides. Now each grid point carries a validity code; a run whose start or end point is invalid is dropped and counted."""

    def setUp(self):
        from new_backtest import impact_prep
        self.P = impact_prep

    def book(self, bids, asks, ts=100.0):
        b = FloatBook("bybit", "SOLUSDT", "hybrid")
        b.apply_snapshot(bids, asks, ts)
        return b

    def test_a_good_book_is_valid(self):
        b = self.book([[100.0, 5.0], [99.0, 5.0]], [[100.01, 5.0], [101.0, 5.0]])
        self.assertEqual(self.P.validity_code(b, 100.5), 0)

    def test_one_sided_crossed_stale_and_incomplete_books_are_each_flagged(self):
        one = self.book([[100.0, 5.0]], [])
        self.assertTrue(self.P.validity_code(one, 100.1) & self.P.ONE_SIDED)
        crossed = FloatBook("bybit", "SOLUSDT", "hybrid", message_atomic=True)                    # the book repairs a cross at a snapshot or after each delta; only mid-message is a cross visible
        crossed.apply_snapshot([[100.0, 5.0], [99.0, 1.0]], [[100.01, 5.0], [101.0, 1.0]], 100.0)
        crossed.apply_delta("bid", 100.02, 5.0, "update", 100.05)
        self.assertTrue(self.P.validity_code(crossed, 100.1) & self.P.CROSSED)
        good = self.book([[100.0, 5.0], [99.0, 5.0]], [[100.01, 5.0], [101.0, 5.0]])
        self.assertTrue(self.P.validity_code(good, 101.5, max_age_s=1.0) & self.P.STALE)
        self.assertFalse(self.P.validity_code(good, 100.9, max_age_s=1.0) & self.P.STALE)
        thin = self.book([[100.0, 5.0], [99.0, 5.0]], [[100.01, 5.0], [100.02, 5.0]])           # the ask side ends inside 10 bps of its touch: D_10 is a lower bound
        self.assertTrue(self.P.validity_code(thin, 100.1, band_bps=10.0) & self.P.DEPTH_INCOMPLETE)

    def test_runs_starting_or_ending_on_an_invalid_grid_point_are_dropped_and_counted(self):
        from new_backtest import impact_fit as F
        win, hours = synthetic_window()
        all_runs = F.runs_of(win, hours, "bybit", "binance", 0.1, "w")
        win["bybit"]["valid"] = np.ones(len(win["bybit"]["t"]), bool)
        win["bybit"]["valid"][0:50] = False                                                       # the first 5 s of the grid are invalid
        kept = F.runs_of(win, hours, "bybit", "binance", 0.1, "w", require_valid=True)
        self.assertGreater(kept["dropped_invalid"], 0)
        self.assertEqual(kept["n"] + kept["dropped_invalid"], all_runs["n"])
        self.assertTrue((kept["ts"] >= win["bybit"]["t"][50] - 0.1).all())

    def test_the_core_bits_ignore_the_depth_band_which_only_form_a_needs(self):
        from new_backtest import impact_fit as F
        win, hours = synthetic_window()
        n_all = F.runs_of(win, hours, "bybit", "binance", 0.1, "w")["n"]
        win["bybit"]["vcode"] = np.full(len(win["bybit"]["t"]), self.P.DEPTH_INCOMPLETE, dtype=np.uint8)
        win["bybit"]["valid"] = win["bybit"]["vcode"] == 0
        self.assertEqual(F.runs_of(win, hours, "bybit", "binance", 0.1, "w", require_valid=F.CORE_BITS)["n"], n_all)
        self.assertEqual(F.runs_of(win, hours, "bybit", "binance", 0.1, "w", require_valid=True)["n"], 0)

    def test_eighty_levels_of_a_0_001_tick_book_do_not_reach_10_bps(self):
        """C2 finding (1 Dec): March 2024 Bybit SOLUSDT has a 0.001 tick, so the 14 Nov sampler's best 80 levels end about 6 bps from a ~125 touch: D_10 is truncated."""
        asks = [[round(125.0 + 0.001 * i, 3), 1.0] for i in range(150)]
        bids = [[round(124.999 - 0.001 * i, 3), 1.0] for i in range(150)]
        b = self.book(bids, asks)
        self.assertAlmostEqual(self.P.reach_bps(b, "ask"), 0.079 / 125.0 * 1e4, places=6)
        self.assertFalse(self.P.band_complete(b, "ask", 10.0))
        self.assertTrue(self.P.band_complete(b, "ask", 5.0))
        self.assertTrue(self.P.validity_code(b, 100.1) & self.P.DEPTH_INCOMPLETE)
        self.assertAlmostEqual(self.P.depth_held(b, "ask")[1], 63.0)                           # every held level within 5 bps (125.000..125.062): 63 levels of 1.0
        self.assertAlmostEqual(self.P.depth_all(b, "ask")[1], 63.0)                            # 63 < 80 levels: the capped and the held D_5 agree
        self.assertLess(self.P.depth_all(b, "ask")[2], self.P.depth_held(b, "ask")[2])         # D_10: the cap at 80 levels understates it

    def test_require_valid_without_flags_is_refused(self):
        from new_backtest import impact_fit as F
        win, hours = synthetic_window()
        with self.assertRaises(ValueError):
            F.runs_of(win, hours, "bybit", "binance", 0.1, "w", require_valid=True)


class C2DefinitionOfD(unittest.TestCase):
    def test_the_record_names_every_required_field_and_q_and_d_share_units(self):
        from new_backtest import impact_fit as F
        rec = F.depth_definition(k_bps=10.0, venue="bybit")
        for key in ("exchange", "instrument", "side_consumed", "band", "reference_price", "time_of_measurement", "book_validity", "units_D", "units_Q",
                    "stale_books", "crossed_books", "incomplete_books"):
            self.assertIn(key, rec)
        self.assertEqual(rec["units_D"], rec["units_Q"])


class C1DateRegister(unittest.TestCase):
    def test_march_2024_and_the_29_oct_capture_are_debugging_only(self):
        from new_backtest import impact_fit as F
        for name in ("2024-03-01", "2024-03-08", "2024-03-11", "2024-03-13", "2024-03-15", "capture_2026-10-29", "2026-10-29"):
            with self.assertRaises(ValueError, msg=name):
                F.assert_final_score_allowed(name)

    def test_an_unexamined_recording_may_carry_a_final_score(self):
        from new_backtest import impact_fit as F
        F.assert_final_score_allowed("2027-01-15")

    def test_sigma_and_v_must_come_from_the_windows_the_curve_was_fitted_on(self):
        from new_backtest import impact_fit as F
        with self.assertRaisesRegex(ValueError, "leak"):
            F.check_sigma_v_source(fit_windows=["2024-03-01", "2024-03-08"], sigma_v_windows=["capture_2026-10-29"])
        F.check_sigma_v_source(fit_windows=["2024-03-01", "2024-03-08"], sigma_v_windows=["2024-03-01", "2024-03-08"])


class C3FitAndBootstrap(unittest.TestCase):
    def setUp(self):
        from new_backtest import impact_fit as F
        self.F = F
        rng = np.random.default_rng(7)
        self.n = 3000
        self.Q = rng.lognormal(0.0, 1.0, self.n)
        self.D = rng.lognormal(3.0, 0.5, self.n)
        self.y = 0.3 + 2.0 * (self.Q / self.D) ** 0.5 + rng.normal(0, 0.5, self.n)
        self.blocks = np.repeat(np.arange(30), self.n // 30)

    def test_the_fast_sums_fit_equals_the_grid_fit_of_the_whole_sample(self):
        plain = self.F.fit_a(self.Q, self.D, self.y)
        fast = self.F.fit_a_from_sums(self.F.block_sums_a(self.Q, self.D, self.y, self.blocks).sum(axis=0))
        self.assertEqual(plain["delta"], fast["delta"])
        self.assertAlmostEqual(plain["a"], fast["a"], places=7)
        self.assertAlmostEqual(plain["b"], fast["b"], places=7)
        sig, V = np.full(self.n, 500.0), np.full(self.n, 1e6)
        pb = self.F.fit_b(self.Q, sig, V, self.y)
        fb = self.F.fit_b_from_sums(self.F.block_sums_b(self.Q, sig, V, self.y, self.blocks).sum(axis=0))
        self.assertEqual(pb["delta"], fb["delta"])
        self.assertAlmostEqual(pb["Y"], fb["Y"], places=9)

    def test_the_bootstrap_reports_an_interval_with_its_blocks_and_edge_shares(self):
        out = self.F.bootstrap_a(self.Q, self.D, self.y, self.blocks, reps=200, seed=1)
        for p in ("a", "b", "delta"):
            lo, hi = out["ci95"][p]
            self.assertLessEqual(lo, out["value"][p])
            self.assertGreaterEqual(hi, out["value"][p])
        self.assertEqual(out["n_blocks"], 30)
        for key in ("share_delta_at_grid_edge", "share_b_fallback", "share_a_negative", "seed", "reps"):
            self.assertIn(key, out)
        self.assertEqual(out, self.F.bootstrap_a(self.Q, self.D, self.y, self.blocks, reps=200, seed=1))      # same seed, same interval

    def test_a_negative_intercept_is_rejected_and_never_clipped(self):
        y = -0.5 + 2.0 * (self.Q / self.D) ** 0.5
        f = self.F.fit_a_detail(self.Q, self.D, y)
        self.assertLess(f["a"], 0)
        verdict = self.F.admissibility_a(f)
        self.assertEqual(verdict["status"], "REJECTED")
        self.assertAlmostEqual(f["a"], -0.5, places=6)                                                       # the reported value is the fitted one, not 0

    def test_the_b_fallback_and_the_grid_edge_are_flagged(self):
        y = 5.0 - 2.0 * (self.Q / self.D) ** 0.5                                                             # falls with size: every delta gives b < 0, the fit falls back to (mean, 0)
        f = self.F.fit_a_detail(self.Q, self.D, y)
        self.assertTrue(f["b_fallback"])
        self.assertIn("b fell back to 0", " ".join(self.F.admissibility_a(f)["warnings"]))
        flat = self.F.fit_a_detail(self.Q, self.D, 0.3 + 2.0 * (self.Q / self.D) ** 0.2)
        self.assertTrue(flat["delta_at_grid_edge"])


class B3B4SettingsContract(unittest.TestCase):
    def test_settings_carry_the_range_keys_and_warn_by_default(self):
        from new_backtest import impact_fit as F
        Q = np.array([1.0, 2.0, 50.0]); D = np.array([100.0, 40.0, 500.0]); V = np.array([1e6, 1e6, 1e6])
        r = F.calibrated_ranges(Q_a=Q, D_a=D, Q_b=Q, V_b=V)
        self.assertEqual(r["calibrated_q_over_d_range"], [0.01, 0.1])
        self.assertEqual(r["calibrated_q_over_v_range"], [1e-6, 5e-5])
        self.assertEqual(r["calibrated_q_max_base"], 50.0)
        self.assertEqual(r["out_of_range"], "warn")

    def test_a_settings_file_is_never_overwritten(self):
        from new_backtest import impact_fit as F
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            F.write_new_json(p, {"x": 1})
            with self.assertRaises(FileExistsError):
                F.write_new_json(p, {"x": 2})
            self.assertEqual(json.loads(p.read_text()), {"x": 1})

    def test_every_input_is_pinned_by_sha256(self):
        from new_backtest import impact_fit as F
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.bin"
            p.write_bytes(b"abc")
            self.assertEqual(F.sha256_file(p), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")


# ---------------------------------------------------------------------------------------------------------------------------------------------------
# Part C2 (2 Dec, the open items of the 29 Nov brief): Instruction 3 (stratification), Instruction 8 (model comparison), Instruction 2 (band sensitivity).
# Written BEFORE the code (the failing first run is kept in out/integration/sim_integrity_30nov/partC2/tests_before_build.log). SYNTHETIC numbers only.
# ---------------------------------------------------------------------------------------------------------------------------------------------------

def window_with_touch():
    win, hours = synthetic_window()
    for v in ("bybit", "binance"):
        win[v]["bid"] = win[v]["mid"] - 0.005
        win[v]["ask"] = win[v]["mid"] + 0.005
    return win, hours


class C2PrepTouch(unittest.TestCase):
    def test_the_touch_is_recorded_only_when_asked_so_the_default_arrays_are_unchanged(self):
        from new_backtest import impact_prep as P
        plain, touch = P.Sampler(validity=False), P.Sampler(validity=False, touch=True)
        for smp in (plain, touch):
            smp.tick(0.0, True, lambda: 100.0, lambda: [1.0, 2.0, 3.0], lambda: [1.0, 2.0, 3.0], touch=lambda: (99.99, 100.01))
            smp.tick(0.25, True, lambda: 100.0, lambda: [1.0, 2.0, 3.0], lambda: [1.0, 2.0, 3.0], touch=lambda: (99.98, 100.02))
        a, b = plain.arrays(), touch.arrays()
        self.assertNotIn("bid", a)
        self.assertEqual(sorted(set(b) - set(a)), ["ask", "bid"])
        self.assertEqual(list(b["bid"]), [99.99, 99.98, 99.98])                    # each call passes the state held before its event: 0.0 from the first, 0.1 and 0.2 from the second
        for k in a:
            np.testing.assert_array_equal(a[k], b[k])


class C2Instruction3Stratification(unittest.TestCase):
    def setUp(self):
        from new_backtest import impact_fit as F
        self.F = F

    def test_pre_run_features_do_not_change_when_data_after_the_run_start_changes(self):
        win, hours = window_with_touch()
        r = self.F.runs_of(win, hours, "bybit", "binance", 0.1, "w")
        f1 = self.F.pre_run_features(win, r, "bybit", "binance", lookback=10.0)              # the synthetic window is 60 s long: a 10 s look-back keeps the features defined
        j = r["n"] // 2
        cut = r["ts"][j]
        late = win["bybit"]["tr_t"] >= cut                                                  # every print at or after this run's start, and every mid after it
        win["bybit"]["tr_v"] = np.where(late, win["bybit"]["tr_v"] * 7.0, win["bybit"]["tr_v"])
        win["bybit"]["mid"] = np.where(win["bybit"]["t"] > cut, win["bybit"]["mid"] * 1.01, win["bybit"]["mid"])
        f2 = self.F.pre_run_features(win, r, "bybit", "binance", lookback=10.0)
        for k in ("vol_pre_bps", "prior_volume", "flow_prior", "opp_vol_prior", "spread_bps"):
            self.assertTrue(np.isfinite(f1[k][j]), k)
            self.assertEqual(f1[k][j], f2[k][j], k)

    def test_participation_with_no_prior_volume_is_missing_not_infinite(self):
        win, hours = window_with_touch()
        r = self.F.runs_of(win, hours, "bybit", "binance", 0.1, "w")
        f = self.F.pre_run_features(win, r, "bybit", "binance")
        self.assertEqual(f["prior_volume"][0], 0.0)                                         # the first run has no print before it
        self.assertTrue(np.isnan(f["participation"][0]))
        self.assertTrue(np.isfinite(f["participation"][-1]))

    def test_without_a_touch_the_spread_is_missing(self):
        win, hours = synthetic_window()
        r = self.F.runs_of(win, hours, "bybit", "binance", 0.1, "w")
        self.assertTrue(np.isnan(self.F.pre_run_features(win, r, "bybit", "binance")["spread_bps"]).all())

    def test_edges_come_from_train_only(self):
        train = {"w1": {"x": np.arange(1.0, 101.0)}}
        select = {"w2": {"x": np.arange(1000.0, 1100.0)}}
        e = self.F.edges_from_train(train, "x")
        np.testing.assert_allclose(e, np.percentile(np.arange(1.0, 101.0), [100 / 3, 200 / 3]))
        self.assertEqual(list(self.F.bucket(select["w2"]["x"][:2], e)), [2, 2])

    def test_duration_has_a_single_print_bucket_then_terciles_of_the_rest(self):
        d = np.r_[np.zeros(50), np.arange(1.0, 31.0)]
        e = self.F.duration_edges(d)
        self.assertEqual(list(self.F.bucket(np.array([0.0, 1.0, 15.0, 30.0]), e)), [0, 1, 2, 3])

    def test_spread_buckets_are_one_two_and_three_or_more_ticks(self):
        g = {"bid": np.array([99.999, 99.998, 99.997]), "ask": np.array([100.0, 100.0, 100.0]), "mid": np.array([100.0, 100.0, 100.0])}
        e = self.F.spread_edges([g])
        self.assertAlmostEqual(e["tick"], 0.001)
        tick_bps = 0.001 / 100.0 * 1e4
        self.assertEqual(list(self.F.bucket(np.array([1, 2, 3, 5]) * tick_bps * 1.1, e["edges_bps"])), [0, 1, 2, 2])     # 10% above the TRAIN mid: still 1, 2, 3+

    def test_a_cell_below_the_minimum_is_insufficient_and_not_fitted(self):
        rng = np.random.default_rng(1)
        n = self.F.MIN_CELL - 1
        out = self.F.cell_summary(np.ones(n, bool), np.ones(n), {h: np.ones(n) for h in self.F.HORIZONS}, np.ones(n), np.arange(n) // 10, rng, reps=50)
        self.assertEqual(out["status"], "INSUFFICIENT")
        self.assertEqual(out["n"], n)
        self.assertNotIn("Y_at_pooled_delta", out)
        big = self.F.MIN_CELL + 50
        z = np.linspace(0.1, 1.0, big)
        out = self.F.cell_summary(np.ones(big, bool), 0.5 * z, {h: 0.3 * z for h in self.F.HORIZONS}, z, np.arange(big) // 10, rng, reps=50)
        self.assertEqual(out["status"], "FITTED")
        self.assertAlmostEqual(out["Y_at_pooled_delta"], 0.5)
        self.assertEqual(len(out["Y_ci95"]), 2)

    def test_shrinkage_uses_the_adverse_table_helper_n_over_n_plus_k(self):
        side = np.array(["ask"] * 9 + ["ask"])
        x = np.r_[np.zeros(9), np.ones(1) * 10.0]
        y = {0.0: np.r_[np.zeros(9), np.full(1, -10.0)]}
        cells = self.F.shrunk_cells(side, "vol", x, (5.0,), y, shrink_k=3.0)
        self.assertAlmostEqual(cells["ask|1"]["est"]["0"], (1 * -10.0 + 3.0 * -1.0) / (1 + 3.0))
        self.assertAlmostEqual(cells["ask|0"]["est"]["0"], (9 * 0.0 + 3.0 * -1.0) / (9 + 3.0))
        with self.assertRaises(ValueError):
            self.F.shrunk_cells(side, "participation", x, (5.0,), y, shrink_k=3.0)       # not a dimension of the helper: no shrinkage, never a renamed field


class C2Instruction8ModelComparison(unittest.TestCase):
    def setUp(self):
        from new_backtest import impact_fit as F
        self.F = F
        rng = np.random.default_rng(3)
        self.n = 4000
        self.Q = rng.lognormal(0.0, 1.0, self.n)
        self.D = rng.lognormal(3.0, 0.5, self.n)
        self.noise = rng.normal(0, 0.3, self.n)

    def test_a_nonnegative_intercept_binds_at_zero_and_then_equals_the_power_form(self):
        y = -0.5 + 2.0 * (self.Q / self.D) ** 0.5 + self.noise
        f = self.F.fit_a_nonneg(self.Q, self.D, y)
        self.assertEqual(f["a"], 0.0)
        self.assertTrue(f["a_bound"])
        g = self.F.fit_power(self.Q, self.D, y)
        self.assertEqual(f["delta"], g["delta"])
        self.assertAlmostEqual(f["b"], g["b"], places=10)
        free = self.F.fit_a(self.Q, self.D, y)
        self.assertLess(free["a"], 0)                                                       # the unconstrained fit is the rejected one

    def test_when_the_bound_binds_the_two_forms_share_one_row_not_two_draws(self):
        y = -0.5 + 2.0 * (self.Q / self.D) ** 0.5 + self.noise
        half = self.n // 2
        blocks, sig, V = np.arange(self.n) // 100, np.full(self.n, 800.0), np.full(self.n, 1e6)
        cut = lambda sl: dict(Q=self.Q[sl], D=self.D[sl], y=y[sl], sig=sig[sl], V=V[sl], blocks=blocks[sl])
        out = self.F.compare_forms(cut(slice(0, half)), cut(slice(half, None)), np.random.default_rng(1), reps=100)
        a, p = out["forms"]["a_nonneg"], out["forms"]["power_depth"]
        self.assertTrue(a["identical_to"].startswith("power_depth"))
        self.assertEqual(a["minus_null_ci95"], p["minus_null_ci95"])
        self.assertNotIn("a_nonneg", out["ranking_by_mae"])

    def test_the_other_venues_flow_is_bucketed_negative_zero_positive(self):
        self.assertEqual(list(self.F.bucket(np.array([-3.0, 0.0, 2.0]), self.F.sign_edges())), [0, 1, 2])

    def test_a_positive_intercept_is_kept_free(self):
        y = 0.4 + 2.0 * (self.Q / self.D) ** 0.5 + self.noise
        f = self.F.fit_a_nonneg(self.Q, self.D, y)
        self.assertFalse(f["a_bound"])
        free = self.F.fit_a(self.Q, self.D, y)
        self.assertEqual((f["a"], f["b"], f["delta"]), (free["a"], free["b"], free["delta"]))

    def test_the_fixed_delta_forms_recover_their_coefficient(self):
        x = self.Q / self.D
        self.assertAlmostEqual(self.F.fit_power(self.Q, self.D, 3.0 * x, delta=1.0)["b"], 3.0)
        self.assertAlmostEqual(self.F.fit_power(self.Q, self.D, 3.0 * x ** 0.5, delta=0.5)["b"], 3.0)
        sig, V = np.full(self.n, 800.0), np.full(self.n, 1e6)
        self.assertAlmostEqual(self.F.fit_b_fixed(self.Q, sig, V, 0.2 * sig * (self.Q / V) ** 0.5, 0.5)["Y"], 0.2)

    def test_the_comparison_reports_each_form_against_the_null_with_an_interval(self):
        y = 2.0 * (self.Q / self.D) ** 0.5 + self.noise
        half = self.n // 2
        blocks = np.arange(self.n) // 100
        sig, V = np.full(self.n, 800.0), np.full(self.n, 1e6)
        tr = dict(Q=self.Q[:half], D=self.D[:half], y=y[:half], sig=sig[:half], V=V[:half], blocks=blocks[:half])
        se = dict(Q=self.Q[half:], D=self.D[half:], y=y[half:], sig=sig[half:], V=V[half:], blocks=blocks[half:])
        out = self.F.compare_forms(tr, se, np.random.default_rng(1), reps=200)
        for form in ("a_free_REJECTED_reference", "a_nonneg", "power_depth", "linear_depth", "sqrt_depth", "volume", "sqrt_volume"):
            self.assertIn(form, out["forms"])
        sq = out["forms"]["sqrt_depth"]
        self.assertLess(sq["mae"], out["null"]["mae"])
        self.assertLess(sq["minus_null_ci95"][1], 0)
        self.assertTrue(sq["beats_null"])
        self.assertIn("identical_to", out["forms"]["a_nonneg"])                             # here a >= 0 does not bind (true a = 0), or it binds and is the power form
        self.assertIn("second look, debugging data", out["label"])


    def test_the_imbalance_form_recovers_c_and_lambda_and_changes_no_other_number(self):
        """Step 12.1 (build instructions of 7 Dec): peak = beta(D) x Q, beta(D) = c / D^lambda, beside the existing forms. By hand, TRAIN made from c = 3, lambda = 0.5:
          Q = 1, 2, 4, 2 and D = 1, 4, 4, 16 give beta = 3, 1.5, 1.5, 0.75 and y = 3, 3, 6, 1.5. With x = Q / sqrt(D) = 1, 1, 2, 0.5: c = sum(xy) / sum(xx) = 18.75 / 6.25 = 3.
          SELECT Q = 2, 4 and D = 4, 1, observed 3.5 and 11: predicted 3 and 12, errors 0.5 and 1, MAE 0.75, bias +0.25. Null = TRAIN's mean 3.375: errors 0.125 and 7.625, MAE 3.875.
          TRAIN depth quartiles of 1, 4, 4, 16: 3.25, 4, 7, so beta = 3 / sqrt(3.25), 1.5, 3 / sqrt(7)."""
        F = self.F
        tr = dict(Q=np.array([1.0, 2.0, 4.0, 2.0]), D=np.array([1.0, 4.0, 4.0, 16.0]), y=np.array([3.0, 3.0, 6.0, 1.5]), sig=np.full(4, 800.0), V=np.full(4, 1e6), blocks=np.array([0, 0, 1, 1]))
        se = dict(Q=np.array([2.0, 4.0]), D=np.array([4.0, 1.0]), y=np.array([3.5, 11.0]), sig=np.full(2, 800.0), V=np.full(2, 1e6), blocks=np.array([0, 1]))
        off = F.compare_forms(tr, se, np.random.default_rng(1), reps=50)
        on = F.compare_forms(tr, se, np.random.default_rng(1), reps=50, imbalance_form=True)
        self.assertNotIn("imbalance_beta_depth", off)
        got = on.pop("imbalance_beta_depth")
        self.assertEqual(json.dumps(on, sort_keys=True, default=str), json.dumps(off, sort_keys=True, default=str))      # every existing number and interval is as before; the ranking too
        self.assertAlmostEqual(got["fit"]["c"], 3.0, places=12)
        self.assertEqual((got["fit"]["lambda"], got["fit"]["n"]), (0.5, 4))
        self.assertAlmostEqual(got["mae"], 0.75, places=12)
        self.assertAlmostEqual(got["bias_pred_minus_obs"], 0.25, places=12)
        self.assertAlmostEqual(got["minus_null"], 0.75 - 3.875, places=12)
        q = got["beta_at_train_depth_quartiles"]
        self.assertEqual([q[k]["depth"] for k in ("q25", "q50", "q75")], [3.25, 4.0, 7.0])
        for k, want in (("q25", 3.0 / 3.25 ** 0.5), ("q50", 1.5), ("q75", 3.0 / 7.0 ** 0.5)):
            self.assertAlmostEqual(q[k]["beta"], want, places=12)
        self.assertFalse(got["in_ranking"])
        self.assertIn("TRADE imbalance", got["label"])
        # Step 12.2: R squared. TRAIN is fitted exactly (sse 0), so 1. SELECT against TRAIN's mean: errors 0.5 and 1 (squares 1.25); the null's 0.125 and 7.625 (squares 58.15625).
        self.assertAlmostEqual(got["fit"]["r2_train"], 1.0, places=12)
        self.assertAlmostEqual(got["r2_select_against_train_mean"], 1.0 - 1.25 / 58.15625, places=12)
        nodepth = F.compare_forms({**tr, "D": None}, {**se, "D": None}, np.random.default_rng(1), reps=50, imbalance_form=True)
        self.assertEqual(nodepth["imbalance_beta_depth"], {"status": "NOT_AVAILABLE: no depth for this venue"})


class Step12RecordedDays(unittest.TestCase):
    """Step 12.2 (build instructions of 7 Dec): the fit can be pointed at recorded days from the command line. No number of the March run changes."""

    def test_the_fit_command_passes_the_windows_and_the_binance_depth_flag(self):
        from unittest import mock
        from new_backtest import impact_fit as F
        with mock.patch.object(F, "partc2") as fit:
            F.main(["partc2", "npz", "out"])                                                     # as before: no window is named, so the function's March defaults apply
            F.main(["partc2", "npz", "out", "--train", "capture_2026-10-29", "--select", "capture_2026-10-30", "--binance-depth", "--imbalance-form"])
        (a0, k0), (a1, k1) = fit.call_args_list[0], fit.call_args_list[1]
        self.assertEqual(a0, ("npz", "out"))
        self.assertNotIn("windows_train", k0)
        self.assertNotIn("windows_select", k0)
        self.assertEqual((k0["binance_depth"], k0["imbalance_form"]), (False, False))
        self.assertEqual((k1["windows_train"], k1["windows_select"], k1["binance_depth"], k1["imbalance_form"]), (("capture_2026-10-29",), ("capture_2026-10-30",), True, True))

    def test_a_window_may_not_be_fitted_and_scored(self):
        from new_backtest import impact_fit as F
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError, "both TRAIN and SELECT"):                    # before any file is read: the folder is empty
                F.partc2(d, d, windows_train=("2024-03-01",), windows_select=("2024-03-08", "2024-03-01"))
            self.assertEqual(list(Path(d).iterdir()), [])

    def test_the_capture_command_passes_the_day(self):
        from unittest import mock
        from new_backtest import impact_prep as P
        with mock.patch.object(P, "prep_capture") as prep:
            P.main(["capture", "rec", "out.npz", "--validity"])
            P.main(["capture", "rec", "out.npz", "--validity", "--day", "2026-10-30"])
        self.assertEqual([c.kwargs.get("day") for c in prep.call_args_list], ["2026-10-29", "2026-10-30"])       # the default is the day the function always used
        self.assertEqual(prep.call_args_list[1].args, ("rec", "out.npz", True))


class Step6ArrivalSamples(unittest.TestCase):
    """Step 6 (build instructions of 7 Dec; owner 7 Dec: "Yes, add it"): arrival-cost samples from the RECORDED hedge-venue book, one per public print on the maker venue. The sample is the
    cost chain's routing drift, sgn x (H2 - H3) / P x 10,000: H2 the hedge venue's VWAP for the size when the print is received, H3 the same `delay_s` later, P the print's price."""

    def _run(self, script, sizes, delay_s=0.040, **kw):
        from unittest import mock
        from crypto_stat_arb.models import TradeEvent
        from new_backtest import impact_prep as P
        hedge = FloatBook("binance", "SOLUSDT")
        views = {"bybit": FloatBook("bybit", "SOLUSDT"), "binance": hedge}

        def trade(ts, side, px):
            return TradeEvent(event_id="e", venue="bybit", instrument_id="SOLUSDT", trade_id="t", exchange_ts_ns=round(ts * 1e9), source_ts_ns=round(ts * 1e9), receive_ts_ns=round(ts * 1e9),
                              price=Decimal(str(px)), quantity=Decimal("1"), aggressor_side=side)

        def walk(session_dir, out_npz=None, validity=False, observer=None, **kw):              # stands in for prep_capture: the observer sees each event BEFORE it is applied
            for kind, ts, x, y in script:
                observer(trade(ts, x, y) if kind == "trade" else object(), ts, "bybit" if kind == "trade" else "binance", views)
                if kind == "book":
                    hedge.apply_snapshot(x, y, ts)
            return {}

        with mock.patch.object(P, "prep_capture", side_effect=walk):
            return P.arrival_samples("rec", sizes, delay_s, **kw)

    def test_samples_by_hand_for_both_sides_with_every_dropped_case_counted(self):
        """Hedge book at 9.99 s: bids 100.00 x 2, 99.90 x 10; asks 100.10 x 2, 100.20 x 10.
        10.000 s, a taker SELL on the maker venue at 100.0 (two prints in one message: one decision). The hedge sells: H2(1) = 100.00, H2(5) = (2 x 100.00 + 3 x 99.90) / 5 = 99.94.
          The bids become 99.95 x 2, 99.90 x 10 at 10.020 s. At 10.040 s: H3(1) = 99.95, H3(5) = (2 x 99.95 + 3 x 99.90) / 5 = 99.92. Samples +5.0 and +2.0 bps.
        20.000 s, a print while the hedge book is 9.95 s old: not valid, no sample.
        30.000 s, a taker BUY at 100.1. The hedge buys: H2(1) = 100.10, H2(5) = (2 x 100.10 + 3 x 100.20) / 5 = 100.16. The asks become 100.05 x 2, 100.20 x 10 at 30.020 s:
          H3(1) = 100.05, H3(5) = 100.14. Samples -(0.05 / 100.1) and -(0.02 / 100.1) x 10,000: favourable, the sign is kept.
        30.070 s, a print with no data 40 ms later: counted, no sample. 500 SOL is never fillable: counted at each of the three valid decisions."""
        b0, a0 = [[100.00, 2.0], [99.90, 10.0]], [[100.10, 2.0], [100.20, 10.0]]
        b1, a1 = [[99.95, 2.0], [99.90, 10.0]], [[100.05, 2.0], [100.20, 10.0]]
        script = [("book", 9.99, b0, a0), ("trade", 10.000, "SELL", 100.0), ("trade", 10.000, "SELL", 99.99), ("book", 10.020, b1, a0), ("book", 10.050, b1, a0),
                  ("trade", 20.000, "BUY", 100.1),
                  ("book", 29.99, b1, a0), ("trade", 30.000, "BUY", 100.1), ("book", 30.020, b1, a1), ("book", 30.060, b1, a1),
                  ("trade", 30.070, "SELL", 100.0)]
        samples, counts = self._run(script, [1, 5, 500])
        self.assertEqual(sorted(samples), [("BINANCE", "1", "all"), ("BINANCE", "5", "all"), ("BINANCE", "500", "all")])
        one, five = samples[("BINANCE", "1", "all")], samples[("BINANCE", "5", "all")]
        for got, want in zip(one, [5.0, -0.05 / 100.1 * 1e4]):
            self.assertAlmostEqual(got, want, places=7)
        for got, want in zip(five, [2.0, -0.02 / 100.1 * 1e4]):
            self.assertAlmostEqual(got, want, places=7)
        self.assertEqual((len(one), len(five), samples[("BINANCE", "500", "all")]), (2, 2, []))
        self.assertEqual({k: counts[k] for k in ("decisions", "samples", "hedge_book_not_valid_at_decision", "size_not_fillable_at_decision", "hedge_book_not_valid_at_arrival",
                                                 "size_not_fillable_at_arrival", "no_data_after_the_decision")},
                         {"decisions": 4, "samples": 4, "hedge_book_not_valid_at_decision": 1, "size_not_fillable_at_decision": 3, "hedge_book_not_valid_at_arrival": 0,
                          "size_not_fillable_at_arrival": 0, "no_data_after_the_decision": 1})
        self.assertAlmostEqual(counts["last_ts"], 30.07, places=6)

    def test_step5b_regime_cells_take_the_bucket_of_the_decision_second(self):
        """Gap closed 8 Dec: with regimes=True every sample is also kept under '<dimension>:<bucket>' of its DECISION second, the maker venue's book sampled once a second (as the replay's
        lifecycle report), bucketed by the terciles of the day's seconds. Maker book: bid 100.00 x 1 / ask 100.02 x 1 (spread 2.0 bps) until 29.98 s, then 100.00 x 10 / 100.10 x 10
        (spread 9.995 bps). Seconds sampled: 9, 10, 20, 29 at 2.0 bps, 30 at 9.995 bps: the cuts are (2.0, 2.0), so the 10 s decision is spread:low and the 30 s decision spread:high."""
        from unittest import mock
        from crypto_stat_arb.models import TradeEvent
        from new_backtest import impact_prep as P
        hedge, maker = FloatBook("binance", "SOLUSDT"), FloatBook("bybit", "SOLUSDT")
        views = {"bybit": maker, "binance": hedge}
        b0, a0 = [[100.00, 2.0], [99.90, 10.0]], [[100.10, 2.0], [100.20, 10.0]]
        b1, a1 = [[99.95, 2.0], [99.90, 10.0]], [[100.05, 2.0], [100.20, 10.0]]
        script = [("mbook", 9.98, [[100.00, 1.0]], [[100.02, 1.0]]), ("book", 9.99, b0, a0), ("trade", 10.000, "SELL", 100.0), ("book", 10.020, b1, a0), ("book", 10.050, b1, a0),
                  ("trade", 20.000, "BUY", 100.1), ("mbook", 29.98, [[100.00, 10.0]], [[100.10, 10.0]]),
                  ("book", 29.99, b1, a0), ("trade", 30.000, "BUY", 100.1), ("book", 30.020, b1, a1), ("book", 30.060, b1, a1)]

        def walk(session_dir, out_npz=None, validity=False, observer=None, **kw):
            for kind, ts, x, y in script:
                if kind == "trade":
                    ev = TradeEvent(event_id="e", venue="bybit", instrument_id="SOLUSDT", trade_id="t", exchange_ts_ns=round(ts * 1e9), source_ts_ns=round(ts * 1e9),
                                    receive_ts_ns=round(ts * 1e9), price=Decimal(str(y)), quantity=Decimal("1"), aggressor_side=x)
                    observer(ev, ts, "bybit", views)
                else:
                    observer(object(), ts, "bybit" if kind == "mbook" else "binance", views)
                    (maker if kind == "mbook" else hedge).apply_snapshot(x, y, ts)
            return {}
        with mock.patch.object(P, "prep_capture", side_effect=walk):
            samples, counts = P.arrival_samples("rec", [1], 0.040, regimes=True)
            plain, _ = P.arrival_samples("rec", [1], 0.040)
        self.assertEqual(sorted(plain), [("BINANCE", "1", "all")])                         # without regimes: as before
        self.assertEqual(plain[("BINANCE", "1", "all")], samples[("BINANCE", "1", "all")])
        self.assertEqual(counts["regime_seconds"], 5)
        for cut in counts["regime_boundaries"]["spread"]:
            self.assertAlmostEqual(cut, 0.02 / 100.01 * 1e4)                               # the four seconds at 2.0 bps set both cuts
        self.assertEqual(len(samples[("BINANCE", "1", "spread:low")]), 1)
        self.assertAlmostEqual(samples[("BINANCE", "1", "spread:low")][0], 5.0, places=7)  # the 10 s sell
        self.assertAlmostEqual(samples[("BINANCE", "1", "spread:high")][0], -0.05 / 100.1 * 1e4, places=7)     # the 30 s buy
        self.assertEqual(sum(len(v) for k, v in samples.items() if k[2].startswith("liquidity:")), 2)      # each sample once per dimension
        self.assertEqual(counts["regime_unbucketed"], 0)

    def test_a_book_that_goes_bad_or_thin_before_arrival_gives_no_sample(self):
        b0, a0 = [[100.00, 2.0], [99.90, 10.0]], [[100.10, 2.0], [100.20, 10.0]]
        thin = [[100.00, 2.0]]                                                          # 5 SOL cannot be sold into it any more
        samples, counts = self._run([("book", 9.99, b0, a0), ("trade", 10.0, "SELL", 100.0), ("book", 10.02, thin, a0), ("book", 10.05, thin, a0)], [1, 5])
        self.assertEqual(samples[("BINANCE", "1", "all")], [0.0])
        self.assertEqual(samples[("BINANCE", "5", "all")], [])
        self.assertEqual((counts["size_not_fillable_at_arrival"], counts["hedge_book_not_valid_at_arrival"], counts["samples"]), (1, 0, 1))
        late, c2 = self._run([("book", 9.99, b0, a0), ("trade", 10.9, "SELL", 100.0), ("book", 12.5, b0, a0)], [1], delay_s=0.2)          # valid at 10.9 (0.91 s old), stale at 11.1
        self.assertEqual((late[("BINANCE", "1", "all")], c2["hedge_book_not_valid_at_arrival"]), ([], 1))

    def test_bad_arguments_are_refused(self):
        from new_backtest import impact_prep as P
        for sizes, delay in (([], 0.04), ([0], 0.04), ([1], 0.0), ([1], -1.0), ([1, 1], 0.04)):
            with self.assertRaises(ValueError):
                P.arrival_samples("rec", sizes, delay)
        with self.assertRaisesRegex(ValueError, "maker and hedge"):
            P.arrival_samples("rec", [1], 0.04, maker="binance", hedge="binance")

    def test_the_walk_is_unchanged_without_an_observer(self):
        import inspect
        from new_backtest import impact_prep as P
        self.assertIsNone(inspect.signature(P.prep_capture).parameters["observer"].default)

    def test_the_command_writes_a_table_the_loader_reads_and_never_overwrites_one(self):
        """Samples 1, 2, 3, 4 with min_samples 3: nearest rank p50 = the 2nd (2.0), p75 = the 3rd (3.0), p95 = the 4th (4.0). A cell of two samples is INSUFFICIENT and carries no number."""
        from unittest import mock
        from crypto_stat_arb.ems.layer import load_dynamic_cap_table
        from new_backtest import impact_prep as P
        got = ({("BINANCE", "1", "all"): [3.0, 1.0, 4.0, 2.0], ("BINANCE", "5", "all"): [1.0, 2.0]}, {"decisions": 4, "samples": 6, "last_ts": 1793300000.5})
        with tempfile.TemporaryDirectory() as d, mock.patch.object(P, "arrival_samples", return_value=got) as fn:
            out = Path(d) / "table.json"
            args = ["arrival-table", "/x/2026-10-29/SOLUSDT/e9b81728aaaa", str(out), "--size", "1", "--size", "5", "--delay-s", "0.04", "--delay-basis", "40 ms, ASSUMED", "--min-samples", "3"]
            P.main(args)
            self.assertEqual(fn.call_args.args, ("/x/2026-10-29/SOLUSDT/e9b81728aaaa", [1.0, 5.0], 0.04))
            self.assertEqual({k: fn.call_args.kwargs[k] for k in ("maker", "hedge", "day")}, {"maker": "bybit", "hedge": "binance", "day": "2026-10-29"})
            doc = json.loads(out.read_text())
            self.assertNotEqual(doc["status"], "FITTED")                                  # it can never be loaded as a cap table
            self.assertEqual((doc["rows"], doc["fit_end_ts"], doc["sample_counts"]["decisions"], doc["delay_s"], doc["delay_basis"]), ([], 1793300000.5, 4, 0.04, "40 ms, ASSUMED"))
            self.assertNotIn("/x/", json.dumps(doc))                                      # the folder path is not written, only the day and the start of the recording's id
            import hashlib
            table = load_dynamic_cap_table({"path": str(out), "sha256": hashlib.sha256(out.read_bytes()).hexdigest()}, arrival_only=True)
            row = table.row_for(Decimal("1"), "all", "BINANCE")
            self.assertEqual((row["arrival_bps"], row["samples"], row["confidence"]), ({"p50": 2.0, "p75": 3.0, "p95": 4.0}, 4, "fitted"))
            self.assertEqual(table.row_for(Decimal("5"), "all", "BINANCE")["confidence"], "insufficient")
            with self.assertRaises(FileExistsError):
                P.main(args)

    # Owner, 7 Dec: "Fit the table at the replay's measured delay distribution".
    _B0, _A0 = [[100.00, 2.0], [99.90, 10.0]], [[100.10, 2.0], [100.20, 10.0]]
    _B1 = [[99.95, 2.0], [99.90, 10.0]]
    _A1, _A2 = [[100.05, 2.0], [100.20, 10.0]], [[100.00, 2.0], [100.20, 10.0]]

    def test_a_list_of_delays_is_used_in_turn_and_arrivals_settle_in_time_order(self):
        """Delays [0.040, 0.010]: the first queued decision waits 40 ms, the second 10 ms.
        10.000 s, a taker SELL at 100.0: the hedge sells, H2(1) = 100.00, arrival due 10.040. 10.005 s, a taker BUY at 100.1: the hedge buys, H2(1) = 100.10, due 10.015.
        Asks 100.05 from 10.012; bids 99.95 from 10.020; asks 100.00 from 10.030.
        The BUY arrives first (10.015), seeing asks 100.05: -(0.05 / 100.1) x 10,000. A queue in decision order would hold it behind the SELL until 10.050 and see 100.00 instead.
        The SELL arrives at 10.040, seeing bids 99.95: +5.0."""
        script = [("book", 9.99, self._B0, self._A0), ("trade", 10.000, "SELL", 100.0), ("trade", 10.005, "BUY", 100.1), ("book", 10.012, self._B0, self._A1),
                  ("book", 10.020, self._B1, self._A1), ("book", 10.030, self._B1, self._A2), ("book", 10.050, self._B1, self._A2)]
        samples, counts = self._run(script, [1], delay_s=[0.040, 0.010])
        got = samples[("BINANCE", "1", "all")]
        self.assertEqual(len(got), 2)
        self.assertAlmostEqual(got[0], -0.05 / 100.1 * 1e4, places=7)
        self.assertAlmostEqual(got[1], 5.0, places=7)
        self.assertEqual((counts["decisions"], counts["samples"], counts["no_data_after_the_decision"]), (2, 2, 0))
        again, _ = self._run(script, [1], delay_s=[0.040, 0.010, 0.5])                 # the third delay is never reached: the same two samples
        self.assertEqual(again, samples)

    def test_a_list_of_one_delay_gives_the_samples_of_that_one_number(self):
        script = [("book", 9.99, self._B0, self._A0), ("trade", 10.000, "SELL", 100.0), ("trade", 10.005, "BUY", 100.1), ("book", 10.012, self._B0, self._A1),
                  ("book", 10.020, self._B1, self._A1), ("book", 10.030, self._B1, self._A2), ("book", 10.050, self._B1, self._A2), ("trade", 10.060, "SELL", 100.0)]
        for d in (0.010, 0.040):
            self.assertEqual(self._run(script, [1, 5], delay_s=[d]), self._run(script, [1, 5], delay_s=d))

    def test_a_bad_delay_list_is_refused(self):
        from new_backtest import impact_prep as P
        for delays in ([], [0.01, 0.0], [0.01, -0.5], [float("nan")]):
            with self.assertRaises(ValueError):
                P.arrival_samples("rec", [1], delays)

    def test_the_replay_delays_are_read_from_a_cost_chain(self):
        from new_backtest import impact_prep as P
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "session_cost_chain.jsonl"
            f.write_text("\n".join(json.dumps(r) for r in ({"h2_ts": 100.0, "h3_ts": 100.005}, {"h2_ts": 200.0}, {"h2_ts": 300.0, "h3_ts": 300.5}, {"h2_ts": 1.0, "h3_ts": 1.0})) + "\n")
            got = P.replay_arrival_delays(f)
            self.assertEqual(len(got), 3)                                                  # the row without an arrival time is skipped
            for g, w in zip(got, (0.005, 0.5, 0.0)):
                self.assertAlmostEqual(g, w, places=9)
            f.write_text(json.dumps({"h2_ts": 1.0}) + "\n")
            with self.assertRaisesRegex(ValueError, "no hedge child"):
                P.replay_arrival_delays(f)

    def test_the_command_fits_at_the_replay_delays_and_writes_them_into_the_table(self):
        from unittest import mock
        from new_backtest import impact_prep as P
        got = ({("BINANCE", "1", "all"): [3.0, 1.0, 4.0, 2.0]}, {"decisions": 4, "samples": 4, "last_ts": 1793300000.5})
        with tempfile.TemporaryDirectory() as d, mock.patch.object(P, "arrival_samples", return_value=got) as fn:
            chain = Path(d) / "session_cost_chain.jsonl"
            chain.write_text("\n".join(json.dumps({"h2_ts": 10.0 * i, "h3_ts": 10.0 * i + x}) for i, x in enumerate((0.005, 0.004, 0.3))) + "\n")
            out = Path(d) / "table.json"
            base = ["arrival-table", "/x/2026-10-29/SOLUSDT/e9b81728aaaa", str(out), "--size", "1", "--delay-basis", "the replay's delays", "--min-samples", "3"]
            P.main(base + ["--delays-from", str(chain)])
            delays = fn.call_args.args[2]
            self.assertEqual(len(delays), 3)
            for g, w in zip(delays, (0.005, 0.004, 0.3)):
                self.assertAlmostEqual(g, w, places=9)
            doc = json.loads(out.read_text())
            self.assertIsNone(doc["delay_s"])
            src = doc["delays_from"]
            self.assertEqual((src["file"], src["n"], src["sha256"]), ("session_cost_chain.jsonl", 3, __import__("hashlib").sha256(chain.read_bytes()).hexdigest()))
            self.assertAlmostEqual(src["median_s"], 0.005, places=9)
            self.assertAlmostEqual(src["max_s"], 0.3, places=9)
            self.assertNotIn(d, json.dumps(doc))                                          # no local path in the table
            for bad in (base, base + ["--delay-s", "0.04", "--delays-from", str(chain)]):   # neither, or both
                with self.assertRaises(SystemExit):
                    P.main([a if a != str(out) else str(Path(d) / "other.json") for a in bad])

    # Owner, 7 Dec: "Also fit a table conditioned on rejections". v1_20's rule: cap size_aware (5 bps floor, 15 bps limit, vol_k 0), tick 0.01, 2 retries, 0.25 s backoff.
    RULE = {"slack_bps": 5.0, "max_slip_bps": 15.0, "retry_limit": 2, "backoff_s": 0.25, "tick": 0.01}

    def test_the_reject_rule_by_hand_first_fill_retry_fill_and_exhausted(self):
        """Size 1, every send waits 5 ms. A taker SELL on the maker venue at 100.0 each time: the hedge sells 1 into the bids.
        A, 10.000 s: bids 100.00 x 2. Cap = 100.00 x (1 - 5 bps) = 99.95 (a sell rounds up: 99.95). At 10.005 the bids still stand: filled at the first send, sample 0.0, first send.
        B, 20.000 s: bids 100.00 x 2, cap 99.95. From 20.002 the bids are 99.90 x 5: at 20.005 nothing is inside 99.95, REJECTED. The retry is sent at 20.255 with the cap re-taken:
          99.90 x (1 - 5 bps) = 99.85005, rounded up to 99.86. It arrives at 20.260; 99.90 is inside: filled. Sample + (100.00 - 99.90) / 100.0 x 10,000 = +10.0 bps, after a rejection.
        C, 30.000 s: bids 100.00 x 2, cap 99.95; from 30.002 bids 99.90 x 5: rejected at 30.005. Retry 1 sent 30.255 (cap 99.86); from 30.257 bids 99.80 x 5: rejected at 30.260.
          Retry 2 sent 30.510 (cap 99.80 x (1 - 5 bps) = 99.7501, up to 99.76); from 30.512 bids 99.70 x 5: rejected at 30.515. No retry is left: no sample, counted."""
        bid = lambda p, q: [[p, q]]
        ask = [[100.10, 10.0]]
        script = [("book", 9.99, bid(100.00, 2.0), ask), ("trade", 10.000, "SELL", 100.0), ("book", 10.100, bid(100.00, 2.0), ask),
                  ("book", 19.99, bid(100.00, 2.0), ask), ("trade", 20.000, "SELL", 100.0), ("book", 20.002, bid(99.90, 5.0), ask), ("book", 20.300, bid(99.90, 5.0), ask),
                  ("book", 29.99, bid(100.00, 2.0), ask), ("trade", 30.000, "SELL", 100.0), ("book", 30.002, bid(99.90, 5.0), ask), ("book", 30.257, bid(99.80, 5.0), ask),
                  ("book", 30.512, bid(99.70, 5.0), ask), ("book", 30.600, bid(99.70, 5.0), ask)]
        samples, counts = self._run(script, [1], delay_s=[0.005], reject_rule=self.RULE)
        self.assertEqual(sorted(samples), [("BINANCE", "1", "all"), ("BINANCE", "1", "hedge_send:after_reject"), ("BINANCE", "1", "hedge_send:first_fill")])
        self.assertEqual(len(samples[("BINANCE", "1", "all")]), 2)
        self.assertAlmostEqual(samples[("BINANCE", "1", "all")][0], 0.0, places=9)
        self.assertAlmostEqual(samples[("BINANCE", "1", "all")][1], 10.0, places=7)
        self.assertEqual(len(samples[("BINANCE", "1", "hedge_send:first_fill")]), 1)
        self.assertAlmostEqual(samples[("BINANCE", "1", "hedge_send:after_reject")][0], 10.0, places=7)
        self.assertEqual({k: counts[k] for k in ("decisions", "samples", "sends_rejected", "rejected_after_the_last_retry", "filled_after_a_rejection")},
                         {"decisions": 3, "samples": 2, "sends_rejected": 4, "rejected_after_the_last_retry": 1, "filled_after_a_rejection": 1})

    def test_10dec_arrival_features_label_each_sample_at_its_decision(self):
        """Owner 10 Dec ("Yes, build them"; plan Tier 2), the rule of the test above. A, 10.000 s: bids 100.00 x 25 (received 9.99: 10 ms old); size 1, cap 99.95: depth inside 25, 1 / 25 = 4%:
        lt5pct, lt50ms. Sample 0.0. B, 20.000 s: bids 100.00 x 2 received 19.85 (150 ms old): 1 / 2 = 50%: gt25pct, 50to200ms; filled after one rejection, +10.0 bps. Both in hour h00_04."""
        bid = lambda p, q: [[p, q]]
        ask = [[100.10, 10.0]]
        script = [("book", 9.99, bid(100.00, 25.0), ask), ("trade", 10.000, "SELL", 100.0), ("book", 10.100, bid(100.00, 25.0), ask),
                  ("book", 19.85, bid(100.00, 2.0), ask), ("trade", 20.000, "SELL", 100.0), ("book", 20.002, bid(99.90, 5.0), ask), ("book", 20.300, bid(99.90, 5.0), ask)]
        samples, counts = self._run(script, [1], delay_s=[0.005], reject_rule=self.RULE, features=True)
        plain, _ = self._run(script, [1], delay_s=[0.005], reject_rule=self.RULE)
        self.assertEqual({k: v for k, v in samples.items() if ":" not in k[2] or k[2].startswith("hedge_send:")}, plain)      # the plain cells unchanged
        got = {k[2]: [round(x, 6) for x in v] for k, v in samples.items() if k[2].split(":")[0] in ("size_depth", "book_age", "hour_block")}
        self.assertEqual(got, {"size_depth:lt5pct": [0.0], "size_depth:gt25pct": [10.0], "book_age:lt50ms": [0.0], "book_age:50to200ms": [10.0], "hour_block:h00_04": [0.0, 10.0]})
        self.assertEqual(counts["feature_unbucketed"], {})
        samples, counts = self._run(script, [1], delay_s=[0.005], features=True)            # no rule, no cap: size over depth inside the cap is unbucketed and counted
        self.assertFalse([k for k in samples if k[2].startswith("size_depth:")])
        self.assertEqual(counts["feature_unbucketed"], {"size_depth": len(samples[("BINANCE", "1", "all")])})

    def test_10dec_the_feature_buckets_by_hand_and_the_fit_accepts_only_their_names(self):
        from crypto_stat_arb.ems.layer import fit_dynamic_cap_table
        from crypto_stat_arb.metrics import arrival_feature_bucket, arrival_features
        self.assertEqual([arrival_feature_bucket("size_depth", x) for x in (0.0, 0.0499, 0.05, 0.0999, 0.10, 0.25, float("inf"), None)],
                         ["lt5pct", "lt5pct", "5to10pct", "5to10pct", "10to25pct", "gt25pct", "gt25pct", "unbucketed"])
        self.assertEqual([arrival_feature_bucket("book_age", x) for x in (0.0, 0.0499, 0.05, 0.1999, 0.2, 3.0)], ["lt50ms", "lt50ms", "50to200ms", "50to200ms", "gt200ms", "gt200ms"])
        self.assertEqual([arrival_feature_bucket("hour_block", h) for h in (0.0, 3.99, 4.0, 11.5, 16.0, 23.99)], ["h00_04", "h00_04", "h04_08", "h08_12", "h16_20", "h20_24"])
        self.assertEqual(arrival_features(2.0, 0.0, None, 86400.0 + 13 * 3600.0), {"size_depth": "gt25pct", "book_age": "unbucketed", "hour_block": "h12_16"})      # no depth = infinite
        self.assertEqual(arrival_features(2.0, None, 0.01, 0.0)["size_depth"], "unbucketed")
        ok = fit_dynamic_cap_table({}, 0.95, status="REPLAY_FIT", source="s", delay_basis="d", min_samples=1,
                                   arrival={("BINANCE", "1", "size_depth:lt5pct"): [1.0], ("BINANCE", "1", "hour_block:h20_24"): [2.0], ("BINANCE", "1", "all"): [1.0, 2.0]})
        self.assertEqual(sorted(r["regime"] for r in ok["arrival_cost"]["rows"]), ["all", "hour_block:h20_24", "size_depth:lt5pct"])
        for bad in ("size_depth:lt4pct", "book_age:", "minute:1"):
            with self.assertRaises(ValueError):
                fit_dynamic_cap_table({}, 0.95, status="REPLAY_FIT", source="s", delay_basis="d", min_samples=1, arrival={("BINANCE", "1", bad): [1.0]})

    def test_a_buy_hedge_and_the_absolute_limit(self):
        """A taker BUY at 100.1: the hedge buys 3 from asks 100.10 x 1, 100.30 x 5. Deepest level 100.30; 100.30 x (1 + 5 bps) = 100.35015 is beyond the absolute limit
        100.10 x (1 + 15 bps) = 100.25015, so the cap is the limit, rounded DOWN (a buy) to 100.25. At arrival the asks are unchanged, but only 1 lies inside 100.25: not the whole size, so
        the send counts as rejected (limit 1 of the note). The retry, 0.25 s later, has the same cap and the same answer; so does retry 2. No sample."""
        script = [("book", 9.99, [[100.0, 5.0]], [[100.10, 1.0], [100.30, 5.0]]), ("trade", 10.0, "BUY", 100.1), ("book", 10.3, [[100.0, 5.0]], [[100.10, 1.0], [100.30, 5.0]]),
                  ("book", 10.6, [[100.0, 5.0]], [[100.10, 1.0], [100.30, 5.0]]), ("book", 10.9, [[100.0, 5.0]], [[100.10, 1.0], [100.30, 5.0]])]
        samples, counts = self._run(script, [3], delay_s=[0.005], reject_rule=self.RULE)
        self.assertEqual(samples[("BINANCE", "3", "all")], [])
        self.assertEqual((counts["sends_rejected"], counts["rejected_after_the_last_retry"], counts["samples"]), (3, 1, 0))

    def test_without_the_rule_nothing_changes(self):
        script = [("book", 9.99, self._B0, self._A0), ("trade", 10.000, "SELL", 100.0), ("trade", 10.005, "BUY", 100.1), ("book", 10.012, self._B0, self._A1),
                  ("book", 10.020, self._B1, self._A1), ("book", 10.030, self._B1, self._A2), ("book", 10.050, self._B1, self._A2)]
        plain = self._run(script, [1], delay_s=[0.040, 0.010])
        self.assertEqual(plain, self._run(script, [1], delay_s=[0.040, 0.010], reject_rule=None))
        self.assertNotIn("sends_rejected", plain[1])
        with self.assertRaises(ValueError):
            self._run(script, [1], delay_s=0.01, reject_rule={**self.RULE, "retry_limit": -1})

    def test_the_send_delays_can_leave_out_the_retried_children(self):
        from new_backtest import impact_prep as P
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "session_cost_chain.jsonl"
            f.write_text("\n".join(json.dumps({"h2_ts": 1.0, "h3_ts": 1.0 + x}) for x in (0.005, 0.256, 0.004, 0.518)) + "\n")
            got = P.replay_arrival_delays(f, max_s=0.02)
            self.assertEqual([round(x, 9) for x in got], [0.005, 0.004])
            with self.assertRaisesRegex(ValueError, "no hedge child"):
                P.replay_arrival_delays(f, max_s=0.001)

    def test_the_command_reads_the_rule_from_a_profile_and_writes_the_conditions_apart(self):
        from unittest import mock
        from new_backtest import impact_prep as P
        got = ({("BINANCE", "1", "all"): [0.0, 0.0, 10.0], ("BINANCE", "1", "hedge_send:first_fill"): [0.0, 0.0], ("BINANCE", "1", "hedge_send:after_reject"): [10.0]},
               {"decisions": 3, "samples": 3, "last_ts": 1793300000.5})
        with tempfile.TemporaryDirectory() as d, mock.patch.object(P, "arrival_samples", return_value=got) as fn:
            chain = Path(d) / "session_cost_chain.jsonl"
            chain.write_text("\n".join(json.dumps({"h2_ts": 10.0 * i, "h3_ts": 10.0 * i + x}) for i, x in enumerate((0.005, 0.3, 0.004))) + "\n")
            out = Path(d) / "table.json"
            base = ["arrival-table", "/x/2026-10-29/SOLUSDT/e9b81728aaaa", str(out), "--size", "1", "--delay-basis", "b", "--min-samples", "1", "--delays-from", str(chain), "--delays-max-s", "0.02"]
            P.main(base + ["--reject-rule-from", "perp_perp_maker_taker_v1_20"])
            self.assertEqual([round(x, 9) for x in fn.call_args.args[2]], [0.005, 0.004])
            self.assertEqual(fn.call_args.kwargs["reject_rule"], {**self.RULE, "profile": "perp_perp_maker_taker_v1_20"})
            doc = json.loads(out.read_text())
            self.assertEqual([(r["regime"], r["samples"]) for r in doc["arrival_cost"]["rows"]], [("all", 3)])         # the rows the replay reads: "all" only
            by = {r["condition"]: r for r in doc["arrival_cost_by_hedge_send"]["rows"]}
            self.assertEqual((by["first_fill"]["samples"], by["after_reject"]["samples"], by["after_reject"]["p95"]), (2, 1, 10.0))
            self.assertEqual(doc["reject_rule"]["profile"], "perp_perp_maker_taker_v1_20")
            self.assertEqual((doc["delays_from"]["kept_up_to_s"], doc["delays_from"]["n"]), (0.02, 2))
            import contextlib
            import io
            err = io.StringIO()
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(err):                                          # v1_7 caps by touch_slack: refused
                P.main([a if a != str(out) else str(Path(d) / "other.json") for a in base] + ["--reject-rule-from", "perp_perp_maker_taker_v1_7"])
            self.assertIn("only cap size_aware", err.getvalue())
            self.assertFalse((Path(d) / "other.json").exists())


class C2Instruction2Band(unittest.TestCase):
    def setUp(self):
        from new_backtest import impact_fit as F
        self.F = F

    def test_the_one_tick_size_and_its_degenerate_cases(self):
        f = {"a": 0.0, "b": 2.0, "delta": 0.5}
        out = self.F.one_tick_size(f, tick_bps=0.5, D=100.0)
        self.assertEqual(out["status"], "OK")
        self.assertAlmostEqual(out["size_SOL"], 100.0 * (0.5 / 2.0) ** 2)
        deg = self.F.one_tick_size({"a": 0.6, "b": 2.0, "delta": 0.5}, tick_bps=0.5, D=100.0)
        self.assertEqual(deg["status"], "DEGENERATE_A_AT_OR_ABOVE_TICK")
        self.assertIsNone(deg["size_SOL"])
        never = self.F.one_tick_size({"a": 0.1, "b": 0.0, "delta": 0.5}, tick_bps=0.5, D=100.0)
        self.assertEqual(never["status"], "NEVER_REACHES")
        self.assertIsNone(never["size_SOL"])


def synthetic_window():
    """Two venues, a 60 s grid at 0.1 s with a slow drift, and buy and sell prints in bursts (runs) every 2 s; depth columns for k = 2, 5, 10 bps."""
    t = np.round(np.arange(0.0, 60.0, 0.1), 3)
    mid = 100.0 + 0.001 * np.arange(len(t))
    dep = np.tile([5.0, 20.0, 60.0], (len(t), 1))
    tr_t = np.concatenate([[s, s + 0.02, s + 0.04] for s in np.arange(0.5, 59.0, 2.0)])
    tr_s = np.concatenate([[1, 1, 1] if i % 2 == 0 else [-1, -1, -1] for i in range(len(tr_t) // 3)]).astype(float)
    tr_v = np.full(len(tr_t), 0.5)
    tr_p = np.interp(tr_t, t, mid)
    venue = lambda: {"t": t, "mid": mid, "dbid": dep, "dask": dep, "tr_t": tr_t, "tr_p": tr_p, "tr_v": tr_v, "tr_s": tr_s, "tr_xt": tr_t}
    return {"bybit": venue(), "binance": venue()}, 60.0 / 3600


class CrossVenueClose(unittest.TestCase):
    """Owner 6 Dec (cross-venue "falsify and rethink"): impact_fit.cross_venue_close on a synthetic grid where Bybit copies Binance's mid 0.3 s late, with uninformative trades and depth."""

    def test_the_lagging_venue_closes_the_gap_and_noise_predictors_do_not_survive(self):
        from new_backtest.impact_fit import cross_venue_close
        rng = np.random.default_rng(7)
        n, lag = 72_000, 3                                              # 2 h of 100 ms grid points; Bybit = Binance three points (0.3 s) earlier
        t = 1_000.0 + 0.1 * np.arange(n)
        bn = 150.0 * np.exp(np.cumsum(rng.normal(0, 2e-5, n)))
        by = np.r_[np.full(lag, bn[0]), bn[:-lag]]
        arrays = {}
        for v, mid in (("bybit", by), ("binance", bn)):
            m = 4 * n
            arrays.update({f"{v}_t": t, f"{v}_mid": mid, f"{v}_dbid": rng.uniform(50, 150, (n, 3)), f"{v}_dask": rng.uniform(50, 150, (n, 3)),
                           f"{v}_tr_t": np.sort(rng.uniform(t[0], t[-1], m)), f"{v}_tr_v": rng.exponential(1.0, m), f"{v}_tr_s": rng.choice([-1, 1], m)})
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "grid.npz"
            np.savez(path, **arrays)
            r = cross_venue_close({"synthetic": str(path)}, out_path=Path(d) / "out.json", reps=200, deltas=(1.0,))
            self.assertTrue((Path(d) / "out.json").is_file())
        row = r["windows"]["synthetic"]["1s"]
        h2 = row["H2_which_venue_closes"]
        self.assertEqual(h2["verdict"], "BYBIT CLOSES")
        self.assertGreater(h2["bybit_closing_share"], 0.8)
        self.assertLess(h2["alpha_bybit"], 0.0)
        self.assertFalse(row["H1_trade_flow"]["survives"])               # random trades carry no information
        self.assertFalse(row["H3_book_flow"]["survives"])                # random depth carries none either
        self.assertGreater(row["H4_lagged_transfer"]["bybit_next_on_binance_now"], 0.0)          # Bybit follows Binance
        self.assertIn("predictive", row["timing"])


class S4LearntTable8Dec(unittest.TestCase):
    """S4 of the optimal-execution note (8 Dec): the offline fill rule and the backward induction on a small synthetic tape (mechanics only, no profit figure)."""

    def tape(self, n=4000, sell_every=10, sell_px=99.99):
        from new_backtest import impact_prep as P
        t = np.arange(n, dtype=float)
        bid_px = np.full((n, 3), np.nan); bid_qty = np.zeros((n, 3)); ask_px = np.full((n, 3), np.nan); ask_qty = np.zeros((n, 3))
        bid_px[:, 0], bid_px[:, 1], bid_px[:, 2] = 99.99, 99.98, 99.97
        ask_px[:, 0], ask_px[:, 1], ask_px[:, 2] = 100.00, 100.01, 100.02
        bid_qty[:] = 5.0; ask_qty[:] = 5.0
        pt = np.arange(0.5, n, sell_every, dtype=float)
        return P, {"t": t, "bid_px": bid_px, "bid_qty": bid_qty, "ask_px": ask_px, "ask_qty": ask_qty, "pt": pt, "pp": np.full(len(pt), sell_px), "pq": np.full(len(pt), 2.0), "ps": np.full(len(pt), -1.0)}

    def test_a_resting_order_fills_only_from_prints_after_the_queue_ahead(self):
        P, tp = self.tape()
        r = P.s4_period(tp, 100.0, 100.0, 4.0, 0, tick=0.01, delay_s=0.005)        # joins the bid (5 ahead); 10 sell prints of 2 at the bid in 100 s: 20 - 5 = 15 >= 4
        self.assertEqual((r["taker"], r["maker"], r["limit"]), (0.0, 4.0, 99.99))
        r = P.s4_period(tp, 100.0, 25.0, 4.0, 0, tick=0.01, delay_s=0.005)         # 3 prints (6) in 25 s, 5 ahead: 1 filled
        self.assertAlmostEqual(r["maker"], 1.0)
        r = P.s4_period(tp, 100.0, 25.0, 4.0, -1, tick=0.01, delay_s=0.005)        # one tick below the bid: no print reaches it
        self.assertEqual(r["maker"], 0.0)

    def test_an_offset_at_the_spread_takes_and_the_rest_rests(self):
        P, tp = self.tape()
        r = P.s4_period(tp, 100.0, 1.0, 12.0, 2, tick=0.01, delay_s=0.005)         # limit 100.01: takes 5 at 100.00 and 5 at 100.01, 2 rest (no print in 1 s after 100.005)
        self.assertEqual(r["taker"], 10.0)
        self.assertAlmostEqual(r["taker_cash"], 5 * 100.00 + 5 * 100.01)
        r = P.s4_period(tp, 100.0, 1.0, 20.0, 0, tick=0.01, delay_s=0.005, take_all=True)   # deeper than the 3 levels read: the rest at the last level
        self.assertEqual(r["taker"], 20.0)
        self.assertAlmostEqual(r["taker_cash"], 5 * 100.00 + 5 * 100.01 + 10 * 100.02)

    def test_the_table_prefers_resting_when_prints_come_and_taking_when_none_do(self):
        P, tp = self.tape()
        kw = dict(qty=4.0, horizon_s=400.0, steps=4, inv_levels=4, actions=(0, 1), tick=0.01, delay_s=0.005, maker_bps=0.0, taker_bps=3.0, episode_step_s=500.0, log=lambda *a: None)
        tab = P.s4_learnt_table(tp, **kw)
        self.assertTrue(tab["rows"])
        self.assertTrue(all(r["action_ticks"] == 0 for r in tab["rows"]))         # prints at the bid every 10 s: resting costs - half a spread, taking + half a spread + fee
        ev = P.s4_evaluate(tp, tab, constant_actions=(0, 1), **{k: v for k, v in kw.items() if k not in ("actions", "log")})
        self.assertLess(np.mean([r["cost_bps"] for r in ev["table"]]), np.mean([r["cost_bps"] for r in ev["sweep"]]))
        _, dry = self.tape(sell_every=10_000_000)                                  # no print at all: resting never fills, the end take pays the spread anyway
        ev = P.s4_evaluate(dry, tab, constant_actions=(0,), **{k: v for k, v in kw.items() if k not in ("actions", "log")})
        self.assertTrue(all(r["end_take_share"] == 1.0 for r in ev["const_0"]))


    def test_the_wait_is_charged_to_the_episode_that_waited(self):
        """8 Dec fix. Two kinds of episode meet in the same state after the first step: in "up" blocks the bid starts two ticks low and rises to 99.99 by the second decision with
        no print; in "down" blocks it starts three ticks high and falls to 99.99 while sell prints fill a resting bid; after that both are flat with no prints. The first version
        priced each decision against the arrival mid and added the next state's value averaged over both kinds, so an up episode's rise on its unfilled units was averaged with the
        down episodes' larger fall: resting looked cheaper than taking (3.0 against 3.5 bps) and the table rested in the up kind, paying 5.5 (2.5 a run in total, no better than
        resting always). Each decision against its own mid plus the move on the units left charges the rise to the up episode: the table takes there (3.5) and rests in the down
        kind (-0.5), 1.5 bps a run."""
        from new_backtest import impact_prep as P
        n, block = 8000, 1000
        t = np.arange(n, dtype=float)
        k = np.floor(t / block).astype(int)
        into = t - k * block
        up_step, down_step = np.clip(np.floor(into / 50.0), 0, 2), np.clip(np.floor(into / 30.0), 0, 3)      # up: 2 ticks by +100 s; down: 3 ticks by +90 s; then flat at 99.99
        bid0 = np.round(np.where(k % 2 == 0, 99.97 + 0.01 * up_step, 100.02 - 0.01 * down_step), 2)      # rounded: both kinds must read the same book after the first step
        bid_px = np.round(np.stack([bid0, bid0 - 0.01, bid0 - 0.02], axis=1), 2); ask_px = np.round(bid_px + 0.01 + np.array([0.0, 0.01, 0.02]), 2)
        pt = np.array([b * block + x for b in range(1, n // block, 2) for x in (10.0, 30.0, 50.0, 70.0, 90.0)])      # down blocks only, inside the first step
        pp = np.array([np.round(100.02 - 0.01 * min(3, np.floor((x % block) / 30.0)) - 0.01, 2) for x in pt])
        tp = {"t": t, "bid_px": bid_px, "bid_qty": np.full((n, 3), 5.0), "ask_px": ask_px, "ask_qty": np.full((n, 3), 5.0), "pt": pt, "pp": pp, "pq": np.full(len(pt), 1.0), "ps": np.full(len(pt), -1.0)}
        kw = dict(qty=4.0, horizon_s=200.0, steps=2, inv_levels=4, tick=0.01, delay_s=0.005, maker_bps=0.0, taker_bps=3.0, episode_step_s=float(block))
        tab = P.s4_learnt_table(tp, actions=(0, 2), log=lambda *a: None, **kw)
        ev = P.s4_evaluate(tp, tab, constant_actions=(0, 2), **kw)
        cost = {p: float(np.mean([r["cost_bps"] for r in v])) for p, v in ev.items()}
        self.assertAlmostEqual(cost["const_0"], 2.5, delta=0.02)
        self.assertAlmostEqual(cost["const_2"], 3.5, delta=0.02)
        self.assertAlmostEqual(cost["table"], 1.5, delta=0.02)                          # take in the up kind, rest in the down kind
        up = [r["cost_bps"] for r in ev["table"] if int(r["t0"]) // block % 2 == 0]
        self.assertTrue(all(abs(c - 3.5) < 0.02 for c in up))

if __name__ == "__main__":
    unittest.main()
