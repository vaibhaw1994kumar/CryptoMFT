# Block G, 11 Dec 2026: results

Order: the owner's "BLOCK G, 11 DEC (revised after the second pass)", carried out in its order: G0, G8, G4 and G5 (docs), G1, G3, G6, G7, G2.

Rules applied throughout:
- Extend only.
- Every new behaviour sits behind a switch and is off by default. The one exception is G5's pair-parent refusal: a validation the order asks for, with no switch.
- No tuning. Nothing is turned on in v1_20.

Every P&L or cost figure is EXPLORATORY: simulated fills, the named profile, size and days, Bybit Supreme 0.00 / 3.00 bps and Binance VIP 9 0.00 / 1.70 bps (ASSUMED tiers).

## Reuse note (EXISTS / CHANGE / NEW)

**Process breach, stated first.** For G8 and G6 the search below was done before any code, during the G0 reading. This note was written into this file only after the G8 core edits and the G6 register edit had been made, which breaks "no note, no code". The G3a row was also added just after the G3a code, not before it. No code for G1a to G1d, G2 or G3b was written before this note.

How I searched:
- read `ems/venue_selector.py` (`adaptive_child`, `book_eta`, `depth_form_eta`, `measured_waiting_sigma`, the `ADAPTIVE_*` constants);
- read `session.py` (`_sor_parent_setup`, `_sor_adaptive`, `_sor_adaptive_check`, `_sor_adaptive_check_n4`, `_sor_require_test_profile`, the session-start enforce check for `execution.hedge`);
- read `oms.py` (`OMS.__init__` hedge-controller block, `_hedge_adaptive_decide`);
- read `ems/config.py` (`_validate_hedge_adaptive`, `HEDGE_ADAPTIVE_*`);
- read `new_backtest/impact_fit.py` (C1 `DATE_REGISTER`, `assert_final_score_allowed`) and `new_backtest/impact_prep.py` (`s4_formula_inputs`, `_s4_formula_sigma_eta`: the N6 offline eta0 / sigma0 fit);
- grep for `eta0`, `sigma0`, `normal_horizon_s`, `risk_basis`, `book_fit`, `delta`, `DATE_REGISTER`, `holdout`.

| Item | EXISTS | CHANGE | NEW |
|---|---|---|---|
| G8b/c eta0 basis, both controllers | Settings checks: `_sor_adaptive_check` (parent), `_validate_hedge_adaptive` and the OMS init check (hedge leg), the session-start enforce check. Records: `_sor_adaptive` and `_hedge_adaptive_decide`. No existing function compares a stated measurement basis with a controller's own. | `eta0_basis` is added to `ADAPTIVE_SETTINGS_OPTIONAL` and `HEDGE_ADAPTIVE_OPTIONAL`. The enforce refusal goes into the existing checks. The record gains `eta0_basis` and `path`. One branch in `_hedge_adaptive_decide`: a decision whose side differs from a one-sided basis is today's single hedge. | Two pure functions in `ems/venue_selector.py`. `eta0_basis_problem` checks the block's shape. `adaptive_basis_check` compares the two bases and gives the enforce refusal. One function serves all three controllers, so there is no second copy. `TradingSession._sor_adaptive_basis` gives a parent's own basis, for its two callers. |
| G1e enforce refused on delta ≠ 1 or book_fit | The same enforce checks. | The same `adaptive_basis_check`; no separate function. | none |
| G5 risk basis per kind of parent | The one-leg "outright only" check in `_sor_parent_setup`. The hedge leg's "outright only" in `_validate_hedge_adaptive`. | Both parent rules move into `_sor_adaptive_check`: one-leg needs outright (unchanged text); a pair parent needs gap (new). | none |
| G8e hedge-leg eta0 / sigma0 candidates | The HEDGE_ADAPTIVE rows of the 11 Dec smoke. `impact_prep.s4_formula_inputs` is the nearest fit, but it runs on tapes, not on ledger rows. | none | No stored code. A one-off read of the stored rows (2 decisions, written again in the `_t60` arm); the command is in G8e. |
| G6 holdout register | impact_fit C1 `DATE_REGISTER`, `_REGISTERED_DAYS`, `assert_final_score_allowed`. | Data `CONTROLLER_FIT_REGISTER`. `assert_final_score_allowed` gains optional `start_utc` / `end_utc` and refuses any overlap with a registered fit or selection window. | none (no new function) |
| G4 / G5 docs | `docs/strategy_contract.md` | A new section in it. | none |
| G3a cost contract in the record | `_sor_adaptive` already records `sigma_source`, `lambda_from`, `units`; `_hedge_adaptive_decide` the same. Neither records fit days, interval or status. Searched: `estimates`, `fit_days`, `interval`, `"status": "OBSERVATIONAL"`. | Both records gain one key, `estimates`. | One pure function, `ems/venue_selector.adaptive_estimates`, used by both callers. |
| G2 ablation arm | `speed_s3/run_speed.sh` has the arms `twap`, `adaptive`, `uz_lt`, `mr_lt`. The last two also change the risk source, so m is not isolated. | One arm, `adaptive_lt`, and the eta0 basis in every adaptive arm (a run wrapper, no logic). | none |
| G1a-c exact path, G3b check | none in src. | waits on the owner (questions below). | Proposed: functions in `new_backtest/impact_fit.py`, asked of the owner. |

Duplicates seen, none added:
- The hedge leg's enforce refusal is checked twice: in `ems/config._validate_hedge_adaptive` (profile path) and in `OMS.__init__` (an OMS built without ExecutionConfig). Both call the same `adaptive_basis_check`, so the rule lives once.

## State of each item (12 Dec 2026)

Commits: core **085b6c6**; the outer hashes are in the last section. Starting point: core c3c7f51, outer 29c5395.

| Item | State |
|---|---|
| G0 | Done |
| G8 b, c, d | Built, off in every profile |
| G8e, G8f | Done. The candidates rest on one book instant, so they are INSUFFICIENT |
| G4, G5 | Done (`docs/strategy_contract.md`, last section). The emergency-residual line was wrong and is corrected |
| G1e | Built |
| G1a to G1d | **Waits on the owner's yes** to the research function |
| G3a | Built |
| G3b | Done as a one-off read; no code stored |
| G3c | **Proposal, waits on the owner's yes.** No code |
| G6 | Built and tested |
| G7 | Drafted; **the owner's numbers are blank**, so it is not in force |
| G2 | Set up and queued; **not read**, because G7 is not in force |

## G0. Preflight
- Heads at the start: outer 29c5395, core c3c7f51. Other sessions had uncommitted files in the tree; they are untouched. Both named results files exist.

**Runs on the sinh path with a non-linear horizon:**

| Runs | Why | Count |
|---|---|---|
| S3 `adaptive_d05`, `adaptive_d08` on 29 Oct, 30 Oct and 3 Dec, w1 and w2 | delta 0.5 and 0.8 | 12 |
| N5 `mr_lt_dd_ad` 29 w1 | book_fit | 1 |
| N5 `mr_lt_dd_ad` 29 w2 and 30 w1 (stopped, partial) | book_fit | 2 |
| N4 smoke `mr_lt_dd_ad` 29 w1 | book_fit | 1 |

`mr_lt_d040` and `mr_lt_d048` were listed for N5 and never ran. N6's formula arm uses delta 1. In the `mr_lt_dd_ad` smoke the depth form never fired, so its eta was the book walk throughout.

**The interval eta0 and sigma0 came from, beside the interval that used them.** Every run used the same pair: the S1 shadow, 29 Oct w1, a buy parent, dt **300 s**, Binance bids, the fixed child (median 855 SOL), sigma of the gap.

| Runs that used them | Interval used | Same basis? |
|---|---|---|
| S2 shadow; S3 adaptive arms; N4 smoke; N5 arms | 300 s | Yes |
| S3 `sweep` | 3,600 s | No: dt (its single decision takes everything, so T* did not matter) |
| 11 Dec hedge smoke, all four adaptive arms | 0.5 s | No: dt, quantity and risk (a gap sigma for outright risk) |
| 11 Dec `one_leg_adaptive` | 120 s | No: dt, venue (Bybit), side (asks) and risk |

The S1 medians are eta 0.00095499 and sigma 0.0041384. The runs exported eta0 0.0009567, about 0.2% higher; I found no stored file that gives that figure.

## G8. Eta basis
- **b, c.** `eta0_basis {dt_s, venue, side, quantity_rule, days}` is read by both settings blocks. `side` is the side of the book that was walked: bid, ask, or both. Absent, shadow writes "eta0 basis not stated" and enforce is refused. A different dt, venue or side is refused in enforce and recorded in shadow.
- **DEVIATION 1, for the owner to confirm.** The order says a side mismatch means "enforce refused". A hedge leg can go either way, and its side is not known at start. So a one-sided basis may start in enforce on the hedge leg, and a hedge that walks the other side is sent whole at once (today's single hedge), with the reason on the row. Refusing at start would have forced a basis that claims both sides.
  - Consequence: on a bid-only basis an enforce session hedges SELLs with the controller and BUYs with the fixed single hedge. Any comparison of such a run mixes two policies.
  - Cost of the strict form: the G8f `enforce_t60` arm would not have started, because no honest two-sided basis exists.
- **Not covered by the order.** The basis does not state which risk sigma0 measured. A gap sigma0 on an outright controller would pass. I recommend adding it; not built, question below.
- **Arms that no longer start in enforce:** `sweep`, `adaptive_d05`, `adaptive_d08`, `mr_lt_d040`, `mr_lt_d048`, `mr_lt_dd_ad`. The wrapper says so.
- **Committed wrappers that no longer start as committed**, because they set enforce with no `eta0_basis`: `optexec_11dec/smoke/run_smoke.sh` (`hedge_enforce`, `hedge_enforce_t60`) and `sor_ems_build_7dec/gates/pair_s1.sh`. Their stored outputs stand. Found by a search of `out/integration` for enforce settings; I did not change them.
- **d.** T* equals T0 to 1e-9 for all three controllers: `test_fill_triggered.py::...::test_g8d_t_star_equals_t0_on_the_stated_basis`, `test_phase3.py::SorPart7Fix::test_g8d_pair_parent_...` and `::test_g8d_one_leg_parent_...`.

**e. Candidate eta0 and sigma0 for the hedge leg. OBSERVATIONAL, INSUFFICIENT.**

| Size band | Rows | eta (median) | sigma (median) |
|---|---|---|---|
| 0.50 SOL | 1 | 2.55846e-06 | 0.00182574 |
| 1.50 SOL | 1 | 2.55846e-06 | 0.00182574 |

- Source: the `hedge_shadow` rows of the 11 Dec smoke (the `_t60` arm repeats them), dt 0.5 s, Binance bids, the whole hedge left. Day used: 29 Oct 2026.
- Both rows come from one book instant (09:59:07 UTC), so this is one observation. eta is equal in both bands because `book_eta` depends on the density near the touch, and both sizes sit inside the same two levels.
- Both are SELL hedges. Nothing was measured on the ask side.
- They are fit for a mechanics smoke and for nothing else.

The read, run from `Newproject/`:
```python
import json, statistics as st
for a in ("hedge_shadow", "hedge_shadow_t60"):
    rows = [json.loads(l) for l in open(f"out/integration/optexec_11dec/smoke/out_{a}/routing_events.jsonl")]
    by = {}
    for x in rows:
        if x.get("event_type") == "HEDGE_ADAPTIVE": by.setdefault(x["remaining"], []).append((x["eta_used"], x["sigma"]))
    for q, v in sorted(by.items()): print(a, q, len(v), st.median(e for e, _ in v), st.median(g for _, g in v))
```

**f. The two t60 arms, rerun on that basis** (core 085b6c6; `g8f/run_g8f.sh`; v1_22 TEST, 29 Oct first 20 min, size 1, the USD 25,000 parent). Smoke mechanics only; also the one real smoke of the new key.

| | 11 Dec t60 | G8f t60 |
|---|---|---|
| T* at the first decision (T0 60 s) | 7.03 s | **60.0 s** |
| First child of 0.50 / 1.50 SOL | 0.07 / 0.21 | 0.05 / 0.15 |
| kappa x tau | 1.21 | 0.14 |
| Basis check on the row | not written | "matches" on every row |

- **Shadow:** orders are byte-identical to the 11 Dec `hedge_off` arm, and the 4 fills are equal apart from the ledger row id.
- **Enforce:** 20 decisions, 20 hedge children, 2.00 SOL hedged, nothing left. The last fill is at +4.506 s, inside the 4.9 s limit. Economics RECONCILED, 0 gate failures.
- With T* far beyond the 4.9 s deadline, the path is close to an even split: the deadline sets the speed, not T0.
- T* equal to T0 is true by construction here, because the basis is that same book. It confirms the arithmetic, not that 60 s is a good horizon.
- While checking the files I opened `session_pair_economics.json` of both enforce arms and saw part of its totals. No comparison of results is drawn from them.
- The 11 Dec arms are marked in `../optexec_11dec/BUILD_RESULTS.md`.

## G4 and G5. The contract
`docs/strategy_contract.md`, section "The speed controllers: state, actions and risk". Every test and function it cites was checked to exist.
- **30 gaps with no test:** hedge leg 13, pair parent 11, one-leg parent 4, algebra 2. None was filled; the order asks for a list.
- The gaps I would close first:
  1. A pair parent's `filled_qty` is never reduced when a failed hedge unwinds the fill. The parent then counts a pair it no longer holds and buys less than its target.
  2. A late fill after the remainder was sent again takes the parent above its quantity.
  3. The 30 s sigma has no age check. A venue that went quiet returns its last value, and the missing-sigma fallback does not start.
  4. Most S1 and N4 slice tests run a pair parent on outright risk, which a session now refuses.
- **G5 correction.** The review says the emergency residual is priced as z x sigma x sqrt(time left) x quantity x price by the plan chooser. In the code, no quantile sizes it: the unwind sends the whole residual at once and reads no sigma. The chooser has a term of that form, but for a hedge being placed, over the plan's deadline, and only with `risk_pricing` set.
- **DEVIATION 3.** The pair-parent refusal has no switch of its own. It acts only when `sor.parent.algo.adaptive` is set, which no profile does.
- Tests: a gap basis is refused on a hedge leg and on a one-leg parent; an outright basis is refused on a pair parent.

## G1. Non-linear path
- **e is built.** Enforce is refused when delta is not 1 or eta_source is book_fit. Shadow runs and its record says "sinh path, non-linear horizon".
- **a to d have not started.** They need the owner's yes to the research function.

## G3. Cost contract
- **a is built.** Each record has `estimates`: value, unit, source, fit days, interval, status and basis for eta0, sigma0, lambda, eta and sigma, and for the risk table, depth form, liquidity timing, drift and arrival depth when used. A field that a settings block does not state reads "not stated". Live inputs read status LIVE.
- **b.** See "G3b" below.
- **c, proposal only.** When an input's interval is wider than a stated band, the controller uses the end of the interval that moves the child least from the fixed schedule, and the record says so. Proposed key: `interval_band`, relative width, absent = today. No code.

## G6. Holdout register
- `impact_fit.CONTROLLER_FIT_REGISTER` lists the windows used to fit or select a controller input or policy: 29 Oct (fit), 30 Oct (selection and fit), and 2 Dec 19:32 to 3 Dec 17:56 UTC (fit).
- `assert_final_score_allowed` refuses any overlap with them. N6's held-out 3 to 4 Dec and 7 to 8 Dec stay allowed.
- **DEVIATION 2, for the owner to confirm.** The register blocks by time window, not by whole day, because N6 uses the rest of 3 Dec as a held-out day. The order says "a registered day is refused": read strictly, 3 Dec would be refused as a whole, and N6's first held-out day with it. The owner may prefer the strict form.
- Tests: `test_impact_fit.py::C1DateRegister`, 4 passed.

## G7. Acceptance file
`PREREGISTRATION_G.md` holds the six gates, the G2 arms and the days. The owner's numbers are blank and it is marked DRAFT, NOT IN FORCE.

## Gates
| Gate | Result |
|---|---|
| Targeted tests, 31 files incl. test_impact_fit | **1609 passed, 2 skipped, 4 xfailed, 0 failed** (`gates/tests_b1.txt`) |
| test_fill_triggered, again after one test was renamed | 114 passed |
| v1_18 3-hour identity against `identity_baselines_3dec/v118_off_3h` | **26/26 EQUAL** (`gates/compare_v118_off_3h.json`) |
| G0 hashes | **PASS**, 32 pass, 0 fail (`gates/g0_hashes.txt`) |

- The four core files had the committed sha256 for the whole of every run (`gates/core_sha256_before.txt`).
- The tests ran with another session's uncommitted `impact_prep.py` in the tree. It is not in my commit.
- NOT RUN: the full test suite, G1 and G3 gates.

## G3b. The fitted depth form against the book walk
OBSERVATIONAL. Recorded Binance books, one snapshot every 60 s, both sides: 845 snapshots on 29 Oct, 1,441 on 30 Oct 2026. Both days are IN-SAMPLE to the form (b 2.898, delta 0.44, band 10 bps, N3a). Code: outer 3ec988b, core 085b6c6.

Both costs are averages over the take, in bps from the touch. "Ratio" is the mean form cost over the mean walk cost.

| Size, SOL | Q/D, median (29 / 30 Oct) | Walk, mean bps | Form, mean bps | Form less walk, bps | Ratio | Walk is zero (inside the touch) |
|---|---|---|---|---|---|---|
| 0.5 and 1.5 | under 0.001 | 0 / 0 | 0.02 to 0.03 | +0.02 to +0.03 | not defined | 100% / 100% |
| 100 | 0.004 / 0.004 | 0.01 / 0.01 | 0.18 / 0.18 | +0.17 / +0.17 | not used | 98% / 98% |
| 175 | 0.006 / 0.007 | 0.02 / 0.02 | 0.23 / 0.24 | +0.21 / +0.21 | not used | 96% / 95% |
| 750 | 0.027 / 0.031 | 0.13 / 0.28 | 0.43 / 0.45 | +0.30 / +0.16 | not used | 71% / 44% |
| 1,500 | 0.055 / 0.062 | 0.37 / 0.68 | 0.59 / 0.60 | +0.22 / -0.08 | 1.6 / 0.89 | 33% / 10% |
| 5,000 | 0.18 / 0.21 | 1.39 / 1.91 | 0.99 / 1.03 | -0.40 / -0.88 | 0.71 / 0.54 | 0.3% / 0.3% |
| 15,000 | 0.55 / 0.62 | 3.48 / 4.04 | 1.60 / 1.66 | -1.87 / -2.38 | 0.46 / 0.41 | 0.1% / 0% |
| 50,000 | 1.48 / 1.56 | 7.72 / 7.90 | 2.36 / 2.40 | -5.36 / -5.50 | 0.31 / 0.30 | 0% / 0% |

- **The form does not match the walk at either end.** Up to 750 SOL it is higher by at most 0.3 bps, where the walk is usually zero (so a ratio says nothing). At 15,000 SOL it is under half of the walk and at 50,000 SOL under a third. The two agree only near 1,500 SOL.
- At 50,000 SOL only the snapshots with Q/D at or under 1.685 are in the table (650 of 1,690 sides, and 514 of 2,882). In the rest the form refuses the size.
- **The form cannot fire on the 29 Oct book.** It is used only when a child is larger than the whole displayed book. The recorded book shows at least 4.1 times the depth within 10 bps (median 26.8), and the form refuses anything above 1.685 times. So on all 1,690 sides a child past the book would get "missing" and the fixed schedule, never the fitted cost. I did not repeat this check on 30 Oct.
- The two measure different things: the walk is the displayed book at one instant, the form was fitted to public runs of trades, where hidden and refilled quantity also fills. A gap alone does not say which is right.
- No code changes from this step, as ordered. The read used `impact_prep.book_tape` and `venue_selector.depth_form_eta` from the one-off scripts below. The data are in `g3b/g3b_29.json` and `g3b/g3b_30.json`.

The table (arguments: recording folder, day, output file), run from the frozen copy with `PYTHONPATH=src`:
```python
# G3b one-off (Block G): depth_form_eta average cost against the walk cost of the same size, recorded Binance books, every 60 s. Existing functions only: impact_prep.book_tape, venue_selector.depth_form_eta.
import sys, json, numpy as np
from new_backtest.impact_prep import book_tape
from crypto_stat_arb.ems.venue_selector import depth_form_eta
rec, day, out = sys.argv[1:4]
t = book_tape(rec, "binance", day=day, n_levels=1000, every_s=60.0)
F = dict(b=2.898, delta=0.44, band_bps=10.0, qd_max=1.685)
QS = (0.5, 1.5, 25, 100, 175, 750, 1500, 5000, 15000, 50000)
rows = {(s, q): [] for s in ("bid", "ask") for q in QS}; why = {}
n = len(t["t"]); depth = []
for i in range(n):
    mid = (t["bid_px"][i, 0] + t["ask_px"][i, 0]) / 2
    for s in ("bid", "ask"):
        px, qt = t[f"{s}_px"][i], t[f"{s}_qty"][i]
        ok = ~np.isnan(px) & (qt > 0); px, qt = px[ok], qt[ok]
        lv = list(zip(px, qt)); cum = np.cumsum(qt)
        depth.append((len(px), abs(px[-1] - px[0]) / px[0] * 1e4, cum[-1]))
        for q in QS:
            if cum[-1] < q: why[("walk_short", q)] = why.get(("walk_short", q), 0) + 1; continue
            k = int(np.searchsorted(cum, q)); left = q - (cum[k - 1] if k else 0.0)
            paid = (px[:k] * qt[:k]).sum() + left * px[k]
            walk = abs(paid / q - px[0]) / mid * 1e4
            f = depth_form_eta(lv, q, 1.0, mid, **F)
            if f["status"] != "ok": why[("form_missing", q)] = why.get(("form_missing", q), 0) + 1; continue
            rows[(s, q)].append((t["t"][i], walk, f["avg_cost_bps"], f["q_over_d"]))
res = {"day": day, "snapshots": n, "levels_median": float(np.median([d[0] for d in depth])), "reach_bps_median": float(np.median([d[1] for d in depth])), "shown_median": float(np.median([d[2] for d in depth])), "why_not": {f"{a}@{q}": c for (a, q), c in why.items()}, "cells": []}
for q in QS:
    a = np.array(rows[("bid", q)] + rows[("ask", q)])
    if not len(a): res["cells"].append({"q": q, "n": 0}); continue
    w, f, qd = a[:, 1], a[:, 2], a[:, 3]; nz = w > 1e-9; r = f[nz] / w[nz]
    res["cells"].append({"q": q, "n": len(a), "walk_zero_share": float(1 - nz.mean()), "walk_med": float(np.median(w)), "walk_mean": float(w.mean()), "form_med": float(np.median(f)), "form_mean": float(f.mean()), "ratio_of_means": float(f.mean() / w.mean()) if w.mean() > 0 else None,
        "ratio_med": float(np.median(r)) if nz.any() else None, "ratio_p5": float(np.percentile(r, 5)) if nz.any() else None, "ratio_p95": float(np.percentile(r, 95)) if nz.any() else None, "qd_med": float(np.median(qd)),
        "bid_ask_ratio": [float(np.mean([x[2] for x in rows[(s, q)]]) / np.mean([x[1] for x in rows[(s, q)]])) if np.mean([x[1] for x in rows[(s, q)]]) > 0 else None for s in ("bid", "ask")]})
json.dump(res, open(out, "w"), indent=1)
```
The check that the form cannot fire (29 Oct):
```python
import numpy as np
from new_backtest.impact_prep import book_tape
t=book_tape("/Users/vaibhav/Documents/Newproject/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42","binance",day="2026-10-29",n_levels=1000,every_s=60.0,log=lambda *a:None)
r=[]
for s in("bid","ask"):
    px,q=t[f"{s}_px"],t[f"{s}_qty"]; d=np.abs(px-px[:,:1])/px[:,:1]*1e4; D=np.where(d<=10+1e-12,q,0).sum(1); T=q.sum(1); r.append(T/D)
r=np.concatenate(r); print(len(r),"shown/D10 min",r.min(),"p1",np.percentile(r,1),"median",np.median(r),"share<=1.685",(r<=1.685).mean())
```

## G2. Liquidity timing ablation
- 15 cells: 29 Oct w1, 29 Oct w2 and 30 Oct w1, each with `twap`, `adaptive`, `adaptive_lt`, `uz_lt`, `mr_lt`. All from one frozen copy (outer 3ec988b, core 085b6c6), on the Mac. `PREREGISTRATION_G.md` fixes the arms; they were committed before the first cell started (outer a7f38b9).
- Outputs: `/Users/vaibhav/cmft_mac_runs_20261212/g2`. State: still running when this line was written.
- **No result has been read.** The order allows a read only after G7 is in force, and that needs the owner's numbers.
- Then: `speed_s3/s3_report.py n1` and `n1table`, as for N5.

## Questions for the owner
1. **G1a:** may I add one research function for the exact non-linear path to `new_backtest/impact_fit.py`? G1a to G1d wait on it.
2. **G7 numbers:** the economic margin in bps; the lowest completion; the highest p95 and p99; the most deadline misses; how many independent days; which stressed windows and size bands; the final holdout days. G2 cannot be read without them.
3. **G3c:** may I build the `interval_band` rule, off by default?
4. **Risk basis of sigma0:** should `eta0_basis` also state it, with enforce refused on a mismatch? Today a gap sigma0 on an outright controller passes. I recommend yes.
5. **Helpers:** may the G1c error table, the G3b check and the G8e medians be stored as functions in `impact_fit.py`? Otherwise they stay one-off reads.
6. **Hedge-leg side mismatch:** is "send the whole hedge now" right, or should a one-sided basis be refused at start?
7. **G6:** block by time window (built), or by whole day? By whole day, 3 Dec is gone as a holdout.

Also open: the order's source document says to paste its Block R and Block V first. Neither reached this session.

## Commits and gates
| What | Core | Outer |
|---|---|---|
| G8, G1e, G3a, G4, G5, G6, G7 draft | 085b6c6 | 3ec988b |
| G2 arms and queue | 085b6c6 | a7f38b9 |
| G3b and this file's closing sections | 085b6c6 | the commit that adds this line |

## Added in this order
- **New files (results and wrappers only, no logic):**
  - `RESULTS.md`, `PREREGISTRATION_G.md`: this order's results and acceptance file.
  - `g8f/run_g8f.sh`, `gates/run_g8f_both.sh`, `gates/run_gates_b1.sh`, `queue_g2_mac.sh`, `list_g2.txt`: run wrappers and the run list.
- **New source files:** none.
- **New classes:** none.
- **New functions:**
  - `ems/venue_selector.eta0_basis_problem`: checks the shape of an `eta0_basis` block.
  - `ems/venue_selector.adaptive_basis_check`: compares a stated basis with the controller's own, and gives the enforce refusal. One rule for all three controllers.
  - `ems/venue_selector.adaptive_estimates`: the cost contract of one record, for both callers.
  - `session.TradingSession._sor_adaptive_basis`: a parent's own basis, for its two callers.
- **New constants:** `ETA0_BASIS_REQUIRED`, `ETA0_BASIS_SIDES`, `NONLINEAR_PATH_NOTE`, `NOT_STATED` (venue_selector); `CONTROLLER_FIT_REGISTER` (impact_fit).
- **New settings keys:** `execution.hedge.adaptive_schedule_settings.eta0_basis`, `sor.parent.algo.adaptive_settings.eta0_basis`. Absent in every profile.
- **New run arm:** `adaptive_lt` in `speed_s3/run_speed.sh`.
