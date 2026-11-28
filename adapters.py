from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import Any

from .models import EventType, MarketEvent, stable_id


SymbolResolver = Callable[[str, str], str]


def normalize_binance_depth(
    payload: dict[str, Any],
    receive_ts_ns: int,
    resolve: SymbolResolver,
    *,
    raw_ref: str = "",
    adapter_version: str = "binance-depth-v1",
    symbol_override: str | None = None,
) -> MarketEvent:
    symbol = symbol_override or payload["s"]
    sequence = int(payload.get("lastUpdateId", payload.get("u")))
    snapshot = "lastUpdateId" in payload
    exchange_ms = int(payload.get("E", payload.get("T", receive_ts_ns // 1_000_000)))
    source_ms = int(payload.get("T", exchange_ms))
    quality_flags = []
    if receive_ts_ns < exchange_ms * 1_000_000:
        quality_flags.append("NEGATIVE_RECEIVE_LATENCY")
    return MarketEvent.from_dict({
        "event_id": stable_id(
            "canonical", raw_ref or "BINANCE", symbol, sequence, receive_ts_ns
        ),
        "event_type": EventType.BOOK_SNAPSHOT if snapshot else EventType.BOOK_DELTA,
        "venue": "BINANCE",
        "instrument_id": resolve("BINANCE", symbol),
        "exchange_ts_ns": exchange_ms * 1_000_000,
        "source_ts_ns": source_ms * 1_000_000,
        "receive_ts_ns": receive_ts_ns,
        "sequence": sequence,
        "sequence_start": int(payload.get("U", sequence)),
        "raw_ref": raw_ref,
        "schema_version": "1.2.0",
        "adapter_version": adapter_version,
        "checksum": payload.get("checksum", payload.get("cs", "")),
        "bids": payload.get("bids", payload.get("b", [])),
        "asks": payload.get("asks", payload.get("a", [])),
        "quality_flags": quality_flags,
        "native": payload,
    })


def normalize_bybit_depth(
    payload: dict[str, Any],
    receive_ts_ns: int,
    resolve: SymbolResolver,
    *,
    raw_ref: str = "",
    adapter_version: str = "bybit-depth-v1",
) -> MarketEvent:
    data = payload["data"]
    symbol = data.get("s") or payload["topic"].rsplit(".", 1)[-1]
    sequence = int(data["u"])
    event_type = payload.get("type", "delta")
    exchange_ms = int(payload.get("ts", payload.get("cts", receive_ts_ns // 1_000_000)))
    source_ms = int(payload.get("cts", exchange_ms))
    quality_flags = []
    if receive_ts_ns < exchange_ms * 1_000_000:
        quality_flags.append("NEGATIVE_RECEIVE_LATENCY")
    return MarketEvent.from_dict({
        "event_id": stable_id(
            "canonical", raw_ref or "BYBIT", symbol, sequence, receive_ts_ns
        ),
        "event_type": EventType.BOOK_SNAPSHOT if event_type == "snapshot" else EventType.BOOK_DELTA,
        "venue": "BYBIT",
        "instrument_id": resolve("BYBIT", symbol),
        "exchange_ts_ns": exchange_ms * 1_000_000,
        "source_ts_ns": source_ms * 1_000_000,
        "receive_ts_ns": receive_ts_ns,
        "sequence": sequence,
        "sequence_start": sequence,
        "raw_ref": raw_ref,
        "schema_version": "1.2.0",
        "adapter_version": adapter_version,
        "checksum": payload.get("checksum", payload.get("cs", data.get("checksum", data.get("cs", "")))),
        "bids": data.get("b", []),
        "asks": data.get("a", []),
        "quality_flags": quality_flags,
        "native": payload,
    })


# K1 (owner 25 Nov): OKX v5 public market data. Facts taken from OKX's v5 docs (read 25 Nov; to be re-checked on recorded data):
# - a `books` push is {"arg": {"channel", "instId"}, "action": "snapshot" | "update", "data": [ {asks, bids, ts, checksum, prevSeqId, seqId} ]};
#   each level is [price, size, "0" (deprecated), order count], all strings; for SWAP the size is a number of CONTRACTS.
# - `checksum` is deprecated: fixed to 0, "must no longer be used". Continuity is prevSeqId == the previous message's seqId; a snapshot has prevSeqId -1.
#   A no-change keepalive has empty asks/bids and prevSeqId == seqId; after maintenance a reset update may carry seqId < prevSeqId.
OKX_BOOK_CHANNELS = ("books", "books5")


def okx_contracts_to_base(size: str, contract_value: Decimal) -> str:
    """The ONE place an OKX contract count becomes a base-asset quantity (size x ctVal). A ctVal of exactly 1 keeps the venue's string unchanged."""
    if contract_value <= 0:
        raise ValueError("OKX contract value must be positive")
    if contract_value == 1:
        return size
    return str(Decimal(size) * contract_value)


def okx_base_to_contracts(quantity: str, contract_value: Decimal) -> str:
    """K3 (owner 27 Nov): the ONE place a base-asset order quantity becomes an OKX contract count (base / ctVal), the inverse of okx_contracts_to_base. The result is exact (Decimal): whether it
    is a whole number of the instrument's lot and at least its minimum is the transport's check before anything is sent, never rounded here."""
    if contract_value <= 0:
        raise ValueError("OKX contract value must be positive")
    if contract_value == 1:
        return quantity
    text = format((Decimal(quantity) / contract_value).normalize(), "f")
    return text if text != "-0" else "0"


def normalize_okx_books(
    payload: dict[str, Any],
    receive_ts_ns: int,
    resolve: SymbolResolver,
    *,
    contract_value: Decimal,
    raw_ref: str = "",
    adapter_version: str = "okx-books-v1",
) -> MarketEvent:
    """One OKX `books`/`books5` push as a core BOOK_SNAPSHOT / BOOK_DELTA, sizes in the BASE asset (contracts x ctVal; pass ctVal 1 for spot).
    `native` is the data item with `arg` and `action`, so the book reads `prevSeqId` from it. The deprecated checksum is never validated."""
    arg = payload["arg"]
    channel = arg["channel"]
    if channel not in OKX_BOOK_CHANNELS:
        raise ValueError(f"OKX channel {channel!r} is not a book channel this adapter reads")
    data = payload["data"]
    if not isinstance(data, list) or len(data) != 1:
        raise ValueError("OKX book push must carry exactly one data item")
    item = data[0]
    symbol = arg["instId"]
    action = payload.get("action", "snapshot" if channel == "books5" else "")
    if action not in ("snapshot", "update"):
        raise ValueError(f"OKX book action {action!r} is not snapshot or update")
    sequence = int(item["seqId"])
    exchange_ms = int(item.get("ts", receive_ts_ns // 1_000_000))
    quality_flags = []
    if receive_ts_ns < exchange_ms * 1_000_000:
        quality_flags.append("NEGATIVE_RECEIVE_LATENCY")
    if "ts" not in item:
        quality_flags.append("EXCHANGE_TS_SUBSTITUTED")

    def levels(side: list) -> list[list[str]]:
        return [[str(level[0]), okx_contracts_to_base(str(level[1]), contract_value)] for level in side]

    native = {"arg": dict(arg), "action": action, **item}
    if channel == "books5":
        native.pop("prevSeqId", None)          # books5 is snapshot-only: no sequence chain to check
    return MarketEvent.from_dict({
        "event_id": stable_id("canonical", raw_ref or "OKX", symbol, sequence, receive_ts_ns),
        "event_type": EventType.BOOK_SNAPSHOT if action == "snapshot" else EventType.BOOK_DELTA,
        "venue": "OKX",
        "instrument_id": resolve("OKX", symbol),
        "exchange_ts_ns": exchange_ms * 1_000_000,
        "source_ts_ns": exchange_ms * 1_000_000,
        "receive_ts_ns": receive_ts_ns,
        "sequence": sequence,
        "sequence_start": sequence,
        "raw_ref": raw_ref,
        "schema_version": "1.2.0",
        "adapter_version": adapter_version,
        "checksum": "",
        "bids": levels(item.get("bids", [])),
        "asks": levels(item.get("asks", [])),
        "quality_flags": quality_flags,
        "native": native,
    })
