"""Parity diagnosis, the clock question (4 Dec): the paper session handled book events in the order of canonical_events.jsonl (the delivery order); the replay merges the recording by
receive time. Count events delivered after an event with a LATER receive time (an inversion), per venue pair, the size of the inversion, and how many fall within 2 s of a paper-only
or a matched signal. Read-only; aggregates only. Usage: delivery_order_vs_receive_order.py PAPER_DIR STEP2_JSON OUT_JSON"""
import bisect
import json
import sys
from collections import Counter
from pathlib import Path

paper, s2, out = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text()), Path(sys.argv[3])
t0 = 1796320415.9185586
po = sorted((t0 + r["t_from_first_paper_signal_s"]) * 1e9 for r in s2["paper_rows"] if not r["matched"])
mt = sorted((t0 + r["t_from_first_paper_signal_s"]) * 1e9 for r in s2["paper_rows"] if r["matched"])


def near(ts, lst, w=2e9):
    i = bisect.bisect_left(lst, ts - w)
    return i < len(lst) and lst[i] <= ts + w


inv = Counter()
size = []
near_po, near_mt = 0, 0
prev_max, prev_venue, n = None, None, 0
same_venue_inv = 0
for x in open(paper / "canonical_events.jsonl"):
    r = json.loads(x)
    n += 1
    t, v = int(r["receive_ts_ns"]), r["venue"]
    if prev_max is not None and t < prev_max[0]:
        key = f"{prev_max[1]}_then_{v}"
        inv[key] += 1
        size.append((prev_max[0] - t) / 1e6)
        near_po += near(t, po)
        near_mt += near(t, mt)
        if prev_max[1] == v:
            same_venue_inv += 1
    if prev_max is None or t > prev_max[0]:
        prev_max = (t, v)
size.sort()
q = (lambda p: size[min(len(size) - 1, int(p * len(size)))]) if size else (lambda p: None)
res = {"label": "paper delivery order vs receive-time order of book events (the replay's merge order)", "book_events": n, "inversions": sum(inv.values()),
       "by_pair (newest-so-far venue, then this venue)": dict(inv), "same_venue_inversions": same_venue_inv,
       "inversion_ms": {"p50": q(0.5), "p90": q(0.9), "p99": q(0.99), "max": size[-1] if size else None},
       "inversions_within_2s_of_a_paper_only_signal": near_po, "inversions_within_2s_of_a_matched_signal": near_mt,
       "windows": {"paper_only": len(po), "matched": len(mt)}}
out.write_text(json.dumps(res, indent=1))
print(json.dumps(res, indent=1))
