"""Parity diagnosis step 9 (4 Dec), run wrapper, no reusable logic: paper vs each step 9 replay, matched by TIME (the parity report compares rows by position).
Signals within 1 / 5 / 30 s on the same venues; fills within 1 s on venue, side, quantity and price; evaluations and the clock note from the manifests. Aggregates only.
Usage: step9_match.py PAPER_DIR OUT_ROOT OUT_JSON"""
import json
import sys
from bisect import bisect_left
from pathlib import Path

paper, root, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])


def rows(p):
    return [json.loads(x) for x in open(p) if x.strip()] if p.exists() else []


def near(ts_list, t, w):
    i = bisect_left(ts_list, t - w)
    return i < len(ts_list) and ts_list[i] <= t + w


def sig_key(r):
    return (str(r.get("buy_venue")).lower(), str(r.get("sell_venue")).lower())


def match_signals(a, b, w):
    """How many of a have a signal of b with the same venues within w seconds."""
    by = {}
    for r in b:
        by.setdefault(sig_key(r), []).append(float(r["ts"]))
    for v in by.values():
        v.sort()
    return sum(1 for r in a if near(by.get(sig_key(r), []), float(r["ts"]), w))


def fill_key(r):
    return (str(r.get("venue")).upper(), str(r.get("side")).lower(), str(r.get("fill_quantity") or r.get("fill_qty") or r.get("qty")), str(r.get("fill_price") or r.get("price")))


def fill_ts(r):
    for k in ("ts", "fill_ts", "event_ts", "ts_ns"):
        if r.get(k) is not None:
            v = float(r[k])
            return v / 1e9 if v > 1e12 else v
    return None


ps, pf = rows(paper / "session_signals.jsonl"), rows(paper / "session_fills.jsonl")
pm = json.loads((paper / "session_manifest.json").read_text()) if (paper / "session_manifest.json").exists() else {}
t0 = min(float(r["ts"]) for r in ps) if ps else 0.0
report = {"label": "EXPLORATORY parity diagnosis step 9: stage E paper recording (3 Dec, 1 h, v1_19, 1 SOL, live public books, queue simulator); no P&L",
          "paper": {"signals": len(ps), "fills": len(pf), "evaluations": (pm.get("strategy_counters") or {}).get("evaluations"), "first_signal_ts": t0}, "replays": {}}
for name in ("clock_off", "clock_on"):
    d = root / name
    rs, rf = rows(d / "session_signals.jsonl"), rows(d / "session_fills.jsonl")
    m = json.loads((d / "session_manifest.json").read_text())
    notes = m.get("manifest", {}).get("config_notes") or {}
    pfk = [(fill_key(r), fill_ts(r)) for r in pf]
    rfk = [(fill_key(r), fill_ts(r)) for r in rf]
    fills_matched = sum(1 for k, t in pfk if any(k == k2 and t is not None and t2 is not None and abs(t - t2) <= 1.0 for k2, t2 in rfk))
    report["replays"][name] = {
        "signals": len(rs), "fills": len(rf), "evaluations": (m.get("strategy_counters") or {}).get("evaluations"),
        "strategy_counter_signals": (m.get("strategy_counters") or {}).get("signals"),
        "clock_note": {k: v for k, v in notes.items() if "monotonic" in k},
        "paper_signals_with_a_replay_signal": {f"{w}s": match_signals(ps, rs, w) for w in (1, 5, 30)},
        "replay_signals_with_a_paper_signal": {f"{w}s": match_signals(rs, ps, w) for w in (1, 5, 30)},
        "paper_first_signal_matched_1s": bool(ps) and match_signals(ps[:1], rs, 1.0) == 1,
        "replay_first_signal_offset_s": (min(float(r["ts"]) for r in rs) - t0) if rs else None,
        "paper_fills_matched_1s_venue_side_qty_price": fills_matched,
        "replay_fill_qty": [str(r.get("fill_quantity") or r.get("fill_qty") or r.get("qty")) for r in rf],
    }
report["paper"]["fill_qty"] = [str(r.get("fill_quantity") or r.get("fill_qty") or r.get("qty")) for r in pf]
out.write_text(json.dumps(report, indent=1, default=str))
print(json.dumps(report, indent=1, default=str))
