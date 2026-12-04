"""RECORDER STALL, close worker on the VM (owner 4 Dec: "yes restart the recorder three venue with the new fix on the VM, recorde for 1 hour on the VM for OKX, Bybit and Binance, test the mechanics then").
Run wrapper only, no reusable logic: the committed okx_recording_2dec/run_three_venue_record.py "three" mode (books + trades + mark/index/funding, three venues, arrival stamps, feed-health block,
durable) with ONE change, LiveFeedSettings.recorder_close_worker=True (core 0617b77), importing from the frozen copy given as CODE_ROOT (not ~/cmft, which predates the switch).
Usage: run_cw_record.py CODE_ROOT SECONDS OUT_DIR SESSION_ID ROTATE_BYTES. Public market data only, no keys."""
import asyncio, json, sys, time, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(ROOT / "src"))
from crypto_stat_arb.contract_master import normalize_okx, okx_base_units  # noqa: E402
from crypto_stat_arb.live_feed import LiveFeedSettings, LiveOrderBookService  # noqa: E402
from crypto_stat_arb.testnet import verified_ssl_context  # noqa: E402

SECONDS, OUT, SESSION, ROTATE = float(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], int(sys.argv[5])
URL = "https://www.okx.com/api/v5/public/instruments?instType=SWAP&instId=SOL-USDT-SWAP"
body = json.loads(urllib.request.urlopen(urllib.request.Request(URL, headers={"User-Agent": "cmft-okx-rec/1"}), timeout=15, context=verified_ssl_context()).read())
(row,) = normalize_okx(body["data"], "swap", URL, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
units = okx_base_units(row)
OUT.mkdir(parents=True, exist_ok=True)
settings = LiveFeedSettings(venues=("BINANCE", "BYBIT", "OKX"), okx_market="linear", okx_contract_value=units["contract_value"], okx_clock_probe_seconds=60.0,
                            derivative_streams_enabled=True, okx_derivatives=True,
                            binance_market="linear", bybit_market="linear", trade_streams_enabled=True, arrival_stamp=True, trade_arrival_stamp=True, feed_health_block=True,
                            max_runtime_seconds=SECONDS, durable=True, udp_enabled=False, rotate_bytes=ROTATE,
                            recorder_close_worker=True)          # the one change under test
service = LiveOrderBookService(HERE / "config_three_venue.json", OUT, SESSION, settings)
manifest = asyncio.run(service.run())
(OUT / f"{SESSION}_summary.json").write_text(json.dumps({"okx_units": units, "recorder_close_worker": True, "manifest_keys": sorted(manifest)[:50], "canonical_events": manifest.get("canonical_events")}, indent=1, default=str))
print("DONE", manifest.get("canonical_events"))
