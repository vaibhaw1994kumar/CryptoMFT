"""Sprint 3 (design session, 4 Dec): print one row per walk-forward run from its walk_forward.json, fold1/fold.json and fold1/session_manifest.json.
Read only. Usage: python3.12 -I wf_extract.py NAME=RUN_DIR [NAME=RUN_DIR ...]"""
import json, sys
from pathlib import Path


def find(d, pred, path=""):
    """Every (path, value) under d whose key matches pred."""
    if isinstance(d, dict):
        for k, v in d.items():
            p = f"{path}.{k}" if path else str(k)
            if pred(str(k)):
                yield p, v
            yield from find(v, pred, p)
    elif isinstance(d, list):
        for i, v in enumerate(d):
            yield from find(v, pred, f"{path}[{i}]")


for spec in sys.argv[1:]:
    name, _, run = spec.partition("=")
    run = Path(run)
    wf = json.loads((run / "walk_forward.json").read_text())
    fold = json.loads((run / "fold1" / "fold.json").read_text())
    man_p = run / "fold1" / "session_manifest.json"
    man = json.loads(man_p.read_text()) if man_p.exists() else {}
    m = man.get("manifest", man)
    day = fold.get("day_result") or {}
    print(f"=== {name}  rc {fold.get('rc')}  folds {wf.get('folds')}")
    print(f"TRAIN {[r.get('date') for r in fold.get('train', [])]}  TEST {fold.get('test', {}).get('date')}  fit events {fold.get('fit', {}).get('events')}  table {fold.get('fit', {}).get('sha256')}")
    print(f"fills {day.get('fills')}  gross_usdt {day.get('gross_usdt')}  net_usdt {day.get('net_usdt')}")
    for h, v in sorted((day.get("markout_bps") or {}).items()):
        print(f"   markout {h}: {v}")
    print("pooled:", json.dumps({k: (v.get("days"), v.get("sum"), v.get("se_reason")) for k, v in (wf.get("pooled") or {}).items() if k in ("fills", "gross_usdt", "net_usdt")}))
    for p, v in find(m, lambda k: any(s in k.lower() for s in ("hedge_fault", "fault_count", "injected", "reject", "disconnect", "fast_move", "ack_unknown", "latency_scale"))):
        s = json.dumps(v, default=str)
        print(f"   {p}: {s[:600]}{' ...' if len(s) > 600 else ''}")
    for k in ("labels", "label", "case", "equity_at_book_mids"):
        if k in m:
            print(f"   {k}: {json.dumps(m[k], default=str)[:400]}")
    print()
