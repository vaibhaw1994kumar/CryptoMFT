"""Parity diagnosis step 9 (4 Dec), run wrapper, no reusable logic: two replays of the SAME stage E paper recording on the SAME frozen code (outer with the fix, core), then the
parity report of each against the paper run. Read-only on the paper run; writes only OUT.
  clock_off: session_monotonic_clock OFF (the control: the replay's clock as before)
  clock_on:  session_monotonic_clock ON (the fix)
Both run paper's settings: --dataset none (paper's live_paper_setup applies no dataset entry), and the switches the 4 Dec sprint 2b re-pin turned on after the paper run (outer 41f2783)
set back to their values at that code (recorded_truth_books, session_cancel_time_basis, session_equal_time_policy, rpi_flag_any_case false; markout_resolve touch_change;
markout_mid_max_age_s none). The first three are replay-only and never applied in paper.
Usage (from the frozen code's crypto_MFT_arb_platform, PYTHONPATH=src): step9_replays.py RUN_DIR DATE OUT NAME"""
import json
import sys
from pathlib import Path

from new_backtest.batch_backtest import parity_report, session_main

run, date, out, name = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), sys.argv[4]
session_dir = run / "live" / "a2"
PAPER_TIME = ["recorded_truth_books=false", "session_cancel_time_basis=false", "session_equal_time_policy=false", "rpi_flag_any_case=false",
              "markout_resolve=touch_change", "markout_mid_max_age_s=null"]
on = {"clock_off": "false", "clock_on": "true"}[name]
sets = [*PAPER_TIME, f"session_monotonic_clock={on}"]
session_main(["perp_perp_maker_taker_v1_19", str(out / name), "--recording", str(session_dir), "--date", date, "--dataset", "none",
              *[x for s in sets for x in ("--set", s)], "--case", f"parity diagnosis step 9: paper-time settings, session_monotonic_clock {on}",
              "--label", "parity diagnosis step 9: the replay of the stage E paper recording"])
report = parity_report(session_dir / "paper", out / name)
report.update({"profile": "perp_perp_maker_taker_v1_19", "date": date, "paper_session": str(session_dir), "replay_dataset": "none", "overrides": sets})
(out / f"parity_report_{name}.json").write_text(json.dumps(report, indent=1, default=str))
print(json.dumps({"verdict": report["verdict"], "files": {k: {x: v.get(x) for x in ("paper_rows", "replay_rows", "equal_on_compared_fields")} for k, v in report["files"].items()}}, indent=1))
