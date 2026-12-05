"""Task 3 (perp lifecycle): venue statuses / reason codes -> shared lifecycle events. Message shapes are anonymised: the fields the mapping reads,
with no order, client or exec ids and no prices. Rows marked spec are not claimed to have been observed."""
import sys
import unittest
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from new_backtest.order_state_machine import Kind
from crypto_stat_arb.venue_semantics_perp import (BINANCE, BYBIT, ERROR_CODE, RETRYABLE_LABELS, UnmappedVenueStatus, classify_reject, map_rest_reject, map_stream_update, mapping_table)

# (market, shape of the recorded message, expected kind, expected label)
STREAM_SHAPES = [
    (BYBIT, {"orderStatus": "New", "rejectReason": "EC_NoError"}, Kind.ACK, "ack"),
    (BYBIT, {"orderStatus": "Cancelled", "rejectReason": "EC_PerCancelRequest"}, Kind.CANCEL_CONFIRM, "cancel_confirmed"),
    (BYBIT, {"orderStatus": "Cancelled", "rejectReason": "EC_PostOnlyWillTakeLiquidity"}, Kind.REJECT, "postonly_reject"),
    (BYBIT, {"orderStatus": "Filled", "rejectReason": "EC_NoError"}, Kind.FILL, "fill"),
    (BINANCE, {"X": "NEW"}, Kind.ACK, "ack"),
    (BINANCE, {"X": "PARTIALLY_FILLED"}, Kind.FILL, "partial_fill"),
    (BINANCE, {"X": "FILLED"}, Kind.FILL, "fill"),
    (BINANCE, {"X": "CANCELED"}, Kind.CANCEL_CONFIRM, "cancel_confirmed"),
]


def _args(market, shape):
    return (market, shape.get("orderStatus") or shape.get("X"), shape.get("rejectReason", ""))


@pytest.mark.parametrize("market,shape,kind,label", STREAM_SHAPES)
def test_observed_stream_shapes(market, shape, kind, label):
    m = map_stream_update(*_args(market, shape))
    assert (m.kind, m.label, m.basis) == (kind, label, "observed")


def test_postonly_would_cross_is_a_reject_not_a_cancel_on_both_venues():
    by = map_stream_update(BYBIT, "Cancelled", "EC_PostOnlyWillTakeLiquidity")
    bn_rest = map_rest_reject(BINANCE, "-5022")
    bn_exp = map_stream_update(BINANCE, "EXPIRED", tif="GTX")
    for m in (by, bn_rest, bn_exp):
        assert m.kind == Kind.REJECT and m.label == "postonly_reject"
    assert map_stream_update(BYBIT, "Cancelled", "EC_PerCancelRequest").kind == Kind.CANCEL_CONFIRM


def test_binance_expired_after_our_cancel_or_with_a_fill_is_not_a_postonly_reject():
    assert map_stream_update(BINANCE, "EXPIRED", tif="GTX", cancel_requested=True).label == "expired"
    assert map_stream_update(BINANCE, "EXPIRED", tif="GTX", cum_filled=0.5).label == "expired"
    assert map_stream_update(BINANCE, "EXPIRED", tif="GTC").label == "expired"


def test_expired_in_match_is_a_venue_cancel_labelled_stp():
    m = map_stream_update(BINANCE, "EXPIRED_IN_MATCH")
    assert (m.kind, m.label, m.basis) == (Kind.CANCEL_CONFIRM, "stp_cancel", "spec")


@pytest.mark.parametrize("market,code,label,basis", [
    (BYBIT, "110094", "min_order_value_reject", "observed"), (BINANCE, "-5022", "postonly_reject", "observed"),
    (BYBIT, "110017", "reduce_only_reject", "spec"), (BINANCE, "-2022", "reduce_only_reject", "spec"),
    (BYBIT, "110025", "position_mode_reject", "spec"), (BINANCE, "-4061", "position_mode_reject", "spec"),
    (BYBIT, "110007", "margin_insufficient", "spec"), (BINANCE, "-2019", "margin_insufficient", "spec"),
    (BYBIT, "10006", "rate_limit", "spec"), (BINANCE, "-1003", "rate_limit", "spec")])
def test_rest_reject_codes(market, code, label, basis):
    m = map_rest_reject(market, code)
    assert (m.kind, m.label, m.basis) == (Kind.REJECT, label, basis)


@pytest.mark.parametrize("call", [
    lambda: map_stream_update(BYBIT, "Cancelled", "EC_SomethingNew"),
    lambda: map_stream_update(BYBIT, "Triggered", ""),
    lambda: map_stream_update(BINANCE, "NEW_INSURANCE"),
    lambda: map_rest_reject(BINANCE, "-9999"),
    lambda: map_stream_update("kraken_perp", "NEW")])
def test_unmapped_status_raises_order_transition_unexpected(call):
    with pytest.raises(UnmappedVenueStatus) as e:
        call()
    assert e.value.code == ERROR_CODE == "ORDER_TRANSITION_UNEXPECTED"


def test_table_marks_every_row_observed_or_spec_and_never_defaults_to_cancel():
    rows = mapping_table()
    assert rows and all(r["basis"] in ("observed", "spec") for r in rows)
    assert all(r["label"] != "cancel_confirmed" for r in rows if r["reason_or_code"] == "EC_PostOnlyWillTakeLiquidity")
    spec_rows = [r for r in rows if r["basis"] == "spec"]
    assert spec_rows and all(r["note"] or r["label"] for r in spec_rows)


# ---- Phase C (8 Nov 2026): the table lives in the core, every reject row says whether the same request may be sent again ----

def test_the_backtester_name_is_the_same_module_as_the_core():
    import new_backtest.venue_semantics_perp as old
    import crypto_stat_arb.venue_semantics_perp as core
    assert old is core


def test_every_reject_row_has_a_retry_answer_and_only_transient_refusals_are_retryable():
    rejects = [r for r in mapping_table() if r["kind"] == Kind.REJECT.value]
    assert rejects, "the table has reject rows"
    assert {r["label"] for r in rejects if r["label"] in RETRYABLE_LABELS} == {"rate_limit"}                       # venue rows: only the transient refusal
    assert classify_reject(None, "ioc_expired_unfilled")[:2] == ("ioc_unfilled", True)           # engine rows, kept out of the venue table
    assert classify_reject(None, "price_cap_exceeded")[:2] == ("price_cap_exceeded", True)
    for market, code in ((BYBIT, "10006"), (BINANCE, "-1003"), (BINANCE, "-1015")):
        assert map_rest_reject(market, code).retry_permitted is True
    for market, code in ((BYBIT, "110007"), (BYBIT, "110094"), (BINANCE, "-2019"), (BINANCE, "-5022"), (BINANCE, "-4061")):
        assert map_rest_reject(market, code).retry_permitted is False
    assert map_stream_update(BYBIT, "Cancelled", "EC_PostOnlyWillTakeLiquidity").retry_permitted is False
    assert map_stream_update(BYBIT, "New", "EC_NoError").retry_permitted is None          # not a reject: the question does not apply


@pytest.mark.parametrize("market,reason,label,retry", [
    (None, "-1003", "rate_limit", True), (BINANCE, "-1015", "rate_limit", True), (BYBIT, "10006", "rate_limit", True),
    (BYBIT, "110007", "margin_insufficient", False), (None, "-5022", "postonly_reject", False),
    (BYBIT, "EC_PostOnlyWillTakeLiquidity", "postonly_reject", False),
])
def test_classify_reject_finds_a_code_as_rest_or_stream_reason(market, reason, label, retry):
    v = classify_reject(market, reason)
    assert (v.label, v.retry_permitted, v.classified) == (label, retry, True)


@pytest.mark.parametrize("reason", ["", "no executable liquidity", "residual_breach_hold", "999999", "UNKNOWN_TO_VENUE"])
def test_an_unknown_reason_is_unclassified_and_never_retryable(reason):
    v = classify_reject(None, reason)
    assert (v.label, v.retry_permitted, v.classified, v.basis) == ("unclassified", False, False, "none")


# 23 Nov 2026 (A3 T8 on testnet): the live transports (testnet.py) write a venue reject as TEXT carrying the code; until this fix every one of them was "unclassified".
@pytest.mark.parametrize("market,reason,label,retry", [
    (BINANCE, "binance -4024: Limit price can't be lower than 68.5834.", "price_band_reject", False),          # recorded in the T8 drill (the price is the venue's, not an account value)
    (BINANCE, "binance -2022: ReduceOnly Order is rejected.", "reduce_only_reject", False),                    # recorded in the T8 drill
    (BINANCE, "binance -1015: Too many new orders.", "rate_limit", True),
    (None, "binance -5022: Due to the order could not be executed as maker", "postonly_reject", False),
    (BYBIT, "bybit 110007: ab not enough for new order", "margin_insufficient", False),
    (BYBIT, "bybit 10006: Too many visits!", "rate_limit", True),
    (BYBIT, "amend rejected, order unchanged: bybit 10006: Too many visits!", "rate_limit", True),           # the amend texts carry the code inside
    (BINANCE, "replace target is not open (binance -2022: ReduceOnly Order is rejected.)", "reduce_only_reject", False),
    (BYBIT, "bybit rejectReason=EC_PostOnlyWillTakeLiquidity", "postonly_reject", False),
    (BYBIT, "bybit orderStatus=Cancelled, rejectReason=EC_ReduceOnlyRejected", "reduce_only_reject", False),
])
def test_the_live_transports_reject_texts_are_classified_by_their_code(market, reason, label, retry):
    v = classify_reject(market, reason)
    assert (v.label, v.retry_permitted, v.classified) == (label, retry, True)


@pytest.mark.parametrize("market,reason", [
    (BINANCE, "bybit 110007: ab not enough for new order"),        # a code is read only for the venue the text names, and only when that venue is the order's
    (BYBIT, "binance -2022: ReduceOnly Order is rejected."),
    (BINANCE, "binance -9999: some new venue error"),             # a code with no row stays unclassified (fail closed)
    (None, "-2022 without a venue word: but no colon form"),
    (BYBIT, "bybit orderStatus=Rejected, rejectReason=none"),
    (None, "cancel target is not open"),
])
def test_a_text_without_a_known_code_of_the_orders_venue_stays_unclassified(market, reason):
    v = classify_reject(market, reason)
    assert (v.label, v.retry_permitted, v.classified) == ("unclassified", False, False)



class OkxPostOnlyCancelSourceTests(unittest.TestCase):
    """15 Oct gap order B3 (OMS04, 3 Dec): OKX's post-only cancel, cancelSource 31, is a post-only REJECT when the switch is on; OFF it stays unmapped (fail closed), as before."""

    def test_off_it_stays_unmapped(self):
        from crypto_stat_arb.venue_semantics_perp import OKX, UnmappedVenueStatus, map_stream_update
        with self.assertRaises(UnmappedVenueStatus):
            map_stream_update(OKX, "canceled", "", tif="post_only", cancel_source="31")

    def test_on_cancel_source_31_is_a_post_only_reject_and_nothing_else_is(self):
        from crypto_stat_arb.venue_semantics_perp import OKX, UnmappedVenueStatus, map_stream_update
        row = map_stream_update(OKX, "canceled", "", tif="post_only", cancel_source="31", okx_postonly_cancel_source=True)
        self.assertEqual((row.kind, row.label, row.terminal), (Kind.REJECT, "postonly_reject", True))
        self.assertEqual(map_stream_update(OKX, "canceled", "", tif="post_only", cancel_source="32", okx_postonly_cancel_source=True).label,
                         "stp_cancel")      # self-trade prevention: not a post-only reject. Was unmapped (code unknown, 3 Dec); D9 (owner 5 Dec): cancelSource 32 = self-trade prevention (v5 docs, read 5 Dec)
        self.assertEqual(map_stream_update(OKX, "canceled", "", tif="post_only", cancel_source="31", cancel_requested=True,
                                           okx_postonly_cancel_source=True).label, "cancel_confirmed")                          # ours: a normal cancel

    def test_the_okx_parser_carries_cancel_source(self):
        from decimal import Decimal
        from crypto_stat_arb.private_stream import parse_okx
        msg = {"arg": {"channel": "orders"}, "data": [{"instId": "SOL-USDT-SWAP", "clOrdId": "", "state": "canceled", "ordType": "post_only", "accFillSz": "0", "avgPx": "",
                                                        "uTime": "1", "ordId": "9", "cancelSource": "31"}]}
        rows = [r for r in parse_okx(msg, {"SOL-USDT-SWAP": Decimal("1")}) if r[0] == "order"]
        self.assertEqual(rows[0][1].cancel_source, "31")

    def test_every_venue_states_replace_queue_priority(self):
        from crypto_stat_arb.capabilities import VENUES
        for key, caps in VENUES.items():
            with self.subTest(venue=key):
                self.assertTrue(caps.replace_queue_priority.split(":")[0].split(" ")[0] in ("KEEPS", "LOSES", "NOT_STATED"))
