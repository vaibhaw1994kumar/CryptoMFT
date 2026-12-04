"""RECORDER STALL, close worker on the VM (owner 4 Dec): integrity of a session recorded with recorder_close_worker on. Read-only, standard library only, one small JSON.

Per part (the close worker writes the manifest off the feed path, so these are the checks that it still writes the same thing):
  - the manifest exists and stage_counts.consistent is true;
  - every file's sha256 in the manifest equals the file on disk (re-hashed here);
  - the wire hash chain, which restarts in every part (as in the inline recorder, checked on rec3v): the first record's previous_record_hash is 64 zeros, every later one's is the record_hash
    before it, and the last record_hash equals the manifest's terminal_wire_record_hash;
  - the manifest carries a feed_health block with p50/p95 for every venue (percentiles computed in the worker);
  - part numbers are contiguous. (started_ts_ns is the part's first frame's receive stamp and may fall a few ms before the previous part's closed_ts_ns, as inline: counted, not a failure.)
Session: live_manifest.json (written at a clean stop) frame accounting and persistence fields, if present.
usage: python3 -I -B check_integrity.py SESSION_DIR OUT_JSON"""
import hashlib
import json
import sys
from pathlib import Path


def sha256_file(path):
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main():
    session, out = Path(sys.argv[1]), Path(sys.argv[2])
    parts = sorted(p for p in session.glob("part-*") if p.is_dir())
    res = {"parts": len(parts), "manifest_missing": [], "inconsistent": [], "sha_mismatch": [], "chain_breaks": [], "terminal_mismatch": [], "health_missing": [],
           "health_without_percentiles": [], "numbering_gaps": [], "time_overlaps": [], "wire_records": 0}
    prev_num, prev_closed = None, None
    for part in parts:
        mp = part / "live_part_manifest.json"
        if not mp.exists():
            res["manifest_missing"].append(part.name)
            continue
        man = json.loads(mp.read_text())
        if not (man.get("stage_counts") or {}).get("consistent"):
            res["inconsistent"].append(part.name)
        for name, row in (man.get("files") or {}).items():
            path = Path(row["path"])
            path = path if path.exists() else part / path.name
            if not path.exists() or sha256_file(path) != row["sha256"]:
                res["sha_mismatch"].append(f"{part.name}/{name}")
        last, prev_hash = None, "0" * 64
        with (part / "wire.jsonl").open() as fh:
            for line in fh:
                if not line.strip():
                    continue
                r = json.loads(line)
                res["wire_records"] += 1
                if r.get("previous_record_hash") != prev_hash:
                    res["chain_breaks"].append(f"{part.name} wire record {res['wire_records']}")
                prev_hash = last = r["record_hash"]
        if last != man.get("terminal_wire_record_hash"):
            res["terminal_mismatch"].append(part.name)
        venues = ((man.get("feed_health") or {}).get("venues")) or {}
        if not venues:
            res["health_missing"].append(part.name)
        for v, row in venues.items():
            t = row.get("timing") or {}
            if not any(k for k in t if "p50" in k) or not any(k for k in t if "p95" in k):
                res["health_without_percentiles"].append(f"{part.name}/{v}")
        num = man.get("part")
        if prev_num is not None and num != prev_num + 1:
            res["numbering_gaps"].append(f"{prev_num}->{num}")
        if prev_closed is not None and man.get("started_ts_ns", 0) < prev_closed:
            res["time_overlaps"].append(part.name)
        prev_num, prev_closed = num, man.get("closed_ts_ns")
    lm = session / "live_manifest.json"
    if lm.exists():
        m = json.loads(lm.read_text())
        res["session_manifest"] = {k: m.get(k) for k in ("canonical_events", "trade_events", "derivative_events", "rejected_frames", "persistence_lag_ns", "max_persistence_lag_ns",
                                                           "frame_accounting", "parts", "persistence_error") if k in m}
        res["session_manifest_keys"] = sorted(m)[:80]
    else:
        res["session_manifest"] = None
    res["pass"] = not any(res[k] for k in ("manifest_missing", "inconsistent", "sha_mismatch", "chain_breaks", "terminal_mismatch", "health_missing", "health_without_percentiles",
                                           "numbering_gaps"))
    for k in ("manifest_missing", "inconsistent", "sha_mismatch", "chain_breaks", "terminal_mismatch", "health_missing", "health_without_percentiles", "numbering_gaps", "time_overlaps"):
        res[k + "_count"] = len(res[k])
        res[k] = res[k][:20]
    out.write_text(json.dumps(res, indent=1, default=str))
    print(json.dumps({k: res[k] for k in res if k.endswith("_count") or k in ("parts", "wire_records", "pass")}))


if __name__ == "__main__":
    main()
