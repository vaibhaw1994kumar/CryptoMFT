"""One-off run wrapper (29 Nov, impact audit B-2 mechanics): runs out/integration/day1/run_day.py unchanged, then writes the venue adapters' in-memory release counters
(execution.DeterministicVenueAdapter.release_stats, observation only) to STATS_JSON. The run's own outputs are exactly what run_day.py writes.
usage: run_with_release_counters.py STATS_JSON <run_day.py arguments, --src DIR included>"""
import json, runpy, sys
from pathlib import Path

stats_path, argv = Path(sys.argv[1]), sys.argv[2:]
src = argv[argv.index("--src") + 1] if "--src" in argv else "/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/src"
sys.path.insert(0, src)
import new_backtest.session_replay as sr  # noqa: E402

captured = []
_init = sr.SessionReplay.__init__


def _capture(self, *a, **k):
    _init(self, *a, **k)
    captured.append(self)


sr.SessionReplay.__init__ = _capture
sys.argv = ["run_day.py", *argv]
code = 0
try:
    runpy.run_path(str(Path(__file__).resolve().parents[2] / "day1" / "run_day.py"), run_name="__main__")
except SystemExit as e:
    code = e.code or 0
(replay,) = captured
out = {"src": src, "exit": code, "release_withheld_on_snapshot": {n: a.release_withheld_on_snapshot for n, a in replay.adapters.items()},
       "release_stats": {n: {k: str(v) for k, v in a.release_stats.items()} for n, a in replay.adapters.items()},
       "consumption_events": {n: a.consumption_events for n, a in replay.adapters.items()},
       "label": "observation only: marker_changes = snapshot/resync marker changes seen by the walk; releases = changes that released at least one withheld take; walk_takes_on_released / "
                "qty_used_from_released = executed takes that used size a release had brought back"}
stats_path.write_text(json.dumps(out, indent=1))
raise SystemExit(code)
