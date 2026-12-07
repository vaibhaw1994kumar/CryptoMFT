"""Phase 3: three-venue public recording (run wrapper; no reusable logic). Public market data only. Usage: run_three_venue_record.py SECONDS OUT_DIR SESSION_ID"""
import asyncio, json, sys, time, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path.home() / "cmft" / "crypto_MFT_arb_platform" if (Path.home() / "cmft").exists() else HERE.parents[2] / "crypto_MFT_arb_platform"
sys.path.insert(0, str(ROOT / "src"))
from crypto_stat_arb.contract_master import normalize_okx, okx_base_units  # noqa: E402
from crypto_stat_arb.live_feed import LiveFeedSettings, LiveOrderBookService  # noqa: E402
from crypto_stat_arb.testnet import verified_ssl_context  # noqa: E402

SECONDS, OUT, SESSION = float(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
MODE = sys.argv[4] if len(sys.argv) > 4 else "three"      # "three": books + trades + mark/index/funding on all three venues (OKX derivatives: owner 3 Dec, core f8ae54d); "derivs": Binance + Bybit with mark/index/funding
URL = "https://www.okx.com/api/v5/public/instruments?instType=SWAP&instId=SOL-USDT-SWAP"
units = {"contract_value": None}
if MODE == "three":
    body = json.loads(urllib.request.urlopen(urllib.request.Request(URL, headers={"User-Agent": "cmft-okx-rec/1"}), timeout=15, context=verified_ssl_context()).read())
    (row,) = normalize_okx(body["data"], "swap", URL, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    units = okx_base_units(row)
OUT.mkdir(parents=True, exist_ok=True)
common = dict(binance_market="linear", bybit_market="linear", trade_streams_enabled=True, arrival_stamp=True, trade_arrival_stamp=True, feed_health_block=True,
              max_runtime_seconds=SECONDS, durable=True, udp_enabled=False,
              rotate_bytes=int(sys.argv[5]) if len(sys.argv) > 5 else 64 * 1024 * 1024,       # part size (was 256 MB): with the close worker on, the hash and line count leave the feed loop, so size hardly matters; 64 MB = 8x fewer closes than 8 MB, quick to hash
              recorder_close_worker=True,      # owner 4 Dec ("Yes, turn it on"): a closed part's hash, line count and manifest go to a worker thread (core 0617b77), not the feed loop
              recorder_io_thread=True)         # 7 Dec (owner: "run three venue recording there", Singapore): the recorder's file I/O in one thread (core 0af3916), as v1_20 sets it since 6 Dec
if MODE == "three":
    settings = LiveFeedSettings(venues=("BINANCE", "BYBIT", "OKX"), okx_market="linear", okx_contract_value=units["contract_value"], okx_clock_probe_seconds=60.0,
                                derivative_streams_enabled=True, okx_derivatives=True, **common)      # owner 3 Dec: "enable OKX derivatives on the VM recorder"
else:
    settings = LiveFeedSettings(venues=("BINANCE", "BYBIT"), derivative_streams_enabled=True, **common)
service = LiveOrderBookService(HERE / "config_three_venue.json", OUT, SESSION, settings)
manifest = asyncio.run(service.run())
(OUT / f"{SESSION}_summary.json").write_text(json.dumps({"okx_units": units, "manifest_keys": sorted(manifest)[:50], "canonical_events": manifest.get("canonical_events")}, indent=1, default=str))
print("DONE", manifest.get("canonical_events"))
