"""S3 report (8-9 Dec): read-only, aggregates only. A run wrapper over the step8b summarizer's output (summarize.py, run with --baseline fixed_twap) and the runs' own routing rows.
Adds what the summarizer does not give and the pre-registration (S3_PREREGISTRATION.md) asks for:
  - per run, the PARENT_SLICE rows refused, by reason (the text before any " (" detail), the shares refused by margin and by the kill switch, and the share refused by an ahead-of-schedule / ahead-of-adaptive-path check;
  - the exercised verdict of each enforce arm: enforced rows >= 50% of the records, clamp rows <= 50% of the ok rows, ahead refusals <= 10% of the slices (dated note 07:45 UTC 8 Dec);
  - per arm and metric, the per-window differences against twap and the bootstrap, over all windows and without the in-sample window 29_w1, counting only exercised windows of enforce arms.
Usage: python s3_report.py <summary.json> <run root> <out.json>"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "step8b"))
_argv, sys.argv = sys.argv, ["summarize.py"]                 # summarize.py runs its CLI at import; give it nothing to do
try:
    import importlib.util
    spec = importlib.util.spec_from_file_location("s8b", Path(__file__).resolve().parents[1] / "step8b" / "summarize.py")
    src = spec.loader.get_source("s8b").split("\nout, dirs = sys.argv[1], sys.argv[2:]")[0]   # the helpers only (rows, bootstrap), not the CLI
    S = {}
    exec(compile(src, "summarize.py", "exec"), S)
finally:
    sys.argv = _argv

summ_p, root, out = sys.argv[1:4]
doc = json.load(open(summ_p))
BASE = doc["baseline"]
ENFORCE = ("adaptive", "fixed_kappa", "sweep")


def refusals(run_dir):
    ev = [r for r in S["rows"](Path(run_dir) / "routing_events.jsonl") if r.get("event_type") == "PARENT_SLICE"]
    by = {}
    for r in ev:
        why = r.get("refused_by")
        if why:
            k = str(why).split(" (")[0].split(": filled")[0].strip()          # "oms:insufficient margin: BYBIT", "oms:strategy kill switch active", "oms:PARENT_AHEAD_OF_..."
            by[k] = by.get(k, 0) + 1
    ahead = sum(n for k, n in by.items() if "AHEAD" in k)
    share = lambda word: (sum(n for k, n in by.items() if word in k) / len(ev)) if ev else None
    return {"slices": len(ev), "sent": sum(1 for r in ev if r.get("sent")), "refused_by": by, "ahead_refused": ahead, "ahead_share": ahead / len(ev) if ev else None,
            "margin_refused_share": share("insufficient margin"), "kill_switch_refused_share": share("kill switch")}


runs = {}
for name, r in doc["runs"].items():
    _, day, win, arm = name.split("_", 3)
    ref = refusals(Path(root) / name)
    a = r.get("adaptive") or {}
    enf = arm.removeprefix("fixed_").startswith(ENFORCE)
    v = None
    if enf:
        rec, ok = a.get("records") or 0, a.get("ok") or 0
        checks = {"enforced_share": (a.get("enforced") or 0) / rec if rec else 0.0, "clamp_share_of_ok": (a.get("ok_rows_at_the_clamp") or 0) / ok if ok else 1.0,
                  "ahead_share": ref["ahead_share"] or 0.0}
        v = {"exercised": checks["enforced_share"] >= 0.5 and checks["clamp_share_of_ok"] <= 0.5 and checks["ahead_share"] <= 0.10, **checks}
    runs[name] = {"window": f"{day}_{win}", "arm": arm, "refusals": ref, "exercised": v}

METRICS = ("arrival_cost_bps_fees_in", "arrival_impact_bps", "fee_bps", "completion", "p95_cost_bps", "unhedged_qty_time_weighted_base", "cost_per_unit_bps", "residual_time_p95_s", "maker_share")
get = {"arrival_cost_bps_fees_in": lambda r: (r["arrival"] or {}).get("cost_bps_fees_in"), "arrival_impact_bps": lambda r: (r["arrival"] or {}).get("impact_bps"),
       "fee_bps": lambda r: (r["arrival"] or {}).get("fee_bps")}
by = {}
for name, r in doc["runs"].items():
    by.setdefault(runs[name]["window"], {})[runs[name]["arm"]] = (r, runs[name])
arms = sorted({a for w in by.values() for a in w} - {BASE})
diff = {}
for arm in arms:
    for scope, wins in (("all_windows", sorted(by)), ("without_29_w1", [w for w in sorted(by) if w != "29_w1"])):
        for m in METRICS:
            g = get.get(m, lambda r, m=m: r.get(m))
            per, skipped = {}, {}
            for w in wins:
                if arm not in by[w] or BASE not in by[w]:
                    continue
                (ra, xa), (rb, _) = by[w][arm], by[w][BASE]
                if xa["exercised"] is not None and not xa["exercised"]["exercised"]:
                    skipped[w] = "NOT EXERCISED"
                    continue
                va, vb = g(ra), g(rb)
                if va is None or vb is None:
                    skipped[w] = "missing"
                    continue
                per[w] = va - vb
            diff[f"{arm}|{scope}|{m}"] = {"per_window": per, "skipped": skipped, "bootstrap": S["bootstrap"](list(per.values()))}
res = {"label": doc.get("label"), "baseline": BASE, "summary_file": summ_p, "runs": runs, "difference_vs_twap": diff,
       "signs": "arrival_cost / impact / fee: + = a cost; cost_per_unit_bps (mean pair net) and p95_cost_bps: + = a gain; completion, maker_share: + = more; unhedged, residual: + = worse"}
with open(out, "x") as f:
    json.dump(res, f, indent=1, default=str)
print(json.dumps({n: {"ahead": r["refusals"]["ahead_refused"], "slices": r["refusals"]["slices"], "exercised": (r["exercised"] or {}).get("exercised")} for n, r in sorted(runs.items())}, indent=0))
