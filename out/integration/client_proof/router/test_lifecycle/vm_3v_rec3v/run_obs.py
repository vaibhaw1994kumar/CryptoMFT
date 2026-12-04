"""Run wrapper (client proof 5a iii, VM, short-lived): runs `batch_backtest session` unchanged and, OBSERVATION ONLY, appends the ledger rows of the routing event types to
routing_events.jsonl in the output folder (the replay writes only their counts). It adds a ledger listener (Ledger.extra_event_listeners, which only reads the row); no decision is changed.
Usage: python -B run_obs.py <src_dir> <out_dir> <profile> <batch_backtest session args after the out dir...>"""
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import crypto_stat_arb.session as S
from new_backtest import batch_backtest as bb
OUT = Path(sys.argv[2]); OUT.mkdir(parents=True, exist_ok=True)
SINK = open(OUT / "routing_events.jsonl", "a")
KEEP = ("DYNAMIC_ROUTE_DECISION", "HEDGE_SPLIT", "ROUTE_NOT_MAPPED")      # prefixes: HEDGE_SPLIT_* and ROUTE_NOT_MAPPED_WAIVED included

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
