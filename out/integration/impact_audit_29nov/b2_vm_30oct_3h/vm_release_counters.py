"""One-off run wrapper (29 Nov, impact audit B-2 on the VM): runs `new_backtest.batch_backtest` with the given arguments, unchanged, then writes the venue adapters' in-memory release
counters (execution.DeterministicVenueAdapter.release_stats, observation only) to STATS_JSON. The run's own outputs are exactly what the command writes.
usage (from crypto_MFT_arb_platform, PYTHONPATH=src): vm_release_counters.py STATS_JSON session <batch_backtest session arguments>"""
import json, sys
from pathlib import Path

stats_path, argv = Path(sys.argv[1]), sys.argv[2:]
import new_backtest.session_replay as sr  # noqa: E402
from new_backtest.batch_backtest import main  # noqa: E402

captured = []
_init = sr.SessionReplay.__init__


def _capture(self, *a, **k):
    _init(self, *a, **k)
    captured.append(self)


sr.SessionReplay.__init__ = _capture
code = main(argv) or 0
(replay,) = captured
stats_path.write_text(json.dumps({"exit": code, "release_withheld_on_snapshot": {n: a.release_withheld_on_snapshot for n, a in replay.adapters.items()},
                                  "release_stats": {n: {k: str(v) for k, v in a.release_stats.items()} for n, a in replay.adapters.items()},
                                  "consumption_events": {n: a.consumption_events for n, a in replay.adapters.items()},
                                  "label": "observation only: marker_changes = snapshot/resync marker changes the walk saw; releases = changes that released at least one withheld take; "
                                           "walk_takes_on_released / qty_used_from_released = executed takes that used size a release brought back"}, indent=1))
raise SystemExit(code)
