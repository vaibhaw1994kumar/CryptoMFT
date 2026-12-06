"""Read-only (owner 6 Dec: "Then Feed lag"): where the 3 Dec receive lag came from. For each window (+-W s around a UTC time on 2026-12-03), from the recorder's wire frames (rec3v), per venue
and channel, per 250 ms of receive time: the exchange's internal delay (Binance E - T, Bybit ts - cts) and the send-to-us delay (our receive stamp - the exchange's send stamp: Binance E, Bybit ts,
OKX data ts), median / max ms, and the frame count over all venues (our load). Also: recorder part rotations (part close times) inside the window. Our receive stamp is taken by a reader task
on the recorder's one asyncio loop, so a stall of our process delays every venue at once; an upstream delay shows on one venue only. Prints aggregates only; writes nothing.
usage: python3 wire_lag.py REC_DIR WINDOW_S HH:MM:SS.fff [...]"""
import datetime, glob, gzip, json, statistics, sys
rec, W, times = sys.argv[1], float(sys.argv[2]), sys.argv[3:]
day = datetime.datetime(2026, 12, 3, tzinfo=datetime.timezone.utc)
parts = []
for p in sorted(glob.glob(f"{rec}/part-*/live_part_manifest.json")):
    m = json.load(open(p))
    parts.append((m["started_ts_ns"], m["closed_ts_ns"], p.rsplit("/", 1)[0]))
MS = 10**6


def stamps(venue, frame):
    """(exchange send stamp ns, exchange internal delay ms or None, kind) from one frame, or None."""
    try:
        d = json.loads(frame)
    except Exception:
        return None
    if venue == "BINANCE":
        d = d.get("data", d)
        if "E" not in d:
            return None
        e = int(d["E"]) * MS
        return e, (int(d["E"]) - int(d["T"])) if "T" in d else None, d.get("e", "?")
    if venue == "BYBIT":
        if "ts" not in d:
            return None
        ts = int(d["ts"]) * MS
        data = d.get("data")
        cts = data.get("cts") if isinstance(data, dict) else (data[0].get("T") if isinstance(data, list) and data and isinstance(data[0], dict) else None)
        return ts, (int(d["ts"]) - int(cts)) if cts else None, str(d.get("topic", "?")).split(".")[0]
    if venue == "OKX":
        data = d.get("data")
        if not (isinstance(data, list) and data and isinstance(data[0], dict) and "ts" in data[0]):
            return None
        return int(data[0]["ts"]) * MS, None, str((d.get("arg") or {}).get("channel", "?"))
    return None


for T in times:
    hh, mm, ss = T.split(":")
    t = int((day + datetime.timedelta(hours=int(hh), minutes=int(mm), seconds=float(ss))).timestamp() * 1e9)
    lo, hi = t - int(W * 1e9), t + int(W * 1e9)
    use = [d for s, c, d in parts if c >= lo - 2 * 10**9 and s <= hi + 2 * 10**9]
    rot = [round((c - t) / 1e9, 3) for s, c, d in parts if lo <= c <= hi]
    b, load = {}, {}
    for d in use:
        for line in gzip.open(f"{d}/wire.jsonl.gz", "rt"):
            w = json.loads(line)
            r = w.get("receive_ts_ns")
            if not r or not (lo <= r <= hi):
                continue
            k = (r - lo) // (25 * 10**7)
            load[k] = load.get(k, 0) + 1
            s = stamps(w.get("venue"), w.get("frame_data", ""))
            if s is None:
                continue
            send, internal, kind = s
            row = b.setdefault((w["venue"], kind, k), [[], []])
            row[0].append((r - send) / MS)
            if internal is not None:
                row[1].append(internal)
    print(f"== {T} +-{W}s, by RECEIVE time. part rotations at (s from T): {rot}")
    print("  frames per 250 ms, all venues: " + " ".join(f"{load.get(k, 0)}" for k in range(int(2 * W * 4) + 1)))
    for key in sorted(b, key=lambda x: (x[0], x[1], x[2])):
        sv, iv = b[key]
        line = f"  {key[0]:8} {key[1]:14} {key[2] * 0.25 - W:+6.2f}s n {len(sv):4} send->us med {statistics.median(sv):7.1f} max {max(sv):7.1f}"
        if iv:
            line += f" | exch internal med {statistics.median(iv):6.1f} max {max(iv):6.1f}"
        print(line)
