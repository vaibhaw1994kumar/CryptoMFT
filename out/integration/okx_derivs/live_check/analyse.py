"""Summarise the live check against the report's unverified items (run wrapper; no reusable logic)."""
import json, statistics
from pathlib import Path
HERE = Path(__file__).resolve().parent
parts = sorted((HERE / "stream" / "okx_derivs_check").glob("part-*"))
rows = [json.loads(l) for p in parts if (p / "derivatives.jsonl").exists() for l in (p / "derivatives.jsonl").read_text().splitlines()]
by = {}
for r in rows:
    ch = next(f for f in r["quality_flags"] if f.startswith("CHANNEL_"))
    by.setdefault(ch, []).append(r)
out = {"tickers": len(rows), "by_channel": {}}
for ch, rs in by.items():
    ts = [r["exchange_ts_ns"] / 1e9 for r in rs]
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    nat = rs[-1]["native"]
    out["by_channel"][ch] = {"n": len(rs), "gap_s_median": statistics.median(gaps) if gaps else None, "gap_s_max": max(gaps) if gaps else None,
                             "arg": nat.get("arg"), "data_keys": sorted(nat["data"][0]) if nat.get("data") else None, "example_row": nat["data"][0] if nat.get("data") else None}
last = rows[-1] if rows else {}
out["last_ticker"] = {k: last.get(k) for k in ("mark_price", "index_price", "funding_rate", "next_funding_ts_ns", "funding_interval_hours", "quality_flags")}
s = json.loads((HERE / "live_check_summary.json").read_text())
out["stats"] = s["stats"]; out["funding_history"] = {k: v for k, v in s["funding_history"].items() if k != "rows"}
out["funding_rows"] = s["funding_history"].get("rows")
print(json.dumps(out, indent=1, default=str))
