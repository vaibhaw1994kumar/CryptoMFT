# POST-HOC diagnostic (12-13 Dec, after the N6 verdict; decides nothing): how much of each arm's cost is the hour's price move
import json, numpy as np, sys
from new_backtest import impact_prep as P
B = sys.argv[1]
days = ("2026-10-29", "2026-10-30", "2026-12-02", "2026-12-03", "2026-12-07")
T = {d: P.n6_load_tape(f"{B}/tape_{d}.npz") for d in days}
c = dict(qty=735.0, horizon_s=3600.0, tick=0.01, delay_s=0.0059, maker_bps=0.0, taker_bps=3.0, side="buy", episode_step_s=600.0)
fit = [T[d] for d in days[:3]]; A = (-1, 0, 1, 2, 5)
tab = P.s4_learnt_table(fit, steps=8, inv_levels=4, actions=A, shrink_k=20.0, censor_gap_s=5.0, cost_unit="ticks", log=lambda *a: None, **c)
f = P.s4_formula_inputs(fit, qty=735.0, horizon_s=3600.0, steps=8, side="buy", episode_step_s=600.0, censor_gap_s=5.0, T0_s=3600.0)
fo = {"eta0": f["eta0"], "sigma0": f["sigma0"], "T0_s": 3600.0, "lot": 0.1, "min_notional": 5.0, "delta": 1.0}
ref = json.load(open(f"{B}/n6_result.json"))["configs"][0]["summary"]; out = {"label": "POST-HOC, EXPLORATORY; decides nothing", "by_day": {}}
for d in days:
    t = T[d]; mid = (t["bid_px"][:, 0] + t["ask_px"][:, 0]) / 2
    at = lambda x: mid[np.searchsorted(t["t"], x, side="right") - 1]
    ev = P.s4_evaluate(t, tab, steps=8, inv_levels=4, constant_actions=A, censor_gap_s=5.0, embargo_s=3600.0 if d == "2026-12-03" else 0.0, formula=fo, **c)
    assert abs(np.mean([r["cost_bps"] for r in ev["table"]]) - ref[d]["table"]["shortfall_mean_bps"]) < 1e-9
    t0 = np.array([r["t0"] for r in ev["table"]]); m = (np.array([at(x + 3600) for x in t0]) / np.array([at(x) for x in t0]) - 1) * 1e4
    # the even schedule's own mid: what a frictionless buyer spread evenly over the 8 decision times pays against arrival
    even = np.array([np.mean([at(x + 450 * k) for k in range(8)]) / at(x) - 1 for x in t0]) * 1e4
    r = {"episodes": len(t0), "day_open_to_close_bps": float((mid[-1] / mid[0] - 1) * 1e4), "hour_move_mean_bps": float(m.mean()), "hours_falling_share": float((m < 0).mean()), "even_schedule_mid_move_bps": float(even.mean()), "arms": {}}
    for a in ("table", "twap_offline", "formula", "sweep"):
        y = np.array([x["cost_bps"] for x in ev[a]]); b, i = np.polyfit(m, y, 1)
        r["arms"][a] = {"mean": float(y.mean()), "slope_on_hour_move": float(b), "cost_at_zero_move": float(i), "falling_hours": float(y[m < 0].mean()), "rising_hours": float(y[m >= 0].mean()), "cost_minus_even_schedule_mid": float((y - even).mean())}
    out["by_day"][d] = r
    print(d, {k: round(v, 2) for k, v in r.items() if k != "arms"})
    for a, v in r["arms"].items(): print("   ", a, {k: round(x, 2) for k, x in v.items()})
json.dump(out, open(f"{B}/n6_posthoc_price_move.json", "x"), indent=1)
