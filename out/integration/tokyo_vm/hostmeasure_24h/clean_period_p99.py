"""Run wrapper (analysis only, read-only): book receive-minus-event percentiles for the CLEAN periods of the 24 h hostmeasure capture on the production host (Tokyo VM).
Clean is defined by TIME, not by message delay (dropping only the late messages would cut the tail off by construction):
  pass 1 finds every window where a Binance book stream (bbo or book_events) ran more than 1 s late, as diag_feed_tail.py does;
  the union of those windows on both Binance book streams, each padded by PAD_S on both sides, is excluded for EVERY stream and venue (like for like);
  variant "wholesale" also excludes 23 Nov 13:50-15:10 UTC in one piece (the bad afternoon).
Pass 2 histograms local_ts - exchange_ts (ms, 0.01 ms bins up to 2,000 ms; above that exact values) for all / padded-exclusion / wholesale.
Reports minutes kept out of the capture, and p50 / p90 / p99 / p99.9 / max per stream. Aggregates only. The clock was chrony-synced all 24 h (offset p99 0.013 ms), so raw = corrected.
usage: python3 clean_period_p99.py CAPTURE_DIR [PAD_S]"""
import datetime, glob, gzip, json, os, sys

CAP = sys.argv[1]
PAD_S = float(sys.argv[2]) if len(sys.argv) > 2 else 60.0
BAD_PM = (datetime.datetime(2026, 11, 23, 13, 50, tzinfo=datetime.timezone.utc).timestamp(), datetime.datetime(2026, 11, 23, 15, 10, tzinfo=datetime.timezone.utc).timestamp())
STREAMS = [("binance", "bbo"), ("binance", "book_events"), ("bybit", "bbo"), ("bybit", "book_events")]
BIN_MS, TOP_MS = 0.01, 2000.0


def rows(venue, stream):
    files = sorted(glob.glob(f"{CAP}/{venue}/{stream}/**/*.jsonl*", recursive=True), key=os.path.basename)
    for f in files:
        with (gzip.open if f.endswith(".gz") else open)(f, "rt") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                ex, lo = r.get("exchange_ts"), r.get("local_ts")
                if ex is not None and lo is not None:
                    yield lo, lo - ex


# pass 1: late windows on the Binance book streams
late, first, last = [], None, None
for stream in ("bbo", "book_events"):
    cur = None
    for lo, d in rows("binance", stream):
        first = lo if first is None else min(first, lo)
        last = lo if last is None else max(last, lo)
        if d > 1.0:
            cur = [lo, lo] if cur is None else [cur[0], lo]
        elif cur is not None:
            late.append(cur); cur = None
    if cur is not None:
        late.append(cur)


def merge(spans):
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


padded = merge([[a - PAD_S, b + PAD_S] for a, b in late])
wholesale = merge(padded + [list(BAD_PM)])


def inside(spans, t):  # spans are few (tens); a linear scan with a moving index would be faster but this is enough
    for a, b in spans:
        if a <= t <= b:
            return True
        if a > t:
            return False
    return False


def excluded_minutes(spans):
    return round(sum(max(0.0, min(b, last) - max(a, first)) for a, b in spans) / 60.0, 1)


class Hist:
    def __init__(self):
        self.bins = [0] * int(TOP_MS / BIN_MS + 1)
        self.over, self.n, self.max = [], 0, None

    def add(self, ms):
        self.n += 1
        self.max = ms if self.max is None else max(self.max, ms)
        if ms < 0:
            self.over.append(ms)
        elif ms >= TOP_MS:
            self.over.append(ms)
        else:
            self.bins[int(ms / BIN_MS)] += 1

    def pct(self, q):
        if not self.n:
            return None
        k = int(q * (self.n - 1))
        neg = sorted(x for x in self.over if x < 0)
        if k < len(neg):
            return round(neg[k], 3)
        k -= len(neg)
        for i, c in enumerate(self.bins):
            if k < c:
                return round(i * BIN_MS, 2)
            k -= c
        high = sorted(x for x in self.over if x >= TOP_MS)
        return round(high[min(k, len(high) - 1)], 1)

    def report(self):
        return {"n": self.n, **{name: self.pct(q) for name, q in (("p50", .5), ("p90", .9), ("p99", .99), ("p99.9", .999))}, "max": None if self.max is None else round(self.max, 1)}


# pass 2
out = {"label": "MEASURED:hostmeasure clean-period (production host: Tokyo VM, owner-named 25 Nov)", "pad_s": PAD_S,
       "capture_minutes": round((last - first) / 60.0, 1),
       "late_windows_binance_book": len(late),
       "excluded": {"padded_windows": {"spans": len(padded), "minutes": excluded_minutes(padded)},
                    "wholesale": {"spans": len(wholesale), "minutes": excluded_minutes(wholesale), "includes": "23 Nov 13:50-15:10 UTC"}},
       "excluded_spans_utc": [[datetime.datetime.fromtimestamp(a, datetime.timezone.utc).strftime("%m-%d %H:%M:%S"), round((b - a) / 60.0, 1)] for a, b in wholesale],
       "streams": {}}
for k in ("padded_windows", "wholesale"):
    out["excluded"][k]["minutes_kept"] = round(out["capture_minutes"] - out["excluded"][k]["minutes"], 1)
for venue, stream in STREAMS:
    h = {"all": Hist(), "padded_windows": Hist(), "wholesale": Hist()}
    for lo, d in rows(venue, stream):
        ms = d * 1000.0
        h["all"].add(ms)
        if not inside(padded, lo):
            h["padded_windows"].add(ms)
        if not inside(wholesale, lo):
            h["wholesale"].add(ms)
    out["streams"][f"{venue}:{stream}"] = {k: v.report() for k, v in h.items()}
print(json.dumps(out, indent=1))
