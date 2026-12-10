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
        self.assertTrue(all(c["headers"].get("User-Agent") == "cmft-okx-demo/1" for c in fake.calls))        # 29 Nov: OKX's Cloudflare refuses Python's default User-Agent (403, error 1010)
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

    def test_k3b_post_only_and_gtc_limit_orders_rest_and_a_post_only_market_or_unknown_tif_is_refused_unsent(self):
        """K3B (owner 28 Nov): OKX is a full venue. Until 28 Nov this test pinned the hedge-only refusal of post-only, resting orders and amends; the owner reversed decision 3."""
        for post_only, tif, ord_type in ((True, "GTC", "post_only"), (False, "GTC", "limit")):
            with self.subTest(ord_type=ord_type):
                t, fake = transport({("POST", "/api/v5/trade/order"): [PLACE_OK], ("GET", "/api/v5/trade/order"): [ok(order_row("live"))]})
                events = t(submit_request(post_only=post_only, tif=tif), SECRET_MV)
                self.assertEqual([e["event_type"] for e in events], ["ACKNOWLEDGED"])                      # settled at once on the venue's "live" (one ACK, as Bybit): no settle query wasted
                self.assertEqual(fake.paths("GET"), ["/api/v5/trade/order"])
                self.assertEqual((fake.calls[0]["body"]["ordType"], fake.calls[0]["body"]["sz"], fake.calls[0]["body"]["px"]), (ord_type, "100", "150.25"))
        for req, why in ((submit_request(order_type="MARKET", post_only=True), "cannot be post-only"), (submit_request(tif="GTD"), "time in force GTD")):
            t, fake = transport({})
            (event,) = t(req, SECRET_MV)
            self.assertIn(why, event["reason"])
            self.assertEqual(fake.calls, [])

    def test_k3b_a_post_only_the_venue_cancels_at_the_submit_quotes_cancel_source_and_stays_unclassified(self):
        row = {**order_row("canceled"), "cancelSource": "31", "cancelSourceReason": "venue text"}
        t, _ = transport({("POST", "/api/v5/trade/order"): [PLACE_OK], ("GET", "/api/v5/trade/order"): [ok(row)]})
        events = t(submit_request(post_only=True, tif="GTC"), SECRET_MV)
        self.assertEqual([e["event_type"] for e in events], ["ACKNOWLEDGED", "REJECTED"])
        self.assertIn("cancelSource=31", events[-1]["reason"])
        self.assertIn("cancelSourceReason=venue text", events[-1]["reason"])
        self.assertFalse(classify_reject(OKX, events[-1]["reason"]).classified)                             # not called postonly_reject until a demo order shows the value
        t, _ = transport({("POST", "/api/v5/trade/order"): [PLACE_OK], ("GET", "/api/v5/trade/order"): [ok(order_row("canceled"))]})
        self.assertIn("cancelSource=UNKNOWN", t(submit_request(post_only=True, tif="GTC"), SECRET_MV)[-1]["reason"])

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

    def test_proof_5b_the_two_codes_okx_demo_returned_are_classified_and_not_retried(self):
        """Proof 5b (4 Dec, OKX demo): a hedge IOC outside the price limit came back 51006 and a reduce-only with no position 51169, both unclassified. Now observed rows, neither retryable
        (the same request would be refused again): the hedge still goes to the unwind path, as before."""
        from crypto_stat_arb.oms import OMS
        from crypto_stat_arb.venue_semantics_perp import map_rest_reject
        for s_code, label in (("51006", "price_band_reject"), ("51169", "reduce_only_reject")):
            t, _ = transport({("POST", "/api/v5/trade/order"): [(200, {"code": "1", "msg": "", "data": [{"sCode": s_code, "sMsg": "venue text"}]})]})
            (event,) = t(submit_request(), SECRET_MV)
            verdict = classify_reject(OMS._market_for("OKX"), event["reason"])
            self.assertEqual((verdict.label, verdict.retry_permitted, verdict.basis, verdict.classified), (label, False, "observed", True), s_code)
            self.assertEqual(map_rest_reject(OKX, s_code).label, label)
            self.assertFalse(classify_reject(None, f"okx {s_code}: x").classified)                     # the two-market default is unchanged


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

    def test_queue_item6_the_risk_tiers_come_from_position_tiers_in_base_and_mark_notional(self):
        """Coordinator queue item 6 (owner 3 Dec; the risk-tier reader the phase 2 plan check left open): GET /api/v5/public/position-tiers (instType SWAP, the transport's tdMode, instFamily)
        gives maxSz in CONTRACTS. Each row keeps max_contracts and max_base (maxSz x ctVal) and gives max_notional = max_base x the mark read at start-up (GET /api/v5/public/mark-price),
        labelled MARK_AT_READ: contracts against notional stays an OPEN owner choice. mmr / imr as given; sorted by size; a missing field, no tier or no mark raises. Fakes only."""
        tiers = ok({"tier": "2", "minSz": "5001", "maxSz": "10000", "mmr": "0.015", "imr": "0.02", "maxLever": "50", "instFamily": "SOL-USDT"},
                   {"tier": "1", "minSz": "0", "maxSz": "5000", "mmr": "0.01", "imr": "0.0133", "maxLever": "75", "instFamily": "SOL-USDT"})
        t, fake = transport({("GET", "/api/v5/public/position-tiers"): [tiers], ("GET", "/api/v5/public/mark-price"): [ok({"instId": SYMBOL, "markPx": "150.5"})]})
        (ev,) = t({"action": "ACCOUNT_RISK_TIERS", "instrument_id": INSTR}, SECRET_MV)
        self.assertEqual([(r["max_contracts"], r["max_base"], r["max_notional"], r["maintenance_rate"], r["initial_rate"]) for r in ev["tiers"]],
                         [("5000", "50", "7525", "0.01", "0.0133"), ("10000", "100", "15050", "0.015", "0.02")])
        self.assertEqual((ev["notional_basis"], ev["mark_price"]), ("MARK_AT_READ", "150.5"))
        self.assertIn("OPEN", ev["label"])
        q = next(c["query"] for c in fake.calls if c["path"] == "/api/v5/public/position-tiers")
        self.assertEqual(q, {"instType": "SWAP", "tdMode": t.td_mode, "instFamily": "SOL-USDT"})
        from crypto_stat_arb.margin import read_account_tiers
        reader = type("R", (), {"account_risk_tiers": lambda self, i: ev["tiers"]})()
        sched = read_account_tiers({"OKX": reader}, ("OKX",), INSTR)["OKX"]                              # the margin engine's own reader takes the rows
        self.assertEqual(sched.source, "ACCOUNT_READ:OKX")
        for bad in ({("GET", "/api/v5/public/position-tiers"): [ok()], ("GET", "/api/v5/public/mark-price"): [ok({"instId": SYMBOL, "markPx": "150.5"})]},
                    {("GET", "/api/v5/public/position-tiers"): [tiers], ("GET", "/api/v5/public/mark-price"): [ok()]},
                    {("GET", "/api/v5/public/position-tiers"): [ok({"tier": "1", "maxSz": "5000", "imr": "0.01"})], ("GET", "/api/v5/public/mark-price"): [ok({"instId": SYMBOL, "markPx": "150.5"})]}):
            t, _ = transport(bad)
            with self.assertRaises(ConnectionError):
                t({"action": "ACCOUNT_RISK_TIERS", "instrument_id": INSTR}, SECRET_MV)

    def test_decision2_account_rules_from_the_account_tier_read(self):
        """Owner 3 Dec ("yes, use your recommendations for all decisions"; coordinator decision 2): with account_tiers_in_rules (OFF) the OKX account rules come from the ACCOUNT READ:
        the tier covering the current position (pos x ctVal x the mark read at start, MARK_AT_READ; base limit kept), its mmr, risk id OKX_TIER_<n>. A failed read raises (the
        start is refused, never guessed). Off: the tier fields stay UNKNOWN, as before."""
        tiers = ok({"tier": "1", "maxSz": "5000", "mmr": "0.01", "imr": "0.0133"}, {"tier": "2", "maxSz": "10000", "mmr": "0.015", "imr": "0.02"})
        routes = {("GET", "/api/v5/account/config"): [ok({"posMode": "net_mode", "acctLv": "2"})], ("GET", "/api/v5/account/leverage-info"): [ok({"instId": SYMBOL, "lever": "10"})],
                  ("GET", "/api/v5/public/position-tiers"): [tiers], ("GET", "/api/v5/public/mark-price"): [ok({"instId": SYMBOL, "markPx": "150.5"})],
                  ("GET", "/api/v5/account/positions"): [ok({"instId": SYMBOL, "pos": "6000", "posSide": "net"})]}
        t, _ = transport(routes)
        (off,) = t({"action": "ACCOUNT_RULES", "instrument_id": INSTR}, SECRET_MV)
        self.assertEqual((off["rules"]["max_notional"], off["rules"]["risk_id"]), ("UNKNOWN", "UNKNOWN"))
        t, _ = transport(routes, account_tiers_in_rules=True)
        (on,) = t({"action": "ACCOUNT_RULES", "instrument_id": INSTR}, SECRET_MV)
        r = on["rules"]
        self.assertEqual((r["risk_id"], r["max_notional"], r["max_base"], r["maintenance_rate"], r["mark_price"], r["notional_basis"]),
                         ("OKX_TIER_2", "15050", "100", "0.015", "150.5", "MARK_AT_READ"))              # 60 SOL x 150.5 = 9030 USDT is above tier 1 (7525)
        self.assertNotIn("max_notional", r["unknown"]); self.assertEqual(r["leverage"], "10")
        t, _ = transport({**routes, ("GET", "/api/v5/public/position-tiers"): [ok()]}, account_tiers_in_rules=True)
        with self.assertRaises(ConnectionError):
            t({"action": "ACCOUNT_RULES", "instrument_id": INSTR}, SECRET_MV)
        from crypto_stat_arb.testnet import testnet_adapter_options
        fake = FakeOkx({("GET", "/api/v5/public/instruments"): [ok({"instId": SYMBOL, "ctVal": "0.01", "lotSz": "1", "minSz": "1", "tickSz": "0.01", "state": "live"})]})
        http = lambda m, u, h, b, t_: (200, json.dumps(fake.routes[("GET", "/api/v5/public/instruments")][0]))
        self.assertNotIn("okx_account_tiers", testnet_adapter_options(("BYBIT", "OKX"), {"OKX": {INSTR: SYMBOL}}, None, http=http))
        self.assertIs(testnet_adapter_options(("BYBIT", "OKX"), {"OKX": {INSTR: SYMBOL}}, None, http=http, okx_account_tiers=True)["okx_account_tiers"], True)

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
        with self.assertRaisesRegex(ValueError, "not wired as a session venue yet"):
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



# ---- K3B phase 2, step 0 (owner 2 Dec; okx_phase2_plan/PHASE2_PLAN_CHECK.md section 3): more than two strategy venues refused until phase 2 is complete --------------------
class Phase2Step0MoreThanTwoVenuesRefused(unittest.TestCase):
    def test_the_session_refuses_three_strategy_venues_at_start(self):
        from types import SimpleNamespace
        from crypto_stat_arb.session import PHASE2_NOT_COMPLETE, TradingSession
        with self.assertRaisesRegex(ValueError, "K3B phase 2 not complete"):
            TradingSession(SimpleNamespace(hedge_venues=(), venues=("BYBIT", "BINANCE", "OKX")))
        self.assertIn("K3B phase 2 not complete", PHASE2_NOT_COMPLETE)
        try:                                                                                 # two venues: never this refusal (the stand-in fails later, on what it lacks)
            TradingSession(SimpleNamespace(hedge_venues=(), venues=("BYBIT", "BINANCE")))
        except Exception as exc:                                                             # noqa: BLE001
            self.assertNotIn("K3B phase 2 not complete", str(exc))

    def test_step8_three_venues_start_only_with_the_n_venue_rules(self):
        """Coordinator queue item 7 (owner 3 Dec; PHASE2_PLAN_CHECK step 8): the step 0 refusal is lifted for a session that sets the N-venue rules: execution.routing.hedge_venue_of
        (step 5, every maker venue's hedge venue), book_gate_rule valid_pair (step 7) and explicit strategies (the built-in CrossVenueSpreadStrategy is two-venue). Anything missing:
        refused at start, naming what is missing. Two venues: never refused by this rule. The testnet factory's refusal stays (its caller would need the profile's rules)."""
        from types import SimpleNamespace
        from crypto_stat_arb.session import TradingSession, n_venue_start_problems
        three = ("BYBIT", "BINANCE", "OKX")
        self.assertEqual(n_venue_start_problems(("BYBIT", "BINANCE"), route_map={}, book_gate_rule="every_venue", strategies_given=False), [])
        self.assertEqual(n_venue_start_problems(three, route_map={"BYBIT": "BINANCE"}, book_gate_rule="valid_pair", strategies_given=True), [])
        got = n_venue_start_problems(three, route_map=None, book_gate_rule="every_venue", strategies_given=False)
        self.assertEqual(len(got), 2)                                                                  # the route map is checked later (None = not known yet)
        self.assertTrue(any("valid_pair" in g for g in got) and any("strategies" in g for g in got))
        self.assertTrue(any("hedge_venue_of" in g for g in n_venue_start_problems(three, route_map={}, book_gate_rule="valid_pair", strategies_given=True)))
        with self.assertRaisesRegex(ValueError, "K3B phase 2 not complete.*valid_pair"):
            TradingSession(SimpleNamespace(hedge_venues=(), venues=three))                             # defaults: every_venue, no strategies

    def test_the_testnet_factory_refuses_three_venues(self):
        from types import SimpleNamespace
        from crypto_stat_arb.testnet import environment_testnet_adapters
        with self.assertRaisesRegex(ValueError, "K3B phase 2 not complete"):
            environment_testnet_adapters(SimpleNamespace(venues=("BYBIT", "BINANCE", "OKX")), "/nonexistent", environ={})
        with self.assertRaisesRegex(ValueError, "testnet keys missing"):                    # two venues: the factory goes on to its own checks
            environment_testnet_adapters(SimpleNamespace(venues=("BYBIT", "BINANCE")), "/nonexistent", environ={})

    def test_the_testnet_three_venues_switch_lifts_the_factory_refusal_and_nothing_else(self):
        """Client proof order step 5b (owner 3 Dec): operations.testnet_three_venues (OFF) lifts the factory's own refusals (more than two venues, OKX by name). The session's start rules (step 8:
        valid_pair, explicit strategies, hedge_venue_of) still apply, and the keys are still required, so with the switch on the factory goes on to its key check. Off or absent: refused as before."""
        from types import SimpleNamespace
        from crypto_stat_arb.testnet import environment_testnet_adapters
        three = ("BYBIT", "BINANCE", "OKX")
        for ops in (None, {}, {"testnet_three_venues": False}):
            with self.assertRaisesRegex(ValueError, "K3B phase 2 not complete"):
                environment_testnet_adapters(SimpleNamespace(venues=three, operations=ops), "/nonexistent", environ={})
        with self.assertRaisesRegex(ValueError, "OKX is not wired"):
            environment_testnet_adapters(SimpleNamespace(venues=("BYBIT", "OKX"), operations={}), "/nonexistent", environ={})
        with self.assertRaisesRegex(ValueError, "testnet keys missing.*OKX"):
            environment_testnet_adapters(SimpleNamespace(venues=three, operations={"testnet_three_venues": True}), "/nonexistent", environ={})
        from crypto_stat_arb.config_schema import SCHEMA
        self.assertIn("testnet_three_venues", SCHEMA["operations"])


# ---- K3B phase 1 (owner 28 Nov): amend in place, the stream rule for a post-only cancelled by the venue, and a maker order sent by the real OMS ---------------------------------------
NEW_ID = "7a2d3c0f-1b5e-4f80-9a1c-2d3e4f5a6b7c"


def replace_request(qty="1", price="150.30"):
    return {"action": "REPLACE", "instrument_id": INSTR, "order_id": NEW_ID, "target_order_id": OID, "quantity": qty, "price": price, "order_type": "LIMIT", "time_in_force": "GTC",
            "post_only": True, "reduce_only": False, "side": "BUY"}


AMEND_OK = ok({"ordId": "o-1", "clOrdId": CL, "sCode": "0", "sMsg": "", "reqId": ""})


class OkxAmend(unittest.TestCase):
    def test_an_amend_moves_the_same_order_by_its_root_client_id_and_later_queries_net_out_the_old_fills_in_base(self):
        t, fake = transport({("POST", "/api/v5/trade/amend-order"): [AMEND_OK],
                             ("GET", "/api/v5/trade/order"): [ok({**order_row("partially_filled", "30", "150.25"), "px": "150.3"}),
                                                              ok({**order_row("partially_filled", "70", "150.28"), "px": "150.3"})]})
        events = t(replace_request(), SECRET_MV)
        self.assertEqual([e["event_type"] for e in events], ["REPLACED", "ACKNOWLEDGED"])
        self.assertEqual(fake.calls[0]["body"], {"instId": SYMBOL, "clOrdId": CL, "newSz": "100", "newPx": "150.3"})      # root id, TOTAL size in contracts (1 SOL / 0.01)
        (event,) = t({"action": "QUERY", "instrument_id": INSTR, "order_id": NEW_ID}, SECRET_MV)
        self.assertEqual(fake.calls[-1]["query"]["clOrdId"], CL)                                              # the replacement is asked for by the root id
        self.assertEqual(Decimal(event["cumulative_filled_quantity"]), Decimal("0.4"))                       # 70 - 30 contracts = 0.4 base: the old order's 0.3 never counted twice

    def test_a_refused_an_unseen_an_ended_and_an_ambiguous_amend(self):
        t, _ = transport({("POST", "/api/v5/trade/amend-order"): [{"code": "1", "msg": "", "data": [{"sCode": "51503", "sMsg": "venue text"}]}]})
        (event,) = t(replace_request(), SECRET_MV)
        self.assertTrue(event["reason"].startswith("amend rejected, order unchanged: okx 51503:"))
        self.assertFalse(classify_reject(OKX, event["reason"]).classified)                                     # no OKX amend code is interpreted (none verified)
        t, _ = transport({("POST", "/api/v5/trade/amend-order"): [AMEND_OK], ("GET", "/api/v5/trade/order"): [ok({**order_row("live"), "px": "150.25"})]})
        self.assertEqual([e["event_type"] for e in t(replace_request(), SECRET_MV)], ["AMEND_ACCEPTED"])     # the venue still shows the old price: nothing assumed
        self.assertEqual(t._aliases, {})
        t, _ = transport({("POST", "/api/v5/trade/amend-order"): [AMEND_OK], ("GET", "/api/v5/trade/order"): [ok({**order_row("canceled", "20", "150.25"), "cancelSource": "31"})]})
        rej, cancelled = t(replace_request(), SECRET_MV)
        self.assertEqual((rej["event_type"], cancelled["event_type"], cancelled["for_order_id"]), ("REJECTED", "CANCELLED", OID))
        self.assertIn("reason UNKNOWN", rej["reason"])                                                         # never claimed to be a post-only cross without verified evidence
        self.assertIn("cancelSource=31", rej["reason"])
        self.assertEqual(Decimal(cancelled["cumulative_filled_quantity"]), Decimal("0.2"))
        for answer in ({"code": "50004", "msg": "timeout", "data": []}, (502, {}), ConnectionError("reset")):
            t, _ = transport({("POST", "/api/v5/trade/amend-order"): [answer]})
            with self.subTest(answer=str(answer)[:30]), self.assertRaises(ConnectionError):
                t(replace_request(), SECRET_MV)

    def test_an_off_lot_under_minimum_or_off_tick_amend_is_refused_with_nothing_sent(self):
        for qty, price, why in (("0.015", "150.30", "not a whole number of the lot"), ("1", "150.305", "not on the tick")):
            t, fake = transport({})
            (event,) = t(replace_request(qty, price), SECRET_MV)
            self.assertTrue(event["reason"].startswith("amend rejected, order unchanged: instrument_check:"), event["reason"])
            self.assertIn(why, event["reason"])
            self.assertEqual(fake.calls, [])

    def test_the_stream_does_not_book_a_post_only_the_venue_cancelled_as_a_normal_cancel(self):
        from crypto_stat_arb.venue_semantics_perp import UnmappedVenueStatus, map_stream_update
        with self.assertRaises(UnmappedVenueStatus):
            map_stream_update(OKX, "canceled", "", tif="post_only", cancel_requested=False, cum_filled=0.0)
        self.assertEqual(map_stream_update(OKX, "canceled", "", tif="post_only", cancel_requested=True).label, "cancel_confirmed")   # our own cancel
        self.assertEqual(map_stream_update(OKX, "canceled", "", tif="ioc").label, "cancel_confirmed")                              # an IOC remainder
        self.assertEqual(map_stream_update(OKX, "canceled", "", tif="post_only", cum_filled=0.5).label, "cancel_confirmed")         # part filled first

    def test_the_capability_tables_list_okx_as_a_full_venue(self):
        from crypto_stat_arb.capabilities import ADAPTERS, VENUES
        from crypto_stat_arb.rate_limits import ACTION_COSTS, REPLACE
        a = ADAPTERS[("OKX", "PERP")]
        self.assertEqual((a.post_only, a.replace, a.reduce_only_sent, a.time_in_force), (True, True, True, ("GTC", "IOC", "FOK")))
        self.assertIn("GTC", VENUES[("OKX", "PERP")].time_in_force)
        self.assertIn("/api/v5/trade/amend-order", [r.name for r in VENUES[("OKX", "PERP")].rate_limits])
        self.assertEqual(ACTION_COSTS[("OKX", "/api/v5/trade/amend-order")], {REPLACE: 1})


class _FakeOkxVenue:
    """A stateful fake of OKX v5 demo REST (no network): orders by clOrdId; an amend moves the SAME order; `fill(cl, contracts)`; `cross_amend` makes the venue cancel the order on an amend."""

    def __init__(self, inst):
        self.inst, self.orders, self.calls, self.cross_amend = inst, {}, [], False

    def __call__(self, method, url, headers, body, timeout):
        assert headers.get(OKX_DEMO_HEADER[0]) == "1"
        parsed = urlparse(url)
        path, data = parsed.path, json.loads(body) if body else {}
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        self.calls.append((method, path, data or query))
        if method == "POST" and path == "/api/v5/trade/order":
            self.orders[data["clOrdId"]] = {"ordId": f"okx-{len(self.orders) + 1}", "clOrdId": data["clOrdId"], "instId": data["instId"], "ordType": data["ordType"], "px": data.get("px", ""),
                                            "sz": data["sz"], "state": "live", "accFillSz": "0", "avgPx": "", "uTime": "1700000000001"}
            row = self.orders[data["clOrdId"]]
            return 200, json.dumps(ok({"ordId": row["ordId"], "clOrdId": row["clOrdId"], "sCode": "0", "sMsg": ""}))
        if method == "POST" and path == "/api/v5/trade/amend-order":
            row = self.orders.get(data["clOrdId"])
            if row is None or row["state"] not in ("live", "partially_filled"):
                return 200, json.dumps({"code": "1", "msg": "", "data": [{"sCode": "51503", "sMsg": "venue text"}]})
            if self.cross_amend:
                row["state"] = "canceled"
            else:
                row["px"], row["sz"] = data["newPx"], data["newSz"]
            return 200, json.dumps(ok({"ordId": row["ordId"], "clOrdId": row["clOrdId"], "sCode": "0", "sMsg": ""}))
        if method == "POST" and path == "/api/v5/trade/cancel-order":
            row = self.orders[data["clOrdId"]]
            row["state"] = "canceled"
            return 200, json.dumps(ok({"ordId": row["ordId"], "clOrdId": row["clOrdId"], "sCode": "0", "sMsg": ""}))
        if method == "GET" and path == "/api/v5/trade/order":
            row = self.orders.get(query["clOrdId"])
            return 200, json.dumps(ok(dict(row)) if row else {"code": "51603", "msg": "Order does not exist", "data": []})
        raise AssertionError(f"unscripted {method} {path}")

    def fill(self, cl, contracts, price):
        row = self.orders[cl]
        row["accFillSz"] = str(Decimal(row["accFillSz"]) + Decimal(contracts))
        row["avgPx"] = price
        row["state"] = "filled" if Decimal(row["accFillSz"]) >= Decimal(row["sz"]) else "partially_filled"

    def places(self):
        return [c for c in self.calls if c[:2] == ("POST", "/api/v5/trade/order")]


class OkxMakerThroughTheOms(unittest.TestCase):
    """K3_RESULTS gap (OMS-sent order types for OKX untested end to end): the real OMS rests a post-only maker on OKX, the S0 path amends it (REPLACE), a fill is booked once in base, and the
    shutdown cancel takes it down, all through TestnetVenueAdapter and OkxV5SwapDemoTransport into a fake OKX (ctVal 0.001: 1 contract = 0.001 BTC)."""

    def build(self):
        from dataclasses import replace as _r
        from crypto_stat_arb.execution import OrderTimeoutPolicy
        from crypto_stat_arb.testnet import TestnetVenueAdapter
        from test_restart_resilience import INSTR_FT, ScriptedVenue, _ft_books, _ft_opportunity
        from test_fill_triggered import split_book
        self.fake = _FakeOkxVenue(OKX_INST)
        okx = OkxV5SwapDemoTransport(symbols={INSTR_FT: OKX_INST}, instruments={INSTR_FT: {"ct_val": "0.001", "lot_size": "1", "min_size": "1", "tick_size": "0.1"}},
                                     http=self.fake, clock_ms=lambda: NOW_MS, sleep=lambda s: None, settle_queries=2)
        self.adapter = TestnetVenueAdapter("OKX", lambda req: okx(req, SECRET_MV))
        master = three_venue_master()
        self.oms = CoreOMS(master, risk(), Ledger(), router=StrategyDirectedRouter(master, adapters={"OKX": self.adapter, "BYBIT": ScriptedVenue("BYBIT", ["fill"] * 4, price="60060")}),
                           dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=HedgePolicy(retry_limit=1),
                           order_timeout_policy=OrderTimeoutPolicy(report_timeout_ns=100_000_000, query_interval_ns=50_000_000, max_queries=5))
        self.oms.amend_enabled = True
        books = _ft_books()
        books[("OKX", INSTR_FT)] = split_book("OKX", "59999.90", "60000.00")
        self.plan = self.oms.execute(_r(_ft_opportunity(), buy_venue="OKX", sell_venue="BYBIT"), books, maker_venue="OKX")
        self.maker = self.plan.children[0]
        return self

    def test_post_only_rest_then_amend_then_a_fill_then_the_cancel(self):
        self.build()
        self.assertEqual((self.maker.venue, self.maker.state.value), ("OKX", "ACKNOWLEDGED"))
        ((_m, _p, place),) = self.fake.places()
        self.assertEqual((place["ordType"], place["sz"], place["side"]), ("post_only", "10", "buy"))             # 0.010 BTC = 10 contracts, post-only
        cl = place["clOrdId"]
        new_price = self.maker.limit_price - Decimal("0.1")
        self.assertEqual(self.oms.request_amend(self.maker.order_id, new_price, 200_000_000), "REQUESTED")
        self.assertEqual(len([e for e in self.oms.ledger.events if e["event_type"] == "AMEND_CONFIRMED"]), 1)
        self.assertEqual((self.fake.orders[cl]["px"], len(self.fake.places())), (str(new_price), 1))            # the same venue order moved; never a second order
        new = next(c for c in self.plan.children if c.replaces_order_id == self.maker.order_id)
        self.assertEqual((self.maker.state.value, new.state.value), ("CANCELLED", "ACKNOWLEDGED"))
        self.fake.fill(cl, "4", str(new_price))
        status = self.adapter.query_order(new.order_id)
        self.assertEqual((status.state, status.cumulative_filled_quantity), (ExecutionEventType.PARTIAL, Decimal("0.004")))   # base, never 4
        self.oms.cancel_open_orders("test shutdown", 300_000_000)
        self.assertEqual(self.fake.orders[cl]["state"], "canceled")
        cancels = [c for c in self.fake.calls if c[1] == "/api/v5/trade/cancel-order"]
        self.assertEqual([c[2]["clOrdId"] for c in cancels], [cl])                                                 # by the root id

    def test_the_stream_s_late_canceled_after_our_own_cancel_raises_no_alarm_and_a_venue_cancel_is_queried(self):
        from test_restart_resilience import INSTR_FT
        for late in (True, False):
            with self.subTest(stream_after_rest=late):
                self.build()
                router = PrivateStreamRouter(self.oms, ("OKX", "BYBIT"), okx_contract_values={OKX_INST: Decimal("0.001")})
                router.on_up("OKX", 150_000_000)
                self.oms._report_deadlines.pop(self.maker.order_id, None)
                router.step(160_000_000)
                cl = okx_client_order_id(self.maker.order_id)
                msg = {"arg": {"channel": "orders", "instType": "SWAP", "instId": OKX_INST},
                       "data": [{"instId": OKX_INST, "ordId": "okx-1", "clOrdId": cl, "state": "canceled", "ordType": "post_only", "accFillSz": "0", "fillSz": "0", "avgPx": "",
                                 "uTime": "1700000000500"}]}
                if late:                                                                                 # our cancel, confirmed on REST first; the stream's push comes after
                    self.oms.cancel_open_orders("test shutdown", 300_000_000)
                    self.assertEqual(self.maker.state.value, "CANCELLED")
                    router.deliver("OKX", msg, 310_000_000)
                    alarms = [e for e in self.oms.ledger.events if e["event_type"] == "PRIVATE_STREAM_QUERY_OWED" and e.get("alarm")]
                    self.assertEqual(alarms, [], "a normal withdrawal must not alarm")
                    self.assertEqual(self.maker.state.value, "CANCELLED")
                else:                                                                                    # the venue ended a live post-only we never cancelled: not booked as our cancel, a query is owed
                    self.assertEqual(router.deliver("OKX", msg, 310_000_000), 0)
                    self.assertEqual(router.counters.get("query_owed_unmapped_status"), 1)
                    self.assertEqual(self.maker.state.value, "ACKNOWLEDGED")

    def test_an_amend_the_venue_ends_leaves_no_live_order_and_no_second_place(self):
        self.build()
        self.fake.cross_amend = True
        self.oms.request_amend(self.maker.order_id, self.maker.limit_price - Decimal("0.1"), 200_000_000)
        (rej,) = [e for e in self.oms.ledger.events if e["event_type"] == "AMEND_REJECTED"]
        self.assertIn("reason UNKNOWN", rej["reason"])
        self.assertEqual(self.maker.state.value, "CANCELLED")
        self.assertEqual(len(self.fake.places()), 1)



class _FakeOkxDemo(_FakeOkxVenue):
    """The drill's fake: _FakeOkxVenue plus the public instruments and book, the account reads and positions. An IOC fills in full at its price, a post-only at or through the ask is cancelled
    by the venue (cancelSource 31, a test value), an amend through the ask cancels the order."""

    def __init__(self, pos="0", refuse_cross_place=False):
        super().__init__("SOL-USDT-SWAP")
        self.pos, self.refuse_cross_place = Decimal(pos), refuse_cross_place

    def __call__(self, method, url, headers, body, timeout):
        parsed = urlparse(url)
        path = parsed.path
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        reply = lambda payload: (200, json.dumps(payload))
        if path == "/api/v5/public/instruments":
            return reply(ok({"instId": "SOL-USDT-SWAP", "ctVal": "1", "ctValCcy": "SOL", "lotSz": "0.01", "minSz": "0.01", "tickSz": "0.01", "state": "live"}))
        if path == "/api/v5/market/books":
            return reply(ok({"bids": [["140.00", "5", "0", "1"]], "asks": [["140.02", "5", "0", "1"]], "ts": "1"}))
        if path == "/api/v5/account/config":
            return reply(ok({"posMode": "net_mode", "acctLv": "2"}))
        if path == "/api/v5/account/trade-fee":
            return reply(ok({"makerU": "-0.0002", "takerU": "-0.0005"}))
        if path == "/api/v5/account/leverage-info":
            return reply(ok({"instId": "SOL-USDT-SWAP", "mgnMode": query.get("mgnMode", ""), "lever": "10", "posSide": "net"}))
        if path == "/api/v5/account/positions":
            return reply(ok({"instId": "SOL-USDT-SWAP", "pos": str(self.pos)}))
        if path == "/api/v5/trade/orders-pending":
            return reply(ok(*[dict(r) for r in self.orders.values() if r["state"] in ("live", "partially_filled")]))
        data = json.loads(body) if body else {}
        if (self.refuse_cross_place and path == "/api/v5/trade/order" and data.get("ordType") == "post_only" and Decimal(data["px"]) >= Decimal("140.02")):
            self.calls.append((method, path, data))
            return reply({"code": "1", "msg": "", "data": [{"sCode": "51999", "sMsg": "test refusal"}]})        # a test code: whether OKX refuses here instead is what S4 finds out
        if path == "/api/v5/trade/amend-order" and Decimal(data.get("newPx", "0")) >= Decimal("140.02"):
            self.cross_amend = True
        out = super().__call__(method, url, headers, body, timeout)
        self.cross_amend = False
        if method == "POST" and path == "/api/v5/trade/order":
            row = self.orders[data["clOrdId"]]
            if data["ordType"] in ("ioc", "market"):
                self.fill(data["clOrdId"], data["sz"], data.get("px") or "140.01")
                self.pos += Decimal(data["sz"]) * (1 if data["side"] == "buy" else -1)
            elif data["ordType"] == "post_only" and Decimal(data["px"]) >= Decimal("140.02"):
                row["state"], row["cancelSource"] = "canceled", "31"
        return out


class OkxDemoDrillOnAFake(unittest.TestCase):
    def run_drill(self, fake):
        import importlib.util, tempfile
        spec = importlib.util.spec_from_file_location("testnet_amend_drill", Path(__file__).resolve().parents[1] / "scripts" / "testnet_amend_drill.py")
        drill = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(drill)
        with tempfile.TemporaryDirectory() as tmp:
            return drill.step_okx(Path(tmp), environ={"OKX_DEMO_API_KEY": KEY, "OKX_DEMO_API_SECRET": SECRET, "OKX_DEMO_PASSPHRASE": PASS}, http=fake, sleep=lambda s: None, stream=False)

    def test_a_crossing_post_only_refused_at_the_place_keeps_the_venue_code(self):
        report = self.run_drill(_FakeOkxDemo(refuse_cross_place=True))
        s4 = report["steps"]["S4_post_only_cross"]
        self.assertEqual((s4["result"], s4["outcome"]), ("PASS", "refused at the place request (no order created)"))
        self.assertTrue(s4["place"][-1]["reason"].startswith("okx 51999:"))
        self.assertEqual(Decimal(report["cleanup"]["position_after_base"]), Decimal("0"))

    def test_an_account_that_already_holds_the_instrument_is_not_touched(self):
        fake = _FakeOkxDemo(pos="0.5")
        report = self.run_drill(fake)
        self.assertEqual(report["steps"]["S1_account"]["result"], "REFUSED")
        self.assertTrue(report["refused_preexisting_position"])
        self.assertEqual(fake.places(), [])                                                            # nothing placed, nothing closed
        self.assertEqual(fake.pos, Decimal("0.5"))

    def test_the_drill_runs_end_to_end_ends_flat_with_nothing_open_and_reports_no_order_ids(self):
        import importlib.util, tempfile
        spec = importlib.util.spec_from_file_location("testnet_amend_drill", Path(__file__).resolve().parents[1] / "scripts" / "testnet_amend_drill.py")
        drill = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(drill)
        fake = _FakeOkxDemo()
        env = {"OKX_DEMO_API_KEY": KEY, "OKX_DEMO_API_SECRET": SECRET, "OKX_DEMO_PASSPHRASE": PASS}
        with tempfile.TemporaryDirectory() as tmp:
            report = drill.step_okx(Path(tmp), environ=env, http=fake, sleep=lambda s: None, stream=False)
        steps = report["steps"]
        self.assertEqual({k: v["result"] for k, v in steps.items()},
                         {"S1_account": "PASS", "S2_ioc": "PASS", "S3_rest_amend_cancel": "PASS", "S4_post_only_cross": "PASS", "S5_amend_cross": "RECORDED"})
        self.assertIn("cancelSource=31", steps["S4_post_only_cross"]["place"][-1]["reason"])
        self.assertIn("cancelSource", steps["S5_amend_cross"]["amend"][0]["reason"])
        self.assertEqual((report["cleanup"]["drill_orders_still_open"], Decimal(report["cleanup"]["position_after_base"])), (0, Decimal("0")))
        self.assertLessEqual(report["budget"]["places"], 8)
        text = json.dumps(report)
        for secret_text in (KEY, SECRET, PASS):
            self.assertNotIn(secret_text, text)
        for row in fake.orders.values():
            self.assertNotIn(row["ordId"], text)                                                    # no venue order id in the report
            self.assertNotIn(row["clOrdId"], text)


class OkxDrillLeverageAndLatency(unittest.TestCase):
    """Owner 2 Dec ("Yes, add and rerun"): the drill READS the leverage (instrument and margin mode; never sets it) and times each REST call (place, amend, cancel, query) from send to the HTTP
    response, plus the private stream's first message after a place. Aggregates only (count, min, median, max in ms), labelled a small sample."""

    def drive(self, clock=None):
        import importlib.util, tempfile
        spec = importlib.util.spec_from_file_location("testnet_amend_drill", Path(__file__).resolve().parents[1] / "scripts" / "testnet_amend_drill.py")
        drill = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(drill)
        fake = _FakeOkxDemo()
        seen = []
        def recording(method, url, headers, body, timeout):
            seen.append((method, urlparse(url).path))
            return fake(method, url, headers, body, timeout)
        env = {"OKX_DEMO_API_KEY": KEY, "OKX_DEMO_API_SECRET": SECRET, "OKX_DEMO_PASSPHRASE": PASS}
        with tempfile.TemporaryDirectory() as tmp:
            report = drill.step_okx(Path(tmp), environ=env, http=recording, sleep=lambda s: None, stream=False, **({"clock_ns": clock} if clock else {}))
        return drill, report, seen

    def test_the_leverage_is_read_by_instrument_and_margin_mode_and_never_set(self):
        drill, report, seen = self.drive()
        lev = report["steps"]["S1_account"]["leverage"]
        self.assertEqual(lev, [{"mgn_mode": "cross", "lever": "10", "pos_side": "net"}])
        self.assertIn(("GET", "/api/v5/account/leverage-info"), seen)
        self.assertFalse([p for m, p in seen if "set-leverage" in p or (m == "POST" and p.startswith("/api/v5/account/"))])     # no write to the account, ever
        src = (Path(__file__).resolve().parents[1] / "scripts" / "testnet_amend_drill.py").read_text()
        self.assertNotIn("set-leverage", src)

    def test_each_rest_call_type_is_timed_send_to_response_aggregates_only(self):
        ticks = iter(range(0, 10 ** 12, 1_000_000))                     # every clock read advances 1 ms: a timed call spans exactly one tick
        drill, report, _ = self.drive(clock=lambda: next(ticks))
        lat = report["latency"]
        self.assertIn("SMALL SAMPLE", lat["label"])
        rest = lat["rest_ms"]
        for kind in ("place", "amend", "cancel", "query"):
            self.assertGreater(rest[kind]["count"], 0, kind)
            self.assertEqual((rest[kind]["min_ms"], rest[kind]["median_ms"], rest[kind]["max_ms"]), (1.0, 1.0, 1.0), kind)
        self.assertEqual(rest["place"]["count"], report["budget"]["places"])
        self.assertEqual(lat["stream_first_message_after_place_ms"], {"count": 0})                       # no stream in this run
        self.assertEqual(set(rest["place"]), {"count", "min_ms", "median_ms", "max_ms"})                  # aggregates only

    def test_the_summary_and_the_stream_first_message(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("testnet_amend_drill", Path(__file__).resolve().parents[1] / "scripts" / "testnet_amend_drill.py")
        drill = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(drill)
        self.assertEqual(drill._ms_summary([]), {"count": 0})
        self.assertEqual(drill._ms_summary([3_000_000, 1_000_000, 2_000_000, 10_000_000]), {"count": 4, "min_ms": 1.0, "median_ms": 2.5, "max_ms": 10.0})
        ticks = iter([5_000_000, 9_000_000])
        sink = drill._OkxDrillSink({"SOL-USDT-SWAP": Decimal("1")}, clock_ns=lambda: next(ticks))
        msg = {"arg": {"channel": "orders"}, "data": [{"instId": "SOL-USDT-SWAP", "clOrdId": CL, "ordId": "x", "state": "live", "ordType": "post_only", "accFillSz": "0", "fillSz": "0", "side": "buy",
                                                    "sz": "1", "px": "1", "avgPx": "", "fillPx": "", "execType": "", "fee": "0", "feeCcy": "USDT", "uTime": "1", "cTime": "1", "tradeId": "", "cancelSource": ""}]}
        sink.on_private_stream_message("OKX", msg, 0)
        sink.on_private_stream_message("OKX", msg, 0)
        self.assertEqual(sink.first_seen_ns, {OID: 5_000_000})                                             # the first message only


class Phase2Step6OkxStartUpWiring(unittest.TestCase):
    """K3B phase 2 step 6 (owner 2 Dec; PHASE2_PLAN_CHECK.md C13, C16, C10): the private-stream router gets OKX's contract values from the OKX adapter's own instrument rules (never guessed; an OKX
    stream without them is refused at start), and the testnet factory's options name OKX's margin mode and its instrument rules (read from the demo public instruments). Two venues without OKX:
    unchanged. OKX is still refused by the testnet factory and at session start (steps 0 and 8)."""

    def okx_adapter(self):
        from types import SimpleNamespace
        t = OkxV5SwapDemoTransport(symbols={INSTR: SYMBOL}, instruments=RULES, http=FakeOkx({}), clock_ms=lambda: NOW_MS, sleep=lambda s: None)
        return SimpleNamespace(venue="OKX", transport=SimpleNamespace(transport=t))

    def test_the_router_reads_okx_contract_values_from_the_adapter(self):
        from types import SimpleNamespace
        from crypto_stat_arb.testnet import okx_contract_values_of, private_stream_router_options
        self.assertEqual(okx_contract_values_of({"OKX": self.okx_adapter()}), {SYMBOL: Decimal("0.01")})
        bybit = SimpleNamespace(venue="BYBIT", transport=SimpleNamespace(transport=object()))
        self.assertEqual(okx_contract_values_of({"BYBIT": bybit}), {})
        self.assertEqual(private_stream_router_options({"BYBIT": bybit}, ("BYBIT",)), {})                      # no OKX stream: the router is built as today
        self.assertEqual(private_stream_router_options({"OKX": self.okx_adapter()}, ("OKX",)), {"okx_contract_values": {SYMBOL: Decimal("0.01")}})
        with self.assertRaisesRegex(ValueError, "contract value"):
            private_stream_router_options({"BYBIT": bybit}, ("BYBIT", "OKX"))                                  # an OKX stream with no OKX adapter rules: refused at start

    def test_b3_the_okx_postonly_cancel_source_switch_reaches_the_router_from_the_profile(self):
        """Coordinator queue item 5 (owner 3 Dec; B3 wiring, core fb35066 left it a router argument only): profile oms.okx_postonly_cancel_source (OFF) -> the core config
        (oms.private_stream, written only when the profile sets it) -> AppConfig.okx_postonly_cancel_source -> the router options, for an OKX stream only."""
        from crypto_stat_arb.config import config_from_raw, raw_config_from_profile
        from crypto_stat_arb.testnet import private_stream_router_options
        from new_backtest.profiles import apply_overrides, load_profile
        from new_backtest.session_replay import SessionReplay
        from new_backtest.profiles import apply_profile

        def raw_of(overrides):
            prof = apply_overrides(load_profile("perp_perp_maker_taker_v1_18"), overrides, "b3" if overrides else None)
            return SessionReplay(apply_profile(prof, pair="SOLUSDT", start_date="2026-10-29", end_date="2026-10-29", data_root="", output_dir=""), prof).raw_config
        off, on = raw_of([]), raw_of(["oms.okx_postonly_cancel_source=true"])
        self.assertNotIn("private_stream", off["oms"])                                                         # identity: absent unless set
        self.assertEqual(on["oms"]["private_stream"], {"okx_postonly_cancel_source": True})
        self.assertIs(config_from_raw(off)[0].okx_postonly_cancel_source, False)
        self.assertIs(config_from_raw(on)[0].okx_postonly_cancel_source, True)
        okx = {"OKX": self.okx_adapter()}
        self.assertEqual(private_stream_router_options(okx, ("OKX",), okx_postonly_cancel_source=True),
                         {"okx_contract_values": {SYMBOL: Decimal("0.01")}, "okx_postonly_cancel_source": True})
        self.assertEqual(private_stream_router_options(okx, ("OKX",), okx_postonly_cancel_source=False), {"okx_contract_values": {SYMBOL: Decimal("0.01")}})
        self.assertEqual(private_stream_router_options({}, ("BYBIT",), okx_postonly_cancel_source=True), {})   # no OKX stream: nothing

    def test_the_factory_options_name_okx_margin_mode_and_rules_and_leave_two_venues_unchanged(self):
        from crypto_stat_arb.testnet import testnet_adapter_options
        fake = FakeOkx({("GET", "/api/v5/public/instruments"): [ok({"instId": SYMBOL, "ctVal": "0.01", "lotSz": "1", "minSz": "1", "tickSz": "0.01", "state": "live"})]})
        two = testnet_adapter_options(("BYBIT", "BINANCE"), {"BYBIT": {INSTR: "SOLUSDT"}, "BINANCE": {INSTR: "SOLUSDT"}}, "cross", http=fake)
        self.assertEqual(two, {"margin_modes": {"BYBIT": "CROSS"}})                                           # today's call, byte for byte
        self.assertEqual(fake.calls, [])                                                                       # nothing read without OKX
        self.assertEqual(testnet_adapter_options(("BYBIT", "BINANCE"), {}, None, http=fake), {"margin_modes": None})
        three = testnet_adapter_options(("BYBIT", "BINANCE", "OKX"), {"OKX": {INSTR: SYMBOL}}, "cross", http=fake)
        self.assertEqual(three["margin_modes"], {"BYBIT": "CROSS", "OKX": "CROSS"})
        self.assertEqual(three["instrument_rules"], {"OKX": {INSTR: {"ct_val": "0.01", "lot_size": "1", "min_size": "1", "tick_size": "0.01"}}})
        (call,) = fake.calls
        self.assertEqual((call["host"], call["headers"].get(OKX_DEMO_HEADER[0]), call["query"]), ("www.okx.com", "1", {"instType": "SWAP", "instId": SYMBOL}))
        empty = FakeOkx({("GET", "/api/v5/public/instruments"): [ok()]})
        with self.assertRaisesRegex(ValueError, "instrument rules"):
            testnet_adapter_options(("BYBIT", "OKX"), {"OKX": {INSTR: SYMBOL}}, "cross", http=empty)            # not listed: refused, never guessed

    def test_okx_has_a_fee_reader_and_no_account_tier_reader_yet(self):
        from crypto_stat_arb.testnet import BybitV5LinearTestnetTransport, VenueTestnetTransport
        self.assertIsNot(OkxV5SwapDemoTransport.account_fee_rate, VenueTestnetTransport.account_fee_rate)       # C10: the fee reader exists
        self.assertIsNot(OkxV5SwapDemoTransport.account_risk_tiers, VenueTestnetTransport.account_risk_tiers)  # C10: the OKX tier reader exists since queue item 6 (owner 3 Dec; mark-at-read notional, OPEN choice)
        self.assertIsNot(BybitV5LinearTestnetTransport.account_risk_tiers, VenueTestnetTransport.account_risk_tiers)


if __name__ == "__main__":
    unittest.main()


class Proof5bOpenItemsDrillRules(unittest.TestCase):
    """Owner 4 Dec ("fix these"): the three-venue drill applies the candidate's close_reservation rule (it left it off, so an unwind on the flat hedge venue went reduce-only and was refused), checks
    each unwind's reduce-only flag against the rule, and takes any MAKER-HEDGE pair (--p5b-pairs)."""

    def drill(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("testnet_amend_drill", Path(__file__).resolve().parents[1] / "scripts" / "testnet_amend_drill.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_the_candidate_profile_turns_close_reservation_on_and_build_three_applies_it(self):
        import inspect, tempfile
        from types import SimpleNamespace
        from new_backtest.profiles import apply_profile, load_profile
        d = self.drill()
        for name, want in (("perp_perp_maker_taker_v1_20", True), ("perp_perp_maker_taker_v1_17", False)):
            with tempfile.TemporaryDirectory() as tmp:
                cfg = apply_profile(load_profile(name), dataset=None, data_root="", pair="SOLUSDT", start_date="2026-12-03", end_date="2026-12-03", output_dir=tmp)
            session = SimpleNamespace(oms=SimpleNamespace(close_reservation=False))
            self.assertIs(d.apply_close_reservation(session, cfg), want, name)
            self.assertIs(session.oms.close_reservation, want, name)
        self.assertIn("apply_close_reservation(session, cfg)", inspect.getsource(d.build_three))
        self.assertIn("apply_close_reservation(session, cfg)", inspect.getsource(d.build))

    def summary(self, unwinds, rejects=(), hedge_filled="0"):
        return {"hedge_filled": hedge_filled, "reject_records": list(rejects),
                "unwind_children": [{"venue": v, "reduce_only": ro, "state": "FILLED" if f != "0" else "REJECTED", "filled": f} for v, ro, f in unwinds]}

    def test_the_unwind_flags_are_checked_against_the_rule(self):
        d = self.drill()
        on = d.unwind_rule_checks(self.summary([("OKX", False, "0.1")]), "BINANCE", True)                     # case 7 OKX hedge: the unwind on the flat hedge venue is NOT reduce-only, fills there
        self.assertEqual((on["reduce_only_follows_the_position"], on["no_reduce_only_refusal"], on["closed_on"]), (True, True, ["OKX"]))
        old = d.unwind_rule_checks(self.summary([("OKX", True, "0"), ("BINANCE", True, "0.1")], rejects=[{"label": "reduce_only_reject"}]), "BINANCE", True)   # rerun 1: rule not applied
        self.assertEqual((old["reduce_only_follows_the_position"], old["no_reduce_only_refusal"]), (False, False))
        both = d.unwind_rule_checks(self.summary([("OKX", False, "0"), ("BINANCE", True, "0.1")]), "BINANCE", True)
        self.assertEqual((both["reduce_only_follows_the_position"], both["closed_on"]), (True, ["BINANCE"]))
        off = d.unwind_rule_checks(self.summary([("OKX", True, "0"), ("BINANCE", True, "0.1")]), "BINANCE", False)
        self.assertTrue(off["reduce_only_follows_the_position"])
        self.assertFalse(d.unwind_rule_checks(self.summary([]), "BINANCE", True)["reduce_only_follows_the_position"])                      # no unwind: nothing proven
        self.assertFalse(d.unwind_rule_checks(self.summary([("OKX", False, "0.1")], hedge_filled="0.05"), "BINANCE", True)["reduce_only_follows_the_position"])   # a hedge fill: rule not simple, not claimed

    def test_any_pair_of_two_different_venues(self):
        d = self.drill()
        self.assertEqual(d.parse_p5b_pairs("BYBIT-BINANCE,BYBIT-OKX"), (("BYBIT", "BINANCE"), ("BYBIT", "OKX")))
        for bad in ("BYBIT-BYBIT", "BYBIT", "BYBIT-KRAKEN", "BYBIT-BINANCE-OKX"):
            with self.assertRaises(SystemExit, msg=bad):
                d.parse_p5b_pairs(bad)

    def test_case_8_verdict_a_hedge_that_was_not_held_is_not_run_not_fail(self):
        d = self.drill()
        self.assertLessEqual(d.P5B_HOLD_AGE_NS, 1_000_000)                                       # rerun 2: at 2 s a fast real fill found the hedge book fresh and the hedge was sent
        checks = {"hedge_held": True, "closed_on_the_maker_venue": False, "net_zero_without_cleanup": True, "no_ghost_child": True}
        rule_on = {"close_reservation_applied": True, "reduce_only_follows_the_position": True, "no_reduce_only_refusal": True}
        self.assertEqual(d.case8_result(checks, rule_on), "PASS")                                 # rule on: closed on the hedge venue is allowed
        self.assertEqual(d.case8_result({**checks, "hedge_held": False}, rule_on), "NOT RUN")
        self.assertEqual(d.case8_result(checks, {**rule_on, "no_reduce_only_refusal": False}), "FAIL")
        rule_off = {**rule_on, "close_reservation_applied": False}
        self.assertEqual(d.case8_result(checks, rule_off), "FAIL")                               # rule off: must close on the maker venue
        self.assertEqual(d.case8_result({**checks, "closed_on_the_maker_venue": True}, rule_off), "PASS")

    def test_unwind_maker_first_is_a_drill_override_off_unless_asked(self):
        """REMAINING ORDER 4 Dec, Part 1.4: --unwind-maker-first turns residual_policy.unwind_maker_venue_first ON in the drill's session only (the profile is not changed); off by default."""
        d = self.drill()
        self.assertFalse(d.P5B_UNWIND_MAKER_FIRST)
        import inspect
        src = inspect.getsource(d._p5b_session)
        self.assertIn("unwind_maker_venue_first=True", src)
        self.assertIn('"--unwind-maker-first"', inspect.getsource(d.main))
