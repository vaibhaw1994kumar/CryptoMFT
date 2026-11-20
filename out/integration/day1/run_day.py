"""Day-1 end-to-end replay, step B3 (a run wrapper, no logic): the session runtime on the recorder's capture of SOLUSDT perps, both venues, 2026-10-29 (READ ONLY on data/).
Profile v1_6 or v1_7, pair economics, the statistics and metadata block, the maker lifetime timer, lot rounding and the decomposed markouts on; 1 SOL clip with 5 SOL gross per venue (owner 11 Nov);
margin marks from the recorded derivatives stream when the part has derivatives.jsonl, else the labelled MARK_FROM_MID fallback (a replay of 11 Nov before this change tripped the kill switch from a stale Binance book). EXPLORATORY: recorder quality REJECTED, host clock UNKNOWN, funding not included
(no derivatives files locally), mark = mid, S1 table out-of-period (fitted March 2024), no own orders on the venues so the fills are simulated and show mechanics only.
usage: run_day.py PROFILE OUT_DIR [MINUTES] [--size SOL] [--gross SOL] [--cap] [--src DIR] [--processing-strategy-ms X] [--processing-risk-ms Y] [--regime-boundaries FILE]      (MINUTES limits the run to the first minutes of the capture, for a trial; --size is the clip and net ceiling (default 1), --gross the per-venue
limit (default 5 SOL; for a size sweep use at least 5 x size); --cap switches the E3 participation cap on (maker.participation_cap, default off). Owner 12 Nov: the sweep sizes are run settings, not a copy of this file)
Owner 21 Nov (single-candidate PART 2 item 4): the replay itself, --set and its required --case label are `python -m new_backtest.batch_backtest session` (src/); this wrapper only names the
29 Oct recording, its date and its data labels, and passes every other option through unchanged."""
import sys

SESSION = "/Users/vaibhav/Documents/Newproject/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42"
argv = list(sys.argv[1:])
src = "/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/src"      # the working tree, unless --src names a frozen snapshot's src (out/queue_v2/snap_*/src)
if "--src" in argv:
    i = argv.index("--src"); src = argv[i + 1]; del argv[i:i + 2]
sys.path.insert(0, src)
from new_backtest.batch_backtest import main  # noqa: E402  (after --src is on the path)

LABELS = ["EXPLORATORY", "recorder quality REJECTED; host clock UNKNOWN", "funding not included (no derivatives files locally); mark = mid", "S1 table out-of-period (SOL, fitted March 2024)",
          "no own orders on the venues: simulated fills show mechanics only"]
raise SystemExit(main(["session", *argv, "--recording", SESSION, "--date", "2026-10-29", "--dataset", "mar2024", *[x for lab in LABELS for x in ("--label", lab)]]))
