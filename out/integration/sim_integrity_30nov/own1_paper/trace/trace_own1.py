"""OWN-1 trace (owner 6 Dec: "Yes, trace it"): why did 0 of 6,384,631 decisions on 29 Oct (v1_20, OWN-1 on) read a non-zero withheld depth? A SHORT-LIVED RUN WRAPPER (no logic for src/):
it wraps, OBSERVE ONLY, three methods of the core DeterministicVenueAdapter and the truth-book copier, then runs out/integration/day1/run_day.py unchanged.
  _consume(book, side, takes)  a hedge's walk records takes: which book it walked (a throwaway truth copy under hedge_arrival_book truth?), that book's (snapshots, resyncs) marker, the levels.
  withheld(book, side)         OWN-1's pure query (on a cache miss of own_take_decision_books): BEFORE it runs, each take on that side is classified by today's 'reflected' rule against THIS book:
                               marker_mismatch (the stored marker differs from this book's (snapshots, resyncs): every take released at once), level_absent, shrunk_out (published - current >= taken),
                               partly_kept, kept. The query's own result (empty or not) is counted too.
  _refresh(book)               the adapter's real release (before each walk / availability read): which takes it dropped, and why (marker change or level).
Nothing is changed: every wrapper calls the original with the same arguments and returns its result; the classification only reads state. usage:
python3.12 -I trace_own1.py OUT_JSON SRC -- <run_day.py arguments>"""
import collections, json, runpy, sys, time
out_json, src = sys.argv[1], sys.argv[2]
args = sys.argv[sys.argv.index("--") + 1:]
runner = "out/integration/day1/run_day.py"
sys.path.insert(0, src)
from crypto_stat_arb import execution as ex                       # noqa: E402
from crypto_stat_arb.simulation import order_book as ob, queue_adapter as qa   # noqa: E402

D0 = ex.Decimal("0")
N_EXAMPLES = 40
counts = collections.Counter()
read_class = collections.Counter()           # per (venue, class): one count per take per query
first_read = collections.Counter()           # per class: the FIRST query that saw a take after it was recorded
release_why = collections.Counter()          # the adapter's real releases, per (venue, why, walk-book kind)
query_markers = collections.Counter()        # (venue, snapshots, resyncs) of the books the query read
walk_markers = collections.Counter()         # (venue, kind, snapshots, resyncs) of the books the walks used
stored_markers = collections.Counter()       # (venue, stored marker) at query time
examples = []                                # the first N takes, with their first query and their real release
live = {}                                    # (venue, key) -> the example record of the take now kept (or None past N)
recent_truth = collections.deque(maxlen=8)   # the last truth copies (strong refs, so `is` checks stay valid)


def kind(book):
    return "truth_copy" if any(b is book for b in recent_truth) else "session_book"


def marker(book):
    return (book.stats.snapshots, book.stats.resyncs)


def classify(adapter, book, key):
    """Today's 'reflected' rule on `book` for ONE take, read only (the same tests _refresh_reflected runs)."""
    stored = adapter._book_marker.get(book.instrument_id)
    if stored != marker(book) and adapter.release_withheld_on_snapshot:
        return "marker_mismatch"
    taken, published = adapter._consumed[key]
    levels = book.asks if key[1] == ex.Side.BUY else book.bids
    current = levels.get(key[2], D0)
    if current <= 0:
        return "level_absent"
    if current < published:
        return "shrunk_out" if taken - (published - current) <= 0 else "partly_kept"
    return "kept"


_copy = ob.core_book_from_float
def copy_tagged(*a, **k):
    b = _copy(*a, **k)
    recent_truth.append(b)
    counts["truth_copies"] += 1
    return b
ob.core_book_from_float = copy_tagged
qa.core_book_from_float = copy_tagged

_consume = ex.DeterministicVenueAdapter._consume
def consume(self, book, side, takes):
    if self.consume_liquidity and takes:
        kd, mk = kind(book), marker(book)
        counts["walks_with_takes"] += 1
        counts[f"take_levels:{self.venue}"] += len(takes)
        walk_markers[(self.venue, kd) + mk] += 1
        levels = book.asks if side == ex.Side.BUY else book.bids
        for price, take in takes:
            key = (book.instrument_id, side, price)
            rec = None
            if len(examples) < N_EXAMPLES:
                rec = {"venue": self.venue, "side": str(side), "price": str(price), "qty": str(take), "published": str(levels.get(price, D0)), "walk_book": kd, "walk_marker": list(mk),
                       "walk_exchange_ts_ns": getattr(book, "last_exchange_ts_ns", None), "first_query": None, "real_release": None, "queries_seen": 0}
                examples.append(rec)
            live[(self.venue, key)] = {"rec": rec, "first": None}
    return _consume(self, book, side, takes)
ex.DeterministicVenueAdapter._consume = consume

_withheld = ex.DeterministicVenueAdapter.withheld
def withheld(self, book, side):
    keys = [k for k in self._consumed if k[0] == book.instrument_id and k[1] == side] if self.consume_liquidity else []
    counts["queries"] += 1
    if keys:
        counts["queries_with_takes"] += 1
        query_markers[(self.venue,) + marker(book)] += 1
        stored_markers[(self.venue, str(self._book_marker.get(book.instrument_id)), kind(book))] += 1
        for k in keys:
            c = classify(self, book, k)
            read_class[(self.venue, c)] += 1
            entry = live.get((self.venue, k))
            if entry is None:
                continue
            rec = entry["rec"]
            if rec is not None:
                rec["queries_seen"] += 1
            if entry["first"] is None:
                entry["first"] = c
                first_read[c] += 1
                if rec is not None:
                    rec["first_query"] = {"class": c, "query_book": kind(book), "query_marker": list(marker(book)), "stored_marker": list(self._book_marker.get(book.instrument_id) or ()),
                                          "current_level": str((book.asks if k[1] == ex.Side.BUY else book.bids).get(k[2], D0)), "taken_published": [str(x) for x in self._consumed[k]],
                                          "query_exchange_ts_ns": getattr(book, "last_exchange_ts_ns", None)}
    out = _withheld(self, book, side)
    if keys:
        counts["queries_with_takes_nonempty" if out else "queries_with_takes_empty"] += 1
    return out
ex.DeterministicVenueAdapter.withheld = withheld

_refresh = ex.DeterministicVenueAdapter._refresh
def refresh(self, book):
    inst = book.instrument_id
    before = {k: list(v) for k, v in self._consumed.items() if k[0] == inst}
    why = {k: classify(self, book, k) for k in before} if before else {}
    kd = kind(book)
    r = _refresh(self, book)
    if before:
        counts["refreshes_with_takes"] += 1
        for k in before:
            gone = k not in self._consumed
            w = why[k] if gone else ("reduced" if self._consumed[k][0] < before[k][0] else "kept")
            release_why[(self.venue, w, kd)] += 1
            entry = live.get((self.venue, k))
            if gone and entry is not None:
                if entry["first"] is None:
                    first_read["released_before_any_query"] += 1
                if entry["rec"] is not None:
                    entry["rec"]["real_release"] = {"why": w, "book": kd, "book_marker": list(marker(book)), "exchange_ts_ns": getattr(book, "last_exchange_ts_ns", None)}
                live.pop((self.venue, k), None)
    return r
ex.DeterministicVenueAdapter._refresh = refresh

t0 = time.time()
sys.argv = [runner, *args, "--src", src]
code = 0
try:
    runpy.run_path(runner, run_name="__main__")
except SystemExit as e:
    code = e.code
s = lambda c: {"|".join(map(str, k)): v for k, v in sorted(c.items(), key=lambda kv: -kv[1])}
json.dump({"exit": code, "wall_s": round(time.time() - t0, 1), "args": args, "src": src, "counts": dict(counts), "query_read_class_per_take": s(read_class),
           "first_query_class": dict(first_read), "real_release_why": s(release_why), "query_book_markers": s(query_markers), "walk_book_markers": s(walk_markers),
           "stored_marker_at_query": s(stored_markers), "takes_still_kept_at_end": len(live), "examples": examples}, open(out_json, "w"), indent=1)
print(json.dumps({"counts": dict(counts), "first_query_class": dict(first_read), "real_release_why": s(release_why)}))
