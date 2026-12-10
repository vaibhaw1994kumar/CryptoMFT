"""One fee rate path (audit P0): every public accessor returns the rate the ledger books."""

from decimal import Decimal
import unittest

from crypto_stat_arb.fees import FeeRule, FeeSchedule, FeeSource, Liquidity
from crypto_stat_arb.maker_sim import maker_simulator_from_config
from crypto_stat_arb.strategy import CrossVenueSpreadStrategy
from test_economic_ledger import child, fee_master, fill, oms_with
from test_execution_realism import books
from test_oms import instrument_master

INSTRUMENT = "BTC-USDT-SPOT"


def master_with(*rules):
    master = instrument_master()
    master.fee_schedule = FeeSchedule(rules)
    return master


def every_path(master, liquidity, at_ns=None):
    """(rule.effective_bps, schedule.rate_bps, master.fee_bps) for BINANCE."""
    return (
        master.fee_rule("BINANCE", INSTRUMENT, at_ns).effective_bps(liquidity)[0],
        master.fee_schedule.rate_bps("BINANCE", INSTRUMENT, liquidity, at_ns),
        master.fee_bps("BINANCE", INSTRUMENT, liquidity, at_ns),
    )


class FeePathTests(unittest.TestCase):
    def test_e01_unverified_rebate_is_zero_through_every_public_path(self):
        master = master_with(FeeRule("BINANCE", Decimal("-0.5"), Decimal("4"), instrument_id=INSTRUMENT,
                                     source=FeeSource.ASSUMED, conservative_unverified=True))
        self.assertEqual(every_path(master, Liquidity.MAKER), (Decimal("0"),) * 3)
        self.assertEqual(master.fee_schedule.raw_rate_bps("BINANCE", INSTRUMENT, Liquidity.MAKER),
                         Decimal("-0.5"))
        # ...and the ledger books zero for a maker fill.
        oms = oms_with(fee_master(maker_bps=Decimal("-0.5"), taker_bps=Decimal("4"),
                                  conservative_unverified=True))
        order = child(post_only=True)
        fill(oms, order, "0.01")
        self.assertEqual((order.fee, order.fee_source), (Decimal("0"), "CONSERVATIVE_ASSUMED"))

    def test_e02_verified_rebate_is_kept_everywhere(self):
        master = master_with(FeeRule("BINANCE", Decimal("-0.5"), Decimal("4"), instrument_id=INSTRUMENT,
                                     source=FeeSource.VERIFIED, conservative_unverified=True))
        self.assertEqual(every_path(master, Liquidity.MAKER), (Decimal("-0.5"),) * 3)

    def test_e03_instrument_rule_wins_over_venue_rule(self):
        master = master_with(FeeRule("BINANCE", Decimal("1"), Decimal("9")),
                             FeeRule("BINANCE", Decimal("1"), Decimal("3"), instrument_id=INSTRUMENT))
        self.assertEqual(every_path(master, Liquidity.TAKER), (Decimal("3"),) * 3)

    def test_e04_each_trade_gets_the_rate_effective_at_its_time(self):
        master = master_with(FeeRule("BINANCE", Decimal("1"), Decimal("4"), 0, instrument_id=INSTRUMENT),
                             FeeRule("BINANCE", Decimal("1"), Decimal("3"), 1_000, instrument_id=INSTRUMENT))
        self.assertEqual(every_path(master, Liquidity.TAKER, 999), (Decimal("4"),) * 3)
        self.assertEqual(every_path(master, Liquidity.TAKER, 1_000), (Decimal("3"),) * 3)

    def test_strategy_edge_filter_uses_the_dated_schedule(self):
        # The sample books show a 10 bps gross edge (buy 60000, sell 60060): worth
        # taking at 2 x 4 bps of scheduled fees, not at 2 x 40 bps, whatever the
        # instrument default says.
        current = books()
        for taker, expected in (("4", True), ("40", False)):
            with self.subTest(taker=taker):
                master = master_with(*(FeeRule(v, Decimal("2"), Decimal(taker), 0, instrument_id=INSTRUMENT)
                                       for v in ("BINANCE", "BYBIT")))
                strategy = CrossVenueSpreadStrategy(
                    "s", INSTRUMENT, ("BINANCE", "BYBIT"), Decimal("0.01"), Decimal("1"),
                    10**12, Decimal("1"), master,
                )
                self.assertEqual(strategy.evaluate(current, 10) is not None, expected)

    def test_maker_simulator_uses_the_effective_maker_rate(self):
        from pathlib import Path
        from crypto_stat_arb.config import load_config

        from dataclasses import replace

        cfg, _ = load_config(Path(__file__).parents[1] / "config/research.json")
        cfg = replace(cfg, strategies={"maker_simulation": {"enabled": True}})
        cfg.instruments.fee_schedule = FeeSchedule(
            FeeRule(v, Decimal("-1"), Decimal("4"), instrument_id=cfg.instrument_id,
                    conservative_unverified=True) for v in cfg.venues
        )
        simulator = maker_simulator_from_config(cfg)
        self.assertEqual(simulator.maker_fee_bps, {v: 0.0 for v in cfg.venues})
        self.assertEqual(simulator.maker_fee_rate(cfg.venues[0], 10), 0.0)

    def test_maker_simulator_charges_the_rate_dated_at_each_fill(self):
        from dataclasses import replace
        from pathlib import Path
        from crypto_stat_arb.config import load_config

        cfg, _ = load_config(Path(__file__).parents[1] / "config/research.json")
        cfg = replace(cfg, strategies={"maker_simulation": {"enabled": True}})
        cfg.instruments.fee_schedule = FeeSchedule(
            rule for v in cfg.venues for rule in (
                FeeRule(v, Decimal("2"), Decimal("4"), 0, instrument_id=cfg.instrument_id),
                FeeRule(v, Decimal("1"), Decimal("4"), 1_000, instrument_id=cfg.instrument_id),
            )
        )
        simulator = maker_simulator_from_config(cfg)
        self.assertEqual((simulator.maker_fee_rate(cfg.venues[0], 999),
                          simulator.maker_fee_rate(cfg.venues[0], 1_000)), (2.0, 1.0))


class TestnetLiquidityTests(unittest.TestCase):
    def test_testnet_fills_carry_the_venue_maker_flag(self):
        from crypto_stat_arb.testnet import TestnetVenueAdapter, _native_liquidity
        from test_execution_realism import submit

        self.assertEqual(_native_liquidity({"liquidity": "maker"}), "MAKER")
        self.assertEqual(_native_liquidity({"m": True}), "MAKER")          # Binance execution report
        self.assertEqual(_native_liquidity({"isMaker": "false"}), "TAKER")  # Bybit execution
        self.assertEqual(_native_liquidity({}), "")                         # unknown: OMS flags it
        adapter = TestnetVenueAdapter("BINANCE", lambda payload: [{
            "event_type": "FILLED", "cumulative_filled_quantity": "0.001", "last_fill_quantity": "0.001",
            "average_price": "60000", "isMaker": False,
        }])
        (callback,) = adapter.handle(submit("t1", "60000.00", "0.001"), None)
        self.assertEqual(callback.liquidity, "TAKER")


if __name__ == "__main__":
    unittest.main()


class VenueFeeNormaliser(unittest.TestCase):
    """15 Oct item 4 (owner 3 Dec: "build the fee normaliser as proposed"): one place for each venue's fee sign and the fee asset. The platform's convention: a positive amount is a
    cost, a rebate negative, in the QUOTE asset. A fee in another asset (BNB, OKB, MNT...) is never summed as quote: flagged and kept in its own asset."""

    def test_each_venue_sign_and_the_rebate(self):
        from crypto_stat_arb.fees import normalise_venue_fee
        D = Decimal
        self.assertEqual(normalise_venue_fee("BINANCE", "0.0123", "USDT").cost_quote, D("0.0123"))
        self.assertEqual(normalise_venue_fee("BINANCE", "-0.001", "USDT").cost_quote, D("-0.001"))      # a rebate stays negative
        self.assertEqual(normalise_venue_fee("BYBIT", "0.03", "USDT").cost_quote, D("0.03"))
        self.assertEqual(normalise_venue_fee("OKX", "-0.05", "USDT").cost_quote, D("0.05"))             # OKX: negative = charged
        self.assertEqual(normalise_venue_fee("OKX", "0.01", "USDT").cost_quote, D("-0.01"))             # OKX: positive = a rebate
        self.assertEqual(normalise_venue_fee("BYBIT", None, "").cost_quote, D("0"))                    # nothing given: zero, the asset taken as quote
        with self.assertRaises(ValueError):
            normalise_venue_fee("KRAKEN", "1", "USDT")

    def test_a_fee_in_another_asset_is_flagged_and_never_summed_as_quote(self):
        from crypto_stat_arb.fees import FEE_ASSET_NOT_QUOTE, normalise_venue_fee
        f = normalise_venue_fee("BINANCE", "0.00002", "BNB")
        self.assertEqual((f.cost_quote, f.amount_in_asset, f.asset, f.flags), (Decimal("0"), Decimal("0.00002"), "BNB", (FEE_ASSET_NOT_QUOTE,)))
        g = normalise_venue_fee("OKX", "-0.3", "OKB")
        self.assertEqual((g.cost_quote, g.amount_in_asset, g.asset), (Decimal("0"), Decimal("0.3"), "OKB"))
        self.assertEqual(normalise_venue_fee("BYBIT", "0.1", "usdt").flags, ())                        # case does not matter

    def test_the_account_rate_uses_the_same_sign_rule(self):
        from crypto_stat_arb.fees import normalise_venue_fee_rate
        self.assertEqual(normalise_venue_fee_rate("OKX", "-0.0002"), Decimal("0.0002"))
        self.assertEqual(normalise_venue_fee_rate("BINANCE", "0.0002"), Decimal("0.0002"))
        self.assertEqual(normalise_venue_fee_rate("BYBIT", "-0.0001"), Decimal("-0.0001"))

    def test_the_bybit_snapshot_keeps_a_non_quote_fee_out_of_the_usdt_fee(self):
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from crypto_stat_arb.testnet import BybitV5LinearTestnetTransport
        from test_forward_testnet_calibration import FakeHttp, SECRET
        order = {"orderLinkId": "c-1", "orderId": "v-1", "orderStatus": "Filled", "cumExecQty": "0.010", "avgPrice": "100", "cumExecFee": "0.002", "updatedTime": "500", "createdTime": "100"}
        e1 = {"execId": "e1", "orderId": "v-1", "orderLinkId": "c-1", "execPrice": "100", "execQty": "0.004", "execFee": "0.0008", "feeCurrency": "USDT", "execTime": "400", "execType": "Trade"}
        e2 = {"execId": "e2", "orderId": "v-1", "orderLinkId": "c-1", "execPrice": "100", "execQty": "0.006", "execFee": "0.5", "feeCurrency": "MNT", "execTime": "410", "execType": "Trade"}
        empty = (200, {"retCode": 0, "result": {"list": [], "nextPageCursor": ""}})
        http = FakeHttp([empty, (200, {"retCode": 0, "result": {"list": [order], "nextPageCursor": ""}}), empty,
                         (200, {"retCode": 0, "result": {"list": [e1, e2], "nextPageCursor": ""}}),
                         (200, {"retCode": 0, "result": {"list": [{"symbol": "SOLUSDT", "side": "Buy", "size": "0.010", "positionIdx": 0}], "nextPageCursor": ""}})])
        t = BybitV5LinearTestnetTransport(symbols={"SOL-USDT-PERP": "SOLUSDT"}, http=http, clock_ms=lambda: 1000)
        t.fee_normaliser = True                                                                       # close-out order (owner 3 Dec): behind operations.fee_normaliser, OFF
        snap = t({"action": "ACCOUNT_SNAPSHOT", "since_ns": 1}, SECRET)[0]
        rows = {e["execution_id"]: e for e in snap["executions"]}
        self.assertEqual(rows["e1"]["fee"], "0.0008")
        self.assertNotIn("fee_asset", rows["e1"])                                                      # a USDT row is exactly as before
        self.assertEqual((rows["e2"]["fee"], rows["e2"]["fee_asset"], rows["e2"]["fee_in_asset"], rows["e2"]["fee_flags"]), ("0", "MNT", "0.5", ["FEE_ASSET_NOT_QUOTE"]))

    def test_bybit_order_fee_reads_cum_fee_detail_first(self):
        """User 7 Dec (item 5b): Bybit V5 (docs read 7 Dec) deprecates cumExecFee for linear in favour of cumFeeDetail, a currency -> fee map. Absent or empty: cumExecFee, as before."""
        from crypto_stat_arb.fees import bybit_order_fee
        self.assertEqual(bybit_order_fee({"cumFeeDetail": {"USDT": "0.003"}, "cumExecFee": "0.002"}), (Decimal("0.003"), "USDT", {}))
        self.assertEqual(bybit_order_fee({"cumFeeDetail": {"usdt": "0.003", "MNT": "0.5"}}), (Decimal("0.003"), "USDT", {"MNT": Decimal("0.5")}))
        self.assertEqual(bybit_order_fee({"cumFeeDetail": {"MNT": "0.5"}}), (Decimal("0.5"), "MNT", {}))
        self.assertEqual(bybit_order_fee({"cumFeeDetail": {}, "cumExecFee": "0.002", "feeCurrency": "USDT"}), ("0.002", "USDT", {}))
        self.assertEqual(bybit_order_fee({"cumExecFee": "0.002"}), ("0.002", "", {}))

    def test_the_bybit_snapshot_order_fee_comes_from_cum_fee_detail(self):
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from crypto_stat_arb.testnet import BybitV5LinearTestnetTransport
        from test_forward_testnet_calibration import FakeHttp, SECRET
        orders = [{"orderLinkId": "c-1", "orderId": "v-1", "orderStatus": "Filled", "cumExecQty": "0.010", "avgPrice": "100", "cumExecFee": "0", "cumFeeDetail": {"USDT": "0.003"},
                   "updatedTime": "500", "createdTime": "100"},
                  {"orderLinkId": "c-2", "orderId": "v-2", "orderStatus": "Filled", "cumExecQty": "0.010", "avgPrice": "100", "cumExecFee": "0", "cumFeeDetail": {"USDT": "0.001", "MNT": "0.5"},
                   "updatedTime": "510", "createdTime": "100"}]
        empty = (200, {"retCode": 0, "result": {"list": [], "nextPageCursor": ""}})
        http = FakeHttp([empty, (200, {"retCode": 0, "result": {"list": orders, "nextPageCursor": ""}}), empty, empty,
                         (200, {"retCode": 0, "result": {"list": [], "nextPageCursor": ""}})])
        t = BybitV5LinearTestnetTransport(symbols={"SOL-USDT-PERP": "SOLUSDT"}, http=http, clock_ms=lambda: 1000)
        snap = t({"action": "ACCOUNT_SNAPSHOT", "since_ns": 1}, SECRET)[0]
        rows = {o["order_id"]: o for o in snap["orders"]}
        self.assertEqual(rows["c-1"]["fee"], "0.003")
        self.assertNotIn("fee_other_assets", rows["c-1"])
        self.assertEqual((rows["c-2"]["fee"], rows["c-2"]["fee_other_assets"]), ("0.001", {"MNT": "0.5"}))      # never summed into the USDT fee

    def test_the_binance_snapshot_keeps_a_bnb_commission_out_of_the_order_and_trade_usdt_fee(self):
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from crypto_stat_arb.testnet import BinanceFuturesTestnetTransport
        from test_forward_testnet_calibration import FakeHttp, SECRET
        order = {"symbol": "SOLUSDT", "orderId": 7, "clientOrderId": "c-1", "status": "FILLED", "executedQty": "0.010", "avgPrice": "100", "updateTime": 500, "time": 100}
        t1 = {"id": 11, "orderId": 7, "symbol": "SOLUSDT", "qty": "0.004", "price": "100", "time": 400, "commission": "0.0008", "commissionAsset": "USDT"}
        t2 = {"id": 12, "orderId": 7, "symbol": "SOLUSDT", "qty": "0.006", "price": "100", "time": 410, "commission": "0.00002", "commissionAsset": "BNB"}
        http = FakeHttp([(200, []), (200, [order]), (200, [t1, t2]), (200, [{"symbol": "SOLUSDT", "positionAmt": "0.010", "positionSide": "BOTH"}])])
        t = BinanceFuturesTestnetTransport(symbols={"SOL-USDT-PERP": "SOLUSDT"}, http=http, clock_ms=lambda: 1000)
        t.fee_normaliser = True
        snap = t({"action": "ACCOUNT_SNAPSHOT", "since_ns": 1}, SECRET)[0]
        o = {r["order_id"]: r for r in snap["orders"]}["c-1"]
        self.assertEqual((o["fee"], o["fee_other_assets"], o["fee_flags"]), ("0.0008", {"BNB": "0.00002"}, ["FEE_ASSET_NOT_QUOTE"]))
        rows = {e["execution_id"]: e for e in snap["executions"]}
        self.assertEqual(rows["11"]["fee"], "0.0008")
        self.assertNotIn("fee_asset", rows["11"])
        self.assertEqual((rows["12"]["fee"], rows["12"]["fee_asset"], rows["12"]["fee_in_asset"]), ("0", "BNB", "0.00002"))

    def test_the_okx_fill_fee_in_okb_is_flagged_and_a_usdt_fee_is_negated_as_before(self):
        from crypto_stat_arb.testnet import _fee_keys
        self.assertEqual(_fee_keys("OKX", "-0.05", "USDT", normalise=True), {"fee": "0.05"})
        self.assertEqual(_fee_keys("OKX", "-0.3", "OKB", normalise=True), {"fee": "0", "fee_asset": "OKB", "fee_in_asset": "0.3", "fee_flags": ["FEE_ASSET_NOT_QUOTE"]})

    def test_switch_off_keeps_the_old_snapshot_fee_and_the_factory_turns_it_on(self):
        """Close-out order (owner 3 Dec: the normaliser behind a switch, OFF): operations.fee_normaliser absent/false = every venue fee summed as quote, no flag (before 15 Oct item 4);
        true = the normaliser. The testnet adapter factory sets it from the profile's operations block."""
        from crypto_stat_arb.testnet import VenueTestnetTransport, _fee_keys, build_testnet_adapters
        import inspect
        self.assertIs(VenueTestnetTransport.fee_normaliser, False)
        self.assertEqual(_fee_keys("OKX", "-0.3", "OKB"), {"fee": "0.3"})                               # OFF: the old rule, the amount as a quote fee
        self.assertEqual(_fee_keys("BINANCE", "0.00002", "BNB"), {"fee": "0.00002"})
        self.assertIn("fee_normaliser", inspect.signature(build_testnet_adapters).parameters)
