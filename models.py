from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from enum import StrEnum
from hashlib import sha256
import json
from typing import Any
from uuid import uuid5, NAMESPACE_URL


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class BookState(StrEnum):
    SYNCING = "SYNCING"
    VALID = "VALID"
    STALE = "STALE"
    GAP_DETECTED = "GAP_DETECTED"
    CHECKSUM_FAILED = "CHECKSUM_FAILED"
    PRICE_ANOMALY = "PRICE_ANOMALY"
    INVALID_DATA = "INVALID_DATA"


class EventType(StrEnum):
    BOOK_SNAPSHOT = "BOOK_SNAPSHOT"
    BOOK_DELTA = "BOOK_DELTA"
    CONTROL = "CONTROL"
    TRADE = "TRADE"


class PlanState(StrEnum):
    CREATED = "CREATED"
    RISK_RESERVED = "RISK_RESERVED"
    DISPATCHED = "DISPATCHED"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    PARTIAL = "PARTIAL"
    FILLED = "FILLED"
    REJECTED = "REJECTED"
    TIMED_OUT = "TIMED_OUT"
    HEDGE_UNWIND = "HEDGE_UNWIND"
    RECONCILED = "RECONCILED"
    CLOSED = "CLOSED"


class OrderState(StrEnum):
    """Child-order lifecycle (OMS02). The OMS resolves it from the facts reported so far
    (``oms.OMS._resolve_order_state``); ACKNOWLEDGED is the working state."""
    CREATED = "CREATED"                  # built, not yet sent
    SENT = "SENT"                        # sent, nothing heard back yet
    CANCEL_PENDING = "CANCEL_PENDING"    # cancel sent, not confirmed: still live, can still fill
    AMEND_PENDING = "AMEND_PENDING"      # owner 12 Nov: an amend (price replace) sent, not confirmed by the venue: the OLD order is still live at the OLD price and its fills count; the new price counts only after confirmation
    ACKNOWLEDGED = "ACKNOWLEDGED"
    PARTIAL = "PARTIAL"
    FILLED = "FILLED"
    REJECTED = "REJECTED"
    TIMED_OUT = "TIMED_OUT"
    CANCELLED = "CANCELLED"

    @classmethod
    def _missing_(cls, value):
        # Ledgers and plan stores written by the 2026-11-01 local design spell CANCEL_PENDING as CANCEL_REQUESTED.
        return cls.CANCEL_PENDING if value == "CANCEL_REQUESTED" else None


def d(value: str | int | float | Decimal) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def stable_id(kind: str, *parts: object) -> str:
    return str(uuid5(NAMESPACE_URL, "|".join([kind, *map(str, parts)])))


@dataclass(frozen=True, slots=True)
class Level:
    price: Decimal
    quantity: Decimal

    @classmethod
    def from_pair(cls, pair: list[str] | tuple[str, str] | dict[str, str]) -> "Level":
        if isinstance(pair, dict):
            return cls(d(pair["price"]), d(pair["quantity"]))
        return cls(d(pair[0]), d(pair[1]))


@dataclass(frozen=True, slots=True)
class MarketEvent:
    event_id: str
    event_type: EventType
    venue: str
    instrument_id: str
    exchange_ts_ns: int
    receive_ts_ns: int
    sequence: int
    source_ts_ns: int = 0
    sequence_start: int = 0
    raw_ref: str = ""
    schema_version: str = "1.2.0"
    adapter_version: str = ""
    checksum: str = ""
    bids: tuple[Level, ...] = ()
    asks: tuple[Level, ...] = ()
    quality_flags: tuple[str, ...] = ()
    native: dict[str, Any] = field(default_factory=dict)
    # B5 (15 Oct gap order, DAT03, 3 Dec), ADDITIVE, schema 1.3.0: the venue connection the event came on (1, 2, ... per venue; 0 = not recorded, every row before 1.3.0)
    # and the reference data in force when it was received ("instruments@<effective_from_ns of the instrument revision>"; "" = not recorded).
    connection_epoch: int = 0
    reference_data_version: str = ""

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "MarketEvent":
        return cls(
            event_id=row.get("event_id") or stable_id(
                "event", row["venue"], row["instrument_id"], row["sequence"]
            ),
            event_type=EventType(row["event_type"]),
            venue=row["venue"],
            instrument_id=row["instrument_id"],
            exchange_ts_ns=int(row["exchange_ts_ns"]),
            receive_ts_ns=int(row["receive_ts_ns"]),
            sequence=int(row["sequence"]),
            source_ts_ns=int(row.get("source_ts_ns", row["exchange_ts_ns"])),
            sequence_start=int(row.get("sequence_start", row["sequence"])),
            raw_ref=row.get("raw_ref", ""),
            schema_version=row.get("schema_version", "1.2.0"),
            adapter_version=row.get("adapter_version") or "legacy-jsonl-v1",
            checksum=str(row.get("checksum") or ""),
            bids=tuple(Level.from_pair(x) for x in row.get("bids", [])),
            asks=tuple(Level.from_pair(x) for x in row.get("asks", [])),
            quality_flags=tuple(row.get("quality_flags", [])),
            native=row.get("native", {}),
            connection_epoch=int(row.get("connection_epoch", 0)),
            reference_data_version=str(row.get("reference_data_version", "")),
        )


TRADE_SCHEMA_VERSION = "1.1.0"
ENVELOPE_SCHEMA_VERSION = {"book": "1.3.0", "trade": "1.2.0"}      # B5 (3 Dec): what the live recorder writes once it stamps the epoch and reference-data version


@dataclass(frozen=True, slots=True)
class TradeEvent:
    """Canonical public trade print: the sibling of ``MarketEvent`` for trades.

    ``aggressor_side`` holds a ``Side`` value ("BUY" hits asks, "SELL" hits
    bids); an unrecognised venue value is kept verbatim so validation can
    reject it explicitly. ``sequence`` is the venue's numeric trade sequence
    when it has one (0 otherwise); it is *not* comparable with book sequence
    numbers. ``arrival_ordinal`` is the position of this event in the single
    ingestion order shared with book events (0 = unknown, e.g. legacy files).
    """

    event_id: str
    venue: str
    instrument_id: str
    trade_id: str
    exchange_ts_ns: int
    source_ts_ns: int
    receive_ts_ns: int
    price: Decimal
    quantity: Decimal
    aggressor_side: str
    symbol: str = ""
    sequence: int = 0
    arrival_ordinal: int = 0
    raw_ref: str = ""
    schema_version: str = TRADE_SCHEMA_VERSION
    adapter_version: str = ""
    event_type: EventType = EventType.TRADE
    quality_flags: tuple[str, ...] = ()
    native: dict[str, Any] = field(default_factory=dict)
    connection_epoch: int = 0                 # B5 (DAT03), ADDITIVE, trade schema 1.2.0: as MarketEvent
    reference_data_version: str = ""

    def to_dict(self) -> dict[str, Any]:
        row = asdict(self)
        row["price"] = str(self.price)
        row["quantity"] = str(self.quantity)
        row["event_type"] = self.event_type.value
        row["quality_flags"] = list(self.quality_flags)
        if row.get("connection_epoch") == 0 and row.get("reference_data_version") == "":
            del row["connection_epoch"], row["reference_data_version"]      # B5 follow-up (3 Dec): an unstamped trade is written byte-identical to before B5
        return row

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "TradeEvent":
        """Read a canonical trade row, including schema 1.0.0 ``trades.jsonl``."""
        exchange_ts_ns = int(row["exchange_ts_ns"])
        return cls(
            event_id=row.get("event_id") or stable_id(
                "trade", row["venue"], row.get("symbol", ""), row["trade_id"],
                row.get("raw_ref", ""),
            ),
            venue=str(row["venue"]),
            instrument_id=str(row["instrument_id"]),
            trade_id=str(row["trade_id"]),
            exchange_ts_ns=exchange_ts_ns,
            source_ts_ns=int(row.get("source_ts_ns", exchange_ts_ns)),
            receive_ts_ns=int(row["receive_ts_ns"]),
            price=d(row["price"]),
            quantity=d(row["quantity"]),
            aggressor_side=str(row.get("aggressor_side", "")).upper(),
            symbol=str(row.get("symbol", "")),
            sequence=int(row.get("sequence", 0)),
            arrival_ordinal=int(row.get("arrival_ordinal", 0)),
            raw_ref=str(row.get("raw_ref", "")),
            schema_version=str(row.get("schema_version", "1.0.0")),
            adapter_version=str(row.get("adapter_version") or "legacy-trade-jsonl-v1"),
            quality_flags=tuple(row.get("quality_flags", ())),
            native=dict(row.get("native") or {}),
            connection_epoch=int(row.get("connection_epoch", 0)),
            reference_data_version=str(row.get("reference_data_version", "")),
        )


@dataclass(frozen=True, slots=True)
class Instrument:
    instrument_id: str
    venue: str
    symbol: str
    base: str
    quote: str
    tick_size: Decimal
    quantity_step: Decimal
    min_quantity: Decimal
    min_notional: Decimal
    taker_fee_bps: Decimal
    status: str = "TRADING"
    product_type: str = "SPOT"
    leverage: Decimal = Decimal("1")
    maker_fee_bps: Decimal | None = None
    effective_from_ns: int = 0
    # Perpetuals (ECO02). The position is held in the contract (asset =
    # instrument_id) and settled in ``settlement_asset`` (quote by default).
    contract_multiplier: Decimal = Decimal("1")
    inverse: bool = False
    settlement_asset: str = ""
    funding_interval_ns: int = 0
    funding_anchor_ns: int = 0
    # Venue funding-rate bounds (contract master adjustedFundingRateCap/Floor,
    # upperFundingRate/lowerFundingRate); records outside them are rejected.
    funding_rate_cap: Decimal | None = None
    funding_rate_floor: Decimal | None = None
    # Spot margin eligibility of the instrument (contract master
    # ``borrow_applicable``). Account authorization is a separate borrow line.
    borrow_applicable: bool = False
    # 15 Oct item 3: the venue's own order limits (contract master: Binance LOT_SIZE / MARKET_LOT_SIZE maxQty and PERCENT_PRICE multipliers, Bybit lotSizeFilter maxOrderQty /
    # maxMktOrderQty, OKX maxLmtSz / maxMktSz). None (every config today) = not checked; validate_order refuses an order beyond a limit that is set.
    max_quantity: Decimal | None = None
    max_market_quantity: Decimal | None = None
    price_band_up_ratio: Decimal | None = None        # a limit above reference x (1 + up) is refused
    price_band_down_ratio: Decimal | None = None      # a limit below reference x (1 - down) is refused


@dataclass(frozen=True, slots=True)
class Opportunity:
    opportunity_id: str
    strategy_id: str
    instrument_id: str
    observed_ts_ns: int
    buy_venue: str
    sell_venue: str
    buy_price: Decimal
    sell_price: Decimal
    quantity: Decimal
    gross_edge_bps: Decimal
    estimated_net_edge_bps: Decimal
    source_event_ids: tuple[str, str]
    eligibility_fingerprint: str = ""


NOT_SENT = "not sent: "                # 16 Dec (oms.unsent_orders_final): how the refusal reason of an order starts that was ended before it was ever sent


@dataclass(slots=True)
class ChildOrder:
    order_id: str
    parent_id: str
    opportunity_id: str
    venue: str
    instrument_id: str
    side: Side
    quantity: Decimal
    limit_price: Decimal
    state: OrderState = OrderState.CREATED
    filled_quantity: Decimal = Decimal("0")
    average_price: Decimal = Decimal("0")
    fee: Decimal = Decimal("0")
    reject_reason: str | None = None
    state_updates: list[dict[str, Any]] = field(default_factory=list)
    order_role: str = "PRIMARY"
    reduce_only: bool = False
    unwind_attempt: int = 0
    order_type: str = "LIMIT"
    time_in_force: str = "IOC"
    post_only: bool = False
    # Fee economics (ECO01). ``fee`` stays the reporting-currency value (cost
    # positive, rebate negative); these record what was actually charged.
    fee_asset: str = ""
    fee_quantity: Decimal = Decimal("0")
    fee_rate_bps: Decimal | None = None
    liquidity: str = ""          # MAKER / TAKER / MIXED
    fee_source: str = ""         # VERIFIED / ASSUMED / CONSERVATIVE_ASSUMED / VENUE_REPORTED
    intent_id: str = ""          # E0 step (e): the execution-layer intent this order belongs to, set before the order is first sent ("" = no layer, or never sent); not persisted by the plan store yet
    replaces_order_id: str = ""  # owner 12 Nov (amend): set on the replacement order of an amend: the order it replaces (lineage); "" on every order that is not one
    amend_to_price: Decimal | None = None      # owner 12 Nov (amend): set on the OLD order while an amend of it is pending: the price asked for (not yet effective)

    @property
    def never_sent(self) -> bool:
        """Ended by us before it was handed to any venue (oms.unsent_orders_final): its REJECTED is our own refusal, not a venue's."""
        return self.state == OrderState.REJECTED and not self.state_updates and (self.reject_reason or "").startswith(NOT_SENT)


@dataclass(slots=True)
class ParentPlan:
    parent_id: str
    opportunity: Opportunity
    children: list[ChildOrder]
    state: PlanState = PlanState.CREATED
    residual_base: Decimal = Decimal("0")
    gross_pnl: Decimal = Decimal("0")
    fees: Decimal = Decimal("0")
    unwind_cost: Decimal = Decimal("0")
    # Open residual valued at the mid when economics were last computed, so
    # ``net_pnl`` is marked: an unhedged leg's cash is offset by the position.
    residual_mark_price: Decimal = Decimal("0")
    residual_mark_value: Decimal = Decimal("0")
    net_pnl: Decimal = Decimal("0")
    terminal_outcome: str = ""
    transitions: list[dict[str, Any]] = field(default_factory=list)
    residual_since_ts_ns: int | None = None
    unwind_attempts: int = 0
    # A risk-flatten plan (after a venue liquidation) starts with exposure it
    # did not trade: residual = inherited + child fills, and PnL is measured
    # against the inherited exposure's mark, so it is zero at creation.
    inherited_base: Decimal = Decimal("0")

    def transition(self, state: PlanState, ts_ns: int, reason: str = "") -> None:
        self.state = state
        self.transitions.append({"ts_ns": ts_ns, "state": state.value, "reason": reason})


def json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, TradeEvent):
        return value.to_dict()
    if isinstance(value, (MarketEvent, Instrument, Opportunity, ChildOrder, ParentPlan, Level)):
        return asdict(value)
    raise TypeError(f"Cannot serialize {type(value)!r}")


def canonical_json(value: Any) -> str:
    return json.dumps(value, default=json_default, sort_keys=True, separators=(",", ":"))


def object_hash(value: Any) -> str:
    return sha256(canonical_json(value).encode()).hexdigest()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
