"""User 7 Dec (item 14, maker.fill_lot_floor): before (cmft_sor_round_sg_20261206T173614, switch off) vs after (cmft_sor_lotf_sg_..., switch on) per arm. Aggregates only, no order ids.
Per arm and side: fills, maker fills, fills off the venue's lot grid and their sub-lot quantity, filled quantity by venue, orders ending off the grid, the parent's end, the pair-economics summary."""
import gzip, json, sys
from collections import Counter
from decimal import Decimal
from pathlib import Path
LOT = {"BYBIT": Decimal("0.1"), "BINANCE": Decimal("0.01"), "OKX": Decimal("0.01")}
SUFFIX = "_lotf"
if "--suffix" in sys.argv:   # 7 Dec (item 8a): the same reader for the impact arms (out_<arm>_impact)
    i = sys.argv.index("--suffix"); SUFFIX = sys.argv[i + 1]; del sys.argv[i:i + 2]
before, after = Path(sys.argv[1]), Path(sys.argv[2])
def rows(p):
    return [json.loads(l) for l in gzip.open(p, "rt") if l.strip()]
def side(d):
    fills = rows(d / "session_fills.jsonl.gz")
    off = [f for f in fills if Decimal(f["fill_quantity"]) % LOT[f["venue"]] != 0]
    maker = [f for f in fills if str((f.get("order") or {}).get("liquidity") or f.get("liquidity") or "").upper() == "MAKER" or (f.get("order") or {}).get("post_only") is True]
    by_venue = {}
    for f in fills:
        by_venue[f["venue"]] = by_venue.get(f["venue"], Decimal(0)) + Decimal(f["fill_quantity"])
    cum = {}
    for f in fills:
        cum[f["order_id"]] = (f["venue"], Decimal(f["cumulative_filled_quantity"]))
    ev = rows(d / "routing_events.jsonl.gz")
    par = [(e.get("payload") or e) | {"_t": e["event_type"]} for e in ev if str(e.get("event_type", "")).startswith("PARENT_")]
    end = [p for p in par if p["_t"] in ("PARENT_EXPIRED", "PARENT_ENDED")]
    pe = json.loads((d / "session_pair_economics.json").read_text())["summary"]
    pe = {k: {x: (round(v[x], 4) if isinstance(v.get(x), float) else v.get(x)) for x in ("n", "mean")} for k, v in pe.items() if k in ("pair_gross_bps", "pair_net_bps")}
    gate = json.loads((d / "economics_gate.json").read_text())
    return {"fills": len(fills), "maker_fills": len(maker), "off_grid_fills": len(off),
            "off_grid_sub_lot_qty": str(sum((Decimal(f["fill_quantity"]) % LOT[f["venue"]] for f in off), Decimal(0))),
            "filled_by_venue": {k: str(v) for k, v in sorted(by_venue.items())},
            "orders_ending_off_grid": sum(1 for v, q in cum.values() if q % LOT[v] != 0),
            "parent_end": (end[0]["_t"], end[0].get("state"), end[0].get("filled"), end[0].get("remaining")) if end else None,
            "pair_economics": pe, "economics_gate": {k: gate.get(k) for k in ("status", "passed", "failures", "result") if k in gate}}
out = {}
for arm in sys.argv[3:]:
    b, a = before / f"out_{arm}", after / f"out_{arm}{SUFFIX}"
    if not (a / "done.txt").exists():
        out[arm] = "NOT DONE"; continue
    out[arm] = {"before_off": side(b), "after_on": side(a), "after_label": json.loads((a / "session_manifest.json").read_text()).get("case_label")}
print(json.dumps(out, indent=1, default=str))
