"""Part 2 step 0 (read-only): which limit set each quote's size in the F02 SOL size ladder (series i, v1_17, 29 Oct capture).
Reads only existing run outputs under out/integration/phase2/f02/ladder/; writes JSON to stdout. No replay.

What each signal record holds (session_signals.jsonl): qty (final size), estimate.edge_size_base (= _entry_quote_qty = min(hedge depth in band, inventory room, clip),
computed BEFORE the participation cut), price, side. clip = min(max_position_base (the rung's --size), max_clip_notional 25000 / price).
  qty < edge_size_base               -> participation (the only cut applied after _entry_quote_qty; arb_strategy.py:1197-1198, 1363-1364)
  qty == edge_size_base == clip      -> clip (a tie with depth or inventory cannot be excluded)
  qty == edge_size_base < clip       -> hedge depth OR inventory (or close cap): the record cannot tell them apart.
Partial split of the last class (APPROXIMATE): maker_observations.jsonl 'maker_place' carries the hedge venue's TOUCH size at placement (not at decision, about one latency later).
Depth in the 2 bps band >= touch size, so the depth cap >= depth_utilisation x touch size. If edge_size_base < 0.5 x touch size, depth was not binding -> inventory / close cap.
"""
import json, sys, collections
from pathlib import Path

L = Path("/Users/vaibhav/Documents/Newproject/out/integration/phase2/f02/ladder")
SIZES = {"i_01k": 10.2, "i_05k": 51.0, "i_10k": 102.0, "i_20k": 204.1, "i_30k": 306.1, "i_50k": 510.2}
CLIP_NOTIONAL, UTIL = 25000.0, 0.5
out = {}
for name, size in SIZES.items():
    sigs = [json.loads(l) for l in open(L / name / "session_signals.jsonl")]
    places = {}
    for l in open(L / name / "maker_observations.jsonl"):
        r = json.loads(l)
        if r.get("obs") == "maker_place":
            places.setdefault(r["intent_id"].split("-")[0], r)
    c = collections.Counter()
    for i, r in enumerate(sigs, 1):
        e = r["estimate"]
        q, base = r["qty"], e["edge_size_base"]
        px = r["buy_price"] if e["side"] == "bid" else r["sell_price"]
        clip = min(size, CLIP_NOTIONAL / px)
        if q < base - 1e-9:
            c["participation"] += 1
        elif abs(q - clip) < 1e-6:
            c["clip_or_tie"] += 1
        else:
            p = places.get(f"sig{i}")
            if p is None or abs(p["size"] - q) > 0.1 or abs(p["ts"] - r["ts"]) > 1.0:
                c["depth_or_inventory_unmatched"] += 1
                continue
            hv = r["sell_venue"] if e["side"] == "bid" else r["buy_venue"]
            touch_size = p["touch"][hv]["bid_size" if e["side"] == "bid" else "ask_size"]
            if base < UTIL * touch_size - 1e-9:
                c["inventory_or_close_cap(depth_excluded_approx)"] += 1
            else:
                c["depth_or_inventory_unresolved"] += 1
    out[name] = {"signals": len(sigs), **dict(c)}
json.dump(out, sys.stdout, indent=1)
