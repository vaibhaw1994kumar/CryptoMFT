"""OKX settled funding history download (owner's yes, 3 Dec, typed in the Part C chat: "Yes, download it"). Run wrapper, no reusable logic.
SOL-USDT-SWAP only, public REST via my.okx.com (www.okx.com does not answer from the owner's Mac), no keys. Asked window: 2019-01-01 to now; OKX serves what it
serves (the report states how far back it went). Paced: at least 0.5 s between calls (OKX's limit for this endpoint is not verified; ccxt-style limits are
around 10 calls per 2 s). Writes only under this folder (never data/)."""
import json, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3] / "crypto_MFT_arb_platform" / "src"))
from crypto_stat_arb.funding import FundingRateBook  # noqa: E402
from crypto_stat_arb.funding_history import fetch_okx, urllib_get, write_jsonl  # noqa: E402

API, INST = "https://my.okx.com", "SOL-USDT-SWAP"
calls, last = [], [0.0]
def http(url):
    wait = 0.5 - (time.monotonic() - last[0])
    if wait > 0:
        time.sleep(wait)
    last[0] = time.monotonic()
    status, text = urllib_get(url)
    calls.append({"path": url.split("?")[0].split(".com")[1], "status": status})
    return status, text

# the page-size limit: one probe at 400 (ccxt pages at 400) - how many rows come back
probe = json.loads(http(f"{API}/api/v5/public/funding-rate-history?instId={INST}&limit=400")[1])
probe_rows = len(probe.get("data") or [])
start_ms, end_ms = 1546300800000, int(time.time() * 1000)          # 2019-01-01 UTC .. now
stats = {}
records = fetch_okx(INST, "SOL-USDT-PERP", start_ms, end_ms, http=http, limit=100, stats=stats, api=API)
out = HERE / "okx_SOL-USDT-SWAP_funding.jsonl"
write_jsonl(records, out)
book = FundingRateBook().load_jsonl(out)
ts = [r["funding_ts_ms"] for r in records]
gaps = [(a, b) for a, b in zip(ts, ts[1:]) if b - a != 8 * 3_600_000]
off = [t for t in ts if t % (8 * 3_600_000) != 0]
rates = [float(r["rate"]) for r in records]
summary = {"asked_window_ms": [start_ms, end_ms], "limit_probe": {"asked": 400, "rows_returned": probe_rows}, "calls": len(calls),
           "calls_by_path": {p: sum(1 for c in calls if c["path"] == p) for p in sorted({c["path"] for c in calls})}, "non_200": [c for c in calls if c["status"] != 200],
           "records": len(records), **stats, "first_settlement_ms": ts[0] if ts else None, "last_settlement_ms": ts[-1] if ts else None,
           "first_utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime(ts[0] / 1000)) if ts else None, "last_utc": time.strftime("%Y-%m-%d %H:%M", time.gmtime(ts[-1] / 1000)) if ts else None,
           "rate_min": min(rates) if rates else None, "rate_max": max(rates) if rates else None, "rate_mean": sum(rates) / len(rates) if rates else None,
           "negative_rates": sum(1 for x in rates if x < 0), "realized_differs_from_requested": sum(1 for r in records if r["requested_rate"] != r["rate"]),
           "without_mark": sum(1 for r in records if not r["mark_price"]), "gaps_not_8h": [{"from_ms": a, "to_ms": b, "hours": (b - a) / 3_600_000} for a, b in gaps][:50],
           "n_gaps_not_8h": len(gaps), "off_8h_boundary": len(off), "funding_book_rejected": len(book.rejected), "funding_book_realized": len(book.realized),
           "output": out.name}
(HERE / "download_summary.json").write_text(json.dumps(summary, indent=1))
print(json.dumps(summary, indent=1))
