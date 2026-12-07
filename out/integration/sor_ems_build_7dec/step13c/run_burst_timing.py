"""Run wrapper (build instructions of 7 Dec, Step 13c; the pattern of sor_desk_5dec/tokyo_part9/run_obs_ems.py): runs `batch_backtest session` unchanged and, OBSERVATION ONLY, keeps
this host's wall-clock stage times that the replay's latency_report drops on purpose (they are not reproducible): the core session's own StageTimer (feed_to_strategy_ns,
strategy_eval_ns, route_decision_ns), unbounded for this run, plus the recorded events per second of the replayed data (the burst it carries). Writes stage_timing.json:
per stage count, p50, p99, p99.9, max; the wall time of the run; events handed to the session; the busiest recorded second; and the multiple = events processed per wall
second / the busiest recorded second (how many times the worst recorded burst this host keeps up with, replaying back to back). HOST TIMING: valid only on an otherwise idle host.
Usage: python -B run_burst_timing.py <src_dir> <out_dir> <profile> <batch_backtest session args after the out dir...>"""
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import crypto_stat_arb.session as S  # noqa: E402
from new_backtest import batch_backtest as bb  # noqa: E402

OUT = Path(sys.argv[2])
SESSIONS, PER_SECOND = [], Counter()
orig_init, orig_on_event = S.TradingSession.__init__, S.TradingSession.on_event


def init(self, *a, **k):
    orig_init(self, *a, **k)
    self.stage_timer = S.StageTimer(max_samples=10**9)            # every sample of this run (the session keeps the last 200,000)
    SESSIONS.append(self)


def on_event(self, event, *a, **k):
    ts = getattr(event, "exchange_ts_ns", None) or getattr(event, "ts_ns", None) or getattr(event, "receive_ts_ns", None)
    if ts:
        PER_SECOND[int(ts) // 1_000_000_000] += 1
    return orig_on_event(self, event, *a, **k)


S.TradingSession.__init__, S.TradingSession.on_event = init, on_event
t0, c0 = time.perf_counter(), os.times()
rc = bb.main(["session", sys.argv[3], str(OUT), *sys.argv[4:]])
wall, c1 = time.perf_counter() - t0, os.times()


def q(v, p):
    return v[min(len(v) - 1, int(len(v) * p))]


stages = {}
for sess in SESSIONS:
    for stage, vals in sess.stage_timer._samples.items():
        v = sorted(vals)
        stages[stage] = {"count": len(v), "p50_ns": q(v, 0.5), "p99_ns": q(v, 0.99), "p999_ns": q(v, 0.999), "max_ns": v[-1], "mean_ns": sum(v) // len(v)}
events = sum(PER_SECOND.values())
peak_s, peak_n = max(PER_SECOND.items(), key=lambda kv: kv[1]) if PER_SECOND else (None, 0)
doc = {"label": "HOST WALL-CLOCK timing of one replay (Step 13c); valid only on an otherwise idle host; aggregates only", "rc": rc, "argv": sys.argv[3:],
       "host": {"node": os.uname().nodename.split(".")[0][:3] + "...", "cpus": os.cpu_count(), "load_at_end": os.getloadavg()},
       "wall_s": round(wall, 3), "cpu_s": round((c1.user - c0.user) + (c1.system - c0.system), 3), "events_to_session": events,
       "events_per_wall_s": round(events / wall, 1) if wall else None, "busiest_recorded_second": {"utc_s": peak_s, "events": peak_n},
       "multiple_of_busiest_second": round(events / wall / peak_n, 2) if wall and peak_n else None,
       "recorded_seconds_with_events": len(PER_SECOND), "stages": stages}
(OUT / "stage_timing.json").write_text(json.dumps(doc, indent=1, default=str))
print(json.dumps({k: doc[k] for k in ("wall_s", "events_to_session", "events_per_wall_s", "busiest_recorded_second", "multiple_of_busiest_second")}, default=str))
sys.exit(rc)
