"""Perpetual futures path: derivatives stream, futures testnet transports,
realised funding history and a perpetual session that settles funding at the exchange mark."""

from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import parse_qs, urlparse

from crypto_stat_arb.config import load_config
from crypto_stat_arb.derivatives import (
    BybitTickerMerger, DerivativeTicker, normalize_binance_mark_price, validate_derivative_ticker,
)
from crypto_stat_arb.funding_history import fetch_binance, fetch_bybit
from crypto_stat_arb.live_feed import LiveFeedSettings, LiveOrderBookService
from crypto_stat_arb.paper_live import perpetual_feed_settings
from crypto_stat_arb.runner import run_backtest
from crypto_stat_arb.testnet import (
    BinanceFuturesTestnetTransport, BybitV5LinearTestnetTransport, markets_for,
)
from test_forward_testnet_calibration import FakeHttp, SECRET, canonical_submit


ROOT = Path(__file__).parents[1]
PERP = "BTC-USDT-PERP"
PERP_CONFIG = ROOT / "config/perp_research.json"
HOUR_MS = 3_600_000


def perp_request(**overrides):
    return {**canonical_submit(), "instrument_id": PERP, **overrides}


class DerivativeNormalizationTests(unittest.TestCase):
    def test_binance_mark_price_frame(self):
        frame = {"e": "markPriceUpdate", "E": 1_700_000_000_000, "s": "BTCUSDT", "p": "60010.5",
                 "i": "60008.1", "P": "60011.0", "r": "0.00010000", "T": 1_700_006_400_000}
        ticker = normalize_binance_mark_price(frame, 1_700_000_000_005_000_000, PERP, "raw#1")
        self.assertEqual((ticker.mark_price, ticker.index_price, ticker.funding_rate),
                         (Decimal("60010.5"), Decimal("60008.1"), Decimal("0.0001")))
        self.assertEqual(ticker.next_funding_ts_ns, 1_700_006_400_000 * 1_000_000)
        validate_derivative_ticker(ticker)
        # A delivery contract: empty rate and zero next funding time.
        delivery = normalize_binance_mark_price({**frame, "r": "", "T": 0}, 1, PERP, "raw#2")
        self.assertEqual((delivery.funding_rate, delivery.next_funding_ts_ns), (None, None))

    def test_bybit_delta_keeps_omitted_fields(self):
        merger = BybitTickerMerger()
        snapshot = {"topic": "tickers.BTCUSDT", "type": "snapshot", "ts": 1000, "cs": 7, "data": {
            "symbol": "BTCUSDT", "markPrice": "60000", "indexPrice": "59990", "fundingRate": "0.0001",
            "nextFundingTime": "28800000", "fundingIntervalHour": "8"}}
        first = merger.normalize(snapshot, 1, PERP, "raw#1")
        delta = {"topic": "tickers.BTCUSDT", "type": "delta", "ts": 2000, "cs": 8,
                 "data": {"symbol": "BTCUSDT", "fundingRate": "0.0002"}}        # mark omitted: unchanged
        second = merger.normalize(delta, 2, PERP, "raw#2")
        self.assertEqual((second.mark_price, second.funding_rate, second.funding_interval_hours),
                         (Decimal("60000"), Decimal("0.0002"), Decimal("8")))
        self.assertEqual(second.quality_flags, ("MERGED_DELTA",))
        self.assertEqual(first.mark_price, second.mark_price)
        merger.reset()
        with self.assertRaisesRegex(ValueError, "delta before a snapshot"):
            merger.normalize(delta, 3, PERP, "raw#3")

    def test_invalid_tickers_are_refused(self):
        frame = {"e": "markPriceUpdate", "E": 1, "s": "BTCUSDT", "p": "0", "i": "1", "r": "0.0001", "T": 5}
        with self.assertRaisesRegex(ValueError, "mark_price must be positive"):
            validate_derivative_ticker(normalize_binance_mark_price(frame, 1, PERP, "raw"))

    def test_round_trip(self):
        ticker = normalize_binance_mark_price(
            {"e": "markPriceUpdate", "E": 5, "s": "BTCUSDT", "p": "1", "i": "1", "r": "0.0001", "T": 9},
            7, PERP, "raw")
        self.assertEqual(DerivativeTicker.from_dict(json.loads(json.dumps(ticker.to_dict()))), ticker)


class LiveDerivativeCaptureTests(unittest.TestCase):
    def test_perpetual_configs_need_linear_feeds_and_get_the_derivatives_stream(self):
        cfg, _ = load_config(PERP_CONFIG)
        with self.assertRaisesRegex(ValueError, "need linear market feeds"):
            perpetual_feed_settings(cfg, LiveFeedSettings())
        settings = perpetual_feed_settings(cfg, LiveFeedSettings(binance_market="linear", bybit_market="linear"))
        self.assertTrue(settings.derivative_streams_enabled)
        spot, _ = load_config(ROOT / "config/research.json")
        self.assertFalse(perpetual_feed_settings(spot, LiveFeedSettings()).derivative_streams_enabled)
        with self.assertRaisesRegex(ValueError, "linear"):
            LiveFeedSettings(derivative_streams_enabled=True).validate()

    def test_frames_are_captured_merged_recorded_and_traced(self):
        seen = []
        with tempfile.TemporaryDirectory() as directory:
            service = LiveOrderBookService(
                PERP_CONFIG, Path(directory), "perp-capture",
                LiveFeedSettings(binance_market="linear", bybit_market="linear",
                                 derivative_streams_enabled=True, durable=False),
                derivative_listener=seen.append,
            )
            url = "wss://stream.bybit.com/v5/public/linear"
            service._process_derivative_frame("BYBIT", url, json.dumps({
                "topic": "tickers.BTCUSDT", "type": "snapshot", "ts": 1000, "cs": 1,
                "data": {"symbol": "BTCUSDT", "markPrice": "60000", "indexPrice": "59990",
                         "fundingRate": "0.0001", "nextFundingTime": "28800000"}}), channel="tickers.BTCUSDT")
            service._process_derivative_frame("BYBIT", url, json.dumps({
                "topic": "tickers.BTCUSDT", "type": "delta", "ts": 2000, "cs": 2,
                "data": {"symbol": "BTCUSDT", "markPrice": "60005"}}), channel="tickers.BTCUSDT")
            service._process_derivative_frame("BINANCE", "wss://fstream.binance.com/ws/btcusdt@markPrice@1s",
                                              json.dumps({"e": "markPriceUpdate", "E": 3000, "s": "BTCUSDT",
                                                          "p": "60001", "i": "60000", "r": "0.0002",
                                                          "T": 28_800_000}), channel="markPrice")
            service._process_derivative_frame("BINANCE", "wss://x", "not json", channel="markPrice")
            service.recorder.flush_now()               # A9 fix a (17 Nov): the recorder flushes at a bounded interval; this test reads the files while the part is open
            part = service.recorder._part_dir
            rows = [json.loads(line) for line in (part / "derivatives.jsonl").read_text().splitlines()]
            trace = [json.loads(line) for line in (part / "trace.jsonl").read_text().splitlines()]
            service.recorder.close({})
            service.ohlc_writer.close()
            service.ltp_writer.close()
        self.assertEqual([t.venue for t in seen], ["BYBIT", "BYBIT", "BINANCE"])
        self.assertEqual(seen[1].funding_rate, Decimal("0.0001"))           # kept from the snapshot
        self.assertEqual([r["mark_price"] for r in rows], ["60000", "60005", "60001"])
        self.assertEqual([t.arrival_ordinal for t in seen], [1, 2, 3])
        self.assertEqual(sum(1 for t in trace if t.get("disposition") == "DERIVATIVE"), 3)


    def test_binance_futures_routes_and_non_market_trades(self):
        with tempfile.TemporaryDirectory() as directory:
            service = LiveOrderBookService(
                PERP_CONFIG, Path(directory), "perp-routes",
                LiveFeedSettings(binance_market="linear", bybit_market="linear",
                                 derivative_streams_enabled=True, trade_streams_enabled=True, durable=False),
            )
            # markPrice is only served on /market; depth and trades stay on /ws.
            self.assertEqual(service._binance_mark_price_url(),
                             "wss://fstream.binance.com/market/ws/btcusdt@markPrice@1s")
            self.assertTrue(service._binance_urls()[0].startswith("wss://fstream.binance.com/ws/"))
            url = service._binance_trade_url()
            na = {"e": "trade", "E": 1, "T": 1, "s": "BTCUSDT", "t": 7, "p": "0", "q": "0", "X": "NA", "m": False}
            self.assertEqual(service._process_trade_frame("BINANCE", url, json.dumps(na), channel="trade"), 0)
            self.assertEqual(service.stats["BINANCE"].control_frames, 1)
            market = dict(na, t=8, p="60000", q="0.01", X="MARKET")
            self.assertEqual(service._process_trade_frame("BINANCE", url, json.dumps(market), channel="trade"), 1)
            part = service.recorder._part_dir
            quarantined = (part / "quarantine.jsonl").exists() and (part / "quarantine.jsonl").read_text().strip()
            service.recorder.close({})
            service.ohlc_writer.close()
            service.ltp_writer.close()
        self.assertFalse(quarantined)


class FuturesTestnetTransportTests(unittest.TestCase):
    def test_binance_futures_submit_reduce_only_post_only_and_fill_liquidity(self):
        http = FakeHttp([
            (200, {"orderId": 9, "status": "FILLED", "executedQty": "0.010", "avgPrice": "60000",
                   "cumQuote": "600", "updateTime": 1_700_000_000_003}),
            (200, [{"maker": False, "commission": "0.3", "commissionAsset": "USDT", "qty": "0.010"}]),
        ])
        transport = BinanceFuturesTestnetTransport(symbols={PERP: "BTCUSDT"}, http=http,
                                                   clock_ms=lambda: 1_700_000_000_000)
        events = transport(perp_request(reduce_only=True), SECRET)
        self.assertEqual([e["event_type"] for e in events], ["ACKNOWLEDGED", "FILLED"])
        self.assertEqual((events[1]["average_price"], events[1]["liquidity"]), ("60000", "TAKER"))
        self.assertEqual(events[1]["venue_commission"][0]["commission"], "0.3")
        url = http.calls[0][1]
        self.assertEqual((urlparse(url).hostname, urlparse(url).path),
                         ("testnet.binancefuture.com", "/fapi/v1/order"))
        params = parse_qs(urlparse(url).query.rsplit("&signature=", 1)[0])
        self.assertEqual((params["reduceOnly"], params["timeInForce"]), (["true"], ["IOC"]))
        self.assertEqual(urlparse(http.calls[1][1]).path, "/fapi/v1/userTrades")
        post_only = FakeHttp([(200, {"orderId": 10, "status": "NEW", "executedQty": "0"})])
        BinanceFuturesTestnetTransport(symbols={PERP: "BTCUSDT"}, http=post_only)(
            perp_request(post_only=True, time_in_force="GTC"), SECRET)
        self.assertEqual(parse_qs(urlparse(post_only.calls[0][1]).query)["timeInForce"], ["GTX"])

    def test_skip_ioc_fee_read_leaves_out_the_fee_read_of_an_ioc_and_only_of_an_ioc(self):
        """31 Dec (order F16b, step 1; operations.skip_ioc_fee_read, OFF): one request instead of two for an IOC order; the same reports without the maker/taker word and the commission."""
        filled = {"orderId": 9, "status": "FILLED", "executedQty": "0.010", "avgPrice": "60000", "updateTime": 1_700_000_000_003}
        trades = [{"maker": False, "commission": "0.3", "commissionAsset": "USDT", "qty": "0.010"}]

        def ask(skip, **overrides):
            http = FakeHttp([(200, filled), (200, trades)])
            transport = BinanceFuturesTestnetTransport(symbols={PERP: "BTCUSDT"}, http=http, clock_ms=lambda: 1_700_000_000_000)
            if skip is not None:
                transport.skip_ioc_fee_read = skip
            return transport(perp_request(**overrides), SECRET), [urlparse(c[1]).path.rsplit("/", 1)[-1] for c in http.calls]

        off, asked = ask(None)
        self.assertEqual(asked, ["order", "userTrades"])                                          # absent = off
        self.assertEqual(ask(False), (off, asked))
        on, asked = ask(True)
        self.assertEqual(asked, ["order"])
        self.assertEqual(list(on), [{k: v for k, v in e.items() if k not in ("liquidity", "venue_commission")} for e in off])
        for what in (dict(post_only=True, time_in_force="GTC"), dict(time_in_force="GTC"), dict(time_in_force="FOK"), dict(action="QUERY")):
            self.assertEqual(ask(True, **what), ask(False, **what), what)                         # kept: an order that can rest, FOK, and a question to the venue
            self.assertEqual(ask(True, **what)[1], ["order", "userTrades"], what)
        # an IOC the venue filled in part and ended: the same reports again
        filled = {**filled, "status": "EXPIRED", "executedQty": "0.004"}
        off, on = ask(False)[0], ask(True)[0]
        self.assertIn("0.004", [str(e.get("cumulative_filled_quantity")) for e in on])
        self.assertEqual(list(on), [{k: v for k, v in e.items() if k not in ("liquidity", "venue_commission")} for e in off])
        # one connection, one thread: a question that found a MAKER fill leaves nothing behind for the hedge sent after it
        http = FakeHttp([(200, filled), (200, [{**trades[0], "maker": True}]), (200, filled)])
        transport = BinanceFuturesTestnetTransport(symbols={PERP: "BTCUSDT"}, http=http, clock_ms=lambda: 1_700_000_000_000)
        transport.skip_ioc_fee_read = True
        self.assertEqual({e.get("liquidity") for e in transport(perp_request(action="QUERY"), SECRET)}, {"MAKER"})
        for event in transport(perp_request(), SECRET):
            self.assertFalse({"liquidity", "venue_commission"} & set(event))

    def test_skip_ioc_fee_read_is_off_in_every_profile_and_goes_from_the_profile_to_the_binance_connection(self):
        import inspect
        from unittest import mock
        import crypto_stat_arb.testnet as testnet
        from crypto_stat_arb.config_schema import SCHEMA
        for f in sorted((ROOT / "profiles").glob("*.yaml")):
            self.assertNotIn("skip_ioc_fee_read", f.read_text(), f.name)
        self.assertIn("skip_ioc_fee_read", SCHEMA["operations"])
        self.assertIs(inspect.signature(testnet.build_testnet_adapters).parameters["skip_ioc_fee_read"].default, False)
        from types import SimpleNamespace
        def built(value):
            return testnet.build_testnet_adapters(None, {"BINANCE": "b", "BYBIT": "y"}, {"BINANCE": {PERP: "BTCUSDT"}, "BYBIT": {PERP: "BTCUSDT"}}, markets={"BINANCE": "linear", "BYBIT": "linear"},
                                                  verify_accounts=False, skip_ioc_fee_read=value)
        for value in (False, True):
            self.assertIs(built(value)["BINANCE"].transport.transport.skip_ioc_fee_read, value)
        with self.assertRaisesRegex(ValueError, "operations.skip_ioc_fee_read"):
            built("no")                                                                               # a word is not taken for true
        seen = []
        cfg, _ = load_config(PERP_CONFIG)
        env = {name: "x" for pair in testnet.TESTNET_KEY_ENV.values() for name in pair}
        for operations, want in (({}, False), ({"skip_ioc_fee_read": True}, True)):
            stand_in = SimpleNamespace(venues=cfg.venues, instrument_id=cfg.instrument_id, instruments=cfg.instruments, operations=operations, sor={})
            with mock.patch.object(testnet, "build_testnet_adapters", side_effect=lambda *a, **k: seen.append(k["skip_ioc_fee_read"])), tempfile.TemporaryDirectory() as d:
                testnet.environment_testnet_adapters(stand_in, d, environ=env, verify_accounts=False)
            self.assertIs(seen[-1], want)

    def test_an_ioc_the_venue_ended_unfilled_at_the_submit_is_the_retryable_ioc_unfilled_and_only_an_ioc(self):
        """Owner 24 Nov (stream drill finding 1): on testnet a hedge IOC SELL that found nothing came back REJECTED "expired without fill", UNCLASSIFIED, and went straight to the unwind. Now an IOC/FOK
        ended at the submit with no fill is `ioc_expired_unfilled` (label ioc_unfilled, retryable); a post-only or GTC order ended unfilled keeps the old, unclassified text (never retried blind)."""
        from crypto_stat_arb.venue_semantics_perp import classify_reject
        ioc = FakeHttp([(200, {"orderId": 11, "status": "EXPIRED", "executedQty": "0", "timeInForce": "IOC", "updateTime": 1_700_000_000_003})])
        (event,) = BinanceFuturesTestnetTransport(symbols={PERP: "BTCUSDT"}, http=ioc)(perp_request(), SECRET)
        self.assertEqual(event["event_type"], "REJECTED")
        verdict = classify_reject("binance_futures", event["reason"])
        self.assertEqual((verdict.label, verdict.retry_permitted), ("ioc_unfilled", True))
        gtx = FakeHttp([(200, {"orderId": 12, "status": "EXPIRED", "executedQty": "0", "timeInForce": "GTX", "updateTime": 1_700_000_000_003})])
        (event,) = BinanceFuturesTestnetTransport(symbols={PERP: "BTCUSDT"}, http=gtx)(perp_request(post_only=True, time_in_force="GTC"), SECRET)
        self.assertEqual(event["reason"], "expired without fill")
        self.assertFalse(classify_reject("binance_futures", event["reason"]).retry_permitted)
        for tif, post_only, expect in (("IOC", False, "ioc_unfilled"), ("GTC", True, "unclassified")):
            http = FakeHttp([(200, {"retCode": 0, "result": {"orderId": "b2"}}),
                             (200, {"retCode": 0, "result": {"list": [{"orderId": "b2", "orderStatus": "Cancelled", "cumExecQty": "0", "avgPrice": "0", "updatedTime": "1700000000002"}]}})])
            events = BybitV5LinearTestnetTransport(symbols={PERP: "BTCUSDT"}, http=http, clock_ms=lambda: 1_700_000_000_000)(
                perp_request(venue="BYBIT", time_in_force=tif, post_only=post_only), SECRET)
            (rej,) = [e for e in events if e["event_type"] == "REJECTED"]
            self.assertEqual(classify_reject("bybit_linear", rej["reason"]).label, expect, tif)

    def test_binance_futures_account_must_be_one_way(self):
        hedge = FakeHttp([(200, {"dualSidePosition": True})])
        with self.assertRaisesRegex(ValueError, "hedge mode"):
            BinanceFuturesTestnetTransport(symbols={PERP: "BTCUSDT"}, http=hedge)(
                {"action": "VERIFY_ACCOUNT", "instrument_id": PERP}, SECRET)
        one_way = FakeHttp([(200, {"dualSidePosition": False})])
        (result,) = BinanceFuturesTestnetTransport(symbols={PERP: "BTCUSDT"}, http=one_way)(
            {"action": "VERIFY_ACCOUNT", "instrument_id": PERP}, SECRET)
        self.assertEqual(result["position_mode"], "ONE_WAY")
        self.assertEqual(urlparse(one_way.calls[0][1]).path, "/fapi/v1/positionSide/dual")

    def test_bybit_linear_order_fields_maker_flag_and_account_checks(self):
        http = FakeHttp([
            (200, {"retCode": 0, "result": {"orderId": "b1"}}),
            (200, {"retCode": 0, "result": {"list": [{"orderId": "b1", "orderStatus": "Filled",
                                                       "cumExecQty": "0.010", "avgPrice": "60060",
                                                       "updatedTime": "1700000000002"}]}}),
            (200, {"retCode": 0, "result": {"list": [{"isMaker": True, "execFee": "0.12",
                                                       "feeCurrency": "USDT", "execQty": "0.010"}]}}),
        ])
        transport = BybitV5LinearTestnetTransport(symbols={PERP: "BTCUSDT"}, http=http,
                                                  clock_ms=lambda: 1_700_000_000_000)
        events = transport(perp_request(venue="BYBIT", reduce_only=True), SECRET)
        body = json.loads(http.calls[0][3])
        self.assertEqual((body["category"], body["positionIdx"], body["reduceOnly"]), ("linear", 0, True))
        filled = [e for e in events if e["event_type"] == "FILLED"][0]
        self.assertEqual(filled["liquidity"], "MAKER")
        self.assertIn("/v5/execution/list", http.calls[2][1])
        wrong_mode = FakeHttp([(200, {"retCode": 0, "result": {"marginMode": "ISOLATED_MARGIN"}})])
        with self.assertRaisesRegex(ValueError, "margin mode"):
            BybitV5LinearTestnetTransport(symbols={PERP: "BTCUSDT"}, http=wrong_mode,
                                          expected_margin_mode="CROSS")(
                {"action": "VERIFY_ACCOUNT", "instrument_id": PERP}, SECRET)
        hedge = FakeHttp([(200, {"retCode": 0, "result": {"marginMode": "REGULAR_MARGIN"}}),
                          (200, {"retCode": 0, "result": {"list": [{"positionIdx": 1}, {"positionIdx": 2}]}})])
        with self.assertRaisesRegex(ValueError, "hedge"):
            BybitV5LinearTestnetTransport(symbols={PERP: "BTCUSDT"}, http=hedge, expected_margin_mode="CROSS")(
                {"action": "VERIFY_ACCOUNT", "instrument_id": PERP}, SECRET)

    def test_markets_follow_the_instruments_and_production_is_refused(self):
        cfg, _ = load_config(PERP_CONFIG)
        self.assertEqual(markets_for(cfg), {"BINANCE": "linear", "BYBIT": "linear"})
        spot, _ = load_config(ROOT / "config/research.json")
        self.assertEqual(markets_for(spot), {"BINANCE": "spot", "BYBIT": "spot"})
        with self.assertRaisesRegex(ValueError, "non-testnet"):
            BinanceFuturesTestnetTransport(base_url="https://fapi.binance.com", symbols={PERP: "BTCUSDT"})


class AccountSnapshotTests(unittest.TestCase):
    """Owner 13 Nov: the perpetual transports' `account_snapshot` (orders open and closed keyed by the CLIENT order id, executions since a timestamp, positions), through `TestnetVenueAdapter.account_snapshot`.
    The messages are written by hand in each venue's documented response shape (no account responses, no real ids); there is no network."""
    NOW_MS = 1_700_000_100_000
    SINCE_NS = 1_700_000_000_000 * 1_000_000

    def adapter(self, transport):
        from crypto_stat_arb.testnet import TestnetVenueAdapter
        return TestnetVenueAdapter(transport.venue, lambda req: transport(req, SECRET))

    def binance(self, responses, **kw):
        http = FakeHttp(responses)
        return http, BinanceFuturesTestnetTransport(symbols={PERP: "BTCUSDT"}, http=http, clock_ms=lambda: self.NOW_MS, **kw)

    def bybit(self, responses, **kw):
        http = FakeHttp(responses)
        return http, BybitV5LinearTestnetTransport(symbols={PERP: "BTCUSDT"}, http=http, clock_ms=lambda: self.NOW_MS, **kw)

    @staticmethod
    def order(oid, client, status, executed="0", average="0", t=1_700_000_050_000):
        return {"orderId": oid, "clientOrderId": client, "symbol": "BTCUSDT", "status": status, "executedQty": executed, "avgPrice": average, "cumQuote": "0", "updateTime": t, "time": t - 1000}

    def test_binance_orders_are_keyed_by_the_client_id_executions_follow_their_order_and_the_position_is_signed(self):
        http, transport = self.binance([
            (200, [self.order(11, "c-open", "NEW")]),                                                       # openOrders
            (200, [self.order(11, "c-open", "NEW"), self.order(12, "c-filled", "FILLED", "0.010", "60060.1"),
                   self.order(13, "c-cancel", "CANCELED", "0.004", "60060.0")]),                            # allOrders (the open order is in both lists: one order)
            (200, [{"id": 701, "orderId": 12, "price": "60060.1", "qty": "0.006", "commission": "0.0144", "commissionAsset": "USDT", "time": 1_700_000_040_000, "maker": True},
                   {"id": 702, "orderId": 12, "price": "60060.1", "qty": "0.004", "commission": "0.0096", "commissionAsset": "USDT", "time": 1_700_000_041_000, "maker": True},
                   {"id": 703, "orderId": 13, "price": "60060.0", "qty": "0.004", "commission": "0.0096", "commissionAsset": "USDT", "time": 1_700_000_042_000, "maker": True},
                   {"id": 704, "orderId": 99, "price": "60000.0", "qty": "0.001", "commission": "0.0024", "commissionAsset": "USDT", "time": 1_700_000_043_000, "maker": False}]),   # userTrades
            (200, {"orderId": 99, "clientOrderId": "c-older", "symbol": "BTCUSDT", "status": "FILLED", "executedQty": "0.001"}),      # an older order the trade belongs to, asked for by its venue id
            (200, [{"symbol": "BTCUSDT", "positionAmt": "-0.010", "positionSide": "BOTH", "entryPrice": "60060.1"}]),                  # positionRisk
        ])
        snap = self.adapter(transport).account_snapshot(self.SINCE_NS)
        paths = [urlparse(c[1]).path for c in http.calls]
        self.assertEqual(paths, ["/fapi/v1/openOrders", "/fapi/v1/allOrders", "/fapi/v1/userTrades", "/fapi/v1/order", "/fapi/v2/positionRisk"])
        self.assertEqual({k: v[0] for k, v in parse_qs(urlparse(http.calls[1][1]).query).items() if k in ("startTime", "endTime", "limit")},
                         {"startTime": "1700000000000", "endTime": str(self.NOW_MS), "limit": "1000"})
        self.assertEqual(sorted(o.order_id for o in snap.orders), ["c-cancel", "c-filled", "c-open"])           # the client id, never the venue's number
        by = {o.order_id: o for o in snap.orders}
        self.assertEqual((by["c-open"].state.value, by["c-filled"].state.value, by["c-cancel"].state.value), ("ACKNOWLEDGED", "FILLED", "CANCELLED"))
        self.assertEqual((by["c-filled"].filled_quantity, by["c-filled"].average_price, by["c-filled"].venue_order_id), (Decimal("0.010"), Decimal("60060.1"), "12"))
        self.assertEqual(by["c-filled"].fee, Decimal("0.0240"))                                              # the commissions of its two trades
        self.assertEqual(by["c-cancel"].filled_quantity, Decimal("0.004"))                                   # a partial fill then a cancel keeps its fill
        self.assertEqual([(e.execution_id, e.order_id, e.quantity) for e in snap.executions],
                         [("701", "c-filled", Decimal("0.006")), ("702", "c-filled", Decimal("0.004")), ("703", "c-cancel", Decimal("0.004")), ("704", "c-older", Decimal("0.001"))])
        self.assertEqual(snap.positions, {PERP: Decimal("-0.010")})                                          # signed: short
        self.assertEqual(sum(e.quantity for e in snap.executions if e.order_id == "c-filled"), by["c-filled"].filled_quantity)

    def test_binance_a_trade_of_an_order_the_venue_will_not_show_is_flagged_not_guessed(self):
        http, transport = self.binance([
            (200, []), (200, []),
            (200, [{"id": 5, "orderId": 77, "price": "60000", "qty": "0.002", "commission": "0", "commissionAsset": "USDT", "time": 1_700_000_040_000, "maker": True}]),
            (400, {"code": -2013, "msg": "Order does not exist."}),
            (200, [{"symbol": "BTCUSDT", "positionAmt": "0.000", "positionSide": "BOTH"}]),
        ])
        snap = self.adapter(transport).account_snapshot(self.SINCE_NS)
        self.assertEqual([e.order_id for e in snap.executions], ["venue-order:77"])                          # the OMS reads this as an execution for an unknown order and keeps its gate closed
        self.assertEqual(snap.positions, {PERP: Decimal("0")})

    def test_binance_windows_are_under_seven_days_and_trade_pages_move_forward_without_double_counting(self):
        since_ns = (self.NOW_MS - 13 * 86_400_000) * 1_000_000
        trades1 = [{"id": i, "orderId": 1, "price": "1", "qty": "1", "commission": "0", "commissionAsset": "USDT", "time": 1_699_000_000_000 + i, "maker": True} for i in range(1, 4)]
        http, transport = self.binance([])
        transport.TRADES_PAGE = 3                                                                            # a full page: the next request starts at the last trade's time and the overlap is counted once
        trades2 = [trades1[-1], {"id": 4, "orderId": 1, "price": "1", "qty": "1", "commission": "0", "commissionAsset": "USDT", "time": 1_699_000_000_004, "maker": True}]
        http.responses = [(200, [])] + [(200, [])] * 3 + [(200, trades1), (200, trades2), (200, []), (200, []),
                                                           (200, {"orderId": 1, "clientOrderId": "c1", "symbol": "BTCUSDT"}), (200, [{"symbol": "BTCUSDT", "positionAmt": "0", "positionSide": "BOTH"}])]
        # script: openOrders, allOrders x3 (3 windows), userTrades window 1 (full page) and its next page, userTrades windows 2 and 3 (empty), the trades' order by id, positionRisk
        snap = self.adapter(transport).account_snapshot(since_ns)
        calls = [urlparse(c[1]) for c in http.calls]
        windows = [(int(parse_qs(u.query)["startTime"][0]), int(parse_qs(u.query)["endTime"][0])) for u in calls if u.path == "/fapi/v1/allOrders"]
        self.assertEqual(len(windows), 3)
        self.assertEqual(windows[0][0], since_ns // 1_000_000)
        self.assertEqual(windows[-1][1], self.NOW_MS)
        for (a, b), (c, _) in zip(windows, windows[1:]):
            self.assertLess(b - a, 7 * 86_400_000)
            self.assertEqual(c, b + 1)                                                                       # contiguous: nothing falls between two windows
        self.assertEqual([e.execution_id for e in snap.executions], ["1", "2", "3", "4"])                    # the repeated trade 3 is one execution

    def test_binance_a_full_page_of_orders_raises_instead_of_truncating(self):
        full = [self.order(i, f"c{i}", "FILLED", "0.001", "60000") for i in range(1, 1001)]
        _, t = self.binance([(200, []), (200, full)])
        with self.assertRaisesRegex(ConnectionError, "full page"):
            self.adapter(t).account_snapshot(self.SINCE_NS)

    def test_binance_failures_close_the_gate_instead_of_returning_a_partial_account(self):
        _, t = self.binance([(500, {"msg": "down"})])
        with self.assertRaises(ConnectionError):
            self.adapter(t).account_snapshot(self.SINCE_NS)
        _, t = self.binance([(200, [self.order(1, "c", "SOMETHING_NEW")]), (200, []), (200, [])])
        with self.assertRaisesRegex(ConnectionError, "unmapped"):
            self.adapter(t).account_snapshot(self.SINCE_NS)
        _, t = self.binance([(200, []), (200, []), (200, []), (200, [{"symbol": "BTCUSDT", "positionAmt": "0.01", "positionSide": "LONG"}])])
        with self.assertRaisesRegex(ValueError, "hedge mode"):
            self.adapter(t).account_snapshot(self.SINCE_NS)
        _, t = self.binance([])
        with self.assertRaisesRegex(ValueError, "older than the venue keeps"):
            self.adapter(t).account_snapshot((self.NOW_MS - 91 * 86_400_000) * 1_000_000)

    def test_bybit_orders_executions_and_position_with_cursor_paging(self):
        row = lambda link, oid, status, qty="0", avg="0", t="1700000050000": {"orderLinkId": link, "orderId": oid, "orderStatus": status, "cumExecQty": qty, "avgPrice": avg, "cumExecFee": "0.01", "updatedTime": t, "createdTime": "1700000040000"}
        ex = lambda eid, oid, link, qty, typ="Trade": {"execId": eid, "orderId": oid, "orderLinkId": link, "execPrice": "60050.5", "execQty": qty, "execFee": "0.0072", "execTime": "1700000045000", "isMaker": True, "execType": typ}
        http, transport = self.bybit([
            (200, {"retCode": 0, "result": {"list": [row("c-open", "b1", "New")], "nextPageCursor": "o2"}}),          # order/realtime page 1
            (200, {"retCode": 0, "result": {"list": [row("c-part", "b2", "PartiallyFilled", "0.004", "60050.5")], "nextPageCursor": ""}}),   # page 2
            (200, {"retCode": 0, "result": {"list": [row("c-filled", "b3", "Filled", "0.010", "60050.5"), row("c-gone", "b4", "Cancelled"),
                                                       row("c-part", "b2", "PartiallyFilled", "0.004", "60050.5", t="1700000040000")], "nextPageCursor": ""}}),   # order/history (an older copy of c-part: the later report wins)
            (200, {"retCode": 0, "result": {"list": [row("c-closed", "b5", "Cancelled"), row("c-old", "b6", "Cancelled", t="1690000000000")], "nextPageCursor": ""}}),   # order/realtime openOnly=1 (owner 23 Nov): a cancelled order history does not show; one older than since is dropped
            (200, {"retCode": 0, "result": {"list": [ex("e1", "b3", "c-filled", "0.006"), ex("e2", "b3", "c-filled", "0.004")], "nextPageCursor": "x2"}}),   # execution/list page 1
            (200, {"retCode": 0, "result": {"list": [ex("e3", "b2", "c-part", "0.004"), ex("f1", "", "", "0", "Funding"), ex("e2", "b3", "c-filled", "0.004")], "nextPageCursor": ""}}),   # page 2: a funding row, a repeated e2
            (200, {"retCode": 0, "result": {"list": [{"symbol": "BTCUSDT", "side": "Sell", "size": "0.014", "positionIdx": 0, "avgPrice": "60050.5"}], "nextPageCursor": ""}}),
        ])
        snap = self.adapter(transport).account_snapshot(self.SINCE_NS)
        calls = [(urlparse(c[1]).path, parse_qs(urlparse(c[1]).query)) for c in http.calls]
        self.assertEqual([p for p, _ in calls], ["/v5/order/realtime", "/v5/order/realtime", "/v5/order/history", "/v5/order/realtime", "/v5/execution/list", "/v5/execution/list", "/v5/position/list"])
        self.assertEqual(calls[3][1]["openOnly"], ["1"])
        self.assertEqual(calls[1][1]["cursor"], ["o2"])                                                      # the page cursor is passed back
        self.assertEqual((calls[2][1]["startTime"], calls[2][1]["endTime"], calls[2][1]["limit"]), (["1700000000000"], [str(self.NOW_MS)], ["50"]))
        self.assertEqual(calls[4][1]["limit"], ["100"])
        by = {o.order_id: o for o in snap.orders}
        self.assertEqual(sorted(by), ["c-closed", "c-filled", "c-gone", "c-open", "c-part"])                    # keyed by orderLinkId; c-old (before since) dropped
        self.assertEqual((by["c-open"].state.value, by["c-part"].state.value, by["c-filled"].state.value, by["c-gone"].state.value), ("ACKNOWLEDGED", "PARTIAL", "FILLED", "CANCELLED"))
        self.assertEqual(by["c-part"].observed_ts_ns, 1_700_000_050_000 * 1_000_000)                          # the later report of c-part won
        self.assertEqual(sorted((e.execution_id, e.order_id) for e in snap.executions), [("e1", "c-filled"), ("e2", "c-filled"), ("e3", "c-part")])      # the funding row is not a fill, e2 counts once
        self.assertEqual(snap.positions, {PERP: Decimal("-0.014")})                                           # Sell 0.014 is -0.014
        self.assertEqual(sum(e.quantity for e in snap.executions if e.order_id == "c-filled"), by["c-filled"].filled_quantity)
        self.assertTrue(all(c[2].get("X-BAPI-API-KEY") == "test-key" for c in http.calls))                    # read-only GETs, signed

    def test_bybit_an_order_without_a_client_id_is_flagged_and_failures_close_the_gate(self):
        row = {"orderLinkId": "", "orderId": "b9", "orderStatus": "Filled", "cumExecQty": "0.001", "avgPrice": "60000", "updatedTime": "1700000050000"}
        _, t = self.bybit([(200, {"retCode": 0, "result": {"list": [row]}}), (200, {"retCode": 0, "result": {"list": []}}), (200, {"retCode": 0, "result": {"list": []}}), (200, {"retCode": 0, "result": {"list": []}}),
                           (200, {"retCode": 0, "result": {"list": [{"symbol": "BTCUSDT", "side": "", "size": "0", "positionIdx": 0}]}})])
        snap = self.adapter(t).account_snapshot(self.SINCE_NS)
        self.assertEqual([o.order_id for o in snap.orders], ["venue-order:b9"])                               # not ours: the OMS flags it and never cancels it
        self.assertEqual(snap.positions, {PERP: Decimal("0")})
        _, t = self.bybit([(200, {"retCode": 10001, "retMsg": "params error"})])
        with self.assertRaisesRegex(ConnectionError, "params error"):
            self.adapter(t).account_snapshot(self.SINCE_NS)
        _, t = self.bybit([(200, {"retCode": 0, "result": {"list": [dict(row, orderStatus="Weird")]}}), (200, {"retCode": 0, "result": {"list": []}}), (200, {"retCode": 0, "result": {"list": []}})])
        with self.assertRaisesRegex(ConnectionError, "unmapped"):
            self.adapter(t).account_snapshot(self.SINCE_NS)
        _, t = self.bybit([(200, {"retCode": 0, "result": {"list": []}})] * 4 + [(200, {"retCode": 0, "result": {"list": [{"symbol": "BTCUSDT", "side": "Buy", "size": "0.01", "positionIdx": 1}]}})])
        with self.assertRaisesRegex(ValueError, "hedge"):
            self.adapter(t).account_snapshot(self.SINCE_NS)

    def test_bybit_a_full_recent_closed_list_that_does_not_reach_since_refuses_the_snapshot(self):
        """Owner 23 Nov: /v5/order/realtime openOnly=1 holds at most the 500 most recent closed orders. Full, and newer than the snapshot start: closed orders may be missing, so the snapshot is
        refused (ValueError: the OMS keeps the restart gate closed), never taken as complete."""
        rows = [{"orderLinkId": f"c{i}", "orderId": f"b{i}", "orderStatus": "Cancelled", "cumExecQty": "0", "avgPrice": "0", "updatedTime": "1700000050000"} for i in range(500)]
        pages = [(200, {"retCode": 0, "result": {"list": rows[i:i + 50], "nextPageCursor": "" if i == 450 else f"p{i}"}}) for i in range(0, 500, 50)]
        _, t = self.bybit([(200, {"retCode": 0, "result": {"list": []}}), (200, {"retCode": 0, "result": {"list": []}}), *pages])
        with self.assertRaisesRegex(ValueError, "the list is full"):
            self.adapter(t).account_snapshot(self.SINCE_NS)

    def test_a_cursor_that_never_ends_raises_instead_of_looping(self):
        calls = []
        def http(method, url, headers, body, timeout):
            calls.append(url)
            return 200, json.dumps({"retCode": 0, "result": {"list": [], "nextPageCursor": "again"}})
        transport = BybitV5LinearTestnetTransport(symbols={PERP: "BTCUSDT"}, http=http, clock_ms=lambda: self.NOW_MS)
        transport.SNAPSHOT_MAX_PAGES = 4
        with self.assertRaisesRegex(ConnectionError, "did not end"):
            self.adapter(transport).account_snapshot(self.SINCE_NS)
        self.assertEqual(len(calls), 4)

    def test_the_snapshot_read_asks_for_the_read_permission_never_the_trade_one(self):
        from crypto_stat_arb.credentials import CredentialPermission, CredentialedTestnetTransport

        class Broker:
            def inject(self, credential_id, **kw):
                self.permissions = kw["required_permissions"]
                return ({"event_type": "ACCOUNT_SNAPSHOT", "orders": [], "executions": [], "positions": {}},)
        broker = Broker()
        CredentialedTestnetTransport(broker, "cred", "BYBIT", lambda *a: ())({"action": "ACCOUNT_SNAPSHOT", "since_ns": 1})
        self.assertEqual(broker.permissions, (CredentialPermission.READ_ACCOUNT,))

    def test_a_spot_transport_has_no_snapshot_and_says_so(self):
        from crypto_stat_arb.testnet import BybitV5TestnetTransport
        transport = BybitV5TestnetTransport(symbols={PERP: "BTCUSDT"}, http=FakeHttp([]), clock_ms=lambda: self.NOW_MS)
        with self.assertRaisesRegex(ValueError, "perpetual transports only"):
            transport({"action": "ACCOUNT_SNAPSHOT", "since_ns": 1}, SECRET)


class FundingHistoryTests(unittest.TestCase):
    def fake(self, routes):
        calls = []

        def http(url):
            calls.append(url)
            path = urlparse(url).path
            query = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
            return 200, json.dumps(routes[path](query))
        return http, calls

    def test_binance_pages_forward_until_the_end(self):
        stamps = [k * 8 * HOUR_MS for k in range(1, 6)]

        def rates(q):
            start, end, limit = int(q["startTime"]), int(q["endTime"]), int(q["limit"])
            rows = [{"symbol": "BTCUSDT", "fundingRate": "0.0001", "fundingTime": ts, "markPrice": "60000"}
                    for ts in stamps if start <= ts <= end]
            return rows[:limit]
        http, calls = self.fake({"/fapi/v1/fundingRate": rates})
        records = fetch_binance("BTCUSDT", PERP, 0, 10**13, http=http, limit=2)
        self.assertEqual([r["funding_ts_ms"] for r in records], stamps)
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(r["settlement_history"] and r["mark_price"] == "60000" for r in records))

    def test_bybit_pages_backwards_and_takes_the_mark_from_the_kline(self):
        stamps = [k * 8 * HOUR_MS for k in range(1, 6)]

        def history(q):
            start, end, limit = int(q["startTime"]), int(q["endTime"]), int(q["limit"])
            rows = sorted((ts for ts in stamps if start <= ts <= end), reverse=True)[:limit]
            return {"retCode": 0, "result": {"list": [
                {"symbol": "BTCUSDT", "fundingRate": "-0.0001", "fundingRateTimestamp": str(ts)} for ts in rows]}}

        def kline(q):
            return {"retCode": 0, "result": {"list": [[q["start"], "60123.4", "1", "1", "1"]]}}
        http, calls = self.fake({"/v5/market/funding/history": history, "/v5/market/mark-price-kline": kline})
        records = fetch_bybit("BTCUSDT", PERP, 0, 10**13, http=http, limit=2)
        self.assertEqual([r["funding_ts_ms"] for r in records], stamps)
        self.assertEqual({r["mark_price"] for r in records}, {"60123.4"})
        self.assertIn("kline", records[0]["mark_source"])

    def test_only_public_hosts(self):
        from crypto_stat_arb import funding_history
        with self.assertRaisesRegex(ValueError, "non-public"):
            funding_history._get_json(lambda url: (200, "[]"), "https://evil.example", "/x", {})



# ---------------------------------------------------------------------------------------------------------------------------------------------------
# OKX mark / index / funding (2 Dec work order): the public derivatives channels merged into the canonical DerivativeTicker, and settled funding history.
# MOCKED frames and HTTP only: no OKX connection. The frame and response shapes follow ccxt's OKX code and are NOT verified against OKX's v5 docs (see out/integration/okx_derivs/).
# ---------------------------------------------------------------------------------------------------------------------------------------------------

SWAP = "BTC-USDT-SWAP"


def okx_frame(channel, **row):
    inst = "BTC-USDT" if channel == "index-tickers" else SWAP
    return {"arg": {"channel": channel, "instId": inst}, "data": [{"instId": inst, **row}]}


class OkxDerivativeNormalizationTests(unittest.TestCase):
    def setUp(self):
        from crypto_stat_arb.derivatives import OkxDerivativeMerger
        self.merger = OkxDerivativeMerger(SWAP)

    def test_an_index_frame_before_any_mark_or_funding_is_not_emitted(self):
        self.assertEqual(self.merger.normalize(okx_frame("index-tickers", idxPx="60000", ts="1000"), 1, PERP, "raw#1"), [])

    def test_the_three_channels_merge_into_one_ticker_with_the_swap_symbol(self):
        self.merger.normalize(okx_frame("index-tickers", idxPx="59990", ts="1000"), 1, PERP, "raw#1")
        (mark,) = self.merger.normalize(okx_frame("mark-price", instType="SWAP", markPx="60010.5", ts="2000"), 2, PERP, "raw#2")
        self.assertEqual((mark.symbol, mark.venue, mark.mark_price, mark.index_price, mark.funding_rate), (SWAP, "OKX", Decimal("60010.5"), Decimal("59990"), None))
        self.assertEqual(mark.exchange_ts_ns, 2000 * 1_000_000)
        validate_derivative_ticker(mark)
        (fund,) = self.merger.normalize(okx_frame("funding-rate", instType="SWAP", fundingRate="0.0001", fundingTime=str(8 * HOUR_MS),
                                                  nextFundingTime=str(16 * HOUR_MS), method="current_period", ts="3000"), 3, PERP, "raw#3")
        self.assertEqual((fund.mark_price, fund.index_price, fund.funding_rate), (Decimal("60010.5"), Decimal("59990"), Decimal("0.0001")))
        self.assertEqual(fund.next_funding_ts_ns, 8 * HOUR_MS * 1_000_000)                     # fundingTime: the upcoming settlement the rate applies to
        self.assertEqual(fund.funding_interval_hours, Decimal("8"))                             # nextFundingTime - fundingTime
        self.assertEqual(fund.adapter_version, "okx-swap-derivatives-v1")
        self.assertIn("MERGED_CHANNELS", fund.quality_flags)
        self.assertIn("CHANNEL_FUNDING_RATE", fund.quality_flags)
        self.assertEqual(DerivativeTicker.from_dict(json.loads(json.dumps(fund.to_dict()))), fund)

    def test_a_frame_with_several_rows_gives_distinct_event_ids(self):
        frame = {"arg": {"channel": "mark-price", "instId": SWAP}, "data": [{"instId": SWAP, "markPx": "1", "ts": "1"}, {"instId": SWAP, "markPx": "2", "ts": "1"}]}
        a, b = self.merger.normalize(frame, 1, PERP, "raw#1")
        self.assertNotEqual(a.event_id, b.event_id)
        self.assertEqual((a.mark_price, b.mark_price), (Decimal("1"), Decimal("2")))

    def test_a_wrong_instrument_or_channel_is_refused_and_reset_forgets_the_state(self):
        with self.assertRaisesRegex(ValueError, "unexpected OKX instrument"):
            self.merger.normalize(okx_frame("mark-price", markPx="1", ts="1") | {"data": [{"instId": "ETH-USDT-SWAP", "markPx": "1", "ts": "1"}]}, 1, PERP, "raw")
        with self.assertRaisesRegex(ValueError, "not an OKX derivatives channel"):
            self.merger.normalize({"arg": {"channel": "books", "instId": SWAP}, "data": []}, 1, PERP, "raw")
        self.merger.normalize(okx_frame("mark-price", markPx="5", ts="1"), 1, PERP, "raw")
        self.merger.reset()
        self.assertEqual(self.merger.normalize(okx_frame("index-tickers", idxPx="5", ts="2"), 2, PERP, "raw"), [])

    def test_the_index_instrument_is_the_swap_without_its_suffix(self):
        from crypto_stat_arb.derivatives import okx_index_inst_id
        self.assertEqual(okx_index_inst_id("SOL-USDT-SWAP"), "SOL-USDT")
        with self.assertRaises(ValueError):
            okx_index_inst_id("SOL-USDT")


class OkxDerivativeServiceTests(unittest.TestCase):
    """The live service's frame path for OKX derivatives (no connection: frames are handed in)."""

    def service(self, directory, seen):
        config = json.loads(PERP_CONFIG.read_text())
        config["instruments"].append(dict(next(x for x in config["instruments"] if x["venue"] == "BYBIT"), venue="OKX", symbol=SWAP))
        path = Path(directory) / "perp_okx.json"
        path.write_text(json.dumps(config))
        return LiveOrderBookService(path, Path(directory), "okx-derivs",
                                    LiveFeedSettings(venues=("BINANCE", "BYBIT", "OKX"), binance_market="linear", bybit_market="linear", okx_market="linear",
                                                     okx_contract_value="0.01", derivative_streams_enabled=True, okx_derivatives=True, durable=False, udp_enabled=False),
                                    derivative_listener=seen.append)

    def test_pongs_acks_pending_and_tickers_are_each_accounted(self):
        seen = []
        url = "wss://ws.okx.com/ws/v5/public"
        with tempfile.TemporaryDirectory() as directory:
            service = self.service(directory, seen)
            n = [service._process_derivative_frame("OKX", url, "pong", channel="okx-derivatives"),
                 service._process_derivative_frame("OKX", url, json.dumps({"event": "subscribe", "arg": {"channel": "mark-price", "instId": SWAP}, "connId": "c"}), channel="okx-derivatives"),
                 service._process_derivative_frame("OKX", url, json.dumps(okx_frame("index-tickers", idxPx="59990", ts="1000")), channel="okx-derivatives"),
                 service._process_derivative_frame("OKX", url, json.dumps(okx_frame("mark-price", markPx="60000", ts="2000")), channel="okx-derivatives"),
                 service._process_derivative_frame("OKX", url, json.dumps(okx_frame("funding-rate", fundingRate="0.0002", fundingTime="28800000", nextFundingTime="57600000", ts="3000")),
                                                   channel="okx-derivatives")]
            service.recorder.flush_now()
            part = service.recorder._part_dir
            rows = [json.loads(x) for x in (part / "derivatives.jsonl").read_text().splitlines()]
            trace = [json.loads(x) for x in (part / "trace.jsonl").read_text().splitlines()]
            stats = service.stats["OKX"]
            accounting = service.recorder.frame_accounting()
            service.recorder.close({})
            service.ohlc_writer.close()
            service.ltp_writer.close()
        self.assertEqual(n, [0, 0, 0, 1, 1])
        self.assertEqual((stats.derivative_ticks, stats.derivative_errors, stats.parse_errors), (2, 0, 0))
        self.assertEqual(stats.subscription_acks, 1)
        self.assertEqual([r["mark_price"] for r in rows], ["60000", "60000"])
        self.assertEqual([r["index_price"] for r in rows], ["59990", "59990"])
        self.assertEqual([r["funding_rate"] for r in rows], [None, "0.0002"])
        self.assertEqual({r["venue"] for r in rows}, {"OKX"})
        self.assertEqual(sum(1 for t in trace if t.get("disposition") == "DERIVATIVE"), 2)
        self.assertTrue(accounting["consistent"])
        self.assertEqual([t.venue for t in seen], ["OKX", "OKX"])


class OkxFundingHistoryTests(unittest.TestCase):
    fake = FundingHistoryTests.fake

    def history(self, stamps, *, realized=lambda ts: "0.0001", sort_newest_first=True):
        def route(q):
            limit, after = int(q["limit"]), int(q["after"]) if "after" in q else None
            rows = [ts for ts in stamps if after is None or ts < after]
            rows = sorted(rows, reverse=True)[:limit]
            if not sort_newest_first:
                rows = sorted(rows)
            return {"code": "0", "msg": "", "data": [{"instType": "SWAP", "instId": SWAP, "fundingRate": "0.0003", "realizedRate": realized(ts),
                                                      "fundingTime": str(ts), "method": "current_period", "formulaType": "noRate"} for ts in rows]}
        return route

    def candles(self, have):
        def route(q):
            ts = int(q["after"]) - 1                                  # after = settlement + 1: the newest candle earlier than that opens at the settlement
            return {"code": "0", "msg": "", "data": [[str(ts), "60123.4", "60200", "60100", "60150", "1"]] if ts in have else []}
        return route

    def test_pages_backwards_from_the_end_keeps_the_range_and_books_the_realized_rate(self):
        from crypto_stat_arb.funding_history import fetch_okx
        stamps = [k * 8 * HOUR_MS for k in range(1, 8)]
        http, calls = self.fake({"/api/v5/public/funding-rate-history": self.history(stamps),
                                 "/api/v5/market/history-mark-price-candles": self.candles(set(stamps[:-1]))})
        stats = {}
        records = fetch_okx(SWAP, PERP, stamps[1], stamps[5], http=http, limit=2, stats=stats)
        self.assertEqual([r["funding_ts_ms"] for r in records], stamps[1:6])
        self.assertEqual({r["rate"] for r in records}, {"0.0001"})                            # realizedRate, not the requested fundingRate
        self.assertEqual({r["requested_rate"] for r in records}, {"0.0003"})
        self.assertTrue(all(r["settlement_history"] and r["source"] == "OBSERVED" for r in records))
        self.assertEqual({r["mark_price"] for r in records}, {"60123.4"})
        self.assertIn("mark", records[0]["mark_source"])
        self.assertTrue(all(urlparse(u).hostname == "www.okx.com" for u in calls))

    def test_either_row_order_pages_the_same_and_a_missing_realized_rate_is_skipped(self):
        from crypto_stat_arb.funding_history import fetch_okx
        stamps = [k * 8 * HOUR_MS for k in range(1, 6)]
        http, _ = self.fake({"/api/v5/public/funding-rate-history": self.history(stamps, realized=lambda ts: "" if ts == stamps[2] else "0.0001", sort_newest_first=False)})
        stats = {}
        records = fetch_okx(SWAP, PERP, 0, 10**13, http=http, limit=2, with_marks=False, stats=stats)
        self.assertEqual([r["funding_ts_ms"] for r in records], [ts for ts in stamps if ts != stamps[2]])
        self.assertEqual(stats["skipped_no_realized_rate"], 1)
        self.assertTrue(all(r["mark_price"] is None and r["mark_source"] == "" for r in records))

    def test_a_cursor_that_does_not_move_stops_the_pager(self):
        from crypto_stat_arb.funding_history import fetch_okx
        stuck = lambda q: {"code": "0", "data": [{"instId": SWAP, "realizedRate": "0.0001", "fundingRate": "0.0001", "fundingTime": str(8 * HOUR_MS)},
                                                 {"instId": SWAP, "realizedRate": "0.0001", "fundingRate": "0.0001", "fundingTime": str(16 * HOUR_MS)}]}
        http, calls = self.fake({"/api/v5/public/funding-rate-history": stuck})
        records = fetch_okx(SWAP, PERP, 0, 10**13, http=http, limit=2, with_marks=False)
        self.assertEqual(len(records), 2)
        self.assertLessEqual(len(calls), 2)

    def test_the_eea_host_can_be_named_and_nothing_else(self):
        """3 Dec live check: www.okx.com does not answer from the owner's Mac (the ISP); my.okx.com, OKX's other public host (already allowed for the clock probe), does."""
        from crypto_stat_arb.funding_history import fetch_okx
        stamps = [8 * HOUR_MS]
        http, calls = self.fake({"/api/v5/public/funding-rate-history": self.history(stamps)})
        fetch_okx(SWAP, PERP, 0, 10**13, http=http, with_marks=False, api="https://my.okx.com")
        self.assertEqual({urlparse(u).hostname for u in calls}, {"my.okx.com"})
        with self.assertRaisesRegex(ValueError, "non-public"):
            fetch_okx(SWAP, PERP, 0, 10**13, http=http, with_marks=False, api="https://evil.example")

    def test_the_real_get_sends_a_user_agent(self):
        """3 Dec live check: without one, OKX answered HTTP 403 "error code: 1010" (Cloudflare refuses Python's default User-Agent)."""
        from unittest import mock
        from crypto_stat_arb import funding_history
        with mock.patch("crypto_stat_arb.testnet.urllib_http", return_value=(200, "{}")) as http:
            funding_history.urllib_get("https://my.okx.com/api/v5/public/funding-rate-history?instId=X")
        self.assertEqual(http.call_args.args[2], {"User-Agent": funding_history.USER_AGENT})

    def test_an_error_code_is_not_an_empty_history(self):
        from crypto_stat_arb.funding_history import fetch_okx
        http, _ = self.fake({"/api/v5/public/funding-rate-history": lambda q: {"code": "51001", "msg": "Instrument ID does not exist", "data": []}})
        with self.assertRaisesRegex(ConnectionError, "51001"):
            fetch_okx(SWAP, PERP, 0, 10**13, http=http, with_marks=False)

    def test_the_records_load_into_the_funding_book_and_snap_to_the_schedule(self):
        from crypto_stat_arb.funding import FundingRateBook
        from crypto_stat_arb.funding_history import fetch_okx, write_jsonl
        stamps = [k * 8 * HOUR_MS + 3 for k in range(1, 4)]                                  # 3 ms after each boundary
        http, _ = self.fake({"/api/v5/public/funding-rate-history": self.history(stamps)})
        records = fetch_okx(SWAP, PERP, 0, 10**13, http=http, with_marks=False)
        with tempfile.TemporaryDirectory() as directory:
            path = write_jsonl(records, Path(directory) / "okx.jsonl")
            book = FundingRateBook().load_jsonl(path)
        self.assertEqual(book.rejected, [])
        self.assertEqual(sorted(ts for (_, _, ts) in book.realized), [ts * 1_000_000 for ts in stamps])
        self.assertEqual({r.rate for r in book.realized.values()}, {Decimal("0.0001")})
        self.assertTrue(all(r.settlement_history and not r.predicted for r in book.realized.values()))


def snapshot(venue, ts, sequence, bid, ask):
    native = {"lastUpdateId": sequence} if venue == "BINANCE" else {"u": sequence}
    return {"event_type": "BOOK_SNAPSHOT", "venue": venue, "instrument_id": PERP,
            "exchange_ts_ns": ts - 100_000, "receive_ts_ns": ts, "sequence": sequence,
            "bids": [[bid, "1.000"]], "asks": [[ask, "1.000"]], "native": native}


class PerpetualSessionTests(unittest.TestCase):
    def test_funding_settles_at_the_exchange_mark_and_forecasts_use_the_stream(self):
        settle = 8 * HOUR_MS * 1_000_000
        start = settle - 120 * 10**9                                   # 07:58:00
        events = [snapshot("BINANCE", start, 100, "59999.90", "60000.00"),
                  snapshot("BYBIT", start + 10**6, 900, "60120.00", "60120.10")]     # 20 bps: the arb trades
        for n in range(1, 5):                                          # quiet books to 08:02
            ts = start + n * 60 * 10**9
            events += [snapshot("BINANCE", ts, 100 + n, "60050.00", "60050.10"),
                       snapshot("BYBIT", ts + 10**6, 900 + n, "60050.00", "60050.10")]
        tickers = []
        for k, ts in enumerate((start + 30 * 10**9, settle - 2 * 10**9, settle + 5 * 10**9)):
            for venue, mark in (("BINANCE", "60040"), ("BYBIT", "60045")):
                tickers.append(DerivativeTicker(
                    event_id=f"{venue}-{k}", venue=venue, instrument_id=PERP, symbol="BTCUSDT",
                    exchange_ts_ns=ts, source_ts_ns=ts, receive_ts_ns=ts, mark_price=Decimal(mark) + k,
                    index_price=Decimal("60030"), funding_rate=Decimal("0.0002"),
                    next_funding_ts_ns=settle + 8 * HOUR_MS * 1_000_000 if k == 2 else settle,
                    raw_ref=f"raw#{venue}{k}", adapter_version="test", arrival_ordinal=k))
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            raw = json.loads(PERP_CONFIG.read_text())
            raw["funding"]["settle_lag_ms"] = 0
            raw["funding"]["rates"] = [   # realised history: no mark (as Bybit's) -> exchange mark used
                {"venue": v, "instrument_id": PERP, "funding_ts_ns": settle, "rate": "0.0001",
                 "settlement_history": True} for v in ("BINANCE", "BYBIT")]
            config = base / "perp.json"
            config.write_text(json.dumps(raw))
            (base / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
            (base / "derivatives.jsonl").write_text("".join(json.dumps(t.to_dict()) + "\n" for t in tickers))
            out = base / "out"
            result = run_backtest(config, base / "events.jsonl", out, derivatives_log=base / "derivatives.jsonl")
            funding = json.loads((out / "funding_report.json").read_text())
            report = json.loads((out / "economic_reconciliation.json").read_text())
            ledger = [json.loads(line) for line in (out / "economic_events.jsonl").open()]
        booked = [e for e in ledger if e["event_type"] == "FUNDING"]
        self.assertEqual(len(booked), 2)
        marks = {e["venue"]: e["valuation_price"] for e in booked}
        self.assertEqual(marks, {"BINANCE": "60041", "BYBIT": "60046"})   # last venue mark before 08:00
        self.assertTrue(all(e["valuation_source"].startswith("exchange mark") for e in booked))
        self.assertEqual(funding["mark_basis"], "EXCHANGE_MARK")
        self.assertEqual(funding["rules"]["predictions_observed"], 6)
        predicted = {p["venue"]: p for p in funding["predicted"]}
        self.assertEqual(predicted["BINANCE"]["predicted_rate"], "0.0002")
        self.assertEqual(predicted["BINANCE"]["next_funding_ts_ns"], settle + 8 * HOUR_MS * 1_000_000)
        self.assertEqual(result["economics"]["status"], "RECONCILED", report["checks"])
        self.assertTrue(all(check["passed"] for check in report["checks"]), report["checks"])


if __name__ == "__main__":
    unittest.main()


class _FakePerpVenue:
    """A stateful fake of the two perpetual testnet APIs (no network): orders keyed by client id, an amend/modify moves the SAME order (same venue order id, new price and total quantity).
    `refuse_amend` makes the venue refuse an amend; `fill(link, qty)` fills an order (part or all)."""

    def __init__(self, venue: str):
        self.venue, self.orders, self.calls, self.refuse_amend, self.next_id = venue, {}, [], False, 1000
        self.cross = None              # F04b: None | "reason" (the amend ENDS the order and the venue says post-only) | "silent" (it ends the order and gives no reason)
        self.fail_amend = 0            # F04b: the next n amend calls raise (no answer: a timeout / a disconnect after the send); the amend still REACHES the venue when `amend_lands`
        self.amend_lands = False
        self.fail_query = 0            # F04b: the next n order queries raise (the gateway is down)

    def fill(self, link, qty):
        o = self.orders[link]
        o["cum"] = min(o["qty"], o["cum"] + Decimal(qty))
        o["status"] = "FILLED" if o["cum"] >= o["qty"] else "PARTIAL"

    def _bybit_row(self, link):
        o = self.orders[link]
        status = {"NEW": "New", "PARTIAL": "PartiallyFilled", "FILLED": "Filled", "CANCELLED": "Cancelled"}[o["status"]]
        return {"orderId": o["id"], "orderLinkId": link, "price": str(o["price"]), "qty": str(o["qty"]), "cumExecQty": str(o["cum"]), "avgPrice": str(o["price"]) if o["cum"] else "0", "orderStatus": status,
                "rejectReason": o.get("reject", "EC_NoError")}

    def _binance_row(self, link):
        o = self.orders[link]
        status = {"NEW": "NEW", "PARTIAL": "PARTIALLY_FILLED", "FILLED": "FILLED", "CANCELLED": "CANCELED", "EXPIRED": "EXPIRED"}[o["status"]]
        return {"orderId": o["id"], "clientOrderId": link, "price": str(o["price"]), "origQty": str(o["qty"]), "executedQty": str(o["cum"]), "avgPrice": str(o["price"]) if o["cum"] else "0", "status": status, "updateTime": 1}

    def __call__(self, method, url, headers, body, timeout):
        parsed = urlparse(url)
        q = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        b = json.loads(body) if body else {}
        self.calls.append((method, parsed.path))
        is_amend = parsed.path == "/v5/order/amend" or method == "PUT"
        is_query = parsed.path in ("/v5/order/realtime", "/v5/order/history") or (method == "GET" and parsed.path == "/fapi/v1/order")
        if is_amend and self.fail_amend:
            self.fail_amend -= 1
            if self.amend_lands:                                      # the request reached the venue (a lost answer): it moved the order
                link = b.get("orderLinkId") or q.get("origClientOrderId")
                self.orders[link]["price"] = Decimal(b.get("price") or q.get("price"))
            raise ConnectionError("injected: no answer to the amend")
        if is_query and self.fail_query:
            self.fail_query -= 1
            raise ConnectionError("injected: the gateway is down")
        if is_amend and self.cross is not None:
            link = b.get("orderLinkId") or q.get("origClientOrderId")
            o = self.orders[link]
            if self.venue == "BYBIT":
                o["status"] = "CANCELLED"
                o["reject"] = "EC_PostOnlyWillTakeLiquidity" if self.cross == "reason" else "EC_NoError"
                return 200, json.dumps({"retCode": 0, "result": {"orderId": o["id"]}})
            o["status"] = "EXPIRED"
            if self.cross == "reason":
                return 400, json.dumps({"code": -5022, "msg": "Due to the order could not be executed as maker, the Post Only order will be rejected."})
            return 200, json.dumps({**self._binance_row(link), "timeInForce": "GTX"})
        if self.venue == "BYBIT":
            if parsed.path == "/v5/order/create":
                self.next_id += 1
                self.orders[b["orderLinkId"]] = {"id": str(self.next_id), "price": Decimal(b["price"]), "qty": Decimal(b["qty"]), "cum": Decimal("0"), "status": "NEW"}
                return 200, json.dumps({"retCode": 0, "result": {"orderId": str(self.next_id)}})
            if parsed.path == "/v5/order/amend":
                o = self.orders.get(b["orderLinkId"])
                if o is None or o["status"] in ("FILLED", "CANCELLED"):
                    return 200, json.dumps({"retCode": 110001, "retMsg": "order not exists or too late to replace"})
                if self.refuse_amend:
                    return 200, json.dumps({"retCode": 10001, "retMsg": "params error"})
                o["price"], o["qty"] = Decimal(b["price"]), Decimal(b["qty"])
                return 200, json.dumps({"retCode": 0, "result": {"orderId": o["id"]}})
            if parsed.path in ("/v5/order/realtime", "/v5/order/history"):
                link = q["orderLinkId"]
                return 200, json.dumps({"retCode": 0, "result": {"list": [self._bybit_row(link)] if link in self.orders else []}})
            if parsed.path == "/v5/order/cancel":
                o = self.orders.get(b["orderLinkId"])
                if o is None or o["status"] in ("FILLED", "CANCELLED"):
                    return 200, json.dumps({"retCode": 110001, "retMsg": "order not exists"})
                o["status"] = "CANCELLED"
                return 200, json.dumps({"retCode": 0, "result": {}})
            if parsed.path == "/v5/execution/list":
                return 200, json.dumps({"retCode": 0, "result": {"list": []}})
        else:
            if method == "POST":
                self.next_id += 1
                self.orders[q["newClientOrderId"]] = {"id": self.next_id, "price": Decimal(q["price"]), "qty": Decimal(q["quantity"]), "cum": Decimal("0"), "status": "NEW"}
                return 200, json.dumps(self._binance_row(q["newClientOrderId"]))
            link = q.get("origClientOrderId")
            if link not in self.orders and parsed.path == "/fapi/v1/order":
                return 400, json.dumps({"code": -2013, "msg": "Order does not exist."})
            if method == "PUT":
                o = self.orders[link]
                if o["status"] in ("FILLED", "CANCELLED", "EXPIRED"):
                    return 400, json.dumps({"code": -2013, "msg": "Order does not exist."})
                if self.refuse_amend:
                    return 400, json.dumps({"code": -5027, "msg": "No need to modify the order."})
                o["price"], o["qty"] = Decimal(q["price"]), Decimal(q["quantity"])
                return 200, json.dumps(self._binance_row(link))
            if method == "GET" and parsed.path == "/fapi/v1/order":
                return 200, json.dumps(self._binance_row(link))
            if method == "DELETE":
                o = self.orders[link]
                if o["status"] in ("FILLED", "CANCELLED", "EXPIRED"):
                    return 400, json.dumps({"code": -2011, "msg": "Unknown order sent."})
                o["status"] = "CANCELLED"
                return 200, json.dumps(self._binance_row(link))
            if parsed.path == "/fapi/v1/userTrades":
                return 200, json.dumps([])
        raise AssertionError(f"unexpected call {method} {parsed.path}")


class PerpetualAmend(unittest.TestCase):
    """(e), owner 17 Nov: a REPLACE is an amend IN PLACE on the perpetual testnet transports (Bybit amend-order, Binance modify-order), never a second order; until 17 Nov a REPLACE was sent as a
    SUBMIT. Fake venues only, no network."""

    def transports(self):
        from crypto_stat_arb.testnet import BinanceFuturesTestnetTransport, BybitV5LinearTestnetTransport
        out = {}
        for venue, cls in (("BYBIT", BybitV5LinearTestnetTransport), ("BINANCE", BinanceFuturesTestnetTransport)):
            fake = _FakePerpVenue(venue)
            out[venue] = (cls(symbols={PERP: "SOLUSDT"}, http=fake, clock_ms=lambda: 1_700_000_000_000, sleep=lambda s: None, settle_queries=2), fake)
        return out

    @staticmethod
    def req(action, order_id, price="100.00", qty="1", target=None):
        return {"action": action, "order_id": order_id, "instrument_id": PERP, "side": "BUY", "order_type": "LIMIT", "time_in_force": "GTC", "post_only": True,
                "price": price, "quantity": qty, **({"target_order_id": target} if target else {})}

    def creates(self, fake):
        return sum(1 for m, p in fake.calls if p == "/v5/order/create" or (m == "POST" and p == "/fapi/v1/order"))

    def test_an_amend_moves_the_same_order_and_the_replacement_id_follows_it(self):
        for venue, (t, fake) in self.transports().items():
            t(self.req("SUBMIT", "q1"), SECRET)
            venue_id = fake.orders["q1"]["id"]
            events = t(self.req("REPLACE", "q1-r1", price="100.05", target="q1"), SECRET)
            self.assertEqual([e["event_type"] for e in events], ["REPLACED", "ACKNOWLEDGED"], venue)
            self.assertEqual(self.creates(fake), 1, venue)                                      # ONE order ever placed
            self.assertEqual((list(fake.orders), fake.orders["q1"]["id"], fake.orders["q1"]["price"]), (["q1"], venue_id, Decimal("100.05")), venue)
            fake.fill("q1", "0.4")
            (state,) = t(self.req("QUERY", "q1-r1"), SECRET)                                    # the replacement id is answered by the venue order
            self.assertEqual((state["event_type"], state["cumulative_filled_quantity"]), ("PARTIAL", "0.4"), venue)
            # a second amend of the replacement: still the same venue order
            t(self.req("REPLACE", "q1-r2", price="100.06", target="q1-r1"), SECRET)
            self.assertEqual((self.creates(fake), fake.orders["q1"]["price"]), (1, Decimal("100.06")), venue)
            (state,) = t(self.req("QUERY", "q1-r2"), SECRET)
            self.assertEqual(state["cumulative_filled_quantity"], "0", venue)                    # the 0.4 filled before this amend belongs to the earlier order of the lineage
            fake.fill("q1", "0.1")
            (state,) = t(self.req("QUERY", "q1-r2"), SECRET)
            self.assertEqual(state["cumulative_filled_quantity"], "0.1", venue)
            events = t({**self.req("CANCEL", "x1", target="q1-r2")}, SECRET)                   # a cancel of the replacement cancels the venue order
            self.assertEqual(fake.orders["q1"]["status"], "CANCELLED", venue)
            self.assertEqual(events[-1]["event_type"], "CANCELLED", venue)

    def test_a_refused_amend_leaves_the_order_unchanged_and_sends_nothing_else(self):
        for venue, (t, fake) in self.transports().items():
            t(self.req("SUBMIT", "q1"), SECRET)
            fake.refuse_amend = True
            (event,) = t(self.req("REPLACE", "q1-r1", price="100.05", target="q1"), SECRET)
            self.assertEqual(event["event_type"], "REJECTED", venue)
            self.assertIn("amend rejected, order unchanged", event["reason"])
            self.assertEqual((self.creates(fake), fake.orders["q1"]["price"], fake.orders["q1"]["status"]), (1, Decimal("100.00"), "NEW"), venue)
            (state,) = t(self.req("QUERY", "q1-r1"), SECRET) if venue == "BINANCE" else (None,)
            if venue == "BINANCE":
                self.assertIsNone(state["event_type"])                                        # the replacement never existed at the venue

    def test_an_amend_after_the_order_filled_is_refused_as_not_open(self):
        for venue, (t, fake) in self.transports().items():
            t(self.req("SUBMIT", "q1"), SECRET)
            fake.fill("q1", "1")
            (event,) = t(self.req("REPLACE", "q1-r1", price="100.05", target="q1"), SECRET)
            self.assertEqual(event["event_type"], "REJECTED", venue)
            self.assertIn("replace target is not open", event["reason"])
            self.assertEqual(self.creates(fake), 1, venue)

    def test_a_spot_transport_refuses_an_amend_and_sends_nothing(self):
        from crypto_stat_arb.testnet import BinanceSpotTestnetTransport, BybitV5TestnetTransport
        for cls in (BinanceSpotTestnetTransport, BybitV5TestnetTransport):
            http = FakeHttp([])
            (event,) = cls(symbols={PERP: "SOLUSDT"}, http=http)(self.req("REPLACE", "q1-r1", target="q1"), SECRET)
            self.assertEqual(event["event_type"], "REJECTED")
            self.assertIn("amend not supported", event["reason"])
            self.assertEqual(http.calls, [])


class F04bAmendFaultsThroughTheRealOrderPath(unittest.TestCase):
    """F04 b (owner 20 Nov): what the testnet drill cannot induce, on FAKE venues with fault injection, through the real-order chain OMS -> TestnetVenueAdapter -> perpetual transport -> fake venue: a post-only
    amend to a crossing price that ENDS the order (with and without the venue's post-only reason), an amend timeout (the amend lost or landed), a disconnect during an amend, and a duplicate Filled. The state
    contract is the v1_15 simulator's: the order ends (or stays) as the venue says, nothing rests that the venue does not have, no second order is ever placed, fills are booked once and kept. No network."""

    def build(self, venue):
        from dataclasses import replace as _r
        from crypto_stat_arb.execution import DispatchPolicy, OrderTimeoutPolicy, StrategyDirectedRouter
        from crypto_stat_arb.hedge_lifecycle import HedgePolicy
        from crypto_stat_arb.ledger import Ledger
        from crypto_stat_arb.oms import OMS
        from crypto_stat_arb.testnet import TestnetVenueAdapter
        from crypto_stat_arb.testnet import BinanceFuturesTestnetTransport, BybitV5LinearTestnetTransport
        from test_restart_resilience import INSTR_FT, ScriptedVenue, _ft_books, _ft_instruments, _ft_opportunity, risk
        self.fake = _FakePerpVenue(venue)
        cls = BybitV5LinearTestnetTransport if venue == "BYBIT" else BinanceFuturesTestnetTransport
        transport = cls(symbols={INSTR_FT: "SOLUSDT"}, http=self.fake, clock_ms=lambda: 1_700_000_000_000, sleep=lambda s: None, settle_queries=2)
        self.adapter = TestnetVenueAdapter(venue, lambda req: transport(req, SECRET))
        other = "BINANCE" if venue == "BYBIT" else "BYBIT"
        inst = _ft_instruments()
        self.oms = OMS(inst, risk(), Ledger(), router=StrategyDirectedRouter(inst, adapters={venue: self.adapter, other: ScriptedVenue(other, ["fill"] * 4, price="60000")}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=HedgePolicy(retry_limit=1),
                       order_timeout_policy=OrderTimeoutPolicy(report_timeout_ns=100_000_000, query_interval_ns=50_000_000, max_queries=5))
        self.oms.amend_enabled = True
        self.books = _ft_books()
        self.plan = self.oms.execute(_r(_ft_opportunity(), buy_venue=venue, sell_venue=other), self.books, maker_venue=venue)
        self.maker = self.plan.children[0]
        self.t = 200_000_000
        self.assertEqual(self.maker.state.value, "ACKNOWLEDGED", venue)
        return self

    def creates(self):
        return sum(1 for m, p in self.fake.calls if p == "/v5/order/create" or (m == "POST" and p == "/fapi/v1/order"))

    def events(self, *names):
        return [e for e in self.oms.ledger.events if e["event_type"] in names]

    def live(self):
        return [c for c in self.plan.children if c.order_role == "PRIMARY" and c.state.value in ("ACKNOWLEDGED", "PARTIAL", "AMEND_PENDING", "SENT")]

    def booked(self):
        ids = {c.order_id for c in self.plan.children if c.order_role == "PRIMARY"}
        return sum((Decimal(str(e["fill_quantity"])) for e in self.events("FILL") if e.get("order_id") in ids), Decimal("0"))

    def contract(self, venue):
        """The invariants every case shares: one order ever placed at the venue, never two live primary orders, what the venue filled booked once."""
        self.assertEqual(self.creates(), 1, venue)
        self.assertLessEqual(len(self.live()), 1, venue)
        self.assertEqual(self.booked(), self.fake.orders[next(iter(self.fake.orders))]["cum"], venue)

    def fill_at_venue(self, qty):
        from test_oms_amend import stream_update
        from crypto_stat_arb.execution import ExecutionEventType
        link = next(iter(self.fake.orders))
        self.fake.fill(link, qty)
        self.oms.ingest_order_update(stream_update(self.plan, self.maker, 1, ExecutionEventType.PARTIAL, str(self.fake.orders[link]["cum"]), self.t, price=str(self.fake.orders[link]["price"])))

    def test_crossing_amend_with_the_venue_reason_ends_the_order_as_the_simulator_does(self):
        from crypto_stat_arb.simulation.queue_adapter import QueueAwareVenueAdapter
        from crypto_stat_arb.testnet import AMEND_CROSS_ENDED
        self.assertEqual(AMEND_CROSS_ENDED, QueueAwareVenueAdapter.AMEND_CROSS_ENDED)          # the same reason text as the v1_15 simulator
        for venue in ("BYBIT", "BINANCE"):
            self.build(venue)
            self.fill_at_venue("0.001")                                                         # a fill before the amend is kept
            self.fake.cross = "reason"
            self.assertEqual(self.oms.request_amend(self.maker.order_id, self.maker.limit_price + Decimal("100"), self.t + 1), "REQUESTED")
            (rej,) = self.events("AMEND_REJECTED")
            self.assertTrue(rej["reason"].startswith(AMEND_CROSS_ENDED), (venue, rej["reason"]))
            self.assertIn("rejectReason=EC_PostOnlyWillTakeLiquidity" if venue == "BYBIT" else "code=-5022", rej["reason"])   # the venue field and value used, quoted
            self.assertEqual((self.maker.state.value, self.events("AMEND_CONFIRMED"), self.events("AMEND_TIMEOUT")), ("CANCELLED", [], []), venue)
            self.assertEqual(self.live(), [])
            self.contract(venue)

    def test_crossing_amend_with_no_reason_reports_the_end_state_with_reason_unknown(self):
        from crypto_stat_arb.testnet import AMEND_CROSS_ENDED
        for venue in ("BYBIT", "BINANCE"):
            self.build(venue)
            self.fake.cross = "silent"
            self.oms.request_amend(self.maker.order_id, self.maker.limit_price + Decimal("100"), self.t + 1)
            (rej,) = self.events("AMEND_REJECTED")
            self.assertFalse(rej["reason"].startswith(AMEND_CROSS_ENDED), venue)                # never claimed without the venue's own reason
            self.assertIn("reason UNKNOWN", rej["reason"])
            self.assertEqual(self.maker.state.value, "CANCELLED", venue)
            self.contract(venue)

    def test_an_amend_timeout_keeps_the_timeout_and_the_owed_query_then_the_venue_answer_decides(self):
        for venue in ("BYBIT", "BINANCE"):
            for lands in (False, True):
                self.build(venue)
                self.fake.fail_amend, self.fake.amend_lands = 1, lands
                self.oms.request_amend(self.maker.order_id, self.maker.limit_price + Decimal("1"), self.t + 1)
                for k in range(1, 40):
                    self.oms.advance_time(self.t + k * 50_000_000, self.books)
                self.assertEqual(len(self.events("AMEND_TIMEOUT")), 1, (venue, lands))         # kept in the journal (owner condition 1b)
                self.assertTrue(self.events("VENUE_ORDER_QUERY"), (venue, lands))
                self.assertFalse(self.oms.amend_query_owed(self.maker.order_id), (venue, lands))
                self.contract(venue)
                self.assertEqual(len(self.live()), 1, (venue, lands))                           # the venue still has the order: exactly one live order, never two

    def test_a_disconnect_during_an_amend_queries_until_the_gateway_answers(self):
        for venue in ("BYBIT", "BINANCE"):
            self.build(venue)
            self.fake.fail_amend, self.fake.fail_query = 1, 3
            self.oms.request_amend(self.maker.order_id, self.maker.limit_price + Decimal("1"), self.t + 1)
            for k in range(1, 60):
                self.oms.advance_time(self.t + k * 50_000_000, self.books)
            self.assertEqual(len(self.events("AMEND_TIMEOUT")), 1, venue)
            self.assertFalse(self.oms.amend_query_owed(self.maker.order_id), venue)               # answered once the gateway came back
            self.assertEqual(self.fake.fail_query, 0, venue)
            self.contract(venue)

    def test_a_duplicate_filled_is_booked_once(self):
        from test_oms_amend import stream_update
        from crypto_stat_arb.execution import ExecutionEventType
        for venue in ("BYBIT", "BINANCE"):
            self.build(venue)
            link = next(iter(self.fake.orders))
            self.fake.fill(link, str(self.fake.orders[link]["qty"]))
            for n in (1, 2):                                                                    # the venue reports Filled twice
                self.oms.ingest_order_update(stream_update(self.plan, self.maker, n, ExecutionEventType.FILLED, str(self.fake.orders[link]["cum"]), self.t + n, price=str(self.fake.orders[link]["price"])))
            self.contract(venue)


class SorPart5SelfTradePrevention(unittest.TestCase):
    """SOR AND DESK ORDER (owner 5 Dec) part 5: an STP mode on every order, chosen by its purpose, read from capabilities.py; the self-trade expiry is a final state."""

    def test_mode_by_purpose_and_venue(self):
        from crypto_stat_arb.capabilities import stp_mode
        self.assertEqual([stp_mode(v, "PERP", "hedge") for v in ("BINANCE", "BYBIT", "OKX")], ["EXPIRE_MAKER", "CancelMaker", "cancel_maker"])
        self.assertEqual([stp_mode(v, "PERP", "entry") for v in ("BINANCE", "BYBIT", "OKX")], ["EXPIRE_TAKER", "CancelTaker", "cancel_taker"])
        self.assertEqual(stp_mode("BYBIT", "PERP", "entry", {"entry": "both"}), "CancelBoth")
        self.assertIsNone(stp_mode("BYBIT", "PERP", ""))

    def test_payload_field_only_with_the_switch_and_a_purpose(self):
        def sent(stp, **req):
            http = FakeHttp([(200, {"orderId": 9, "status": "NEW", "executedQty": "0"})])
            t = BinanceFuturesTestnetTransport(symbols={PERP: "BTCUSDT"}, http=http, clock_ms=lambda: 1_700_000_000_000)
            t.stp_by_purpose = stp
            t(perp_request(**req), SECRET)
            return parse_qs(urlparse(http.calls[0][1]).query.rsplit("&signature=", 1)[0]).get("selfTradePreventionMode")
        self.assertIsNone(sent(None, purpose="hedge"))                     # switch off: the payload as before
        self.assertIsNone(sent({}))                                         # no purpose: no field
        self.assertEqual(sent({}, purpose="hedge"), ["EXPIRE_MAKER"])
        self.assertEqual(sent({}, purpose="entry"), ["EXPIRE_TAKER"])
        self.assertIsNone(sent({}, purpose="entry", post_only=True, time_in_force="GTC"))     # GTX: Binance applies STP to IOC/GTC/GTD only

    def test_self_trade_expiry_is_final(self):
        from crypto_stat_arb.order_state_machine import TERMINAL, Event, Kind, State, replay
        r = replay([Event(Kind.SUBMIT, 0, 0), Event(Kind.ACK, 1, 1), Event(Kind.FILL, 2, 2, cum=0.4), Event(Kind.STP_EXPIRE, 3, 3, cum=0.4)])
        self.assertEqual((r.state, r.booked, r.violations), (State.EXPIRED_STP, 0.4, []))
        self.assertIn(State.EXPIRED_STP, TERMINAL)


def _drill_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("testnet_amend_drill_stp", Path(__file__).resolve().parents[1] / "scripts" / "testnet_amend_drill.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class StpDrillUser7Dec(unittest.TestCase):
    """User 7 Dec (item 1): the STP drill as v1_20 + sor.stp, a dry start with no key and no request, the smallest valid sizes, and the venues' own order-response fields (allowlist, no ids)."""

    def test_the_recorder_keeps_only_allowlisted_fields_of_order_responses(self):
        drill = _drill_module()
        sink: dict = {}
        body = json.dumps({"retCode": 0, "result": {"orderId": "X1", "orderLinkId": "L1", "orderStatus": "Cancelled", "smpType": "CancelTaker", "smpOrderId": "X0", "rejectReason": "EC_BySelfMatch",
                                                     "price": "130", "qty": "0.1"}})
        call = drill.stp_field_recorder(lambda *a: (200, body), sink)
        self.assertEqual(call("POST", "https://api-testnet.bybit.com/v5/order/create?sig=s", {}, b"{}", 5.0), (200, body))       # forwarded unchanged
        call("GET", "https://api-testnet.bybit.com/v5/position/list?x=1", {}, None, 5.0)                                          # not an order endpoint: not kept
        self.assertEqual(sink, {"BYBIT": [{"method": "POST", "path": "/v5/order/create", "http_status": 200,
                                           "fields": [{"retCode": "0"}, {"orderStatus": "Cancelled", "smpType": "CancelTaker", "rejectReason": "EC_BySelfMatch"}]}]})
        self.assertNotIn("X1", json.dumps(sink))
        self.assertNotIn("X0", json.dumps(sink))

    def test_smallest_valid_sizes(self):
        from decimal import Decimal
        drill = _drill_module()
        self.assertEqual(drill.stp_size("BYBIT", Decimal("130")), Decimal("0.1"))
        self.assertEqual(drill.stp_size("OKX", Decimal("130")), Decimal("0.01"))
        self.assertEqual(drill.stp_size("BINANCE", Decimal("130")), Decimal("0.04"))            # 0.04 x 130 = 5.2 >= 5; 0.03 x 130 = 3.9 < 5
        self.assertEqual(drill.stp_size("BINANCE", Decimal("600")), Decimal("0.01"))

    def test_the_dry_start_builds_v1_20_with_the_override_and_sends_nothing(self):
        from unittest import mock
        drill = _drill_module()

        def unreachable(*a, **k):
            raise ConnectionError("offline in the test")
        with tempfile.TemporaryDirectory() as tmp, mock.patch("crypto_stat_arb.testnet.urllib_http", unreachable):
            report = drill.step_stp_dry(Path(tmp), "perp_perp_maker_taker_v1_20", ("sor.stp={}",))
        self.assertEqual(report["result"], "PASS", report["checks"])
        self.assertEqual(report["http_requests_attempted"], 0)
        self.assertTrue(report["okx_instrument_rules_source"].startswith("CANNED"))
        main = report["cases"]["profile_with_overrides"]
        self.assertEqual(main["field_by_purpose"]["BINANCE"]["entry"], {"selfTradePreventionMode": "EXPIRE_TAKER"})
        self.assertEqual(main["field_by_purpose"]["BYBIT"]["hedge"], {"smpType": "CancelMaker"})
        self.assertIn("is TEST", report["cases"]["control_v1_22"]["refused"])

    def test_step10_a_rejected_maker_is_not_run_and_self_traded_needs_a_fill(self):
        """Step 10 (7 Dec): the label bug of the 7 Dec drill. A maker the venue rejected left no open order and an unchanged position, which was read as SELF_TRADED."""
        drill = _drill_module()
        self.assertEqual(drill.stp_case_result(0, 0, ["EXPIRED"], False)[0], "NOT RUN")                 # the post-only bid was rejected (would cross): no case
        self.assertEqual(drill.stp_case_result(1, 0, ["FILLED"], False)[0], "SELF_TRADED")
        self.assertEqual(drill.stp_case_result(1, 0, ["EXPIRED"], False)[0], "UNCLEAR")                  # bid gone, no fill: not a self-trade
        self.assertEqual(drill.stp_case_result(1, 1, ["EXPIRED"], False)[0], "PREVENTED")
        self.assertEqual(drill.stp_case_result(1, 1, ["PARTIALLY_FILLED"], True)[0], "UNCLEAR")         # traded with someone else
        self.assertEqual(drill.stp_case_result(1, 1, [], True)[0], "UNCLEAR")
