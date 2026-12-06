"""Read-only (owner 6 Dec: "Yes, re-measure"): the 3 Dec hedge outcomes of a replay run, split by the time from the last recorder part rotation to the hedge's decision. Each rotation blocked the
rec3v recorder for about 754 ms (rotation_stall.txt), so a hedge decided within about 2 s after one read books up to about 0.75 s old. Hedge = an order that is not post-only; its decision time =
the intent's created_ts (the replay's receive-time clock), else the order's terminal time. Outcome: full / partial / zero fill. The time share of each bin = how much of the run's span falls in it.
Prints aggregates only (no order ids). usage: python3 hedge_by_rotation.py ROTATIONS_FILE|REC_DIR RUN_DIR [RUN_DIR ...]   (ROTATIONS_FILE: one part start, ns, per line)"""
import bisect, gzip, json, os, sys


def lines(path):
    """A run file, plain or gzipped (the Tokyo desk folders are gzipped)."""
    if os.path.exists(path):
        return open(path)
    if os.path.exists(path + ".gz"):
        return gzip.open(path + ".gz", "rt")
    return None


if os.path.isdir(sys.argv[1]):                 # a recording folder: the part manifests' start times
    import glob
    rot = sorted(json.load(open(p))["started_ts_ns"] for p in glob.glob(f"{sys.argv[1]}/part-*/live_part_manifest.json"))
else:
    rot = sorted(int(x) for x in open(sys.argv[1]) if x.strip())
BINS = ((0.0, 1.0, "0-1 s"), (1.0, 2.0, "1-2 s"), (2.0, 1e18, ">= 2 s"))
for run in sys.argv[2:]:
    created = {}
    jf = lines(os.path.join(run, "session_intent_journal.jsonl"))
    if jf is not None:
        for line in jf:
            e = json.loads(line)
            if e.get("event") == "intent" and e.get("created_ts") is not None:
                created.setdefault(e["intent_id"], float(e["created_ts"]))
    hedges = []
    for line in lines(os.path.join(run, "session_orders.jsonl")):
        o = json.loads(line)
        if o.get("post_only"):
            continue
        t = created.get(o.get("intent_id"))
        t_ns = int(t * 1e9) if t is not None else int(o["terminal_ts_ns"])
        q, f = float(o["quantity"]), float(o["filled_quantity"])
        hedges.append((t_ns, "full" if f >= q - 1e-12 else "partial" if f > 0 else "zero", o.get("venue"), t is not None))
    if not hedges:
        print(f"== {run}: no hedge orders")
        continue
    lo, hi = min(h[0] for h in hedges), max(h[0] for h in hedges)
    rows = {b[2]: {"full": 0, "partial": 0, "zero": 0} for b in BINS}
    for t_ns, outcome, venue, _ in hedges:
        i = bisect.bisect_right(rot, t_ns) - 1
        since = (t_ns - rot[i]) / 1e9 if i >= 0 else 1e18
        for a, b, name in BINS:
            if a <= since < b:
                rows[name][outcome] += 1
    # time share: over the hedges' span, the fraction of time 0-1 s / 1-2 s after a rotation
    inside = [r for r in rot if lo - 2 * 10**9 <= r <= hi]
    span = max(1, hi - lo)
    share = {"0-1 s": 0.0, "1-2 s": 0.0}
    for k, r in enumerate(inside):
        nxt = inside[k + 1] if k + 1 < len(inside) else r + 10**18
        for a, b, name in BINS[:2]:
            s0, s1 = max(lo, r + int(a * 1e9)), min(hi, r + int(b * 1e9), nxt)
            if s1 > s0:
                share[name] += (s1 - s0) / span
    share[">= 2 s"] = 1 - share["0-1 s"] - share["1-2 s"]
    n = len(hedges)
    print(f"== {os.path.basename(os.path.normpath(run))}: {n} hedge orders ({sum(1 for h in hedges if h[3])} timed by intent), venues {sorted({h[2] for h in hedges})}")
    for a, b, name in BINS:
        r = rows[name]
        m = sum(r.values())
        miss = r["partial"] + r["zero"]
        print(f"  {name:7} time share {100 * share[name]:5.1f}% | hedges {m:4} ({100 * m / n:5.1f}%) | full {r['full']:4} partial {r['partial']:3} zero {r['zero']:3} | not full {100 * miss / m if m else 0:5.1f}%")
