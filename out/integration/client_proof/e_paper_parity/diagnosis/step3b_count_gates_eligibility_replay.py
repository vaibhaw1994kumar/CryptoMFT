"""Parity diagnosis steps 3 and 4 (4 Dec): the replay of the stage E paper recording (--dataset none, the paper's own settings) with counters wrapped around the session's per-event gates.
Per (venue, event type): events, book-gate refusals (BookIntegrityGate.allow False), feed-health blocks, limit stops, and strategy evaluations. Monkeypatches in this wrapper only; no source
change; read-only on the paper run. Paper's own counters (paper_summary.json) are the other side. Step 4: every event within +-2 s of each paper-only signal (from step2_signal_lifetime.json): gate, feed health, limits, evaluated, the strategy's reject counts that moved,
the opportunity, and both books' top 3 levels and states.
Usage: step3_count_gates_replay.py RUN_DIR DATE OUT STEP2_JSON"""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from crypto_stat_arb import alignment as al
from crypto_stat_arb import book_gate as bg
from crypto_stat_arb import session as ss
from crypto_stat_arb.strategies import arb_strategy as arb

run, date, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
counts = defaultdict(Counter)
ctx = []
_s2 = json.loads(Path(sys.argv[4]).read_text())
_T0 = 1796320415.9185586                       # the first paper signal (paper ts)
WINDOWS = [(_T0 + r["t_from_first_paper_signal_s"] - 2.0, _T0 + r["t_from_first_paper_signal_s"] + 2.0, r["t_from_first_paper_signal_s"]) for r in _s2["paper_rows"] if not r["matched"]]
trace = []


def _top(book, n=3):
    try:
        b, a = getattr(book, "bids"), getattr(book, "asks")
        return {"state": str(getattr(book, "state", "")), "bids": [[str(p), str(q)] for p, q in sorted(b.items(), reverse=True)[:n]], "asks": [[str(p), str(q)] for p, q in sorted(a.items())[:n]]}
    except Exception as e:  # an empty book
        return {"state": str(getattr(book, "state", "")), "error": type(e).__name__}

o_on_event, o_allow, o_fh, o_lim, o_eval = ss.TradingSession.on_event, bg.BookIntegrityGate.allow, ss.TradingSession._feed_health_blocks, ss.TradingSession._new_quote_stop, arb.ArbSessionStrategy.evaluate


def on_event(self, event, *a, **k):
    c = {"allow": None, "fh": False, "lim": False, "eval": False, "given": k.get("gate_allowed"), "rejects": None}
    ctx.append(c)
    result = None
    try:
        result = o_on_event(self, event, *a, **k)
        return result
    finally:
        t = event.receive_ts_ns / 1e9
        win = next((w for w in WINDOWS if w[0] <= t <= w[1]), None)
        if win is not None:
            trace.append({"paper_only_signal_s": win[2], "t_minus_signal_s": round(t - (_T0 + win[2]), 4), "venue": str(event.venue), "type": str(getattr(event.event_type, "value", event.event_type)),
                          "gate": c["given"] if c["given"] is not None else c["allow"], "feed_health_blocked": c["fh"], "limits_stopped": c["lim"], "evaluated": c["eval"], "eligibility_refused": c.get("elig"),
                          "rejects_moved": c["rejects"], "opportunity": None if result is None else {"buy": str(result.buy_venue), "sell": str(result.sell_venue), "buy_px": str(result.buy_price),
                                                                                                      "sell_px": str(result.sell_price), "net_edge_bps": str(result.estimated_net_edge_bps)},
                          "books": {f"{v}": _top(bk) for (v, _i), bk in self.books.items()}})
        ctx.pop()
        key = f"{event.venue}|{getattr(event.event_type, 'value', event.event_type)}"
        n = counts[key]
        n["events"] += 1
        gate = c["given"] if c["given"] is not None else c["allow"]
        if gate is False:
            n["book_gate_refused"] += 1
        if c["fh"]:
            n["feed_health_blocked"] += 1
        if c["lim"]:
            n["limits_stopped"] += 1
        if c["eval"]:
            n["evaluated"] += 1
        if c.get("elig"):
            n["eligibility_refused"] += 1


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


o_elig = al.CrossVenueEligibilityPolicy.evaluate
elig_reasons = Counter()


def elig(self, *a, **k):
    d = o_elig(self, *a, **k)
    if not d.eligible:
        for r in d.reasons:
            elig_reasons[r] += 1
        if ctx:
            ctx[-1]["elig"] = list(d.reasons)
    return d


al.CrossVenueEligibilityPolicy.evaluate = elig
ss.TradingSession.on_event, bg.BookIntegrityGate.allow, ss.TradingSession._feed_health_blocks, ss.TradingSession._new_quote_stop, arb.ArbSessionStrategy.evaluate = on_event, allow, fh, lim, ev

from new_backtest.batch_backtest import session_main  # noqa: E402  (after the patches)

session_main(["perp_perp_maker_taker_v1_19", str(out / "replay_counted_traced_elig"), "--recording", str(run / "live" / "a2"), "--date", date, "--dataset", "none",
              "--label", "parity diagnosis step 3: gate counters (wrapper monkeypatches; no source change)"])
tot = Counter()
for v in counts.values():
    tot.update(v)
res = {"label": "parity diagnosis step 3: replay per-event gate counters, --dataset none", "eligibility_reasons": dict(elig_reasons), "by_trigger": {k: dict(v) for k, v in sorted(counts.items())}, "total": dict(tot)}
(out / "step3b_replay_gate_counts_elig.json").write_text(json.dumps(res, indent=1))
(out / "step4b_replay_trace_elig.json").write_text(json.dumps({"label": "parity diagnosis step 4: replay events within +-2 s of each paper-only signal", "windows": len(WINDOWS), "rows": trace}, indent=1, default=str))
print(json.dumps(res, indent=1))
