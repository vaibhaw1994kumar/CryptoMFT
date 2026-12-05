"""Read-only: per-plan cash and leftover position from session_fills, vs the equity's trading P&L; dyn_cap residual check (Part 9 follow-up item 1)."""
import collections, gzip, json, sys
from decimal import Decimal as D
run = sys.argv[1]
fills = [json.loads(l) for l in gzip.open(f"{run}/session_fills.jsonl.gz", "rt")]
plan = collections.defaultdict(lambda: {"cash": D(0), "fees": D(0), "qty": collections.defaultdict(D), "last_ts": 0, "first_ts": None, "n": 0, "roles": collections.Counter(), "last_px": {}})
venue_cash = collections.defaultdict(D); venue_pos = collections.defaultdict(D)
for f in fills:
    p = plan[f["parent_id"]]
    q, px, fee = D(f["fill_quantity"]), D(f["fill_price"]), D(f["fee_delta"])
    s = 1 if f["side"] == "BUY" else -1
    p["cash"] += -s * q * px - fee; p["fees"] += fee; p["qty"][f["venue"]] += s * q
    p["last_ts"] = max(p["last_ts"], f["ts_ns"]); p["first_ts"] = p["first_ts"] or f["ts_ns"]; p["n"] += 1
    p["roles"][f["order"].get("order_role")] += 1; p["last_px"][f["venue"]] = px
    venue_cash[f["venue"]] += -s * q * px - fee; venue_pos[f["venue"]] += s * q
rec = json.load(open(f"{run}/economic_reconciliation.json"))
print("plans with fills:", len(plan), " fills:", len(fills))
print("venue end pos:", {v: str(q) for v, q in venue_pos.items()}, " net:", str(sum(venue_pos.values())))
for v in venue_cash:
    tp = D(rec["venues"][v]["trading_pnl"]); fees = D(rec["venues"][v]["fees_at_fill_time"])
    inv = tp + fees - venue_cash[v] - 0  # trading_pnl excludes fees; cash here includes fees
    print(f"{v}: cash(incl fees) {venue_cash[v]:.4f}  trading {tp:.4f}  fees {fees:.4f}  => inventory value at end {tp - (venue_cash[v] + (-fees)) :.4f}  pos {venue_pos[v]}")
tot_cash = sum(p["cash"] for p in plan.values())
print("sum plan cash incl fees:", f"{tot_cash:.4f}", " equity excl funding 19.9906 ; plan P&L per gate 22.9018")
resid = [(pid, p) for pid, p in plan.items() if abs(sum(p["qty"].values())) > D("1e-9")]
print("plans with a nonzero net position:", len(resid))
for pid, p in sorted(resid, key=lambda x: x[1]["last_ts"]):
    net = sum(p["qty"].values())
    import datetime
    t = datetime.datetime.utcfromtimestamp(p["last_ts"] / 1e9).strftime("%H:%M:%S")
    print(f"  plan {pid[:8]} last {t} net {net} by venue { {v: str(q) for v, q in p['qty'].items() if q} } cash {p['cash']:.4f} roles {dict(p['roles'])} last_px { {v: str(x) for v, x in p['last_px'].items()} }")
