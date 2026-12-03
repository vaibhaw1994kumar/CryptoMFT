"""Step 5a (i) run wrapper: runs crypto_stat_arb.ems.venue_selector on the inputs of HAND_WORKED_EXAMPLE.md and compares each result with the hand value. No logic of its own beyond
building the inputs; the hedge slippage uses the core OrderBook.walk and the formula COPIED from session.route_inputs for this check only (not a second implementation;
route_inputs itself is not exercised here: tests/test_phase3.py covers it). Run from Newproject/:
  PYTHONPATH=crypto_MFT_arb_platform/src python3.12 -I out/integration/client_proof/router/hand_worked/check_hand_worked.py <src_dir>
(the optional src_dir puts a frozen copy first on the path)."""
import json, sys
from decimal import Decimal
from pathlib import Path

if len(sys.argv) > 1:
    sys.path.insert(0, sys.argv[1])
from crypto_stat_arb.models import Side
from crypto_stat_arb.orderbook import OrderBook
from crypto_stat_arb.ems import venue_selector as vs

HERE = Path(__file__).resolve().parent
TOL = 1e-9
rows = []


def check(name, got, want):
    ok = (abs(got - want) <= TOL) if isinstance(want, float) and isinstance(got, (int, float)) else got == want
    rows.append({"claim": name, "hand": want, "code": got, "result": "PASS" if ok else "FAIL"})


INST = "SOL-USDT-PERP"
FEES = {"BYBIT": (1.0, 3.2), "BINANCE": (0.0, 1.7), "OKX": (2.0, 5.0)}            # (maker, taker) bps; OKX ASSUMED
BIDS = {"BYBIT": {"100.00": "0.4", "99.99": "1.0"}, "BINANCE": {"100.00": "0.2", "99.99": "0.2", "99.98": "5"}, "OKX": {"100.00": "2"}}
QTY = Decimal("1.0")
PASSES = ("account_confirmed", "position_mode_ok", "margin_reserved")


def slippage(venue):
    b = OrderBook(venue, INST, bids={Decimal(p): Decimal(q) for p, q in BIDS[venue].items()}, asks={Decimal("100.05"): Decimal("10")})
    filled, vwap = b.walk(Side.SELL, QTY, Decimal(0))
    start = max(b.bids)
    return float((vwap - start) / start * 10_000) * -1 + 0.0 if filled >= QTY else None


SLIP = {v: slippage(v) for v in FEES}
for v, want in (("BYBIT", 0.6), ("BINANCE", 1.4), ("OKX", 0.0)):
    check(f"1 slippage {v} (bps)", SLIP[v], want)


def states(override=None):
    override = override or {}
    out = []
    for v in FEES:
        for r in ("rest", "hedge"):
            kw = dict(contract_permitted=True, feed_healthy=True, inventory_ok=True, lot_tick_notional_ok=True, message_budget_ok=True, pair_owner_ok=True)
            kw.update(override.get((v, r), {}))
            out.append(vs.VenueRoleState(v, r, **kw))
    return out


def costs():
    return [vs.RouteCost(rv, hv, {"maker_bps": FEES[rv][0], "hedge_taker_bps": FEES[hv][1], "hedge_slippage_bps": SLIP[hv], "adverse_bps": None, "miss_cost_bps": None,
                                  "latency_drift_bps": None, "funding_bps": None, "capital_bps": None, "tail_risk_bps": None, "residual_risk_bps": None})
            for rv in FEES for hv in FEES if rv != hv]


FIXED = ("BYBIT", "BINANCE")
r1 = vs.rank_routes(states(), costs(), fixed=FIXED, not_evaluable_passes=PASSES)
tot = {(r["rest"], r["hedge"]): r["score"]["total_bps"] for r in r1["routes"]}
for pair, want in ((("BINANCE", "BYBIT"), 3.8), (("BYBIT", "BINANCE"), 4.1), (("BINANCE", "OKX"), 5.0), (("OKX", "BINANCE"), 5.1), (("OKX", "BYBIT"), 5.8), (("BYBIT", "OKX"), 6.0)):
    check(f"1a total {pair[0]}->{pair[1]} (bps)", tot[pair], want)
check("1a six routes, none self-paired", sorted(tot), sorted((a, b) for a in FEES for b in FEES if a != b))
check("1a best", r1["best"], {"rest": "BINANCE", "hedge": "BYBIT"})
check("1a best_differs_from_fixed", r1["best_differs_from_fixed"], True)
check("1a fixed minus best (bps)", tot[FIXED] - tot[("BINANCE", "BYBIT")], 0.3)
check("1a terms not evaluated", r1["routes"][0]["score"]["not_evaluable"], ["adverse_bps", "miss_cost_bps", "latency_drift_bps", "funding_bps", "capital_bps", "tail_risk_bps", "residual_risk_bps"])

r1b = vs.rank_routes(states({("BINANCE", "rest"): {"message_budget_ok": False}}), costs(), fixed=FIXED, not_evaluable_passes=PASSES)
by = {(r["rest"], r["hedge"]): r for r in r1b["routes"]}
check("1b BINANCE->BYBIT reasons", by[("BINANCE", "BYBIT")]["reasons"], ["rest:BINANCE:MESSAGE_BUDGET_EXHAUSTED"])
check("1b best", r1b["best"], {"rest": "BYBIT", "hedge": "BINANCE"})
check("1b best_differs_from_fixed", r1b["best_differs_from_fixed"], False)

r1c = vs.rank_routes(states({("BINANCE", "rest"): {"feed_healthy": False}, ("BINANCE", "hedge"): {"feed_healthy": False}}), costs(), fixed=FIXED, not_evaluable_passes=PASSES)
check("1c eligible routes", sorted((r["rest"], r["hedge"]) for r in r1c["routes"] if r["eligible"]), [("BYBIT", "OKX"), ("OKX", "BYBIT")])
check("1c fixed route reasons", r1c["fixed_route"]["reasons"], ["hedge:BINANCE:FEED_NOT_HEALTHY"])
check("1c best", r1c["best"], {"rest": "OKX", "hedge": "BYBIT"})
fb_ok = vs.route_fallback(r1c["best"], "", r1c["fixed_route"])
check("1c fallback, revalidation passed", (fb_ok["action"], fb_ok["rest"], fb_ok["hedge"], fb_ok["reason"]), ("ROUTE", "OKX", "BYBIT", "DYNAMIC_CHOICE"))
fb_no = vs.route_fallback(r1c["best"], "REVALIDATION_FAILED", r1c["fixed_route"])
check("1c fallback, revalidation failed and fixed not eligible", (fb_no["action"], fb_no["block_new_entries"], fb_no["fixed_reasons"]), ("NO_ROUTE", True, ["hedge:BINANCE:FEED_NOT_HEALTHY"]))

r1d = vs.rank_routes(states(), costs(), fixed=FIXED)
check("1d no route eligible without the passes", (r1d["best"], sum(r["eligible"] for r in r1d["routes"])), (None, 0))
check("1d reasons of BYBIT->BINANCE", r1d["routes"][[(r["rest"], r["hedge"]) for r in r1d["routes"]].index(FIXED)]["reasons"],
      [f"{role}:{v}:{c}:NOT_EVALUABLE" for role, v in (("rest", "BYBIT"), ("hedge", "BINANCE")) for c in ("ACCOUNT_NOT_CONFIRMED", "MARGIN_NOT_RESERVABLE", "POSITION_MODE_MISMATCH")])

# Example 2: the split hedge
TV = [vs.TakerVenue("BYBIT", True, 3.2, ((100.00, 0.4), (99.99, 1.0))), vs.TakerVenue("BINANCE", True, 1.7, ((100.00, 0.2), (99.99, 0.2), (99.98, 5.0))),
      vs.TakerVenue("OKX", True, 5.0, ((100.02, 0.5), (100.00, 2.0)))]
s2 = vs.split_hedge("BYBIT", INST, "sell", 1.0, TV)
check("2 pieces", {k: round(v, 12) for k, v in s2["pieces"].items()}, {"BINANCE": 0.5, "OKX": 0.5})
check("2 excluded", s2["excluded"], ["BYBIT"])
check("2 reason", s2["reason"], "SPLIT")
check("2 unplaced", s2["unplaced"], 0.0)
check("2 average effective price", s2["average_effective_price"], 99.97249568)
s2r = vs.split_hedge("BYBIT", INST, "sell", 1.0, TV, rules={"BINANCE": (0.01, 0.01, 5.0), "OKX": (0.01, 0.01, 5.0)})
check("2 with venue rules", ({k: round(v, 12) for k, v in s2r["pieces"].items()}, s2r["reason"]), ({"BINANCE": 0.5, "OKX": 0.5}, "SPLIT"))
s2m = vs.split_hedge("BYBIT", INST, "sell", 1.0, TV, rules={"BINANCE": (0.01, 0.01, 5.0), "OKX": (0.01, 1.0, 5.0)})
check("2 OKX minimum 1.0 moves its piece", ({k: round(v, 12) for k, v in s2m["pieces"].items()}, s2m["reason"], s2m["unplaced"]), ({"BINANCE": 1.0}, "ONE_VENUE", 0.0))
out1 = {"BINANCE": {"sent": 0.5, "filled": 0.0, "failure": "margin_insufficient"}, "OKX": {"sent": 0.5, "filled": 0.5, "failure": ""}}
st = vs.settle_split_hedge(1.0, out1)
check("2 settle, one failure", (st["filled"], st["residual"], st["action"], st["retry_venues"]), (0.5, 0.5, "RETRY", ["OKX"]))
st = vs.settle_split_hedge(1.0, out1, correlation_groups={"BINANCE": "tokyo", "OKX": "tokyo"})
check("2 settle, correlated group", (st["action"], st["excluded"].get("OKX"), st["correlated"]), ("UNWIND", "CORRELATED:tokyo", True))
st = vs.settle_split_hedge(1.0, {"BINANCE": {"sent": 0.5, "filled": 0.0, "failure": "margin_insufficient"}, "OKX": {"sent": 0.5, "filled": 0.0, "failure": "margin_insufficient"}})
check("2 settle, same non-retryable cause twice", (st["action"], st["correlated"], st["residual"]), ("UNWIND", True, 1.0))

# Example 3: the decision record
import dataclasses
def inputs_of(sts, passes=PASSES):
    return {"states": [dataclasses.asdict(s) for s in sts], "costs": [dataclasses.asdict(c) for c in costs()], "fixed": list(FIXED), "not_evaluable_passes": list(passes)}
s1c = states({("BINANCE", "rest"): {"feed_healthy": False}, ("BINANCE", "hedge"): {"feed_healthy": False}})
rec0 = vs.route_record(0, 1_000, r1, inputs_of(states()), {"model": "hand worked"}, vs.ROUTE_CHAIN_GENESIS)
rec1 = vs.route_record(1, 2_000, r1c, inputs_of(s1c), {"model": "hand worked"}, rec0["hash"])
check("3 chain verifies", vs.verify_route_chain([rec0, rec1])["ok"], True)
bad = json.loads(json.dumps(rec0, default=str))
bad["inputs"]["costs"][0]["terms"]["maker_bps"] = 9.9
v = vs.verify_route_chain([bad, rec1])
check("3 a changed term is caught", (v["ok"], v["first_bad_seq"], v["why"]), (False, 0, "hash does not recompute (the record was changed)"))
for name, rec, want in (("1a", rec0, r1), ("1c", rec1, r1c)):
    check(f"3 record {name} reproduces its decision", json.loads(json.dumps(vs.reproduce_route_decision(json.loads(json.dumps(rec, default=str))), default=str)), json.loads(json.dumps(want, default=str)))

n_fail = sum(r["result"] == "FAIL" for r in rows)
(HERE / "hand_worked_check.json").write_text(json.dumps({"label": "mechanics only, inputs ASSUMED", "claims": rows, "pass": len(rows) - n_fail, "fail": n_fail}, indent=1, default=str))
for r in rows:
    print(r["result"], r["claim"], "" if r["result"] == "PASS" else f"hand={r['hand']} code={r['code']}")
print(f"SUMMARY pass={len(rows) - n_fail} fail={n_fail}")
