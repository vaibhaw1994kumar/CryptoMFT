"""K1 first live check (run wrapper; no reusable logic). Public OKX market data only, bounded by max_runtime_seconds."""
import asyncio, json, sys, time, urllib.request
from collections import Counter
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2] / "crypto_MFT_arb_platform"
sys.path.insert(0, str(ROOT / "src"))
from crypto_stat_arb.contract_master import normalize_okx, okx_base_units  # noqa: E402
from crypto_stat_arb.live_feed import LiveFeedSettings, LiveOrderBookService  # noqa: E402
from crypto_stat_arb.testnet import verified_ssl_context  # noqa: E402  (verification on; certifi bundle when the CA store is empty)

SECONDS = float(sys.argv[1]) if len(sys.argv) > 1 else 600.0
URL = "https://my.okx.com/api/v5/public/instruments?instType=SWAP&instId=SOL-USDT-SWAP"
body = json.loads(urllib.request.urlopen(urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0"}), timeout=15, context=verified_ssl_context()).read())
(row,) = normalize_okx(body["data"], "swap", URL, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
units = okx_base_units(row)

config = json.loads((ROOT / "config" / "research.json").read_text())
config = json.loads(json.dumps(config).replace("BTC-USDT-SPOT", "SOL-USDT-SWAP").replace('"BTCUSDT"', '"SOLUSDT"'))
okx_row = dict(next(x for x in config["instruments"] if x["venue"] == "BYBIT"), venue="OKX", symbol="SOL-USDT-SWAP",
               tick_size=units["tick_size"], quantity_step=units["quantity_step"], min_quantity=units["min_quantity"])
config["instruments"].append(okx_row)
(HERE / "config_okx_check.json").write_text(json.dumps(config, indent=1))

checks = {"book_events": 0, "snapshots": 0, "updates": 0, "keepalives": 0, "states": Counter(), "invalid_reasons": Counter(),
          "seq_jumps": Counter(), "trades": 0, "trade_vs_touch": Counter(), "trade_dev_bps_max": 0.0, "levels_max": {"bids": 0, "asks": 0},
          "recv_minus_exchange_ms": []}
service_box = {}

def on_event(event, book, state, accepted):
    checks["book_events"] += 1
    checks["states"][state.value] += 1
    if book.invalid_reason:
        checks["invalid_reasons"][book.invalid_reason.split(":")[0]] += 1
    if event.event_type.value == "BOOK_SNAPSHOT":
        checks["snapshots"] += 1
    else:
        checks["updates"] += 1
        prev = event.native.get("prevSeqId")
        if prev == event.sequence and not event.bids and not event.asks:
            checks["keepalives"] += 1
        elif prev is not None:
            jump = event.sequence - int(prev)
            checks["seq_jumps"]["1" if jump == 1 else "2-10" if 2 <= jump <= 10 else ">10" if jump > 10 else "<=0"] += 1
    checks["levels_max"]["bids"] = max(checks["levels_max"]["bids"], len(book.bids))
    checks["levels_max"]["asks"] = max(checks["levels_max"]["asks"], len(book.asks))
    checks["recv_minus_exchange_ms"].append((event.receive_ts_ns - event.exchange_ts_ns) / 1e6)

def on_trade(tick):
    checks["trades"] += 1
    book = service_box["s"].books["OKX"]
    if book.state.value != "VALID":
        checks["trade_vs_touch"]["book_not_valid"] += 1
        return
    bid, ask = book.best_bid, book.best_ask
    tick_size = Decimal(units["tick_size"])
    if bid - tick_size <= tick.price <= ask + tick_size:
        checks["trade_vs_touch"]["within_touch_1tick"] += 1
    else:
        checks["trade_vs_touch"]["outside_touch"] += 1
    mid = (bid + ask) / 2
    checks["trade_dev_bps_max"] = max(checks["trade_dev_bps_max"], float(abs(tick.price - mid) / mid * 10000))
    side_ok = (tick.aggressor_side == "BUY" and tick.price >= mid) or (tick.aggressor_side == "SELL" and tick.price <= mid)
    checks["trade_vs_touch"]["side_consistent" if side_ok else "side_inconsistent"] += 1

service = LiveOrderBookService(
    HERE / "config_okx_check.json", HERE, "okx_live",
    LiveFeedSettings(venues=("OKX",), okx_market="linear", okx_contract_value=units["contract_value"], trade_streams_enabled=True,
                     max_runtime_seconds=SECONDS, durable=False, udp_enabled=False, rotate_bytes=2_000_000_000),
    event_listener=on_event, trade_listener=on_trade,
)
service_box["s"] = service
manifest = asyncio.run(service.run())

lat = sorted(checks["recv_minus_exchange_ms"])
q = lambda p: round(lat[min(len(lat) - 1, int(p * len(lat)))], 2) if lat else None
st = service.stats["OKX"]
book = service.books["OKX"]
out = {
    "label": "LIVE_PUBLIC_OKX_FROM_MAC (not the production host)", "seconds": SECONDS,
    "instrument": {k: row[k] for k in ("native_symbol", "quantity_unit", "contract_multiplier", "price_tick_size", "quantity_step", "min_quantity", "status")},
    "base_units": units,
    "stats": {k: getattr(st, k) for k in ("connections", "connection_attempts", "disconnects", "resyncs", "raw_frames", "book_stream_frames", "control_frames",
                                          "parse_errors", "normalization_errors", "validation_errors", "subscription_acks", "subscription_rejections",
                                          "trade_raw_frames", "trade_parse_errors", "trade_normalization_errors", "invalid_trades", "trade_ticks", "last_error")
              if hasattr(st, k)},
    "book_integrity": {k: getattr(book.stats, k) for k in book.stats.__slots__},
    "final_book_state": book.state.value,
    "checks": {**{k: (dict(v) if isinstance(v, Counter) else v) for k, v in checks.items() if k != "recv_minus_exchange_ms"},
               "recv_minus_exchange_ms_uncorrected": {"p50": q(0.5), "p90": q(0.9), "p99": q(0.99), "n": len(lat)}},
    "manifest_canonical_events": manifest.get("canonical_events"),
}
(HERE / "okx_live_check.json").write_text(json.dumps(out, indent=1, default=str))
print(json.dumps(out, indent=1, default=str))
