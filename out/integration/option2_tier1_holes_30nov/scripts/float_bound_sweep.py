"""B01 D2 sweep (in memory): over every touch 80.00..130.00 on a 0.01 grid, does the strategy's float band bound drop the on-grid level that the Decimal bound keeps?
Forms: C3 (arb_strategy.py:797, multiplication, 15 bps) and _tradeable_depth (arb_strategy.py:786-787, subtraction, 2 bps); bid (limit below the touch) and ask (above).
A level P is inside the float bound iff P >= limit (bid) / P <= limit (ask) (order_book.depth_within). Decimal: touch_slack_price (hedge_lifecycle.py:80)."""
from decimal import Decimal as D
import json, sys
out = {}
for name, bps, form in (("c3_15bps_mult", 15, "mult"), ("tradeable_2bps_sub", 2, "sub"), ("c3_5bps_mult", 5, "mult"), ("tradeable_15bps_sub(option2)", 15, "sub")):
    for side in ("bid", "ask"):
        n = drop = 0
        ex = []
        for k in range(8000, 13001):
            t = k / 100.0; td = D(k) / 100
            if form == "mult":
                fl = t * (1.0 - bps / 10_000.0) if side == "bid" else t * (1.0 + bps / 10_000.0)
            else:
                s = t * bps / 10_000.0; fl = t - s if side == "bid" else t + s
            dl = td - td * bps / 10_000 if side == "bid" else td + td * bps / 10_000
            g = (dl * 100).to_integral_value(rounding="ROUND_CEILING" if side == "bid" else "ROUND_FLOOR") / 100   # the outermost on-grid level the Decimal bound keeps
            if g != dl:
                continue                                         # the bound is off-grid: no level sits on it, nothing can differ
            n += 1
            inside = float(g) >= fl if side == "bid" else float(g) <= fl
            if not inside:
                drop += 1
                if len(ex) < 4: ex.append([str(td), repr(fl), str(g)])
        out[f"{name}:{side}"] = {"touches_with_bound_on_grid": n, "float_drops_the_level": drop, "examples(touch, float bound, level)": ex}
json.dump(out, sys.stdout, indent=1)
