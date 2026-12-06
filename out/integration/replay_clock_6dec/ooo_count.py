"""Read-only (order "REPLAY CLOCK: MEASURE BEFORE DECIDING", 6 Dec, step 1 and 3): in a recorded live session, the book and trade events whose receive time is EARLIER than the latest receive time
already seen, in the order the replay reads them (session_replay.iter_recorded_events: parts in name order, each part's trace.jsonl in arrival order; CANONICAL = book, TRADE = print; derivative
frames do not move the replay's clock and are skipped). The global count is what session_monotonic_clock_regressions would report for the same recording. Per event venue and kind: all events, out of
order against ALL venues (cross-venue, what refuses future_book_timestamp), out of order against the SAME venue only, and how far back (ms). --verify N: on every N-th part, each trace row's
receive_ts_ns is checked against the canonical / trades row it points to (the replay's clock reads those rows).
ESTIMATE of the refusal exposure (not the replay's count): book events at which ANOTHER venue's last book event has a later receive time, i.e. where the eligibility policy (alignment.py: age < 0 ->
future_book_timestamp) would see that book "from the future" if the strategy evaluated there. Other gates (time-integrity block, feed health, book state) can stop an evaluation first, and a print does
not move a book. Prints aggregates only; writes nothing.
usage: python3 ooo_count.py REC_DIR [--verify N]"""
import glob, gzip, json, os, sys
from collections import defaultdict

rec = sys.argv[1]
verify = int(sys.argv[sys.argv.index("--verify") + 1]) if "--verify" in sys.argv else 0


def opener(path):
    if os.path.exists(path):
        return open(path)
    return gzip.open(path + ".gz", "rt")


def q(v, f):
    return round(v[min(len(v) - 1, int(f * len(v)))], 3) if v else None


total = defaultdict(int); ooo = defaultdict(int); ooo_same = defaultdict(int); lags = defaultdict(list); lags_same = defaultdict(list)
gmax = 0; vmax = {}; bookmax = {}; exposed = defaultdict(int); first = last = None; checked = mismatched = 0
parts = sorted(glob.glob(f"{rec}/part-*"))
for k, part in enumerate(parts):
    want = verify and k % verify == 0
    ref = {}
    if want:
        for name in ("canonical", "trades"):
            for line in opener(f"{part}/{name}.jsonl"):
                row = json.loads(line)
                ref[row["event_id"]] = int(row["receive_ts_ns"])
    for line in opener(f"{part}/trace.jsonl"):
        t = json.loads(line)
        d = t["disposition"]
        if d not in ("CANONICAL", "TRADE"):
            continue
        r = int(t["receive_ts_ns"]); v = t["venue"]; key = (v, "book" if d == "CANONICAL" else "trade")
        if want:
            checked += 1
            mismatched += ref.get(t["canonical_event_id"]) != r
        total[key] += 1
        first = r if first is None else first; last = r
        if r < gmax:
            ooo[key] += 1; lags[key].append((gmax - r) / 1e6)
        if r < vmax.get(v, 0):
            ooo_same[key] += 1; lags_same[key].append((vmax[v] - r) / 1e6)
        if d == "CANONICAL":
            if any(t2 > r for v2, t2 in bookmax.items() if v2 != v):
                exposed[v] += 1
            bookmax[v] = r                                   # a book's last receive time is its latest applied event's (not a running max)
        gmax = max(gmax, r); vmax[v] = max(vmax.get(v, 0), r)
n = sum(total.values()); m = sum(ooo.values()); ms = sum(ooo_same.values())
print(f"recording {rec}: {len(parts)} parts, {n} book+trade events, span {round((last - first) / 3.6e12, 2)} h")
print(f"out of order against all venues: {m} ({round(100 * m / n, 4)}%); against the same venue: {ms} ({round(100 * ms / n, 4)}%)")
allag = sorted(x for l in lags.values() for x in l)
print(f"  how far back, all venues (ms): p50 {q(allag, .5)} p90 {q(allag, .9)} p99 {q(allag, .99)} max {round(allag[-1], 3) if allag else None}")
for key in sorted(total):
    a, s = sorted(lags[key]), sorted(lags_same[key])
    print(f"  {key[0]:8} {key[1]:5} events {total[key]:9} | ooo all venues {ooo[key]:7} ({round(100 * ooo[key] / total[key], 4):7}%) back p50 {q(a, .5)} p99 {q(a, .99)} max {round(a[-1], 3) if a else None}"
          f" | ooo same venue {ooo_same[key]:6} ({round(100 * ooo_same[key] / total[key], 4)}%) back max {round(s[-1], 3) if s else None}")
nb = sum(c for (v, k), c in total.items() if k == "book"); ne = sum(exposed.values())
print(f"ESTIMATE future_book_timestamp exposure: {ne} of {nb} book events ({round(100 * ne / nb, 4)}%) see another venue's last book later than now; by venue {dict(sorted(exposed.items()))}")
if verify:
    print(f"verify (every {verify}-th part): {checked} trace rows checked against their canonical/trades rows, {mismatched} receive_ts mismatches")
