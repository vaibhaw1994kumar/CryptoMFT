"""Parity diagnosis step 1 check (4 Dec): the replay of the stage E paper session's own recording with --dataset none, the settings the paper session actually ran
(live_paper_setup applies no dataset), then the same parity_report against the paper run. Read-only on the paper run; writes only OUT. A run wrapper.
Usage: diag_replay_dataset_none.py RUN_DIR DATE OUT"""
import json
import sys
from pathlib import Path

from new_backtest.batch_backtest import parity_report, session_main

run, date, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
session_dir = run / "live" / "a2"
session_main(["perp_perp_maker_taker_v1_19", str(out / "replay"), "--recording", str(session_dir), "--date", date, "--dataset", "none",
              "--label", "parity diagnosis: the replay of the stage E paper recording with the paper's own settings (no dataset)"])
report = parity_report(session_dir / "paper", out / "replay")
report.update({"profile": "perp_perp_maker_taker_v1_19", "date": date, "paper_session": str(session_dir), "replay_dataset": "none"})
(out / "parity_report_dataset_none.json").write_text(json.dumps(report, indent=1, default=str))
print(json.dumps({"verdict": report["verdict"], "files": {k: {x: v.get(x) for x in ("paper_rows", "replay_rows", "equal_on_compared_fields")} for k, v in report["files"].items()}}, indent=1))
