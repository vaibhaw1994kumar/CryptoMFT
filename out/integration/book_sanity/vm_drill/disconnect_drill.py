"""BOOK SANITY item 3 (owner 3 Dec, "Yes, run them"): a run wrapper, no reusable logic. Public market data only, no keys. A separate, short-lived feed (books only) next to the running
recorders, which are not touched. Each venue's connections are closed once, in turn; the book state of every venue is sampled every 20 ms, and the time from the close to the book's
reset, the reconnect attempt, the connection, the rebuild and VALID again is reported (aggregates only).
Usage: disconnect_drill.py CONFIG_JSON OUT_DIR"""
import asyncio, json, sys, time, urllib.request
from pathlib import Path

ROOT = Path.home() / "cmft" / "crypto_MFT_arb_platform"
sys.path.insert(0, str(ROOT / "src"))
from crypto_stat_arb.contract_master import normalize_okx, okx_base_units  # noqa: E402
from crypto_stat_arb.live_feed import LiveFeedSettings, LiveOrderBookService, public_websocket_connector  # noqa: E402
from crypto_stat_arb.testnet import verified_ssl_context  # noqa: E402

CONFIG, OUT = Path(sys.argv[1]), Path(sys.argv[2])
SCHEDULE = tuple((v, float(t)) for v, t in (x.split(":") for x in (sys.argv[3] if len(sys.argv) > 3 else "BYBIT:40,BINANCE:120,OKX:200").split(",")))
RUN_S = float(sys.argv[4]) if len(sys.argv) > 4 else 300.0
URL = "https://www.okx.com/api/v5/public/instruments?instType=SWAP&instId=SOL-USDT-SWAP"
body = json.loads(urllib.request.urlopen(urllib.request.Request(URL, headers={"User-Agent": "cmft-okx-drill/1"}), timeout=15, context=verified_ssl_context()).read())
(row,) = normalize_okx(body["data"], "swap", URL, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
units = okx_base_units(row)

opened: dict[str, list] = {}
attempts: dict[str, list[float]] = {}
connected: dict[str, list[float]] = {}
t0 = time.monotonic()


def connector(venue, url):
    inner = public_websocket_connector(venue, url)

    class Wrap:
        async def __aenter__(self_):
            attempts.setdefault(venue, []).append(time.monotonic() - t0)
            ws = await inner.__aenter__()
            connected.setdefault(venue, []).append(time.monotonic() - t0)
            opened.setdefault(venue, []).append(ws)
            return ws

        async def __aexit__(self_, *exc):
            return await inner.__aexit__(*exc)
    return Wrap()


settings = LiveFeedSettings(venues=("BINANCE", "BYBIT", "OKX"), binance_market="linear", bybit_market="linear", okx_market="linear", okx_contract_value=units["contract_value"],
                            trade_streams_enabled=False, derivative_streams_enabled=False, durable=False, udp_enabled=False, max_runtime_seconds=RUN_S)
OUT.mkdir(parents=True, exist_ok=True)
service = LiveOrderBookService(CONFIG, OUT, "book_drill", settings, websocket_connector=connector)
timeline: dict[str, list] = {v: [] for v, _ in SCHEDULE}
closed_at: dict[str, float] = {}


async def monitor():
    last = {}
    done = set()
    while time.monotonic() - t0 < RUN_S - 2:
        now = time.monotonic() - t0
        for venue, at in SCHEDULE:
            if venue not in done and now >= at:
                done.add(venue)
                closed_at[venue] = now
                for ws in list(opened.get(venue, [])):
                    asyncio.create_task(ws.close())          # not awaited here: the close handshake must not pause the 20 ms sampling (the first run's Bybit row was blind for it)
                opened[venue] = []
        for venue, book in getattr(service, "books", {}).items():
            st = getattr(getattr(book, "state", None), "value", str(getattr(book, "state", "")))
            if last.get(venue) != st:
                timeline.setdefault(venue, []).append((round(now, 3), st))
                last[venue] = st
        await asyncio.sleep(0.02)


async def main():
    run = asyncio.create_task(service.run())
    await monitor()
    return await run

manifest = asyncio.run(main())
report = {"label": "BOOK SANITY item 3: forced disconnect drill on the Tokyo VM, public data only, books only; aggregates", "schedule_s": dict(SCHEDULE), "run_s": RUN_S, "venues": {}}
for venue, at in SCHEDULE:
    c = closed_at.get(venue)
    tl = timeline.get(venue, [])
    after = [(t, s) for t, s in tl if c is not None and t >= c]
    left = next((t for t, s in after if s != "VALID"), None)
    back = next((t for t, s in after if s == "VALID" and left is not None and t > left), None)
    att = next((t for t in attempts.get(venue, []) if c is not None and t >= c), None)
    con = next((t for t in connected.get(venue, []) if c is not None and t >= c), None)
    stats = getattr(service, "stats", {}).get(venue)
    report["venues"][venue] = {"closed_at_s": c, "states_after_close": [s for _, s in after][:12],
                               "to_reset_ms": None if left is None else round((left - c) * 1000, 1),
                               "to_reconnect_attempt_ms": None if att is None else round((att - c) * 1000, 1),
                               "to_connected_ms": None if con is None else round((con - c) * 1000, 1),
                               "to_valid_again_ms": None if back is None else round((back - c) * 1000, 1),
                               "reconnects": getattr(stats, "reconnects", None), "resyncs": getattr(stats, "resyncs", None), "gaps": getattr(stats, "gaps", getattr(stats, "book_gaps", None)),
                               "connections_opened": len(connected.get(venue, []))}
(OUT / "disconnect_drill_report.json").write_text(json.dumps(report, indent=1, default=str))
print(json.dumps(report["venues"], indent=1, default=str))
