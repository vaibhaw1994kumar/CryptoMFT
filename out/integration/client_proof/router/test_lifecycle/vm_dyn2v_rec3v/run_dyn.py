"""Run wrapper (client proof 5a iii, VM, short-lived): runs `batch_backtest session` unchanged and, OBSERVATION ONLY, appends every DYNAMIC_ROUTE_DECISION ledger row to
dynamic_route_decisions.jsonl in the output folder (the replay writes only their count). No decision is changed: the wrapped method's return value is passed through.
Usage: python -B run_dyn.py <src_dir> <out_dir> <batch_backtest session args after the out dir...>"""
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import crypto_stat_arb.session as S
from new_backtest import batch_backtest as bb
OUT = Path(sys.argv[2]); OUT.mkdir(parents=True, exist_ok=True)
SINK = open(OUT / "dynamic_route_decisions.jsonl", "a")
orig = S.TradingSession._dynamic_route
def observed(self, strategy, opportunity, now):
    n = len(self.ledger.events)
    got = orig(self, strategy, opportunity, now)
    for e in self.ledger.events[n:]:
        if e.get("event_type") == "DYNAMIC_ROUTE_DECISION":
            SINK.write(json.dumps(e, default=str) + "\n")
    SINK.flush()
    return got
S.TradingSession._dynamic_route = observed
rc = bb.main(["session", sys.argv[3], str(OUT), *sys.argv[4:]])
SINK.close()
sys.exit(rc)
