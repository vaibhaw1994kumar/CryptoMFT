"""Read-only on the 3 Dec recording (rec3v): rebuild the Binance and Bybit SOL books by EXCHANGE time from the last snapshot before each window, and print the top 3 levels per side every 0.5 s
and at each change of the touch within +-5 s of a failure time; plus the trades in +-1 s. Part 9 follow-up item 4. Usage: rec_books.py REC HH:MM:SS.fff [...]"""
import datetime, glob, gzip, json, sys
from decimal import Decimal as D
rec, times = sys.argv[1], sys.argv[2:]
day = datetime.datetime(2026, 12, 3, tzinfo=datetime.timezone.utc)
parts = []
for p in sorted(glob.glob(f"{rec}/part-*/live_part_manifest.json")):
    m = json.load(open(p)); parts.append((m["started_ts_ns"], m["closed_ts_ns"], p.rsplit("/", 1)[0]))
fmt = lambda n: datetime.datetime.utcfromtimestamp(n / 1e9).strftime("%H:%M:%S.%f")[:12]
VENUES = ("BINANCE", "BYBIT")
lv = lambda x: (D(str(x["price"])), D(str(x["quantity"]))) if isinstance(x, dict) else (D(str(x[0])), D(str(x[1])))
for T in times:
    hh, mm, ss = T.split(":"); t = int((day + datetime.timedelta(hours=int(hh), minutes=int(mm), seconds=float(ss))).timestamp() * 1e9)
    lo, hi = t - 5 * 10**9, t + 5 * 10**9
    # parts from 120 s before (to find snapshots) to the window's end, by receive span
    use = [d for s, c, d in parts if c >= lo - 120 * 10**9 and s <= hi + 10**9]
    evs = []
    for d in use:
        for l in gzip.open(f"{d}/canonical.jsonl.gz", "rt"):
            e = json.loads(l)
            if e.get("venue") in VENUES and e.get("event_type") in ("BOOK_SNAPSHOT", "BOOK_DELTA") and "SOL" in str(e.get("instrument_id")):
                evs.append(e)
        for l in gzip.open(f"{d}/trades.jsonl.gz", "rt"):
            e = json.loads(l)
            if e.get("venue") in VENUES and lo - 10**9 <= e.get("exchange_ts_ns", 0) <= hi:
                e["event_type"] = e.get("event_type") or "TRADE"; evs.append(e)
    evs.sort(key=lambda e: (e.get("exchange_ts_ns") or 0, e.get("sequence") or 0))
    books = {v: {"bids": {}, "asks": {}, "ready": False} for v in VENUES}
    print(f"===== {T} (exchange time; parts {len(use)})")
    last_top = {}; next_tick = lo; trade_agg = {}; last_trade_key = [None]
    def top(v):
        b = books[v]; bb = sorted(b["bids"].items(), reverse=True)[:3]; aa = sorted(b["asks"].items())[:3]
        return " ".join(f"{p}x{q}" for p, q in bb) + "  |  " + " ".join(f"{p}x{q}" for p, q in aa)
    for e in evs:
        ts = e.get("exchange_ts_ns") or 0
        v = e["venue"]
        if e["event_type"] == "BOOK_SNAPSHOT":
            books[v] = {"bids": dict(lv(x) for x in e["bids"]), "asks": dict(lv(x) for x in e["asks"]), "ready": True}
        elif e["event_type"] == "BOOK_DELTA":
            for side in ("bids", "asks"):
                for x in e.get(side) or []:
                    p, q = lv(x)
                    if q == 0: books[v][side].pop(p, None)
                    else: books[v][side][p] = q
        if lo <= ts <= hi:
            if e["event_type"] not in ("BOOK_SNAPSHOT", "BOOK_DELTA"):
                if abs(ts - t) <= 1.5 * 10**9:
                    k = (ts // 10**8, v, e.get("aggressor_side"))
                    agg = trade_agg.setdefault(k, {"q": D(0), "lo": None, "hi": None})
                    px = D(str(e.get("price"))); agg["q"] += D(str(e.get("quantity") or 0))
                    agg["lo"] = px if agg["lo"] is None else min(agg["lo"], px); agg["hi"] = px if agg["hi"] is None else max(agg["hi"], px)
                    if k != last_trade_key[0] and last_trade_key[0] is not None:
                        a = trade_agg[last_trade_key[0]]; kk = last_trade_key[0]
                        print(f"  {fmt(kk[0] * 10**8)} TRADES {kk[1]:8} aggr {kk[2]} {a['q']} @ {a['lo']}..{a['hi']}")
                    last_trade_key[0] = k
                continue
            if not books[v]["ready"]: continue
            tb = (max(books[v]["bids"]) if books[v]["bids"] else None, min(books[v]["asks"]) if books[v]["asks"] else None)
            if tb != last_top.get(v) or ts >= next_tick:
                if tb != last_top.get(v) and abs(ts - t) <= 1.5 * 10**9 or ts >= next_tick:
                    print(f"  {fmt(ts)} {v:8} {top(v)}")
                last_top[v] = tb
                if ts >= next_tick: next_tick = ts + 10**9
