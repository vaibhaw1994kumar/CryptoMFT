"""Run wrapper (EMS 4 Dec steps 10-11, VM, short-lived; the pattern of client proof 5a iii's run_obs.py): runs `batch_backtest session` unchanged and, OBSERVATION ONLY, appends the
ledger rows of the routing event types and every PLAN_CLOSED row (the parent residual of a split) to routing_events.jsonl in the output folder. A ledger listener only reads the row.
Usage: python -B run_obs_ems.py <src_dir> <out_dir> <profile> <batch_backtest session args after the out dir...>"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import crypto_stat_arb.session as S  # noqa: E402
from new_backtest import batch_backtest as bb  # noqa: E402

OUT = Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
SINK = open(OUT / "routing_events.jsonl", "a")
KEEP = ("PARENT_", "PLAN_CLOSED", "LATE_REPORT", "CHILD_REPORT", "OPPORTUNITY", "ROUTE_ELIGIBILITY", "PLAN_STATE_TRANSITION", "DYNAMIC_ROUTE", "RISK_GATE")   # owner 5 Dec "Fix only, no rerun": + the route decisions and the risk gate refusals
KEEP += tuple(x for x in os.environ.get("OBS_KEEP_EXTRA", "").split(",") if x)    # 8 Dec (audit gaps, batches 3 and 5): more row types for a gate smoke (e.g. SESSION_STATE,ORDER_VERDICT); absent = unchanged


def listen(e):
    if str(e.get("event_type", "")).startswith(KEEP):
        SINK.write(json.dumps(e, default=str) + "\n")


orig = S.TradingSession.__init__


def init(self, *a, **k):
    orig(self, *a, **k)
    self.ledger.extra_event_listeners.append(listen)


S.TradingSession.__init__ = init
rc = bb.main(["session", sys.argv[3], str(OUT), *sys.argv[4:]])
SINK.close()
sys.exit(rc)
