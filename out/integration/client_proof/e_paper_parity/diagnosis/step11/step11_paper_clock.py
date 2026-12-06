"""Parity close-out option (b) (owner 4 Dec, "go ahead with option (b)"), run wrapper, no reusable logic: the replay of a PAPER recording with paper's settings and the new switch
session_paper_processing_clock ON (the session decides at paper's recorded processed times), then the parity report, then paper against this replay matched by TIME (signals within
1 / 5 / 30 s on the same venues; fills within 1 s on venue, side, quantity and price), beside the step 9 clock-ON replay of the same recording when given.
Read-only on the paper run; writes only OUT.
Usage (from the frozen code's crypto_MFT_arb_platform, PYTHONPATH=src): step11_paper_clock.py RUN_DIR DATE OUT [CLOCK_ON_DIR] [--profile NAME] [--rpi-from-profile]
6 Dec (fill-parity order): --profile (default perp_perp_maker_taker_v1_19, as before); --rpi-from-profile drops the rpi_flag_any_case=false override, which matched paper recordings made before
the RPI fix (outer 7dbbf5f); a paper run made after it applies the profile's value. Without the two options the run is exactly as before."""
import json
import sys
from bisect import bisect_left
from pathlib import Path

from new_backtest.batch_backtest import parity_report, session_main

argv = list(sys.argv[1:])
profile_name = "perp_perp_maker_taker_v1_19"
if "--profile" in argv:
    i = argv.index("--profile"); profile_name = argv[i + 1]; del argv[i:i + 2]
rpi_from_profile = "--rpi-from-profile" in argv
if rpi_from_profile:
    argv.remove("--rpi-from-profile")
run, date, out = Path(argv[0]), argv[1], Path(argv[2])
clock_on = Path(argv[3]) if len(argv) > 3 else None
session_dir = run / "live" / "a2"
paper = session_dir / "paper"
SETS = ["recorded_truth_books=false", "session_cancel_time_basis=false", "session_equal_time_policy=false", "rpi_flag_any_case=false",
        "markout_resolve=touch_change", "markout_mid_max_age_s=null", "session_monotonic_clock=false", "session_paper_processing_clock=true"]   # monotonic false: v1_20 sets it from 7 Dec, and the session refuses two clocks
if rpi_from_profile:
    SETS.remove("rpi_flag_any_case=false")
session_main([profile_name, str(out / "paper_clock"), "--recording", str(session_dir), "--date", date, "--dataset", "none",
              *[x for s in SETS for x in ("--set", s)], "--case", "parity close-out option (b): paper-time settings, session_paper_processing_clock true",
              "--label", "parity close-out option (b): the replay of a paper recording on paper's recorded processing times"])
report = parity_report(paper, out / "paper_clock")
report.update({"profile": profile_name, "date": date, "paper_session": str(session_dir), "replay_dataset": "none", "overrides": SETS})
(out / "parity_report_paper_clock.json").write_text(json.dumps(report, indent=1, default=str))


def rows(p):
    return [json.loads(x) for x in open(p) if x.strip()] if p.exists() else []


def near(ts, t, w):
    i = bisect_left(ts, t - w)
    return i < len(ts) and ts[i] <= t + w


def key(r):
    return (str(r.get("buy_venue")).lower(), str(r.get("sell_venue")).lower())


def match(a, b, w):
    by = {}
    for r in b:
        by.setdefault(key(r), []).append(float(r["ts"]))
    for v in by.values():
        v.sort()
    return sum(1 for r in a if near(by.get(key(r), []), float(r["ts"]), w))


def fkey(r):
    return (str(r.get("venue")).upper(), str(r.get("side")).lower(), str(r.get("fill_quantity")), str(r.get("fill_price")))


def fts(r):
    v = float(r.get("ts_ns") or r.get("ts"))
    return v / 1e9 if v > 1e12 else v


ps, pf = rows(paper / "session_signals.jsonl"), rows(paper / "session_fills.jsonl")
pm = json.loads((paper / "session_manifest.json").read_text())
t0 = min(float(r["ts"]) for r in ps) if ps else 0.0
res = {"label": "EXPLORATORY parity close-out option (b): paper against its replay on paper's processing times; no P&L",
       "paper": {"signals": len(ps), "fills": len(pf), "evaluations": (pm.get("strategy_counters") or {}).get("evaluations"),
                 "fills_list": [(round(fts(r) - t0, 3), *fkey(r)) for r in pf]}, "replays": {}}
for name, d in (("paper_clock", out / "paper_clock"), ("clock_on_step9", clock_on)):
    if d is None or not (d / "session_manifest.json").exists():
        continue
    rs, rf = rows(d / "session_signals.jsonl"), rows(d / "session_fills.jsonl")
    m = json.loads((d / "session_manifest.json").read_text())
    notes = m.get("manifest", {}).get("config_notes") or {}
    rk = [(fkey(r), fts(r)) for r in rf]
    res["replays"][name] = {
        "signals": len(rs), "fills": len(rf), "evaluations": (m.get("strategy_counters") or {}).get("evaluations"),
        "clock_notes": {k: v for k, v in notes.items() if "clock" in k},
        "paper_signals_with_a_replay_signal": {f"{w}s": match(ps, rs, w) for w in (1, 5, 30)},
        "replay_signals_with_a_paper_signal": {f"{w}s": match(rs, ps, w) for w in (1, 5, 30)},
        "paper_first_signal_matched_1s": bool(ps) and match(ps[:1], rs, 1.0) == 1,
        "paper_fills_matched_1s_venue_side_qty_price": sum(1 for r in pf if any(fkey(r) == k and abs(fts(r) - t) <= 1.0 for k, t in rk)),
        "fills_list": [(round(fts(r) - t0, 3), *fkey(r)) for r in rf],
        "orders": len(rows(d / "session_orders.jsonl")), "paper_orders": len(rows(paper / "session_orders.jsonl")),
    }
(out / "step11_match.json").write_text(json.dumps(res, indent=1, default=str))
print(json.dumps(res, indent=1, default=str))
