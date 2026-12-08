"""Read-only summary of the Step 2 / Step 4 / Step 8a run folders on the VM (build instructions of 7 Dec). Aggregates only: counts, sums and hashes; no order id, no row is copied out.
A run wrapper, no logic: it reads what the runs wrote. Usage: python collect.py <frozen folder> > summary.json
Per run folder out_<name>: the exit code, the size on disk, order and fill counts, one decision hash (sha256 over the sha256 of the decision files, in name order), the end state from the manifest,
the ledger event counts that matter for the step (hedge, breaker, stop, refusal, residual), the economics gate, and for runs that wrote them the full-book cost rows and the cost-chain benchmarks."""
import collections
import hashlib
import json
import os
import statistics
import sys

DECISION_FILES = ("session_orders.jsonl", "session_fills.jsonl", "session_signals.jsonl", "session_decision_events.jsonl", "session_safety_events.jsonl", "session_intent_journal.jsonl",
                  "session_route_decisions.jsonl")
KEEP = ("HEDGE", "BREAKER", "STOP", "REFUS", "RESIDUAL", "KILL", "UNWIND", "DUPLICATE", "TIMEOUT", "LOSS", "ROUTE_CHECK", "PURPOSE")


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def lines(path):
    if not os.path.exists(path):
        return None
    with open(path, "rb") as fh:
        return sum(1 for _ in fh)


def rows(path):
    if os.path.exists(path):
        with open(path) as fh:
            for line in fh:
                if line.strip():
                    yield json.loads(line)


def quantiles(xs):
    xs = sorted(xs)
    if not xs:
        return {"n": 0}
    return {"n": len(xs), "mean": statistics.fmean(xs), "median": statistics.median(xs), "p95": xs[max(0, -(-95 * len(xs) // 100) - 1)], "min": xs[0], "max": xs[-1]}


def band(q):
    return "<=1" if q <= 1 else "<=5" if q <= 5 else "<=20" if q <= 20 else "<=100" if q <= 100 else ">100"


def one(d):
    out = {"done": open(d + ".done").read().strip() if os.path.exists(d + ".done") else None,
           "err_tail": open(d + ".err").read()[-300:] if os.path.exists(d + ".err") else None,
           "bytes": sum(os.path.getsize(os.path.join(d, f)) for f in os.listdir(d)) if os.path.isdir(d) else None}
    if not os.path.isdir(d):
        return out
    files = [n for n in DECISION_FILES if os.path.exists(os.path.join(d, n))]
    out["decision_files"] = files
    out["decision_sha256"] = hashlib.sha256(json.dumps([(n, sha(os.path.join(d, n))) for n in files]).encode()).hexdigest()
    out["orders"], out["fills"] = lines(os.path.join(d, "session_orders.jsonl")), lines(os.path.join(d, "session_fills.jsonl"))
    mp = os.path.join(d, "session_manifest.json")
    if os.path.exists(mp):
        m = json.load(open(mp))
        out["equity_at_book_mids_EXPLORATORY"] = m.get("equity_at_book_mids")
        out["positions"], out["residual_at_end"] = m.get("positions"), m.get("residual_at_end")
        out["ledger_events"] = {k: v for k, v in sorted((m.get("ledger_event_counts") or {}).items()) if any(w in k for w in KEEP)}
        out["fills_by_source"] = m.get("fills_by_source")
    gp = os.path.join(d, "economics_gate.json")
    if os.path.exists(gp):
        g = json.load(open(gp))
        out["economics_gate"] = {"decision": g.get("decision"), "failures": len(g.get("failures") or [])}
    rp = os.path.join(d, "session_run_record.json")
    if os.path.exists(rp):
        r = json.load(open(rp))
        out["run_record"] = {"wall_s": r.get("wall_s"), "data_span_s": r.get("data_span_s"), "replay_hashes": r.get("replay_hashes"),
                             "accounting_views_status": (r.get("accounting_views") or {}).get("status")}
    # hedge chains: age of the longest open residual, duplicate hedges, depth used twice, the full-book cost rows, the plan choice, the IOC policy rows
    safety = list(rows(os.path.join(d, "session_safety_events.jsonl")))
    cost = [x for x in safety if x.get("event_type") == "HEDGE_CHAIN_BOOK_COST"]
    if cost:
        refusal = collections.Counter(str(x.get("refusal")) for x in cost)
        over = sum(1 for x in cost for v, got in (x.get("per_venue") or {}).items() if got["quantity"] > (x.get("displayed_inside_cap") or {}).get(v, 0.0) + 1e-9)      # the Step 3 acceptance check
        calc = collections.defaultdict(list)                          # calculator price after fee, per venue and size band, for the comparison with the realised fills (below)
        for x in cost:
            for v, got in (x.get("per_venue") or {}).items():
                calc[(v, band(float(got["quantity"])))].append(float(got["taker_bps"]) + abs(got["average_price"] / x["far_touch"] - 1.0) * 1e4 if x.get("far_touch") else float("nan"))
        out["full_book_cost"] = {"rows": len(cost), "refusal": dict(refusal), "with_remainder": sum(1 for x in cost if float(x.get("remainder") or 0) > 1e-12),
                                 "gap_class": dict(collections.Counter(json.dumps(x.get("gap_class"), sort_keys=True) for x in cost).most_common(6)),
                                 "refused_venues": dict(collections.Counter(json.dumps(x.get("refused_venues"), sort_keys=True) for x in cost).most_common(6)),
                                 "venues_per_row": dict(collections.Counter(len(x.get("venues") or []) for x in cost)), "consumed_more_than_displayed": over,
                                 "calculator_cost_bps_fee_plus_walk_from_the_far_touch": {"%s|%s" % k: quantiles([y for y in v if y == y]) for k, v in sorted(calc.items())}}
        plans = [x["plan_choice"] for x in cost if x.get("plan_choice")]
        if plans:
            out["plan_choice"] = {"rows": len(plans), "chosen": dict(collections.Counter(str(p.get("chosen")) for p in plans).most_common(8)),
                                  "on_fixed_pair": dict(collections.Counter(p["on_fixed_pair"]["reason"] for p in plans)),
                                  "enforced_rows": sum(1 for x in cost if x.get("plan_enforced")),
                                  "tighter_than_rule": sum(1 for x in cost if x.get("plan_enforced") and x["plan_enforced"]["limit"] != x["plan_enforced"]["rule_cap"]),
                                  "dropped": dict(collections.Counter(json.dumps(p.get("dropped"), sort_keys=True) for p in plans).most_common(5))}
    opened = collections.Counter(x.get("chain_id") for x in safety if x.get("event_type") == "HEDGE_CHAIN_OPENED")
    out["hedge_chains"] = {"opened": len(opened), "chain_ids_opened_twice": sum(1 for c in opened.values() if c > 1)}
    # Step 8a: per chain, the time from the maker fill to the end of the open residual (HEDGED, or RECONCILED after an unwind), the largest residual seen once a hedge was sent, and the
    # chains that took longer than the deadline (2.0 s, the plan block's ASSUMED deadline). Counts and extremes only.
    first, closed, last_state, trans, worst = {}, {}, {}, collections.Counter(), 0.0
    for x in safety:
        if x.get("event_type") != "HEDGE_STATE":
            continue
        c, to = x.get("chain_id"), x.get("to_state")
        trans[str(x.get("from_state")) + ">" + str(to)] += 1
        first.setdefault(c, x["ts_ns"])
        last_state[c] = to
        if to in ("HEDGED", "RECONCILED"):
            closed.setdefault(c, x["ts_ns"])
        elif to not in ("HEDGE_PENDING", "SUBMITTED") or x.get("retries"):             # a residual that is still open after the first send came back
            worst = max(worst, abs(float(x.get("residual_qty") or 0.0)))
    if first:
        ages = [(closed[c] - first[c]) / 1e9 for c in closed]
        breach = [x for x in safety if x.get("event_type") == "RESIDUAL_LIMIT_BREACH"]
        out["hedge_stress"] = {"chains": len(first), "transitions": dict(sorted(trans.items())), "chains_not_closed_at_end": dict(collections.Counter(v for c, v in last_state.items() if c not in closed)),
                               "seconds_from_maker_fill_to_closed": quantiles(ages), "chains_over_the_2s_deadline": sum(1 for a in ages if a > 2.0),
                               "largest_residual_after_the_first_send_base": worst,
                               "residual_detected": sum(1 for x in safety if x.get("event_type") == "RESIDUAL_DETECTED"),
                               "residual_limit_breaches": len(breach), "largest_breach_residual_base": max((abs(float(x.get("residual_base") or 0)) for x in breach), default=0.0),
                               "longest_breach_elapsed_s": max((float(x.get("elapsed_ns") or 0) / 1e9 for x in breach), default=0.0),
                               "unwind_intents": sum(1 for x in safety if x.get("event_type") == "UNWIND_INTENT"),
                               "rejects_classified": dict(collections.Counter(str(x.get("classified")) for x in safety if x.get("event_type") == "ORDER_REJECT_CLASSIFIED"))}
    drill = fault_drill_timing(safety, list(rows(os.path.join(d, "session_fills.jsonl"))))          # 8 Dec gaps, batch 6: time to detect and time to a safe state, per faulted chain
    if drill:
        out["fault_drill_timing"] = drill
    est = [x["estimate"] for x in cost if x.get("estimate")]                  # Step 6: the hedge-cost estimate rows and the calibration block of the lifecycle report (aggregates)
    if est:
        out["hedge_cost_estimate"] = {"rows": len(est), "confidence_overall": dict(collections.Counter(str((e.get("confidence") or {}).get("overall")) for e in est))}
    for name in sorted(os.listdir(d)):
        if name.endswith(".json") and os.path.getsize(os.path.join(d, name)) < 50_000_000:
            try:
                doc = json.load(open(os.path.join(d, name)))
            except ValueError:
                continue
            if isinstance(doc, dict) and "hedge_cost_calibration" in doc:
                out["hedge_cost_calibration"] = {"file": name, **doc["hedge_cost_calibration"]}
    chain = list(rows(os.path.join(d, "session_cost_chain.jsonl")))
    if chain:
        by = collections.defaultdict(list)
        for x in chain:
            v = x.get("vs_cost_calculator_bps")
            if isinstance(v, (int, float)):
                by[(str(x.get("hedge_venue", x.get("venue"))), band(float(x.get("qty", x.get("quantity", 0)) or 0)))].append(v)
        gap = [(x["h3_ts"] - x["h2_ts"]) * 1e3 for x in chain if x.get("h3_ts") and x.get("h2_ts")]
        drift = [x["routing_drift_bps"] for x in chain if isinstance(x.get("routing_drift_bps"), (int, float))]
        out["routing"] = {"decision_to_arrival_ms": quantiles(gap), "children_over_20_ms": sum(1 for g in gap if g > 20.0), "routing_drift_bps": quantiles(drift),
                          "routing_drift_zero": sum(1 for v in drift if v == 0.0), "routing_drift_against_us": sum(1 for v in drift if v > 0.0)}
        out["cost_chain"] = {"rows": len(chain), "keys": sorted(chain[0])[:60],
                             "calculator_minus_realised_bps_by_venue_and_size": {"%s|%s" % k: quantiles(v) for k, v in sorted(by.items())}}
    return out


NORMAL_HEDGE_STATES = ("MAKER_FILLED", "HEDGE_PENDING", "SUBMITTED", "HEDGED", "RECONCILED")


def fault_drill_timing(safety, fills):
    """8 Dec gaps, batch 6 (audit: fault drills with time to detect and time to a safe state). Records only; event time (the replay clock), seconds.
    A faulted chain = a hedge chain that entered any state outside MAKER_FILLED, HEDGE_PENDING, SUBMITTED, HEDGED, RECONCILED.
    time to detect = its first such state minus the hedge send (SUBMITTED) before it: how long the fault went unseen.
    time to new risk stopped = from that state to the first HEDGE_ALARM, kill switch ACTIVE or breaker TRIPPED at or after it and before the next chain opens (only where one came).
    time to safe = from that state to the first time the booked net position across venues (signed fills) is zero and stays zero until the next chain opens (or the run ends):
    a late fill that re-opens the net (a ghost hedge) moves the safe time to its flatten. With the strategy's other chains in flight this is an upper bound."""
    hs = sorted((x for x in safety if x.get("event_type") == "HEDGE_STATE"), key=lambda x: x["ts_ns"])
    sent, abnormal = {}, {}
    for x in hs:
        c, to = x.get("chain_id"), str(x.get("to_state"))
        if to == "SUBMITTED":
            sent[c] = x["ts_ns"]
        elif to not in NORMAL_HEDGE_STATES and c not in abnormal:
            abnormal[c] = (x["ts_ns"], to, sent.get(c))
    if not abnormal:
        return None
    opens = sorted(x["ts_ns"] for x in safety if x.get("event_type") == "HEDGE_CHAIN_OPENED")
    stops = sorted(x["ts_ns"] for x in safety if x.get("event_type") == "HEDGE_ALARM" or (x.get("event_type") == "KILL_SWITCH_STATE_TRANSITION" and x.get("state") == "ACTIVE")
                   or (x.get("event_type") == "BREAKER_STATE_TRANSITION" and x.get("state") == "TRIPPED"))
    net, path = 0.0, []
    for f in sorted(fills, key=lambda f: f["ts_ns"]):
        net += float(f.get("fill_quantity") or 0.0) * (1.0 if str(f.get("side")).upper() == "BUY" else -1.0)
        path.append((f["ts_ns"], round(net, 9)))
    detect, stopped, safe, first_state, never = [], [], [], collections.Counter(), 0
    for c, (t, to, s) in abnormal.items():
        first_state[to] += 1
        if s is not None:
            detect.append((t - s) / 1e9)
        nxt = next((o for o in opens if o > t), None)
        st = next((u for u in stops if u >= t and (nxt is None or u < nxt)), None)      # a stop after the next chain opens belongs to something else
        if st is not None:
            stopped.append((st - t) / 1e9)
        before = [n for ts, n in path if ts <= t]
        flat_at = t if (before[-1] if before else 0.0) == 0.0 else None
        for ts, n in path:
            if ts <= t or (nxt is not None and ts >= nxt):
                continue
            flat_at = ts if n == 0.0 else None
        if flat_at is None:
            never += 1
        else:
            safe.append((flat_at - t) / 1e9)
    return {"faulted_chains": len(abnormal), "first_abnormal_state": dict(first_state), "seconds_to_detect": quantiles(detect),
            "seconds_to_new_risk_stopped": quantiles(stopped), "chains_with_a_stop": len(stopped),
            "seconds_to_safe": quantiles(safe), "not_safe_before_the_next_chain_or_end": never,
            "rule": "detect = first abnormal hedge state - the send before it; stopped = to the first HEDGE_ALARM / kill ACTIVE / breaker TRIPPED before the next chain opens; safe = to booked net zero, held until the next chain opens"}


def main(root):
    names = sorted(n for n in os.listdir(root) if n.startswith("out_") and os.path.isdir(os.path.join(root, n)))
    also = sorted({n.rsplit(".", 1)[0] for n in os.listdir(root) if n.startswith("out_") and n.endswith((".done", ".err"))} - set(names))
    doc = {"folder": os.path.basename(root.rstrip("/")), "heads": open(os.path.join(root, "heads.txt")).read().split("\n")[:2] if os.path.exists(os.path.join(root, "heads.txt")) else None,
           "all_done": os.path.exists(os.path.join(root, "all.done")), "runs": {n: one(os.path.join(root, n)) for n in names + also}}
    hashes = {n: r.get("decision_sha256") for n, r in doc["runs"].items()}
    doc["equal_decision_hash"] = {a + " = " + a + "_r2": hashes[a] == hashes[a + "_r2"] for a in list(hashes) if a + "_r2" in hashes and hashes[a] and hashes[a + "_r2"]}
    doc["equal_decision_hash"].update({a + " = " + b: hashes[a] == hashes[b] for a, b in (("out_step4_r1", "out_step4_r2"),) if hashes.get(a) and hashes.get(b)})
    print(json.dumps(doc, indent=1, default=str))


if __name__ == "__main__":
    main(sys.argv[1])
