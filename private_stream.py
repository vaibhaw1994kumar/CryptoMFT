"""Private order streams (owner 23 Nov 2026, "yes, build the private streams"): a live (venue_testnet) session learns of its orders' fills from the venues' own order streams, not only from REST replies,
the maker lifetime and queries. Before this nothing fed ``OMS.ingest_private_stream_update`` and a resting quote's fill was learned at worst at its 15 s lifetime (FOLLOWUP_ITEMS_1_2_23NOV.md item 2).

This module is the ONE place for private order streams (testnet.py is REST only, live_feed.py public data only): extend it, never copy it.

OFF unless a session attaches it (``TradingSession.attach_private_stream``; ``LivePaperSession(private_streams=...)``). Nothing here is built by a replay, internal paper or the simulated adapter.

Pieces
    parse_bybit / parse_binance   one native message -> StreamOrderMsg rows (through venue_semantics_perp.map_stream_update at apply time), liquidity hints and control rows
    PrivateStreamRouter           a StreamOrderMsg -> a PRIVATE_STREAM CanonicalOrderUpdate for the OMS order with that client id; the gap rule; the new-risk block; aggregates
    BybitPrivateStream            wss://stream-testnet.bybit.com/v5/private: auth, subscribe order.linear + execution.linear, ping every 20 s, pong within 10 s
    BinancePrivateStream          USD-M user data stream: listenKey (POST, PUT keepalive every 30 min) on the testnet REST host, ws on the testnet stream host, ORDER_TRADE_UPDATE
    OkxPrivateStream              K3 (27 Nov): OKX v5 DEMO private host: login, subscribe orders (SWAP), text ping every 20 s, pong within 10 s; parse_okx converts contracts to base

Dedupe rule (the OMS reducer holds it; this module only gives each message a stable id)
    * update_id = stable_id("private-stream", venue, order id, native status, reason, cumulative quantity, venue time): an exact repeat is ORDER_UPDATE_DUPLICATE_SUPPRESSED.
    * The order's fill is the MAX cumulative over every source (stream, REST reply, REST query); the ledger books only the delta over what it booked: a fill reported by the stream AND by REST is booked once,
      and a lower cumulative that arrives late never lowers it. The state follows the reducer's rank (FILLED beats a late New).
    * Fee (owner 24 Nov): Bybit's order topic carries the order's CUMULATIVE fee (cumExecFee, USDT); it is passed on and replaces the modelled fee for the quantity it covers (the OMS never prices that
      quantity twice, never lowers a fee and never flips its sign: a venue fee of the other sign is recorded, VENUE_FEE_SIGN_CONFLICT). Binance's stream gives a per-trade commission only: not used
      (the account's rate, as on the query path). The order of Bybit's order and execution topics is UNVERIFIED; the fee does not depend on it.
Doorbell rule (fail safe): a message this module cannot apply with certainty is NOT applied; the order is owed an immediate REST query (the tested path decides):
    an order of an amend lineage (the venue keeps the ROOT client id across an amend; its cumulative spans the old and the new order; with oms.stream_amended_fills, 13 Dec, OFF: only when the fill
    does not fit our own record, see _amended_fill), an unmapped status, a cumulative above the order's quantity,
    and any update the reducer refuses. A client id no OMS order has (another session's or a manual order on the same account) is counted and never ingested (the reducer would kill-switch on it).
Gap rule
    The stream is UP only after the venue accepted the login and the subscription (Binance: the socket on a fresh listenKey; it has no acknowledgement). Any drop (close, error, a pong missing, an auth or
    subscribe refusal, listenKeyExpired, a failed keepalive) is DOWN: PRIVATE_STREAM_DOWN, and NEW RISK on that venue is refused (hedges, unwinds and cancels never). While DOWN the OMS works as before the
    streams (REST replies, lifetimes, queries). On reconnect every live order on that venue is owed an immediate REST query; the venue is GAP until each owed query has been answered (or the order ended),
    then UP (PRIVATE_STREAM_GAP_CLOSED) and the block lifts. Fills made during the gap arrive through those queries' cumulative quantities, so they are booked once by the rule above.
    Messages that arrive while the session is not ready (``hold``: before the restart reconciliation) are kept in arrival order and applied when released.

UNVERIFIED (spec only, no testnet run yet): the stream host names, Bybit's auth payload and acknowledgements, the field names of real testnet messages, that the client id is kept across an amend, the order
between a stream message and the REST reply of the same order, the venues' reconnect behaviour, and the latency gain. Keys are read through a callable at connect time and never stored, logged or put into
an error text; a listenKey is never logged. Reports carry aggregates only.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from typing import Any, Callable
from urllib.parse import urlparse

from .fees import bybit_order_fee, normalise_venue_fee
from .execution import CanonicalOrderUpdate, ExecutionEventType, OrderUpdateSource
from .models import OrderState, PlanState, stable_id
from .order_state_machine import Kind
from .venue_semantics_perp import BINANCE, BYBIT, OKX, UnmappedVenueStatus, map_stream_update

BYBIT_TESTNET_PRIVATE_WS = "wss://stream-testnet.bybit.com/v5/private"          # spec: the venue's documented testnet private host
BINANCE_FUTURES_TESTNET_WS = "wss://stream.binancefuture.com/ws"                # spec: the USD-M testnet user-data host (fstream.binancefuture.com is also documented); UNVERIFIED
# K3 (owner 27 Nov, global region): OKX DEMO private websocket. UNVERIFIED: the global docs could not be read from this host (27 Nov); the EEA copy names wss://wseeapap.okx.com/ws/v5/private for EEA
# demo, and the global demo host wspap.okx.com (port 8443) is from earlier OKX docs as remembered. Only the hostname is allow-listed; the URL is a constructor argument. The mainnet private hosts
# (ws.okx.com, wseea.okx.com, wsus.okx.com) are NOT listed, so they are refused before any connection.
OKX_DEMO_PRIVATE_WS = "wss://wspap.okx.com:8443/ws/v5/private"
STREAM_HOSTS = frozenset({"stream-testnet.bybit.com", "stream.binancefuture.com", "fstream.binancefuture.com", "wspap.okx.com"})

_LIVE = frozenset({OrderState.CREATED, OrderState.SENT, OrderState.ACKNOWLEDGED, OrderState.PARTIAL, OrderState.CANCEL_PENDING, OrderState.AMEND_PENDING})
_TERMINAL = frozenset({OrderState.FILLED, OrderState.REJECTED, OrderState.CANCELLED, OrderState.TIMED_OUT})
_RECORD_LIMIT = 200                       # per record type: a flood of foreign orders must not flood the ledger (the counters keep counting)


def check_stream_url(url: str) -> str:
    """Only the testnet stream hosts, only wss. A mainnet host raises here, before any connection."""
    parsed = urlparse(url)
    if parsed.scheme != "wss" or parsed.hostname not in STREAM_HOSTS:
        raise ValueError(f"refusing non-testnet private stream endpoint {parsed.scheme}://{parsed.hostname}")
    return url


@dataclass(frozen=True)
class StreamOrderMsg:
    market: str                 # venue_semantics_perp market (BYBIT / BINANCE)
    client_id: str              # the client order id this platform sent (orderLinkId / c)
    status: str                 # native status
    reason: str                 # native reason (Bybit rejectReason; Binance: none)
    tif: str
    cum_qty: Decimal
    avg_price: Decimal
    venue_ts_ns: int
    venue_order_id: str = ""
    liquidity: str = ""         # MAKER / TAKER when the message says (Binance m on a trade), else ""
    fee: Decimal = Decimal("0")  # the venue's CUMULATIVE fee for the order when the message carries one (Bybit order topic cumExecFee: cost positive, rebate negative, in USDT); 0 = not given
    cancel_source: str = ""     # B3 (3 Dec): OKX cancelSource as sent; Bybit cancelType (6 Dec); "" for Binance


@dataclass(frozen=True)
class AccountMsg:
    """SOR AND DESK ORDER (owner 5 Dec) part 6: one account fact from a private stream (owner 5 Dec: "Allow a small class"): kind position | balance | liquidation | margin_call.
    `instrument` is the venue symbol (position, liquidation) or the asset (balance); `size` the signed position, the wallet balance, or the liquidated quantity; `detail` a label, never an
    order id. Field names UNVERIFIED on testnet (venues' docs as remembered, not read 5 Dec)."""
    venue: str
    kind: str
    instrument: str
    size: Decimal
    venue_ts_ns: int
    detail: str = ""


def _dec(value: Any) -> Decimal:
    try:
        return Decimal(str(value)) if value not in (None, "") else Decimal("0")
    except InvalidOperation:
        return Decimal("0")


def _ms_ns(value: Any) -> int:
    try:
        return int(value) * 1_000_000
    except (TypeError, ValueError):
        return 0


def parse_bybit(msg: dict) -> list[tuple]:
    """One Bybit v5 private message -> rows: ("order", StreamOrderMsg) | ("liquidity", client_id, MAKER/TAKER) | ("control", op, success, text) | ("ignored", what)."""
    if "op" in msg:
        return [("control", str(msg.get("op")), bool(msg.get("success", True)), str(msg.get("ret_msg") or "")[:120])]
    topic = str(msg.get("topic") or "")
    rows: list[tuple] = []
    if topic.startswith("position"):                                       # part 6: position.linear (size, side)
        for d in msg.get("data") or []:
            sign = Decimal("-1") if str(d.get("side")) == "Sell" else Decimal("1")
            rows.append(("account", AccountMsg(BYBIT, "position", str(d.get("symbol") or ""), sign * _dec(d.get("size")), _ms_ns(d.get("updatedTime")), str(d.get("liqPrice") or ""))))
        return rows
    if topic.startswith("wallet"):                                         # part 6: wallet (per coin walletBalance)
        for d in msg.get("data") or []:
            for c in d.get("coin") or []:
                rows.append(("account", AccountMsg(BYBIT, "balance", str(c.get("coin") or ""), _dec(c.get("walletBalance")), _ms_ns(msg.get("creationTime")))))
        return rows
    if topic.startswith("order"):
        for d in msg.get("data") or []:
            if str(d.get("createType") or "") in ("CreateByLiq", "CreateByAdl_PassThrough", "CreateByTakeOver_PassThrough"):       # part 6: a venue liquidation / ADL / takeover order (names per V5 docs, read 6 Dec)
                rows.append(("account", AccountMsg(BYBIT, "liquidation", str(d.get("symbol") or ""), _dec(d.get("qty")), _ms_ns(d.get("updatedTime")), str(d.get("createType")))))
            if str(d.get("category", "linear")) != "linear":
                rows.append(("ignored", "category"))
                continue
            rows.append(("order", StreamOrderMsg(BYBIT, str(d.get("orderLinkId") or ""), str(d.get("orderStatus") or ""), str(d.get("rejectReason") or ""), str(d.get("timeInForce") or ""),
                                                 _dec(d.get("cumExecQty")), _dec(d.get("avgPrice")), _ms_ns(d.get("updatedTime")), str(d.get("orderId") or ""),
                                                 fee=normalise_venue_fee("BYBIT", *bybit_order_fee(d)[:2]).cost_quote,      # 7 Dec (5b): cumFeeDetail first (V5 docs), cumExecFee else
                                                 cancel_source=str(d.get("cancelType") or ""))))     # 6 Dec: Bybit cancelType (CancelBySmp = self-match), read by map_stream_update
        return rows
    if topic.startswith("execution"):
        for d in msg.get("data") or []:
            if "isMaker" in d and d.get("orderLinkId"):
                rows.append(("liquidity", str(d["orderLinkId"]), "MAKER" if d["isMaker"] in (True, "true", "True") else "TAKER"))
        return rows
    return [("ignored", topic or "no_topic")]


def parse_binance(msg: dict) -> list[tuple]:
    """One Binance USD-M user-data message -> rows: ("order", StreamOrderMsg) | ("listen_key_expired",) | ("ignored", event type)."""
    event = str(msg.get("e") or "")
    if event == "listenKeyExpired":
        return [("listen_key_expired",)]
    if event == "ACCOUNT_UPDATE":                                           # part 6: a.B balances (a, wb), a.P positions (s, pa)
        a, ts = msg.get("a") or {}, _ms_ns(msg.get("T")) or _ms_ns(msg.get("E"))
        return ([("account", AccountMsg(BINANCE, "balance", str(b.get("a") or ""), _dec(b.get("wb")), ts, str(a.get("m") or ""))) for b in a.get("B") or []]
                + [("account", AccountMsg(BINANCE, "position", str(q.get("s") or ""), _dec(q.get("pa")), ts, str(a.get("m") or ""))) for q in a.get("P") or []]) or [("ignored", event)]
    if event == "MARGIN_CALL":
        return [("account", AccountMsg(BINANCE, "margin_call", str(q.get("s") or ""), _dec(q.get("pa")), _ms_ns(msg.get("E")))) for q in msg.get("p") or []]
    if event != "ORDER_TRADE_UPDATE":
        return [("ignored", event or "no_event")]
    o = msg.get("o") or {}
    if str(o.get("o") or "") == "LIQUIDATION" or str(o.get("c") or "").startswith(("autoclose-", "adl_autoclose")):     # part 6: a venue liquidation / ADL order
        return [("account", AccountMsg(BINANCE, "liquidation", str(o.get("s") or ""), _dec(o.get("q")), _ms_ns(o.get("T")) or _ms_ns(msg.get("E")),
                                          "LIQUIDATION" if str(o.get("o") or "") == "LIQUIDATION" else str(o.get("c") or "").split("-")[0]))]   # a label, never the order id
    liquidity = ""
    if _dec(o.get("l")) > 0 and "m" in o:
        liquidity = "MAKER" if o["m"] in (True, "true") else "TAKER"
    ts = _ms_ns(o.get("T")) or _ms_ns(msg.get("E"))
    return [("order", StreamOrderMsg(BINANCE, str(o.get("c") or ""), str(o.get("X") or ""), "", str(o.get("f") or ""), _dec(o.get("z")), _dec(o.get("ap")), ts, str(o.get("i") or ""), liquidity))]


def parse_okx(msg: dict, contract_values: dict[str, Decimal]) -> list[tuple]:
    """K3: one OKX v5 private message -> rows: ("order", StreamOrderMsg) | ("liquidity", ...) is folded into the order row | ("control", event, success, text) | ("ignored", what).
    The `orders` channel carries the fills (OKX v5 docs, EEA copy): ordId, clOrdId (32 hex digits -> the core id), state, accFillSz (CUMULATIVE, in CONTRACTS: converted to base here, through
    the adapter's one conversion, so a fill is never booked in contracts), fillSz/fillPx/execType of the last fill, uTime. No sequence field was found: the gap rule is the connection one.
    `fee` is NOT used (whether it is per fill or cumulative is UNVERIFIED): the account's rate applies. An instrument without a contract value is ignored (counted), never guessed."""
    from .adapters import okx_contracts_to_base
    from .testnet import okx_order_id_of
    if "event" in msg:
        event = str(msg.get("event"))
        if event in ("login", "subscribe", "unsubscribe"):
            ok = str(msg.get("code", "0")) == "0"
            return [("control", event, ok, "" if ok else f"{msg.get('code')}: {str(msg.get('msg') or '')[:80]}")]
        if event == "error":
            return [("control", "error", False, f"{msg.get('code')}: {str(msg.get('msg') or '')[:80]}")]
        return [("ignored", event or "no_event")]
    arg = msg.get("arg") or {}
    channel = str(arg.get("channel") or "")
    if channel in ("positions", "account", "liquidation-warning"):         # part 6: pos in contracts (converted), account details (ccy, eq), the venue's liquidation warning
        out: list[tuple] = []
        for d in msg.get("data") or []:
            if channel == "account":
                out += [("account", AccountMsg(OKX, "balance", str(c.get("ccy") or ""), _dec(c.get("eq")), _ms_ns(d.get("uTime")))) for c in d.get("details") or []]
                continue
            inst = str(d.get("instId") or "")
            value = contract_values.get(inst)
            size = _dec(okx_contracts_to_base(str(_dec(d.get("pos"))), value)) if value is not None else Decimal("0")
            out.append(("account", AccountMsg(OKX, "position" if channel == "positions" else "margin_call", inst, size, _ms_ns(d.get("uTime")), str(d.get("liqPx") or ""))))
        return out
    if channel != "orders":
        return [("ignored", channel or "no_channel")]
    rows: list[tuple] = []
    for d in msg.get("data") or []:
        inst = str(d.get("instId") or "")
        if str(d.get("category") or "") in ("full_liquidation", "partial_liquidation", "adl"):       # part 6: a venue liquidation / ADL order
            rows.append(("account", AccountMsg(OKX, "liquidation", inst, _dec(d.get("sz")), _ms_ns(d.get("uTime")), str(d.get("category")))))
            continue
        value = contract_values.get(inst)
        if value is None:
            rows.append(("ignored", "okx_instrument_without_contract_value"))
            continue
        liquidity = ""
        if _dec(d.get("fillSz")) > 0 and str(d.get("execType") or "") in ("M", "T"):
            liquidity = "MAKER" if d["execType"] == "M" else "TAKER"
        rows.append(("order", StreamOrderMsg(OKX, okx_order_id_of(str(d.get("clOrdId") or "")), str(d.get("state") or ""), "", str(d.get("ordType") or ""),
                                             _dec(okx_contracts_to_base(str(_dec(d.get("accFillSz"))), value)), _dec(d.get("avgPx")), _ms_ns(d.get("uTime")), str(d.get("ordId") or ""), liquidity,
                                             cancel_source=str(d.get("cancelSource") or ""))))
    return rows


def _event_type(kind: Kind, terminal: bool) -> ExecutionEventType:
    if kind is Kind.ACK:
        return ExecutionEventType.ACKNOWLEDGED
    if kind is Kind.FILL:
        return ExecutionEventType.FILLED if terminal else ExecutionEventType.PARTIAL
    if kind is Kind.CANCEL_CONFIRM:
        return ExecutionEventType.CANCELLED
    if kind is Kind.REJECT:
        return ExecutionEventType.REJECTED
    raise UnmappedVenueStatus("?", kind.value, "")


class PrivateStreamRouter:
    """The OMS side of the private streams: one per session, venues by the OMS's venue names (BYBIT, BINANCE). Not thread-safe by design: the stream tasks run on the session's event loop."""

    def __init__(self, oms, venues: tuple[str, ...], *, okx_contract_values: dict[str, Decimal] | None = None, okx_postonly_cancel_source: bool = False,
                 forward_account: bool = False) -> None:
        self.oms = oms
        self.forward_account = forward_account                       # SOR part 6 (sor.private_account_events): OFF = account rows ignored, as before
        self.positions: dict[tuple[str, str], Decimal] = {}          # (venue, symbol) -> last streamed position
        self.balances: dict[tuple[str, str], Decimal] = {}           # (venue, asset) -> last streamed wallet balance
        self.liquidation_alarms: dict[str, int] = {}                 # venue -> first liquidation seen (latched until clear_liquidation_alarm)
        self.okx_postonly_cancel_source = okx_postonly_cancel_source     # B3 (15 Oct gap order, OMS04): OFF = an OKX post-only cancelled by the venue stays unmapped (fail closed), as before
        self.venues = tuple(venues)
        self.okx_contract_values = {k: Decimal(str(v)) for k, v in (okx_contract_values or {}).items()}     # K3: instId -> ctVal (OKX sizes are contracts); empty = no OKX instrument is read
        self.state = {v: "DOWN" for v in self.venues}             # DOWN | GAP | UP; DOWN until the first accepted login
        self.gap_owed: dict[str, set[str]] = {v: set() for v in self.venues}
        self.counters: dict[str, int] = {}
        self.hold = False
        self._held: list[tuple[str, dict, int]] = []
        self._index: dict[tuple[str, str], tuple[str, str]] = {}
        self._unknown: set[tuple[str, str]] = set()
        self._liquidity: dict[tuple[str, str], str] = {}
        self._records: dict[str, int] = {}
        self.first_fill_seen_ns: dict[str, int] = {}            # order id -> when the stream first reported a fill (the latency check reads it)

    # ---- bookkeeping ------------------------------------------------------------------------------------------------
    def _count(self, key: str, n: int = 1) -> None:
        self.counters[key] = self.counters.get(key, 0) + n

    def _record(self, kind: str, ts: int, **fields: Any) -> None:
        self._records[kind] = self._records.get(kind, 0) + 1
        if self._records[kind] <= _RECORD_LIMIT:
            self.oms.ledger.record(kind, ts, **fields)

    def _market(self, venue: str) -> str | None:
        v = venue.lower()
        return BYBIT if "bybit" in v else BINANCE if "binance" in v else OKX if "okx" in v else None

    def _lookup(self, venue: str, client_id: str):
        key = (venue, client_id)
        if key in self._unknown:
            return None
        hit = self._index.get(key)
        if hit is None:
            for plans in ((self.oms.plans.values(),) if self.oms.residual_policy.running_totals == "recompute" else (self.oms._plan_kept_for(client_id), self.oms.plans.values())):      # 14 Dec: the kept list of orders first
                for plan in plans:
                    for order in plan.children:
                        self._index.setdefault((order.venue, order.order_id), (plan.parent_id, order.order_id))
                hit = self._index.get(key)
                if hit is not None:
                    break
            else:
                self._unknown.add(key)
                return None
        plan = self.oms.plans.get(hit[0])
        order = next((o for o in plan.children if o.order_id == hit[1]), None) if plan is not None else None
        return (plan, order) if order is not None else None

    # ---- messages ---------------------------------------------------------------------------------------------------
    def deliver(self, venue: str, raw: dict, now_ns: int) -> int:
        """One native message from `venue`'s stream. Returns the number of order updates applied. Held (not applied) while `hold` is set."""
        if self.hold:
            self._held.append((venue, raw, now_ns))
            self._count("held")
            return 0
        return self._apply(venue, raw, now_ns)

    def release(self, now_ns: int) -> int:
        """Apply what was held, in arrival order (each at the time it is applied: the OMS's clock does not go back)."""
        self.hold = False
        held, self._held = self._held, []
        return sum(self._apply(venue, raw, now_ns) for venue, raw, _ in held)

    def _apply(self, venue: str, raw: dict, now_ns: int) -> int:
        market = self._market(venue)
        self._count("messages")
        rows = (parse_bybit(raw) if market == BYBIT else parse_binance(raw) if market == BINANCE else parse_okx(raw, self.okx_contract_values) if market == OKX
                else [("ignored", "venue")])
        applied = 0
        for row in rows:
            if row[0] == "order":
                applied += self._apply_order(venue, row[1], now_ns)
            elif row[0] == "liquidity":
                self._liquidity[(venue, row[1])] = row[2]
            elif row[0] == "account":
                self._apply_account(venue, row[1], now_ns)
            elif row[0] == "ignored":
                self._count("ignored")
        return applied

    def _apply_account(self, venue: str, m: AccountMsg, now_ns: int) -> None:
        """Part 6: forward position, balance and liquidation facts. A liquidation (or ADL) is LIQUIDATION_ALARM and blocks new risk on EVERY venue (the pair is broken wherever it happens:
        ASSUMED) until the operator clears it; a margin call is an alarm record only."""
        if not self.forward_account:
            self._count("ignored")
            return
        self._count("account_" + m.kind)
        if m.kind == "position":
            self.positions[(venue, m.instrument)] = m.size
            self._record("PRIVATE_STREAM_POSITION", now_ns, venue=venue, instrument=m.instrument, size=str(m.size), venue_ts_ns=m.venue_ts_ns)
        elif m.kind == "balance":
            self.balances[(venue, m.instrument)] = m.size
            self._record("PRIVATE_STREAM_BALANCE", now_ns, venue=venue, asset=m.instrument, balance=str(m.size), venue_ts_ns=m.venue_ts_ns)
        elif m.kind == "margin_call":
            self._record("MARGIN_CALL_ALARM", now_ns, venue=venue, instrument=m.instrument, size=str(m.size), alarm=True)
        elif m.kind == "liquidation":
            first = venue not in self.liquidation_alarms
            self.liquidation_alarms.setdefault(venue, now_ns)
            self.oms.ledger.record("LIQUIDATION_ALARM", now_ns, venue=venue, instrument=m.instrument, size=str(m.size), kind=m.detail, alarm=True, new_risk_blocked=True, first=first)

    def clear_liquidation_alarm(self, now_ns: int, operator: str) -> None:
        """Part 6: the operator's reset of the liquidation block."""
        if self.liquidation_alarms:
            self.oms.ledger.record("LIQUIDATION_ALARM_CLEARED", now_ns, venues=sorted(self.liquidation_alarms), operator=operator)
            self.liquidation_alarms.clear()

    def _doorbell(self, plan, order, venue: str, why: str, now_ns: int, status: str) -> int:
        """Not applied: every live order of the plan on that venue is owed an immediate REST query (the query path decides). A closed plan: on record with an alarm, nothing to query."""
        self._count("query_owed_" + why)
        live = [o for o in plan.children if o.venue == venue and o.state in _LIVE] if plan.state != PlanState.CLOSED else []
        for o in live:
            self.oms.owe_venue_query(o, now_ns)
        self._record("PRIVATE_STREAM_QUERY_OWED", now_ns, parent_id=plan.parent_id, order_id=order.order_id, venue=venue, why=why, native_status=status,
                     queries_owed=len(live), plan_closed=plan.state == PlanState.CLOSED, alarm=plan.state == PlanState.CLOSED)
        return 0

    def _amended_fill(self, plan, order, msg: StreamOrderMsg):
        """13 Dec (oms.stream_amended_fills, OFF): (the order of the lineage that takes this fill, the message in that order's own figures), or None: the venue is asked first, as before. Only a fill
        message whose cumulative and average fit what the whole quote has booked is taken (OMS.stream_lineage_fill). The message's fee covers the whole venue order: it is passed on only when no other
        order of the quote has a fill; else the account's rate applies, as on the query path."""
        ended = msg.status.lower() == "filled"
        if not ended and msg.status != "PartiallyFilled":
            return None
        taken = self.oms.stream_lineage_fill(plan, order, msg.cum_qty, msg.avg_price, ended)
        if taken is None:
            return None
        head, own, price = taken
        alone = not any(x.filled_quantity for x in self.oms._lineage_members(plan, head) if x is not head)
        return head, replace(msg, cum_qty=own, avg_price=price, fee=msg.fee if alone else Decimal("0"))

    def _apply_order(self, venue: str, msg: StreamOrderMsg, now_ns: int) -> int:
        hit = self._lookup(venue, msg.client_id) if msg.client_id else None
        if hit is None:
            self._count("unknown_order")              # never ingested: the reducer would kill-switch on an id it does not know; another session's or a manual order is not ours to judge
            self._record("PRIVATE_STREAM_UNKNOWN_ORDER", now_ns, venue=venue, native_status=msg.status)
            return 0
        plan, order = hit
        amended = bool(self.oms._lineage_of.get(order.order_id) or order.replaces_order_id)
        if amended:
            if msg.status in ("New", "PartiallyFilled", "Filled") and self.oms.amended_fill_known(plan, order) and msg.cum_qty == self.oms._lineage_filled(plan, order):
                self._count("amended_quote_nothing_new")      # 13 Dec: the venue shows what is booked already: no question, it would hold the loop in front of a fill report behind it
                return 0
            taken = self._amended_fill(plan, order, msg)
            if taken is None:
                return self._doorbell(plan, order, venue, "amend_lineage", now_ns, msg.status)
            order, msg = taken
        try:
            # K3B (28 Nov): for OKX, an order the OMS already holds as ended (our REST cancel confirmed, or the submit's settle saw the venue end it) is not "a cancel we did not ask for": its late
            # `canceled` push is the venue confirming what REST said (else every normal OKX withdrawal would alarm). Bybit and Binance keep the old rule (CANCEL_PENDING only).
            known_end = order.state == OrderState.CANCEL_PENDING or (msg.market == OKX and order.state in _TERMINAL)
            mapped = map_stream_update(msg.market, msg.status, msg.reason, tif=msg.tif, cancel_requested=known_end, cum_filled=float(msg.cum_qty),
                                       cancel_source=msg.cancel_source, okx_postonly_cancel_source=self.okx_postonly_cancel_source)
            state = _event_type(mapped.kind, mapped.terminal)
        except UnmappedVenueStatus:
            return self._doorbell(plan, order, venue, "unmapped_status", now_ns, msg.status)
        if msg.cum_qty < 0 or msg.cum_qty > order.quantity:
            return self._doorbell(plan, order, venue, "cumulative_out_of_range", now_ns, msg.status)
        liquidity = msg.liquidity or self._liquidity.get((venue, msg.client_id), "")
        update = CanonicalOrderUpdate(
            update_id=stable_id("private-stream", venue, order.order_id, msg.status, msg.reason, msg.cum_qty, msg.venue_ts_ns),
            source=OrderUpdateSource.PRIVATE_STREAM, parent_order_id=plan.parent_id, order_id=order.order_id, venue=order.venue, instrument_id=order.instrument_id,
            state=state, event_ts_ns=msg.venue_ts_ns or now_ns, observed_ts_ns=now_ns, cumulative_filled_quantity=msg.cum_qty, average_price=msg.avg_price,
            reason=msg.reason if state == ExecutionEventType.REJECTED else "", venue_order_id=msg.venue_order_id, liquidity=liquidity,
            fee=msg.fee if msg.cum_qty > 0 else Decimal("0"),
        )
        before = order.filled_quantity
        try:
            self.oms.apply_private_stream_update(update)
        except ValueError:
            return self._doorbell(plan, order, venue, "reducer_refused", now_ns, msg.status)
        self._count("applied")
        if amended:
            self._count("amended_fills_hedged_first")
            self.oms.owe_fill_check(plan, order, now_ns)
            if plan.state != PlanState.CLOSED:
                self._doorbell(plan, order, venue, "amended_fill_booked", now_ns, msg.status)          # the venue still confirms: every live order of the quote is asked, as before, now after the hedge
        if mapped.label == "stp_cancel" and order.order_id not in self.oms.self_trade_expired:     # D9 (owner 5 Dec): the venue's self-trade expiry (venue_semantics_perp label stp_cancel), once per order
            self.oms.self_trade_expired.add(order.order_id)
            self.oms.realism_counters["self_trade_expired"] = self.oms.realism_counters.get("self_trade_expired", 0) + 1
            self._count("self_trade_expired")
            self._record("SELF_TRADE_EXPIRED", now_ns, parent_id=plan.parent_id, order_id=order.order_id, venue=venue, source="private_stream", native_status=msg.status)
        if order.filled_quantity > before:
            self._count("fills_first_seen_on_stream")
            self.first_fill_seen_ns.setdefault(order.order_id, now_ns)
        return 1

    # ---- connection state and the gap rule --------------------------------------------------------------------------
    def on_down(self, venue: str, now_ns: int, why: str) -> None:
        self._count("connect_failures" if self.state.get(venue) == "DOWN" else "disconnects")
        if self.state.get(venue) != "DOWN":
            self.state[venue] = "DOWN"
            self.gap_owed[venue] = set()
            self._record("PRIVATE_STREAM_DOWN", now_ns, venue=venue, why=str(why)[:80], new_risk_blocked=True, alarm=True)

    def on_up(self, venue: str, now_ns: int) -> None:
        """The venue accepted the login and the subscription: owe every live order on it an immediate query; GAP until each has been answered."""
        owed = set()
        for plan in self.oms.plans.values():
            if plan.state == PlanState.CLOSED:
                continue
            for order in plan.children:
                if order.venue == venue and order.state in _LIVE:
                    self.oms.owe_venue_query(order, now_ns)
                    owed.add(order.order_id)
        self.gap_owed[venue] = owed
        self.state[venue] = "GAP"
        self._count("connects")
        self._record("PRIVATE_STREAM_UP", now_ns, venue=venue, queries_owed=len(owed))
        self.step(now_ns)

    def step(self, now_ns: int) -> None:
        """Close a gap once no owed query is outstanding (answered: the OMS dropped its report deadline; or the order ended)."""
        for venue in self.venues:
            if self.state[venue] != "GAP":
                continue
            deadlines = self.oms._report_deadlines
            self.gap_owed[venue] = {oid for oid in self.gap_owed[venue] if oid in deadlines}
            if not self.gap_owed[venue]:
                self.state[venue] = "UP"
                self._record("PRIVATE_STREAM_GAP_CLOSED", now_ns, venue=venue, new_risk_blocked=False)

    def blocks_new_risk(self, venue: str) -> bool:
        return (venue in self.state and self.state[venue] != "UP") or bool(self.liquidation_alarms)

    def report(self) -> dict[str, Any]:
        """Aggregates only (no order ids)."""
        return {"state": dict(self.state), "counters": dict(sorted(self.counters.items())), "gap_owed": {v: len(s) for v, s in self.gap_owed.items()}, "held": len(self._held),
                **({"liquidation_alarms": sorted(self.liquidation_alarms)} if self.forward_account else {})}


# ---- async clients (testnet only) ---------------------------------------------------------------------------------------
def _default_connector(venue: str, url: str):
    from .live_feed import public_websocket_connector          # TLS verified (testnet.verified_ssl_context); the name is historical: it is a generic client
    return public_websocket_connector(venue, url)


class _StreamClient:
    """Connect, log in, pump messages into `sink` (a TradingSession: on_private_stream_message / private_stream_up / private_stream_down), reconnect with backoff 1, 2, 4 ... 30 s until `stop` is set."""
    forward_account = False          # SOR part 6 (sor.private_account_events): True = also subscribe position / balance / liquidation channels (Bybit, OKX; Binance's user-data stream carries them)

    BACKOFF_S = (1.0, 2.0, 4.0, 8.0, 16.0, 30.0)

    def __init__(self, venue: str, url: str, *, credentials: Callable[[], Any], connector: Callable | None = None, clock_ns: Callable[[], int] | None = None) -> None:
        self.venue = venue
        self.url = check_stream_url(url)
        self._credentials = credentials
        self._connector = connector or _default_connector
        import time
        self.clock_ns = clock_ns or time.time_ns
        self.connects = 0

    def _key_secret(self) -> tuple[str, bytes]:
        from .testnet import split_secret
        raw = self._credentials()
        return split_secret(raw if isinstance(raw, memoryview) else memoryview(bytes(raw)))

    async def _session(self, ws, stop: asyncio.Event, sink) -> None:  # pragma: no cover - per venue
        raise NotImplementedError

    def _connect_url(self) -> str:
        return self.url

    async def run(self, stop: asyncio.Event, sink) -> None:
        attempt = 0
        while not stop.is_set():
            why = "closed"
            try:
                url = await self._prepare()
                async with self._connector(self.venue, url) as ws:
                    await self._login(ws)
                    attempt = 0
                    self.connects += 1
                    sink.private_stream_up(self.venue, self.clock_ns())
                    await self._session(ws, stop, sink)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - every failure is a disconnect; the text never carries a key or a listenKey
                why = type(exc).__name__ + (f": {exc}"[:80] if isinstance(exc, (PermissionError, TimeoutError, ConnectionError)) else "")
            sink.private_stream_down(self.venue, self.clock_ns(), why)
            if stop.is_set():
                break
            delay = self.BACKOFF_S[min(attempt, len(self.BACKOFF_S) - 1)]
            attempt += 1
            try:
                await asyncio.wait_for(stop.wait(), delay)
            except asyncio.TimeoutError:
                pass

    async def _prepare(self) -> str:
        return self.url

    async def _login(self, ws) -> None:
        return None


async def _recv_json(ws, timeout: float) -> dict:
    raw = await asyncio.wait_for(ws.recv(), timeout)
    return json.loads(raw)


class BybitPrivateStream(_StreamClient):
    PING_S = 20.0
    PONG_TIMEOUT_S = 10.0
    LOGIN_TIMEOUT_S = 10.0
    TOPICS = ("order.linear", "execution.linear")

    def __init__(self, venue: str = "BYBIT", url: str = BYBIT_TESTNET_PRIVATE_WS, **kwargs: Any) -> None:
        super().__init__(venue, url, **kwargs)

    async def _await_op(self, ws, op: str) -> None:
        deadline = asyncio.get_running_loop().time() + self.LOGIN_TIMEOUT_S
        while True:
            left = deadline - asyncio.get_running_loop().time()
            if left <= 0:
                raise TimeoutError(f"no {op} answer")
            msg = await _recv_json(ws, left)
            if msg.get("op") == op:
                if not msg.get("success", False):
                    raise PermissionError(f"{op} refused: {str(msg.get('ret_msg') or '')[:60]}")
                return

    async def _login(self, ws) -> None:
        key, secret = self._key_secret()
        expires = self.clock_ns() // 1_000_000 + 10_000
        signature = hmac.new(secret, f"GET/realtime{expires}".encode(), hashlib.sha256).hexdigest()
        await ws.send(json.dumps({"op": "auth", "args": [key, expires, signature]}))
        del key, secret, signature
        await self._await_op(ws, "auth")
        await ws.send(json.dumps({"op": "subscribe", "args": list(self.TOPICS) + (["position.linear", "wallet"] if self.forward_account else [])}))      # part 6 (OFF)
        await self._await_op(ws, "subscribe")

    async def _session(self, ws, stop: asyncio.Event, sink) -> None:
        loop = asyncio.get_running_loop()
        next_ping = loop.time() + self.PING_S
        ping_sent: float | None = None
        while not stop.is_set():
            now = loop.time()
            if ping_sent is not None and now - ping_sent > self.PONG_TIMEOUT_S:
                raise TimeoutError("pong missing")
            if now >= next_ping and ping_sent is None:                     # one ping at a time: a new ping must not restart the pong clock of an unanswered one
                await ws.send(json.dumps({"op": "ping"}))
                ping_sent, next_ping = now, now + self.PING_S
            wait = max(0.01, min(next_ping, (ping_sent + self.PONG_TIMEOUT_S) if ping_sent is not None else next_ping) - now)
            try:
                msg = await _recv_json(ws, wait)
            except asyncio.TimeoutError:
                continue
            if msg.get("op") in ("pong", "ping") or msg.get("ret_msg") == "pong":
                ping_sent = None
                continue
            sink.on_private_stream_message(self.venue, msg, self.clock_ns())


class BinancePrivateStream(_StreamClient):
    KEEPALIVE_S = 30 * 60.0
    LISTEN_KEY_PATH = "/fapi/v1/listenKey"

    def __init__(self, venue: str = "BINANCE", url: str = BINANCE_FUTURES_TESTNET_WS, *, rest_base: str | None = None, http: Callable | None = None, **kwargs: Any) -> None:
        super().__init__(venue, url, **kwargs)
        from .testnet import BINANCE_FUTURES_TESTNET_URL, TESTNET_HOSTS, urllib_http
        self.rest_base = (rest_base or BINANCE_FUTURES_TESTNET_URL).rstrip("/")
        if urlparse(self.rest_base).scheme != "https" or urlparse(self.rest_base).hostname not in TESTNET_HOSTS:
            raise ValueError("refusing non-testnet listenKey endpoint")
        self.http = http or urllib_http
        self._listen_key: str | None = None

    async def _listen_key_call(self, method: str) -> str:
        key, _ = self._key_secret()
        status, body = await asyncio.to_thread(self.http, method, self.rest_base + self.LISTEN_KEY_PATH, {"X-MBX-APIKEY": key}, None, 10.0)
        del key
        if status != 200:
            raise ConnectionError(f"listenKey {method} refused ({status})")
        return str(json.loads(body or "{}").get("listenKey") or "")

    async def _prepare(self) -> str:
        self._listen_key = await self._listen_key_call("POST")
        if not self._listen_key:
            raise ConnectionError("listenKey missing")
        return f"{self.url.rstrip('/')}/{self._listen_key}"

    async def _session(self, ws, stop: asyncio.Event, sink) -> None:
        loop = asyncio.get_running_loop()
        next_keepalive = loop.time() + self.KEEPALIVE_S
        while not stop.is_set():
            now = loop.time()
            if now >= next_keepalive:
                await self._listen_key_call("PUT")
                next_keepalive = now + self.KEEPALIVE_S
            try:
                msg = await _recv_json(ws, max(0.01, next_keepalive - now))
            except asyncio.TimeoutError:
                continue
            if msg.get("e") == "listenKeyExpired":
                raise ConnectionError("listenKey expired")
            sink.on_private_stream_message(self.venue, msg, self.clock_ns())


async def _recv_text(ws, timeout: float) -> str:
    raw = await asyncio.wait_for(ws.recv(), timeout)
    return raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)


class OkxPrivateStream(_StreamClient):
    """K3: the OKX v5 DEMO private stream: login, subscribe `orders` (instType SWAP, one instId), text `ping` every 20 s and a text `pong` within 10 s (OKX closes a connection after 30 s without
    data). Login (OKX v5 docs): {"op": "login", "args": [{apiKey, passphrase, timestamp, sign}]}, timestamp in epoch SECONDS, sign = Base64(HMAC-SHA256(secret, timestamp + "GET" +
    "/users/self/verify")); a refusal (code 60009 and any other) is DOWN (PermissionError), and the client's backoff, not a tight loop, decides the next try. The channel pushes nothing at subscribe:
    the router's on_up queries every live OKX order (the gap rule). Keys are read at connect time, never stored or logged."""

    PING_S = 20.0
    PONG_TIMEOUT_S = 10.0
    LOGIN_TIMEOUT_S = 10.0

    def __init__(self, venue: str = "OKX", url: str = OKX_DEMO_PRIVATE_WS, *, inst_id: str = "SOL-USDT-SWAP", **kwargs: Any) -> None:
        super().__init__(venue, url, **kwargs)
        self.inst_id = inst_id

    def _key_secret_passphrase(self) -> tuple[str, bytes, str]:
        from .testnet import split_secret_okx
        raw = self._credentials()
        return split_secret_okx(raw if isinstance(raw, memoryview) else memoryview(bytes(raw)))

    async def _await_event(self, ws, event: str) -> None:
        deadline = asyncio.get_running_loop().time() + self.LOGIN_TIMEOUT_S
        while True:
            left = deadline - asyncio.get_running_loop().time()
            if left <= 0:
                raise TimeoutError(f"no {event} answer")
            text = await _recv_text(ws, left)
            if text == "pong":
                continue
            msg = json.loads(text)
            if msg.get("event") == "error":
                raise PermissionError(f"{event} refused: {msg.get('code')}")
            if msg.get("event") == event:
                if str(msg.get("code", "0")) != "0":
                    raise PermissionError(f"{event} refused: {msg.get('code')}")
                return

    async def _login(self, ws) -> None:
        import base64
        key, secret, passphrase = self._key_secret_passphrase()
        timestamp = str(self.clock_ns() // 1_000_000_000)
        sign = base64.b64encode(hmac.new(secret, f"{timestamp}GET/users/self/verify".encode(), hashlib.sha256).digest()).decode("ascii")
        await ws.send(json.dumps({"op": "login", "args": [{"apiKey": key, "passphrase": passphrase, "timestamp": timestamp, "sign": sign}]}))
        del key, secret, passphrase, sign
        await self._await_event(ws, "login")
        await ws.send(json.dumps({"op": "subscribe", "args": [{"channel": "orders", "instType": "SWAP", "instId": self.inst_id}]
                                  + ([{"channel": "positions", "instType": "SWAP", "instId": self.inst_id}, {"channel": "account"},
                                      {"channel": "liquidation-warning", "instType": "SWAP"}] if self.forward_account else [])}))      # part 6 (OFF)
        await self._await_event(ws, "subscribe")

    async def _session(self, ws, stop: asyncio.Event, sink) -> None:
        loop = asyncio.get_running_loop()
        next_ping = loop.time() + self.PING_S
        ping_sent: float | None = None
        while not stop.is_set():
            now = loop.time()
            if ping_sent is not None and now - ping_sent > self.PONG_TIMEOUT_S:
                raise TimeoutError("pong missing")
            if now >= next_ping and ping_sent is None:
                await ws.send("ping")
                ping_sent, next_ping = now, now + self.PING_S
            wait = max(0.01, min(next_ping, (ping_sent + self.PONG_TIMEOUT_S) if ping_sent is not None else next_ping) - now)
            try:
                text = await _recv_text(ws, wait)
            except asyncio.TimeoutError:
                continue
            if text == "pong":
                ping_sent = None
                continue
            sink.on_private_stream_message(self.venue, json.loads(text), self.clock_ns())
