"""Hand funding correction for the folder c desk arms (owner 5 Dec "go ahead"): OKX settlements of 3 Dec that the runs flagged FUNDING_RATE_MISSING (position recorded in each arm's
funding_report.json flags) x the downloaded OKX rate and settlement mark. Amount to us = -position x rate x mark (a long pays a positive rate). Results only, no reusable logic."""
import json
from decimal import Decimal
rates = {r["funding_ts_ms"] * 1_000_000: r for r in map(json.loads, open("okx_SOL-USDT-SWAP_funding_3dec.jsonl"))}
positions = {   # from ~/cmft_sor_20261205c/out_<arm>/funding_report.json flags (FUNDING_RATE_MISSING, venue OKX), read 5 Dec 18:0x UTC
    "dyn_asrun": {1796256000000000000: "0", 1796284800000000000: "0", 1796313600000000000: "0"},
    "dyn_cap": {1796256000000000000: "1.98", 1796284800000000000: "10.51", 1796313600000000000: "36.40"},
    "split_asrun": {1796256000000000000: "0", 1796284800000000000: "0", 1796313600000000000: "0"},
    "split_cap": {1796256000000000000: "0", 1796284800000000000: "-208.41", 1796313600000000000: "-208.41"},
}
out = {}
for arm, pos in positions.items():
    rows = []
    for ts, q in sorted(pos.items()):
        r = rates[ts]
        amt = -Decimal(q) * Decimal(r["rate"]) * Decimal(r["mark_price"])
        rows.append({"funding_ts_ns": ts, "position": q, "rate": r["rate"], "mark": r["mark_price"], "amount_usdt": str(round(amt, 6))})
    out[arm] = {"rows": rows, "okx_funding_usdt": str(round(sum(Decimal(x["amount_usdt"]) for x in rows), 6))}
print(json.dumps(out, indent=1))
json.dump(out, open("funding_correction.json", "w"), indent=1)
