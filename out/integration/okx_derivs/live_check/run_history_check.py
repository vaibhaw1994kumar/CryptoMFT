"""OKX funding-history part of the live check, re-run after the User-Agent fix (owner's yes, 3 Dec: the 5-minute check includes one funding-history call and its mark calls).
Public REST via my.okx.com, last 24 h only (3 settlements): one history page and 3 mark-candle calls. Writes only under this folder. Run wrapper, no reusable logic."""
import json, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3] / "crypto_MFT_arb_platform" / "src"))
from crypto_stat_arb.funding_history import fetch_okx, urllib_get, write_jsonl  # noqa: E402
now_ms = int(time.time() * 1000)
calls = []
http = lambda url: (calls.append(url.split("?")[0]), urllib_get(url))[1]
stats = {}
records = fetch_okx("SOL-USDT-SWAP", "SOL-USDT-PERP", now_ms - 24 * 3_600_000, now_ms, http=http, stats=stats, api="https://my.okx.com")
write_jsonl(records, HERE / "funding_okx_last24h.jsonl")
out = {"window_ms": [now_ms - 24 * 3_600_000, now_ms], "calls": calls, "records": len(records), **stats, "rows": records}
(HERE / "history_check_summary.json").write_text(json.dumps(out, indent=1))
print(json.dumps(out, indent=1))
