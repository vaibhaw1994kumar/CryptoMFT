"""Step 8b (build instructions of 7 Dec): read-only summary of the six-window runs. Aggregates only; no order id, no row is copied out. A run wrapper: it reads what the runs wrote
(the parent's PARENT_ENDED / PARENT_EXPIRED rows, the fills, the pair economics) and does arithmetic over them, plus a bootstrap over windows of the difference arm minus fixed pair.
Per run: completion % (the parent's confirmed fills / its target), cost per completed unit (the mean pair net bps, sign: + = we gain, - = it costs), p95 cost (the 5th percentile of
pair net bps, i.e. the worst 5%), residual time (the p95 unhedged interval of a pair, s), maker share (maker fill base / all fill base on the maker venue's parent side).
Since 8 Dec (optimal-execution note, S3 pre-registration speed_s3/S3_PREREGISTRATION.md) also, per run: arrival cost per completed unit, fees in (each fill of the parent's plans against its
venue's mid at PARENT_OPENED, arrival_mids; older runs: the one mid, flagged), the fee apart, time-weighted unhedged quantity over the parent's life, deadline miss.
Since 8 Dec (S2, the shadow measurement): per run, the speed controller's records on PARENT_SLICE (adaptive_record): status and fallback reasons, kappa*tau quantiles, the share of
decisions where the adaptive child differs from the fixed one by more than a lot, the Spearman correlation of the rate multiplier (adaptive child / fixed child) with sigma and with
book depth (the linear-book density), and an id-free hash of the records (the decision hash, for the run-twice check).
Usage: python summarize.py <out.json> [--baseline ARM] <run folder> [<run folder> ...]   (folders named out_<day>_<window>_<arm>; baseline default fixed; every other arm is compared to it)"""
import gzip
import hashlib
import json
import random
import statistics
import sys
from pathlib import Path


def rows(p):
    p = Path(p)
    if not p.exists():
        p = Path(str(p) + ".gz")
    if not p.exists():
        return []
    op = gzip.open if p.suffix == ".gz" else open
    with op(p, "rt") as f:
        return [json.loads(line) for line in f if line.strip()]


def _no_ids(x):
    if isinstance(x, dict):
        return {k: _no_ids(v) for k, v in sorted(x.items()) if not (k.endswith("_id") or k == "id" or k.endswith("_ids"))}
    if isinstance(x, list):
        return [_no_ids(v) for v in x]
    return x


def id_free_hash(rs):
    """sha256 of the rows with every *_id / id key removed (ledger ids shift when a shadow adds rows); equal hashes = the same decisions or orders."""
    h = hashlib.sha256()
    for r in rs:
        h.update(json.dumps(_no_ids(r), sort_keys=True, default=str).encode())
    return h.hexdigest()[:16]


def residual_path(fills, end_s=None, lot=0.01):
    """The net base position over both venues after each fill (buy +, sell -): the largest |net| and the longest stretch with |net| of one lot or more, in s
    (a stretch still open at the end is counted to end_s, the run's last routing event, else the last fill; dust below one lot is the dust-carry rule's, not counted)."""
    net, worst, open_since, longest = 0.0, 0.0, None, 0.0
    for f in sorted(fills, key=lambda f: int(f["ts_ns"])):
        q = float(f["fill_quantity"]) * (1.0 if str(f["side"]).upper().endswith("BUY") else -1.0)
        net += q
        t = int(f["ts_ns"]) / 1e9
        worst = max(worst, abs(net))
        if abs(net) >= lot - 1e-9:
            open_since = t if open_since is None else open_since
        elif open_since is not None:
            longest, open_since = max(longest, t - open_since), None
    if open_since is not None:
        longest = max(longest, (end_s if end_s is not None else t) - open_since)
    return {"max_abs_residual_base": round(worst, 6), "longest_residual_lot_or_more_s": round(longest, 3), "residual_open_at_end": open_since is not None, "net_at_end_base": round(net, 6)}


def after_breaker_trip(d, ev, fills):
    """Owner 8 Dec ("Yes, hold them"): what the desk parent did after the breaker's first trip (None when it never tripped). Slices sent (by tactic) and held (BREAKER_HOLD rows), hold-end
    rows, and the parent's own (PRIMARY) fill base after the trip, split by whether its order was first sent before or after the trip. Counts and sums only."""
    p = Path(d) / "session_limits_and_stops.json"
    trips = ((json.load(open(p)).get("stop_quoting") or {}).get("breaker") or {}).get("trips") if p.exists() else None
    if not trips:
        return None
    t = int(float(trips[0]["ts"]) * 1e9)
    sl = [r for r in ev if r.get("event_type") == "PARENT_SLICE" and int(r["ts_ns"]) >= t]
    sent = {}
    for r in sl:
        if r.get("sent"):
            sent[r.get("tactic", "")] = sent.get(r.get("tactic", ""), 0) + 1
    first_sent = lambda f: min((int(u["event_ts_ns"]) for u in (f.get("order") or {}).get("state_updates") or [] if u.get("state") == "SENT"), default=int(f["ts_ns"]))
    prim = [f for f in fills if int(f["ts_ns"]) >= t and (f.get("order") or {}).get("order_role") == "PRIMARY"]
    return {"trip_cause": trips[0].get("cause"), "trip_s_after_parent_open": next((round((t - int(r["ts_ns"])) / 1e9, 3) for r in ev if r.get("event_type") == "PARENT_OPENED"), None), "slices_sent_after_trip": sent,
            "slices_held_rows": sum(1 for r in sl if r.get("why") == "BREAKER_HOLD"), "hold_end_rows": sum(1 for r in ev if r.get("event_type") == "PARENT_BREAKER_HOLD_END"),
            "primary_fill_base_after_trip_order_sent_before": round(sum(float(f["fill_quantity"]) for f in prim if first_sent(f) < t), 6),
            "primary_fill_base_after_trip_order_sent_after": round(sum(float(f["fill_quantity"]) for f in prim if first_sent(f) >= t), 6)}


def arrival_cost(fills, opened, lot=0.01):
    """S3 primary measure: the parent's fills (opportunity sor-*: its children, their hedges and unwinds) against each venue's mid at PARENT_OPENED, fees in, per completed notional of the
    parent leg (PRIMARY fills at their venue's arrival mid). Sign: + = a cost. bps."""
    mids = {str(v).upper(): float(m) for v, m in (opened.get("arrival_mids") or {}).items()}
    one_mid = not mids
    par = [f for f in fills if str(f.get("opportunity_id") or (f.get("order") or {}).get("opportunity_id") or "").startswith("sor-")]
    if not par or (one_mid and opened.get("mid") is None):
        return {"status": "missing", "reason": "no parent fills" if not par else "no arrival mid"}
    mid_of = lambda v: float(opened["mid"]) if one_mid else mids.get(str(v).upper())
    slip = fee = done = 0.0
    for f in par:
        m = mid_of(f["venue"])
        if m is None:
            return {"status": "missing", "reason": f"no arrival mid for {f['venue']}"}
        q, px = float(f["fill_quantity"]), float(f["fill_price"])
        sgn = 1.0 if str(f["side"]).upper().endswith("BUY") else -1.0
        slip += sgn * (px - m) * q
        fee += float(f.get("fee") or 0.0)
        if (f.get("order") or {}).get("order_role") == "PRIMARY":
            done += q * m
    if done <= 0:
        return {"status": "missing", "reason": "no completed parent leg"}
    return {"status": "ok", "benchmark": "one mid at PARENT_OPENED (older run, no arrival_mids)" if one_mid else "each venue's mid at PARENT_OPENED",
            "cost_bps_fees_in": (slip + fee) / done * 1e4, "impact_bps": slip / done * 1e4, "fee_bps": fee / done * 1e4, "fee_usd": fee, "completed_notional_usd": done, "parent_fills": len(par)}


def unhedged_time_weighted(fills, t0, t1):
    """S3 guard 3: the integral of |net base over both venues| dt over [t0, t1] (the parent's life), divided by t1 - t0. Base units."""
    if t0 is None or t1 is None or t1 <= t0:
        return None
    net, last, area = 0.0, t0, 0.0
    for f in sorted(fills, key=lambda f: int(f["ts_ns"])):
        t = int(f["ts_ns"]) / 1e9
        if t > t1:
            break
        if t > t0:
            area += abs(net) * (t - last)
            last = t
        net += float(f["fill_quantity"]) * (1.0 if str(f["side"]).upper().endswith("BUY") else -1.0)
    area += abs(net) * (t1 - max(last, t0))
    return area / (t1 - t0)


def _rank(v):
    o = sorted(range(len(v)), key=lambda i: v[i])
    r = [0.0] * len(v)
    i = 0
    while i < len(o):
        j = i
        while j + 1 < len(o) and v[o[j + 1]] == v[o[i]]:
            j += 1
        for k in range(i, j + 1):
            r[o[k]] = (i + j) / 2.0
        i = j + 1
    return r


def spearman(x, y):
    """Rank correlation (ties averaged); None below 5 pairs or with no spread."""
    pairs = [(a, b) for a, b in zip(x, y) if isinstance(a, (int, float)) and isinstance(b, (int, float))]
    if len(pairs) < 5:
        return None
    rx, ry = _rank([a for a, _ in pairs]), _rank([b for _, b in pairs])
    mx, my = statistics.mean(rx), statistics.mean(ry)
    sx, sy = sum((a - mx) ** 2 for a in rx) ** 0.5, sum((b - my) ** 2 for b in ry) ** 0.5
    return None if sx == 0 or sy == 0 else sum((a - mx) * (b - my) for a, b in zip(rx, ry)) / (sx * sy)


def adaptive_record(ev):
    """S2: the speed controller's records (PARENT_SLICE adaptive, shadow or enforce). None when the run has none. The rate multiplier is child / fixed_child (the fixed child is the
    schedule's due quantity at the same decision, so time left is controlled for); depth is eta_book's density (units per price), sigma the record's own. Model signs: + and +."""
    ad = [r["adaptive"] for r in ev if r.get("event_type") == "PARENT_SLICE" and isinstance(r.get("adaptive"), dict)]
    if not ad:
        return None
    ok = [a for a in ad if a.get("status") == "ok"]
    q = lambda v, p: (sorted(v)[max(0, -(-p * len(v) // 100) - 1)] if v else None)
    kt = [a["kappa_tau"] for a in ok if isinstance(a.get("kappa_tau"), (int, float))]
    mult = [(a["child"] / a["fixed_child"]) if isinstance(a.get("child"), (int, float)) and a.get("fixed_child") else None for a in ok]
    dens = [((a.get("eta_book") or {}).get("density_units_per_price")) for a in ok]
    reasons = {}
    for a in ad:
        if a.get("status") != "ok":
            k = str(a.get("reason") or a.get("status"))[:80]
            reasons[k] = reasons.get(k, 0) + 1
    clamp = sum(1 for a in ok if any(str(n).startswith("clamped") for n in a.get("notes") or []))          # the clamp at kappa_tau_max (venue_selector.adaptive_child's note)
    held = sum(1 for a in ok if any(str(n).startswith("held") for n in a.get("notes") or []))
    free = [a for a in ok if not any(str(n).startswith(("held", "clamped")) for n in a.get("notes") or [])]
    return {"records": len(ad), "ok": len(ok), "fallback_share": (len(ad) - len(ok)) / len(ad), "fallback_reasons": reasons,
            "enforced": sum(1 for a in ad if a.get("enforced")), "ok_rows_at_the_clamp": clamp, "ok_rows_held_in_the_change_band": held,
            "kappa_tau": {"n": len(kt), "p5": q(kt, 5), "p50": q(kt, 50), "p95": q(kt, 95), "max": max(kt) if kt else None},
            "differs_by_more_than_a_lot_share": (sum(1 for a in ok if a.get("differs_by_more_than_a_lot")) / len(ok)) if ok else None,
            "rate_multiplier": {"p5": q([m for m in mult if m is not None], 5), "p50": q([m for m in mult if m is not None], 50), "p95": q([m for m in mult if m is not None], 95)},
            "spearman_rate_vs_sigma": spearman(mult, [a.get("sigma") for a in ok]), "spearman_rate_vs_depth": spearman(mult, dens),
            # the model's own check (advisor 8 Dec): kappa = sqrt(lambda sigma^2 / eta) rises with sigma and with depth by construction, on rows neither held in the change band nor clamped
            # (a held row carries the previous kappa); the child-ratio version above also moves with the schedule, lot rounding, the minimum child and the last slice
            "spearman_kappa_vs_sigma_free_rows": spearman([a.get("kappa") for a in free], [a.get("sigma") for a in free]),
            "spearman_kappa_vs_depth_free_rows": spearman([a.get("kappa") for a in free], [((a.get("eta_book") or {}).get("density_units_per_price")) for a in free]),
            "free_rows": len(free), "distinct_sigma_values": len({a.get("sigma") for a in ok}), "distinct_depth_values": len({d for d in dens if d is not None}),
            "sigma_p50": q([a["sigma"] for a in ok if isinstance(a.get("sigma"), (int, float))], 50), "eta_used_p50": q([a["eta_used"] for a in ok if isinstance(a.get("eta_used"), (int, float))], 50),
            "eta_source": {k: sum(1 for a in ok if a.get("eta_source") == k) for k in sorted({str(a.get("eta_source")) for a in ok})},
            "records_hash_no_ids": id_free_hash(ad)}


def run_summary(d):
    d = Path(d)
    done = (d.parent / (d.name + ".done")).read_text().strip() if (d.parent / (d.name + ".done")).exists() else None
    ev = rows(d / "routing_events.jsonl")
    par = {r["event_type"]: (r.get("payload") or r) for r in ev if r.get("event_type") in ("PARENT_OPENED", "PARENT_ENDED", "PARENT_EXPIRED", "PARENT_DECLINED", "PARENT_REFUSED")}
    end = par.get("PARENT_ENDED") or par.get("PARENT_EXPIRED") or {}
    opened = par.get("PARENT_OPENED") or {}
    fills = rows(d / "session_fills.jsonl")
    maker = sum(float(f["fill_quantity"]) for f in fills if (f.get("order") or {}).get("post_only"))
    taker_maker_venue = sum(float(f["fill_quantity"]) for f in fills if not (f.get("order") or {}).get("post_only") and f["venue"] == "BYBIT")
    pe = d / "session_pair_economics.json"
    S = json.load(open(pe)).get("summary", {}) if pe.exists() else {}
    net, unh = S.get("pair_net_bps") or {}, S.get("unhedged_interval_s") or {}
    target = end.get("target") or opened.get("qty")          # keys checked on the 29 Oct w1 run (7 Dec): PARENT_EXPIRED / PARENT_ENDED carry target, filled, remaining, state
    filled = end.get("filled")
    fill_ids = [f.get("fill_id") for f in fills]
    pl = rows(d / "session_pair_ledger.jsonl")
    double_use = sum(1 for r in pl if r.get("closed_qty") is not None and r.get("qty") is not None and float(r["closed_qty"]) > float(r["qty"]) + 1e-9)
    gate = json.load(open(d / "economics_gate.json")).get("decision") if (d / "economics_gate.json").exists() else None
    return {"done": done, "parent_states": sorted(par), "parent_end_keys": sorted(end), "target_qty": target, "filled_qty": filled,
            "completion": (float(filled) / float(target)) if filled is not None and target else None,
            "cost_per_unit_bps": net.get("mean"), "pair_net_median_bps": net.get("median"), "p95_cost_bps": net.get("p5"), "pairs": net.get("n"),
            "residual_time_p95_s": unh.get("p95"), "residual_time_mean_s": unh.get("mean"),
            "maker_share": maker / (maker + taker_maker_venue) if (maker + taker_maker_venue) else None, "maker_base": maker, "taker_on_maker_venue_base": taker_maker_venue,
            "economics_gate": gate,
            "orders_hash_no_ids": id_free_hash(rows(d / "session_orders.jsonl")), "fills_hash_no_ids": id_free_hash(fills),
            "decisions_hash_no_ids": id_free_hash(rows(d / "session_decision_events.jsonl")),
            "arrival": arrival_cost(fills, opened), "deadline_miss": bool("PARENT_EXPIRED" in par and float(end.get("remaining") or 0.0) > float(opened.get("lot") or 0.0) + 1e-9),
            "unhedged_qty_time_weighted_base": unhedged_time_weighted(fills, *_life(ev)),
            "adaptive": adaptive_record(ev), "breaker_after_trip": after_breaker_trip(d, ev, fills), "duplicate_fill_ids": len(fill_ids) - len(set(fill_ids)), "pairs_closed_beyond_qty": double_use, **residual_path(fills, end_s=max((int(r["ts_ns"]) for r in ev if r.get("ts_ns")), default=None) and max(int(r["ts_ns"]) for r in ev if r.get("ts_ns")) / 1e9)}


def _life(ev):
    """The parent's life in s: PARENT_OPENED to PARENT_ENDED / PARENT_EXPIRED (else the last routing event)."""
    o = next((int(r["ts_ns"]) for r in ev if r.get("event_type") == "PARENT_OPENED"), None)
    e = next((int(r["ts_ns"]) for r in ev if r.get("event_type") in ("PARENT_ENDED", "PARENT_EXPIRED")), None) or max((int(r["ts_ns"]) for r in ev if r.get("ts_ns")), default=None)
    return (o / 1e9 if o else None, e / 1e9 if e else None)


def bootstrap(diffs, n=10000, seed=7):
    rnd = random.Random(seed)
    if len(diffs) < 2:
        return None
    means = sorted(statistics.mean(rnd.choice(diffs) for _ in diffs) for _ in range(n))
    return {"n_windows": len(diffs), "mean": statistics.mean(diffs), "ci95": [means[int(0.025 * n)], means[int(0.975 * n) - 1]],
            "includes_zero": means[int(0.025 * n)] <= 0.0 <= means[int(0.975 * n) - 1], "method": f"percentile bootstrap over windows, {n} resamples, seed {seed}"}


out, dirs = sys.argv[1], sys.argv[2:]
base = "fixed"
if dirs[:1] == ["--baseline"]:
    base, dirs = dirs[1], dirs[2:]
runs = {Path(d).name: run_summary(d) for d in dirs}
by = {}
for name, r in runs.items():
    _, day, win, arm = name.split("_", 3)
    by.setdefault(f"{day}_{win}", {})[arm] = r
arms = sorted({a for w in by.values() for a in w} - {base})
METRICS = {"completion": lambda r: r["completion"], "cost_per_unit_bps": lambda r: r["cost_per_unit_bps"], "p95_cost_bps": lambda r: r["p95_cost_bps"],
           "residual_time_p95_s": lambda r: r["residual_time_p95_s"], "maker_share": lambda r: r["maker_share"],
           "arrival_cost_bps_fees_in": lambda r: (r["arrival"] or {}).get("cost_bps_fees_in"), "arrival_impact_bps": lambda r: (r["arrival"] or {}).get("impact_bps"),
           "fee_bps": lambda r: (r["arrival"] or {}).get("fee_bps"), "unhedged_qty_time_weighted_base": lambda r: r["unhedged_qty_time_weighted_base"]}
comp = {}
for arm in arms:
    for metric, get in METRICS.items():
        diffs = [get(w[arm]) - get(w[base]) for w in by.values() if arm in w and base in w and get(w[arm]) is not None and get(w[base]) is not None]
        comp[f"{arm}_minus_{base}:{metric}"] = {"per_window": diffs, "bootstrap": bootstrap(diffs)}
same = {w: {arm: {k: v[arm][k] == v[base][k] for k in ("orders_hash_no_ids", "fills_hash_no_ids", "decisions_hash_no_ids")}
            for arm in arms if arm in v and base in v} for w, v in by.items()}
doc = {"label": "EXPLORATORY: simulated fills; v1_22 TEST profile, TWAP parent USD 500k at 735 SOL, two venues (Bybit maker, Binance hedge); caps and weights ASSUMED (7 Dec 2026)",
       "baseline": base, "runs": runs, "windows": sorted(by), "same_as_fixed_ids_stripped": same, "difference_arm_minus_fixed": comp}
with open(out, "x") as f:
    json.dump(doc, f, indent=1, default=str)
print(json.dumps({"same_as_fixed": same, "ci95": {k: (v["bootstrap"] or {}).get("ci95") for k, v in comp.items()}}, indent=1))
