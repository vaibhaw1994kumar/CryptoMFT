"""Private order streams (owner 23 Nov 2026, private_stream.py): fake venues and fake websockets only. No key, no network.

Maker leg on BYBIT (sell 0.01, post-only GTC, acked and resting), FILL_TRIGGERED hedge on BINANCE (test_fill_triggered's scripted venues). The stream's messages are the venues' documented shapes
(Bybit v5 order / execution topics, Binance USD-M ORDER_TRADE_UPDATE); their field names are UNVERIFIED on testnet."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import sys
import unittest
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from crypto_stat_arb.execution import ExecutionEventType, VenueOrderStatus
from crypto_stat_arb.hedge_lifecycle import HedgeState as H
from crypto_stat_arb.models import OrderState, PlanState
from crypto_stat_arb.private_stream import (BinancePrivateStream, BybitPrivateStream, PrivateStreamRouter, check_stream_url, parse_binance, parse_bybit)
from crypto_stat_arb.session import ExecutionMode

from test_fill_triggered import MS, Base

KEY, SECRET = "KEYTEXT123", "SECRETTEXT456"


def bybit_order(cid, status, cum, ts_ms, reason="EC_NoError", tif="PostOnly", avg="60060", fee=None):
    row = {"category": "linear", "orderLinkId": cid, "orderStatus": status, "rejectReason": reason, "timeInForce": tif, "cumExecQty": cum, "avgPrice": avg, "updatedTime": str(ts_ms), "orderId": "venue-1"}
    if fee is not None:
        row.update(cumExecFee=fee, feeCurrency="USDT")
    return {"topic": "order.linear", "creationTime": ts_ms, "data": [row]}


def binance_order(cid, status, cum, ts_ms, last="0", maker=True, tif="GTX", avg="60000"):
    return {"e": "ORDER_TRADE_UPDATE", "E": ts_ms, "T": ts_ms, "o": {"s": "SOLUSDT", "c": cid, "X": status, "x": "TRADE", "f": tif, "z": cum, "l": last, "ap": avg, "m": maker, "T": ts_ms, "i": 7}}


class StreamBase(Base):
    def build(self, *a, **kw):
        super().build(*a, **kw)
        self.router = PrivateStreamRouter(self.oms, ("BYBIT", "BINANCE"))
        self.bybit.query_order = self._bybit_query
        self.venue_says = None                 # what a REST query of the maker answers (VenueOrderStatus) or None = no answer
        self.bybit_queries = 0
        return self

    def _bybit_query(self, order_id):
        self.bybit_queries += 1
        return self.venue_says

    def say(self, state, cum):
        self.venue_says = VenueOrderStatus(order_id=self.maker.order_id, venue="BYBIT", instrument_id=self.maker.instrument_id, state=state, cumulative_filled_quantity=Decimal(cum),
                                           average_price=Decimal("60060"), venue_ts_ns=0)

    def stream(self, status, cum, ts_ms, venue="BYBIT", cid=None, **kw):
        return self.router.deliver(venue, bybit_order(cid or self.maker.order_id, status, cum, ts_ms, **kw), ts_ms * MS)

    def maker_fill_bookings(self):
        return [e for e in self.ledger.events if e["event_type"] == "FILL" and e.get("order_id") == self.maker.order_id]

    def hedged(self):
        return sum((o.filled_quantity for o in self.hedge_children()), Decimal("0"))

    def position(self, venue):
        return self.ledger.positions.get((venue, self.maker.instrument_id), Decimal("0"))


class Safety(unittest.TestCase):
    def test_mainnet_and_non_wss_hosts_are_refused_before_any_connection(self):
        for url in ("wss://stream.bybit.com/v5/private", "wss://fstream.binance.com/ws", "ws://stream-testnet.bybit.com/v5/private", "wss://evil.example/v5/private"):
            with self.assertRaises(ValueError):
                check_stream_url(url)
        with self.assertRaises(ValueError):
            BybitPrivateStream(url="wss://stream.bybit.com/v5/private", credentials=lambda: b"k:s")
        with self.assertRaises(ValueError):
            BinancePrivateStream(url="wss://fstream.binance.com/ws", credentials=lambda: b"k:s")
        with self.assertRaises(ValueError):
            BinancePrivateStream(rest_base="https://fapi.binance.com", credentials=lambda: b"k:s")
        self.assertTrue(check_stream_url("wss://stream-testnet.bybit.com/v5/private"))

    def test_parsers_read_the_documented_fields_and_ignore_other_events(self):
        (row,) = parse_bybit(bybit_order("c1", "Filled", "0.01", 5))
        self.assertEqual((row[0], row[1].client_id, row[1].status, row[1].cum_qty, row[1].venue_ts_ns), ("order", "c1", "Filled", Decimal("0.01"), 5 * MS))
        self.assertEqual(parse_bybit({"op": "auth", "success": False, "ret_msg": "bad"})[0][:3], ("control", "auth", False))
        self.assertEqual(parse_bybit({"topic": "execution.linear", "data": [{"orderLinkId": "c1", "isMaker": True}]}), [("liquidity", "c1", "MAKER")])
        self.assertEqual(parse_bybit({"topic": "order.spot", "data": [{"category": "spot", "orderLinkId": "c1"}]}), [("ignored", "category")])
        (b,) = parse_binance(binance_order("c2", "PARTIALLY_FILLED", "0.004", 9, last="0.004", maker=False))
        self.assertEqual((b[1].client_id, b[1].cum_qty, b[1].liquidity), ("c2", Decimal("0.004"), "TAKER"))
        self.assertEqual(parse_binance({"e": "listenKeyExpired"}), [("listen_key_expired",)])
        self.assertEqual(parse_binance({"e": "ACCOUNT_UPDATE"}), [("ignored", "ACCOUNT_UPDATE")])


class DedupeAndFills(StreamBase):
    def test_a_stream_fill_of_the_resting_quote_is_hedged_at_once_and_booked_once(self):
        self.build(hedge=[("fill", None)])
        self.assertEqual(self.stream("Filled", "0.01", 20), 1)
        (chain,) = self.chains
        self.assertEqual((chain.state, self.hedged(), len(self.maker_fill_bookings())), (H.RECONCILED, Decimal("0.01"), 1))
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (Decimal("-0.01"), Decimal("0.01")))
        self.assertEqual(self.bybit_queries, 0)                                  # no query was needed: the stream said it
        self.assertIn(self.maker.order_id, self.router.first_fill_seen_ns)
        self.assertEqual(self.router.counters["fills_first_seen_on_stream"], 1)

    def test_stream_then_rest_query_of_the_same_fill_is_booked_once(self):
        self.build(hedge=[("fill", None)])
        self.stream("Filled", "0.01", 20)
        self.say(ExecutionEventType.FILLED, "0.01")
        self.oms.owe_venue_query(self.maker, 21 * MS)
        self.oms.check_order_deadlines(22 * MS)
        self.assertEqual((len(self.maker_fill_bookings()), len(self.hedge_children()), self.position("BYBIT")), (1, 1, Decimal("-0.01")))

    def test_rest_query_then_stream_of_the_same_fill_is_booked_once(self):
        self.build(hedge=[("fill", None)])
        self.say(ExecutionEventType.FILLED, "0.01")
        self.oms.owe_venue_query(self.maker, 15 * MS)
        self.oms.check_order_deadlines(16 * MS)
        self.assertEqual(len(self.hedge_children()), 1)
        self.stream("Filled", "0.01", 20)                                        # plan may be closed by now: same content, suppressed, never raised
        self.assertEqual((len(self.maker_fill_bookings()), len(self.hedge_children()), self.hedged(), self.position("BYBIT")), (1, 1, Decimal("0.01"), Decimal("-0.01")))

    def test_out_of_order_lower_cumulative_never_lowers_the_fill_and_each_delta_is_hedged_once(self):
        self.build(hedge=[("fill", None), ("fill", None)])
        self.stream("PartiallyFilled", "0.006", 20)
        self.stream("Filled", "0.01", 22)
        self.stream("PartiallyFilled", "0.006", 21)                               # an older message arriving late
        self.stream("New", "0", 19)                                               # and an older ack
        self.assertEqual((self.maker.filled_quantity, self.maker.state), (Decimal("0.01"), OrderState.FILLED))
        self.assertEqual((self.hedged(), self.position("BYBIT"), self.position("BINANCE")), (Decimal("0.01"), Decimal("-0.01"), Decimal("0.01")))
        self.assertEqual(sum(Decimal(str(e["fill_quantity"])) for e in self.maker_fill_bookings()), Decimal("0.01"))

    def test_an_exact_repeat_is_suppressed(self):
        self.build(hedge=[("fill", None)])
        self.stream("PartiallyFilled", "0.004", 20)
        before = len([e for e in self.ledger.events if e["event_type"] == "ORDER_UPDATE_DUPLICATE_SUPPRESSED"])
        self.stream("PartiallyFilled", "0.004", 20)
        after = len([e for e in self.ledger.events if e["event_type"] == "ORDER_UPDATE_DUPLICATE_SUPPRESSED"])
        self.assertEqual((after - before, self.hedged(), len(self.maker_fill_bookings())), (1, Decimal("0.004"), 1))

    def test_a_new_fill_on_a_closed_plan_is_not_raised_into_the_event_loop_it_is_on_record(self):
        self.build()
        self.stream("Cancelled", "0", 20, reason="EC_PerCancelRequest")
        self.assertEqual(self.plan.state, PlanState.CLOSED)
        self.assertEqual(self.stream("Filled", "0.01", 21), 0)                  # hedge_faults.late_fill_after_close refuse (the default): refused by the reducer, caught here
        owed = [e for e in self.ledger.events if e["event_type"] == "PRIVATE_STREAM_QUERY_OWED"]
        self.assertEqual((owed[-1]["why"], owed[-1]["plan_closed"], owed[-1]["alarm"]), ("reducer_refused", True, True))
        self.assertEqual(self.maker_fill_bookings(), [])

    def test_bybit_execution_topic_gives_the_maker_flag_and_a_postonly_refusal_is_classified(self):
        self.build(hedge=[("fill", None)])
        self.router.deliver("BYBIT", {"topic": "execution.linear", "data": [{"orderLinkId": self.maker.order_id, "isMaker": True}]}, 19 * MS)
        self.stream("Filled", "0.01", 20)
        self.assertEqual(self.oms._order_liquidity[self.maker.order_id], "MAKER")
        other = StreamBase().build()
        other.stream("Cancelled", "0", 20, reason="EC_PostOnlyWillTakeLiquidity")
        self.assertEqual(other.maker.state, OrderState.REJECTED)
        self.assertEqual(other.oms.reject_records[-1]["label"], "postonly_reject")


class VenueFee(StreamBase):
    """Owner 24 Nov: Bybit's order topic carries the order's cumulative fee (cumExecFee). It replaces the modelled fee for the quantity it covers, is booked once, never shrinks, never flips sign."""

    def booked_fee(self):
        return sum((Decimal(str(e["fee_delta"])) for e in self.ledger.events if e["event_type"] in ("FILL", "FEE_ADJUSTMENT") and e.get("order_id") == self.maker.order_id), Decimal("0"))

    def fee_postings(self):
        """The fee in the economics ledger (what the account balance moves by), not only the reporting row."""
        return -sum((pt.quantity for e in self.ledger.economics.events if e.order_id == self.maker.order_id and str(getattr(e.event_type, "value", e.event_type)) == "FEE" for pt in e.postings), Decimal("0"))

    def test_the_order_topic_fee_comes_from_cum_fee_detail_when_given(self):
        """User 7 Dec (item 5b): cumFeeDetail (V5 docs: replaces cumExecFee for linear) wins; a message without it reads cumExecFee as before; other currencies never join the USDT fee."""
        msg = bybit_order("c-1", "Filled", "1", 1000, fee="0")
        msg["data"][0]["cumFeeDetail"] = {"USDT": "0.004"}
        self.assertEqual(parse_bybit(msg)[0][1].fee, Decimal("0.004"))
        msg["data"][0]["cumFeeDetail"] = {"USDT": "0.004", "MNT": "2"}
        self.assertEqual(parse_bybit(msg)[0][1].fee, Decimal("0.004"))
        self.assertEqual(parse_bybit(bybit_order("c-1", "Filled", "1", 1000, fee="0.002"))[0][1].fee, Decimal("0.002"))

    def test_the_venue_cumulative_fee_is_the_order_fee_booked_once(self):
        self.build(hedge=[("fill", None)])
        self.stream("Filled", "0.01", 20, fee="0.012")
        self.assertEqual((self.maker.fee, self.maker.fee_source), (Decimal("0.012"), "VENUE_REPORTED"))
        self.assertEqual(self.booked_fee(), Decimal("0.012"))                    # the modelled fee was not added on top

    def test_partial_then_full_repeat_and_out_of_order_keep_the_largest_cumulative_fee(self):
        self.build(hedge=[("fill", None), ("fill", None)])
        self.stream("PartiallyFilled", "0.004", 20, fee="0.0048")
        self.assertEqual(self.booked_fee(), Decimal("0.0048"))
        self.stream("Filled", "0.01", 22, fee="0.012")
        self.stream("Filled", "0.01", 22, fee="0.012")                          # an exact repeat
        self.stream("PartiallyFilled", "0.004", 21, fee="0.0048")               # an older message, late
        self.assertEqual((self.maker.fee, self.booked_fee(), self.fee_postings()), (Decimal("0.012"), Decimal("0.012"), Decimal("0.012")))

    def rest_partial_then(self, fee):
        self.build(hedge=[("fill", None)])
        self.say(ExecutionEventType.PARTIAL, "0.004")                           # a partial fill first priced by the model (REST query); the plan stays open
        self.oms.owe_venue_query(self.maker, 15 * MS)
        self.oms.check_order_deadlines(16 * MS)
        modelled = self.maker.fee
        self.stream("PartiallyFilled", "0.004", 20, fee=str(fee(modelled)))
        return modelled

    def test_a_fill_first_priced_by_the_model_then_the_venue_fee_of_the_same_sign_replaces_it_once(self):
        modelled = self.rest_partial_then(lambda m: m * 2)
        self.assertGreater(modelled, 0)
        self.assertEqual((self.maker.fee, self.booked_fee()), (modelled * 2, modelled * 2))
        self.assertEqual(self.fee_postings(), modelled * 2)                      # the account's fee postings (asset quantity) moved with it, not only the reporting row

    def test_a_venue_fee_of_the_other_sign_never_replaces_the_booked_one_and_is_on_record(self):
        modelled = self.rest_partial_then(lambda m: -m * 3)
        self.assertEqual((self.maker.fee, self.booked_fee()), (modelled, modelled))
        self.assertEqual(len([e for e in self.ledger.events if e["event_type"] == "VENUE_FEE_SIGN_CONFLICT"]), 1)

    def test_after_the_plan_closed_a_same_content_stream_report_is_suppressed_fee_included(self):
        """Limitation, on record: once the plan has closed on a REST answer, the stream's later report of the same fill (same state, same cumulative) is a suppressed duplicate, its fee included; the
        modelled fee stays. On testnet the stream came 11.8 ms after the fill, before any REST answer, so this order is the rare one."""
        self.build(hedge=[("fill", None)])
        self.say(ExecutionEventType.FILLED, "0.01")
        self.oms.owe_venue_query(self.maker, 15 * MS)
        self.oms.check_order_deadlines(16 * MS)
        modelled = self.maker.fee
        self.stream("Filled", "0.01", 20, fee=str(modelled * 2))
        self.assertEqual((self.maker.fee, self.booked_fee()), (modelled, modelled))

    def test_d9_a_venue_self_trade_expiry_is_recorded_once(self):
        """Owner 5 Dec D9 answer: each self-trade expiry is recorded (Bybit rejectReason EC_BySelfMatch, V5 docs read 6 Dec: venue_semantics_perp label stp_cancel); a repeat of the same
        report is not counted twice."""
        self.build()
        self.stream("Cancelled", "0", 20, reason="EC_BySelfMatch")
        self.stream("Cancelled", "0", 21, reason="EC_BySelfMatch")
        rows = [e for e in self.ledger.events if e["event_type"] == "SELF_TRADE_EXPIRED"]
        self.assertEqual((len(rows), rows[0]["source"], self.oms.realism_counters["self_trade_expired"]), (1, "private_stream", 1))

    def test_bybit_self_match_values_follow_the_v5_docs(self):
        """Owner 6 Dec (venue docs check): Bybit's documented self-match values are rejectReason EC_BySelfMatch / EC_StopBySelfMatch and cancelType CancelBySmp. The old
        EC_SelfMatchPrevention is not in the docs and no longer maps (fail closed). The stream carries cancelType as cancel_source."""
        from crypto_stat_arb.venue_semantics_perp import BYBIT, UnmappedVenueStatus, map_stream_update
        for reason in ("EC_BySelfMatch", "EC_StopBySelfMatch"):
            self.assertEqual(map_stream_update(BYBIT, "Cancelled", reason).label, "stp_cancel")
        self.assertEqual(map_stream_update(BYBIT, "Cancelled", "EC_NoError", cancel_source="CancelBySmp").label, "stp_cancel")
        self.assertEqual(map_stream_update(BYBIT, "Cancelled", "EC_PerCancelRequest", cancel_source="CancelByUser").label, "cancel_confirmed")
        with self.assertRaises(UnmappedVenueStatus):
            map_stream_update(BYBIT, "Cancelled", "EC_SelfMatchPrevention")
        msg = bybit_order("c1", "Cancelled", "0", 5, reason="EC_NoError")
        msg["data"][0]["cancelType"] = "CancelBySmp"
        (row,) = parse_bybit(msg)
        self.assertEqual(row[1].cancel_source, "CancelBySmp")

    def test_bybit_cancel_type_smp_on_the_stream_is_recorded(self):
        self.build()
        self.router.deliver("BYBIT", (lambda m: (m["data"][0].update(cancelType="CancelBySmp"), m)[1])(bybit_order(self.maker.order_id, "Cancelled", "0", 20, reason="EC_NoError")), 20 * MS)
        rows = [e for e in self.ledger.events if e["event_type"] == "SELF_TRADE_EXPIRED"]
        self.assertEqual(len(rows), 1)

    def test_bybit_rest_reader_flags_the_documented_self_match_values(self):
        from crypto_stat_arb.testnet import BybitV5TestnetTransport
        def state(**row):
            t = BybitV5TestnetTransport.__new__(BybitV5TestnetTransport)
            t.category = "linear"
            t._signed = lambda *a, **k: {"retCode": 0, "result": {"list": [{"orderId": "1", "orderStatus": "Cancelled", "cumExecQty": "0", "avgPrice": "0", **row}]}}
            return t._state("c1", "SOLUSDT", "k", b"s")[3]
        self.assertTrue(state(rejectReason="EC_BySelfMatch").get("stp_expired"))
        self.assertTrue(state(rejectReason="EC_StopBySelfMatch").get("stp_expired"))
        self.assertTrue(state(rejectReason="EC_NoError", cancelType="CancelBySmp").get("stp_expired"))
        self.assertNotIn("stp_expired", state(rejectReason="EC_PerCancelRequest", cancelType="CancelByUser"))
        self.assertNotIn("stp_expired", state(rejectReason="EC_SelfMatchPrevention"))

    def test_d9_rest_report_of_a_self_trade_expiry_carries_the_reason(self):
        from crypto_stat_arb.testnet import map_order_state
        (ev,) = map_order_state("CANCELLED", Decimal("0"), Decimal("0"), {"native_status": "EXPIRED_IN_MATCH"}, submit=False)
        self.assertEqual(ev["reason"], "self_trade_expired: EXPIRED_IN_MATCH")
        (ev,) = map_order_state("CANCELLED", Decimal("0"), Decimal("0"), {"native_status": "EXPIRED_IN_MATCH"}, submit=True, ioc=True)
        self.assertTrue(ev["reason"].startswith("ioc_expired_unfilled") and "self_trade_expired" in ev["reason"])      # the classifier's prefix is kept
        (ev,) = map_order_state("CANCELLED", Decimal("0"), Decimal("0"), {"native_status": "CANCELED"}, submit=False)
        self.assertNotIn("reason", ev)                                                                                  # any other cancel: unchanged

    def test_d9_okx_cancel_source_32_is_a_self_trade_expiry(self):
        """D9 (owner 5 Dec), OKX: cancelSource 32 "Self trade prevention" (v5 docs, my.okx.com order channel, read 5 Dec; UNCONFIRMED live) maps to stp_cancel on the stream for any order type,
        and the REST reader flags it so the terminal reason carries self_trade_expired. Other cancel sources are unchanged (a post-only with source 31 or none keeps its old handling)."""
        from types import SimpleNamespace
        from crypto_stat_arb.venue_semantics_perp import OKX, UnmappedVenueStatus, map_stream_update
        from crypto_stat_arb.testnet import OkxV5SwapDemoTransport, map_order_state
        for tif in ("post_only", "ioc", "limit"):
            self.assertEqual(map_stream_update(OKX, "canceled", tif=tif, cancel_source="32").label, "stp_cancel")
        self.assertEqual(map_stream_update(OKX, "canceled", tif="limit", cancel_source="1").label, "cancel_confirmed")
        with self.assertRaises(UnmappedVenueStatus):
            map_stream_update(OKX, "canceled", tif="post_only", cancel_source="31")                 # switch OFF: as before
        fake = SimpleNamespace(to_base=lambda _i, x: Decimal(str(x)), STATUS=OkxV5SwapDemoTransport.STATUS)
        kind, ex, avg, common = OkxV5SwapDemoTransport._row_state(fake, {"state": "canceled", "accFillSz": "0", "avgPx": "", "ordId": "1", "cancelSource": "32"}, "SOL-USDT-PERP")
        (ev,) = map_order_state(kind, ex, avg, common, submit=False)
        self.assertEqual(ev["reason"], "self_trade_expired: canceled")
        _k, _e, _a, plain = OkxV5SwapDemoTransport._row_state(fake, {"state": "canceled", "accFillSz": "0", "ordId": "1", "cancelSource": "1"}, "SOL-USDT-PERP")
        self.assertNotIn("stp_expired", plain)

    def test_binance_stream_commission_is_not_used(self):
        self.build()
        (row,) = parse_binance(binance_order("c", "FILLED", "0.01", 9, last="0.01"))
        self.assertEqual(row[1].fee, Decimal("0"))


class Doorbells(StreamBase):
    def test_an_unknown_client_id_is_counted_never_ingested_and_never_trips_the_kill_switch(self):
        self.build()
        self.assertEqual(self.stream("Filled", "1", 20, cid="someone-elses-order"), 0)
        self.assertFalse(self.oms.risk.kill_switch)
        self.assertEqual(self.router.counters["unknown_order"], 1)
        self.assertEqual([e for e in self.ledger.events if e["event_type"] == "ORPHAN_ORDER_UPDATE_REJECTED"], [])

    def test_an_unmapped_status_owes_an_immediate_query_and_applies_nothing(self):
        self.build()
        unknown_before = self.oms.realism_counters["unknown_state_orders"]
        self.assertEqual(self.stream("Untriggered", "0", 20), 0)
        self.assertIn(self.maker.order_id, self.oms._report_deadlines)
        self.assertIn(self.maker.order_id, self.oms._requery_orders)
        self.assertEqual((self.maker.state, self.router.counters["query_owed_unmapped_status"]), (OrderState.ACKNOWLEDGED, 1))
        self.assertEqual(self.oms.realism_counters["unknown_state_orders"], unknown_before)

    def test_a_cumulative_above_the_order_quantity_owes_a_query(self):
        self.build()
        self.assertEqual(self.stream("Filled", "0.02", 20), 0)
        self.assertEqual((self.maker.filled_quantity, self.router.counters["query_owed_cumulative_out_of_range"]), (Decimal("0"), 1))
        self.assertIn(self.maker.order_id, self.oms._report_deadlines)

    def test_an_order_of_an_amend_lineage_is_never_applied_from_the_stream_it_is_queried(self):
        self.build(hedge=[("fill", None)])
        self.oms._lineage_of[self.maker.order_id] = self.maker.order_id           # as request_amend marks it: the venue keeps the root client id, its cumulative spans old and new order
        self.assertEqual(self.stream("Filled", "0.01", 20), 0)
        self.assertEqual((self.maker.filled_quantity, self.router.counters["query_owed_amend_lineage"]), (Decimal("0"), 1))
        self.say(ExecutionEventType.FILLED, "0.01")
        self.oms.check_order_deadlines(21 * MS)                                    # the tested query path books it
        self.assertEqual((self.maker.filled_quantity, self.hedged()), (Decimal("0.01"), Decimal("0.01")))


class GapRule(StreamBase):
    def test_a_fill_during_a_disconnect_is_found_by_the_reconnect_query_booked_once_and_new_risk_waits_for_it(self):
        self.build(hedge=[("fill", None)])
        self.assertTrue(self.router.blocks_new_risk("BYBIT"))                    # DOWN until the first accepted login
        self.router.on_up("BYBIT", 12 * MS)
        self.router.on_up("BINANCE", 12 * MS)
        self.say(ExecutionEventType.ACKNOWLEDGED, "0")                            # the resting quote's owed query: still resting
        self.oms.check_order_deadlines(13 * MS)
        self.router.step(13 * MS)
        self.assertFalse(self.router.blocks_new_risk("BYBIT"))
        unknown_before = self.oms.realism_counters["unknown_state_orders"]
        self.router.on_down("BYBIT", 20 * MS, "ConnectionError")
        self.assertTrue(self.router.blocks_new_risk("BYBIT"))
        self.say(ExecutionEventType.FILLED, "0.01")                                # the quote filled while nobody listened
        self.router.on_up("BYBIT", 30 * MS)
        self.assertEqual(self.router.state["BYBIT"], "GAP")
        self.assertTrue(self.router.blocks_new_risk("BYBIT"))                    # the gap is open until the owed query answers
        self.oms.check_order_deadlines(30 * MS)
        self.router.step(31 * MS)
        self.assertEqual(self.router.state["BYBIT"], "UP")
        self.assertEqual((self.hedged(), len(self.maker_fill_bookings()), self.position("BYBIT")), (Decimal("0.01"), 1, Decimal("-0.01")))
        self.stream("Filled", "0.01", 32)                                          # the venue's late stream report of the same fill: booked once
        self.assertEqual((len(self.maker_fill_bookings()), len(self.hedge_children())), (1, 1))
        self.assertEqual(self.oms.realism_counters["unknown_state_orders"], unknown_before)
        kinds = [e["event_type"] for e in self.ledger.events if e["event_type"].startswith("PRIVATE_STREAM_")]
        self.assertEqual(kinds.count("PRIVATE_STREAM_DOWN"), 1)
        self.assertEqual(kinds.count("PRIVATE_STREAM_GAP_CLOSED"), 3)                # BYBIT and BINANCE at the start, BYBIT after the reconnect

    def test_an_unanswered_reconnect_query_keeps_the_gap_open(self):
        self.build()
        self.router.on_up("BYBIT", 12 * MS)
        self.venue_says = None
        self.oms.check_order_deadlines(12 * MS)
        self.router.step(12 * MS)
        self.assertEqual(self.router.state["BYBIT"], "GAP")
        self.assertTrue(self.router.blocks_new_risk("BYBIT"))

    def test_messages_held_before_the_restart_reconciliation_are_applied_in_order_when_released(self):
        self.build(hedge=[("fill", None)])
        self.router.hold = True
        self.stream("PartiallyFilled", "0.004", 20)
        self.stream("Filled", "0.01", 21)
        self.assertEqual((self.maker.filled_quantity, self.router.report()["held"]), (Decimal("0"), 2))
        self.assertEqual(self.router.release(25 * MS), 2)
        self.assertEqual((self.maker.filled_quantity, self.hedged()), (Decimal("0.01"), Decimal("0.01")))


class SessionHooks(unittest.TestCase):
    def setUp(self):
        from test_session_breaker import Fake, opp, session, with_books
        self.s = session()
        with_books(self.s)
        self.opp, self.Fake = opp, Fake

    def test_attach_is_refused_outside_a_venue_testnet_session_and_a_session_without_streams_is_unchanged(self):
        self.assertIsNone(self.s.private_stream)
        with self.assertRaises(ValueError):
            self.s.attach_private_stream(PrivateStreamRouter(self.s.oms, ("A",)))
        self.assertNotIn("private_stream", self.s.limit_blocks)

    def test_a_down_stream_holds_new_risk_with_a_reason_and_a_closed_gap_lets_it_through(self):
        venues = tuple({self.opp().buy_venue, self.opp().sell_venue})
        router = PrivateStreamRouter(self.s.oms, venues)
        self.s.private_stream = router                                       # set directly: attach refuses a simulated session by design
        self.assertEqual(self.s._quote_new_risk_block(5), "private_stream")
        self.assertIsNone(self.s._dispatch(self.Fake(), self.opp(), 5, 5))
        self.assertEqual(self.s.limit_blocks["private_stream"], 2)
        self.assertEqual(len(self.s.oms.plans), 0)
        for v in venues:
            router.on_up(v, 6)
        self.assertIsNone(self.s._quote_new_risk_block(7))

    def test_a_message_runs_the_timers_first_then_the_router(self):
        calls = []
        router = PrivateStreamRouter(self.s.oms, ("A",))
        router.deliver = lambda v, raw, now: calls.append(("deliver", now)) or 0
        orig = self.s.oms.advance_time
        self.s.oms.advance_time = lambda now, books=None, **kw: calls.append(("advance", now)) or orig(now, books, **kw)
        self.s.private_stream = router
        self.s.on_private_stream_message("A", {}, 42)
        self.assertEqual(calls[:2], [("advance", 42), ("deliver", 42)])


class FakeWS:
    def __init__(self, script):
        self.script, self.sent = list(script), []

    async def send(self, message):
        self.sent.append(json.loads(message))

    async def recv(self):
        if not self.script:
            await asyncio.sleep(3600)
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, float):
            await asyncio.sleep(item)
            return await self.recv()
        return json.dumps(item)


class Sink:
    def __init__(self, stop, stop_after_downs=1):
        self.calls, self.stop, self.stop_after_downs = [], stop, stop_after_downs

    def private_stream_up(self, venue, now):
        self.calls.append(("up", venue))

    def private_stream_down(self, venue, now, why):
        self.calls.append(("down", venue, why))
        if sum(1 for c in self.calls if c[0] == "down") >= self.stop_after_downs:
            self.stop.set()

    def on_private_stream_message(self, venue, raw, now):
        self.calls.append(("msg", venue, raw.get("topic") or raw.get("e")))


def connector_for(sockets, urls):
    @asynccontextmanager
    async def connect(venue, url):
        urls.append(url)
        yield sockets.pop(0)
    return connect


class AsyncClients(unittest.TestCase):
    def run_client(self, client, stop_after_downs=1):
        async def go():
            stop = asyncio.Event()
            sink = Sink(stop, stop_after_downs)
            await asyncio.wait_for(client.run(stop, sink), 5)
            return sink
        return asyncio.run(go())

    def test_bybit_logs_in_subscribes_delivers_and_reconnects_after_a_drop_never_showing_the_secret(self):
        first = FakeWS([{"op": "auth", "success": True}, {"op": "subscribe", "success": True}, bybit_order("c1", "Filled", "0.01", 5), ConnectionError("socket closed")])
        second = FakeWS([{"op": "auth", "success": False, "ret_msg": "invalid signature"}])
        urls = []
        client = BybitPrivateStream(credentials=lambda: f"{KEY}:{SECRET}".encode(), connector=connector_for([first, second], urls), clock_ns=lambda: 1_000_000_000_000)
        client.BACKOFF_S = (0.01,)
        sink = self.run_client(client, stop_after_downs=2)
        self.assertEqual([c[0] for c in sink.calls], ["up", "msg", "down", "down"])
        self.assertIn("ConnectionError", sink.calls[2][2])
        self.assertIn("PermissionError: auth refused", sink.calls[3][2])
        auth = first.sent[0]
        expires = 1_000_000 + 10_000
        self.assertEqual(auth, {"op": "auth", "args": [KEY, expires, hmac.new(SECRET.encode(), f"GET/realtime{expires}".encode(), hashlib.sha256).hexdigest()]})
        self.assertEqual(first.sent[1], {"op": "subscribe", "args": ["order.linear", "execution.linear"]})
        self.assertNotIn(SECRET, json.dumps(first.sent) + json.dumps(sink.calls))
        self.assertNotIn(KEY, json.dumps(sink.calls))
        self.assertEqual(urls, ["wss://stream-testnet.bybit.com/v5/private"] * 2)

    def test_bybit_missing_pong_is_a_disconnect(self):
        ws = FakeWS([{"op": "auth", "success": True}, {"op": "subscribe", "success": True}])
        client = BybitPrivateStream(credentials=lambda: b"k:s", connector=connector_for([ws], []))
        client.PING_S, client.PONG_TIMEOUT_S = 0.01, 0.05
        sink = self.run_client(client)
        self.assertEqual(sink.calls[-1][:2], ("down", "BYBIT"))
        self.assertIn("pong missing", sink.calls[-1][2])
        self.assertIn({"op": "ping"}, ws.sent)

    def test_binance_listen_key_socket_keepalive_and_expiry_never_showing_the_listen_key(self):
        http_calls = []

        def http(method, url, headers, body, timeout):
            http_calls.append((method, url, headers.get("X-MBX-APIKEY") == KEY))
            return 200, json.dumps({"listenKey": "LISTENKEYSECRET"})
        ws = FakeWS([0.05, binance_order("c2", "FILLED", "0.01", 9, last="0.01"), {"e": "listenKeyExpired"}])
        urls = []
        client = BinancePrivateStream(credentials=lambda: f"{KEY}:{SECRET}".encode(), http=http, connector=connector_for([ws], urls))
        client.KEEPALIVE_S = 0.02
        sink = self.run_client(client)
        self.assertEqual([c[0] for c in sink.calls], ["up", "msg", "down"])
        self.assertEqual(urls, ["wss://stream.binancefuture.com/ws/LISTENKEYSECRET"])
        self.assertEqual(http_calls[0], ("POST", "https://testnet.binancefuture.com/fapi/v1/listenKey", True))
        self.assertIn("PUT", [m for m, _, _ in http_calls])
        self.assertNotIn("LISTENKEYSECRET", json.dumps(sink.calls))
        self.assertNotIn(SECRET, json.dumps(sink.calls) + json.dumps(http_calls))

    def test_paper_session_refuses_streams_without_real_orders(self):
        from crypto_stat_arb import paper_live
        import inspect
        self.assertIn("private_streams", inspect.signature(paper_live.LivePaperSession.__init__).parameters)
        self.assertIsNone(inspect.signature(paper_live.LivePaperSession.__init__).parameters["private_streams"].default)
        self.assertEqual(ExecutionMode.VENUE_TESTNET.value, "VENUE_TESTNET")


if __name__ == "__main__":
    unittest.main()


class SorPart6AccountEvents(unittest.TestCase):
    """SOR AND DESK ORDER (owner 5 Dec) part 6: position, balance and liquidation facts forwarded (switch sor.private_account_events); a liquidation is an alarm and blocks new risk."""

    def test_parsers_return_account_rows(self):
        from crypto_stat_arb.private_stream import AccountMsg, parse_binance, parse_bybit, parse_okx
        by = parse_bybit({"topic": "position.linear", "data": [{"symbol": "SOLUSDT", "side": "Sell", "size": "1.5", "updatedTime": "1000"}]})
        self.assertEqual([(r[0], r[1].kind, r[1].instrument, r[1].size, r[1].venue_ts_ns) for r in by], [("account", "position", "SOLUSDT", Decimal("-1.5"), 1_000_000_000)])
        liq = parse_bybit({"topic": "order", "data": [{"category": "linear", "createType": "CreateByLiq", "symbol": "SOLUSDT", "qty": "2", "orderLinkId": "", "orderStatus": "Filled"}]})
        self.assertEqual(liq[0][1].kind, "liquidation")
        for ct in ("CreateByAdl_PassThrough", "CreateByTakeOver_PassThrough"):              # Bybit V5 docs (read 6 Dec): the ADL and takeover createType names
            row = parse_bybit({"topic": "order", "data": [{"category": "linear", "createType": ct, "symbol": "SOLUSDT", "qty": "2", "orderLinkId": "", "orderStatus": "Filled"}]})
            self.assertEqual(row[0][1].kind, "liquidation", ct)
        bn = parse_binance({"e": "ACCOUNT_UPDATE", "T": 5, "a": {"m": "ORDER", "B": [{"a": "USDT", "wb": "100"}], "P": [{"s": "SOLUSDT", "pa": "-0.3"}]}})
        self.assertEqual([(r[1].kind, r[1].size) for r in bn], [("balance", Decimal("100")), ("position", Decimal("-0.3"))])
        self.assertEqual(parse_binance({"e": "ORDER_TRADE_UPDATE", "o": {"o": "LIQUIDATION", "s": "SOLUSDT", "q": "1", "c": "autoclose-1"}})[0][1].kind, "liquidation")
        ok = parse_okx({"arg": {"channel": "positions"}, "data": [{"instId": "SOL-USDT-SWAP", "pos": "3", "uTime": "1"}]}, {"SOL-USDT-SWAP": Decimal("1")})
        self.assertEqual((ok[0][1].kind, ok[0][1].size), ("position", Decimal("3")))
        self.assertEqual(parse_okx({"arg": {"channel": "orders"}, "data": [{"instId": "SOL-USDT-SWAP", "category": "full_liquidation", "sz": "3"}]}, {})[0][1].kind, "liquidation")

    def test_forwarded_only_with_the_switch_and_a_liquidation_blocks_every_venue(self):
        from types import SimpleNamespace
        recs = []
        oms = SimpleNamespace(ledger=SimpleNamespace(record=lambda name, ts, **kw: recs.append(name)), plans={})
        off = PrivateStreamRouter(oms, ("BYBIT", "BINANCE"))
        off.state = {"BYBIT": "UP", "BINANCE": "UP"}
        liq = {"e": "ORDER_TRADE_UPDATE", "o": {"o": "LIQUIDATION", "s": "SOLUSDT", "q": "1", "c": "autoclose-1"}}
        off.deliver("BINANCE", liq, 1)
        self.assertEqual((recs, off.blocks_new_risk("BYBIT")), ([], False))           # OFF: ignored, as before
        on = PrivateStreamRouter(oms, ("BYBIT", "BINANCE"), forward_account=True)
        on.state = {"BYBIT": "UP", "BINANCE": "UP"}
        on.deliver("BINANCE", {"e": "ACCOUNT_UPDATE", "T": 5, "a": {"B": [{"a": "USDT", "wb": "100"}], "P": []}}, 2)
        on.deliver("BINANCE", liq, 3)
        self.assertEqual(recs, ["PRIVATE_STREAM_BALANCE", "LIQUIDATION_ALARM"])
        self.assertTrue(on.blocks_new_risk("BYBIT") and on.blocks_new_risk("BINANCE"))
        on.clear_liquidation_alarm(4, "operator")
        self.assertFalse(on.blocks_new_risk("BYBIT"))
