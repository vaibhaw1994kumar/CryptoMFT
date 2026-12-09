"""2.4 fix 1 results reader (no logic of the replay): per arm, the parent's total (the BYBIT venue position: the parent is the only buyer in these arms), the restart outcome checks,
the PARENT_RESUMED row, and never_off against step24_restart/never (identity of the switch-off path). Usage: python3.12 check.py (from this folder)."""
import json, sys
from pathlib import Path
here = Path(__file__).resolve().parent
if len(sys.argv) > 2:
    here = here / sys.argv[2]                               # all_on: the arms with restart fixes 2 and 3 on too (25 min)
out = {}
for arm in ("never_off", "never_on", "after_send_3", "fill_before_hedge_3", "fill_before_hedge_20", "before_send_3"):
    d = here / arm
    if not (d / "session_restart.json").exists():
        out[arm] = "not finished"
        continue
    r = json.loads((d / "session_restart.json").read_text())
    o = r.get("outcome") or {}
    m = json.loads((d / "session_manifest.json").read_text())
    counts = {k: v for k, v in (m.get("ledger_event_counts") or {}).items() if k.startswith("PARENT_") and k != "PARENT_SLICE"}
    parents = [{k: p.get(k) for k in ("parent_id", "state", "target", "filled", "remaining")} for p in ((m.get("execution_layer") or {}).get("layer") or {}).get("parents") or ()]
    out[arm] = {"killed": r.get("kill_ts_ns") is not None, "venue_positions": o.get("venue_positions"), "ledger_positions": o.get("ledger_positions_after_restart"),
                "duplicate_ids": o.get("duplicate_order_ids_sent"), "booked_differs": o.get("orders_whose_booked_fill_differs_from_the_venue"),
                "new_risk_held_events": o.get("new_risk_held_events"), "parent_events": counts, "layer_parents_last_process": parents}
sys.path.insert(0, str(Path(sys.argv[1]) if len(sys.argv) > 1 else here))
try:
    from new_backtest.session_replay import compare_sessions
    if len(sys.argv) <= 2:
        out["never_off_vs_step24_never"] = {k: v for k, v in compare_sessions(str(here.parent / "step24_restart" / "never"), str(here / "never_off")).items() if k in ("equal", "files_compared", "different")}
    out["never_on_vs_never_off"] = {k: v for k, v in compare_sessions(str(here / "never_off"), str(here / "never_on")).items() if k in ("equal", "files_compared", "different")}
except Exception as exc:                                     # noqa: BLE001
    out["compare"] = f"{type(exc).__name__}: {exc}"
(here / "summary.json").write_text(json.dumps(out, indent=1, default=str))
print(json.dumps(out, indent=1, default=str)[:6000])
