"""Perpetual venue message semantics: native status / reason code -> the shared order-lifecycle events (order_state_machine.Kind).

Bybit linear (V5 private order stream, orderStatus + rejectReason), Binance USD-M (ORDER_TRADE_UPDATE x/X, REST error code) and, K3 (27 Nov), OKX v5 SWAP (orders channel state, REST sCode; spec only).
Shared vocabulary: order_state_machine.State / Kind (backtester names; OMS02 names: CANCEL_PENDING = CANCEL_REQUESTED, TIMED_OUT = UNKNOWN).

Every row says WHERE it comes from:
    observed   seen in the ollog TESTNET logs (counts are produced by scripts/perp_message_semantics.py from the recorded runs)
    spec       NOT seen in any log. The mapping is taken from the venue's documented behaviour and is unverified here.
               It exists so that an unmapped status raises instead of being guessed; it is not evidence about the venue.

A PostOnly (maker-only) order that would take liquidity maps to REJECT with label 'postonly_reject' on both venues, never to a normal cancel:
    Bybit linear   orderStatus Cancelled with rejectReason EC_PostOnlyWillTakeLiquidity, no 'New' before it (observed).
    Binance USD-M  GTX: REST error -5022 on the place request, no order is created, no stream event (observed on testnet);
                   a stream status EXPIRED on a GTX order that was not cancelled by us would also be 'postonly_reject' (spec, not observed).

A status or reason that is not in the table raises UnmappedVenueStatus (code ORDER_TRANSITION_UNEXPECTED); nothing falls back to 'cancelled'.

Retry (Phase C, 8 Nov 2026): every REJECT row says whether the SAME request may be sent again (Mapped.retry_permitted). Only a transient refusal that created no order
(a rate limit, an IOC that found nothing inside its cap, a cap breached before dispatch: the last two are engine rows, not venue codes) is retryable. A margin, minimum-size, reduce-only or position-mode refusal, a PostOnly refusal and any generic reject are not: the same request would be refused
again, or the cause is unknown, and a blind resend of a hedge is not allowed. Not retryable on a hedge means the hedge goes to the unwind path, not that it is dropped.
`classify_reject` is the one entry point the OMS uses for every reject; a reason it cannot place is UNCLASSIFIED and not retryable (fail closed), and the unclassified count is reported.
Moved from new_backtest/venue_semantics_perp.py (a re-export stays there until Phase F); the table rows are unchanged.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import NamedTuple

from .order_state_machine import Kind

ERROR_CODE = "ORDER_TRANSITION_UNEXPECTED"
BYBIT = "bybit_linear"
BINANCE = "binance_futures"
OKX = "okx_swap"                # K3 (owner 27 Nov, "yes, global") / K3B (28 Nov): OKX v5 SWAP on the demo environment, a full venue (post-only maker, amend, IOC hedge, reduce-only)


class UnmappedVenueStatus(ValueError):
    code = ERROR_CODE

    def __init__(self, market: str, status: str, reason: str):
        super().__init__(f"{ERROR_CODE}: unmapped {market} status={status!r} reason/code={reason!r}")
        self.market, self.status, self.reason = market, status, reason


@dataclass(frozen=True)
class Mapped:
    kind: Kind                  # shared event kind
    label: str                  # finer meaning: ack | cancel_confirmed | postonly_reject | fill | partial_fill | ...
    basis: str                  # observed | spec
    terminal: bool
    note: str = ""

    @property
    def retry_permitted(self) -> bool | None:
        """For a REJECT row: may the same request be sent again. None for every other kind (not a reject)."""
        return (self.label in RETRYABLE_LABELS) if self.kind is Kind.REJECT else None


RETRYABLE_LABELS = frozenset({"rate_limit", "ioc_unfilled", "price_cap_exceeded", "journal_save_failed"})      # transient, no order created; everything else that rejects is not retried blind


# (market, native status, reason/code) -> Mapped.  reason "*" = any reason NOT listed explicitly for that status.
_T: dict[tuple[str, str, str], Mapped] = {}


def _row(market, status, reason, kind, label, basis, terminal, note=""):
    _T[(market, status, reason)] = Mapped(kind, label, basis, terminal, note)


# ---- Bybit linear, private order stream ------------------------------------------------------------
_row(BYBIT, "New", "EC_NoError", Kind.ACK, "ack", "observed", False)
_row(BYBIT, "Cancelled", "EC_PerCancelRequest", Kind.CANCEL_CONFIRM, "cancel_confirmed", "observed", True)
_row(BYBIT, "Cancelled", "EC_PostOnlyWillTakeLiquidity", Kind.REJECT, "postonly_reject", "observed", True,
     "arrives as Cancelled with no preceding New: the order never rested. Not a user cancel.")
_row(BYBIT, "Filled", "EC_NoError", Kind.FILL, "fill", "observed", True)
_row(BYBIT, "PartiallyFilled", "EC_NoError", Kind.FILL, "partial_fill", "spec", False)
_row(BYBIT, "PartiallyFilledCanceled", "EC_PerCancelRequest", Kind.CANCEL_CONFIRM, "cancel_confirmed_after_partial", "spec", True,
     "seen in the SPOT export, not in the perp logs")
# Bybit self-match prevention (V5 docs, enum page, read 6 Dec 2026; UNCONFIRMED on a live response): rejectReason EC_BySelfMatch / EC_StopBySelfMatch, and cancelType CancelBySmp (read in
# map_stream_update through cancel_source). Until 6 Dec this table held EC_SelfMatchPrevention, which the docs do not name.
BYBIT_SMP_REASONS = frozenset({"EC_BySelfMatch", "EC_StopBySelfMatch"})
BYBIT_SMP_CANCEL_TYPE = "CancelBySmp"
for _r in sorted(BYBIT_SMP_REASONS):
    _row(BYBIT, "Cancelled", _r, Kind.CANCEL_CONFIRM, "stp_cancel", "spec", True, "self-match prevention: venue cancel, not ours")
_row(BYBIT, "Cancelled", "EC_ReduceOnlyRejected", Kind.REJECT, "reduce_only_reject", "spec", True)
_row(BYBIT, "Rejected", "*", Kind.REJECT, "reject_other", "spec", True)
# REST ret codes on the place request (no order is created)
_row(BYBIT, "REST", "110094", Kind.REJECT, "min_order_value_reject", "observed", True, "order value below the venue minimum (5 USDT on testnet); not a PostOnly event")
_row(BYBIT, "REST", "110007", Kind.REJECT, "margin_insufficient", "spec", True, "code number from the venue's documentation, unverified here")
_row(BYBIT, "REST", "110017", Kind.REJECT, "reduce_only_reject", "spec", True, "code number from the venue's documentation, unverified here")
_row(BYBIT, "REST", "110025", Kind.REJECT, "position_mode_reject", "spec", True, "code number from the venue's documentation, unverified here")
_row(BYBIT, "REST", "10006", Kind.REJECT, "rate_limit", "spec", True, "no order created, retryable; code number unverified here")

# ---- Binance USD-M, user data stream (ORDER_TRADE_UPDATE) and REST -------------------------------
_row(BINANCE, "NEW", "*", Kind.ACK, "ack", "observed", False)
_row(BINANCE, "PARTIALLY_FILLED", "*", Kind.FILL, "partial_fill", "observed", False)
_row(BINANCE, "FILLED", "*", Kind.FILL, "fill", "observed", True)
_row(BINANCE, "CANCELED", "*", Kind.CANCEL_CONFIRM, "cancel_confirmed", "observed", True)
_row(BINANCE, "EXPIRED", "gtx_not_ours", Kind.REJECT, "postonly_reject", "spec", True,
     "GTX order expired with no fill and no cancel requested by us. Not observed: on testnet the same event was a REST -5022")
_row(BINANCE, "EXPIRED", "*", Kind.CANCEL_CONFIRM, "expired", "spec", True, "time-in-force expiry that is not a GTX refusal")
_row(BINANCE, "EXPIRED_IN_MATCH", "*", Kind.CANCEL_CONFIRM, "stp_cancel", "spec", True, "self-trade prevention expiry: venue cancel, not ours")
_row(BINANCE, "REJECTED", "*", Kind.REJECT, "reject_other", "spec", True)
_row(BINANCE, "REST", "-5022", Kind.REJECT, "postonly_reject", "observed", True, "GTX would take liquidity: refused on REST, no order created, no stream event")
_row(BINANCE, "REST", "-2019", Kind.REJECT, "margin_insufficient", "spec", True, "code number from the venue's documentation, unverified here")
_row(BINANCE, "REST", "-2022", Kind.REJECT, "reduce_only_reject", "spec", True, "code number from the venue's documentation, unverified here")
_row(BINANCE, "REST", "-4024", Kind.REJECT, "price_band_reject", "observed", True,
     "limit price outside the venue's price band (\"Limit price can't be lower than ...\"): seen on testnet 23 Nov 2026 (A3 T8, a hedge sell at half the bid); no order created")
_row(BINANCE, "REST", "-4061", Kind.REJECT, "position_mode_reject", "spec", True, "position side does not match the account's position mode; unverified here")
_row(BINANCE, "REST", "-1003", Kind.REJECT, "rate_limit", "spec", True, "no order created, retryable; code number unverified here")
_row(BINANCE, "REST", "-1015", Kind.REJECT, "rate_limit", "spec", True, "order-rate limit; no order created; code number unverified here")

# ---- OKX v5 SWAP (K3, owner 27 Nov): private `orders` channel `state` and REST sCode. NOTHING here is observed yet: no OKX demo order has been sent. The four codes are the ones read in OKX's
# v5 docs (EEA copy, 27 Nov); every other OKX code is UNCLASSIFIED (not retried, fail closed) until a demo run shows the venue's real texts, as T8 did for Bybit and Binance.
# The states take any reason: OKX's order push carries no reject reason field (a refusal is an sCode on the place request).
_row(OKX, "live", "*", Kind.ACK, "ack", "spec", False)
_row(OKX, "partially_filled", "*", Kind.FILL, "partial_fill", "spec", False)
_row(OKX, "filled", "*", Kind.FILL, "fill", "spec", True)
_row(OKX, "canceled", "*", Kind.CANCEL_CONFIRM, "cancel_confirmed", "spec", True, "an IOC that ended unfilled at the submit is the engine row ioc_expired_unfilled (testnet.map_order_state), not this row")
_row(OKX, "canceled", "post_only_31", Kind.REJECT, "postonly_reject", "observed", True,
     "B3 (3 Dec): post-only cancelled by OKX with cancelSource 31 'The post-only order will take liquidity in taker orders' (v5 docs; demo drill 2 Dec S4). Used only with okx_postonly_cancel_source")
_row(OKX, "mmp_canceled", "*", Kind.CANCEL_CONFIRM, "mmp_cancel", "spec", True, "market-maker protection cancel: venue cancel, not ours")
_row(OKX, "canceled", "stp_32", Kind.CANCEL_CONFIRM, "stp_cancel", "spec", True,
     "D9 (owner 5 Dec): self-trade prevention cancel, cancelSource 32 'Self trade prevention' (v5 docs, my.okx.com, order channel, read 5 Dec): venue cancel, not ours; UNCONFIRMED live")
_row(OKX, "REST", "50011", Kind.REJECT, "rate_limit", "spec", True, "too many requests; no order created, retryable; code from the docs, unverified by an order")
_row(OKX, "REST", "50102", Kind.REJECT, "timestamp_reject", "spec", True, "request timestamp expired (more than 30 s off): the clock check, not retried")
_row(OKX, "REST", "51000", Kind.REJECT, "parameter_reject", "spec", True, "parameter error (the docs' example: posSide missing in long/short mode): a configuration error, not retried")
_row(OKX, "REST", "60009", Kind.REJECT, "login_reject", "spec", True, "websocket login failed: the stream is DOWN, never retried in a loop")
# Proof 5b (OKX demo, 4 Dec 2026): the first two OKX codes seen on real orders; both came back unclassified in that run.
_row(OKX, "REST", "51006", Kind.REJECT, "price_band_reject", "observed", True, "order price outside the price limit: seen on demo 4 Dec (proof 5b case 7, a hedge IOC priced outside the band); no order created")
_row(OKX, "REST", "51169", Kind.REJECT, "reduce_only_reject", "observed", True, "no position in this direction to reduce or close: seen on demo 4 Dec (proof 5b, a reduce-only unwind on the flat hedge venue)")

# ---- engine-side refusals (no venue code, so not rows of the venue table above: mapping_table() stays observed / spec only) --------------------
# nothing was executed; the same request may be tried again when the market allows
_ENGINE_REJECTS: dict[str, tuple[str, str]] = {
    "ioc_expired_unfilled": ("ioc_unfilled", "an IOC hedge found nothing to execute inside its price cap"),
    "price_cap_exceeded": ("price_cap_exceeded", "the hedge book moved past the order's worst price before dispatch"),
    "journal_save_failed": ("journal_save_failed", "the order journal could not be written, so the order was never sent (18 Dec); tried again once it can be"),
    "expired_at_release": ("expired_at_release", "a queued request was found, at release, to be no longer worth sending (EMS01); not retried blind"),
}

_STATUS_WITH_ANY_REASON = {(m, s) for (m, s, r) in _T if r == "*"}


def mapping_table() -> list[dict]:
    return [{"market": m, "native_status": s, "reason_or_code": r, "kind": v.kind.value, "label": v.label, "basis": v.basis,
             "terminal": v.terminal, "note": v.note} for (m, s, r), v in sorted(_T.items())]


def map_stream_update(market: str, status: str, reason: str = "", *, tif: str = "", cancel_requested: bool = False, cum_filled: float = 0.0,
                      cancel_source: str = "", okx_postonly_cancel_source: bool = False) -> Mapped:
    """Private-stream order message -> Mapped. Raises UnmappedVenueStatus for anything not in the table.
    B3 (15 Oct gap order, OMS04, 3 Dec): with `okx_postonly_cancel_source` (OFF by default) an OKX post-only cancelled with no fill, no cancel from us and cancelSource 31
    ("The post-only order will take liquidity in taker orders", OKX v5 docs, EEA copy read 3 Dec; seen in the 2 Dec demo drill, step S4) is a post-only REJECT."""
    status, reason = str(status), str(reason or "")
    if market == BINANCE and status == "EXPIRED":
        gtx_refusal = tif.upper() == "GTX" and not cancel_requested and cum_filled <= 0.0
        return _T[(BINANCE, "EXPIRED", "gtx_not_ours" if gtx_refusal else "*")]
    if market == BYBIT and status == "Cancelled" and str(cancel_source) == BYBIT_SMP_CANCEL_TYPE:     # Bybit cancelType CancelBySmp (V5 docs, read 6 Dec; UNCONFIRMED live), whatever the reason
        return _T[(BYBIT, "Cancelled", "EC_BySelfMatch")]
    if market == OKX and status == "canceled" and str(cancel_source) == "32":        # D9 (owner 5 Dec): the venue's self-trade prevention cancel, whatever the order type (docs; UNCONFIRMED live)
        return _T[(OKX, "canceled", "stp_32")]
    if market == OKX and status == "canceled" and tif.lower() == "post_only" and not cancel_requested and cum_filled <= 0.0:
        if okx_postonly_cancel_source and str(cancel_source) == "31":
            return _T[(OKX, "canceled", "post_only_31")]
        # K3B (28 Nov): a post-only OKX cancelled with no fill and no cancel from us is most likely the venue refusing a crossing order, but which cancelSource says so is UNVERIFIED: not mapped (fail
        # closed), so the stream router owes a REST query instead of booking it as a normal cancel. A row is added once a demo order shows the real field.
        raise UnmappedVenueStatus(market, status, "post_only_cancel_not_ours")
    row = _T.get((market, status, reason))
    if row is None and (market, status) in _STATUS_WITH_ANY_REASON:
        row = _T[(market, status, "*")]
    if row is None:
        raise UnmappedVenueStatus(market, status, reason)
    return row


def map_rest_reject(market: str, code: str) -> Mapped:
    row = _T.get((market, "REST", str(code)))
    if row is None:
        raise UnmappedVenueStatus(market, "REST", str(code))
    return row


class RejectClass(NamedTuple):
    label: str                  # table label, or "unclassified"
    retry_permitted: bool       # False when unclassified (fail closed)
    basis: str                  # observed | spec | none
    classified: bool


_UNCLASSIFIED = RejectClass("unclassified", False, "none", False)


def classify_reject(market: str | None, reason: str) -> RejectClass:
    """The one reject classifier. `reason` is a REST code, a stream rejectReason or a text carrying one of them; `market` is BYBIT / BINANCE or None when the adapter does not say.
    Looks for the code as a REST row, then as a stream reason on any status of that market. Anything else is UNCLASSIFIED and not retryable (a simulated adapter's free text lands here)."""
    reason = str(reason or "").strip()
    if not reason:
        return _UNCLASSIFIED
    head = reason.split(":", 1)[0].strip()
    if head in _ENGINE_REJECTS:
        return RejectClass(_ENGINE_REJECTS[head][0], _ENGINE_REJECTS[head][0] in RETRYABLE_LABELS, "engine", True)
    markets = (market,) if market else (BYBIT, BINANCE)                  # K3: OKX is looked up only when the adapter names it (the old default stays two markets: identity)
    for ms, key in _reason_keys(markets, reason):
        for m in ms:
            row = _T.get((m, "REST", key))
            if row is None:
                for (rm, _status, rr), v in _T.items():
                    if rm == m and rr == key and v.kind is Kind.REJECT:
                        row = v
                        break
            if row is not None and row.kind is Kind.REJECT:
                return RejectClass(row.label, bool(row.retry_permitted), row.basis, True)
    return _UNCLASSIFIED


# The live testnet transports (testnet.py) write a venue reject as text, not as the bare code: "binance -2022: ReduceOnly Order is rejected.", "bybit 110007: ...", the same inside an amend's
# text ("amend rejected, order unchanged: bybit 110001: ..."), and a Bybit order's rejectReason as "bybit rejectReason=EC_..." / "..., rejectReason=EC_...". Until 23 Nov 2026 the classifier looked
# up only the whole text, so EVERY live venue reject was UNCLASSIFIED (found by the A3 T8 testnet drill: -4024 and -2022 both unclassified, -2022 although it has a row).
_VENUE_CODE = re.compile(r"\b(bybit|binance|okx)\s+(-?\d+)\s*:", re.IGNORECASE)      # K3: "okx <sCode>: <sMsg>" (testnet.OkxV5SwapDemoTransport writes it so)
_EC_TOKEN = re.compile(r"\bEC_[A-Za-z]+\b")
_VENUE_WORD = {"bybit": BYBIT, "binance": BINANCE, "okx": OKX}


def _reason_keys(markets: tuple, reason: str):
    """The lookup keys a reason carries, in order: the whole text (a bare code or stream reason, as before), then each `<venue> <code>:` code (only for that venue, and only when it is one of
    `markets`), then each EC_ token. A text that names no code stays unclassified (fail closed)."""
    yield markets, reason
    for word, code in _VENUE_CODE.findall(reason):
        m = _VENUE_WORD[word.lower()]
        if m in markets:
            yield (m,), code
    for token in _EC_TOKEN.findall(reason):
        yield markets, token
