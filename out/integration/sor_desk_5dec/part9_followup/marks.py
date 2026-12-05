"""Read-only: per arm, plan cash, the venues' end positions, the implied end mark per venue (inventory value / position) and the cross-venue basis term."""
import collections, gzip, json, sys
from decimal import Decimal as D
for run in sys.argv[1:]:
    fills = [json.loads(l) for l in gzip.open(f"{run}/session_fills.jsonl.gz", "rt")]
    cash = collections.defaultdict(D); pos = collections.defaultdict(D)
    for f in fills:
        s = 1 if f["side"] == "BUY" else -1
        q, px, fee = D(f["fill_quantity"]), D(f["fill_price"]), D(f["fee_delta"])
        cash[f["venue"]] += -s * q * px - fee; pos[f["venue"]] += s * q
    rec = json.load(open(f"{run}/economic_reconciliation.json"))
    gate = json.load(open(f"{run}/economics_gate.json"))
    inv = {}; marks = {}
    for v in pos:
        tp = D(rec["venues"][v]["trading_pnl"]); fees = D(rec["venues"][v]["fees_at_fill_time"])
        inv[v] = tp + fees - cash[v] if False else tp - (cash[v] - fees)        # trading_pnl = cash (excl fees) + inventory value
        marks[v] = inv[v] / pos[v] if pos[v] else None
    net = sum(pos.values()); tot_cash = sum(cash.values()); tot_inv = sum(inv.values())
    avg = sum(m for m in marks.values() if m) / len([m for m in marks.values() if m])
    basis = tot_inv - net * avg
    pf = [x for x in gate["failures"] if x.startswith("plan_net")]
    print(f"{run.split('/')[-1]:>16}: plan cash {tot_cash:9.3f}  net pos {net:.6f}  inv {tot_inv:8.3f}  open-inventory basis term {basis:7.3f}  marks { {v: f'{m:.4f}' for v, m in marks.items() if m} }  pos { {v: f'{p:.2f}' for v, p in pos.items()} }  plan-check {'FAIL ' + pf[0][40:140] if pf else 'pass'}")
