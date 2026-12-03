"""Owner 3 Dec ("go ahead with your recommendations", relayed by the coordinator): finish stage E's parity by hand. A run wrapper: the last two steps of `batch_backtest parity`
(session_main on the paper session's own recording, then parity_report), with the one argument parity's replay call lacks: --dataset mar2024, the dataset parity applies to the
paper config (`_apply_profile(profile, dataset="mar2024", ...)`). Usage: finish_parity.py RUN_DIR DATE"""
import json
import sys
from pathlib import Path

from new_backtest.batch_backtest import parity_report, session_main

out, date = Path(sys.argv[1]), sys.argv[2]
name = "perp_perp_maker_taker_v1_19"
session_dir = out / "live" / "a2"
session_main([name, str(out / "replay"), "--recording", str(session_dir), "--date", date, "--dataset", "mar2024",
              "--label", "A2 parity: the replay of the paper session's own recording (finished by hand: parity's replay call lacked --dataset)"])
report = parity_report(session_dir / "paper", out / "replay")
report.update({"profile": name, "overrides": [], "case_label": None, "date": date, "paper_session": str(session_dir),
               "finished_by_hand": "batch_backtest parity's replay step failed (no --dataset); replay run with --dataset mar2024 by finish_parity.py"})
(out / "parity_report.json").write_text(json.dumps(report, indent=1, default=str))
print(json.dumps({"verdict": report["verdict"], "equal": report["equal"], "equal_by_part": report.get("equal_by_part"),
                  "files": {k: {x: v.get(x) for x in ("paper_rows", "replay_rows", "equal_on_compared_fields")} for k, v in report["files"].items()}}, indent=1))
