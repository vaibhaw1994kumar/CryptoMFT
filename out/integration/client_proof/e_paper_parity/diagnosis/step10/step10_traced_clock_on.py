"""Parity close-out (owner 4 Dec, "close these"), run wrapper, no reusable logic: the replay of the stage E paper recording with paper's settings and session_monotonic_clock ON (as step 9's
clock_on), with counters around the session's per-event gates (monkeypatches in this wrapper only; no source change; read-only on the paper run).
Records, for EVERY event paper dispatched a signal on (paper's DECISION records name the event id), what the replay did on that same event: the gate, feed health, limits, whether the
strategy evaluated, the eligibility reasons, the strategy's rejects, the opportunity if any, and both books' top 3 (step 5: the books at each paper decision). Also every event in three
windows: paper's first signal (-2..+2 s), the replay-only signals at 2962.5 s, and the first pair's hedge (2068.0-2068.4 s); the first time each core book was VALID and the first evaluation.
Usage (from the frozen code's crypto_MFT_arb_platform, PYTHONPATH=src): step10_traced_clock_on.py RUN_DIR DATE OUT"""
import json
import sys
from collections import Counter
from pathlib import Path

from crypto_stat_arb import alignment as al
from crypto_stat_arb import book_gate as bg
from crypto_stat_arb import session as ss
from crypto_stat_arb.strategies import arb_strategy as arb

run, date, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
paper = run / "live" / "a2" / "paper"
_T0 = 1796320415.9185586                       # paper's first signal (paper ts)
WINDOWS = [(_T0 - 2.0, _T0 + 2.0, "paper_first_signal"), (_T0 + 2960.4, _T0 + 2964.6, "replay_only_2962"), (_T0 + 2068.0, _T0 + 2068.4, "first_pair_hedge")]
DECISIONS = {}
for line in open(paper / "paper_timestamps.jsonl"):
    r = json.loads(line)
    if r.get("record_type") == "DECISION":
        DECISIONS[r["event_id"]] = {"paper_decision_s": round(int(r["decision_ts_ns"]) / 1e9 - _T0, 4), "receive_s": round(int(r["receive_ts_ns"]) / 1e9 - _T0, 4),
                                    "venue": r.get("venue"), "buy": r.get("buy_venue"), "sell": r.get("sell_venue"), "edge_bps": r.get("expected_net_edge_bps")}
ctx, window_rows, decision_rows, first = [], [], {}, {}


def _top(book, n=3):
    try:
        b, a = getattr(book, "bids"), getattr(book, "asks")
        return {"state": str(getattr(book, "state", "")), "bids": [[str(p), str(q)] for p, q in sorted(b.items(), reverse=True)[:n]], "asks": [[str(p), str(q)] for p, q in sorted(a.items())[:n]]}
    except Exception as e:  # an empty book
        return {"state": str(getattr(book, "state", "")), "error": type(e).__name__}


o_on_event, o_allow, o_fh, o_lim, o_eval, o_elig = (ss.TradingSession.on_event, bg.BookIntegrityGate.allow, ss.TradingSession._feed_health_blocks, ss.TradingSession._new_quote_stop,
                                                    arb.ArbSessionStrategy.evaluate, al.CrossVenueEligibilityPolicy.evaluate)


def on_event(self, event, *a, **k):
    c = {"allow": None, "fh": False, "lim": False, "eval": False, "given": k.get("gate_allowed"), "rejects": None, "elig": None}
    ctx.append(c)
    result = None
    try:
        result = o_on_event(self, event, *a, **k)
        return result
    finally:
        ctx.pop()
        t = event.receive_ts_ns / 1e9
        for (v, _i), bk in self.books.items():
            if str(getattr(bk, "state", "")).endswith("VALID") and v not in first:
                first[v] = round(t - _T0, 4)
        if c["eval"] and "first_evaluation" not in first:
            first["first_evaluation"] = round(t - _T0, 4)
        row = None
        win = next((w for w in WINDOWS if w[0] <= t <= w[1]), None)
        is_dec = event.event_id in DECISIONS
        if win is not None or is_dec:
            row = {"t_s": round(t - _T0, 4), "venue": str(event.venue), "type": str(getattr(event.event_type, "value", event.event_type)), "clock_s": round(self.clock_ns() / 1e9 - _T0, 4),
                   "gate": c["given"] if c["given"] is not None else c["allow"], "feed_health_blocked": c["fh"], "limits_stopped": c["lim"], "evaluated": c["eval"],
                   "eligibility_refused": c["elig"], "rejects_moved": c["rejects"],
                   "opportunity": None if result is None else {"buy": str(result.buy_venue), "sell": str(result.sell_venue), "buy_px": str(result.buy_price), "sell_px": str(result.sell_price),
                                                               "net_edge_bps": str(result.estimated_net_edge_bps)},
                   "books": {f"{v}": _top(bk) for (v, _i), bk in self.books.items()}}
        if win is not None:
            window_rows.append({"window": win[2], **row})
        if is_dec:
            decision_rows[event.event_id] = {"paper": DECISIONS[event.event_id], "replay": row}


def allow(self, *a, **k):
    r = o_allow(self, *a, **k)
    if ctx:
        ctx[-1]["allow"] = r
    return r


def fh(self, *a, **k):
    r = o_fh(self, *a, **k)
    if ctx and r:
        ctx[-1]["fh"] = True
    return r


def lim(self, *a, **k):
    r = o_lim(self, *a, **k)
    if ctx and r is not None:
        ctx[-1]["lim"] = True
    return r


def ev(self, *a, **k):
    if ctx:
        ctx[-1]["eval"] = True
    before = dict(getattr(self.strategy, "rejects", {}) or {})
    r = o_eval(self, *a, **k)
    if ctx:
        after = dict(getattr(self.strategy, "rejects", {}) or {})
        ctx[-1]["rejects"] = {x: after.get(x, 0) - before.get(x, 0) for x in after if after.get(x, 0) != before.get(x, 0)}
    return r


elig_reasons = Counter()


def elig(self, *a, **k):
    d = o_elig(self, *a, **k)
    if not d.eligible:
        elig_reasons.update(d.reasons)
        if ctx:
            ctx[-1]["elig"] = list(d.reasons)
    return d


al.CrossVenueEligibilityPolicy.evaluate = elig
ss.TradingSession.on_event, bg.BookIntegrityGate.allow, ss.TradingSession._feed_health_blocks, ss.TradingSession._new_quote_stop, arb.ArbSessionStrategy.evaluate = on_event, allow, fh, lim, ev

from new_backtest.batch_backtest import session_main  # noqa: E402  (after the patches)

PAPER_TIME = ["recorded_truth_books=false", "session_cancel_time_basis=false", "session_equal_time_policy=false", "rpi_flag_any_case=false",
              "markout_resolve=touch_change", "markout_mid_max_age_s=null", "session_monotonic_clock=true"]
session_main(["perp_perp_maker_taker_v1_19", str(out / "replay_traced_clock_on"), "--recording", str(run / "live" / "a2"), "--date", date, "--dataset", "none",
              *[x for s in PAPER_TIME for x in ("--set", s)], "--case", "parity close-out step 10: paper-time settings, session_monotonic_clock true, traced",
              "--label", "parity close-out step 10: traced replay of the stage E paper recording (wrapper monkeypatches; no source change)"])
missing = sorted(set(DECISIONS) - set(decision_rows))
res = {"label": "parity close-out step 10 (EXPLORATORY, no P&L): replay with session_monotonic_clock ON and paper's settings, traced at every paper decision event and three windows",
       "first_valid_and_first_evaluation_s": first, "eligibility_reasons": dict(elig_reasons), "paper_decisions": len(DECISIONS), "paper_decision_events_not_seen_in_replay": len(missing),
       "decision_rows": sorted(decision_rows.values(), key=lambda r: r["paper"]["paper_decision_s"]), "window_rows": window_rows}
(out / "step10_traced_clock_on.json").write_text(json.dumps(res, indent=1, default=str))
print(json.dumps({k: v for k, v in res.items() if k not in ("decision_rows", "window_rows")}, indent=1, default=str))
