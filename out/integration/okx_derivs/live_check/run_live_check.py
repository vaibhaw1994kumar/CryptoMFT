"""OKX derivatives live check (owner's yes, 3 Dec, typed in the Part C chat: "yes, run the 5-minute live check"). Run wrapper, no reusable logic.
PUBLIC market data only, from this Mac: no keys, no orders, no VM. REST via my.okx.com (www.okx.com does not answer from here); WebSocket ws.okx.com. 1) 5 minutes of the OKX public connection with okx_derivatives on (books + the three
derivatives channels); 2) one funding-history page and its mark-candle calls for the last 24 h. Writes only under this folder."""
import asyncio, json, sys, time, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3] / "crypto_MFT_arb_platform"
sys.path.insert(0, str(ROOT / "src"))
from crypto_stat_arb.contract_master import normalize_okx, okx_base_units  # noqa: E402
from crypto_stat_arb.funding_history import fetch_okx, urllib_get, write_jsonl  # noqa: E402
from crypto_stat_arb.live_feed import LiveFeedSettings, LiveOrderBookService  # noqa: E402
from crypto_stat_arb.testnet import verified_ssl_context  # noqa: E402

SECONDS = float(sys.argv[1]) if len(sys.argv) > 1 else 300.0
URL = "https://my.okx.com/api/v5/public/instruments?instType=SWAP&instId=SOL-USDT-SWAP"
body = json.loads(urllib.request.urlopen(urllib.request.Request(URL, headers={"User-Agent": "cmft-okx-check/1"}), timeout=15, context=verified_ssl_context()).read())
(row,) = normalize_okx(body["data"], "swap", URL, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
units = okx_base_units(row)
settings = LiveFeedSettings(venues=("OKX",), okx_market="linear", okx_contract_value=units["contract_value"], derivative_streams_enabled=True, okx_derivatives=True,
                            max_runtime_seconds=SECONDS, durable=False, udp_enabled=False)
service = LiveOrderBookService(HERE.parents[1] / "okx_recording_2dec" / "config_three_venue.json", HERE / "stream", "okx_derivs_check", settings)
manifest = asyncio.run(service.run())
st = service.stats["OKX"]
summary = {"seconds": SECONDS, "okx_units": units, "stats": {k: getattr(st, k) for k in ("derivative_connections", "derivative_ticks", "derivative_errors", "subscription_acks",
                                                                                          "subscription_rejections", "control_frames", "parse_errors", "last_error")},
           "derivatives_recorded": manifest.get("derivatives") if isinstance(manifest.get("derivatives"), int) else None}
now_ms = int(time.time() * 1000)
hist_stats = {}
try:
    records = fetch_okx("SOL-USDT-SWAP", "SOL-USDT-PERP", now_ms - 24 * 3_600_000, now_ms, http=urllib_get, stats=hist_stats, api="https://my.okx.com")
    write_jsonl(records, HERE / "funding_okx_last24h.jsonl")
    summary["funding_history"] = {"records": len(records), **hist_stats, "rows": records}
except Exception as exc:                                   # report, do not hide
    summary["funding_history"] = {"error": f"{type(exc).__name__}: {exc}"}
(HERE / "live_check_summary.json").write_text(json.dumps(summary, indent=1, default=str))
print(json.dumps({k: v for k, v in summary.items() if k != "funding_history"}, default=str), json.dumps(summary["funding_history"], default=str)[:1500])
