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
RUN = sys.argv[2] if len(sys.argv) > 2 else "okx_live"                 # output folder and json name
REST_HOST = sys.argv[3] if len(sys.argv) > 3 else "my.okx.com"        # www.okx.com times out from the Mac; the VM reaches both
HOST_LABEL = sys.argv[4] if len(sys.argv) > 4 else "MAC (not the production host)"
URL = f"https://{REST_HOST}/api/v5/public/instruments?instType=SWAP&instId=SOL-USDT-SWAP"
TIME_URL = f"https://{REST_HOST}/api/v5/public/time"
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
          "recv_minus_exchange_ms": [], "trade_recv_minus_exchange_ms": [], "rest": []}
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
    checks["trade_recv_minus_exchange_ms"].append((tick.receive_ts_ns - tick.exchange_ts_ns) / 1e6)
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
    HERE / "config_okx_check.json", HERE, RUN,
    LiveFeedSettings(venues=("OKX",), okx_market="linear", okx_contract_value=units["contract_value"], trade_streams_enabled=True,
                     max_runtime_seconds=SECONDS, durable=False, udp_enabled=False, rotate_bytes=2_000_000_000),
    event_listener=on_event, trade_listener=on_trade,
)
service_box["s"] = service


def probe_time():
    """One OKX REST server-time call: round trip, and venue time minus the host's midpoint (carries +/- half the round trip)."""
    request = urllib.request.Request(TIME_URL, headers={"User-Agent": "Mozilla/5.0"})
    t0 = time.time_ns()
    body = json.loads(urllib.request.urlopen(request, timeout=5, context=verified_ssl_context()).read())
    t1 = time.time_ns()
    venue_ms = int(body["data"][0]["ts"])
    return (t1 - t0) / 1e6, venue_ms - (t0 + t1) / 2e6


async def main():
    async def prober():
        loop = asyncio.get_running_loop()
        while True:
            try:
                checks["rest"].append(await loop.run_in_executor(None, probe_time))
            except Exception as exc:  # a failed probe is counted, never retried at once
                checks["rest"].append(("error", type(exc).__name__))
            await asyncio.sleep(10)
    task = asyncio.create_task(prober())
    try:
        return await service.run()
    finally:
        task.cancel()

manifest = asyncio.run(main())

def dist(values):
    v = sorted(values)
    q = lambda p: round(v[min(len(v) - 1, int(p * len(v)))], 2) if v else None
    return {"p1": q(0.01), "p50": q(0.5), "p90": q(0.9), "p99": q(0.99), "max": round(v[-1], 2) if v else None, "n": len(v)}
rest_ok = [x for x in checks["rest"] if x[0] != "error"]
st = service.stats["OKX"]
book = service.books["OKX"]
out = {
    "label": f"LIVE_PUBLIC_OKX from {HOST_LABEL}", "rest_host": REST_HOST, "seconds": SECONDS,
    "instrument": {k: row[k] for k in ("native_symbol", "quantity_unit", "contract_multiplier", "price_tick_size", "quantity_step", "min_quantity", "status")},
    "base_units": units,
    "stats": {k: getattr(st, k) for k in ("connections", "connection_attempts", "disconnects", "resyncs", "raw_frames", "book_stream_frames", "control_frames",
                                          "parse_errors", "normalization_errors", "validation_errors", "subscription_acks", "subscription_rejections",
                                          "trade_raw_frames", "trade_parse_errors", "trade_normalization_errors", "invalid_trades", "trade_ticks", "last_error")
              if hasattr(st, k)},
    "book_integrity": {k: getattr(book.stats, k) for k in book.stats.__slots__},
    "final_book_state": book.state.value,
    "checks": {**{k: (dict(v) if isinstance(v, Counter) else v) for k, v in checks.items() if k not in ("recv_minus_exchange_ms", "trade_recv_minus_exchange_ms", "rest")},
               "book_recv_minus_book_ts_ms": dist(checks["recv_minus_exchange_ms"]),
               "trade_recv_minus_fill_ts_ms": dist(checks["trade_recv_minus_exchange_ms"]),
               "rest_round_trip_ms": dist([x[0] for x in rest_ok]),
               "venue_clock_minus_host_ms": dist([x[1] for x in rest_ok]),
               "rest_errors": len(checks["rest"]) - len(rest_ok),
               "latency_note": "book ts is OKX's book generation time and `books` pushes increments every 100 ms, so book delay includes that batching; trade ts is the fill time; neither is corrected for OKX's clock (venue_clock_minus_host_ms bounds it)"},
    "manifest_canonical_events": manifest.get("canonical_events"),
}
(HERE / f"{RUN}_check.json").write_text(json.dumps(out, indent=1, default=str))
print(json.dumps(out, indent=1, default=str))
