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


    def test_settings_carry_zero_cross_and_say_it_is_not_causal(self):
        """Owner 2 Dec, item 2: the measured co-movement never enters a settings file; the label states the value used and that it is not causal."""
        from new_backtest import impact_fit as F
        cr = {"bybit->binance": {"h0_coefficient": 0.78}, "binance->bybit": {"h0_coefficient": 0.22}}
        self.assertEqual(F.settings_cross(cr), {"cross_bybit_to_binance": 0.0, "cross_binance_to_bybit": 0.0})
        lab = F.cross_label(cr)
        self.assertIn("cross = 0", lab)
        self.assertIn("NOT a causal effect", lab)
        self.assertIn("0.78", lab)
        self.assertIn("sensitivity", lab)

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


if __name__ == "__main__":
    unittest.main()
