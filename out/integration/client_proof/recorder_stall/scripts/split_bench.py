# Per-frame cost split on real recorded frames (a2_parity smoke, Binance+Bybit linear): what the loop must keep for the IDs vs what a writer process could take.
import json, sys, time, tempfile, statistics
from pathlib import Path
sys.path.insert(0, "crypto_MFT_arb_platform/src")
from hashlib import sha256
from crypto_stat_arb import raw_capture as rc
from crypto_stat_arb.live_feed import RotatingLiveRecorder
wire_path = Path(sys.argv[1])
frames = []
for line in wire_path.open():
    r = json.loads(line)
    if r.get("frame_encoding") == "UTF8":
        frames.append((r["venue"], r["channel"], r["frame_data"]))
    if len(frames) >= 4000:
        break
print("frames", len(frames), "mean bytes", int(statistics.mean(len(f[2]) for f in frames)), "venues", {v: sum(1 for f in frames if f[0] == v) for v in {f[0] for f in frames}})
def per_frame_us(fn, reps=3):
    best = None
    for _ in range(reps):
        t = time.perf_counter_ns(); fn(); d = (time.perf_counter_ns() - t) / len(frames) / 1000
        best = d if best is None else min(best, d)
    return round(best, 2)
payloads = [json.loads(f[2]) for f in frames]
res = {}
res["json_loads (parse, stays)"] = per_frame_us(lambda: [json.loads(f[2]) for f in frames])
res["frame_sha256 of raw bytes (cheap id basis)"] = per_frame_us(lambda: [sha256(f[2].encode()).hexdigest() for f in frames])
res["payload_sha256 = _hash(payload) (feeds raw_ref today)"] = per_frame_us(lambda: [rc._hash(p) for p in payloads])
from uuid import uuid5, NAMESPACE_URL
res["uuid5 raw_ref"] = per_frame_us(lambda: [str(uuid5(NAMESPACE_URL, f"raw|s|{i}|V|c|1|2|{i}")) for i in range(len(frames))])
with tempfile.TemporaryDirectory() as d:
    w = rc.RawCaptureWriter(Path(d), "s", durable=False); w.autoflush = False
    res["RawCaptureWriter.append (all of it)"] = per_frame_us(lambda: [w.append(venue=f[0], vendor=f[0], channel=f[1], host="h", receive_ts_ns=1, payload=p, adapter_version="a", original_frame=f[2]) for f, p in zip(frames, payloads)], reps=1)
    rec = RotatingLiveRecorder(Path(d), "r", rotate_seconds=3600, rotate_bytes=1 << 34, durable=False, flush_every=1000, flush_interval_ns=10**9)
    res["capture_wire (wire record + chain)"] = per_frame_us(lambda: [rec.capture_wire(venue=f[0], channel=f[1], host="h", transport="WEBSOCKET", receive_ts_ns=1, original_frame=f[2]) for f in frames], reps=1)
for k, v in res.items():
    print(f"{v:8.2f} us  {k}")
