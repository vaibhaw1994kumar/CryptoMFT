"""Step 4 2b study on the Tokyo VM (owner 2 Dec): the same wrapper as out/integration/day1/run_day.py (a run wrapper, no logic), with the VM's copy of the 2026-10-29 recording (all 7,261 files sha256-equal
to the Mac's) and the committed code copied to ~/cmft_step4_20261202_1522 (core dade37b, outer 071973b). READ ONLY on data/."""
import sys

SESSION = "/home/ec2-user/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42"
src = "/home/ec2-user/cmft_step4_20261202_1522/crypto_MFT_arb_platform/src"
argv = list(sys.argv[1:])
sys.path.insert(0, src)
from new_backtest.batch_backtest import main  # noqa: E402

LABELS = ["EXPLORATORY", "MECHANICS ONLY", "recorder quality REJECTED; host clock UNKNOWN", "funding not included (no derivatives files locally); mark = mid", "S1 table out-of-period (SOL, fitted March 2024)",
          "no own orders on the venues: simulated fills show mechanics only", "run on the Tokyo VM (VM venv; package versions differ from the Mac: compare only VM runs with each other)"]
raise SystemExit(main(["session", *argv, "--recording", SESSION, "--date", "2026-10-29", "--dataset", "mar2024", *[x for lab in LABELS for x in ("--label", lab)]]))
