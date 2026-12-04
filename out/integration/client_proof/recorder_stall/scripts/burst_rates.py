"""RECORDER STALL step 5 (owner 4 Dec): events per second at the trade-queue stalls (read-only; one small JSON).
Over the parts whose first row falls in the given UTC hours, per exchange-independent wall second:
  - ARRIVALS per venue and kind (book and trade frames, by their arrival stamp: receive_mono_ns + the part's mono->wall offset, as in stall_measure.py);
  - ROWS PROCESSED (every wire row, timed by the processing stamp of the last processing-stamped row at or before it: the recorder's drain rate);
  - the largest trade processing - arrival delay among the trades that ARRIVED in that second, per venue.
Reported: the seconds with the largest Binance trade delay, with arrivals and rows processed in that second and the 10 s before; per hour, the peak arrival rate and the peak rows/s.
usage: nice -n 19 python3 -I -B burst_rates.py SESSION_DIR OUT_JSON HOUR_UTC_EPOCH_HOURS... Standard library only."""
import gzip
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

BOOK = ("depth", "orderbook", "books")
TRADE = ("trade", "publicTrade")


def kind_of(ch):
    return "book" if ch.startswith(BOOK) else "trade" if ch.startswith(TRADE) else "other"


def rows(path):
    p = path.with_suffix(path.suffix + ".gz")
    p = p if p.exists() else path
    with (gzip.open(p, "rt") if p.suffix == ".gz" else p.open()) as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def main():
    session, out, hours = Path(sys.argv[1]), Path(sys.argv[2]), {int(h) for h in sys.argv[3:]}
    arr = defaultdict(lambda: defaultdict(int))        # second -> "venue.kind" -> arrivals
    proc = defaultdict(int)                             # second -> rows processed
    dmax = defaultdict(dict)                            # second -> venue -> max trade delay ms
    for part in sorted(session.glob("part-*")):
        try:
            man = json.loads((part / "live_part_manifest.json").read_text())
        except (OSError, ValueError):
            continue
        if man["started_ts_ns"] // 3_600_000_000_000 not in hours and man["closed_ts_ns"] // 3_600_000_000_000 not in hours:
            continue
        wire = list(rows(part / "wire.jsonl"))
        offs = [int(r["receive_ts_ns"]) - int(r["receive_mono_ns"]) for r in wire if r.get("receive_mono_ns") and kind_of(r.get("channel", "")) == "book"]
        if not offs:
            continue
        off = int(statistics.median(offs))
        last_proc = int(wire[0]["receive_ts_ns"])
        for r in wire:
            k, v, rx = kind_of(r.get("channel", "")), r.get("venue"), int(r["receive_ts_ns"])
            mono = r.get("receive_mono_ns")
            if k != "book":
                last_proc = rx
            proc[last_proc // 1_000_000_000] += 1
            if mono and k in ("book", "trade"):
                a = int(mono) + off
                s = a // 1_000_000_000
                arr[s][f"{v}.{k}"] += 1
                if k == "trade":
                    d = (rx - a) / 1e6
                    if d > dmax[s].get(v, -1):
                        dmax[s][v] = round(d, 1)
    secs = sorted(dmax, key=lambda s: -dmax[s].get("BINANCE", 0))
    worst, used = [], set()
    for s in secs:
        if any(abs(s - u) < 60 for u in used):
            continue
        used.add(s)
        window = range(s - 10, s + 1)
        worst.append({"second_utc": s, "binance_trade_max_delay_ms": dmax[s].get("BINANCE"), "other_venue_max_delay_ms": {v: d for v, d in dmax[s].items() if v != "BINANCE"},
                      "arrivals_per_s_last_10s": {k: round(sum(arr[t].get(k, 0) for t in window) / 11, 1) for k in sorted({k for t in window for k in arr[t]})},
                      "arrivals_total_per_s_last_10s": round(sum(sum(arr[t].values()) for t in window) / 11, 1),
                      "peak_arrivals_one_second_last_10s": max(sum(arr[t].values()) for t in window),
                      "rows_processed_per_s_last_10s": round(sum(proc[t] for t in window) / 11, 1)})
        if len(worst) >= 8:
            break
    per_hour = {}
    for s in arr:
        h = str(s // 3600)
        tot = sum(arr[s].values())
        ph = per_hour.setdefault(h, {"peak_arrivals_per_s": 0, "peak_rows_processed_per_s": 0, "seconds": 0})
        ph["seconds"] += 1
        ph["peak_arrivals_per_s"] = max(ph["peak_arrivals_per_s"], tot)
    for s, n in proc.items():
        h = str(s // 3600)
        if h in per_hour:
            per_hour[h]["peak_rows_processed_per_s"] = max(per_hour[h]["peak_rows_processed_per_s"], n)
    res = {"session": str(session), "hours": sorted(hours), "method": __doc__.split("\n\n")[0], "worst_binance_trade_delay_seconds": worst, "per_hour": per_hour}
    out.write_text(json.dumps(res, indent=1))
    print(json.dumps(per_hour))


if __name__ == "__main__":
    main()
