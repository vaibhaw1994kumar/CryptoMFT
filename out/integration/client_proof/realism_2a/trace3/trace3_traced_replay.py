"""Trace 3 part 2 (owner 6 Dec, "Yes, run it"), run wrapper, no reusable logic: step 11's fresh-hour replay (step11_paper_clock.py's exact session_main call: v1_19, dataset none, paper's
overrides, session_paper_processing_clock true) with step 10's patch points extended to EVERY book event. Monkeypatches in this wrapper only; no source change; read-only on the paper run.
Per book event it writes one row: event_id, venue, receive_ts_ns, the session's now_ns, and the FIRST check in session.on_event's order that stopped it (or "evaluated" = the inner
ArbStrategy.evaluate counter moved). Reasons come from the counters each check increments (time-integrity assessment, gate value, flattening flag, breaker / margin / dust / feed-health /
own-lag / limits counters, the wrapper's eligibility / entry-gate counters, the inner evaluations counter); "no_floats" = reached ArbSessionStrategy.evaluate and none of those moved.
Usage (from the frozen code's crypto_MFT_arb_platform, PYTHONPATH=src, PYTHONDONTWRITEBYTECODE=1): trace3_traced_replay.py RUN_DIR DATE OUT"""
import gzip
import json
import sys
from collections import Counter
from pathlib import Path

from crypto_stat_arb import book_gate as bg
from crypto_stat_arb import session as ss
from crypto_stat_arb import time_integrity as ti
from crypto_stat_arb.models import EventType

run, date, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
out.mkdir(parents=True, exist_ok=True)
rows = gzip.open(out / "replay_per_event.tsv.gz", "wt")
rows.write("event_id\tvenue\treceive_ts_ns\tnow_ns\treason\n")
reasons, ctx = Counter(), []
inner_in_events = [0]
BOOK = (EventType.BOOK_SNAPSHOT, EventType.BOOK_DELTA)


def _arb(session):
    return [s for s in session.strategies if hasattr(s, "eligibility_blocked")]


def _snap(self):
    fh = getattr(self, "feed_health_counters", {}) or {}
    dust = (getattr(self.oms, "dust_bound_stats", None) or {}).get("signals_blocked", 0)
    arb = _arb(self)
    return (self.signals_blocked_by_breaker, self.signals_blocked_by_margin_price, dust, fh.get("signals_blocked_by_own_lag", 0), fh.get("signals_blocked_by_feed_health", 0),
            self.signals_blocked_by_limits, sum(s.eligibility_blocked for s in arb), sum(s.entry_gate_blocked for s in arb), sum(s.strategy.evaluations for s in arb))


NAMES = ("breaker", "margin_price", "dust", "own_lag", "feed_health", "limits", "eligibility", "entry_gate", "evaluated")
o_on_event, o_allow, o_obs = ss.TradingSession.on_event, bg.BookIntegrityGate.allow, ti.TimeIntegrityMonitor.observe


def on_event(self, event, *a, **k):
    if event.event_type not in BOOK:
        return o_on_event(self, event, *a, **k)
    c = {"allow": None, "ti": False}
    ctx.append(c)
    before, flattening = _snap(self), self.flattening
    try:
        return o_on_event(self, event, *a, **k)
    finally:
        ctx.pop()
        after = _snap(self)
        moved = [n for n, x, y in zip(NAMES, before, after) if y != x]
        inner_in_events[0] += after[-1] - before[-1]
        given = k.get("gate_allowed")
        gate = given if given is not None else c["allow"]
        if c["ti"]:
            reason = "time_integrity"
        elif gate is False:
            reason = "gate"
        elif flattening:
            reason = "flattening"
        elif moved:
            reason = moved[0] if len(moved) == 1 else "+".join(moved)
        else:
            reason = "no_floats"
        reasons[reason] += 1
        rows.write(f"{event.event_id}\t{event.venue}\t{event.receive_ts_ns}\t{self._last_trace_now}\t{reason}\n")


def allow(self, *a, **k):
    r = o_allow(self, *a, **k)
    if ctx:
        ctx[-1]["allow"] = r
    return r


def observe(self, *a, **k):
    r = o_obs(self, *a, **k)
    if ctx:
        ctx[-1]["ti"] = bool(r.blocking)
    return r


o_now = ss.TradingSession._now


def _now(self, event, now_ns):
    n = o_now(self, event, now_ns)
    self._last_trace_now = n
    return n


ss.TradingSession.on_event, bg.BookIntegrityGate.allow, ti.TimeIntegrityMonitor.observe, ss.TradingSession._now = on_event, allow, observe, _now

from new_backtest.batch_backtest import session_main  # noqa: E402  (after the patches)

SETS = ["recorded_truth_books=false", "session_cancel_time_basis=false", "session_equal_time_policy=false", "rpi_flag_any_case=false",
        "markout_resolve=touch_change", "markout_mid_max_age_s=null", "session_paper_processing_clock=true"]
session_main(["perp_perp_maker_taker_v1_19", str(out / "replay_traced"), "--recording", str(run / "live" / "a2"), "--date", date, "--dataset", "none",
              *[x for s in SETS for x in ("--set", s)], "--case", "trace 3 part 2: step 11 fresh-hour replay, paper processing clock, traced per book event",
              "--label", "trace 3 part 2: traced replay of the fresh paper recording (wrapper monkeypatches; no source change)"])
rows.close()
m = json.loads((out / "replay_traced" / "session_manifest.json").read_text())
sc = m.get("strategy_counters") or {}
res = {"label": "EXPLORATORY trace 3 part 2: per-book-event reasons in the replay (no P&L)", "reasons": dict(reasons), "book_events": sum(reasons.values()),
       "evaluated_rows": reasons.get("evaluated", 0), "inner_evaluations_inside_book_events": inner_in_events[0], "manifest_evaluations": sc.get("evaluations"),
       "manifest_signals": sc.get("signals"), "manifest_rejects": sc.get("rejects"), "manifest_counts": m.get("counts")}
(out / "replay_trace_summary.json").write_text(json.dumps(res, indent=1, default=str))
print(json.dumps(res, indent=1, default=str))
