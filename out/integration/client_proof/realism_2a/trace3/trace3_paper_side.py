"""Trace 3 part 2 (owner 6 Dec), analysis script, no reusable logic: paper's per-book-event decision rebuilt from paper's OWN records (read-only), in session.on_event's check order
(core 250da9c): time-integrity block (TIME_INTEGRITY_BLOCK rows name the event) -> gate (the live feed service's strategy gate: suspended while any venue's FEED_CONTROL mode refuses new risk)
-> flattening (FLATTEN_STARTED) -> [breaker, margin, dust: paper's counters are 0] -> own lag (this event's processed - receive > own_lag_ns; observe sets it from the current message)
-> feed health (worst stream state >= block_new_quotes_on, from FEED_HEALTH_STATE rows) -> limits (LIMIT_STATE ACTIVE..CLEARED) -> reached strategy.evaluate.
Paper's session reads its clock after the feeder's work (later than processed_ts_ns, before the next event's), and that reading is not recorded: each event is rebuilt at both ends
and an event whose reason differs between them is AMBIGUOUS (both candidates reported). Checked against paper's counters; never tuned to them.
With REPLAY_ROWS (trace3_traced_replay.py's replay_per_event.tsv.gz) it also joins the two per event: the 2x2 (paper evaluated yes/no at the "lo" clock x replay evaluated yes/no), the
reasons in each off-diagonal cell, the reason cross-table where neither evaluated, and the boundary events (reason differs between "lo" and "hi") by cell.
Usage: trace3_paper_side.py PAPER_DIR OUT_DIR [REPLAY_ROWS]"""
import gzip
import json
import sys
from bisect import bisect_right
from collections import Counter
from pathlib import Path

paper, out = Path(sys.argv[1]), Path(sys.argv[2])
OWN_LAG_NS, LEVEL = 100_000_000, 1                       # v1_19 feed_health: own_lag_ms 100, block_new_quotes_on DEGRADED
SEV = {"HEALTHY": 0, "DEGRADED": 1, "UNSAFE": 2}

events, flatten_ts = [], None
for line in gzip.open(paper / "paper_timestamps.jsonl.gz", "rt"):
    r = json.loads(line)
    if r["record_type"] == "EVENT":
        events.append((r["event_id"], r["venue"], int(r["receive_ts_ns"]), int(r["processed_ts_ns"]), bool(r.get("accepted", True))))
    elif r["record_type"] == "FLATTEN_STARTED":
        flatten_ts = int(r["ts_ns"])
rows, ti_ids = [], set()
for line in gzip.open(paper / "structured_logs.jsonl.gz", "rt"):
    r = json.loads(line)
    t, p = r.get("event_type"), r.get("payload")
    if t == "FEED_HEALTH_STATE":
        rows.append((int(p["ts_ns"]), "fh", (p["venue"], p["stream"]), SEV[p["state"]]))
    elif t == "FEED_CONTROL_STATE_TRANSITION":
        rows.append((int(p["ts_ns"]), "gate", p["venue"], bool(p["new_risk_allowed"])))
    elif t == "LIMIT_STATE":
        rows.append((int(p["ts_ns"]), "limit", p["limit"], p["state"] == "ACTIVE"))
    elif t == "TIME_INTEGRITY_BLOCK":
        ti_ids.add(p["event_id"])
rows.sort(key=lambda x: x[0])
# The live feed service stamps a gate (FEED_CONTROL) row with the RECEIVE time of the event whose processing moved the gate (checked: 93 of 114 rows equal an event's receive_ts_ns), not
# with a processing time: such a row is applied AT that event (the first event processed with that receive time), before the session sees it. The other gate rows (start-up and the
# service's own timer) and every feed-health / limit row (session clock) are applied by time.
first_idx_of_receive = {}
for k, e in enumerate(events):
    first_idx_of_receive.setdefault(e[2], k)
at_event = {}
timed = []
for x in rows:
    if x[1] == "gate" and x[0] in first_idx_of_receive:
        at_event.setdefault(first_idx_of_receive[x[0]], []).append(x)
    else:
        timed.append(x)
rows = timed
row_ts = [x[0] for x in rows]


def rebuild(clock_of):
    """clock_of(k) = the session clock assumed for event k. Paper's session reads its clock after the feeder's work, which is after processed_ts_ns and before the next event's
    processed_ts_ns, and that reading is not recorded: the rebuild is run at both ends ("lo" = processed_ts_ns, "hi" = the next event's processed_ts_ns - 1 ns)."""
    fh, gate_ok, limit_on, i = {}, {}, {}, 0
    reasons, counts, suspends, was_ok = [], Counter(), 0, True
    for k, (eid, venue, rcv, proc, accepted) in enumerate(events):
        now = clock_of(k)
        j = bisect_right(row_ts, now)
        due = [rows[x] for x in range(i, j)] + at_event.get(k, [])
        i = j
        for _ts, kind, key, val in sorted(due, key=lambda x: x[0]):
            if kind == "fh":
                fh[key] = val
            elif kind == "gate":
                gate_ok[key] = val
                ok = all(gate_ok.values())
                if was_ok and not ok:
                    suspends += 1
                was_ok = ok
            else:
                limit_on[key] = val
        if eid in ti_ids:
            reason = "time_integrity"
        elif gate_ok and not all(gate_ok.values()):
            reason = "gate"
        elif flatten_ts is not None and now >= flatten_ts:
            reason = "flattening"
        elif now - rcv > OWN_LAG_NS:
            reason = "own_lag"
        elif max(fh.values(), default=0) >= LEVEL:
            reason = "feed_health"
        elif any(limit_on.values()):
            reason = "limits"
        else:
            reason = "reached_evaluate"
        counts[reason] += 1
        reasons.append(reason)
    return counts, reasons, suspends


PAPER = {"reached_evaluate (evaluations 163,024; alignment calls 163,027)": None, "feed_health": 3643, "own_lag": 911, "limits": 1, "time_integrity": 25, "strategy_gate_suspends": 38}
n = len(events)
lo_counts, lo, lo_susp = rebuild(lambda k: events[k][3])
hi_counts, hi, hi_susp = rebuild(lambda k: events[k + 1][3] - 1 if k + 1 < n else events[k][3])
amb = Counter((a, b) for a, b in zip(lo, hi) if a != b)
res = {"label": "EXPLORATORY trace 3 part 2: paper's per-book-event decision rebuilt from its own records, at both ends of the unrecorded session clock", "book_events": n,
       "flatten_ts_ns": flatten_ts, "state_rows_timed": dict(Counter(x[1] for x in rows)), "gate_rows_at_their_event": sum(len(v) for v in at_event.values()), "ti_event_ids": len(ti_ids), "paper_counters": PAPER,
       "lo": {"counts": dict(lo_counts), "strategy_gate_suspends": lo_susp}, "hi": {"counts": dict(hi_counts), "strategy_gate_suspends": hi_susp},
       "events_same_at_both_ends": sum(1 for a, b in zip(lo, hi) if a == b), "ambiguous_by_lo_hi": {f"{a}->{b}": c for (a, b), c in amb.most_common()}}
with gzip.open(out / "paper_per_event.tsv.gz", "wt") as f:
    f.write("event_id\tvenue\treceive_ts_ns\tprocessed_ts_ns\treason_lo\treason_hi\n")
    for (eid, venue, rcv, proc, _acc), a, b in zip(events, lo, hi):
        f.write(f"{eid}\t{venue}\t{rcv}\t{proc}\t{a}\t{b}\n")
(out / "paper_side_summary.json").write_text(json.dumps(res, indent=1, default=str))
print(json.dumps(res, indent=1, default=str))


if len(sys.argv) > 3:
    rep = {}
    for line in gzip.open(sys.argv[3], "rt"):
        if not line.startswith("event_id"):
            f = line.rstrip("\n").split("\t")
            rep[f[0]] = f[4]
    T0 = events[0][3]
    cells, off, neither, boundary, times = Counter(), Counter(), Counter(), Counter(), {}
    for (eid, venue, rcv, proc, _acc), a, b in zip(events, lo, hi):
        r = rep[eid]
        cell = ("paper_yes" if a == "reached_evaluate" else "paper_no") + "|" + ("replay_yes" if r == "evaluated" else "replay_no")
        cells[cell] += 1
        if cell == "paper_no|replay_yes":
            off[f"{cell}: paper {a}"] += 1
            if a != "flattening":
                times.setdefault(a, []).append(round((proc - T0) / 1e9, 3))
        elif cell == "paper_yes|replay_no":
            off[f"{cell}: replay {r}"] += 1
        elif cell == "paper_no|replay_no":
            neither[f"paper {a} / replay {r}"] += 1
        if a != b:
            boundary[f"{cell}: {a}->{b}"] += 1
    join = {"label": "EXPLORATORY trace 3 part 2: paper (rebuilt, lo clock) against the traced replay, per book event", "events_joined": sum(cells.values()),
            "replay_rows": len(rep), "first_event_processed_ts_ns": T0, "cells": dict(cells), "off_diagonal_reasons": dict(off), "off_diagonal_times_s": times,
            "neither_reasons": dict(neither.most_common()), "boundary_events_by_cell": dict(boundary.most_common())}
    (out / "join_summary.json").write_text(json.dumps(join, indent=1, default=str))
    print(json.dumps(join, indent=1, default=str))
