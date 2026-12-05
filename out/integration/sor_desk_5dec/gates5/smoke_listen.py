"""Short-lived: run_day.py's replay with a ledger listener printing PARENT_* rows (observation only)."""
import json, runpy, sys
T = "/private/tmp/claude-501/s/706343286242/scratchpad/sor_tree5/crypto_MFT_arb_platform/src"
sys.path.insert(0, T)
import crypto_stat_arb.session as S
orig = S.TradingSession.__init__
def init(self, *a, **k):
    orig(self, *a, **k)
    self.ledger.extra_event_listeners.append(lambda e: str(e.get("event_type", "")).startswith("PARENT_") and print("EV", json.dumps({k: v for k, v in e.items() if k not in ("ledger_event_id",)}, default=str)[:900], flush=True))
S.TradingSession.__init__ = init
sys.argv = ["run_day.py", *sys.argv[1:]]
runpy.run_path("out/integration/day1/run_day.py", run_name="__main__")
