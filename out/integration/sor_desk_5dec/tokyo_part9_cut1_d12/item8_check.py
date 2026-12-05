"""SOR open item 8 check (owner 5 Dec): the committed metrics.pair_economics (core ef880d3, copied beside this reader) over folder d's existing outputs, to compare with the hand-computed
D4 pair figures. Short-lived reader, results only (aggregates; no ids)."""
import gzip, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from metrics_ef880d3 import pair_economics
def rows(p):
    p = Path(p); p = p if p.exists() else Path(str(p) + ".gz")
    op = gzip.open if p.suffix == ".gz" else open
    with op(p, "rt") as f: return [json.loads(l) for l in f if l.strip()]
for d in sys.argv[1:]:
    fills, journal = rows(Path(d) / "session_fills.jsonl"), rows(Path(d) / "session_intent_journal.jsonl")
    pe = pair_economics(fills, journal, reps=200)
    r = pe["rows"]; full = [x for x in r if x["fully_hedged"]]
    net_usd = sum(x["pair_net_bps"] * x["qty"] * x["maker_price"] / 1e4 for x in full)
    notional = sum(x["qty"] * x["maker_price"] for x in full)
    print(json.dumps({"run": Path(d).name, "rows": len(r), "taker_rows": sum(1 for x in r if x.get("primary_liquidity") == "taker"), "fully_hedged": len(full),
                      "qty": round(sum(x["qty"] for x in r), 4), "net_usdt": round(net_usd, 2), "net_bps_notional_weighted": round(net_usd / notional * 1e4, 3) if notional else None,
                      "gross_usdt": round(pe["summary"]["pair_usdt"]["gross_usdt_total"], 2), "hedge_delay_s_range": [round(min(x["first_hedge_fill_delay_s"] for x in full), 4), round(max(x["first_hedge_fill_delay_s"] for x in full), 4)] if full else None}))
