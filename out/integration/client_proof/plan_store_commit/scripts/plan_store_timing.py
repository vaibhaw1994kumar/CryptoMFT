"""Owner 4 Dec, item 5: "Plan store (SQLite): how it commits and how long a commit takes on the loop." Measurement only; no core code changed.

capture OUT_JSON TEST_PATHS...  (run from crypto_MFT_arb_platform/ with PYTHONPATH=src)
    Wraps ParentPlanStore.save / save_stop (class attributes, in this process only) and runs the given pytest files, which drive the real OMS against a real store. Per call: total wall time
    (perf_counter_ns around the original method), the snapshot encode time (_plan_json timed again on the same plan, outside the total), snapshot and payload sizes, the event type. Writes
    aggregates plus a size list (no ids) for the replay.
replay SIZES_JSON DB_DIR OUT_JSON [N]
    Opens a NEW SQLite file in DB_DIR with the store's own settings (journal_mode=WAL, synchronous=FULL, same schema) and repeats N save-shaped transactions (SELECT version, UPSERT the plan
    row, INSERT the event row; payloads of the captured sizes, random text), timing each `with connection:` block. Then the same with synchronous=NORMAL, for comparison only (not a proposal).
    Standard library only, so it runs on the VM with any python3."""
import json, os, random, sqlite3, string, sys, time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS parent_plans (parent_id TEXT PRIMARY KEY, opportunity_id TEXT NOT NULL UNIQUE, state TEXT NOT NULL, version INTEGER NOT NULL, updated_ts_ns INTEGER NOT NULL, snapshot_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS session_stops (name TEXT PRIMARY KEY, active INTEGER NOT NULL, ts_ns INTEGER NOT NULL, payload_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS plan_events (event_ordinal INTEGER PRIMARY KEY AUTOINCREMENT, parent_id TEXT NOT NULL, version INTEGER NOT NULL, event_type TEXT NOT NULL, ts_ns INTEGER NOT NULL, payload_json TEXT NOT NULL, UNIQUE(parent_id, version));
"""


def pct(v):
    v = sorted(v)
    n = len(v)
    if not n:
        return None
    q = lambda x: round(v[int(x * (n - 1))], 1)
    return {"n": n, "p50": q(0.5), "p90": q(0.9), "p99": q(0.99), "max": round(v[-1], 1), "mean": round(sum(v) / n, 1)}


def capture(out, tests):
    import pytest
    from crypto_stat_arb import plan_store as ps
    rows, stops, per_plan, seqs = [], [], {}, {}
    orig_save, orig_stop = ps.ParentPlanStore.save, ps.ParentPlanStore.save_stop

    def save(self, plan, ts_ns, event_type, **payload):
        t0 = time.perf_counter_ns()
        r = orig_save(self, plan, ts_ns, event_type, **payload)
        total = time.perf_counter_ns() - t0
        t1 = time.perf_counter_ns()
        snap = ps._plan_json(plan)
        enc = time.perf_counter_ns() - t1
        pj = json.dumps(payload, default=ps.json_default, sort_keys=True, separators=(",", ":"))
        rows.append({"total_us": total / 1e3, "encode_us": enc / 1e3, "snapshot_bytes": len(snap), "payload_bytes": len(pj), "event_type": event_type})
        key = (id(self), plan.parent_id)
        per_plan[key] = per_plan.get(key, 0) + 1
        seqs.setdefault(key, []).append(event_type)
        return r

    def save_stop(self, name, active, ts_ns, payload):
        t0 = time.perf_counter_ns()
        r = orig_stop(self, name, active, ts_ns, payload)
        stops.append((time.perf_counter_ns() - t0) / 1e3)
        return r

    ps.ParentPlanStore.save, ps.ParentPlanStore.save_stop = save, save_stop
    code = pytest.main(["-q", "-p", "no:cacheprovider", *tests])
    by_type = {}
    for r in rows:
        by_type.setdefault(r["event_type"], []).append(r["total_us"])
    res = {"pytest_exit": int(code), "tests": tests, "saves": len(rows), "plans": len(per_plan),
           "saves_per_plan": pct(list(per_plan.values())),
           "save_total_us": pct([r["total_us"] for r in rows]), "snapshot_encode_us": pct([r["encode_us"] for r in rows]),
           "sql_commit_us_est": pct([max(0.0, r["total_us"] - r["encode_us"]) for r in rows]),
           "snapshot_bytes": pct([r["snapshot_bytes"] for r in rows]), "payload_bytes": pct([r["payload_bytes"] for r in rows]),
           "save_total_us_by_event_type": {k: pct(v) for k, v in sorted(by_type.items())}, "save_stop_us": pct(stops),
           "sizes": [[r["snapshot_bytes"], r["payload_bytes"]] for r in rows],
           "sequences_by_type": sorted({" > ".join(v) for v in seqs.values()})}
    Path(out).write_text(json.dumps(res, indent=1))
    print(json.dumps({k: v for k, v in res.items() if k not in ("sizes", "sequences_by_type")}, indent=1))


def replay(sizes_json, db_dir, out, n=2000):
    sizes = json.loads(Path(sizes_json).read_text())["sizes"]
    rnd = random.Random(7)
    text = lambda k: "".join(rnd.choices(string.ascii_letters, k=k))
    res = {"n": n, "host": os.uname().nodename.split(".")[0][:3] + "..", "sqlite": sqlite3.sqlite_version, "python": sys.version.split()[0]}
    for sync in ("FULL", "NORMAL"):
        path = Path(db_dir) / f"plan_store_bench_{sync.lower()}.sqlite"
        for p in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
            if p.exists():
                p.unlink()
        con = sqlite3.connect(path)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute(f"PRAGMA synchronous={sync}")
        con.executescript(SCHEMA)
        con.commit()
        times, plans = [], 0
        version = {}
        for i in range(n):
            snap_b, pay_b = sizes[i % len(sizes)]
            pid = f"p{i // 12}"                 # about a dozen saves per plan
            snap, pay = text(snap_b), text(pay_b)
            t0 = time.perf_counter_ns()
            with con:
                cur = con.execute("SELECT version FROM parent_plans WHERE parent_id = ?", (pid,)).fetchone()
                v = (int(cur[0]) if cur else 0) + 1
                con.execute("INSERT INTO parent_plans(parent_id, opportunity_id, state, version, updated_ts_ns, snapshot_json) VALUES (?, ?, ?, ?, ?, ?) "
                            "ON CONFLICT(parent_id) DO UPDATE SET state=excluded.state, version=excluded.version, updated_ts_ns=excluded.updated_ts_ns, snapshot_json=excluded.snapshot_json",
                            (pid, "o" + pid, "DISPATCHED", v, i, snap))
                con.execute("INSERT INTO plan_events(parent_id, version, event_type, ts_ns, payload_json) VALUES (?, ?, ?, ?, ?)", (pid, v, "BENCH", i, pay))
            times.append((time.perf_counter_ns() - t0) / 1e3)
        con.close()
        res[f"commit_us_synchronous_{sync}"] = pct(times)
        res[f"over_1ms_{sync}"] = sum(t > 1000 for t in times)
        res[f"over_10ms_{sync}"] = sum(t > 10000 for t in times)
        for p in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
            if p.exists():
                p.unlink()
    Path(out).write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    if sys.argv[1] == "capture":
        capture(sys.argv[2], sys.argv[3:])
    else:
        replay(sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5]) if len(sys.argv) > 5 else 2000)
