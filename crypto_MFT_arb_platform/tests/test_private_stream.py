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

from test_fill_triggered import MS, Base, at_pinned_hedge_settings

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


# ---- 12 Dec C3 (concurrency order): oms.order_gateway --------------------------------------------------------------------------------------------------------------------------------------------
class _Loop:
    """The event loop's two posting calls, run by hand: what a worker posts waits here until the test lets the loop turn."""
    def __init__(self):
        self.ready = []

    def call_soon(self, f, *a):
        self.ready.append((f, a))

    call_soon_threadsafe = call_soon

    def turn(self):
        while self.ready:
            f, a = self.ready.pop(0)
            f(*a)


class _Lane:
    """A lane's worker, run by hand: a request handed to it is OUT until the test answers it."""
    def __init__(self):
        self.out = []

    def submit(self, f, *a):
        self.out.append((f, a))

    def shutdown(self, **kw):
        self.out.clear()


class GatewayBase(StreamBase):
    """The OMS over the real testnet adapter (its transport is a script: nothing leaves the process) with the order gateway on. Every answer comes when the test says so."""
    def start(self, *, store=None, query=None, gate=False):
        from crypto_stat_arb.execution import DispatchPolicy, StrategyDirectedRouter
        from crypto_stat_arb.ledger import Ledger
        from crypto_stat_arb.oms import OMS
        from crypto_stat_arb.testnet import TestnetVenueAdapter
        from test_fill_triggered import books
        from test_oms import instrument_master, risk
        self.now, self.wire, self.answers = 10 * MS, [], {}
        self.ledger, self.books = Ledger(), books()

        def transport(payload):
            what = self.answers.get((payload["action"], payload["order_id"])) or self.answers.get(payload["action"])
            self.wire.append((payload["action"], payload["venue"], payload["order_id"]))
            if isinstance(what, Exception):
                raise what
            if what is not None:
                return [dict(x) for x in what]
            if payload["action"] == "SUBMIT" and payload["time_in_force"] != "GTC":
                return [{"event_type": "FILLED", "cumulative_filled_quantity": payload["quantity"], "last_fill_quantity": payload["quantity"], "average_price": "60000"}]
            return [{"event_type": {"SUBMIT": "ACKNOWLEDGED", "CANCEL": "CANCELLED", "REPLACE": "REPLACED", "QUERY": "ACKNOWLEDGED"}[payload["action"]]}]

        self.adapters = {v: TestnetVenueAdapter(v, transport, clock_ns=lambda: self.now) for v in ("BYBIT", "BINANCE")}
        self.oms = OMS(instrument_master(), risk(), self.ledger, router=StrategyDirectedRouter(instrument_master(), adapters=self.adapters), dispatch_policy=DispatchPolicy.FILL_TRIGGERED,
                       plan_store=store)
        self.oms.restart_reconcile_gate = gate
        self.loop = _Loop()
        self.oms.router.start_gateway(self.loop, lambda: self.now, self._wake)
        self.lanes = {}
        for key, lane in self.oms.router.gateway["lanes"].items():
            lane["pool"].shutdown()
            self.lanes[key] = lane["pool"] = _Lane()
        self.router = PrivateStreamRouter(self.oms, ("BYBIT", "BINANCE"))
        return self

    def _wake(self, now):
        self.oms.gateway_answered(now)
        self.oms.advance_time(now, self.books)

    def quote(self, oid="op-1", maker="BYBIT"):
        from dataclasses import replace
        from test_oms import opportunity
        plan = self.oms.execute(replace(opportunity(), opportunity_id=oid, observed_ts_ns=self.now), self.books, maker_venue=maker)
        return plan, plan.children[0]

    def out(self, venue, lane):
        """What the lane has on the wire now: (action, order id) or None."""
        busy = self.oms.router.gateway["lanes"][(venue, lane)]["busy"]
        return None if busy is None else (busy["kind"], busy["order_id"] if busy["kind"] == "QUERY" else busy["request"].order_id)

    def answer(self, venue, lane, ms=1):
        self.now += ms * MS
        f, a = self.lanes[(venue, lane)].out.pop(0)
        f(*a)
        self.loop.turn()

    def fill(self, order, cum="0.01", status="Filled", ms=1):
        self.now += ms * MS
        n = self.router.deliver("BYBIT", bybit_order(order.order_id, status, cum, self.now // MS), self.now)
        self.oms.advance_time(self.now, self.books)
        return n

    def hedges(self, plan):
        return [o for o in plan.children if o.order_role == "HEDGE"]

    def fills_of(self, order):
        return [e for e in self.ledger.events if e["event_type"] == "FILL" and e.get("order_id") == order.order_id]

    def sent(self, action, venue=None):
        return [x for x in self.wire if x[0] == action and venue in (None, x[1])]

    def resting(self, oid="op-1", maker="BYBIT"):
        plan, order = self.quote(oid, maker)
        self.answer(maker, "quote")
        self.assertEqual(order.state, OrderState.ACKNOWLEDGED)
        return plan, order


class RecordsAfterTheSendWithTheGateway(GatewayBase):
    """31 Dec (order F16a; oms.hedge_records_after_send, OFF). Python runs one thread at a time: records written straight after the hand-over kept the gateway's worker from sending (measured: 3 ms). So the
    loop first waits until the worker has the request, for a bounded time."""

    def prepared(self, on):
        from dataclasses import replace
        self.start()
        self.oms.hedge_policy = replace(self.oms.hedge_policy, full_book_cost="record")
        self.oms.residual_policy = replace(self.oms.residual_policy, hedge_records_after_send=on)
        plan, maker = self.resting()
        self.at_record = []
        self.oms.depth_gap_of = lambda *a: self.at_record.append(len(self.sent("SUBMIT", "BINANCE")))      # called while the cost record is made
        return plan, maker

    def test_the_worker_sends_before_the_records_are_written(self):
        from concurrent.futures import ThreadPoolExecutor
        for on, want in ((False, [0]), (True, [1])):
            plan, maker = self.prepared(on)
            pool = ThreadPoolExecutor(max_workers=1)
            self.addCleanup(pool.shutdown)
            self.oms.router.WORKER_START_S = 5.0                                      # a loaded machine may start it late: the order of things is tested here, the bound in the next test
            pool.submit(int).result()                                                 # the thread runs already, as in a session (starting one gives the turn away by itself)
            self.oms.router.gateway["lanes"][("BINANCE", "reserved")]["pool"] = pool
            self.fill(maker)
            pool.shutdown()
            self.assertEqual(self.at_record, want)
            self.loop.turn()
            self.assertEqual(plan.state, PlanState.CLOSED)

    def test_a_worker_that_does_not_start_delays_the_records_by_a_bounded_time_and_a_hedge_that_must_queue_by_none(self):
        import time
        plan, maker = self.prepared(True)
        t0 = time.perf_counter()
        self.fill(maker)                                                              # the scripted lane never starts the request
        self.assertLess(time.perf_counter() - t0, 1.0)
        self.assertEqual(self.at_record, [0])
        waited = []
        real = self.oms.router.wait_for_worker
        self.oms.router.wait_for_worker = lambda order_id: waited.append(real(order_id))
        plan2, maker2 = self.quote("op-2")
        self.answer("BYBIT", "quote")
        self.fill(maker2)                                                             # its hedge waits behind the first one: nothing is at a worker yet
        self.assertEqual(waited, [None])
        self.answer("BINANCE", "reserved")
        self.answer("BINANCE", "reserved")
        self.assertEqual((plan.state, plan2.state, len(self.at_record)), (PlanState.CLOSED, PlanState.CLOSED, 2))


class OrderGateway(GatewayBase):
    def test_a_fill_while_a_quote_request_is_in_flight_on_the_hedges_own_venue_is_hedged_without_waiting(self):
        self.start()
        plan, maker = self.resting()
        self.quote("op-2", maker="BINANCE")                                          # another quote's request is out on BINANCE, the hedge's venue
        self.quote("op-3", maker="BYBIT")                                            # and one on BYBIT, where the fill happens
        self.assertEqual((self.out("BINANCE", "quote")[0], self.out("BYBIT", "quote")[0]), ("SUBMIT", "SUBMIT"))
        self.assertEqual(self.fill(maker), 1)
        (hedge,) = self.hedges(plan)
        self.assertEqual(self.out("BINANCE", "reserved"), ("SUBMIT", hedge.order_id))      # on the wire in the same turn, on its own connection; neither quote has been answered
        self.assertEqual((self.out("BINANCE", "quote")[0], self.out("BYBIT", "quote")[0]), ("SUBMIT", "SUBMIT"))
        self.answer("BINANCE", "reserved")
        self.assertEqual((hedge.state, plan.state), (OrderState.FILLED, PlanState.CLOSED))

    def test_a_fill_while_the_quotes_own_cancel_is_in_flight_is_hedged_at_once_and_the_late_cancel_reply_changes_nothing(self):
        self.start()
        plan, maker = self.resting()
        self.assertTrue(self.oms.withdraw_quote(maker.order_id, self.now, "test"))
        self.assertEqual(self.out("BYBIT", "reserved")[0], "CANCEL")
        self.fill(maker)
        (hedge,) = self.hedges(plan)
        self.assertEqual(self.out("BINANCE", "reserved"), ("SUBMIT", hedge.order_id))
        self.answer("BINANCE", "reserved")
        self.answers["CANCEL"] = [{"event_type": "REJECTED", "reason": "order not exists or too late to cancel"}]
        self.answer("BYBIT", "reserved")
        self.assertEqual((maker.state, maker.filled_quantity, len(self.fills_of(maker)), len(self.hedges(plan))), (OrderState.FILLED, Decimal("0.01"), 1, 1))
        self.assertEqual(plan.state, PlanState.CLOSED)

    def test_a_fill_report_before_the_acknowledgement_is_booked_and_hedged_once(self):
        self.start()
        plan, maker = self.quote()
        self.assertEqual(maker.state, OrderState.SENT)
        self.fill(maker)                                                              # the stream speaks before the submit's own answer
        (hedge,) = self.hedges(plan)
        self.assertEqual(self.out("BINANCE", "reserved"), ("SUBMIT", hedge.order_id))
        self.answers[("SUBMIT", maker.order_id)] = [{"event_type": "FILLED", "cumulative_filled_quantity": "0.01", "last_fill_quantity": "0.01", "average_price": "60060"}]
        self.answer("BYBIT", "quote")                                                # the late answer tells the same fill again
        self.answer("BINANCE", "reserved")
        self.assertEqual((len(self.fills_of(maker)), len(self.hedges(plan)), len(self.fills_of(hedge)), plan.state), (1, 1, 1, PlanState.CLOSED))

    def test_an_amend_reply_for_a_filled_order_the_fill_waits_for_the_amend_and_one_query_then_is_hedged_once(self):
        """The known limit, stated: the venue keeps the root client id across an amend, so the stream's report of an amended order is not applied (rule of 23 Nov): the order is queried. The query
        names the same order as the amend, so it goes out only when the amend has answered."""
        self.start()
        self.oms.amend_enabled = True
        plan, maker = self.resting()
        self.assertEqual(self.oms.request_amend(maker.order_id, Decimal("60070.0"), self.now), "REQUESTED")
        self.assertEqual(self.out("BYBIT", "quote")[0], "REPLACE")
        self.assertEqual(self.fill(maker), 0)
        self.assertEqual((self.hedges(plan), self.out("BYBIT", "reserved")), ([], None))            # owed, not sent: one request per order id at a time
        self.answers["REPLACE"] = [{"event_type": "REJECTED", "reason": "order not exists or too late to replace"}]
        self.answers["QUERY"] = [{"event_type": "FILLED", "cumulative_filled_quantity": "0.01", "average_price": "60060"}]
        self.answer("BYBIT", "quote")
        self.assertEqual(self.out("BYBIT", "reserved"), ("QUERY", maker.order_id))
        self.answer("BYBIT", "reserved")
        (hedge,) = self.hedges(plan)
        self.assertEqual(self.out("BINANCE", "reserved"), ("SUBMIT", hedge.order_id))
        self.answer("BINANCE", "reserved")
        self.assertEqual((len(self.fills_of(maker)), hedge.quantity, plan.state), (1, Decimal("0.01"), PlanState.CLOSED))

    def test_a_fill_reported_just_before_the_amend_is_confirmed_is_asked_at_once_and_not_at_the_next_deadline(self):
        """Found 13 Dec in the bursts (two hedges of 530 and 555 ms): the fill report came while the amend was out, the amend was then confirmed, and the replacement was only asked 500 ms later; the
        question for the old order went out first and its answer was for a closed order."""
        self.start()
        self.oms.amend_enabled = True
        plan, maker = self.resting()
        self.assertEqual(self.oms.request_amend(maker.order_id, Decimal("60070.0"), self.now), "REQUESTED")
        self.assertEqual(self.fill(maker), 0)
        self.answers["QUERY"] = [{"event_type": "FILLED", "cumulative_filled_quantity": "0.01", "average_price": "60070"}]
        self.answers["REPLACE"] = [{"event_type": "REPLACED"}, {"event_type": "ACKNOWLEDGED"}]      # as the Bybit transport answers a confirmed amend
        self.answer("BYBIT", "quote")                                                # the amend is confirmed: the fill belongs to the replacement
        new = next(o for o in plan.children if o.replaces_order_id == maker.order_id)
        self.assertEqual(self.out("BYBIT", "reserved"), ("QUERY", new.order_id))     # in the same turn, and nothing is asked about the old order
        self.answer("BYBIT", "reserved")
        (hedge,) = self.hedges(plan)
        self.assertEqual(self.out("BINANCE", "reserved"), ("SUBMIT", hedge.order_id))
        self.answer("BINANCE", "reserved")
        self.assertEqual((len(self.fills_of(new)), len(self.sent("QUERY")), hedge.quantity, plan.state), (1, 1, Decimal("0.01"), PlanState.CLOSED))

    def test_a_fill_message_while_an_older_question_is_out_is_asked_again_and_not_settled_by_the_old_answer(self):
        """Found 13 Dec in the Tokyo bursts (one hedge of 1.4 s): a question about the quote was out, the quote filled, the fill message was owed a question, and the older question's answer ("still
        resting, nothing filled") settled it. A question that was asked before the message cannot answer it."""
        self.start()
        self.oms.amend_enabled = True
        plan, maker = self.resting()
        self.oms.request_amend(maker.order_id, Decimal("60070.0"), self.now)
        self.answers["REPLACE"] = [{"event_type": "REPLACED"}, {"event_type": "ACKNOWLEDGED"}]
        self.answer("BYBIT", "quote")
        new = next(o for o in plan.children if o.replaces_order_id == maker.order_id)
        self.oms.owe_venue_query(new, self.now)
        self.oms.advance_time(self.now, self.books)
        self.assertEqual(self.out("BYBIT", "reserved"), ("QUERY", new.order_id))
        self.assertEqual(self.fill(maker), 0)                                         # the venue names the first order: not applied, asked
        self.answers["QUERY"] = [{"event_type": "ACKNOWLEDGED"}]                      # this answer left the venue before the fill
        self.answer("BYBIT", "reserved")
        self.assertEqual(self.hedges(plan), [])
        self.assertEqual(self.out("BYBIT", "reserved"), ("QUERY", new.order_id))      # asked again in the same turn
        self.answers["QUERY"] = [{"event_type": "FILLED", "cumulative_filled_quantity": "0.01", "average_price": "60070"}]
        self.answer("BYBIT", "reserved")
        (hedge,) = self.hedges(plan)
        self.assertEqual(self.out("BINANCE", "reserved"), ("SUBMIT", hedge.order_id))
        self.answer("BINANCE", "reserved")
        self.assertEqual((len(self.fills_of(new)), len(self.sent("QUERY")), plan.state), (1, 2, PlanState.CLOSED))

    def test_a_message_that_comes_while_the_question_still_waits_to_be_sent_is_answered_by_it(self):
        self.start()
        _, other = self.resting()
        plan, maker = self.resting("op-2")
        self.oms.owe_venue_query(other, self.now)
        self.oms.advance_time(self.now, self.books)
        self.assertEqual(self.out("BYBIT", "reserved"), ("QUERY", other.order_id))
        self.oms.owe_venue_query(maker, self.now)
        self.oms.advance_time(self.now, self.books)                                   # queued behind the other question, not sent
        self.oms.owe_venue_query(maker, self.now)
        self.answer("BYBIT", "reserved")
        self.assertEqual(self.out("BYBIT", "reserved"), ("QUERY", maker.order_id))
        self.answer("BYBIT", "reserved")
        self.oms.advance_time(self.now + MS, self.books)
        self.assertEqual((len(self.sent("QUERY")), self.out("BYBIT", "reserved")), (2, None))      # one question per order

    def test_the_kill_switch_with_requests_queued_drops_the_waiting_quote_and_still_sends_the_hedge(self):
        self.start()
        plan, maker = self.resting()
        self.quote("op-2")
        _, waiting = self.quote("op-3")                                              # behind op-2 on BYBIT's quote connection
        self.assertEqual(waiting.state, OrderState.SENT)
        self.fill(maker)
        self.oms.risk.activate_kill_switch(now_ns=self.now, reason="test", source="TEST", ledger=self.ledger)
        (hedge,) = self.hedges(plan)
        self.answer("BYBIT", "quote")
        self.assertEqual([x for x in self.wire if x[2] == waiting.order_id], [])       # never sent
        self.assertEqual((waiting.state, self.oms.expired_at_release[-1]["reason"]), (OrderState.REJECTED, "kill_switch_active"))
        self.answer("BINANCE", "reserved")
        self.assertEqual(hedge.state, OrderState.FILLED)

    def test_a_restart_with_requests_queued_and_in_flight_sends_nothing_again(self):
        import tempfile
        from pathlib import Path
        from crypto_stat_arb.plan_store import ParentPlanStore
        with tempfile.TemporaryDirectory() as d:
            store = ParentPlanStore(Path(d) / "p.sqlite")
            self.start(store=store)
            p1, out = self.quote("op-1")
            p2, queued = self.quote("op-2")
            self.assertEqual((self.out("BYBIT", "quote"), len(self.lanes[("BYBIT", "quote")].out)), (("SUBMIT", out.order_id), 1))
            self.assertEqual(self.oms.router.stop_gateway(), {"queued": 1, "in_flight": 1})     # the process ends here
            store.close()
            store = ParentPlanStore(Path(d) / "p.sqlite")
            self.start(store=store, gate=True)
            self.assertEqual(self.oms.recovered_plans, 2)                                        # both were journalled before they were queued
            self.now += 60_000 * MS
            self.oms.advance_time(self.now, self.books)
            self.assertEqual((self.wire, [k for k, v in self.lanes.items() if any(b[1][1]["kind"] != "QUERY" for b in v.out)]), ([], []))     # no order is sent again
            for p, o in ((p1, out), (p2, queued)):
                mine = next(c for c in self.oms.plans[p.parent_id].children if c.order_id == o.order_id)
                self.assertNotEqual(mine.state, OrderState.CREATED)                              # known as possibly sent: the restart asks the venue, it does not assume
            self.quote("op-3")
            self.assertIn("NEW_RISK_HELD_RESTART_RECONCILIATION", [e["event_type"] for e in self.ledger.events])
            self.assertIsNone(self.out("BYBIT", "quote"))
            store.close()

    def test_a_timeout_leaves_the_order_unknown_asks_first_and_never_sends_twice(self):
        self.start()
        plan, maker = self.resting()
        self.fill(maker)
        (hedge,) = self.hedges(plan)
        self.answers[("SUBMIT", hedge.order_id)] = TimeoutError("read timed out")
        self.answers["QUERY"] = [{"event_type": "FILLED", "cumulative_filled_quantity": "0.01", "average_price": "60000"}]
        self.answer("BINANCE", "reserved")
        self.assertNotIn(hedge.state, (OrderState.FILLED, OrderState.REJECTED))
        for _ in range(400):
            self.now += 10 * MS
            self.oms.advance_time(self.now, self.books)
            if self.out("BINANCE", "reserved"):
                break
        self.assertEqual(self.out("BINANCE", "reserved"), ("QUERY", hedge.order_id))
        self.answer("BINANCE", "reserved")
        self.assertEqual((hedge.state, plan.state, len(self.sent("SUBMIT", "BINANCE")), len(self.hedges(plan))), (OrderState.FILLED, PlanState.CLOSED, 1, 1))

    def test_the_same_request_asked_twice_while_it_waits_is_suppressed_and_marked_pending_before_it_can_leave(self):
        self.start()
        r = self.oms.router
        seen = []
        lane = self.lanes[("BYBIT", "quote")]
        lane.submit = lambda f, *a: (seen.append(dict(r._pending_by_idempotency)), lane.out.append((f, a)))
        self.quote("op-1")
        (item,) = r.gateway["items"]
        self.assertIn(item["request"].idempotency_key, seen[0])                       # the mark was there when the worker got the request
        before = len(r.trace)
        instr = self._instruction(item["request"])
        result = r.route_controlled(instr, self.books)
        self.assertEqual((len(r.gateway["items"]), result.callbacks), (1, ()))
        self.assertEqual([t["record_type"] for t in r.trace[before:]], ["DUPLICATE_SUPPRESSED"])

    def _instruction(self, req):
        from crypto_stat_arb.execution import MakerTakerIntent, RoutingInstruction
        return RoutingInstruction(parent_opportunity_id=req.parent_opportunity_id, parent_order_id=req.parent_order_id, order_id=req.order_id, strategy_id=req.strategy_id, instrument_id=req.instrument_id,
                                  side=req.side, quantity=req.quantity, eligible_venues=(req.venue,), order_type=req.order_type, time_in_force=req.time_in_force, price=req.price, created_ts_ns=self.now,
                                  maker_taker_intent=MakerTakerIntent.MAKER, idempotency_key=req.idempotency_key, route_priority=(req.venue,), post_only=True, reduce_only=False)

    def test_one_order_id_never_has_two_requests_out_at_once(self):
        self.start()
        self.oms.amend_enabled = True
        plan, maker = self.resting()
        self.oms.request_amend(maker.order_id, Decimal("60070.0"), self.now)
        self.oms.urgent_cancel(maker.order_id, self.now, "test")
        self.oms.owe_venue_query(maker, self.now)
        self.oms.advance_time(self.now, self.books)
        for _ in range(8):
            busy = [it for it in self.oms.router.gateway["items"] if it["sent_perf_ns"] is not None]
            ids = [x for it in busy for x in it["keys"]]
            self.assertEqual(len(ids), len(set(ids)))
            key = next((k for k, v in self.lanes.items() if v.out), None)
            if key is None:
                break
            self.answer(*key)

    def test_only_the_newest_amend_is_sent_and_a_cancel_replaces_a_waiting_amend(self):
        from dataclasses import replace
        from crypto_stat_arb.execution import OrderAction
        self.start()
        r = self.oms.router
        _, maker = self.resting()
        self.quote("op-2")                                                           # holds the quote connection
        base = self.oms.router.gateway["items"][0]["request"]
        amend = lambda n: replace(base, request_id=f"a{n}", idempotency_key=f"a{n}", order_id=f"new{n}", action=OrderAction.REPLACE, target_order_id=maker.order_id, price=base.price + n)
        for n in (1, 2):
            r._gateway_enqueue("route", amend(n), None, (), False, self.now)
        self.assertEqual([it["request"].order_id for it in r.gateway["items"] if it["kind"] == "REPLACE"], ["new2"])
        r._gateway_enqueue("route", replace(base, request_id="c", idempotency_key="c", order_id="c1", action=OrderAction.CANCEL, target_order_id=maker.order_id), None, (), False, self.now)
        self.assertEqual([it["kind"] for it in r.gateway["items"]], ["SUBMIT", "CANCEL"])
        self.assertEqual((r.gateway["counters"]["amends_superseded"], self.out("BYBIT", "reserved")), (2, ("CANCEL", "c1")))

    def test_a_quote_that_waited_is_tested_again_before_it_is_sent(self):
        self.start()
        self.quote("op-1")
        _, waiting = self.quote("op-2")
        asked = []
        self.oms.quote_retest = lambda req, now: asked.append(req.order_id) or "quote_no_longer_valid:edge"
        self.answer("BYBIT", "quote")
        self.assertEqual((asked, waiting.state), ([waiting.order_id], OrderState.REJECTED))
        self.assertEqual(len(self.sent("SUBMIT", "BYBIT")), 1)

    def test_a_hedge_goes_first_on_the_reserved_connection_and_never_on_the_quote_connection(self):
        self.start()
        pa, a = self.resting("op-1")
        pb, b = self.resting("op-2")
        self.fill(a)
        self.fill(b)                                                                 # the reserved connection is busy with the first hedge; the quote connection is free
        ha, hb = self.hedges(pa)[0], self.hedges(pb)[0]
        self.assertEqual((self.out("BINANCE", "reserved"), self.out("BINANCE", "quote")), (("SUBMIT", ha.order_id), None))
        self.oms.router.gateway["items"].insert(1, {**self.oms.router.gateway["items"][0], "kind": "CANCEL", "keys": {"other"}, "sent_perf_ns": None})        # a cancel that has waited longer
        self.answer("BINANCE", "reserved")
        self.assertEqual(self.out("BINANCE", "reserved"), ("SUBMIT", hb.order_id))
        self.oms.router.gateway["items"].pop(0)
        self.answer("BINANCE", "reserved")
        self.assertEqual((pa.state, pb.state, self.oms.router.gateway_idle()), (PlanState.CLOSED, PlanState.CLOSED, True))

    def test_a_fill_seen_while_the_submit_is_still_out_asks_the_venue_nothing_until_it_answers(self):
        self.start()
        plan, maker = self.quote()
        self.oms.owe_venue_query(maker, self.now)
        for _ in range(50):
            self.now += 100 * MS
            self.oms.advance_time(self.now, self.books)
        self.assertEqual((self.out("BYBIT", "reserved"), maker.state), (None, OrderState.SENT))

    def test_an_amend_still_waiting_or_out_is_not_called_unknown_before_its_own_answer(self):
        self.start()
        self.oms.amend_enabled = True
        _, maker = self.resting()
        self.oms.request_amend(maker.order_id, Decimal("60070.0"), self.now)
        for _ in range(50):
            self.now += 100 * MS
            self.oms.advance_time(self.now, self.books)
        self.assertEqual([e for e in self.ledger.events if e["event_type"] == "AMEND_TIMEOUT"], [])
        self.assertEqual(self.out("BYBIT", "quote")[0], "REPLACE")


class OrderGatewayParts(unittest.TestCase):
    def test_the_switch_is_off_in_every_profile_and_must_be_true_or_false(self):
        from pathlib import Path
        from crypto_stat_arb.config import order_gateway_from_profile
        from new_backtest.profiles import load_profile
        for p in sorted((Path(__file__).resolve().parents[1] / "profiles").glob("*.yaml")):
            self.assertFalse(order_gateway_from_profile(load_profile(p.stem)), p.stem)
        self.assertTrue(order_gateway_from_profile({"oms": {"order_gateway": True}}))
        with self.assertRaises(ValueError):
            order_gateway_from_profile({"oms": {"order_gateway": "yes"}})

    def test_an_adapter_that_cannot_be_split_or_a_router_with_a_latency_model_is_refused(self):
        from crypto_stat_arb.execution import StrategyDirectedRouter
        from test_fill_triggered import Venue
        from test_oms import instrument_master
        r = StrategyDirectedRouter(instrument_master(), adapters={"BYBIT": Venue("BYBIT")})
        with self.assertRaises(ValueError):
            r.start_gateway(_Loop(), lambda: 0, lambda now: None)
        r.latency_model = object()
        with self.assertRaises(ValueError):
            r.start_gateway(_Loop(), lambda: 0, lambda now: None)

    def test_each_lane_keeps_its_own_connection_and_two_lanes_overlap_in_time(self):
        """Real threads: two calls that each wait for the other finish only when both are out at once."""
        import asyncio
        import threading
        from types import SimpleNamespace
        from crypto_stat_arb.execution import StrategyDirectedRouter
        from crypto_stat_arb.testnet import PersistentHttp
        from test_oms import instrument_master
        meet, names = threading.Barrier(2), []

        def query(order_id):
            names.append(threading.current_thread().name)
            meet.wait(5)
            return None
        adapter = SimpleNamespace(prepare=None, call=None, finish=None, query_order=query)

        async def run():
            r = StrategyDirectedRouter(instrument_master(), adapters={"A": adapter, "B": adapter})
            done = asyncio.Event()
            r.start_gateway(asyncio.get_running_loop(), lambda: 1, lambda now: done.set() if len(r.gateway["answers"]) == 2 else None)
            self.assertTrue(r.query_deferred("A", "x", 1) and r.query_deferred("B", "y", 1))
            await asyncio.wait_for(done.wait(), 5)
            self.assertFalse(r.query_deferred("A", "x", 1))                               # the answer is in: query_order hands it over
            r.stop_gateway()
        asyncio.run(run())
        self.assertEqual(sorted(names), ["order-gateway-A-reserved_0", "order-gateway-B-reserved_0"])
        http, keys = PersistentHttp(), []
        http._locks = SimpleNamespace(setdefault=lambda key, v: keys.append(key) or v)
        for name in ("MainThread", "other", "order-gateway-A-quote_0", "order-gateway-A-reserved_0"):
            def one():
                try:
                    http("GET", "http://127.0.0.1:9/x", {}, None, 0.2)                     # nothing listens there
                except OSError:
                    pass
            t = threading.Thread(target=one, name=name)
            t.start()
            t.join()
        self.assertEqual([k[3] for k in keys], ["", "", "order-gateway-A-quote_0", "order-gateway-A-reserved_0"])

    def test_what_one_call_keeps_is_per_thread(self):
        import threading
        from crypto_stat_arb.testnet import BybitV5LinearTestnetTransport
        t = BybitV5LinearTestnetTransport.__new__(BybitV5LinearTestnetTransport)
        t._fills, t._fill_since_ms = {"a": 1}, 5
        seen = []
        th = threading.Thread(target=lambda: seen.append((t._fills, t._fill_since_ms)))
        th.start()
        th.join()
        self.assertEqual((seen, t._fills, t._fill_since_ms), ([(None, None)], {"a": 1}, 5))


# ---- 13 Dec: oms.stream_amended_fills (a stream fill of an amended quote is hedged first and the exchange asked after) ----------------------------------------------------------------------------
class _BybitVenue:
    """One Bybit order book entry as the v5 REST and stream show it: ONE order per client id across every amend, its cumExecQty and avgPrice over all of its fills. The real transport talks to it."""
    def __init__(self):
        self.orders, self.calls, self.ms, self.before_amend, self.after_amend = {}, [], 10, None, None

    def http(self, method, url, headers, data, timeout):
        from urllib.parse import parse_qsl, urlparse
        parsed = urlparse(url)
        q = json.loads(data) if data else dict(parse_qsl(parsed.query))
        path = parsed.path.rsplit("/", 1)[-1]
        oid = q.get("orderLinkId")
        self.calls.append((path, oid))
        ok = lambda result: (200, json.dumps({"retCode": 0, "result": result}))
        if path == "create":
            self.orders[oid] = {"id": oid, "px": Decimal(str(q["price"])), "qty": Decimal(str(q["qty"])), "cum": Decimal("0"), "notional": Decimal("0"), "status": "New", "fee": Decimal("0")}
            return ok({"orderId": "v-" + oid})
        o = self.orders.get(oid)
        if path in ("amend", "cancel"):
            if path == "amend" and self.before_amend is not None:
                hook, self.before_amend = self.before_amend, None
                hook()
            if o is None or o["status"] not in ("New", "PartiallyFilled"):
                return 200, json.dumps({"retCode": 110001, "retMsg": "order not exists or too late", "result": {}})
            if path == "cancel":
                o["status"] = "Cancelled"
            else:
                o["px"], o["qty"] = Decimal(str(q["price"])), Decimal(str(q["qty"]))
                if o["cum"] >= o["qty"]:
                    o["status"] = "Filled"
            return ok({"orderId": "v-" + oid})
        if path in ("realtime", "history"):
            rows = ok({"list": [self.row(o)] if o is not None else []})
            if self.after_amend is not None and self.calls[-2][0] == "amend":
                hook, self.after_amend = self.after_amend, None
                hook()                                                     # the venue has read the order for this reply; what happens now is not in it
            return rows
        return ok({"list": [{"isMaker": True, "execFee": str(o["fee"]), "feeCurrency": "USDT", "execQty": str(o["cum"]), "execTime": "0"}] if o is not None and o["cum"] else []})

    def row(self, o):
        avg = o["notional"] / o["cum"] if o["cum"] else Decimal("0")
        return {"category": "linear", "orderLinkId": o["id"], "orderId": "v-" + o["id"], "orderStatus": o["status"], "cumExecQty": format(o["cum"], "f"), "avgPrice": str(avg), "price": format(o["px"], "f"),
                "qty": format(o["qty"], "f"), "timeInForce": "PostOnly", "rejectReason": "EC_NoError", "updatedTime": str(self.ms), "cumExecFee": str(o["fee"]), "feeCurrency": "USDT"}

    def say(self, oid, **change):
        """The stream's message about the order as it is now (with `change`, as the test wants it)."""
        self.ms += 1
        return {"topic": "order.linear", "creationTime": self.ms, "data": [{**self.row(self.orders[oid]), **change}]}

    def fill(self, oid, qty):
        o = self.orders[oid]
        assert o["status"] in ("New", "PartiallyFilled"), o["status"]
        take = min(Decimal(str(qty)), o["qty"] - o["cum"])
        o["cum"] += take
        o["notional"] += take * o["px"]
        o["fee"] += take * o["px"] * Decimal("0.0001")
        o["status"] = "Filled" if o["cum"] >= o["qty"] else "PartiallyFilled"
        return self.say(oid)


class AmendedBase(GatewayBase):
    GATEWAY, SWITCH = True, frozenset({"BYBIT"})

    def begin(self, *, store=None):
        from crypto_stat_arb.testnet import BybitV5LinearTestnetTransport
        self.start(store=store)
        if not self.GATEWAY:
            self.oms.router.stop_gateway()
            self.oms.router.gateway = None
        self.venue = _BybitVenue()
        bybit = BybitV5LinearTestnetTransport(symbols={"BTC-USDT-SPOT": "BTCUSDT"}, http=self.venue.http, clock_ms=lambda: self.now // MS, sleep=lambda s: None)
        self.bybit_transport = bybit
        self.adapters["BYBIT"].transport = lambda payload: bybit(payload, memoryview(b"k:s"))
        self.oms.amend_enabled, self.oms.stream_amended_fills = True, self.SWITCH
        self.plan, self.maker = self.quote()
        self.settle(tick=False)
        self.assertEqual(self.maker.state, OrderState.ACKNOWLEDGED)
        return self

    def settle(self, n=12, tick=True):
        """Every request out is answered and every question owed is asked, until nothing moves."""
        for _ in range(n):
            if self.GATEWAY:
                for key in self.lanes:
                    if self.lanes[key].out:
                        self.answer(*key)
            if tick:
                self.now += MS
                self.oms.advance_time(self.now, self.books)

    def amend(self, price, *, order=None, settle=True):
        got = self.oms.request_amend((order or self.head()).order_id, Decimal(price), self.now)
        self.assertEqual(got, "REQUESTED")
        if settle:
            self.settle()
        return self.plan.children[-1]

    def head(self):
        return next(o for o in self.plan.children if o.order_id == self.oms._hedge_specs[self.plan.parent_id]["maker_order_id"])

    def deliver(self, msg):
        self.now += MS
        return self.router.deliver("BYBIT", msg, self.now)

    def stream_fill(self, qty):
        return self.deliver(self.venue.fill(self.maker.order_id, qty))

    def quotes(self):
        return [o for o in self.plan.children if o.order_role == "PRIMARY"]

    def booked(self):
        return sum((o.filled_quantity for o in self.quotes()), Decimal("0"))

    def asked_to_hedge(self):
        """What hedges were SENT for (answered or not)."""
        return sum((o.quantity for o in self.hedges(self.plan) if o.state not in (OrderState.REJECTED, OrderState.CREATED)), Decimal("0"))

    def position(self, venue):
        return self.ledger.positions.get((venue, self.maker.instrument_id), Decimal("0"))

    def questions(self):
        return sum(1 for path, _ in self.venue.calls if path in ("realtime", "history"))

    def check_books(self, filled, notional=None):
        """Booked once, hedged once, the money right."""
        filled = Decimal(str(filled))
        self.assertEqual((self.booked(), self.asked_to_hedge(), self.position("BYBIT"), self.position("BINANCE")), (filled, filled, -filled, filled))
        ours = sum((o.filled_quantity * o.average_price for o in self.quotes()), Decimal("0"))
        self.assertAlmostEqual(ours, self.venue.orders[self.maker.order_id]["notional"] if notional is None else notional, places=9)
        self.assertAlmostEqual(sum((Decimal(str(e["notional_delta"])) if "notional_delta" in e else Decimal(str(e["fill_quantity"])) * Decimal(str(e["fill_price"]))
                                    for o in self.quotes() for e in self.fills_of(o)), Decimal("0")), ours, places=9)


class AmendedFillHedgedFirst(AmendedBase):
    """oms.stream_amended_fills on, gateway on; the class below runs every one of these with the gateway off."""

    def test_the_fill_of_an_amended_quote_is_hedged_with_no_question_before_it_and_one_after(self):
        self.begin()
        head = self.amend("60070.0")
        asked = self.questions()
        self.assertEqual(self.stream_fill("0.01"), 1)
        self.assertEqual((self.questions(), self.asked_to_hedge(), head.filled_quantity, head.average_price), (asked, Decimal("0.01"), Decimal("0.01"), Decimal("60070")))
        self.settle()
        self.assertGreater(self.questions(), asked)
        self.assertEqual((self.oms.realism_counters["amended_fill_confirmed"], self.oms._fill_checks), (1, {}))
        self.check_books("0.01")
        self.assertEqual((self.plan.state, self.router.counters["amended_fills_hedged_first"]), (PlanState.CLOSED, 1))

    def test_a_part_fill_of_an_amended_quote_is_also_asked_about_right_after_the_hedge(self):
        self.begin()
        self.amend("60070.0")
        self.settle()
        asked = self.questions()
        self.assertEqual(self.stream_fill("0.004"), 1)
        self.assertEqual((self.asked_to_hedge(), self.questions(), self.router.counters["query_owed_amended_fill_booked"]), (Decimal("0.004"), asked, 1))
        self.settle(3)                                                           # 3 ms: long before any report deadline would ask by itself
        self.assertGreater(self.questions(), asked)
        self.check_books("0.004")

    def test_off_the_venue_is_asked_first_as_before(self):
        self.SWITCH = frozenset()
        self.begin()
        self.amend("60070.0")
        self.assertEqual((self.stream_fill("0.01"), self.asked_to_hedge(), self.router.counters["query_owed_amend_lineage"]), (0, Decimal("0"), 1))
        self.settle()
        self.check_books("0.01")

    def test_part_fill_amend_part_fill_each_hedged_once_at_its_own_price(self):
        self.begin()
        self.assertEqual(self.stream_fill("0.004"), 1)                          # not amended yet: the plain path
        self.settle()
        head = self.amend("60070.0")
        self.assertEqual(self.stream_fill("0.003"), 1)
        self.assertEqual((self.asked_to_hedge(), self.maker.filled_quantity, head.filled_quantity), (Decimal("0.007"), Decimal("0.004"), Decimal("0.003")))
        self.assertAlmostEqual(head.average_price, Decimal("60070"), places=9)
        self.assertEqual(head.fee_source == "VENUE_REPORTED", False)              # the message's fee covers the old order's fill too
        self.settle()                                                            # the answer, whose average spans both prices, changes neither the quantity nor the price
        self.assertAlmostEqual(head.average_price, Decimal("60070"), places=9)
        self.stream_fill("0.003")
        self.settle()
        self.check_books("0.01")
        self.assertEqual(len(self.hedges(self.plan)), 3)

    def test_a_chain_of_amends(self):
        self.begin()
        for i, price in enumerate(("60070.0", "60080.0", "60090.0")):
            self.amend(price)
        self.stream_fill("0.005")
        self.settle()
        self.stream_fill("0.005")
        self.settle()
        self.check_books("0.01")
        self.assertEqual([str(o.filled_quantity) for o in self.quotes()], ["0", "0", "0", "0.010"])

    def test_stream_then_rest_then_the_stream_again_and_rest_then_stream(self):
        self.begin()
        self.amend("60070.0")
        msg = self.venue.fill(self.maker.order_id, "0.004")
        self.deliver(msg)
        self.settle()
        self.assertEqual(self.deliver(msg), 0)                                    # the same message again: nothing new
        self.settle()
        late = self.venue.fill(self.maker.order_id, "0.002")
        self.oms.owe_venue_query(self.head(), self.now)                           # the venue's answer first
        self.settle()
        self.assertEqual(self.booked(), Decimal("0.006"))
        self.assertEqual(self.deliver(late), 0)
        self.settle()
        self.check_books("0.006")

    def test_a_refused_amend_lets_the_fill_report_go_first_and_asks_soon_when_there_is_none(self):
        """13 Dec: the quote fills just before its amend arrives, the venue refuses the amend, and its fill report waits behind that answer."""
        for switch, report, asked_at_once in ((frozenset({"BYBIT"}), True, False), (frozenset({"BYBIT"}), False, False), (frozenset(), True, True)):
            with self.subTest(switch=sorted(switch), report=report):
                self.SWITCH = switch
                self.begin()
                msgs = []
                self.venue.before_amend = lambda: msgs.append(self.venue.fill(self.maker.order_id, "0.01"))
                before = self.questions()
                self.amend("60070.0", settle=False)
                if self.GATEWAY:
                    self.answer("BYBIT", "quote")
                self.oms.advance_time(self.now + MS, self.books)                     # the rest of the same step
                self.assertEqual(self.oms._lineage_filled(self.plan, self.maker) == Decimal("0.01") or any(lane.out for key, lane in self.lanes.items() if key[0] == "BYBIT"), asked_at_once)
                if switch and report:
                    self.assertEqual((self.deliver(*msgs), self.asked_to_hedge(), self.questions()), (1, Decimal("0.01"), before))
                self.settle(60)                                                      # the report was lost: asked 50 ms after the step, booked and hedged by the answer
                self.check_books("0.01")

    def test_a_message_that_shows_what_is_booked_already_asks_nothing(self):
        for switch, want in ((frozenset({"BYBIT"}), 0), (frozenset(), 1)):
            with self.subTest(switch=sorted(switch)):
                self.SWITCH = switch
                self.begin()
                self.amend("60070.0")
                before = self.router.counters.get("query_owed_amend_lineage", 0)
                self.assertEqual((self.deliver(self.venue.say(self.maker.order_id)), self.router.counters.get("query_owed_amend_lineage", 0) - before), (0, want))
        self.SWITCH = frozenset({"BYBIT"})
        self.begin()
        self.amend("60070.0")
        self.assertEqual((self.deliver(self.venue.say(self.maker.order_id, orderStatus="Cancelled")), self.router.counters["query_owed_amend_lineage"]), (0, 1))      # the same size but an end nobody asked for: asked
        self.begin()
        self.amend("60070.0")
        self.venue.fill(self.maker.order_id, "0.004")
        self.assertEqual(self.deliver(self.venue.say(self.maker.order_id, orderStatus="New")), 0)       # more than is booked under a status that says nothing of a fill: asked
        self.assertEqual(self.router.counters.get("query_owed_amend_lineage", 0), 1)
        self.settle()
        self.check_books("0.004")

    def test_an_older_lower_cumulative_arriving_late_changes_nothing(self):
        self.begin()
        self.amend("60070.0")
        first = self.venue.fill(self.maker.order_id, "0.003")
        second = self.venue.fill(self.maker.order_id, "0.004")
        self.assertEqual((self.deliver(second), self.deliver(first)), (1, 0))
        self.settle()
        self.check_books("0.007")

    def test_a_part_fill_just_before_the_amend_takes_effect_is_not_lost(self):
        """13 Dec: with the switch off this fill is never booked and never hedged: the query answers net of what the order had filled at the amend, and the old order is closed."""
        for switch, want in ((frozenset({"BYBIT"}), Decimal("0.004")), (frozenset(), Decimal("0"))):
            self.SWITCH = switch
            self.begin()
            msgs = []
            self.venue.before_amend = lambda: msgs.append(self.venue.fill(self.maker.order_id, "0.004"))
            self.amend("60070.0")
            self.deliver(*msgs)
            self.settle()
            self.assertEqual((self.booked(), self.asked_to_hedge()), (want, want))
        self.SWITCH = frozenset({"BYBIT"})

    def test_what_is_not_certain_is_asked_first(self):
        cases = {"below what is booked": dict(cumExecQty="0.001", orderStatus="PartiallyFilled"), "above the quote's size": dict(cumExecQty="0.011", orderStatus="PartiallyFilled"),
                 "an unknown status": dict(cumExecQty="0.005", orderStatus="Triggered"), "no price": dict(cumExecQty="0.005", orderStatus="PartiallyFilled", avgPrice=""),
                 "a price the quote never had": dict(cumExecQty="0.005", orderStatus="PartiallyFilled", avgPrice="60000"), "cancelled with a new fill": dict(cumExecQty="0.005", orderStatus="Cancelled"),
                 "Filled below the quote's size": dict(cumExecQty="0.005", orderStatus="Filled")}
        for name, change in cases.items():
            with self.subTest(name):
                self.begin()
                self.stream_fill("0.002")
                self.settle()
                self.amend("60070.0")
                before = self.router.counters.get("query_owed_amend_lineage", 0)
                self.assertEqual(self.deliver(self.venue.say(self.maker.order_id, **change)), 0)
                self.assertEqual((self.booked(), self.asked_to_hedge(), self.router.counters["query_owed_amend_lineage"]), (Decimal("0.002"), Decimal("0.002"), before + 1))

    def test_a_quantity_amend_pending_and_an_owed_amend_query_are_asked_first(self):
        self.begin()
        self.amend("60070.0")
        head = self.head()
        self.assertTrue(self.oms.amended_fill_known(self.plan, head))
        self.oms._amend_query_owed[head.order_id] = [self.now + 10**12, self.plan.parent_id, head.order_id, "test"]
        self.assertFalse(self.oms.amended_fill_known(self.plan, head))
        self.oms._amend_query_owed.clear()
        new = self.amend("60080.0")
        new.state, self.oms._replacement_target[new.order_id] = OrderState.SENT, Decimal("0.008")
        self.assertFalse(self.oms.amended_fill_known(self.plan, head))
        new.state = OrderState.ACKNOWLEDGED
        self.assertTrue(self.oms.amended_fill_known(self.plan, head))

    def test_an_amend_that_ended_the_order_after_a_part_fill_books_the_fill_once(self):
        self.begin()
        self.stream_fill("0.002")
        self.settle()
        self.amend("60070.0")
        self.stream_fill("0.003")
        self.settle()

        def end():
            self.venue.orders[self.maker.order_id].update(status="Cancelled")
        answer = self.venue.http

        def http(method, url, *a):                                               # the venue takes the amend and then ends the order (a post-only price that would have crossed)
            got = answer(method, url, *a)
            if url.endswith("/order/amend"):
                end()
            return got
        self.bybit_transport.http = http
        self.amend("60080.0")
        self.settle()
        self.check_books("0.005")

    def test_an_owed_question_about_the_replaced_order_books_nothing_twice(self):
        """The old order's own id answers with the venue's whole cumulative (the amend-timeout path asks it whatever its state is by then)."""
        self.begin()
        self.stream_fill("0.002")
        self.settle()
        head = self.amend("60070.0")
        self.stream_fill("0.003")
        self.settle()
        self.oms._owe_amend_query(self.plan, self.maker, head, self.now, "test")
        self.settle()
        self.assertEqual(self.oms._amend_query_owed, {})
        self.check_books("0.005")

    def test_a_restart_with_an_amended_quote_partly_filled(self):
        import tempfile
        from crypto_stat_arb.plan_store import ParentPlanStore
        with tempfile.TemporaryDirectory() as tmp:
            store = ParentPlanStore(Path(tmp) / "plans.sqlite")
            self.begin(store=store)
            self.stream_fill("0.002")
            self.settle()
            self.amend("60070.0")
            self.stream_fill("0.003")
            self.settle()
            venue, now, old, pid = self.venue, self.now, self.maker.order_id, self.plan.parent_id
            if self.GATEWAY:
                self.oms.router.stop_gateway()
            store.close()                                                        # the process ends here
            store = ParentPlanStore(Path(tmp) / "plans.sqlite")
            self.start(store=store)
            self.oms.stream_amended_fills, self.now = self.SWITCH, now
            if not self.GATEWAY:
                self.oms.router.stop_gateway()
                self.oms.router.gateway = None
            self.plan = self.oms.plans[pid]
            self.maker = next(o for o in self.plan.children if o.order_id == old)
            self.assertEqual((self.booked(), self.asked_to_hedge()), (Decimal("0.005"), Decimal("0.005")))
            self.now += MS
            self.oms.advance_time(self.now, self.books)                           # the books are back
            self.assertEqual(self.router.deliver("BYBIT", venue.fill(old, "0.002"), self.now), 1)
            self.assertEqual((self.booked(), self.asked_to_hedge()), (Decimal("0.007"), Decimal("0.007")))
            store.close()

    def test_a_venue_that_does_not_confirm_a_hedged_fill_raises_an_alarm(self):
        for answer in ("less", "nothing"):
            with self.subTest(answer):
                self.begin()
                self.amend("60070.0")
                msg = self.venue.fill(self.maker.order_id, "0.01")
                if answer == "less":
                    self.venue.orders[self.maker.order_id].update(cum=Decimal("0.004"), notional=Decimal("0.004") * 60070)
                else:
                    self.adapters["BYBIT"].transport = lambda payload: []
                self.deliver(msg)
                for _ in range(8):
                    self.now += 600 * MS
                    self.settle(2)
                rows = [e for e in self.ledger.events if e["event_type"] == "AMENDED_FILL_NOT_CONFIRMED"]
                self.assertEqual((len(rows), rows[0]["alarm"], self.booked(), self.asked_to_hedge(), self.oms._fill_checks), (1, True, Decimal("0.01"), Decimal("0.01"), {}))

    def test_random_fills_amends_and_late_repeated_messages_are_booked_and_hedged_once(self):
        import random
        for seed in range(60):
            with self.subTest(seed=seed):
                rng = random.Random(seed)
                self.begin()
                root, waiting = self.maker.order_id, []
                fill = lambda: waiting.append(self.venue.fill(root, rng.choice(("0.001", "0.002", "0.003")))) if self.venue.orders[root]["status"] in ("New", "PartiallyFilled") else None
                for step in range(14):
                    what = rng.random()
                    if what < 0.4:
                        fill()
                    elif what < 0.65 and self.plan.state != PlanState.CLOSED and self.head().state in (OrderState.ACKNOWLEDGED, OrderState.PARTIAL) and self.maker.filled_quantity == sum(
                            (o.filled_quantity for o in self.quotes()), Decimal("0")):      # (a second amend after the replacement filled shrinks the venue's order today: reported, not part of this)
                        if rng.random() < 0.5:
                            self.venue.before_amend = fill
                        if rng.random() < 0.5:
                            self.venue.after_amend = fill
                        if len(self.quotes()) == 1:
                            self.amend(f"{60060 + 10 * len(self.quotes())}.0", settle=False)
                    if waiting and rng.random() < 0.6:
                        msg = waiting.pop(rng.randrange(len(waiting)))
                        self.deliver(msg)
                        if rng.random() < 0.3:
                            waiting.append(msg)
                    if rng.random() < 0.6:
                        self.settle(rng.randrange(1, 3))
                    filled = self.venue.orders[root]["cum"]
                    self.assertLessEqual(self.booked(), filled)
                    self.assertLessEqual(self.asked_to_hedge(), self.booked())
                self.settle()
                while waiting:
                    self.deliver(waiting.pop())
                self.settle(20)
                self.check_books(self.venue.orders[root]["cum"])
                self.assertEqual(self.oms.realism_counters.get("amended_fill_not_confirmed", 0), 0)


class AmendedFillHedgedFirstNoGateway(AmendedFillHedgedFirst):
    GATEWAY = False


class AmendedFillWhileTheAmendIsOut(AmendedBase):
    """Only possible with the gateway on: without it the loop is inside the request."""

    def test_the_fill_goes_to_the_old_order_and_the_amends_reply_counts_it_once(self):
        for size, when in (("0.004", "before"), ("0.004", "after"), ("0.01", "before"), ("0.01", "after")):       # the venue fills before it takes the amend, or after it answered the amend's read
            with self.subTest(size=size, when=when):
                self.begin()
                msgs = []
                setattr(self.venue, f"{when}_amend", lambda: msgs.append(self.venue.fill(self.maker.order_id, size)))
                new = self.amend("60070.0", settle=False)
                f, a = self.lanes[("BYBIT", "quote")].out.pop(0)
                f(*a)                                                            # the request is done at the venue; its reply has not reached the loop
                self.assertEqual((self.deliver(*msgs), self.asked_to_hedge(), self.maker.filled_quantity, new.filled_quantity), (1, Decimal(size), Decimal(size), Decimal("0")))
                self.loop.turn()
                self.settle(20)
                self.check_books(size)

    def test_the_same_with_the_reply_first(self):
        for size, when in (("0.004", "before"), ("0.004", "after"), ("0.01", "after")):
            with self.subTest(size=size, when=when):
                self.begin()
                msgs = []
                setattr(self.venue, f"{when}_amend", lambda: msgs.append(self.venue.fill(self.maker.order_id, size)))
                self.amend("60070.0", settle=False)
                self.answer("BYBIT", "quote")
                self.deliver(*msgs)
                self.assertEqual(self.asked_to_hedge(), Decimal(size))
                self.settle(20)
                self.check_books(size)


class AmendedFillSwitch(unittest.TestCase):
    def test_off_in_every_profile_bybit_only_and_known_to_the_schema(self):
        import yaml
        from crypto_stat_arb.config import stream_amended_fills_from_profile
        from crypto_stat_arb.config_schema import SCHEMA
        from crypto_stat_arb.execution import OrderTimeoutPolicy
        from new_backtest.profiles import SWITCHES
        for path in (Path(__file__).resolve().parents[1] / "profiles").glob("*.yaml"):
            self.assertEqual(stream_amended_fills_from_profile(yaml.safe_load(path.read_text())), [], path.name)
        self.assertEqual(stream_amended_fills_from_profile({"oms": {"stream_amended_fills": ["BYBIT"]}}), ["BYBIT"])
        self.assertEqual(OrderTimeoutPolicy().stream_amended_fills, ())
        for bad in (("BINANCE",), ("BYBIT", "OKX"), ["BYBIT"]):
            with self.assertRaises(ValueError):
                OrderTimeoutPolicy(stream_amended_fills=bad)
        with self.assertRaises(ValueError):
            stream_amended_fills_from_profile({"oms": {"stream_amended_fills": "BYBIT"}})
        self.assertIn("stream_amended_fills", SCHEMA["oms"]["timeouts"])
        self.assertTrue(any(s.key == "oms.stream_amended_fills" for s in SWITCHES))


# ---- 16 Dec (owner: "Yes, saves first"): oms.fill_one_save --------------------------------------------------------------------------------------------------------------------------------------
class _World:
    """What the venues hold, whatever becomes of our process: every order they got, what filled. A fill-or-kill venue for a taker order, a resting one for a maker order."""
    def __init__(self):
        self.orders, self.refused = {}, []
        self.part = None                                                              # the next taker order fills this much and the rest of it is cancelled (an IOC)
        self.unlisted = set()                                                         # orders the account's list does not show yet
        self.ids_reusable = False                                                     # a venue that only refuses an id still open

    def submit(self, p):
        oid, taker = str(p["order_id"]), str(p["time_in_force"]) != "GTC"
        if oid in self.orders and self.ids_reusable and self.orders[oid]["state"] in ("FILLED", "CANCELLED"):
            self.orders[f"{oid} the first time"] = self.orders.pop(oid)
        if oid in self.orders:
            self.refused.append(oid)                                                  # the same order sent a second time
            return [{"event_type": "REJECTED", "reason": "duplicate client order id"}]
        self.orders[oid] = {"venue": str(p["venue"]), "side": str(getattr(p["side"], "value", p["side"])), "filled": Decimal(str(p["quantity"])) if taker else Decimal("0"),
                            "price": Decimal("60000" if taker else "60060"), "state": "FILLED" if taker else "ACKNOWLEDGED", "quantity": Decimal(str(p["quantity"])), "instrument": str(p["instrument_id"])}
        if taker and self.part is not None:
            self.orders[oid].update(filled=self.part, state="CANCELLED")
            self.part = None
        return self.answer(oid)

    def answer(self, oid):
        o = self.orders.get(oid)
        return [{"event_type": None, "reason": "order unknown to venue"}] if o is None else [{"event_type": o["state"], "cumulative_filled_quantity": str(o["filled"]), "last_fill_quantity": str(o["filled"]),
                                                                                              "average_price": str(o["price"] if o["filled"] else 0)}]

    def fill(self, oid, cum):
        o = self.orders[oid]
        o["filled"] = Decimal(cum)
        o["state"] = "FILLED" if o["filled"] == o["quantity"] else "PARTIAL"

    def net(self):
        return sum((o["filled"] if o["side"] == "BUY" else -o["filled"] for o in self.orders.values()), Decimal("0"))


class _WorldVenue:
    """One venue of the world as a restarted process sees it."""
    def __init__(self, venue, world):
        self.venue, self.world = venue, world

    def handle(self, req, book):
        from test_fill_triggered import cb
        if req.action.value == "CANCEL":
            o = self.world.orders.get(req.target_order_id or req.order_id)
            if o is not None and o["state"] in ("ACKNOWLEDGED", "PARTIAL"):
                o["state"] = "CANCELLED"
            return (cb(req, ExecutionEventType.CANCELLED),)
        row = self.world.submit(req.to_dict())[0]
        return (cb(req, ExecutionEventType(row["event_type"]), cum=row.get("cumulative_filled_quantity", "0"), last=row.get("last_fill_quantity", "0"), price=row.get("average_price", "0"),
                   reason=row.get("reason", "")),)

    def query_order(self, order_id):
        row = self.world.answer(order_id)[0]
        return VenueOrderStatus(order_id=order_id, venue=self.venue, instrument_id=self.world.orders.get(order_id, {}).get("instrument", ""), state=ExecutionEventType(row["event_type"]) if row["event_type"] else None,
                                cumulative_filled_quantity=Decimal(row.get("cumulative_filled_quantity", "0")), average_price=Decimal(row.get("average_price", "0")), reason=row.get("reason", ""))

    def account_snapshot(self, since_ns):
        from crypto_stat_arb.plan_store import VenueAccountSnapshot, VenueOrderSnapshot
        mine = {k: o for k, o in self.world.orders.items() if o["venue"] == self.venue and k not in self.world.unlisted}
        return VenueAccountSnapshot(self.venue, tuple(VenueOrderSnapshot(order_id=k, venue=self.venue, instrument_id=o["instrument"], state=OrderState(o["state"]), filled_quantity=o["filled"],
                                                                         average_price=o["price"] if o["filled"] else Decimal("0"), observed_ts_ns=10 * MS) for k, o in mine.items()), (), {})


class OneSavePerFill(GatewayBase):
    GATEWAY = True
    QUOTE_STEPS = 5                                                                   # a quote sent takes more steps to the disk than this

    def begin(self, on, *, path=None):
        """One quote resting, over the testnet adapter; the venue is a _World. Every row made, every step to the disk and every request is noted in `points`."""
        import sqlite3
        import tempfile
        from dataclasses import replace
        from crypto_stat_arb.plan_store import ParentPlanStore
        if path is None:
            d = tempfile.TemporaryDirectory()
            self.addCleanup(d.cleanup)
            path = Path(d.name) / "plans.sqlite"
        self.path, self.store, self.world, self.points, self.on_point = path, ParentPlanStore(path), _World(), [], None
        self.cancels, self.fills_first = [], None
        self.addCleanup(self.store.close)
        self.start(store=self.store)
        self.oms.residual_policy = replace(self.oms.residual_policy, fill_one_save=on)
        if not self.GATEWAY:
            self.oms.router.stop_gateway()
            self.oms.router.gateway = None
        self.reader = sqlite3.connect(path)                                           # another connection: it sees only what is written for good
        self.addCleanup(self.reader.close)

        def transport(p):
            if p["action"] == "QUERY":
                return self.world.answer(p["order_id"])
            if p["action"] == "CANCEL":
                self.cancels.append(str(p["target_order_id"] or p["order_id"]))
                o = self.world.orders.get(self.cancels[-1])
                if self.fills_first is not None:                                      # the venue filled it before the cancel came
                    self.world.fill(self.cancels[-1], self.fills_first)
                    return [{"event_type": "CANCEL_REJECTED", "reason": "order already filled"}]
                if o is not None and o["state"] in ("ACKNOWLEDGED", "PARTIAL"):
                    o["state"] = "CANCELLED"
                return [{"event_type": "CANCELLED"}]
            self.point("send", p)
            out = self.world.submit(p)
            self.point("at the venue", p)
            return out
        for a in self.adapters.values():
            a.transport = transport
        save, write = self.store.save, self.store._write
        self.store.save = lambda plan, ts, kind, /, **kw: (save(plan, ts, kind, **kw), self.point("row", kind))[0]
        self.store._write = lambda rows: (write(rows), self.point("disk", len(rows)))[0]
        if self.GATEWAY:
            for lane in self.lanes.values():
                lane.submit = lambda f, *a, put=lane.submit: (self.point("with the worker", a[1]["kind"]), put(f, *a))
        self.handed = "with the worker" if self.GATEWAY else "send"                    # the moment a request is out of the OMS's hands
        self.plan, self.maker = self.quote()
        self.settle()
        self.assertEqual(self.maker.state, OrderState.ACKNOWLEDGED)
        self.points.clear()
        return self

    def point(self, what, detail):
        self.points.append((what, detail["action"] + " " + detail["venue"] if isinstance(detail, dict) else detail))
        if self.on_point is not None:
            self.on_point(what, detail)

    def settle(self, n=6):
        for _ in range(n if self.GATEWAY else 0):
            for key in self.lanes:
                if self.lanes[key].out:
                    self.answer(*key)

    def maker_fills(self, cum="0.01", status="Filled"):
        self.world.fill(self.maker.order_id, cum)
        return self.fill(self.maker, cum, status)

    def on_disk(self, parent_id=None):
        pid = parent_id or self.plan.parent_id
        (text,) = self.reader.execute("SELECT snapshot_json FROM parent_plans WHERE parent_id = ?", (pid,)).fetchone()
        return json.loads(text), [r[0] for r in self.reader.execute("SELECT event_type FROM plan_events WHERE parent_id = ? ORDER BY version", (pid,))]

    def dump(self):
        return (self.reader.execute("SELECT * FROM plan_events ORDER BY event_ordinal").fetchall(), self.reader.execute("SELECT * FROM parent_plans ORDER BY parent_id").fetchall())

    def test_off_every_row_is_its_own_step_and_on_there_is_one_before_the_send(self):
        seen = {}
        for on in (False, True):
            self.begin(on)
            self.maker_fills()
            self.settle()
            sent = next(i for i, p in enumerate(self.points) if p[0] == self.handed)
            rows = [d for w, d in self.points[:sent] if w == "row"]
            seen[on] = rows
            self.assertEqual([d for w, d in self.points[:sent] if w == "disk"], [len(rows)] if on else [1] * len(rows))
            self.assertEqual(self.plan.state, PlanState.CLOSED)
            self.assertEqual(self.store._held, [])
        self.assertEqual(seen[True], seen[False])                                     # the same rows in the same order
        self.assertGreaterEqual(len(seen[True]), 6)

    def test_the_database_ends_the_same_row_for_row(self):
        got = {}
        for on in (False, True):
            self.begin(on)
            for cum, status in (("0.004", "PartiallyFilled"), ("0.004", "PartiallyFilled"), ("0.01", "Filled")):      # the second says nothing new
                self.maker_fills(cum, status)
            self.settle()
            got[on] = self.dump()
        self.assertEqual(got[True][0], got[False][0])
        self.assertEqual(got[True][1], got[False][1])

    def test_when_the_request_leaves_the_fill_the_chain_and_the_hedge_are_on_disk(self):
        self.begin(True)
        seen = []

        def look(what, p):
            if what == self.handed:
                plan, kinds = self.on_disk()
                seen.append((next(c for c in plan["children"] if c["order_id"] == self.maker.order_id)["filled_quantity"], [c["order_id"] for c in plan["children"] if c["order_role"] == "HEDGE"], kinds))
                self.assertFalse(self.store._held)
        self.on_point = look
        self.maker_fills()
        self.settle()
        (hedge,) = self.hedges(self.plan)
        self.assertEqual(len(seen), 1)
        for filled, hedges, kinds in seen:
            self.assertEqual((filled, hedges), ("0.01", [hedge.order_id]))
            for kind in ("ORDER_STATE_UPDATE_APPLIED", "HEDGE_CHAIN", "CHILD_DISPATCH_STARTED"):
                self.assertIn(kind, kinds)

    def restart_from(self, path, world, gap_ms, policy=None, never_placed_s=None):
        """A fresh process on this copy of the disk, the venues as they were left: what it does until nothing moves any more."""
        from crypto_stat_arb.execution import DispatchPolicy, OrderTimeoutPolicy, StrategyDirectedRouter
        from crypto_stat_arb.hedge_lifecycle import HedgePolicy
        from crypto_stat_arb.ledger import Ledger
        from crypto_stat_arb.oms import OMS
        from crypto_stat_arb.plan_store import ParentPlanStore
        from test_fill_triggered import books
        from test_oms import instrument_master, risk
        store, venues = ParentPlanStore(path), {v: _WorldVenue(v, world) for v in ("BYBIT", "BINANCE")}
        oms = OMS(instrument_master(), risk(), Ledger(), router=StrategyDirectedRouter(instrument_master(), adapters=venues), dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=policy or HedgePolicy(retry_limit=1),
                  plan_store=store, order_timeout_policy=OrderTimeoutPolicy(restart_never_placed_after_ns=None if never_placed_s is None else int(never_placed_s * 1e9)))
        now = self.now + gap_ms * MS
        oms.reconcile_account_after_restart(venues, now, books=books())
        for _ in range(200):
            now += 100 * MS
            oms.advance_time(now, books())
        store.close()
        return oms

    def test_a_stop_at_every_point_then_a_restart_leaves_one_hedge_never_two_and_none_lost(self):
        import copy
        import sqlite3
        outcomes = {}
        for on in (False, True):
            for gap_ms in (50, 30_000):
                self.begin(on)
                copies = []

                def stop(what, p):
                    path = self.path.with_name(f"stop_{on}_{gap_ms}_{len(copies)}.sqlite")
                    with sqlite3.connect(path) as to:
                        self.reader.backup(to)                                        # only what is written for good: what a process that dies here leaves behind
                    to.close()
                    copies.append((what, p if isinstance(p, (str, int)) else p["venue"], path, copy.deepcopy(self.world)))
                self.world.fill(self.maker.order_id, "0.01")
                stop("the venue filled", "")                                          # before we know anything
                self.on_point = stop
                self.fill(self.maker)
                self.settle()
                self.on_point = None
                stop("the end", "")
                self.assertGreater(len(copies), 8)
                for i, (what, detail, path, world) in enumerate(copies):
                    with self.subTest(on=on, gap_ms=gap_ms, point=i, what=what, detail=detail):
                        before = sum(1 for o in world.orders.values() if o["venue"] == "BINANCE")
                        self.assertNotEqual(self.state_on(path), "RECONCILED")                        # 18 Dec: RECONCILED and CLOSED are one step, also with the switch off
                        oms = self.restart_from(path, world, gap_ms)
                        hedges = [o for o in world.orders.values() if o["venue"] == "BINANCE" and o["side"] == "BUY" and o["filled"]]
                        self.assertEqual((world.net(), world.refused), (Decimal("0"), []))           # flat at the venues: nothing lost, nothing hedged twice
                        self.assertLessEqual(len(hedges), 1)
                        self.assertEqual(sum(o.filled_quantity for p in oms.plans.values() for o in p.children if o.order_id in world.orders), sum(o["filled"] for o in world.orders.values()))      # all of it booked
                        self.assertEqual(oms.plans[self.plan.parent_id].state, PlanState.CLOSED)
                        outcomes.setdefault((on, gap_ms), []).append((what, before, len(hedges)))
        for (on, gap_ms), seen in outcomes.items():
            self.assertEqual({h for what, before, h in seen if what == "the venue filled" or before}, {1}, (on, gap_ms))      # nothing on disk yet, or the hedge was at the venue: exactly one hedge
        self.assertTrue(any(not before and what == self.handed for what, before, _ in outcomes[(True, 50)]))                 # the hedge on disk and not at the venue: in the list too
        self.outcomes = outcomes

    def state_on(self, path):
        import sqlite3
        db = sqlite3.connect(path)
        (state,) = db.execute("SELECT state FROM parent_plans WHERE parent_id = ?", (self.plan.parent_id,)).fetchone()
        db.close()
        return state

    def test_a_journal_left_at_reconciled_is_closed_by_the_restart(self):
        """18 Dec: until then a stop between the saves of RECONCILED and CLOSED left this on the disk, and the restart raised on it."""
        import copy
        import sqlite3
        for gap_ms in (50, 30_000):
            self.begin(False)
            copies, save, transition = [], self.store.save, self.oms._transition

            def each(plan, state, ts, *a, **kw):
                transition(plan, state, ts, *a, **kw)
                if state == PlanState.RECONCILED:                                     # the old way: on the disk by itself
                    self.store.flush()
                    path = self.path.with_name(f"reconciled_{gap_ms}.sqlite")
                    with sqlite3.connect(path) as to:
                        self.reader.backup(to)
                    to.close()
                    copies.append((path, copy.deepcopy(self.world)))
            self.oms._transition = each
            self.maker_fills()
            self.settle()
            ((path, world),) = copies
            self.assertEqual(self.state_on(path), "RECONCILED")
            oms = self.restart_from(path, world, gap_ms)
            plan = oms.plans[self.plan.parent_id]
            self.assertEqual((plan.state, self.state_on(path), world.net(), world.refused, oms.recovered_plans), (PlanState.CLOSED, "CLOSED", Decimal("0"), [], 0))
            self.assertEqual(oms._restart_unreconciled, set())
            self.assertFalse(any(r.active for r in oms.risk.reservations.values()))
            self.assertEqual(sum(1 for o in world.orders.values() if o["venue"] == "BINANCE"), 1)
            self.assertFalse(oms.risk.kill_switch)

    def test_a_start_on_a_disk_that_refuses_stops_with_the_error_and_the_next_start_works(self):
        """Nothing was sent and nothing is lost: a session does not start on a journal it can't write."""
        import sqlite3
        from unittest import mock
        self.begin(False)
        self.maker_fills()
        self.settle()
        with sqlite3.connect(self.path) as db:                                           # as the old way left it
            db.execute("UPDATE parent_plans SET state='RECONCILED', snapshot_json=json_set(snapshot_json,'$.state','RECONCILED')")
        db.close()
        before = len(self.world.orders)
        with mock.patch.object(type(self.store), "_write", side_effect=sqlite3.OperationalError("disk I/O error")), self.assertRaisesRegex(sqlite3.OperationalError, "disk I/O error"):
            self.restart_from(self.path, self.world, 50)
        self.assertEqual((self.state_on(self.path), len(self.world.orders)), ("RECONCILED", before))
        oms = self.restart_from(self.path, self.world, 50)
        self.assertEqual((oms.plans[self.plan.parent_id].state, self.state_on(self.path), len(self.world.orders)), (PlanState.CLOSED, "CLOSED", before))

    def disk(self, fail_from=None):
        """The disk of this session: with `fail_from` = n, every step from the n-th one on fails, until `on` is called."""
        import sqlite3
        write, state = self.store._write, {"n": 0, "down": fail_from is not None, "failed": 0}

        def step(rows):
            state["n"] += 1
            if state["down"] and state["n"] >= fail_from:
                state["failed"] += 1
                raise sqlite3.OperationalError("disk I/O error")
            return write(rows)
        self.store._write = step
        self.addCleanup(state.update, down=False)                                     # the store is closed with a working disk
        return state

    def run_for(self, ms, step_ms=100):
        for _ in range(int(ms / step_ms)):
            self.now += int(step_ms * MS)
            self.oms.advance_time(self.now, self.books)
            self.oms.enforce_residual_limits(self.now, self.books)
            self.settle(1)

    def sound(self):
        """Flat at the venues, every order there once, the ledger and the disk say the same as the venues."""
        self.assertEqual((self.world.net(), self.world.refused, self.store._held), (Decimal("0"), [], []))
        for plan in self.oms.plans.values():
            booked = {o.order_id: o.filled_quantity for o in plan.children}
            disk, kinds = self.on_disk(plan.parent_id)
            self.assertEqual({c["order_id"]: Decimal(c["filled_quantity"]) for c in disk["children"]}, booked)
            for oid, filled in booked.items():
                self.assertEqual(filled, self.world.orders.get(oid, {"filled": Decimal("0")})["filled"])
            self.assertEqual([r[0] for r in self.reader.execute("SELECT version FROM plan_events WHERE parent_id = ? ORDER BY event_ordinal", (plan.parent_id,))], list(range(1, len(kinds) + 1)))
        self.assertEqual(sum(self.oms.ledger.positions.values(), Decimal("0")), Decimal("0"))
        self.assertEqual(sum(1 for e in self.oms.ledger.events if e["event_type"] == "FILL"), sum(1 for o in self.world.orders.values() if o["filled"]))

    def events(self, kind):
        return [e for e in self.oms.ledger.events if e["event_type"] == kind]

    def test_a_save_that_fails_sends_no_hedge_and_the_fill_is_hedged_once_when_the_disk_is_back(self):
        """18 Dec. The step that fails is each one in turn; the disk stays away for a moment, for seconds and for longer than the residual clock. No restart."""
        import copy
        import sqlite3
        seen = set()
        for on in (False, True):
            for away_ms in (100, 3_000, 12_000):
                for first in range(1, 60):
                    self.begin(on)
                    self.oms.hedge_policy = __import__("dataclasses").replace(self.oms.hedge_policy, retry_limit=1)
                    disk = self.disk(first)
                    with self.subTest(on=on, away_ms=away_ms, first=first):
                        self.maker_fills()                                                            # nothing is raised into the stream
                        self.settle()
                        sent = [p for p in self.points if p[0] == self.handed]
                        if disk["failed"] and first == 1:
                            self.assertEqual(sent, [])
                            world, path = copy.deepcopy(self.world), self.path.with_name("after_the_failure.sqlite")
                            with sqlite3.connect(path) as to:
                                self.reader.backup(to)
                            to.close()
                            self.restart_from(path, world, 50)                                        # a restart now: the venue's account brings the fill, hedged once
                            self.assertEqual((world.net(), world.refused), (Decimal("0"), []))
                            self.assertEqual(sum(1 for o in world.orders.values() if o["venue"] == "BINANCE" and o["filled"]), 1)
                        self.assertEqual(self.oms.ledger.positions[("BYBIT", "BTC-USDT-SPOT")], Decimal("-0.01"))       # in the ledger at once, whatever the disk does
                        before = len(self.points)
                        self.run_for(away_ms)
                        if disk["failed"]:
                            self.assertEqual([p for p in self.points[before:] if p[0] == self.handed], [])              # nothing leaves while a row waits
                            self.assertEqual((len(self.events("JOURNAL_SAVE_FAILED")), self.events("JOURNAL_SAVE_RECOVERED")), (1, []))
                            seen.add((on, first))
                        disk["down"] = False
                        self.run_for(500)
                        self.sound()
                        self.assertEqual(len(self.events("JOURNAL_SAVE_RECOVERED")), int(bool(disk["failed"])))
                        self.assertEqual((self.plan.state, self.oms.risk.kill_switch, self.oms.unwind_exhausted_alarms), (PlanState.CLOSED, False, {}))
                        if away_ms < 5_000:
                            self.assertEqual([o.order_role for o in self.plan.children if o.filled_quantity], ["PRIMARY", "HEDGE"])          # hedged, not unwound
                    if not disk["failed"]:
                        break                                                                         # the whole report was written before this step
                self.assertLess(first, 59)
        self.assertGreater(len([1 for on, _ in seen if not on]), 10)
        self.assertGreater(len([1 for on, _ in seen if on]), 1)

    def test_a_quote_caught_by_a_failed_save_is_never_sent_and_ends(self):
        for on in (False, True):
            for first in range(1, 60):
                self.begin(on)
                self.oms.residual_policy = __import__("dataclasses").replace(self.oms.residual_policy, unsent_orders_final=True)       # as v1_20
                disk = self.disk(first)
                with self.subTest(on=on, first=first):
                    held = len(self.points)
                    plan2, quote = self.quote("op-2")
                    self.settle()
                    at_venue = quote.order_id in self.world.orders
                    if not at_venue:
                        self.assertEqual([p for p in self.points[held:] if p[0] == self.handed], [])
                        self.run_for(200, 50)
                        self.assertEqual(quote.state, OrderState.REJECTED)
                    disk["down"] = False
                    self.run_for(200, 50)
                    if not at_venue:
                        self.assertEqual((plan2.state, plan2.residual_base, quote.filled_quantity), (PlanState.CLOSED, Decimal("0"), Decimal("0")))
                        self.assertNotIn(quote.order_id, self.world.orders)
                        self.assertFalse(self.oms.risk.reservations[plan2.opportunity.opportunity_id].active if plan2.opportunity.opportunity_id in self.oms.risk.reservations else False)
                    plan3, third = self.quote("op-3")                                                 # and quoting goes on
                    self.settle()
                    self.assertEqual(third.state, OrderState.ACKNOWLEDGED)
                    self.maker_fills()
                    self.settle()
                    self.run_for(500)
                    self.assertEqual((self.world.net(), self.world.refused, self.store._held), (Decimal("0"), [], []))
                if not disk["failed"]:
                    break
            self.assertGreater(first, self.QUOTE_STEPS)
            self.assertLess(first, 59)

    def files(self):
        """The paper session's own three files on this session: its real code, on real files. A handle put in front of the ledger file fails when told to: half of the row is written, then the disk is full."""
        import errno
        from types import SimpleNamespace
        from crypto_stat_arb.paper_live import LivePaperSession
        paper = LivePaperSession.__new__(LivePaperSession)
        paper.output_dir, paper.clock_ns = self.path.parent, lambda: self.now
        paper.settings = SimpleNamespace(recorder_flush_writes=1, recorder_flush_interval_seconds=1.0, durable=False)
        paper.service = SimpleNamespace(incidents=None, _recorder_thread_failed=lambda reason: None)
        paper.session = SimpleNamespace(ledger=self.oms.ledger, oms=self.oms, intent_observer=None)
        paper._open_journals(True)
        real, state = paper._ledger_stream, {"n": 0, "fail_at": None, "once": False, "down": False, "failed": 0}

        def write(data):
            state["n"] += 1
            if state["n"] == state["fail_at"] or state["down"]:
                state["down"], state["failed"] = not state["once"], state["failed"] + 1
                real.write(data[:len(data) // 2])
                raise OSError(errno.ENOSPC, "No space left on device")
            return real.write(data)
        paper._ledger_stream = SimpleNamespace(write=write, truncate=real.truncate, seek=real.seek, flush=real.flush, fileno=real.fileno, close=real.close)
        self.addCleanup(real.close)
        self.addCleanup(paper._timestamps.close)
        return paper, state

    def run_with_files(self, paper, ms):
        for _ in range(ms // 100):
            self.run_for(100)
            paper._files_step(self.now)

    def file_is_the_ledger(self, paper):
        """Every row once, in order, none cut short."""
        from crypto_stat_arb.models import json_default
        written = [json.loads(line) for line in (paper.output_dir / "ledger_stream.jsonl").read_text().splitlines()]
        self.assertEqual([r["ledger_event_id"] for r in written], [r["ledger_event_id"] for r in self.oms.ledger.events])
        self.assertEqual(written, [json.loads(json.dumps(r, default=json_default)) for r in self.oms.ledger.events])

    def test_a_ledger_file_that_fails_at_any_row_leaves_no_fill_without_a_hedge_or_an_alarm(self):
        """31 Dec, F17. One fill and its hedge; the ledger file fails at each row in turn, once or for 3 s, alone or with the order journal. Before: at 9 of 25 rows no hedge, at 4 of them for good, no alarm."""
        for which, once in (("ledger", True), ("ledger", False), ("both", False)):
            k = 0
            while True:
                k += 1
                self.begin(True)
                paper, state = self.files()
                state.update(n=0, fail_at=k, once=once)
                self.addCleanup(state.update, down=False, fail_at=None)
                write = self.store._write

                def journal(rows, write=write, state=state):
                    if state["down"]:
                        raise __import__("sqlite3").OperationalError("database or disk is full")
                    return write(rows)
                if which == "both":
                    self.store._write = journal
                self.maker_fills()                                                                   # nothing is raised into the stream
                self.settle()
                if not state["failed"]:
                    break
                with self.subTest(which=which, once=once, row=k):
                    self.assertEqual(len(self.events("LEDGER_FILE_FAILED")), 1)
                    self.assertEqual(self.oms.journal_hold(self.now) is not None, True)              # no new entry
                    self.assertEqual(self.quote(f"new-{k}")[0].state, PlanState.CLOSED)
                    self.run_with_files(paper, 3_000 if not once else 100)
                    if which == "ledger":
                        self.assertEqual(self.hedges_at_the_venue(), [Decimal("0.01")])              # the hedge does not wait for this file
                    state["down"] = False
                    self.run_with_files(paper, 3_000)
                    self.assertEqual(self.hedges_at_the_venue(), [Decimal("0.01")])
                    self.sound()
                    self.assertEqual((self.plan.state, self.oms.risk.kill_switch, self.oms.journal_hold(self.now)), (PlanState.CLOSED, False, None))
                    self.assertEqual(len(self.events("LEDGER_FILE_RECOVERED")), 1)
                    self.file_is_the_ledger(paper)
            self.assertGreater(k, 20)

    def test_an_entry_whose_own_rows_cannot_be_written_is_not_sent(self):
        """1 Jan, F17: the hold was asked before the entry's own rows were written, so the entry that found the failure still went out. Each row of an entry in turn; the ledger file alone, the same with a
        full disk and the reserve, and the order journal finding the disk full."""
        import sqlite3
        for which in ("ledger", "ledger, full disk", "journal, full disk"):
            k = refused = 0
            while True:
                k += 1
                self.begin(True)
                paper, state = self.files()
                if "full" in which:
                    self.assertTrue(self.store.make_reserve(1.0))
                if which.startswith("ledger"):
                    state.update(n=0, fail_at=k, once="full" in which)
                self.addCleanup(state.update, down=False, fail_at=None)
                write, route, tries, sent = self.store._write, self.oms.route_strategy_order, [0], []

                def journal(rows):
                    tries[0] += 1
                    if which.startswith("journal") and tries[0] == k:
                        state["failed"] += 1
                        raise sqlite3.OperationalError("database or disk is full")
                    return write(rows)
                self.store._write = journal
                self.oms.route_strategy_order = lambda *a, **kw: (sent.append(state["failed"]), route(*a, **kw))[1]
                plan, order = self.quote("new")
                if not state["failed"]:
                    break
                with self.subTest(which=which, step=k):
                    self.assertNotIn(1, sent)                                                        # handed over only before the failure
                    self.assertIsNotNone(self.oms.journal_hold(self.now))
                    if not sent:
                        refused += 1
                        self.assertEqual((plan.state, order.state in (OrderState.REJECTED, OrderState.CREATED), order.order_id in self.world.orders), (PlanState.CLOSED, True, False))
                    state["down"] = False
                    self.run_with_files(paper, 300)
                    self.file_is_the_ledger(paper)
                    if "full" not in which:
                        self.assertIsNone(self.oms.journal_hold(self.now))
                        self.assertIn(self.quote("next")[1].state, (OrderState.SENT, OrderState.ACKNOWLEDGED))      # the refusal leaves nothing behind
            self.assertGreater(refused, 2 if which.startswith("ledger") else 0)                      # one save per message: the journal has one step before the hand-over

    def test_a_full_disk_uses_the_reserve_and_the_hedge_leaves_during_the_outage(self):
        """31 Dec, F17: a file made at the start and given back when a save finds the disk full. New risk stays refused for the rest of the session."""
        import errno
        import sqlite3
        for first in ("ledger", "journal"):
            with self.subTest(first=first):
                self.begin(True)
                paper, state = self.files()
                self.assertTrue(self.store.make_reserve(1.0))
                reserve = self.store.reserve_path
                self.assertGreaterEqual(reserve.stat().st_blocks * 512, 1_000_000)                   # real bytes, not a hole
                real, write = paper._ledger_stream.write, self.store._write

                def journal(rows):
                    if reserve.exists():
                        raise sqlite3.OperationalError("database or disk is full")
                    return write(rows)

                def ledger(data):
                    if reserve.exists() and first == "ledger":
                        raise OSError(errno.ENOSPC, "No space left on device")
                    return real(data)
                self.store._write, paper._ledger_stream.write = journal, ledger
                self.maker_fills()
                self.settle()
                self.run_with_files(paper, 300)
                self.assertEqual((self.hedges_at_the_venue(), reserve.exists(), len(self.events("DISK_RESERVE_USED"))), ([Decimal("0.01")], False, 1))
                self.assertEqual(self.oms.journal_hold(self.now), "disk_reserve_used")
                self.assertIsNone(self.oms.journal_hold(self.now, closing=True))                     # a closing quote takes risk away
                self.run_with_files(paper, 3_000)
                self.sound()
                self.file_is_the_ledger(paper)

    def test_a_broken_disk_that_is_not_full_does_not_use_the_reserve(self):
        self.begin(True)
        self.assertTrue(self.store.make_reserve(1.0))
        disk = self.disk(1)
        self.maker_fills()
        self.run_for(500)
        self.assertEqual((self.store.reserve_path.exists(), self.events("DISK_RESERVE_USED")), (True, []))
        disk["down"] = False
        self.run_for(500)
        self.sound()

    def test_no_new_risk_while_the_journal_is_behind(self):
        self.begin(True)
        disk = self.disk(1)
        self.maker_fills()
        plan2, quote = self.quote("op-2")
        self.assertEqual((plan2.state, quote.state, len(self.events("NEW_RISK_HELD_JOURNAL"))), (PlanState.CLOSED, OrderState.CREATED, 1))
        self.assertFalse(self.oms.journal_ready(self.now))
        disk["down"] = False
        self.run_for(300)
        self.assertTrue(self.oms.journal_ready(self.now))
        self.assertEqual(self.world.net(), Decimal("0"))

    def copy_of(self, name):
        """What a process that dies now leaves: the rows written for good, and the venues."""
        import copy
        import sqlite3
        path = self.path.with_name(name)
        with sqlite3.connect(path) as to:
            self.reader.backup(to)
        to.close()
        return path, copy.deepcopy(self.world)

    def policy(self, **kw):
        self.oms.residual_policy = __import__("dataclasses").replace(self.oms.residual_policy, **kw)

    def handed_over(self):
        return [p for p in self.points if p[0] == self.handed and p[1] not in ("CANCEL", "QUERY")]

    def test_a_cancel_asked_for_meanwhile_is_sent_at_once(self):
        """23 Dec, F4a (18 Dec it waited for the disk)."""
        for how in ("withdraw", "sweep"):
            for known in (False, True):                                                              # the journal fails at the cancel itself, or is already known to be behind
                with self.subTest(how=how, known=known):
                    self.begin(True)
                    plan2, other = self.quote("op-2")
                    self.settle()
                    disk = self.disk(1)
                    if known:
                        self.maker_fills()
                    self.oms._persist(plan2, self.now, "TEST_ROW")
                    if how == "withdraw":
                        self.assertTrue(self.oms.withdraw_quote(other.order_id, self.now, "test"))
                    else:
                        self.oms.activate_kill_switch(reason="test", now_ns=self.now, operator_id="t", keep_risk_reducing=True)
                    self.settle()
                    self.assertEqual((self.cancels.count(other.order_id), other.state), (1, OrderState.CANCELLED))
                    self.run_for(500)
                    self.assertFalse(self.oms.journal_ready(self.now))
                    self.assertNotEqual({c["order_id"]: c["state"] for c in self.on_disk(plan2.parent_id)[0]["children"]}[other.order_id], "CANCELLED")       # its row waits
                    disk["down"] = False
                    self.run_for(500)
                    self.assertEqual((self.cancels.count(other.order_id), self.store._held), (1, []))
                    self.assertEqual({c["order_id"]: c["state"] for c in self.on_disk(plan2.parent_id)[0]["children"]}[other.order_id], "CANCELLED")

    def test_the_kill_switch_in_an_outage_cancels_every_quote_at_once_and_sends_nothing_else(self):
        for on in (False, True):
            with self.subTest(on=on):
                self.begin(on)
                quotes = [self.quote("op-2")[1], self.quote("op-3", maker="BINANCE")[1]]
                self.settle()
                disk = self.disk(1)
                self.maker_fills()
                self.points.clear()
                self.oms.activate_kill_switch(reason="test", now_ns=self.now, operator_id="t")
                self.settle()
                self.assertEqual((sorted(self.cancels), {q.state for q in quotes}), (sorted(q.order_id for q in quotes), {OrderState.CANCELLED}))
                self.run_for(3_000)
                self.assertEqual((self.handed_over() if self.GATEWAY else [p for p in self.points if p[0] == "send"], len(self.cancels)), ([], 2))
                disk["down"] = False
                self.run_for(3_000)
                self.sound()                                                                         # the fill of before is closed once the disk is back

    def test_an_order_past_its_age_is_cancelled_in_an_outage(self):
        self.begin(True)
        self.oms.order_lifetime_ns = 2_000 * MS
        plan2, other = self.quote("op-2")
        self.settle()
        disk = self.disk(1)
        self.maker_fills()
        self.run_for(1_000)
        self.assertEqual(self.cancels, [])
        self.run_for(1_500)
        self.assertEqual((self.cancels, other.state), ([other.order_id], OrderState.CANCELLED))
        disk["down"] = False
        self.run_for(500)
        self.sound()

    def test_with_the_rate_limit_used_up_a_cancel_leaves_in_an_outage_and_a_queued_order_does_not(self):
        from crypto_stat_arb.execution import RateLimitPolicy, VenueRouteStatus
        self.begin(True)
        plan2, other = self.quote("op-2")
        self.settle()
        status = self.oms.router.route_status.setdefault("BINANCE", VenueRouteStatus())
        status.refresh_window(self.now)
        status.rate_limit_policy, status.allow_risk_reducing_rate_limit_override, status.rate_limit_used = RateLimitPolicy.QUEUE, False, status.rate_limit_capacity
        self.oms.router.route_status["BYBIT"].rate_limit_used = self.oms.router.route_status["BYBIT"].rate_limit_capacity
        self.maker_fills()                                                                           # its hedge waits for the limit
        self.settle()
        self.assertEqual((self.hedges_at_the_venue(), [p.request.venue for p in self.oms.router._pending]), ([], ["BINANCE"]))
        disk = self.disk(1)
        self.oms._persist(plan2, self.now, "TEST_ROW")
        self.assertTrue(self.oms.withdraw_quote(other.order_id, self.now, "test"))
        self.settle()
        self.assertEqual((self.cancels, other.state), ([other.order_id], OrderState.CANCELLED))
        self.run_for(1_500)                                                                          # a new window: there is room again
        self.assertEqual((self.hedges_at_the_venue(), self.oms.journal_ready(self.now)), ([], False))
        disk["down"] = False
        self.run_for(1_000)
        self.assertEqual(self.hedges_at_the_venue(), [Decimal("0.01")])
        self.sound()

    def test_a_quote_whose_amend_is_out_is_withdrawn_in_an_outage(self):
        self.begin(True)
        self.oms.amend_enabled = True
        for status in self.oms.router.route_status.values():
            status.supports_replace = True
        plan2, other = self.quote("op-2")
        self.settle()
        for a in self.adapters.values():
            a.transport = lambda p, t=a.transport: [] if p["action"] == "REPLACE" else t(p)              # accepted, not confirmed
        self.assertEqual(self.oms.request_amend(other.order_id, Decimal("60070"), self.now), "REQUESTED")
        self.settle()
        self.assertEqual(other.state, OrderState.AMEND_PENDING)
        disk = self.disk(1)
        self.maker_fills()
        self.assertTrue(self.oms.withdraw_quote(other.order_id, self.now, "test"))
        self.settle()
        self.assertEqual(sorted(self.cancels), sorted(o.order_id for o in plan2.children))               # the old order and the replacement the venue may have made
        disk["down"] = False
        self.run_for(500)
        self.assertEqual([o for o in plan2.children if o.state in (OrderState.ACKNOWLEDGED, OrderState.AMEND_PENDING, OrderState.SENT)], [])

    def test_a_fill_is_hedged_after_a_long_outage_though_an_amend_was_never_confirmed(self):
        """23 Dec: the residual clock ran out during the outage, the hedge became an unwind, and a plan with an unconfirmed replacement is never unwound."""
        for first in ("fill", "outage"):
            for away_ms, trip in ((3_000, False), (12_000, False), (12_000, True)):
                with self.subTest(first=first, away_ms=away_ms, trip=trip):
                    self.begin(True)
                    self.oms.amend_enabled = True
                    for status in self.oms.router.route_status.values():
                        status.supports_replace = True
                    for a in self.adapters.values():
                        a.transport = lambda p, t=a.transport: [] if p["action"] == "REPLACE" else t(p)      # accepted, never confirmed
                    self.assertEqual(self.oms.request_amend(self.maker.order_id, Decimal("60070"), self.now), "REQUESTED")
                    self.settle()
                    disk = self.disk(1)
                    if first == "outage":                                       # the amend times out while the journal is down
                        self.oms._persist(self.plan, self.now, "TEST_ROW")
                        self.run_for(2_500)
                    self.maker_fills()
                    self.settle()
                    self.run_for(away_ms - 1_000)
                    if trip:                                                    # the breaker trips while the hedge waits: it orders the unwind that can't come
                        self.oms.escalate_open_chains(self.now, "breaker trip")
                    self.run_for(1_000)
                    self.assertNotEqual(self.world.net(), 0)
                    disk["down"] = False
                    self.run_for(10_000)
                    self.assertEqual(self.world.net(), 0)
                    self.assertEqual(sum(o.order_role == "HEDGE" and o.filled_quantity > 0 for o in self.plan.children), 1)
                    back = self.events("JOURNAL_SAVE_RECOVERED")[-1]["ts_ns"]
                    self.assertGreaterEqual(self.events("HEDGE_SUBMIT")[-1]["ts_ns"], back)      # stamped when it left, not when its timer fell due during the outage

    def test_a_short_outage_cancels_nothing_also_after_a_quiet_spell(self):
        for limit in (None, 2_000):
            with self.subTest(limit=limit):
                self.begin(True)
                self.policy(journal_outage_limit_ns=limit and limit * MS)
                plan2, other = self.quote("op-2")
                self.settle()
                self.run_for(10_000)                                                                 # nothing happens for longer than the limit
                disk = self.disk(1)
                self.maker_fills()
                self.run_for(100)
                disk["down"] = False
                self.run_for(3_000)
                self.assertEqual((self.cancels, other.state, self.events("JOURNAL_OUTAGE_ALARM")), ([], OrderState.ACKNOWLEDGED, []))
                self.assertLess(self.events("JOURNAL_SAVE_RECOVERED")[0]["down_ns"], 500 * MS)

    def test_an_outage_past_the_limit_leaves_no_quote_and_repeats_what_is_open_and_how_long(self):
        from crypto_stat_arb.alerting import alert_record
        for on in (False, True):
            with self.subTest(on=on):
                self.begin(on)
                self.policy(journal_outage_limit_ns=2_000 * MS)
                quotes = [self.quote("op-2")[1], self.quote("op-3", maker="BINANCE")[1]]
                self.settle()
                disk = self.disk(1)
                self.maker_fills()
                self.run_for(1_900)
                self.assertEqual((self.cancels, self.events("JOURNAL_OUTAGE_ALARM")), ([], []))
                self.run_for(400)
                self.assertEqual((sorted(self.cancels), {q.state for q in quotes}), (sorted(q.order_id for q in quotes), {OrderState.CANCELLED}))
                (first,) = self.events("JOURNAL_OUTAGE_ALARM")
                self.assertEqual((Decimal(str(first["open_base"])), first["open_plans"]), (Decimal("0.01"), 1))
                self.assertGreater(first["oldest_open_s"], 1.5)
                self.assertIn("0.01", alert_record(first)["reason"])                                 # what the operator's channel gets
                self.run_for(122_000, 1_000)
                rows = self.events("JOURNAL_OUTAGE_ALARM")
                self.assertEqual(len(rows), 3)
                self.assertGreater(rows[1]["oldest_open_s"], 60)
                self.oms._journal_down["operator"] = "flatten"                                       # an operator acted
                self.run_for(122_000, 1_000)
                self.assertEqual((len(self.events("JOURNAL_OUTAGE_ALARM")), len(self.cancels)), (3, 2))
                self.assertEqual([p for p in self.points if p[0] == "send" and "BINANCE" in p[1]][1:], [])       # op-3's quote only: no hedge left
                disk["down"] = False
                self.run_for(8_000)
                self.sound()

    def test_without_the_limit_the_other_quotes_stay_however_long_it_lasts(self):
        self.begin(True)
        plan2, other = self.quote("op-2")
        self.settle()
        self.disk(1)
        self.maker_fills()
        self.run_for(200_000, 1_000)
        self.assertEqual((self.cancels, other.state, self.events("JOURNAL_OUTAGE_ALARM")), ([], OrderState.ACKNOWLEDGED, []))

    def test_a_fill_that_comes_before_the_cancel_is_hedged_once_when_the_disk_is_back(self):
        for on in (False, True):
            with self.subTest(on=on):
                self.begin(on)
                self.policy(journal_outage_limit_ns=1_000 * MS)
                self.oms.hedge_policy = __import__("dataclasses").replace(self.oms.hedge_policy, retry_limit=1)
                disk = self.disk(1)
                self.oms._persist(self.plan, self.now, "TEST_ROW")
                self.oms._journal_failed(__import__("sqlite3").OperationalError("disk I/O error"), self.now) if self.oms._journal_down is None else None
                self.fills_first = "0.01"
                self.run_for(1_500)
                self.assertEqual(set(self.cancels), {self.maker.order_id})
                self.maker_fills()                                                                   # its report comes after the cancel left
                self.run_for(500)
                self.assertEqual(self.hedges_at_the_venue(), [])
                disk["down"] = False
                self.run_for(3_000)
                self.assertEqual(self.hedges_at_the_venue(), [Decimal("0.01")])
                self.sound()

    def hedges_at_the_venue(self, world=None):
        return [o["filled"] for o in (world or self.world).orders.values() if o["venue"] == "BINANCE" and o["filled"]]

    def test_a_restart_in_the_middle_of_an_outage_finds_no_unknown_order(self):
        for how in ("limit", "kill"):
            for gap_ms in (50, 30_000):
                with self.subTest(how=how, gap_ms=gap_ms):
                    self.begin(True)
                    self.policy(journal_outage_limit_ns=1_000 * MS)
                    others = [self.quote("op-2")[1], self.quote("op-3", maker="BINANCE")[1]]
                    self.settle()
                    self.disk(1)
                    self.maker_fills()
                    if how == "kill":
                        self.oms.activate_kill_switch(reason="test", now_ns=self.now, operator_id="t")
                    self.run_for(1_500)
                    self.assertEqual(len(self.cancels), 2)
                    path, world = self.copy_of(f"middle_{how}_{gap_ms}.sqlite")                      # the disk knows neither the fill nor the cancels
                    oms = self.restart_from(path, world, gap_ms)
                    self.assertEqual((world.net(), world.refused, set(oms._restart_unreconciled), dict(oms._restart_account_problems)), (Decimal("0"), [], set(), {}))
                    known = {o.order_id for p in oms.plans.values() for o in p.children}
                    self.assertEqual(set(world.orders) - known, set())
                    self.assertEqual({o.state for p in oms.plans.values() for o in p.children if o.order_id in {x.order_id for x in others}}, {OrderState.CANCELLED})

    def test_the_free_space_is_read_at_the_start_and_on_its_period_and_low_space_holds_new_risk_only(self):
        """23 Dec, F5."""
        from crypto_stat_arb.alerting import alert_record
        self.begin(True)
        self.assertEqual(self.events("DISK_SPACE"), [])                                              # absent: never read
        free = [900e6]
        self.store.free_bytes = lambda: free[0]
        self.oms.disk_space = {"warn_mb": 500.0, "hold_mb": 100.0, "every_s": 10.0}
        self.run_for(200)
        self.assertEqual([(e["free_mb"], e["state"]) for e in self.events("DISK_SPACE")], [(900.0, "OK")])
        self.assertEqual(self.events("DISK_SPACE_LOW"), [])
        free[0] = 400e6
        self.run_for(10_000)
        self.assertEqual([e["state"] for e in self.events("DISK_SPACE_LOW")], ["WARN"])
        self.assertIn("400 MB free", alert_record(self.events("DISK_SPACE_LOW")[0])["reason"])
        self.assertIsNone(self.oms.journal_hold(self.now))
        free[0] = 50e6
        self.run_for(10_000)
        self.assertEqual([e["state"] for e in self.events("DISK_SPACE_LOW")], ["WARN", "HOLD"])
        plan2, quote = self.quote("op-2")
        self.assertEqual((plan2.state, quote.state, self.events("NEW_RISK_HELD_JOURNAL")[0]["reason"]), (PlanState.CLOSED, OrderState.CREATED, "disk_space_low"))
        self.assertEqual((self.oms.journal_hold(self.now), self.oms.journal_hold(self.now, closing=True)), ("disk_space_low", None))
        self.maker_fills()                                                                           # a fill is hedged as ever
        self.settle()
        self.sound()
        free[0] = 900e6
        self.run_for(10_000)
        self.assertEqual((len(self.events("DISK_SPACE_RECOVERED")), self.oms.journal_hold(self.now)), (1, None))

    def test_a_cancel_and_a_closing_quote_go_when_the_space_is_low(self):
        from dataclasses import replace
        from test_oms import opportunity
        self.begin(True)
        self.maker_fills()
        self.settle()
        _, resting = self.quote("op-2")
        self.settle()
        self.oms.disk_space, self.store.free_bytes = {"warn_mb": 500.0, "hold_mb": 100.0, "every_s": 10.0}, lambda: 1e6
        self.run_for(100)
        self.assertTrue(self.oms.withdraw_quote(resting.order_id, self.now, "test"))
        self.settle()
        self.assertEqual(self.cancels, [resting.order_id])
        close = self.oms.execute(replace(opportunity(), opportunity_id="op-close", observed_ts_ns=self.now), self.books, maker_venue="BYBIT", close_pair=True)
        self.assertNotIn("disk_space_low", [e["reason"] for e in self.events("NEW_RISK_HELD_JOURNAL")])
        self.assertTrue(close.children[0].reduce_only)

    def test_a_full_disk_is_a_failed_save_like_any_other(self):
        """The database itself has no room left (sqlite's own "database or disk is full"), not a stand-in error."""
        for on in (False, True):
            with self.subTest(on=on):
                self.begin(on)
                pages = self.store.connection.execute("PRAGMA page_count").fetchone()[0]
                self.store.connection.execute(f"PRAGMA max_page_count = {pages}")
                filler = 0
                while self.oms._journal_down is None and filler < 400:                               # rows until the last page is full
                    self.oms._persist(self.plan, self.now, "TEST_ROW", note="x" * 500)
                    filler += 1
                self.assertIn("full", self.events("JOURNAL_SAVE_FAILED")[0]["reason"])
                self.maker_fills()
                self.settle()
                self.run_for(1_000)
                self.assertEqual(self.hedges_at_the_venue(), [])
                self.assertEqual(self.oms.ledger.positions[("BYBIT", "BTC-USDT-SPOT")], Decimal("-0.01"))
                self.store.connection.execute("PRAGMA max_page_count = 1000000")
                self.run_for(2_000)
                self.assertEqual((self.hedges_at_the_venue(), len(self.events("JOURNAL_SAVE_RECOVERED"))), ([Decimal("0.01")], 1))
                self.sound()

    def test_a_stop_with_the_hedge_partly_filled_then_a_restart_hedges_the_rest_once(self):
        """23 Dec, F6: every other stop test has a venue that fills a hedge whole."""
        for on in (False, True):
            for gap_ms in (50, 30_000):
                self.begin(on)
                self.world.part = Decimal("0.006")
                copies = []

                def stop(what, p):
                    copies.append((what, *self.copy_of(f"part_{on}_{gap_ms}_{len(copies)}.sqlite")))
                self.on_point = stop
                self.maker_fills()
                self.settle()
                self.on_point = None
                stop("the end", "")
                partly = 0
                for i, (what, path, world) in enumerate(copies):
                    before = self.hedges_at_the_venue(world)
                    partly += before == [Decimal("0.006")]
                    with self.subTest(on=on, gap_ms=gap_ms, point=i, what=what, before=before):
                        oms = self.restart_from(path, world, gap_ms)
                        self.assertEqual((world.net(), world.refused), (Decimal("0"), []))
                        if before:
                            self.assertEqual(self.hedges_at_the_venue(world), [Decimal("0.006"), Decimal("0.004")])       # the rest, once
                        booked = {o.order_id: o.filled_quantity for p in oms.plans.values() for o in p.children if o.filled_quantity}
                        self.assertEqual(booked, {k: o["filled"] for k, o in world.orders.items() if o["filled"]})
                        fills = [e for e in oms.ledger.events if e["event_type"] == "FILL"]
                        self.assertEqual(len(fills), len({(e["order_id"], str(e.get("cumulative_filled_quantity", e.get("fill_id")))) for e in fills}))
                        self.assertEqual(oms.plans[self.plan.parent_id].state, PlanState.CLOSED)
                self.assertGreater(partly, 1)

    def part_fills(self, on, retries, parts, backoff_ms=250):
        """One quote whose hedges fill `parts`, one part per hedge, the rest of each cancelled; `retries` hedges may follow the first."""
        from dataclasses import replace
        self.begin(on)
        self.oms.hedge_policy = replace(self.oms.hedge_policy, retry_limit=retries, retry_backoff_ns=backoff_ms * MS)
        left, send = [Decimal(p) for p in parts], self.adapters["BINANCE"].transport

        def transport(p):
            if p["action"] == "SUBMIT":
                self.world.part = left.pop(0) if left else None
            return send(p)
        self.adapters["BINANCE"].transport = transport

    def let_time_pass(self, ms=1_500, step=100):
        for _ in range(ms // step):
            self.now += step * MS
            self.oms.advance_time(self.now, self.books)
            self.settle()

    def chain_of(self, oms, parent_id=None):
        (chain,) = oms.hedge_chains[parent_id or self.plan.parent_id].values()
        return chain, [o for o in oms.plans[parent_id or self.plan.parent_id].children if o.order_id in oms._chain_children[chain.chain_id]]

    def test_a_stop_at_every_point_of_part_filled_hedges_at_every_retry_count(self):
        """24 Dec, F12: the restart asks the venue about every order again. The end of a hedge that is on the disk already was decided a second time: with two retries allowed the restart raised (RETRYING -> RETRYING)."""
        for retries, parts in ((0, ["0.006"]), (1, ["0.006"]), (2, ["0.006"]), (2, ["0.004", "0.003"]), (3, ["0.006"]), (3, ["0.003", "0.002", "0.002"]), (2, ["0"]), (3, ["0", "0.006"])):
            for on in (False, True):
                self.part_fills(on, retries, parts)
                self.world.fill(self.maker.order_id, "0.01")
                copies = [("the venue filled", *self.copy_of("f12_filled.sqlite"))]                             # before we know anything
                self.on_point = lambda what, p: None if what == "row" else copies.append((what, *self.copy_of(f"f12_{len(copies)}.sqlite")))      # a row alone changes nothing on the disk
                self.maker_fills()
                self.settle()
                self.let_time_pass()
                self.on_point = None
                copies.append(("the end", *self.copy_of("f12_end.sqlite")))
                self.assertEqual((self.world.net(), self.plan.state), (Decimal("0"), PlanState.CLOSED))
                self.assertEqual(self.chain_of(self.oms)[0].retries, min(retries, len(parts)))                 # without a stop: one retry for each part
                for gap_ms in (50, 30_000):
                    for i, (what, kept, left) in enumerate(copies):
                        path, world = kept.with_name(f"{gap_ms}_{kept.name}"), __import__("copy").deepcopy(left)
                        path.write_bytes(kept.read_bytes())                                                    # a restart writes to its disk
                        world.part = None                                                                      # a part meant for the hedge that was just leaving
                        saved = self.saved_chain(path)
                        with self.subTest(retries=retries, parts=parts, on=on, gap_ms=gap_ms, point=i, what=what, saved=saved):
                            oms = self.restart_from(path, world, gap_ms, policy=self.oms.hedge_policy)
                            self.assertEqual((world.net(), world.refused), (Decimal("0"), []))                 # flat, nothing sent twice
                            booked = {o.order_id: o.filled_quantity for p in oms.plans.values() for o in p.children if o.filled_quantity}
                            self.assertEqual(booked, {k: o["filled"] for k, o in world.orders.items() if o["filled"]})
                            self.assertEqual(oms.plans[self.plan.parent_id].state, PlanState.CLOSED)
                            chain, sent = self.chain_of(oms)
                            self.assertLessEqual(sum(self.hedges_at_the_venue(world)), Decimal("0.01"))
                            self.assertLessEqual(len(sent), retries + 1)
                            self.assertGreaterEqual(chain.retries, saved[1])                                   # carried over, never given back
                            if chain.outcome.startswith("hedged"):
                                self.assertEqual(chain.retries, len(sent) - 1)                                 # and none used up by a report that says nothing new
                                self.assertEqual(sum(1 for o in sent if o.filled_quantity) , len(self.hedges_at_the_venue(world)))

    def saved_chain(self, path):
        """(state, retries used) of the hedge chain on this disk; ("", 0) before there is one."""
        import sqlite3
        db = sqlite3.connect(path)
        rows = [json.loads(r[0]) for r in db.execute("SELECT payload_json FROM plan_events WHERE parent_id = ? AND event_type = 'HEDGE_CHAIN' ORDER BY version", (self.plan.parent_id,))]
        db.close()
        return (rows[-1]["chain"]["state"], rows[-1]["chain"]["retries"]) if rows else ("", 0)

    def test_a_restart_with_the_second_hedge_out_does_not_take_the_first_ones_end_for_its_end(self):
        """24 Dec, F12: the venue's account does not list the second hedge yet. Its chain waits for that order's own answer: no third hedge, no unwind beside it, no retry used."""
        for retries in (1, 2, 3):
            for never_placed_s in (None, 2.0):
                with self.subTest(retries=retries, never_placed_s=never_placed_s):
                    self.part_fills(False, retries, ["0.006"])
                    stops = []
                    self.on_point = lambda what, p: stops.append(self.copy_of(f"second_{len(stops)}.sqlite")) if what == "at the venue" else None
                    self.maker_fills()
                    self.settle()
                    self.let_time_pass()
                    self.on_point = None
                    path, world = stops[1]                                                                   # the second hedge is at the venue, its answer never came
                    second = [k for k, o in world.orders.items() if o["venue"] == "BINANCE"][1]
                    world.unlisted = {second}
                    oms = self.restart_from(path, world, 50, policy=self.oms.hedge_policy, never_placed_s=never_placed_s)
                    self.assertEqual((self.hedges_at_the_venue(world), world.net()), ([Decimal("0.006"), Decimal("0.004")], Decimal("0")))
                    chain, sent = self.chain_of(oms)
                    self.assertEqual((chain.retries, len(sent), chain.outcome), (1, 2, "hedged_reconciled"))

    def test_the_stream_repeats_the_end_of_a_hedge_that_was_decided_already(self):
        """24 Dec, F12, no restart: Binance's stream says once more that the first, part-filled hedge has ended: while the retry waits, and while the second hedge is out and slow to answer. Until then the first
        was an error the router swallowed, the second a third order: 0.004 over-hedged."""
        if not self.GATEWAY:
            return                                                                                           # without the gateway an answer is in before anything else happens
        for retries in (1, 2, 3):
            for second_out in (False, True):
                with self.subTest(retries=retries, second_out=second_out):
                    self.part_fills(False, retries, ["0.006"])
                    self.maker_fills()
                    self.answer("BINANCE", "reserved")
                    (first,) = self.hedges(self.plan)
                    if second_out:
                        self.now += 260 * MS
                        self.oms.advance_time(self.now, self.books)
                        self.assertEqual(len(self.hedges(self.plan)), 2)
                    self.now += 5 * MS
                    n = self.router.deliver("BINANCE", binance_order(first.order_id, "EXPIRED", "0.006", self.now // MS), self.now)
                    self.assertEqual((n, self.router.counters.get("query_owed_reducer_refused", 0)), (1, 0))
                    if second_out:
                        for _ in range(5):                                                                   # half a second without the second hedge's answer
                            self.now += 100 * MS
                            self.oms.advance_time(self.now, self.books)
                    self.settle()
                    self.let_time_pass()
                    self.assertEqual((self.hedges_at_the_venue(), self.world.net()), ([Decimal("0.006"), Decimal("0.004")], Decimal("0")))
                    chain, sent = self.chain_of(self.oms)
                    self.assertEqual((chain.retries, len(sent), chain.outcome, self.plan.state), (1, 2, "hedged_reconciled", PlanState.CLOSED))

    def test_a_late_fill_told_by_a_repeat_is_still_counted(self):
        """24 Dec, F12: while the retry waits, the first hedge's end comes again with more filled: the retry is for what is left, and nothing is raised."""
        if not self.GATEWAY:
            return
        self.part_fills(False, 2, ["0.006"])
        self.maker_fills()
        self.answer("BINANCE", "reserved")
        (first,) = self.hedges(self.plan)
        self.world.orders[first.order_id]["filled"] = Decimal("0.008")
        self.now += 5 * MS
        self.router.deliver("BINANCE", binance_order(first.order_id, "EXPIRED", "0.008", self.now // MS), self.now)
        self.let_time_pass()
        self.assertEqual((self.hedges_at_the_venue(), self.world.net(), self.plan.state), ([Decimal("0.008"), Decimal("0.002")], Decimal("0"), PlanState.CLOSED))
        self.assertEqual(sum(1 for e in self.ledger.events if e["event_type"] == "HEDGE_LATE_FILL"), 1)

    def test_a_hedge_sent_ahead_of_its_save_is_sent_again_by_a_restart(self):
        """23 Dec, F7: why a hedge waits for the disk. A test-only path lets it go while the save fails; the process stops; the restart knows the fill from the venue and nothing of the hedge."""
        for reusable in (False, True):                                                               # the venue refuses a used order id, or only one still open
            for case, already in (("full", "0.01"), ("partial", "0.006"), ("unknown", "0.01")):
                for gap_ms in (50, 30_000):
                    with self.subTest(reusable=reusable, case=case, gap_ms=gap_ms):
                        self.begin(True)
                        self.world.ids_reusable = reusable
                        self.world.part = Decimal(already) if case == "partial" else None
                        self.disk(1)
                        save_held = self.oms._save_held
                        self.oms._save_held = lambda *a, **k: (save_held(*a, **k), True)[1]
                        self.oms.journal_ready = lambda now: True
                        if case == "unknown":                                                        # the venue has it and its answer never came
                            for a in self.adapters.values():
                                def lost(p, t=a.transport):
                                    t(p)
                                    raise TimeoutError("no answer")
                                a.transport = lost
                        stopped = []
                        self.on_point = lambda what, p: stopped.append(self.copy_of("ahead.sqlite")) if what == "at the venue" and not stopped else None
                        self.maker_fills()
                        self.settle()
                        self.on_point = None
                        ((path, world),) = stopped
                        self.assertEqual(self.hedges_at_the_venue(world), [Decimal(already)])
                        oms = self.restart_from(path, world, gap_ms)
                        self.assertEqual((sum(self.hedges_at_the_venue(world)), world.net()), (Decimal("0.01") + Decimal(already), Decimal(already)))      # hedged again in full: open the other way
                        self.assertEqual(list(oms._restart_account_problems), ["BINANCE"])            # it is reported and holds new risk, and nothing closes it

    def test_an_amend_caught_by_a_failed_save_is_never_sent_and_the_old_quote_stays_the_one(self):
        for on in (False, True):
            for first in range(1, 30):
                self.begin(on)
                self.oms.amend_enabled = True
                for status in self.oms.router.route_status.values():
                    status.supports_replace = True
                disk = self.disk(first)
                with self.subTest(on=on, first=first):
                    said = self.oms.request_amend(self.maker.order_id, Decimal("60070"), self.now)
                    self.settle()
                    if not disk["failed"]:
                        break
                    self.assertIn(said, ("REQUESTED", "REFUSED:journal_save_failed"))
                    if [p for p in self.points if p[0] == "send"]:                                    # the request was out before this step
                        continue
                    self.assertEqual(self.oms.request_amend(self.maker.order_id, Decimal("60080"), self.now).split(":")[0], "REFUSED")
                    self.run_for(300)
                    self.assertEqual([p for p in self.points if p[0] == "send"], [])
                    disk["down"] = False
                    self.run_for(8_000)
                    self.assertEqual((self.maker.state, self.oms.risk.kill_switch), (OrderState.ACKNOWLEDGED, False))
                    self.assertEqual([o.state for o in self.plan.children[1:] if o.state not in (OrderState.REJECTED, OrderState.CANCELLED)], [])
                    self.maker_fills()
                    self.settle()
                    self.run_for(500)
                    self.sound()
            self.assertGreater(first, 1)
            self.assertLess(first, 29)

    def test_fills_that_come_one_after_another_while_the_disk_is_away_are_all_hedged(self):
        for on in (False, True):
            with self.subTest(on=on):
                self.begin(on)
                self.oms.hedge_policy = __import__("dataclasses").replace(self.oms.hedge_policy, retry_limit=1)
                disk = self.disk(1)
                for cum, status in (("0.004", "PartiallyFilled"), ("0.004", "PartiallyFilled"), ("0.01", "Filled")):
                    self.maker_fills(cum, status)
                    self.run_for(200)
                self.assertEqual(self.oms.ledger.positions[("BYBIT", "BTC-USDT-SPOT")], Decimal("-0.01"))
                disk["down"] = False
                self.run_for(1_000)
                self.assertEqual((self.world.net(), self.world.refused, self.store._held, self.plan.state), (Decimal("0"), [], [], PlanState.CLOSED))
                self.assertEqual(sum(o.filled_quantity for o in self.plan.children if o.order_role == "HEDGE"), Decimal("0.01"))

    def test_a_hedge_the_venue_refused_is_unwound_once_whatever_save_fails(self):
        """The unwind waits for the disk and uses up none of its attempts meanwhile."""
        for on in (False, True):
            for first in range(1, 90):
                self.begin(on)
                real, refused = self.world.submit, []

                def submit(p):
                    if str(p["venue"]) == "BINANCE" and not refused:
                        refused.append(p["order_id"])
                        return [{"event_type": "REJECTED", "reason": "binance -2019: Margin is insufficient."}]
                    return real(p)
                self.world.submit = submit
                disk = self.disk(first)
                with self.subTest(on=on, first=first):
                    self.maker_fills()
                    self.settle()
                    self.run_for(4_000)
                    disk["down"] = False
                    self.run_for(8_000)
                    self.assertEqual((self.world.net(), self.world.refused, self.store._held, self.plan.state), (Decimal("0"), [], [], PlanState.CLOSED))
                    self.assertEqual((self.oms.risk.kill_switch, self.oms.unwind_exhausted_alarms), (False, {}))
                    self.assertLessEqual(self.plan.unwind_attempts, 2)
                if not disk["failed"]:
                    break
            self.assertGreater(first, 2)
            self.assertLess(first, 89)

    def test_a_stop_is_latched_and_saved_when_the_disk_is_back(self):
        import sqlite3
        from dataclasses import replace
        self.begin(True)
        self.oms.residual_policy = replace(self.oms.residual_policy, persist_stops=True)
        self.oms.ledger.extra_event_listeners.append(self.oms._save_kill_switch_state)
        real, away = self.store.connection, [True]

        class Away:
            def __getattr__(me, name):
                if away[0] and name in ("execute", "executemany"):
                    raise sqlite3.OperationalError("disk I/O error")
                return getattr(real, name)

            def __enter__(me):
                return real.__enter__()

            def __exit__(me, *a):
                return real.__exit__(*a)
        self.store.connection = Away()
        self.oms.activate_kill_switch(reason="test", now_ns=self.now, operator_id="t")
        self.assertTrue(self.oms.risk.kill_switch)
        self.assertEqual(self.reader.execute("SELECT name FROM session_stops").fetchall(), [])
        away[0] = False
        self.run_for(300)
        self.assertEqual(self.reader.execute("SELECT name, active FROM session_stops").fetchall(), [("kill_switch", 1)])
        self.assertEqual((self.store._held_stops, self.store._held), ({}, []))

    def test_the_alarm_leaves_the_process(self):
        from crypto_stat_arb.alerting import alert_record
        self.begin(True)
        disk = self.disk(1)
        self.maker_fills()
        (failed,) = self.events("JOURNAL_SAVE_FAILED")
        self.assertIn("disk I/O error", alert_record(failed)["reason"])
        disk["down"] = False
        self.run_for(200)
        self.assertIsNotNone(alert_record(self.events("JOURNAL_SAVE_RECOVERED")[0]))

    def test_a_fill_with_no_hedge_is_on_disk_at_the_end_of_its_report(self):
        self.begin(True)
        self.books.clear()
        self.oms._books.clear()                                                        # no hedge book: the hedge waits
        self.world.fill(self.maker.order_id, "0.01")
        self.router.deliver("BYBIT", bybit_order(self.maker.order_id, "Filled", "0.01", self.now // MS), self.now)
        self.assertEqual([p for p in self.points if p[0] == self.handed], [])
        self.assertEqual([p for p in self.points if p[0] == "disk"], [("disk", sum(1 for p in self.points if p[0] == "row"))])
        self.assertFalse(self.store._held)
        plan, kinds = self.on_disk()
        self.assertEqual(plan["children"][0]["filled_quantity"], "0.01")
        self.assertIn("ORDER_STATE_UPDATE_APPLIED", kinds)
        from test_fill_triggered import books
        self.books.update(books())
        for _ in range(3):
            self.now += 10 * MS
            self.oms.advance_time(self.now, self.books)
            self.settle(1)
        self.assertEqual(self.world.net(), Decimal("0"))

    def test_several_fills_in_one_message_each_hedge_leaves_after_its_own_save(self):
        self.begin(True)
        plan2, maker2 = self.quote("op-2")
        self.settle()
        self.points.clear()
        at = []

        def look(what, p):
            if what == self.handed:
                at.append({pid: self.on_disk(pid)[0]["children"][0]["filled_quantity"] for pid in (self.plan.parent_id, plan2.parent_id)})
        self.on_point = look
        for m in (self.maker, maker2):
            self.world.fill(m.order_id, "0.01")
        self.now += MS
        msg = bybit_order(self.maker.order_id, "Filled", "0.01", self.now // MS)
        msg["data"] += bybit_order(maker2.order_id, "Filled", "0.01", self.now // MS)["data"]
        self.assertEqual(self.router.deliver("BYBIT", msg, self.now), 2)
        self.settle()
        a, b = self.plan.parent_id, plan2.parent_id
        self.assertEqual(at, [{a: "0.01", b: "0"}, {a: "0.01", b: "0.01"}])
        self.assertEqual((self.world.net(), self.world.refused, len(self.hedges(self.plan)), len(self.hedges(plan2))), (Decimal("0"), [], 1, 1))
        self.assertFalse(self.store._held)

    def test_a_second_fill_that_comes_while_the_rows_of_the_first_are_held_is_in_the_same_save_and_hedged_once(self):
        """Nothing the venues do makes this happen today (a report is handled to its end); the order of things if it ever does."""
        self.begin(True)
        plan2, maker2 = self.quote("op-2")
        self.settle()
        self.points.clear()
        save, once = self.store.save, [True]

        def during(plan, ts, kind, /, **kw):
            save(plan, ts, kind, **kw)
            if once and plan is self.plan:
                once.clear()
                self.assertTrue(self.store.holding)
                self.router.deliver("BYBIT", bybit_order(maker2.order_id, "Filled", "0.01", self.now // MS), self.now)
        self.store.save = during
        self.world.fill(maker2.order_id, "0.01")
        self.maker_fills()
        self.settle()
        self.assertEqual((self.world.net(), self.world.refused, len(self.hedges(self.plan)), len(self.hedges(plan2))), (Decimal("0"), [], 1, 1))
        self.assertEqual((self.store._held, self.store.holding), ([], False))
        for p in (self.plan, plan2):
            versions = [r[0] for r in self.reader.execute("SELECT version FROM plan_events WHERE parent_id = ? ORDER BY event_ordinal", (p.parent_id,))]
            self.assertEqual(versions, list(range(1, len(versions) + 1)))

    def test_an_error_inside_the_report_still_leaves_its_rows_on_disk(self):
        for on in (False, True):
            with self.subTest(on=on):
                self.begin(on)
                react = self.oms._fill_triggered_react
                self.oms._fill_triggered_react = lambda *a: (_ for _ in ()).throw(RuntimeError("test"))
                with self.assertRaisesRegex(RuntimeError, "test"):
                    self.maker_fills()
                self.oms._fill_triggered_react = react
                self.assertEqual(self.on_disk()[0]["children"][0]["filled_quantity"], "0.01")
                self.assertEqual((self.store._held, self.store.holding), ([], False))

    def test_a_stop_of_the_session_is_saved_at_once_and_a_read_writes_what_is_held_first(self):
        self.begin(True)
        with self.store.together():
            self.store.save(self.plan, self.now, "TEST_ROW", x=1)
            self.store.save_stop("kill_switch", True, self.now, {})
            self.assertEqual(self.reader.execute("SELECT name FROM session_stops").fetchall(), [("kill_switch",)])
            self.assertNotIn("TEST_ROW", self.on_disk()[1])                            # the stop does not carry half a report with it
            self.assertEqual(self.store.events(self.plan.parent_id)[-1]["event_type"], "TEST_ROW")
            self.assertIn("TEST_ROW", self.on_disk()[1])


class OneSavePerFillOnTheLoop(OneSavePerFill):
    GATEWAY = False


# ---- 23 Dec (order F10): oms.message_one_save and oms.hedge_lane_early, both OFF -------------------------------------------------------------------------------------------------------------
def _per_message(kind, entry):
    from crypto_stat_arb.session import _one_save_per_message
    return _one_save_per_message(kind)(entry)


class OrderGatewayHedgeEarly(OrderGateway):
    """Every test of the gateway again with the lane opened early, and what is new."""
    EARLY = True

    def start(self, **kw):
        super().start(**kw)
        self.assertIs(self.oms.router.gateway["hedge_early"], False)                  # off unless asked for
        self.oms.router.gateway["hedge_early"] = self.EARLY
        return self

    def two_hedges(self):
        """Two plans filled one after the other: the first hedge is on the wire, the second waits for the lane."""
        self.start()
        a, b = self.resting(), self.resting("op-2")
        self.fill(a[1])
        self.fill(b[1])
        (first,), (second,) = self.hedges(a[0]), self.hedges(b[0])
        self.assertEqual(self.out("BINANCE", "reserved"), ("SUBMIT", first.order_id))
        return a[0], b[0], first, second

    def test_the_waiting_hedge_of_another_plan_leaves_before_the_reply_is_handled(self):
        for early in (False, True):
            self.EARLY = early
            plan1, plan2, first, second = self.two_hedges()
            seen, finish = [], self.adapters["BINANCE"].finish
            self.adapters["BINANCE"].finish = lambda *a: (seen.append(self.out("BINANCE", "reserved")), finish(*a))[1]
            self.answer("BINANCE", "reserved")
            self.assertEqual(seen, [("SUBMIT", second.order_id) if early else None])
            self.assertEqual((first.state, self.out("BINANCE", "reserved")), (OrderState.FILLED, ("SUBMIT", second.order_id)))
            self.answer("BINANCE", "reserved")
            self.assertEqual((plan1.state, plan2.state, len(self.sent("SUBMIT", "BINANCE"))), (PlanState.CLOSED, PlanState.CLOSED, 2))
            self.assertEqual(self.oms.router.gateway["counters"]["hedges_sent_early"], int(early))

    def test_a_second_hedge_of_the_same_plan_waits_for_the_first_ones_reply_to_be_handled(self):
        self.start()
        plan, maker = self.resting()
        self.fill(maker, "0.004", "PartiallyFilled")
        (first,) = self.hedges(plan)
        router, seen = self.oms.router, []
        g = router.gateway
        again = lambda parent, oid: {"kind": "SUBMIT", "request": type("R", (), {"parent_order_id": parent, "order_id": oid})(), "lane": ("BINANCE", "reserved"), "keys": {oid}, "sent_perf_ns": None}
        waiting = again(plan.parent_id, "same-plan")
        g["items"].append(waiting)                                                    # whatever the OMS does: the lane itself keeps one hedge of a plan out at a time
        finish = self.adapters["BINANCE"].finish
        self.adapters["BINANCE"].finish = lambda *a: (seen.append(self.out("BINANCE", "reserved")), g["items"].remove(waiting), finish(*a))[2]
        self.answer("BINANCE", "reserved")
        self.assertEqual((seen, first.state), ([None], OrderState.FILLED))

    def test_only_a_hedge_goes_early_never_a_question_or_a_cancel(self):
        self.start()
        a, b, c = self.resting(oid="op-1"), self.resting("op-2"), self.resting("op-3")
        self.assertTrue(self.oms.withdraw_quote(a[1].order_id, self.now, "test"))     # out on BYBIT's reserved lane
        self.assertTrue(self.oms.withdraw_quote(b[1].order_id, self.now, "test"))     # waits behind it
        self.oms.owe_venue_query(c[1], self.now)
        self.oms.advance_time(self.now, self.books)                                   # so does a question
        seen, finish = [], self.adapters["BYBIT"].finish
        self.adapters["BYBIT"].finish = lambda *x: (seen.append(self.out("BYBIT", "reserved")), finish(*x))[1]
        for _ in range(3):
            self.answer("BYBIT", "reserved")
        self.assertEqual((seen, self.out("BYBIT", "reserved"), len(self.sent("QUERY"))), ([None, None], None, 1))

    def test_a_lost_answer_a_refusal_and_a_part_fill_of_the_first_leave_the_second_hedged_once(self):
        for answer in (ConnectionError("lost"), [{"event_type": "REJECTED", "reason": "no"}],
                       [{"event_type": "CANCELLED", "cumulative_filled_quantity": "0.004", "average_price": "60000"}]):
            with self.subTest(answer=str(answer)):
                plan1, plan2, first, second = self.two_hedges()
                self.answers[("SUBMIT", first.order_id)] = answer
                self.answers[("QUERY", first.order_id)] = [{"event_type": "FILLED", "cumulative_filled_quantity": "0.01", "average_price": "60000"}]
                self.answer("BINANCE", "reserved")
                self.assertIn(("SUBMIT", second.order_id), [(x["kind"], x["request"].order_id) for x in self.oms.router._gateway_orders() if x["sent_perf_ns"] is not None])
                for _ in range(200):
                    self.now += 100 * MS
                    self.oms.advance_time(self.now, self.books)
                    self.oms.enforce_residual_limits(self.now, self.books)
                    for key in self.lanes:
                        if self.lanes[key].out:
                            self.answer(*key)
                ids = [x[2] for x in self.wire if x[0] == "SUBMIT"]
                self.assertEqual(len(ids), len(set(ids)))                             # no order sent twice
                self.assertEqual((ids.count(second.order_id), len(self.hedges(plan2)), plan2.state, plan2.residual_base), (1, 1, PlanState.CLOSED, Decimal("0")))
                self.assertEqual((plan1.state, plan1.residual_base), (PlanState.CLOSED, Decimal("0")))

    def test_the_streams_report_of_the_second_before_its_own_reply_and_before_the_firsts_handling(self):
        plan1, plan2, first, second = self.two_hedges()
        finish = self.adapters["BINANCE"].finish

        def late(*a):                                                                 # while the first reply is being handled the second hedge is already filled at the venue
            self.adapters["BINANCE"].finish = finish
            return finish(*a)
        self.adapters["BINANCE"].finish = late
        self.answer("BINANCE", "reserved")
        self.router.deliver("BINANCE", {"e": "ORDER_TRADE_UPDATE", "E": self.now // MS, "T": self.now // MS, "o": {"s": "BTCUSDT", "c": second.order_id, "S": "BUY", "o": "LIMIT", "f": "IOC", "q": "0.01", "p": "60001",
                                        "ap": "60000", "x": "TRADE", "X": "FILLED", "i": 1, "l": "0.01", "z": "0.01", "L": "60000", "T": self.now // MS, "t": 1, "n": "0", "N": "USDT", "m": False}}, self.now)
        self.answer("BINANCE", "reserved")
        self.assertEqual((len(self.fills_of(first)), len(self.fills_of(second)), plan1.state, plan2.state), (1, 1, PlanState.CLOSED, PlanState.CLOSED))

    def test_a_hedge_gone_early_that_a_stop_sweep_then_wants_back_is_asked_to_cancel_and_booked(self):
        """The one difference for a sweep: the hedge is on the wire and no longer in the queue. The sweep treats it as it treats any request that is out."""
        plan1, plan2, first, second = self.two_hedges()
        finish = self.adapters["BINANCE"].finish

        def sweep(*a):
            self.oms.cancel_all_orders(reason="test", now_ns=self.now) if hasattr(self.oms, "cancel_all_orders") else self.oms.activate_kill_switch(reason="test", now_ns=self.now, operator_id="t")
            return finish(*a)
        self.adapters["BINANCE"].finish = sweep
        self.answer("BINANCE", "reserved")
        self.adapters["BINANCE"].finish = finish
        for _ in range(8):
            for key in self.lanes:
                if self.lanes[key].out:
                    self.answer(*key)
        self.assertEqual((len(self.fills_of(first)), len(self.fills_of(second)), len(self.sent("SUBMIT", "BINANCE"))), (1, 1, 2))


class OneSavePerMessage(OneSavePerFill):
    """Every test of the single save again with every message of the loop saved in one step and the hedge lane opened early, and what is new."""
    KINDS = ("market", "venue")
    QUOTE_STEPS = 2
    _wake = _per_message("venue", GatewayBase._wake)
    fill = _per_message("venue", GatewayBase.fill)
    quote = _per_message("market", GatewayBase.quote)

    def begin(self, on, **kw):
        """The rows of a message are first tried at the hand-over, so a disk that has gone stops the hedge there, and that uses one retry of its chain (as with oms.fill_one_save). One here;
        the profiles' own two in the classes named At_<profile> at the end of this file (F12)."""
        super().begin(on, **kw)
        self.policy(message_one_save=self.KINDS if on else ())
        self.oms.hedge_policy = __import__("dataclasses").replace(self.oms.hedge_policy, retry_limit=1)
        if self.GATEWAY:
            self.oms.router.gateway["hedge_early"] = on
        return self

    def day(self):
        """Two quotes, one of them withdrawn, and a fill that is hedged."""
        out = [self.quote("op-2"), self.quote("op-3")]
        self.settle()
        _per_message("market", lambda s: s.oms.withdraw_quote(out[1][1].order_id, s.now, "test"))(self)
        self.settle()
        self.maker_fills()
        self.settle()
        return out

    def test_the_same_rows_in_the_same_order_and_fewer_steps(self):
        got = {}
        for on in (False, True):
            self.begin(on)
            self.day()
            rows = [r[1:] for r in self.dump()[0]]
            got[on] = (rows, self.dump()[1], sum(1 for w, _ in self.points if w == "disk"))
        self.assertEqual(got[True][0], got[False][0])
        self.assertEqual(got[True][1], got[False][1])
        self.assertLess(got[True][2] * 3, got[False][2])

    def test_an_amend_and_its_reply_make_the_same_rows_and_the_amend_is_on_the_disk_when_it_leaves(self):
        got = {}
        for on in (False, True):
            self.begin(on)
            self.oms.amend_enabled = True
            self.adapters["BYBIT"].transport = lambda p: [{"event_type": "REPLACED"}, {"event_type": "ACKNOWLEDGED"}]
            at_the_hand_over = []
            if not self.GATEWAY:
                self.adapters["BYBIT"].transport = lambda p: self.point("send", p) or [{"event_type": "REPLACED"}, {"event_type": "ACKNOWLEDGED"}]
            self.on_point = lambda what, d: at_the_hand_over.append((len(self.on_disk()[0]["children"]), list(self.store._held))) if what == self.handed else None
            self.assertEqual(_per_message("market", lambda s: s.oms.request_amend(s.maker.order_id, Decimal("60070.0"), s.now))(self), "REQUESTED")
            self.settle()
            self.on_point = None
            self.assertEqual(at_the_hand_over, [(2, [])])
            self.assertEqual([o.state for o in self.plan.children][-1], OrderState.ACKNOWLEDGED)
            got[on] = (*self.dump(), sum(1 for w, _ in self.points if w == "disk"))
        self.assertEqual(got[True][:2], got[False][:2])
        self.assertLess(got[True][2] * 2, got[False][2])

    def test_a_quote_is_two_steps_and_a_hedges_reply_is_one(self):
        self.begin(True)
        self.quote("op-2")
        self.assertEqual([w for w, _ in self.points if w in ("disk", self.handed)], ["disk", self.handed, "disk"])
        self.settle()
        self.maker_fills()
        self.points.clear()
        self.answer("BINANCE", "reserved")
        self.assertEqual([w for w, _ in self.points if w == "disk"], ["disk"])
        self.assertGreater(sum(1 for w, _ in self.points if w == "row"), 5)

    def test_at_every_hand_over_and_every_stop_the_disk_knows_each_order_the_venues_have(self):
        """A quote, a cancel, a hedge: whatever is at a venue is in the plan on the disk, so a restart asks about it and never sends it again."""
        for on in (False, True):
            self.begin(on)
            looks = []

            def look(what, detail):
                self.assertFalse(what == self.handed and self.store._held)
                known = {c["order_id"] for (text,) in self.reader.execute("SELECT snapshot_json FROM parent_plans") for c in json.loads(text)["children"]}
                self.assertLessEqual({oid for oid in self.world.orders}, known, what)
                looks.append(what)
            self.on_point = look
            self.day()
            self.on_point = None
            self.assertGreater(looks.count(self.handed), 2)

    def test_a_stop_between_the_early_hedge_and_the_rows_of_the_reply_before_it(self):
        """The first hedge's reply is in, the second hedge has left, the first one's rows are not on the disk: a restart asks about the first, sends nothing twice and loses nothing."""
        self.begin(True)
        plan2, other = self.quote("op-2")
        self.settle()
        self.world.fill(self.maker.order_id, "0.01")
        self.fill(self.maker)
        self.world.fill(other.order_id, "0.01")
        self.fill(other)
        copies = []
        finish = self.adapters["BINANCE"].finish

        def stop(*a):
            if not copies:
                f, x = self.lanes[("BINANCE", "reserved")].out[0]                     # the second hedge, already with the worker
                self.world.submit(x[1]["request"].to_dict())
                copies.append(self.copy_of("between.sqlite"))
                self.world.orders.pop(x[1]["request"].order_id)
            return finish(*a)
        self.adapters["BINANCE"].finish = stop
        self.answer("BINANCE", "reserved")
        ((path, world),) = copies
        self.assertEqual(sum(1 for o in world.orders.values() if o["venue"] == "BINANCE"), 2)
        for gap_ms in (50,):
            oms = self.restart_from(path, world, gap_ms)
            self.assertEqual((world.net(), world.refused, sum(1 for o in world.orders.values() if o["venue"] == "BINANCE")), (Decimal("0"), [], 2))
            self.assertEqual({p.state for p in oms.plans.values()}, {PlanState.CLOSED})

    def test_an_error_of_the_database_inside_a_message_is_raised_and_the_message_is_not_run_again(self):
        import sqlite3
        self.begin(True)
        runs = []

        def body(s):
            runs.append(1)
            raise sqlite3.OperationalError("no such table")
        with self.assertRaisesRegex(sqlite3.OperationalError, "no such table"):
            _per_message("market", body)(self)
        self.assertEqual((len(runs), self.events("JOURNAL_SAVE_FAILED")), (1, []))

    def test_many_plans_faults_and_answers_in_any_order(self):
        """Six quotes filled in any order, replies late and out of order between the lanes, answers lost before and after the venue took the order: flat, every order once."""
        import random
        early = 0
        for seed in range(25):
            with self.subTest(seed=seed):
                rng = random.Random(seed)
                self.begin(True)
                self.oms.hedge_policy = __import__("dataclasses").replace(self.oms.hedge_policy, retry_limit=1)
                makers = [self.maker] + [self.quote(f"op-{i}")[1] for i in range(2, 7)]
                self.settle(12)
                for a in self.adapters.values():
                    inner = a.transport

                    def flaky(p, inner=inner):
                        lost = p["action"] == "SUBMIT" and p["time_in_force"] != "GTC" and rng.random() < 0.25
                        if lost and rng.random() < 0.5:
                            raise ConnectionError("lost before the venue")
                        out = inner(p)
                        if lost:
                            raise ConnectionError("the answer was lost")
                        return out
                    a.transport = flaky
                rng.shuffle(makers)
                todo = [m for m in makers if m.state == OrderState.ACKNOWLEDGED]
                self.assertGreater(len(todo), 2)
                while todo or any(lane.out for lane in self.lanes.values()):
                    ready = [k for k in self.lanes if self.lanes[k].out]
                    if todo and (not ready or rng.random() < 0.6):
                        m = todo.pop()
                        self.world.fill(m.order_id, "0.01")
                        self.fill(m)
                    else:
                        self.answer(*rng.choice(ready), ms=rng.randint(1, 40))
                early += self.oms.router.gateway["counters"]["hedges_sent_early"] if self.GATEWAY else 0
                self.run_for(8_000)
                self.assertEqual((self.world.net(), self.world.refused, self.store._held), (Decimal("0"), [], []))
                self.assertEqual(sum(o.filled_quantity for p in self.oms.plans.values() for o in p.children), sum(o["filled"] for o in self.world.orders.values()))
        self.assertGreater(early, 10)


class OneSavePerMessageOnTheLoop(OneSavePerMessage):
    """The same without the gateway: every request blocks the loop, as v1_20 runs today."""
    GATEWAY = False
    test_a_quote_is_two_steps_and_a_hedges_reply_is_one = None
    test_a_stop_between_the_early_hedge_and_the_rows_of_the_reply_before_it = None
    test_many_plans_faults_and_answers_in_any_order = None


# ---- 24 Dec (F12d): the stop and restart classes at the pinned profiles' own hedge settings, read from the profiles (until then every one of them typed one retry or none, and the profiles allow two)
_OWN_RETRIES = ("test_a_stop_at_every_point_of_part_filled_hedges_at_every_retry_count", "test_a_restart_with_the_second_hedge_out_does_not_take_the_first_ones_end_for_its_end",
                "test_the_stream_repeats_the_end_of_a_hedge_that_was_decided_already", "test_a_late_fill_told_by_a_repeat_is_still_counted")
for _cls in (OrderGateway, OneSavePerFill, OneSavePerFillOnTheLoop, AmendedFillHedgedFirst, AmendedFillHedgedFirstNoGateway, AmendedFillWhileTheAmendIsOut):
    at_pinned_hedge_settings(_cls, globals(), leave_out=[n for n in _OWN_RETRIES if hasattr(_cls, n)])
for _cls in (OrderGatewayHedgeEarly, OneSavePerMessage, OneSavePerMessageOnTheLoop):                       # switches no pinned profile sets: at the candidate's settings
    at_pinned_hedge_settings(_cls, globals(), leave_out=[n for n in _OWN_RETRIES if hasattr(_cls, n)], only="perp_perp_maker_taker_v1_20")
del _cls
