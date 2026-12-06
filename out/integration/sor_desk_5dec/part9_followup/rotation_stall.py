"""Read-only (owner 6 Dec: "Then Feed lag"): how often a recorder part rotation stalled the rec3v recorder on 3 Dec. Each part starts at a rotation, so its first seconds are the moments after
it. Per part (on 3 Dec UTC), from the head of its wire file only: the receive gap across the rotation (first frame of this part - last frame of the previous one, read from the previous part's
manifest) and the largest send-to-us delay (our receive stamp - the exchange's send stamp, as wire_lag.stamps) in [0, 2 s) after the rotation against [5, 7 s). Stalls show on every venue at once.
Prints aggregates only; writes nothing. usage: python3 rotation_stall.py REC_DIR"""
import datetime, glob, gzip, json, sys
rec = sys.argv[1]
MS = 10**6
day0 = int(datetime.datetime(2026, 12, 3, tzinfo=datetime.timezone.utc).timestamp() * 1e9)
day1 = day0 + 86400 * 10**9


def send_ns(venue, frame):
    try:
        d = json.loads(frame)
    except Exception:
        return None
    if venue == "BINANCE":
        d = d.get("data", d)
        return int(d["E"]) * MS if "E" in d else None
    if venue == "BYBIT":
        return int(d["ts"]) * MS if "ts" in d else None
    if venue == "OKX":
        data = d.get("data")
        return int(data[0]["ts"]) * MS if isinstance(data, list) and data and isinstance(data[0], dict) and "ts" in data[0] else None
    return None


manifests = []
for p in sorted(glob.glob(f"{rec}/part-*/live_part_manifest.json")):
    m = json.load(open(p))
    rm = m.get("raw_manifest") or {}
    manifests.append((m["started_ts_ns"], m["closed_ts_ns"], p.rsplit("/", 1)[0], rm.get("last_receive_ts_ns")))
rows = []
for i in range(1, len(manifests)):
    start, closed, d, _ = manifests[i]
    if not (day0 <= start < day1):
        continue
    prev_last = manifests[i - 1][3]
    first, early, late, prev_r, stall = None, {}, {}, None, 0.0
    try:
        for line in gzip.open(f"{d}/wire.jsonl.gz", "rt"):
            w = json.loads(line)
            r = w.get("receive_ts_ns")
            if not r:
                continue
            first = r if first is None else first
            dt = (r - start) / 1e9
            if dt >= 7:
                break
            if prev_r is not None and dt < 2:
                stall = max(stall, (r - prev_r) / MS)                 # the largest receive gap between consecutive frames (all venues) in [0, 2 s): the block itself
            prev_r = r
            s = send_ns(w.get("venue"), w.get("frame_data", ""))
            if s is None:
                continue
            box = early if dt < 2 else late if dt >= 5 else None
            if box is not None:
                box[w["venue"]] = max(box.get(w["venue"], -1e9), (r - s) / MS)
    except (OSError, EOFError):
        continue
    gap = (first - prev_last) / MS if first and prev_last else None
    rows.append((start, gap, early, late, stall))
n = len(rows)
gaps = sorted(g for _, g, _, _, _ in rows if g is not None)
stalls = sorted(x[4] for x in rows)
span_h = (rows[-1][0] - rows[0][0]) / 3.6e12 if rows else 0
def all3(box, thr):
    return all(box.get(v, 0) > thr for v in ("BINANCE", "BYBIT", "OKX"))
def q(v, f):
    return round(v[min(len(v) - 1, int(f * len(v)))], 1) if v else None
print(f"parts started on 3 Dec: {n}; with a prev-part last stamp: {len(gaps)}")
print(f"receive gap across the rotation (ms): p50 {q(gaps, .5)} p90 {q(gaps, .9)} p99 {q(gaps, .99)} max {gaps[-1] if gaps else None}")
print(f"largest receive gap in [0,2 s) after a rotation (ms; the block): p10 {q(stalls, .1)} p50 {q(stalls, .5)} p90 {q(stalls, .9)} p99 {q(stalls, .99)} max {round(stalls[-1], 1) if stalls else None}; "
      f"sum {round(sum(stalls) / 1e3, 1)} s over {round(span_h, 2)} h ({round(100 * sum(stalls) / 1e3 / (span_h * 3600), 2) if span_h else None}% of the time with no frame received)")
for thr in (100, 250, 500):
    e = sum(1 for _, _, a, _, _ in rows if all3(a, thr))
    l = sum(1 for _, _, _, b, _ in rows if all3(b, thr))
    print(f"all three venues delayed > {thr} ms: in [0,2 s) after a rotation {e} of {n} parts; in [5,7 s) {l} of {n}")
worst = sorted(rows, key=lambda x: -min(x[2].get(v, 0) for v in ("BINANCE", "BYBIT", "OKX")))[:15]
print("worst 15 rotations (UTC start, gap ms, min over venues of the max delay in [0,2 s) ms):")
for s, g, a, _, st in worst:
    t = datetime.datetime.fromtimestamp(s / 1e9, datetime.timezone.utc).strftime("%H:%M:%S.%f")[:-3]
    print(f"  {t}  gap {g if g is None else round(g, 1)}  min-venue delay {round(min(a.get(v, 0) for v in ('BINANCE', 'BYBIT', 'OKX')), 1)}  block {round(st, 1)}")
