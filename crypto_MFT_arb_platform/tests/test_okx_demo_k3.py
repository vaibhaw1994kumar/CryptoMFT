"""K3 (owner 27 Nov 2026, "yes, global"): OKX v5 SWAP demo trading in the core, HEDGE-ONLY. Fakes only: a scripted OKX REST, a scripted websocket. No key, no network, no demo order.

The response shapes are OKX's v5 docs (EEA copy, read 27 Nov) and the old trading_platform_poc/okx_demo.py: UNVERIFIED on demo. Instrument rules are test values (ct_val 0.01, lot 1, min 1, tick 0.01)."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from crypto_stat_arb.testnet import (OKX_DEMO_HEADER, TESTNET_HOSTS, TESTNET_KEY_ENV, TRANSPORTS, EnvironmentTestnetSecretManager, OkxV5SwapDemoTransport, okx_client_order_id,
                                     okx_order_id_of, split_secret, split_secret_okx)
from crypto_stat_arb.venue_semantics_perp import OKX, classify_reject

KEY, SECRET, PASS = "okx-key-0001", "OKXSECRETTEXT", "pass:word"          # the passphrase holds a colon on purpose
SECRET_MV = memoryview(f"{KEY}:{SECRET}:{PASS}".encode())
INSTR, SYMBOL = "SOL-USDT-PERP", "SOL-USDT-SWAP"
RULES = {INSTR: {"ct_val": "0.01", "lot_size": "1", "min_size": "1", "tick_size": "0.01"}}
OID = "6f1c2b9e-0a4d-5e7f-8a9b-0c1d2e3f4a5b"
CL = OID.replace("-", "")
NOW_MS = 1_800_000_000_000


def ok(*rows):
    return {"code": "0", "msg": "", "data": list(rows)}


class FakeOkx:
    """Answers by (METHOD, path) from a queue per route (the last answer repeats). Records every request: method, path, query, headers, body."""

    def __init__(self, routes):
        self.routes = {k: list(v) for k, v in routes.items()}
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        parsed = urlparse(url)
        self.calls.append({"method": method, "path": parsed.path, "query": {k: v[0] for k, v in parse_qs(parsed.query).items()}, "headers": dict(headers),
                           "body": json.loads(body) if body else None, "host": parsed.hostname, "url": url})
        queue = self.routes.get((method, parsed.path))
        if not queue:
            raise AssertionError(f"unscripted OKX call {method} {parsed.path}")
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, BaseException):
            raise answer
        status, payload = answer if isinstance(answer, tuple) else (200, answer)
        return status, json.dumps(payload)

    def paths(self, method=None):
        return [c["path"] for c in self.calls if method is None or c["method"] == method]


def transport(routes, **kw):
    fake = FakeOkx(routes)
    t = OkxV5SwapDemoTransport(symbols={INSTR: SYMBOL}, instruments=RULES, http=fake, clock_ms=lambda: NOW_MS, sleep=lambda s: None, settle_queries=3, **kw)
    return t, fake


def order_row(state, acc="0", avg="", ord_id="o-1", cl=CL, fee="0"):
    return {"instId": SYMBOL, "ordId": ord_id, "clOrdId": cl, "state": state, "accFillSz": acc, "avgPx": avg, "fee": fee, "feeCcy": "USDT", "uTime": str(NOW_MS + 5), "cTime": str(NOW_MS)}


def submit_request(qty="1", price="150.25", side="BUY", tif="IOC", reduce_only=False, order_type="LIMIT", post_only=False):
    return {"action": "SUBMIT", "instrument_id": INSTR, "order_id": OID, "side": side, "quantity": qty, "price": price, "order_type": order_type, "time_in_force": tif,
            "reduce_only": reduce_only, "post_only": post_only}


PLACE_OK = ok({"ordId": "o-1", "clOrdId": CL, "sCode": "0", "sMsg": ""})


class Safety(unittest.TestCase):
    # 1
    def test_the_signature_is_base64_hmac_sha256_of_timestamp_method_path_and_body(self):
        t, fake = transport({("POST", "/api/v5/trade/order"): [PLACE_OK], ("GET", "/api/v5/trade/order"): [ok(order_row("filled", "100", "150.2"))]})
        t(submit_request(), SECRET_MV)
        place = fake.calls[0]
        self.assertEqual(place["headers"]["OK-ACCESS-TIMESTAMP"], "2027-01-15T08:00:00.000Z")          # ISO-8601 UTC with milliseconds
        body = json.dumps(place["body"], separators=(",", ":"))
        expected = base64.b64encode(hmac.new(SECRET.encode(), f"2027-01-15T08:00:00.000ZPOST/api/v5/trade/order{body}".encode(), hashlib.sha256).digest()).decode()
        self.assertEqual(place["headers"]["OK-ACCESS-SIGN"], expected)
        query = fake.calls[1]
        signed_path = f"/api/v5/trade/order?instId={SYMBOL}&clOrdId={CL}"
        self.assertEqual(query["headers"]["OK-ACCESS-SIGN"],
                         base64.b64encode(hmac.new(SECRET.encode(), f"2027-01-15T08:00:00.000ZGET{signed_path}".encode(), hashlib.sha256).digest()).decode())
        self.assertEqual((place["headers"]["OK-ACCESS-KEY"], place["headers"]["OK-ACCESS-PASSPHRASE"]), (KEY, PASS))

    # 2
    def test_every_request_carries_the_demo_header_and_one_without_it_cannot_be_sent(self):
        t, fake = transport({("POST", "/api/v5/trade/order"): [PLACE_OK], ("GET", "/api/v5/trade/order"): [ok(order_row("filled", "100", "150.2"))]})
        t(submit_request(), SECRET_MV)
        self.assertTrue(fake.calls and all(c["headers"].get(OKX_DEMO_HEADER[0]) == "1" for c in fake.calls))
        with self.assertRaisesRegex(ValueError, "without the demo header"):
            t._send("GET", "https://www.okx.com/api/v5/account/config", {"OK-ACCESS-KEY": "k"}, None)
        self.assertEqual(t.requests_sent, len(fake.calls))                                            # the refused one was never sent

    # 3
    def test_a_mainnet_only_or_unknown_host_is_refused_before_any_connection(self):
        for url in ("https://us.okx.com", "https://my.okx.com", "https://aws.okx.com", "http://www.okx.com", "https://api-testnet.bybit.com"):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, "refusing"):
                OkxV5SwapDemoTransport(base_url=url, symbols={INSTR: SYMBOL}, instruments=RULES, http=FakeOkx({}))
        self.assertNotIn("www.okx.com", TESTNET_HOSTS)                                                # the production-and-demo host never guards the other transports
        t, _ = transport({})
        with self.assertRaisesRegex(ValueError, "only the demo REST host"):
            t._send("GET", "https://ws.okx.com/x", {OKX_DEMO_HEADER[0]: "1"}, None)
        from crypto_stat_arb.private_stream import check_stream_url
        from crypto_stat_arb.live_feed import check_okx_public_url
        for url in ("wss://ws.okx.com:8443/ws/v5/private", "wss://wseea.okx.com/ws/v5/private", "wss://wsus.okx.com/ws/v5/private", "ws://wspap.okx.com:8443/ws/v5/private"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                check_stream_url(url)
        self.assertEqual(check_stream_url("wss://wspap.okx.com:8443/ws/v5/private"), "wss://wspap.okx.com:8443/ws/v5/private")
        with self.assertRaises(ValueError):
            check_okx_public_url("wss://ws.okx.com/ws/v5/public", demo=True)                           # demo trading never reads mainnet prices
        with self.assertRaises(ValueError):
            check_okx_public_url("wss://wspap.okx.com:8443/ws/v5/public")                              # and the K1 mainnet reader never reads demo
        check_okx_public_url("wss://wspap.okx.com:8443/ws/v5/public", demo=True)

    # 4
    def test_the_client_order_id_is_the_uuid_s_32_hex_digits_and_maps_back(self):
        self.assertEqual(okx_client_order_id(OID), CL)
        self.assertEqual(len(CL), 32)
        self.assertTrue(CL.isalnum())
        self.assertEqual(okx_order_id_of(CL), OID)
        self.assertEqual(okx_order_id_of("not-ours"), "not-ours")                                      # matches no OMS order: counted, never ingested
        with self.assertRaisesRegex(ValueError, "UUID"):
            okx_client_order_id("plain-text-id")


class Orders(unittest.TestCase):
    # 5
    def test_base_becomes_contracts_and_an_off_lot_under_minimum_or_off_tick_order_is_refused_before_sending(self):
        t, fake = transport({("POST", "/api/v5/trade/order"): [PLACE_OK], ("GET", "/api/v5/trade/order"): [ok(order_row("filled", "100", "150.2"))]})
        t(submit_request(qty="1"), SECRET_MV)
        self.assertEqual(fake.calls[0]["body"]["sz"], "100")                                           # 1 SOL / ctVal 0.01 = 100 contracts
        for qty, price, why in (("0.015", "150.25", "not a whole number of the lot"), ("0.001", "150.25", "not a whole number"), ("1", "150.255", "not on the tick")):
            with self.subTest(qty=qty, price=price):
                t2, fake2 = transport({})
                (event,) = t2(submit_request(qty=qty, price=price), SECRET_MV)
                self.assertEqual(event["event_type"], "REJECTED")
                self.assertIn(why, event["reason"])
                self.assertTrue(event["reason"].startswith("instrument_check:"))
                self.assertEqual(fake2.calls, [])
        rules = {INSTR: {**RULES[INSTR], "min_size": "5"}}
        t3 = OkxV5SwapDemoTransport(symbols={INSTR: SYMBOL}, instruments=rules, http=FakeOkx({}), clock_ms=lambda: NOW_MS)
        (event,) = t3(submit_request(qty="0.04"), SECRET_MV)
        self.assertIn("under the minimum 5", event["reason"])

    # 6
    def test_an_ioc_limit_filled_partly_filled_then_cancelled_and_unfilled(self):
        cases = (("filled", "100", ["ACKNOWLEDGED", "FILLED"], "1"), ("canceled", "40", ["ACKNOWLEDGED", "PARTIAL", "CANCELLED"], "0.4"), ("canceled", "0", ["ACKNOWLEDGED", "REJECTED"], "0"))
        for state, acc, kinds, base in cases:
            with self.subTest(state=state, acc=acc):
                t, fake = transport({("POST", "/api/v5/trade/order"): [PLACE_OK], ("GET", "/api/v5/trade/order"): [ok(order_row(state, acc, "150.2" if acc != "0" else ""))]})
                events = t(submit_request(), SECRET_MV)
                self.assertEqual([e["event_type"] for e in events], kinds)
                self.assertEqual(fake.calls[0]["body"]["ordType"], "ioc")
                self.assertEqual(fake.calls[0]["body"]["tdMode"], "cross")
                self.assertNotIn("posSide", fake.calls[0]["body"])                                    # net mode
                if acc != "0":
                    self.assertEqual(Decimal(events[-1]["cumulative_filled_quantity"]), Decimal(base))   # booked in BASE units, never contracts
                else:
                    self.assertTrue(events[-1]["reason"].startswith("ioc_expired_unfilled"))          # the engine row: retryable within the hedge budget

    def test_hedge_only_post_only_or_resting_orders_and_amends_are_refused_with_nothing_sent(self):
        t, fake = transport({})
        for req in (submit_request(post_only=True, tif="GTC"), submit_request(tif="GTC")):
            (event,) = t(req, SECRET_MV)
            self.assertIn("hedge-only", event["reason"])
        (event,) = t({"action": "REPLACE", "instrument_id": INSTR, "order_id": "x", "target_order_id": OID, "quantity": "1", "price": "150"}, SECRET_MV)
        self.assertIn("amend not supported", event["reason"])
        self.assertEqual(fake.calls, [])

    # 7
    def test_reduce_only_and_market_orders(self):
        t, fake = transport({("POST", "/api/v5/trade/order"): [PLACE_OK], ("GET", "/api/v5/trade/order"): [ok(order_row("filled", "100", "150.2"))]})
        t(submit_request(reduce_only=True, side="SELL"), SECRET_MV)
        self.assertEqual((fake.calls[0]["body"]["reduceOnly"], fake.calls[0]["body"]["side"]), (True, "sell"))
        t2, fake2 = transport({("POST", "/api/v5/trade/order"): [PLACE_OK], ("GET", "/api/v5/trade/order"): [ok(order_row("filled", "100", "150.2"))]})
        t2(submit_request(order_type="MARKET", tif="IOC"), SECRET_MV)
        self.assertEqual(fake2.calls[0]["body"]["ordType"], "market")
        self.assertNotIn("px", fake2.calls[0]["body"])

    # 8
    def test_cancel_and_query_found_not_found_and_ambiguous(self):
        t, fake = transport({("POST", "/api/v5/trade/cancel-order"): [ok({"ordId": "o-1", "clOrdId": CL, "sCode": "0", "sMsg": ""})],
                             ("GET", "/api/v5/trade/order"): [ok(order_row("canceled", "30", "150.1"))]})
        events = t({"action": "CANCEL", "instrument_id": INSTR, "order_id": OID, "target_order_id": OID}, SECRET_MV)
        self.assertEqual([e["event_type"] for e in events], ["CANCELLED"])
        self.assertEqual(Decimal(events[0]["cumulative_filled_quantity"]), Decimal("0.3"))
        self.assertEqual(fake.calls[0]["body"], {"instId": SYMBOL, "clOrdId": CL})
        t, _ = transport({("POST", "/api/v5/trade/cancel-order"): [{"code": "1", "msg": "", "data": [{"sCode": "51999", "sMsg": "x"}]}],
                          ("GET", "/api/v5/trade/order"): [ok(order_row("live"))]})
        with self.assertRaisesRegex(ConnectionError, "still live"):                                     # a refused cancel of a live order: cancel again, never assumed cancelled
            t({"action": "CANCEL", "instrument_id": INSTR, "order_id": OID, "target_order_id": OID}, SECRET_MV)
        t, _ = transport({("GET", "/api/v5/trade/order"): [ok(order_row("partially_filled", "20", "150.2"))]})
        (event,) = t({"action": "QUERY", "instrument_id": INSTR, "order_id": OID}, SECRET_MV)
        self.assertEqual((event["event_type"], Decimal(event["cumulative_filled_quantity"])), ("PARTIAL", Decimal("0.2")))
        for answer in ({"code": "51603", "msg": "Order does not exist", "data": []}, ok()):
            t, _ = transport({("GET", "/api/v5/trade/order"): [answer]})
            with self.subTest(answer=answer["code"]), self.assertRaisesRegex(ConnectionError, "not visible"):
                t({"action": "QUERY", "instrument_id": INSTR, "order_id": OID}, SECRET_MV)
        for answer in ((503, {"code": "1"}), {"code": "50004", "msg": "timeout", "data": []}, ConnectionError("reset")):
            t, _ = transport({("POST", "/api/v5/trade/order"): [answer]})
            with self.subTest(answer=str(answer)[:30]), self.assertRaises(ConnectionError):          # no answer: the OMS queries, never resends
                t(submit_request(), SECRET_MV)

    # 9
    def test_reject_codes_go_through_the_one_classifier_with_the_oms_market(self):
        from crypto_stat_arb.oms import OMS
        self.assertEqual(OMS._market_for("OKX"), OKX)
        for s_code, label, retry in (("50011", "rate_limit", True), ("51000", "parameter_reject", False), ("50102", "timestamp_reject", False), ("51008", "unclassified", False)):
            t, _ = transport({("POST", "/api/v5/trade/order"): [(429 if s_code == "50011" else 200, {"code": "1", "msg": "", "data": [{"sCode": s_code, "sMsg": "venue text"}]})]})
            (event,) = t(submit_request(), SECRET_MV)
            self.assertEqual(event["event_type"], "REJECTED")
            self.assertTrue(event["reason"].startswith(f"okx {s_code}:"))
            verdict = classify_reject(OMS._market_for("OKX"), event["reason"])
            self.assertEqual((verdict.label, verdict.retry_permitted), (label, retry), s_code)
        self.assertFalse(classify_reject(None, "okx 50011: x").classified)                              # without the market, OKX codes are not guessed (the old two-market default)


class Accounts(unittest.TestCase):
    # 13
    def test_restart_reconciliation_snapshot_in_base_units_keyed_by_the_core_id(self):
        fills = [{"instId": SYMBOL, "tradeId": "t-1", "billId": "b-1", "ordId": "o-1", "clOrdId": CL, "fillSz": "30", "fillPx": "150.1", "fee": "-0.0009", "ts": str(NOW_MS - 1000)},
                 {"instId": SYMBOL, "tradeId": "t-2", "billId": "b-2", "ordId": "o-9", "clOrdId": "", "fillSz": "10", "fillPx": "150.0", "fee": "-0.0003", "ts": str(NOW_MS - 900)}]
        t, fake = transport({("GET", "/api/v5/trade/orders-pending"): [ok()],
                             ("GET", "/api/v5/trade/orders-history"): [ok(order_row("filled", "30", "150.1", fee="-0.0009"), order_row("filled", "10", "150.0", ord_id="o-9", cl=""))],
                             ("GET", "/api/v5/trade/fills"): [ok(*fills)],
                             ("GET", "/api/v5/account/positions"): [ok({"instId": SYMBOL, "pos": "-40", "posSide": "net"})]})
        snap = t({"action": "ACCOUNT_SNAPSHOT", "instrument_id": INSTR, "since_ns": (NOW_MS - 3_600_000) * 1_000_000}, SECRET_MV)[0]
        orders = {o["order_id"]: o for o in snap["orders"]}
        self.assertEqual(set(orders), {OID, "venue-order:o-9"})
        self.assertEqual((orders[OID]["filled_quantity"], orders[OID]["fee"], orders[OID]["state"]), ("0.3", "0.0009", "FILLED"))
        self.assertEqual([(e["order_id"], e["quantity"]) for e in snap["executions"]], [(OID, "0.3"), ("venue-order:o-9", "0.1")])
        self.assertEqual(snap["positions"], {INSTR: "-0.4"})
        self.assertTrue(all(c["method"] == "GET" for c in fake.calls))                                  # read-only
        with self.assertRaisesRegex(ValueError, "older than the venue keeps"):
            t({"action": "ACCOUNT_SNAPSHOT", "instrument_id": INSTR, "since_ns": (NOW_MS - 4 * 86_400_000) * 1_000_000}, SECRET_MV)
        t, _ = transport({("GET", "/api/v5/trade/orders-pending"): [ok()], ("GET", "/api/v5/trade/orders-history"): [ok()], ("GET", "/api/v5/trade/fills"): [ok()],
                          ("GET", "/api/v5/account/positions"): [ok({"instId": SYMBOL, "pos": "5", "posSide": "long"})]})
        with self.assertRaisesRegex(ValueError, "long/short mode"):
            t({"action": "ACCOUNT_SNAPSHOT", "instrument_id": INSTR, "since_ns": (NOW_MS - 1000) * 1_000_000}, SECRET_MV)

    # 14
    def test_verify_account_refuses_long_short_mode_a_simple_account_and_the_wrong_margin_mode(self):
        good = ok({"posMode": "net_mode", "acctLv": "2"})
        t, fake = transport({("GET", "/api/v5/account/config"): [good], ("GET", "/api/v5/account/leverage-info"): [ok({"instId": SYMBOL, "lever": "5", "mgnMode": "cross"})]})
        (event,) = t({"action": "VERIFY_ACCOUNT", "instrument_id": INSTR, "expected_margin_mode": "cross", "expected_leverage": 5}, SECRET_MV)
        self.assertEqual((event["position_mode"], event["margin_mode"], event["leverage"]), ("ONE_WAY", "CROSS", 5))
        self.assertTrue(all(c["method"] == "GET" for c in fake.calls))
        for config, req, why in ((ok({"posMode": "long_short_mode", "acctLv": "2"}), {}, "net mode only"), (ok({"posMode": "net_mode", "acctLv": "1"}), {}, "simple"),
                                 (good, {"expected_margin_mode": "isolated"}, "tdMode cross")):
            t, _ = transport({("GET", "/api/v5/account/config"): [config]})
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                t({"action": "VERIFY_ACCOUNT", "instrument_id": INSTR, **req}, SECRET_MV)
        t, _ = transport({("GET", "/api/v5/account/config"): [good], ("GET", "/api/v5/account/leverage-info"): [ok({"instId": SYMBOL, "lever": "10"})]})
        with self.assertRaisesRegex(ValueError, "leverage .* is 10"):
            t({"action": "VERIFY_ACCOUNT", "instrument_id": INSTR, "expected_leverage": 5}, SECRET_MV)

    # 15
    def test_the_fee_rate_comes_from_the_trade_fee_endpoint_as_a_positive_cost(self):
        t, fake = transport({("GET", "/api/v5/account/trade-fee"): [ok({"instType": "SWAP", "makerU": "-0.0002", "takerU": "-0.0005", "maker": "", "taker": ""})]})
        (rate,) = t({"action": "ACCOUNT_FEE_RATE", "instrument_id": INSTR}, SECRET_MV)
        self.assertEqual((rate["maker_rate"], rate["taker_rate"]), ("0.0002", "0.0005"))
        self.assertEqual(fake.calls[0]["query"], {"instType": "SWAP", "instFamily": "SOL-USDT"})
        t, _ = transport({("GET", "/api/v5/account/trade-fee"): [ok({"makerU": "-2", "takerU": "-0.0005"})]})
        with self.assertRaisesRegex(ConnectionError, "not a fraction"):
            t({"action": "ACCOUNT_FEE_RATE", "instrument_id": INSTR}, SECRET_MV)

    # 16
    def test_three_environment_names_a_missing_one_names_only_names_and_the_secret_splits_on_two_colons(self):
        self.assertEqual(TESTNET_KEY_ENV["OKX"], ("OKX_DEMO_API_KEY", "OKX_DEMO_API_SECRET", "OKX_DEMO_PASSPHRASE"))
        env = {"OKX_DEMO_API_KEY": KEY, "OKX_DEMO_API_SECRET": SECRET}
        manager = EnvironmentTestnetSecretManager(environ=env)
        self.assertEqual(manager.missing(["OKX"]), ["OKX_DEMO_PASSPHRASE"])
        with self.assertRaises(RuntimeError) as caught:
            manager.read("OKX", 1)
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertNotIn(KEY, str(caught.exception))
        env["OKX_DEMO_PASSPHRASE"] = PASS
        raw = manager.read("OKX", 1)
        self.assertEqual(split_secret_okx(memoryview(bytes(raw))), (KEY, SECRET.encode(), PASS))     # the passphrase keeps its colon
        with self.assertRaisesRegex(ValueError, "api_key:api_secret:passphrase"):
            split_secret_okx(memoryview(b"key:secret"))
        bybit = EnvironmentTestnetSecretManager(environ={"BYBIT_TESTNET_KEY": "k", "BYBIT_TESTNET_SECRET": "s"}).read("BYBIT", 1)
        self.assertEqual(split_secret(memoryview(bytes(bybit))), ("k", b"s"))                           # two-part venues unchanged
        self.assertIs(TRANSPORTS[("OKX", "linear")], OkxV5SwapDemoTransport)
        with self.assertRaisesRegex(ValueError, "instrument rules"):
            OkxV5SwapDemoTransport(symbols={INSTR: SYMBOL}, instruments={}, http=FakeOkx({}))         # never guessed

    def test_the_testnet_command_refuses_okx_as_a_strategy_venue(self):
        from types import SimpleNamespace
        from crypto_stat_arb.testnet import environment_testnet_adapters
        with self.assertRaisesRegex(ValueError, "hedge-only demo venue"):
            environment_testnet_adapters(SimpleNamespace(venues=("BYBIT", "OKX")), "/nonexistent", environ={})


# ---- the private stream: parse, the router on a real OMS, and the async client ------------------------------------------------------------------
from test_fill_triggered import S, Venue, maker_update                       # noqa: E402
from test_oms import opportunity, risk                                          # noqa: E402

from crypto_stat_arb.execution import DispatchPolicy, ExecutionEventType, StrategyDirectedRouter     # noqa: E402
from crypto_stat_arb.hedge_lifecycle import HedgePolicy                          # noqa: E402
from crypto_stat_arb.ledger import Ledger                                       # noqa: E402
from crypto_stat_arb.models import OrderState                                   # noqa: E402
from crypto_stat_arb.oms import OMS as CoreOMS                                  # noqa: E402
from crypto_stat_arb.private_stream import OkxPrivateStream, PrivateStreamRouter, parse_okx    # noqa: E402

SPOT = "BTC-USDT-SPOT"
OKX_INST = "BTC-USDT-SWAP"
CT = {OKX_INST: Decimal("0.001")}             # test ctVal: 1 contract = 0.001 BTC


def three_venue_master():
    from crypto_stat_arb.instruments import InstrumentMaster
    from crypto_stat_arb.models import Instrument
    return InstrumentMaster([Instrument(instrument_id=SPOT, venue=v, symbol="BTCUSDT", base="BTC", quote="USDT", tick_size=Decimal("0.10"), quantity_step=Decimal("0.001"),
                                        min_quantity=Decimal("0.001"), min_notional=Decimal("5"), taker_fee_bps=Decimal("4")) for v in ("BINANCE", "BYBIT", "OKX")])


def okx_msg(cl, state, acc, ts_ms, fill_sz="0", exec_type="T", inst=OKX_INST):
    return {"arg": {"channel": "orders", "instType": "SWAP", "instId": inst},
            "data": [{"instId": inst, "ordId": "okx-1", "clOrdId": cl, "state": state, "ordType": "ioc", "accFillSz": acc, "fillSz": fill_sz, "fillPx": "60000.1", "avgPx": "60000.1",
                      "execType": exec_type, "fee": "-0.01", "uTime": str(ts_ms)}]}


class OkxStream(unittest.TestCase):
    """A split hedge (D4) with OKX as one hedge venue: BYBIT rests the maker (sells 0.01), BINANCE (0.004 at the touch) and OKX share the hedge. OKX acknowledges its IOC piece and the fill
    arrives on the OKX stream in CONTRACTS."""

    def build(self):
        from test_fill_triggered import split_book
        self.ledger = Ledger()
        self.bybit, self.b, self.okx = Venue("BYBIT", ("ack",), price="60060"), Venue("BINANCE", (), price="60000"), Venue("OKX", ("ack",), price="60000.1")
        master = three_venue_master()
        policy = HedgePolicy(retry_limit=0, touch_slack_bps=5.0, split_venues=(("BINANCE", SPOT), ("OKX", SPOT)))
        self.oms = CoreOMS(master, risk(), self.ledger, router=StrategyDirectedRouter(master, adapters={"BYBIT": self.bybit, "BINANCE": self.b, "OKX": self.okx}),
                           dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=policy)
        books = {("BINANCE", SPOT): split_book("BINANCE", "59999.90", "60000.00", "0.004"), ("BYBIT", SPOT): split_book("BYBIT", "60060.00", "60060.10"),
                 ("OKX", SPOT): split_book("OKX", "59999.90", "60000.10")}
        self.plan = self.oms.execute(opportunity("0.01"), books, maker_venue="BYBIT")
        maker = self.plan.children[0]
        self.oms.ingest_order_update(maker_update(self.plan, maker, 1, ExecutionEventType.FILLED, "0.01", 1 * S))
        (self.piece,) = [o for o in self.plan.children if o.order_role == "HEDGE" and o.venue == "OKX"]
        self.router = PrivateStreamRouter(self.oms, ("BYBIT", "BINANCE", "OKX"), okx_contract_values=CT)
        return self

    # 10
    def test_orders_messages_in_contracts_are_booked_once_in_base(self):
        self.build()
        self.assertEqual(self.piece.quantity, Decimal("0.006"))
        cl = okx_client_order_id(self.piece.order_id)
        self.assertEqual(self.router.deliver("OKX", okx_msg(cl, "partially_filled", "3", 2000, "3"), 2000 * 1_000_000), 1)
        self.assertEqual(self.piece.filled_quantity, Decimal("0.003"))
        self.assertEqual(self.router.deliver("OKX", okx_msg(cl, "filled", "6", 2001, "3"), 2001 * 1_000_000), 1)
        self.router.deliver("OKX", okx_msg(cl, "filled", "6", 2001, "3"), 2002 * 1_000_000)                  # an exact repeat
        self.assertEqual((self.piece.filled_quantity, self.piece.state), (Decimal("0.006"), OrderState.FILLED))
        fills = [e for e in self.ledger.events if e["event_type"] == "FILL" and e.get("order_id") == self.piece.order_id]
        self.assertEqual(sum(Decimal(str(e["fill_quantity"])) for e in fills), Decimal("0.006"))             # never 6 (contracts), never twice

    def test_parse_reads_control_events_and_ignores_an_instrument_without_a_contract_value(self):
        self.assertEqual(parse_okx({"event": "login", "code": "0", "msg": ""}, CT), [("control", "login", True, "")])
        self.assertEqual(parse_okx({"event": "error", "code": "60009", "msg": "Login failed."}, CT)[0][:3], ("control", "error", False))
        self.assertEqual(parse_okx(okx_msg(CL, "filled", "6", 1, inst="ETH-USDT-SWAP"), CT), [("ignored", "okx_instrument_without_contract_value")])
        ((kind, msg),) = parse_okx(okx_msg(CL, "filled", "6", 1, "6", "M"), CT)
        self.assertEqual((kind, msg.client_id, msg.cum_qty, msg.liquidity, msg.fee), ("order", OID, Decimal("0.006"), "MAKER", Decimal("0")))   # fee NOT used (unverified)

    # 11
    def test_a_drop_then_gap_with_the_live_orders_queried_then_up(self):
        self.build()
        self.router.on_up("OKX", 1500 * 1_000_000)
        self.router.on_down("OKX", 1600 * 1_000_000, "closed")
        self.assertTrue(self.router.blocks_new_risk("OKX"))
        self.router.on_up("OKX", 1700 * 1_000_000)
        self.assertEqual(self.router.state["OKX"], "GAP")
        self.assertIn(self.piece.order_id, self.router.gap_owed["OKX"])                                     # the live OKX piece is owed a query
        self.oms._report_deadlines.pop(self.piece.order_id, None)                                             # its query answered
        self.router.step(1800 * 1_000_000)
        self.assertEqual(self.router.state["OKX"], "UP")
        self.assertFalse(self.router.blocks_new_risk("OKX"))

    # 12
    def test_a_foreign_client_id_is_counted_never_ingested(self):
        self.build()
        before = len(self.ledger.events)
        self.assertEqual(self.router.deliver("OKX", okx_msg("f" * 32, "filled", "6", 2000, "6"), 2000 * 1_000_000), 0)
        self.assertEqual(self.router.counters.get("unknown_order"), 1)
        self.assertEqual(self.piece.filled_quantity, Decimal("0"))
        self.assertFalse(self.oms.risk.kill_switch_active if hasattr(self.oms.risk, "kill_switch_active") else False)
        self.assertGreaterEqual(len(self.ledger.events), before)


class FakeTextWS:
    def __init__(self, script):
        self.script, self.sent = list(script), []

    async def send(self, message):
        self.sent.append(message)

    async def recv(self):
        if not self.script:
            await asyncio.sleep(3600)
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item if isinstance(item, str) else json.dumps(item)


class OkxClient(unittest.TestCase):
    def run_client(self, client, downs=1):
        from test_private_stream import Sink

        async def go():
            stop = asyncio.Event()
            sink = Sink(stop, downs)
            await asyncio.wait_for(client.run(stop, sink), 5)
            return sink
        return asyncio.run(go())

    def test_login_ok_and_refused_subscribe_orders_never_showing_the_secret(self):
        from test_private_stream import connector_for
        first = FakeTextWS([{"event": "login", "code": "0", "msg": ""}, {"event": "subscribe", "arg": {"channel": "orders"}}, okx_msg(CL, "filled", "6", 5, "6"), ConnectionError("closed")])
        second = FakeTextWS([{"event": "error", "code": "60009", "msg": "Login failed."}])
        urls = []
        client = OkxPrivateStream(credentials=lambda: f"{KEY}:{SECRET}:{PASS}".encode(), connector=connector_for([first, second], urls), clock_ns=lambda: 1_700_000_000_123_456_789)
        client.BACKOFF_S = (0.01,)
        sink = self.run_client(client, downs=2)
        self.assertEqual([c[0] for c in sink.calls], ["up", "msg", "down", "down"])
        self.assertIn("PermissionError: login refused: 60009", sink.calls[3][2])
        login = json.loads(first.sent[0])
        expected = base64.b64encode(hmac.new(SECRET.encode(), b"1700000000GET/users/self/verify", hashlib.sha256).digest()).decode()
        self.assertEqual(login, {"op": "login", "args": [{"apiKey": KEY, "passphrase": PASS, "timestamp": "1700000000", "sign": expected}]})
        self.assertEqual(json.loads(first.sent[1]), {"op": "subscribe", "args": [{"channel": "orders", "instType": "SWAP", "instId": "SOL-USDT-SWAP"}]})
        self.assertNotIn(SECRET, json.dumps(first.sent) + json.dumps(sink.calls))
        self.assertEqual(urls, ["wss://wspap.okx.com:8443/ws/v5/private"] * 2)

    def test_a_missing_pong_is_a_disconnect_and_ping_is_text(self):
        from test_private_stream import connector_for
        ws = FakeTextWS([{"event": "login", "code": "0"}, {"event": "subscribe"}])
        client = OkxPrivateStream(credentials=lambda: b"k:s:p", connector=connector_for([ws], []))
        client.PING_S, client.PONG_TIMEOUT_S = 0.01, 0.05
        sink = self.run_client(client)
        self.assertIn("pong missing", sink.calls[-1][2])
        self.assertIn("ping", ws.sent)


# ---- 17: the hedge-venue session ----------------------------------------------------------------------------------------------------------------
class HedgeVenues(unittest.TestCase):
    def test_the_config_validates_hedge_venues_the_split_check_accepts_them_and_the_session_refuses_to_start(self):
        from types import SimpleNamespace
        from crypto_stat_arb.config import _hedge_venues
        from crypto_stat_arb.session import HEDGE_VENUES_NOT_WIRED, TradingSession
        raw = {"strategy": {"venues": ["BYBIT", "BINANCE"], "instrument_id": "SOL-USDT-PERP", "hedge_venues": ["OKX"]},
               "instruments": [{"venue": v, "instrument_id": "SOL-USDT-PERP"} for v in ("BYBIT", "BINANCE", "OKX")],
               "risk": {"initial_capital_by_venue": {"BYBIT": "1000", "BINANCE": "1000", "OKX": "1000"}}}
        self.assertEqual(_hedge_venues(raw), ("OKX",))
        self.assertEqual(_hedge_venues({**raw, "strategy": {**raw["strategy"], "hedge_venues": []}}), ())
        for change, why in (({"hedge_venues": ["OKX", "OKX"]}, "twice"), ({"hedge_venues": ["BYBIT"]}, "repeats a strategy venue")):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                _hedge_venues({**raw, "strategy": {**raw["strategy"], **change}})
        with self.assertRaisesRegex(ValueError, "no instrument row"):
            _hedge_venues({**raw, "instruments": raw["instruments"][:2]})
        with self.assertRaisesRegex(ValueError, "holds no capital"):
            _hedge_venues({**raw, "risk": {"initial_capital_by_venue": {"BYBIT": "1", "BINANCE": "1"}}})
        # the split check (D4) accepts a split venue that is a hedge venue, and refuses it without the listing
        from crypto_stat_arb.execution import DispatchPolicy

        class Instr:
            def get(self, v, i):
                return (v, i)
        oms = SimpleNamespace(hedge_policy=SimpleNamespace(split_venues=(("BINANCE", "SOL-USDT-PERP"), ("OKX", "SOL-USDT-PERP"))), dispatch_policy=DispatchPolicy.FILL_TRIGGERED)
        stand_in = SimpleNamespace(oms=oms, maker_venues=("BYBIT",))
        cfg = SimpleNamespace(venues=("BYBIT", "BINANCE"), hedge_venues=("OKX",), instrument_id="SOL-USDT-PERP", instruments=Instr(), margin=None,
                              initial_capital_by_venue={"BYBIT": 1, "BINANCE": 1, "OKX": 1})
        TradingSession._check_split_venues(stand_in, cfg)                                                    # accepted with OKX listed
        with self.assertRaisesRegex(ValueError, "names OKX, which is not a venue of this session"):
            TradingSession._check_split_venues(stand_in, SimpleNamespace(**{**cfg.__dict__, "hedge_venues": ()}))
        # and a session that lists a hedge venue is refused at start, before anything is built (decision 7 and the per-venue wiring are open)
        with self.assertRaisesRegex(ValueError, "strategy.hedge_venues refused at start"):
            TradingSession(SimpleNamespace(hedge_venues=("OKX",), venues=("BYBIT", "BINANCE")))
        self.assertIn("decision 7", HEDGE_VENUES_NOT_WIRED)


if __name__ == "__main__":
    unittest.main()
