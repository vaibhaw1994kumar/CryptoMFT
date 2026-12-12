"""S3 report (8-9 Dec): read-only, aggregates only. A run wrapper over the step8b summarizer's output (summarize.py, run with --baseline fixed_twap) and the runs' own routing rows.
Adds what the summarizer does not give and the pre-registration (S3_PREREGISTRATION.md) asks for:
  - per run, the PARENT_SLICE rows refused, by reason (the text before any " (" detail), the shares refused by margin and by the kill switch, and the share refused by an ahead-of-schedule / ahead-of-adaptive-path check;
  - the exercised verdict of each enforce arm: enforced rows >= 50% of the records, clamp rows <= 50% of the ok rows, ahead refusals <= 10% of the slices (dated note 07:45 UTC 8 Dec);
  - per arm and metric, the per-window differences against twap and the bootstrap, over all windows and without the in-sample window 29_w1, counting only exercised windows of enforce arms.
Usage: python s3_report.py <summary.json> <run root> <out.json>"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "step8b"))
_argv, sys.argv = sys.argv, ["summarize.py"]                 # summarize.py runs its CLI at import; give it nothing to do
try:
    import importlib.util
    spec = importlib.util.spec_from_file_location("s8b", Path(__file__).resolve().parents[1] / "step8b" / "summarize.py")
    src = spec.loader.get_source("s8b").split("\nout, dirs = sys.argv[1], sys.argv[2:]")[0]   # the helpers only (rows, bootstrap), not the CLI
    S = {}
    exec(compile(src, "summarize.py", "exec"), S)
finally:
    sys.argv = _argv


# ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------
# N1 (owner's NEXT STEPS of 9 Dec, D4 yes): re-measure the stored S3 runs. Read-only, aggregates only, nothing rerun. Usage:
#   python s3_report.py n1 <run root> <out.json> <run name> [<run name> ...]
# Benchmarks are the RAW recorded market (each venue's mid from the recording's own books, by receive time), not the replay's book: our own unrefilled takes are not in it.
# Signs: + = a cost (bps of the parent's target notional at the arrival mids, unless stated).
import gzip as _gz
import statistics as _st


def _jl(p):
    p = Path(p)
    if not p.exists():
        p = Path(str(p) + ".gz")
    if not p.exists():
        return []
    with (_gz.open(p, "rt") if p.suffix == ".gz" else open(p)) as f:
        return [json.loads(x) for x in f if x.strip()]


def _sgn(side):
    return 1.0 if str(side).upper().endswith("BUY") else -1.0


def recording_dir(run_dir):
    """The recorder session folder the run read (the parent of its part-* folders), from session_run_record.json."""
    rr = json.load(open(Path(run_dir) / "session_run_record.json"))
    for i in rr.get("inputs") or []:
        q = Path(i["path"])
        if q.parent.name.startswith("part-"):
            return str(q.parent.parent)
    raise SystemExit(f"no recording folder in {run_dir}")


def book_mids_at(rec_dir, wanted):
    """One pass over <rec_dir>/part-*/canonical.jsonl.gz: for each venue, the mid of the RAW recorded book at each wanted receive time (ns), applying every book event with
    receive_ts_ns <= t (snapshots replace a side; delta quantities are absolute, 0 removes; a crossed book is repaired as canonical_feed._uncross does). wanted: {venue: iterable of ns}.
    Returns {venue: {ns: mid or None}}. Stops when every request is served."""
    req = {v: sorted(set(int(t) for t in ts)) for v, ts in wanted.items()}
    out = {v: {} for v in req}
    ptr = {v: 0 for v in req}
    books, dirty, cache = {}, {}, {}

    def mid(v):
        if not dirty.get(v, True) and v in cache:
            return cache[v]
        b = books.get(v)
        m = None
        if b and b[0] and b[1]:
            bb, ba = max(b[0]), min(b[1])
            m = (bb + ba) / 2.0 if bb < ba else None
        cache[v], dirty[v] = m, False
        return m

    def emit(upto):
        left = False
        for v, ts in req.items():
            i = ptr[v]
            while i < len(ts) and ts[i] < upto:
                out[v][ts[i]] = mid(v)
                i += 1
            ptr[v] = i
            left = left or i < len(ts)
        return left

    for part in sorted(Path(rec_dir).glob("part-*")):
        f = part / "canonical.jsonl.gz"
        if not f.exists():
            continue
        with _gz.open(f, "rt") as fh:
            for line in fh:
                if '"BOOK_' not in line:
                    continue
                r = json.loads(line)
                t = int(r["receive_ts_ns"])
                if not emit(t + 1):
                    return out
                v = r["venue"]
                b = books.setdefault(v, ({}, {}))
                if r["event_type"] == "BOOK_SNAPSHOT":
                    b[0].clear(); b[1].clear()
                for k, side in ((0, "bids"), (1, "asks")):
                    for lv in r.get(side) or ():
                        px, q = float(lv["price"]), float(lv["quantity"])
                        if q > 0:
                            b[k][px] = q
                        else:
                            b[k].pop(px, None)
                inc = "b" if r.get("bids") and not r.get("asks") else ("a" if r.get("asks") and not r.get("bids") else None)
                for _ in range(64):                                   # canonical_feed._uncross on floats
                    if not b[0] or not b[1] or max(b[0]) < min(b[1]):
                        break
                    bb, ba = max(b[0]), min(b[1])
                    if inc is None:
                        (b[0].pop(bb) if b[0][bb] <= b[1][ba] else b[1].pop(ba))
                    elif inc == "b":
                        b[1].pop(ba)
                    else:
                        b[0].pop(bb)
                dirty[v] = True
    emit(1 << 63)
    return out


def _first(o, state):
    return min((int(u["event_ts_ns"]) for u in (o.get("state_updates") or []) if u.get("state") == state), default=None)


def n1_needs(run_dir):
    """The receive times whose mids run N1 needs, per venue, and what the run itself gives (parent rows, fills, orders)."""
    d = Path(run_dir)
    ev = _jl(d / "routing_events.jsonl")
    op = next((r for r in ev if r.get("event_type") == "PARENT_OPENED"), None)
    end = next((r for r in ev if r.get("event_type") in ("PARENT_ENDED", "PARENT_EXPIRED")), None)
    fills = [f for f in _jl(d / "session_fills.jsonl") if str(f.get("opportunity_id") or "").startswith("sor-")]
    want = {}
    t_end = int(end["ts_ns"]) if end else max(int(r["ts_ns"]) for r in ev)
    t_exp = int(op["expiry_ns"]) if op and op.get("expiry_ns") else t_end
    for v in ((op or {}).get("arrival_mids") or {}):
        want.setdefault(v.upper(), set()).update((t_end, t_exp, int(op["ts_ns"])))
    prim = {}
    for f in fills:
        if (f.get("order") or {}).get("order_role") == "PRIMARY":
            prim.setdefault(f["opportunity_id"], []).append(int(f["ts_ns"]))
    for f in fills:
        o = f.get("order") or {}
        v = f["venue"].upper()
        sent = _first(o, "SENT") or int(f["ts_ns"])
        want.setdefault(v, set()).update((sent, int(f["ts_ns"])))
        if o.get("order_role") == "HEDGE":
            mk = [t for t in prim.get(f["opportunity_id"], []) if t <= sent]
            if mk:
                want[v].add(max(mk))
    return {"ev": ev, "opened": op, "end": end, "fills": fills, "t_end": t_end, "t_exp": t_exp, "want": want, "prim": prim}


def _q(v, p):
    v = sorted(v)
    return v[min(len(v) - 1, max(0, int(-(-p * len(v) // 100)) - 1))] if v else None


def n1_run(run_dir, need, mids):
    """N1a-d for one run. Implementation shortfall per PARENT intent (Perold): each leg's target Q (the parent's qty on the maker leg, Q x |hedge ratio| = Q on the hedge leg, opposite side),
    its fills against that venue's arrival mid, fees, and the UNFILLED part of each leg marked at that venue's raw mid at the end of the horizon (PARENT_ENDED / PARENT_EXPIRED; the expiry
    mid is also given). Split, per fill, into the cost-chain terms (telescoping, so the fill part is exact): delay drift (arrival -> the reference point of the fill's decision: the order's
    SENT for a parent child, the same increment's maker fill for a hedge), notification-processing drift (maker fill -> hedge SENT; hedges only), quote-rest / routing drift (SENT -> fill),
    execution walk (fill price - mid at fill), fees; then funding (booked), opportunity (unfilled legs), and an explicit unexplained residual = ledger-based shortfall - the sum of terms."""
    d = Path(run_dir)
    op, end, fills = need["opened"], need["end"], need["fills"]
    if not op:
        return {"status": "missing", "reason": "no PARENT_OPENED"}
    m0 = {k.upper(): float(v) for k, v in (op.get("arrival_mids") or {}).items()}
    side = str(op["side"]).lower()
    Q = float(op["qty"])
    legs = [v for v in m0]
    maker_v = next((f["venue"].upper() for f in fills if (f.get("order") or {}).get("order_role") == "PRIMARY"), None) or (legs[0] if legs else None)
    leg_sgn = {v: (1.0 if side == "buy" else -1.0) * (1.0 if v == maker_v else -1.0) for v in legs}
    M = lambda v, t: (mids.get(v) or {}).get(int(t))
    notional0 = Q * m0[maker_v] if maker_v in m0 else None
    T = {"delay_drift": 0.0, "notification_processing_drift": 0.0, "quote_rest_drift": 0.0, "routing_drift": 0.0, "execution_walk": 0.0, "fees": 0.0}
    missing_mid = 0
    exec_q = {v: 0.0 for v in legs}
    per_inc = {}
    for f in fills:
        o = f.get("order") or {}
        v, s, q, px = f["venue"].upper(), _sgn(f["side"]), float(f["fill_quantity"]), float(f["fill_price"])
        fee = float(f.get("fee") or 0.0)
        exec_q[v] = exec_q.get(v, 0.0) + s * q * leg_sgn.get(v, 0.0)
        sent, tf = _first(o, "SENT") or int(f["ts_ns"]), int(f["ts_ns"])
        ref = sent
        is_hedge = o.get("order_role") == "HEDGE"
        if is_hedge:
            mk = [t for t in need["prim"].get(f["opportunity_id"], []) if t <= sent]
            ref = max(mk) if mk else sent
        a, r, ms, mf = m0.get(v), M(v, ref), M(v, sent), M(v, tf)
        if None in (a, r, ms, mf):
            missing_mid += 1
            T["execution_walk"] += s * (px - (a if a is not None else px)) * q          # whole move into the walk when a mid is missing (counted)
            T["fees"] += fee
            continue
        T["delay_drift"] += s * (r - a) * q
        if is_hedge:
            T["notification_processing_drift"] += s * (ms - r) * q
        T["routing_drift" if (is_hedge or not o.get("post_only")) else "quote_rest_drift"] += s * (mf - ms) * q
        T["execution_walk"] += s * (px - mf) * q
        T["fees"] += fee
        inc = per_inc.setdefault(f["opportunity_id"], {"cost": 0.0, "notional": 0.0})
        inc["cost"] += s * (px - a) * q + fee
        if o.get("order_role") == "PRIMARY":
            inc["notional"] += q * a
    fr = json.load(open(d / "funding_report.json")) if (d / "funding_report.json").exists() else {}
    er = json.load(open(d / "economic_reconciliation.json")) if (d / "economic_reconciliation.json").exists() else {}
    cons = er.get("consolidated") or {}
    funding_cost = -float(cons.get("funding") or 0.0)                                 # the ledger's booked funding (+ received), as a cost
    opp, opp_exp, unfilled, opp_maker_leg = 0.0, 0.0, {}, None
    for v in legs:
        un = max(0.0, Q - exec_q.get(v, 0.0))
        unfilled[v] = un
        me, mx = M(v, need["t_end"]), M(v, need["t_exp"])
        if me is not None:
            opp += leg_sgn[v] * (me - m0[v]) * un
            if v == maker_v:
                opp_maker_leg = leg_sgn[v] * (me - m0[v]) * un
        if mx is not None:
            opp_exp += leg_sgn[v] * (mx - m0[v]) * un
    # the ledger-based shortfall of the filled part: minus trading P&L and fees as booked, valued against the arrival mids (the cash the paper portfolio would have paid)
    led_fill = None
    try:
        evs = _jl(d / "economic_events.jsonl")
        cash = fee_l = 0.0
        pos = {}
        for e in evs:
            if e.get("event_type") == "TRADE_FILL":
                for pst in e.get("postings") or []:
                    if pst.get("asset") == "USDT":
                        cash += float(pst["quantity"])
                    else:
                        pos[pst["venue"].upper()] = pos.get(pst["venue"].upper(), 0.0) + float(pst["quantity"])
            elif e.get("event_type") == "FEE":
                fee_l += -sum(float(p["quantity"]) for p in e.get("postings") or [] if p.get("asset") == "USDT")
        led_fill = -cash - sum(pos.get(v, 0.0) * m0.get(v, 0.0) for v in legs) + fee_l if pos else None
    except Exception as ex:                                                                  # report, never hide
        led_fill = f"error: {ex}"
    fill_sum = sum(T.values())
    terms = {**T, "funding": funding_cost, "opportunity": opp}
    total = fill_sum + funding_cost + opp
    unexplained = (led_fill + funding_cost + opp - total) if isinstance(led_fill, float) else None
    bps = (lambda x: x / notional0 * 1e4) if notional0 else (lambda x: None)
    inc_bps = [c["cost"] / c["notional"] * 1e4 for c in per_inc.values() if c["notional"] > 0]
    p95 = _q(inc_bps, 95)
    # amount-time unhedged (base x s) over the parent's life, and the time-weighted average
    t0, t1 = int(op["ts_ns"]) / 1e9, need["t_end"] / 1e9
    net, last, area = 0.0, t0, 0.0
    for f in sorted(fills, key=lambda f: int(f["ts_ns"])):
        t = int(f["ts_ns"]) / 1e9
        if t > t1:
            break
        if t > t0:
            area += abs(net) * (t - last); last = t
        net += float(f["fill_quantity"]) * _sgn(f["side"])
    area += abs(net) * max(0.0, t1 - max(last, t0))
    sl = [r for r in need["ev"] if r.get("event_type") == "PARENT_SLICE"]
    sent_sl = [r for r in sl if r.get("sent")]
    esc = [r for r in sent_sl if "IOC" in str(r.get("tactic", "")).upper() or str(r.get("urgency")) == "behind"]
    # the parent-policy opportunity report: children cancelled / expired unfilled are CENSORED (their limit is never a fill price)
    orders = [o for o in _jl(d / "session_orders.jsonl") if o.get("intent_id")]           # the parent's plan intents (sigN-P1 / sigN-Hk); rows with no intent were never sent
    cens = [o for o in orders if str(o.get("state")).upper() in ("CANCELLED", "EXPIRED", "REJECTED") or (str(o.get("state")).upper() == "PARTIAL")]
    cens_q = sum(max(0.0, float(o.get("quantity") or 0) - float(o.get("filled_quantity") or 0)) for o in cens)
    cons_pnl = cons.get("strategy_equity_pnl")
    return {"status": "ok", "benchmark": "each leg's RAW recorded mid at PARENT_OPENED (the parent row's arrival_mids); unfilled legs at the raw mid at the parent's end",
            "target_qty_per_leg": Q, "target_notional_usd": notional0, "executed_qty_per_leg": exec_q, "unfilled_qty_per_leg": unfilled,
            "is_usd": total, "is_bps": bps(total), "terms_usd": terms, "terms_bps": {k: bps(v) for k, v in terms.items()},
            "opportunity_at_expiry_mid_bps": bps(opp_exp), "fill_part_ledger_usd": led_fill, "unexplained_residual_usd": unexplained,
            "unexplained_residual_bps": bps(unexplained) if unexplained is not None else None, "fills_without_a_mid": missing_mid,
            "increment_cost_bps": {"n": len(inc_bps), "p50": _q(inc_bps, 50), "p95": p95, "p99": _q(inc_bps, 99),
                                   "tail_mean_beyond_p95": (_st.mean([x for x in inc_bps if x >= p95]) if inc_bps else None), "mean": (_st.mean(inc_bps) if inc_bps else None)},
            "amount_time_unhedged_base_s": area, "time_weighted_unhedged_base": area / (t1 - t0) if t1 > t0 else None,
            "escalation": {"slices": len(sl), "sent": len(sent_sl), "escalated_sent": len(esc), "share_of_sent": (len(esc) / len(sent_sl)) if sent_sl else None},
            "missed_opportunity_usd": opp, "opportunity_maker_leg_only_bps": bps(opp_maker_leg) if opp_maker_leg is not None else None,
            "opportunity_note": "a pair parent's unfilled quantity is marked on BOTH legs, so its opportunity cost is the change of the cross-venue gap times the unfilled quantity; the maker-leg-only figure is the outright view, for reference", "censored_children": {"orders": len(cens), "unfilled_qty": cens_q, "rule": "a cancelled / expired / unfilled-remainder child is censored: never a fill at its limit"},
            "paired_lifecycle_pnl_usd": float(cons_pnl) if cons_pnl is not None else None, "funding_booked_usd": float(cons.get("funding") or 0.0),
            "fill_reconciliation": n1_fill_reconcile(d, fills)}


def n1_fill_reconcile(d, fills):
    """N1b report 1, the exact filled-execution reconciliation: the parent's fills (session_fills) against the ledger's TRADE_FILL and FEE rows (economic_events) of the same orders:
    counts, base and quote sums, fees. Differences are printed, never netted."""
    evs = _jl(Path(d) / "economic_events.jsonl")
    oids = {f["order_id"] for f in fills}
    tf = [e for e in evs if e.get("event_type") == "TRADE_FILL" and e.get("order_id") in oids]
    fe = [e for e in evs if e.get("event_type") == "FEE" and e.get("order_id") in oids]
    base_l = sum(abs(float(p["quantity"])) for e in tf for p in e.get("postings") or [] if p.get("asset") != "USDT")
    quote_l = sum(abs(float(p["quantity"])) for e in tf for p in e.get("postings") or [] if p.get("asset") == "USDT")
    fee_l = -sum(float(p["quantity"]) for e in fe for p in e.get("postings") or [] if p.get("asset") == "USDT")
    base_f = sum(float(f["fill_quantity"]) for f in fills)
    quote_f = sum(float(f["fill_quantity"]) * float(f["fill_price"]) for f in fills)
    fee_f = sum(float(f.get("fee") or 0.0) for f in fills)
    return {"fills": len(fills), "ledger_trade_fill_rows": len(tf), "base_fills": base_f, "base_ledger": base_l, "quote_fills": quote_f, "quote_ledger": quote_l,
            "fee_fills": fee_f, "fee_ledger": fee_l, "base_diff": base_l - base_f, "quote_diff": quote_l - quote_f, "fee_diff": fee_l - fee_f,
            "exact": abs(base_l - base_f) < 1e-6 and abs(quote_l - quote_f) < 1e-4 and abs(fee_l - fee_f) < 1e-6}


def n1_main(argv):
    root, outp, names = argv[0], argv[1], argv[2:]
    needs = {n: n1_needs(Path(root) / n) for n in names}
    by_rec = {}
    for n, nd in needs.items():
        by_rec.setdefault(recording_dir(Path(root) / n), []).append(n)
    mids = {}
    for rec, ns in by_rec.items():
        want = {}
        for n in ns:
            for v, ts in needs[n]["want"].items():
                want.setdefault(v, set()).update(ts)
        print("book pass", rec, {v: len(t) for v, t in want.items()}, flush=True)
        got = book_mids_at(rec, want)
        for n in ns:
            mids[n] = got
    res = {}
    for n in names:
        res[n] = n1_run(Path(root) / n, needs[n], mids[n])
        r = res[n]
        print(n, r.get("is_bps"), (r.get("fill_reconciliation") or {}).get("exact"), r.get("unexplained_residual_bps"), flush=True)
    doc = {"label": "EXPLORATORY: N1 re-measure of the stored S3 runs (simulated fills; v1_22 TEST profile; pair parent USD 500k / 735 SOL strategy size; Bybit Supreme 0.00/3.00, Binance VIP 9; "
                    "2 independent days, 29 and 30 Oct 2026; the 29 Oct recording is catalogued REJECTED/CRITICAL, waiver: mechanics and validation only)",
           "benchmark_note": "mids are the raw recorded books by receive time (our own unrefilled takes are not in them); a run's own replay book can differ after our takes",
           "runs": res}
    with open(outp, "x") as f:
        json.dump(doc, f, indent=1, default=str)



def n1_table(argv):
    """N1f: arm minus twap per window on the N1 measures, the bootstrap over windows (summarize.py's, descriptive) and the two day means side by side (2 independent days: a
    day-clustered interval over two clusters is not informative; 12 Dec, five days: day_t95 is given from 2 days up). Usage: python s3_report.py n1table <n1.json> <out.json>"""
    src, outp = argv
    runs = json.load(open(src))["runs"]
    T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447}                       # two-sided 95% t, by degrees of freedom (days - 1)
    M = {"is_bps": lambda r: r["is_bps"], "is_ex_funding_bps": lambda r: r["is_bps"] - r["terms_bps"]["funding"], "cost_per_completed_unit_bps": lambda r: (r["increment_cost_bps"] or {}).get("mean"),
         "impact_walk_bps": lambda r: r["terms_bps"]["execution_walk"], "timing_drift_bps": lambda r: r["terms_bps"]["delay_drift"] + r["terms_bps"]["quote_rest_drift"]
         + r["terms_bps"]["routing_drift"] + r["terms_bps"]["notification_processing_drift"], "fees_bps": lambda r: r["terms_bps"]["fees"],
         "opportunity_bps": lambda r: r["terms_bps"]["opportunity"], "increment_p95_bps": lambda r: (r["increment_cost_bps"] or {}).get("p95"),
         "increment_p99_bps": lambda r: (r["increment_cost_bps"] or {}).get("p99"), "tail_mean_beyond_p95_bps": lambda r: (r["increment_cost_bps"] or {}).get("tail_mean_beyond_p95"),
         "amount_time_unhedged_base_s": lambda r: r["amount_time_unhedged_base_s"], "escalation_share": lambda r: r["escalation"]["share_of_sent"],
         "paired_lifecycle_pnl_usd": lambda r: r["paired_lifecycle_pnl_usd"], "completion": lambda r: (r["executed_qty_per_leg"] and min(r["executed_qty_per_leg"].values()) / r["target_qty_per_leg"])}
    by = {}
    for n, r in runs.items():
        _, day, win, arm = n.split("_", 3)
        by.setdefault(f"{day}_{win}", {})[arm.removeprefix("fixed_")] = r
    arms = sorted({a for w in by.values() for a in w} - {"twap"})
    res = {}
    for arm in arms:
        for m, g in M.items():
            per = {w: g(v[arm]) - g(v["twap"]) for w, v in sorted(by.items()) if arm in v and "twap" in v and g(v[arm]) is not None and g(v["twap"]) is not None}
            days = {}
            for w, x in per.items():
                days.setdefault(w.split("_")[0], []).append(x)
            dm = [sum(v) / len(v) for v in days.values()]                                       # 12 Dec (five days): the day is the unit; None under 2 days
            h = T95[len(dm) - 1] * _st.stdev(dm) / len(dm) ** 0.5 if 2 <= len(dm) <= 7 else None
            res[f"{arm}|{m}"] = {"day_t95": None if h is None else {"mean": _st.mean(dm), "ci95": [_st.mean(dm) - h, _st.mean(dm) + h], "days": len(dm)},
                                 "per_window": per, "day_means": {k: sum(v) / len(v) for k, v in days.items()}, "bootstrap_over_windows": S["bootstrap"](list(per.values())),
                                 "independent_days": len(days)}
    with open(outp, "x") as f:
        json.dump({"label": "N1f, EXPLORATORY; + = arm worse than twap for costs, unhedged and escalation; + = better for P&L and completion", "rows": res}, f, indent=1, default=str)
    for arm in arms:
        r = res[f"{arm}|is_bps"]; b = r["bootstrap_over_windows"] or {}
        print(arm, "IS minus twap", {k: round(v, 2) for k, v in r["per_window"].items()}, "days", {k: round(v, 2) for k, v in r["day_means"].items()}, "mean", round(b.get("mean", 0), 2), "ci", [round(x, 2) for x in b.get("ci95", [])])



# ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------
# N2 (owner's NEXT STEPS of 9 Dec; N2_PREREGISTRATION.md in out/integration/optexec_n_10dec): the per-hedge measures of the size ladder, read-only. Usage:
#   python s3_report.py n2 <run root> <out.json> [--rec OLD=NEW] <run name> [...]
# A hedge = the HEDGE fills of one opportunity; its trigger = the opportunity's first PRIMARY fill, its triggered base = the PRIMARY filled base. Benchmarks: the RAW recorded mid of the
# hedge venue at the trigger and at each piece's send (book_mids_at). Signs: + = a cost, bps of the triggered base at the trigger mid.
N2_EVENTS = ("HEDGE_SCHEDULE", "HEDGE_SCHEDULE_REFUSED", "HEDGE_SCHEDULE_CANCELLED", "RESIDUAL_BREACH", "RESIDUAL_DEADLINE", "HEDGE_RESIDUAL_BREACH", "KILL_SWITCH", "MARGIN_BREACH",
             "UNWIND_STARTED", "HEDGE_ESCALATED")


def n2_events(run_dir):
    """Counts of the N2 event names anywhere in the run's jsonl files (a row counts once per name it carries as a value of event_type, kind, type, event or code)."""
    c = {}
    for f in sorted(Path(run_dir).glob("*.jsonl*")):
        op = _gz.open if f.suffix == ".gz" else open
        with op(f, "rt") as h:
            for line in h:
                if not any(n in line for n in N2_EVENTS) and "RESIDUAL" not in line and "KILL" not in line:
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                for k in ("event_type", "kind", "type", "event", "code"):
                    v = r.get(k) if isinstance(r, dict) else None
                    if isinstance(v, str) and (v in N2_EVENTS or "RESIDUAL" in v or "KILL" in v):
                        c[v] = c.get(v, 0) + 1
    lim = Path(run_dir) / "session_limits_and_stops.json"           # the ledger's own event counter (event name -> count); the OMS ledger rows (HEDGE_SCHEDULE*) are counted only there
    if lim.exists():
        def walk(x):
            if isinstance(x, dict):
                if "FILL" in x and all(isinstance(v, int) for v in x.values()):
                    for k, v in x.items():
                        if any(w in k for w in ("SCHEDULE", "RESIDUAL", "KILL", "MARGIN_BREACH", "UNWIND", "ESCALAT")):
                            c["ledger:" + k] = max(c.get("ledger:" + k, 0), v)
                    return
                for v in x.values():
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)
        walk(json.load(open(lim)))
    return c


def n2_run(run_dir, rec_map):
    d = Path(run_dir)
    fills = _jl(d / "session_fills.jsonl")
    opp = {}
    for f in fills:
        role = (f.get("order") or {}).get("order_role")
        if role in ("PRIMARY", "HEDGE"):
            opp.setdefault(f.get("opportunity_id"), {"P": [], "H": []})["P" if role == "PRIMARY" else "H"].append(f)
    want = {}
    for g in opp.values():
        if g["P"] and g["H"]:
            hv = g["H"][0]["venue"].upper()
            want.setdefault(hv, set()).add(min(int(f["ts_ns"]) for f in g["P"]))
            for f in g["H"]:
                want[hv].add(_first(f["order"], "SENT") or int(f["ts_ns"]))
    rec = recording_dir(run_dir)
    for a, b in rec_map:
        rec = rec.replace(a, b)
    mids = book_mids_at(rec, want) if want else {}
    rows = []
    for oid, g in opp.items():
        if not g["P"]:
            continue
        trig = min(int(f["ts_ns"]) for f in g["P"])
        qt = sum(float(f["fill_quantity"]) for f in g["P"])
        if not g["H"]:
            rows.append({"opportunity_id": oid, "triggered": qt, "hedged": 0.0, "total_bps": None})
            continue
        hv = g["H"][0]["venue"].upper()
        m0 = mids[hv].get(trig)
        if not m0:
            continue
        imp = tim = fee = 0.0
        hq = 0.0
        sends = set()
        tw, last_t = 0.0, trig
        for f in sorted(g["H"], key=lambda x: int(x["ts_ns"])):
            s = _sgn(f["side"])
            q, px = float(f["fill_quantity"]), float(f["fill_price"])
            ts_send = _first(f["order"], "SENT") or int(f["ts_ns"])
            ms = mids[hv].get(ts_send) or m0
            imp += s * (px - ms) * q
            tim += s * (ms - m0) * q
            fee += float(f.get("fee_delta") or f.get("fee") or 0)
            tw += (qt - hq) * (int(f["ts_ns"]) - last_t) / 1e9
            last_t = int(f["ts_ns"])
            hq += q
            sends.add(f["order"]["order_id"])
        n = qt * m0 / 1e4
        life = (last_t - trig) / 1e9
        rows.append({"opportunity_id": oid, "triggered": qt, "hedged": hq, "pieces": len(sends), "impact_bps": imp / n, "timing_bps": tim / n, "fees_bps": fee / n,
                     "total_bps": (imp + tim + fee) / n, "life_s": life, "throughput_base_per_s": hq / life if life > 0 else None, "unhedged_base_s": tw})
    tot = sorted(r["total_bps"] for r in rows if r["total_bps"] is not None)
    over = [x for x in tot if x > _q(tot, 95)] if tot else []
    qt = sum(r["triggered"] for r in rows)
    rr = json.load(open(d / "session_run_record.json")) if (d / "session_run_record.json").exists() else {}
    return {"hedges": len(tot), "triggered_base": qt, "hedged_base": sum(r["hedged"] for r in rows), "completion": (sum(r["hedged"] for r in rows) / qt) if qt else None,
            "mean_bps": (sum(tot) / len(tot)) if tot else None, "p50_bps": _q(tot, 50), "p95_bps": _q(tot, 95), "p99_bps": _q(tot, 99),
            "tail_mean_beyond_p95_bps": (sum(over) / len(over)) if over else None,
            "mean_impact_bps": (sum(r["impact_bps"] for r in rows if r.get("impact_bps") is not None) / len(tot)) if tot else None,
            "mean_timing_bps": (sum(r["timing_bps"] for r in rows if r.get("timing_bps") is not None) / len(tot)) if tot else None,
            "mean_fees_bps": (sum(r["fees_bps"] for r in rows if r.get("fees_bps") is not None) / len(tot)) if tot else None,
            "mean_pieces": (sum(r.get("pieces", 0) for r in rows if r["total_bps"] is not None) / len(tot)) if tot else None,
            "unhedged_base_s": sum(r.get("unhedged_base_s", 0.0) for r in rows), "mean_life_s": (sum(r.get("life_s", 0.0) for r in rows if r["total_bps"] is not None) / len(tot)) if tot else None,
            "events": n2_events(d), "wall_s": rr.get("wall_s"), "per_hedge": rows}


def n2_main(argv):
    root, outp, *rest = argv
    rec_map = []
    while rest and rest[0] == "--rec":
        a, b = rest[1].split("=", 1)
        rec_map.append((a, b))
        rest = rest[2:]
    out = {"label": "N2 size ladder, EXPLORATORY (simulated fills; v1_22 TEST; own refill tau 3.5 s ASSUMED; D1 tiers: Bybit read 9 Dec, Binance ASSUMED)", "runs": {}}
    for n in rest:
        try:
            out["runs"][n] = n2_run(Path(root) / n, rec_map)
        except Exception as e:                                  # a failed cell is reported, never dropped
            out["runs"][n] = {"error": repr(e)}
        r = out["runs"][n]
        print(n, {k: (round(v, 3) if isinstance(v, float) else v) for k, v in r.items() if k not in ("per_hedge", "events")}, r.get("events"), flush=True)
    with open(outp, "x") as f:
        json.dump(out, f, indent=1, default=str)



N2_BINS = (0.0, 175.0, 375.0, 750.0, 1500.0, 3500.0, float("inf"))      # N2_PREREGISTRATION.md dated extension (10 Dec): realised-size bins, SOL
N2_MIN_N = 8


def _boot_diff(a, b, reps=2000, seed=7):
    """Mean(a) - mean(b) with a percentile interval: each sample resampled with replacement on its own (hedges of different runs are not paired). Pure."""
    import random
    if not a or not b:
        return None
    rng = random.Random(seed)
    d = sorted(sum(rng.choice(a) for _ in a) / len(a) - sum(rng.choice(b) for _ in b) / len(b) for _ in range(reps))
    return {"diff": sum(a) / len(a) - sum(b) / len(b), "ci95": [d[int(0.025 * reps)], d[int(0.975 * reps) - 1]]}


def n2_bins(argv):
    """N2 crossover by realised-size bin (dated extension of 10 Dec): per day, bin and hedge arm, the hedges of every cell pooled (kinds and sides together); per sliced arm the difference to the
    immediate arm with a within-day bootstrap. Rule: the smallest bin where a sliced arm's mean total is below immediate's on BOTH days, the interval excluding zero on both, its p95 not worse and
    its completion not lower, with n >= N2_MIN_N per arm and day; a bin short of n is NOT DECIDABLE, never 'no crossover'. Usage: python s3_report.py n2bins <out.json> <n2.json> [...]"""
    import re
    outp, *srcs = argv
    pool = {}
    for src in srcs:
        for name, r in json.load(open(src))["runs"].items():
            m = re.match(r"out_(\d+)_(\w+?)_fixed_n2_([SRB])_(buy|sell)_x(\d+)_(fast|chunks|slices)$", name)
            if not m or "per_hedge" not in r:
                continue
            day, arm = m.group(1), m.group(6)
            for h in r["per_hedge"]:
                if h.get("total_bps") is None:
                    continue
                b = next(i for i in range(len(N2_BINS) - 1) if N2_BINS[i] <= h["triggered"] < N2_BINS[i + 1])
                pool.setdefault((day, b, arm), []).append(h)
    days = sorted({k[0] for k in pool})
    rows, verdict = [], {}
    for b in range(len(N2_BINS) - 1):
        label = f"{N2_BINS[b]:g}-{N2_BINS[b + 1]:g}"
        for arm in ("chunks", "slices"):
            per_day, ok_all, decidable = {}, True, True
            for day in days:
                A, F = pool.get((day, b, arm), []), pool.get((day, b, "fast"), [])
                ta, tf = [h["total_bps"] for h in A], [h["total_bps"] for h in F]
                ca = sum(h["hedged"] for h in A) / sum(h["triggered"] for h in A) if A else None
                cf = sum(h["hedged"] for h in F) / sum(h["triggered"] for h in F) if F else None
                bd = _boot_diff(ta, tf)
                n_ok = len(ta) >= N2_MIN_N and len(tf) >= N2_MIN_N
                decidable &= n_ok
                win = bool(n_ok and bd and bd["diff"] < 0 and bd["ci95"][1] < 0 and (_q(sorted(ta), 95) or 0) <= (_q(sorted(tf), 95) or 0) and (ca or 0) >= (cf or 0) - 1e-9)
                ok_all &= win
                per_day[day] = {"n_arm": len(ta), "n_fast": len(tf), "mean_arm": (sum(ta) / len(ta)) if ta else None, "mean_fast": (sum(tf) / len(tf)) if tf else None,
                                "p95_arm": _q(sorted(ta), 95), "p95_fast": _q(sorted(tf), 95), "completion_arm": ca, "completion_fast": cf, "diff": bd, "meets_rule": win,
                                "impact_arm": (sum(h["impact_bps"] for h in A) / len(A)) if A else None, "timing_arm": (sum(h["timing_bps"] for h in A) / len(A)) if A else None,
                                "impact_fast": (sum(h["impact_bps"] for h in F) / len(F)) if F else None, "timing_fast": (sum(h["timing_bps"] for h in F) / len(F)) if F else None}
            status = "CROSSOVER" if (decidable and ok_all and len(days) >= 2) else ("NOT DECIDABLE" if not decidable else "no gain")
            rows.append({"bin_sol": label, "arm": arm, "status": status, "days": per_day})
            verdict.setdefault(arm, None)
            if status == "CROSSOVER" and verdict[arm] is None:
                verdict[arm] = label
    big = [r for r in rows if N2_BINS[[f"{N2_BINS[i]:g}-{N2_BINS[i + 1]:g}" for i in range(len(N2_BINS) - 1)].index(r["bin_sol"])] >= 1500.0]
    overall = ("CROSSOVER at " + ", ".join(f"{a}: {v}" for a, v in verdict.items() if v)) if any(verdict.values()) else \
              ("NO CROSSOVER" if big and all(r["status"] == "no gain" for r in big) else "NOT DECIDABLE (bins from 1,500 SOL up lack n or a day)")
    with open(outp, "x") as f:
        json.dump({"label": "N2 per-bin crossover, EXPLORATORY", "min_n": N2_MIN_N, "bins_sol": [str(x) for x in N2_BINS], "days": days, "rows": rows, "verdict": overall}, f, indent=1, default=str)
    for r in rows:
        print(r["bin_sol"], r["arm"], r["status"], {d: (v["n_arm"], v["n_fast"], v["diff"] and round(v["diff"]["diff"], 2)) for d, v in r["days"].items()})
    print("VERDICT:", overall)


if len(sys.argv) > 1 and sys.argv[1] == "n2bins":
    n2_bins(sys.argv[2:])
    sys.exit(0)

if len(sys.argv) > 1 and sys.argv[1] == "n2":
    n2_main(sys.argv[2:])
    sys.exit(0)

if len(sys.argv) > 1 and sys.argv[1] == "n1table":
    n1_table(sys.argv[2:])
    sys.exit(0)

if len(sys.argv) > 1 and sys.argv[1] == "n1":
    n1_main(sys.argv[2:])
    sys.exit(0)

summ_p, root, out = sys.argv[1:4]
doc = json.load(open(summ_p))
BASE = doc["baseline"]
ENFORCE = ("adaptive", "fixed_kappa", "sweep")


def refusals(run_dir):
    ev = [r for r in S["rows"](Path(run_dir) / "routing_events.jsonl") if r.get("event_type") == "PARENT_SLICE"]
    by = {}
    for r in ev:
        why = r.get("refused_by")
        if why:
            k = str(why).split(" (")[0].split(": filled")[0].strip()          # "oms:insufficient margin: BYBIT", "oms:strategy kill switch active", "oms:PARENT_AHEAD_OF_..."
            by[k] = by.get(k, 0) + 1
    ahead = sum(n for k, n in by.items() if "AHEAD" in k)
    share = lambda word: (sum(n for k, n in by.items() if word in k) / len(ev)) if ev else None
    return {"slices": len(ev), "sent": sum(1 for r in ev if r.get("sent")), "refused_by": by, "ahead_refused": ahead, "ahead_share": ahead / len(ev) if ev else None,
            "margin_refused_share": share("insufficient margin"), "kill_switch_refused_share": share("kill switch")}


runs = {}
for name, r in doc["runs"].items():
    _, day, win, arm = name.split("_", 3)
    ref = refusals(Path(root) / name)
    a = r.get("adaptive") or {}
    enf = arm.removeprefix("fixed_").startswith(ENFORCE)
    v = None
    if enf:
        rec, ok = a.get("records") or 0, a.get("ok") or 0
        checks = {"enforced_share": (a.get("enforced") or 0) / rec if rec else 0.0, "clamp_share_of_ok": (a.get("ok_rows_at_the_clamp") or 0) / ok if ok else 1.0,
                  "ahead_share": ref["ahead_share"] or 0.0}
        v = {"exercised": checks["enforced_share"] >= 0.5 and checks["clamp_share_of_ok"] <= 0.5 and checks["ahead_share"] <= 0.10, **checks}
    runs[name] = {"window": f"{day}_{win}", "arm": arm, "refusals": ref, "exercised": v}

METRICS = ("arrival_cost_bps_fees_in", "arrival_impact_bps", "fee_bps", "completion", "p95_cost_bps", "unhedged_qty_time_weighted_base", "cost_per_unit_bps", "residual_time_p95_s", "maker_share")
get = {"arrival_cost_bps_fees_in": lambda r: (r["arrival"] or {}).get("cost_bps_fees_in"), "arrival_impact_bps": lambda r: (r["arrival"] or {}).get("impact_bps"),
       "fee_bps": lambda r: (r["arrival"] or {}).get("fee_bps")}
by = {}
for name, r in doc["runs"].items():
    by.setdefault(runs[name]["window"], {})[runs[name]["arm"]] = (r, runs[name])
arms = sorted({a for w in by.values() for a in w} - {BASE})
diff = {}
for arm in arms:
    for scope, wins in (("all_windows", sorted(by)), ("without_29_w1", [w for w in sorted(by) if w != "29_w1"])):
        for m in METRICS:
            g = get.get(m, lambda r, m=m: r.get(m))
            per, skipped = {}, {}
            for w in wins:
                if arm not in by[w] or BASE not in by[w]:
                    continue
                (ra, xa), (rb, _) = by[w][arm], by[w][BASE]
                if xa["exercised"] is not None and not xa["exercised"]["exercised"]:
                    skipped[w] = "NOT EXERCISED"
                    continue
                va, vb = g(ra), g(rb)
                if va is None or vb is None:
                    skipped[w] = "missing"
                    continue
                per[w] = va - vb
            diff[f"{arm}|{scope}|{m}"] = {"per_window": per, "skipped": skipped, "bootstrap": S["bootstrap"](list(per.values()))}
res = {"label": doc.get("label"), "baseline": BASE, "summary_file": summ_p, "runs": runs, "difference_vs_twap": diff,
       "signs": "arrival_cost / impact / fee: + = a cost; cost_per_unit_bps (mean pair net) and p95_cost_bps: + = a gain; completion, maker_share: + = more; unhedged, residual: + = worse"}
with open(out, "x") as f:
    json.dump(res, f, indent=1, default=str)
print(json.dumps({n: {"ahead": r["refusals"]["ahead_refused"], "slices": r["refusals"]["slices"], "exercised": (r["exercised"] or {}).get("exercised")} for n, r in sorted(runs.items())}, indent=0))
