"""Optimal-execution note of 8 Dec, S3 venue-down stress (pre-registration dated note of 8 Dec): place the outage windows from the no-fault twap run. A run wrapper's helper: records only.

Rule (fixed before any S3 run): four 60 s Binance gateway outages, each starting 1 s before the first Binance order at or after the parent's open + 600, 1500, 2400 and 3300 s.
The order's time is its first CHILD_REPORT_OBSERVED row (send plus the simulated one-way delay, a few ms); the 1 s lead puts the send inside the window.
Usage: python3 outages_s3.py TWAP_RUN_DIR OUT_JSON   (host seconds; the JSON holds the --set value for hedge_faults.outages, no spaces)
"""
import gzip
import json
import os
import sys

OFFSETS_S = (600, 1500, 2400, 3300)
LEAD_S, LENGTH_S = 1.0, 60.0


def rows(path):
    if os.path.exists(path + ".gz"):
        path += ".gz"
    with (gzip.open(path, "rt") if path.endswith(".gz") else open(path)) as f:
        for line in f:
            yield json.loads(line)


def main(run, out):
    ev = list(rows(os.path.join(run, "routing_events.jsonl")))
    opened = next(int(x["ts_ns"]) / 1e9 for x in ev if x.get("event_type") == "PARENT_OPENED")
    first = {}
    for x in ev:
        if x.get("event_type") == "CHILD_REPORT_OBSERVED" and str(x.get("venue")).upper() == "BINANCE":
            oid = x.get("order_id") or x.get("client_order_id")
            first.setdefault(oid, int(x["ts_ns"]) / 1e9)
    sent = sorted(first.values())
    windows = []
    for off in OFFSETS_S:
        t = next((s for s in sent if s >= opened + off), None)
        if t is not None:
            windows.append([round(t - LEAD_S, 6), round(t - LEAD_S + LENGTH_S, 6)])
    doc = {"rule": __doc__.split("\n\n")[1].strip(), "source_run": os.path.basename(run.rstrip("/")), "parent_opened": opened, "windows": windows,
           "set_value": json.dumps([{"venue": "binance", "start_ts": a, "end_ts": b, "kind": "gateway"} for a, b in windows]).replace(" ", "")}
    with open(out, "x") as f:
        json.dump(doc, f, indent=1)
    print(out, len(windows), "windows")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
