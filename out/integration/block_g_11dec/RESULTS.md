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
| G1a to G1d | Built on 12 Dec, see the follow-up section |
| G3a | Built |
| G3b | Done; the check is stored since 12 Dec |
| G3c | **On hold (owner, 12 Dec).** No code |
| G6 | Built and tested: by hours for N6, by whole days for the final holdout (12 Dec) |
| G7 | Rule B set by the owner on 12 Dec (outer b6c40f4). **p99, days, stressed windows, sizes, final holdout and hedge-leg numbers are not set**, so it is not in force |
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
- **DEVIATION 1. Replaced on 12 Dec by the strict refusal; this describes core 085b6c6 only.** The order says a side mismatch means "enforce refused". A hedge leg can go either way, and its side is not known at start. So a one-sided basis may start in enforce on the hedge leg, and a hedge that walks the other side is sent whole at once (today's single hedge), with the reason on the row. Refusing at start would have forced a basis that claims both sides.
  - Consequence: on a bid-only basis an enforce session hedges SELLs with the controller and BUYs with the fixed single hedge. Any comparison of such a run mixes two policies.
  - Cost of the strict form: the G8f `enforce_t60` arm would not have started, because no honest two-sided basis exists.
- **Not covered by the order; built on 12 Dec as `sigma0_basis`.** The basis does not state which risk sigma0 measured. A gap sigma0 on an outright controller would pass. I recommend adding it; not built, question below.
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
- **a to d** were done on 12 Dec: see the follow-up section.

## G3. Cost contract
- **a is built.** Each record has `estimates`: value, unit, source, fit days, interval, status and basis for eta0, sigma0, lambda, eta and sigma, and for the risk table, depth form, liquidity timing, drift and arrival depth when used. A field that a settings block does not state reads "not stated". Live inputs read status LIVE.
- **b.** See "G3b" below.
- **c, proposal only.** When an input's interval is wider than a stated band, the controller uses the end of the interval that moves the child least from the fixed schedule, and the record says so. Proposed key: `interval_band`, relative width, absent = today. No code.

## G6. Holdout register
- `impact_fit.CONTROLLER_FIT_REGISTER` lists the windows used to fit or select a controller input or policy: 29 Oct (fit), 30 Oct (selection and fit), and 2 Dec 19:32 to 3 Dec 17:56 UTC (fit).
- `assert_final_score_allowed` refuses any overlap with them. N6's held-out 3 to 4 Dec and 7 to 8 Dec stay allowed.
- **DEVIATION 2. Answered on 12 Dec: hours for N6, whole days for the final holdout.** The register blocks by time window, not by whole day, because N6 uses the rest of 3 Dec as a held-out day. The order says "a registered day is refused": read strictly, 3 Dec would be refused as a whole, and N6's first held-out day with it. The owner may prefer the strict form.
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
- Outputs: `/Users/vaibhav/cmft_mac_runs_20261212/g2`. State: **all 15 cells finished** on 12 Dec at 17:40 IST: rc 0, RECONCILED, 0 gate failures.
- **Eight cells place exactly the orders of the 10 Dec N5 runs** (`twap`, `adaptive`, `uz_lt`, `mr_lt` on 29 w1 and 29 w2, by `session_orders.jsonl`). They repeat those runs and add no new evidence. The three `adaptive_lt` cells and the five 30 w1 cells have no stored copy on this Mac to compare with.
- **No result has been read.** The order allows a read only after G7 is in force, and that needs the owner's numbers.
- Then: `speed_s3/s3_report.py n1` and `n1table`, as for N5.

## Questions for the owner
Answered on 12 Dec: 1, 4, 5 and 6 (yes; strict for 6). Question 3 is on hold. 7: hours for N6, whole days for the final holdout. **2 is partly answered** (rule B); the rest of it is open.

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

---

# Follow-up, 12 Dec 2026: the owner's answers

Passed on by the starting session (the owner, in a side chat: "go with your recommendation, finish the checks"):
- **Approved:** four research functions in `new_backtest/impact_fit.py` (`exact_path_rate`, `g1c_error_table`, `g3b_depth_form_check`, `g8e_hedge_eta_medians`); a check of sigma0's risk basis; the strict refusal when the hedge side does not match (this replaces DEVIATION 1).
- **Held, not to be built:** G3c `interval_band` and the learnt policy.
- **Holdout register (DEVIATION 2), answered later on 12 Dec:** by hours for N6, by whole days for the final holdout.
- **Still open:** part of G7. The owner chose rule B ("1 bps per order"); p99, the number of days, stressed windows, sizes, the final holdout days and the hedge-leg numbers are not set, so G2 stays unread; Block R and Block V.

## Reuse note for the follow-up (written before its code)
How I searched: grep for `adaptive_child`, `hedge_schedule`, `sinh`, `bisect`, `leggauss`, `quad(`, `T_star`, `sigma0`, `risk_basis` in the core and `new_backtest`; the callers of `adaptive_basis_check`; `book_tape`, `prep_capture` and the N6 formula arm in `impact_prep.py`.

| Item | EXISTS | CHANGE | NEW |
|---|---|---|---|
| sigma0 risk basis | `adaptive_basis_check`, the one rule for eta0's basis, called by the parent check, the hedge config check, the OMS check and both records. `risk_basis` is already in both settings blocks. | One settings key, `sigma0_basis` (outright or gap), in both optional key lists. `adaptive_basis_check` also compares it with the controller's risk. Both records and `adaptive_estimates` show it. Two rows in `profiles.SWITCHES`. | none |
| Strict hedge side | The same function. The hedge checks passed the basis's own side, so a one-sided basis could start. | The hedge checks pass side `both`: a hedge leg walks either side, so only a pooled basis starts in enforce. | none |
| G1a exact path | `adaptive_child` and `hedge_schedule` hold the sinh path only. Nothing solves the non-linear one. | none | `impact_fit.exact_path_rate` (approved) |
| G1c error table | `adaptive_child` is the code's path and is called as it is. No cost comparison exists. | none | `impact_fit.g1c_error_table` (approved) |
| G3b, G8e | `depth_form_eta`, `impact_prep.book_tape`; the stored HEDGE_ADAPTIVE rows. Both were one-off scripts. | The scripts above are replaced by calls. | `impact_fit.g3b_depth_form_check`, `impact_fit.g8e_hedge_eta_medians` (approved) |
| G6, decision 5 (second message, 12 Dec; note written before its code) | `assert_final_score_allowed` and `CONTROLLER_FIT_REGISTER`: an interval is checked by its hours, a day without hours is refused on any touch. Searched `holdout`, `REGISTER`, `final_score`. | One optional argument, `final_holdout` (default False = as built): the candidate's whole UTC days are checked against the whole UTC days of every registered window. | none |
| G1d, filled in after the table and before its code | `adaptive_child` (the sinh path, called by `_sor_adaptive`). The threshold passes for pair parents (lots and bps) and one-leg parents (lots). It fails for hedge legs on both (0.19 lot at most, 0 bps), so the hedge leg gets no branch. | `adaptive_child` takes `path`: None is today, "exact" uses the exact path over the time left. `adaptive_basis_check` takes it too and lifts the G1e refusal for delta other than 1 only. One key, `adaptive_settings.path`, in the parent block. | none. The solver `exact_path_rate` is written in the core (`ems/venue_selector.py`) instead of `impact_fit.py`, because the core may not import the backtester and a second copy is not allowed. `impact_fit` imports it. |

## sigma0 basis, and the strict hedge side (core e8bbf0e)
- `sigma0_basis: outright | gap` states which risk sigma0 measured. Enforce is refused when it is absent or differs from the controller's own risk (pair parent gap; one-leg parent and hedge leg outright). Shadow runs and records the check. Refusing when it is **absent** is my reading, in line with G8b.
- On a hedge leg, enforce now needs an eta0 measured on both book sides. A one-sided basis is refused at start.
- **Consequence:** no honest two-sided basis exists yet, so `g8f enforce_t60` no longer starts. Its stored run is from core 085b6c6. Shadow still starts.
- Every enforce wrapper needs the new key. `run_speed.sh` and `run_g8f.sh` state it. The running G2 replays use a frozen copy of the older code and are unaffected.

## G1a and G1b. The exact path
- `exact_path_rate` finds c by bisection, as the order states. It lives in `ems/venue_selector.py` (core) and `impact_fit` imports it, so there is one solver.
- Tests, all passing: delta 1 equals the sinh path to 1e-9; c is positive and falls as the deadline grows; children sum to X and none is negative; the hand case at delta 0.5 (c = 1, first rate 1.587401).
- An independent numerical minimisation (200 slices, delta 0.5) reached a cost of 2.3652876 against 2.3652874 for the exact path. The two paths differ by at most 0.006% of X.

## G1c. The code's path against the exact path
OBSERVATIONAL inputs, calculated offline, no replay. Full rows: `g1c/g1c_table.json`.

**Inputs**
| Kind | Cases and source | Size, SOL | Time left | kappa x time left |
|---|---|---|---|---|
| Pair parent | 787 slices, S2 shadow, 29 and 30 Oct w1 and w2 | 19 to 5,295 | 0.6 to 3,600 s | 0 to 18.6 |
| Hedge leg | 20 decisions, G8f `enforce_t60` | 0.04 to 1.5 | 0.4 to 4.9 s | 0.02 to 0.14 |
| One-leg parent | 17 slices, 11 Dec smoke | 228 to 249 | 447 to 600 s | 0 to 2.6 |

- "Cost" is the cost the controller minimises: impact plus its risk term. It is not P&L.
- ASSUMED: the curved cost agrees with the book's straight line at the average rate (size over time left). Mid taken as 100; recorded prices are near 100.2.

**Worst case per kind** (+ means the code sends more than the exact path; in these worst cases the largest gap is the first child)
| Kind | delta | First child, % of X | In lots | Cost, % | Cost, bps | Median cost, bps | Cases over one lot | Cases over 0.1 bps |
|---|---|---|---|---|---|---|---|---|
| Pair parent | 1 | +15.46 | 6,481.37 | 1.26 | 0.0096 | 0.0000 | 677 of 787 | 0 |
| Pair parent | 0.8 | +23.30 | 10,366.37 | 7.76 | 0.0585 | 0.0005 | 701 of 787 | 0 |
| Pair parent | 0.5 | +33.30 | 14,816.28 | 16.21 | 0.1763 | 0.0021 | 701 of 787 | 14 |
| Pair parent | 0.44 | +35.93 | 15,987.63 | 17.45 | 0.2012 | 0.0027 | 701 of 787 | 31 |
| Hedge leg | 1 | 0.00 | 0.00 | 0.00 | 0.0000 | 0.0000 | 0 of 20 | 0 |
| Hedge leg | 0.8 | -0.02 | 0.03 | 0.00 | 0.0000 | 0.0000 | 0 of 20 | 0 |
| Hedge leg | 0.5 | -0.10 | 0.14 | 0.00 | 0.0000 | 0.0000 | 0 of 20 | 0 |
| Hedge leg | 0.44 | -0.12 | 0.19 | 0.00 | 0.0000 | 0.0000 | 0 of 20 | 0 |
| One-leg parent | 1 | +3.55 | 81.61 | 0.21 | 0.0002 | 0.0000 | 5 of 17 | 0 |
| One-leg parent | 0.8 | -3.97 | 95.27 | 0.56 | 0.0005 | 0.0001 | 13 of 17 | 0 |
| One-leg parent | 0.5 | -12.87 | 308.54 | 3.48 | 0.0027 | 0.0010 | 13 of 17 | 0 |
| One-leg parent | 0.44 | -15.19 | 364.30 | 4.35 | 0.0034 | 0.0010 | 13 of 17 | 0 |

**Fixed grid** (12 equal slices; first child difference in % of X / cost difference in %)
| kappa x time left | delta 1 | delta 0.8 | delta 0.5 | delta 0.44 |
|---|---|---|---|---|
| 0.05 | -0.00 / -0.00 | -0.00 / 0.00 | -0.01 / 0.00 | -0.01 / 0.00 |
| 0.1 | -0.00 / 0.00 | -0.01 / 0.00 | -0.04 / 0.00 | -0.05 / 0.00 |
| 0.2 | -0.00 / 0.00 | -0.04 / 0.00 | -0.16 / 0.00 | -0.21 / 0.01 |
| 0.5 | -0.00 / 0.00 | -0.23 / 0.01 | -1.00 / 0.12 | -1.30 / 0.17 |
| 1.0 | -0.00 / 0.00 | -0.88 / 0.14 | -3.78 / 1.29 | -4.88 / 1.78 |
| 1.5 | -0.01 / 0.00 | -1.80 / 0.45 | -6.05 / 2.90 | -7.38 / 3.53 |
| 2.0 | +0.44 / 0.01 | -1.72 / 0.45 | -7.38 / 3.01 | -9.00 / 3.60 |
| 3.0 | +1.47 / 0.19 | -1.98 / 0.26 | -8.96 / 2.50 | -10.11 / 2.74 |
| 4.0 | +2.09 / 0.29 | -2.23 / 0.22 | -7.90 / 1.63 | -7.26 / 1.37 |
| 5.0 | +2.62 / 0.34 | -2.13 / 0.18 | -4.05 / 0.59 | -0.52 / 0.17 |

The order asked for kappa x tau from 0.05 to 5. With the T* cut, kappa x tau cannot pass 1.73 at delta 1, so the grid runs over kappa x time left. The kappa x tau of each row is in the JSON.

**What it shows**
- **At delta 1 the sinh path is close to exact until T* falls below the time left** (within 0.43% of X; that rest is the slice correction). After that the code sends more at first. The worst recorded cost is 1.26% for pair parents and 0.21% for one-leg parents; the order expected about 0.2%. The pair-parent worst case has a very small eta (kappa x time left 18.6).
- **At delta 0.5 and 0.44 the gap is real:** up to 17% of the modelled cost. In money it is small: at most 0.20 bps, and 0.003 bps for the median pair slice.

- **The exact path is not always the cheaper one once it is cut into slices.** At 2 to 13 of the 787 pair slices, depending on delta, the code's path costs less, by at most 1.4% or 0.008 bps. These are slices where the risk is high against the slice length.

## G1d. `path: exact`: built, off
- **The threshold passes** for pair parents (over one lot, and over 0.1 bps at delta 0.5 and 0.44) and for one-leg parents (over one lot only). The lot test is easy to pass: one lot is 0.1 SOL and the parents are 228 SOL and up in most cases.
- **It fails for hedge legs** on both tests (0.19 lot at most), so the hedge leg has no such key. That covers hedges up to 1.5 SOL only. At delta 0.44 the same percentage would pass one lot at about 8 SOL.
- `adaptive_settings.path: exact` (parents only; absent = today) takes the child from the exact path over the whole time left, with no T* cut. It lifts the G1e refusal for delta other than 1, but not for book_fit.
- My readings: it is refused together with `kappa_tau_max`, `change_band`, `liquidity_timing`, `delay_drift use`, or an eta source other than the book. A deadline too long to solve falls back to the fixed schedule.
- It solves the continuous path, so it does not use the discrete urgency of the sinh path (amendment f). At delta 1 the two agree to 1e-9 only with that correction off; with it on, the recorded first children of the pair and one-leg parents differ by up to 0.43% of X even when T* is above the time left.
- It takes about 4 ms per decision on the Mac, on the parent's slice clock.
- Its effect on fills or P&L is **not measured**. One smoke run only (below).

## G3b and G8e helpers
- `g3b_depth_form_check` on 29 Oct gives the stored walk means, counts and Q/D. My rerun used b 2.9 instead of 2.898, so its form means are 0.07% higher, which is exactly that ratio. 30 Oct was not rerun.
- `g8e_hedge_eta_medians` gives the stored medians (eta 2.5585e-06, sigma 0.0018257; 2 rows, one book instant, INSUFFICIENT).

## G6. Final holdout by whole days
- `assert_final_score_allowed(..., final_holdout=True)` refuses a candidate if any UTC day it touches is also touched by a registered window. So 2 and 3 Dec can never be a final holdout, not even their unused hours.
- Without the argument nothing changes: N6's held-out hours from 3 Dec 18:01 UTC stay allowed.
- **No scorer passes it yet.** The two callers in `impact_fit` give only a window name. Whoever scores the final holdout must pass `final_holdout=True`; the block does not apply by itself.

## Gates of the follow-up
| Gate | Result |
|---|---|
| Targeted tests, 31 files | **1619 passed, 2 skipped, 4 xfailed, 0 failed** (`gates/tests_b3.txt`) |
| test_impact_fit, the SDK surface and the config schema again, after the holdout change | 129 passed, 0 failed |
| v1_18 3-hour identity against `identity_baselines_3dec/v118_off_3h` | **26/26 EQUAL** (`gates/compare_v118_off_3h_b3.json`) |
| G0 hashes | **PASS**, 32 pass, 0 fail (`gates/g0_hashes_b3.txt`) |

- The four core files did not change after the runs started (`gates/core_sha256_b3.txt`).
- The holdout change came after the 31-file run. It touches `impact_fit.py` only, which no replay calls.
- The tests ran with another session's uncommitted `impact_prep.py` in the tree. It is not in my commit.
- NOT RUN: the full test suite, the G1 and G3 gates, an identity run with the new settings on.

## Smoke runs of the new settings
Mechanics only; no cost was read. Outputs: `~/cmft_mac_runs_20261212/b3`. EXPLORATORY, simulated fills.
| Run | Result |
|---|---|
| Hedge `shadow_t60`, `sigma0_basis: outright` | rc 0, RECONCILED, gate PASS. T* 60.0 s, both bases match. Orders identical to the 11 Dec shadow run |
| Hedge `enforce_t60`, one-sided basis | Refused at start, as intended: "side bid (basis) vs both" |
| Pair parent `adaptive`, 29 Oct w1, `sigma0_basis: gap`, enforce | rc 0, RECONCILED, gate PASS. 77 of 77 slices match. `session_orders.jsonl` identical to the 10 Dec N5 run |
| Pair parent `exact_d05`, 29 Oct w1, delta 0.5, `path: exact`, enforce | rc 0, RECONCILED, gate PASS. 77 of 77 slices on the exact path, no fallback. Its orders differ from `adaptive` |

- **`run_speed.sh` from outer cc47221 needs core e8bbf0e or later.** It passes `sigma0_basis`, which core 085b6c6 refuses at start.

## Commits of the follow-up
| What | Core | Outer |
|---|---|---|
| Rule B in `PREREGISTRATION_G.md` | none | b6c40f4 |
| sigma0 basis, strict hedge side, exact path, helpers, holdout rule | e8bbf0e | cc47221 |


## Scripts of the follow-up (one-off, kept here)
G1c table:
```python
import gzip, json, glob, statistics as st
from new_backtest.impact_fit import g1c_error_table
R = "/Users/vaibhav/Documents/Newproject/out/integration/"; S2 = "/Users/vaibhav/cmft_mac_runs_20261208/s2/out_%s_fixed_shadow/routing_events.jsonl"
def rows(p):
    f = gzip.open(p + ".gz", "rt") if glob.glob(p + ".gz") else open(p)
    return [json.loads(l) for l in f]
def case(kind, a, left, lot): return {"kind": kind, "x": float(a["remaining"]), "time_left_s": a[left], "dt_s": a["dt_s"], "sigma": a["sigma"], "eta": a["eta_used"], "lam": a["lambda"], "lot": lot, "mid": 100.0}
use = lambda a: a.get("status") == "ok" and float(a["remaining"]) > 0 and a["time_left_s"] > 0
cases = [case(f"pair parent", a, "time_left_s", 0.1) for w in ("29_w1", "29_w2", "30_w1", "30_w2") for r in rows(S2 % w) if r["event_type"] == "PARENT_SLICE" and use(a := r.get("adaptive") or {})]
cases += [case("hedge leg", r, "time_left_s", 0.01) for r in rows(R + "block_g_11dec/g8f/out_hedge_enforce_t60/routing_events.jsonl") if r["event_type"] == "HEDGE_ADAPTIVE" and use(r)]
cases += [case("one-leg parent", a, "time_left_s", 0.1) for r in rows(R + "optexec_11dec/smoke/out_one_leg_adaptive/routing_events.jsonl") if r["event_type"] == "PARENT_SLICE" and use(a := r.get("adaptive") or {})]
grid = [{"kind": f"grid {k}", "x": 1200.0, "time_left_s": 3600.0, "dt_s": 300.0, "eta": 1.0, "sigma": (k / 3600.0), "lam": 1.0, "lot": 0.1, "mid": 100.0} for k in (0.05, 0.1, 0.2, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0)]
out = {"recorded": g1c_error_table(cases), "cases": cases}
# the grid is in units where the average rate is 1 (x = time left), so only the shape differs, not the units of eta
out["grid"] = g1c_error_table([{**g, "x": 12.0, "time_left_s": 12.0, "dt_s": 1.0, "sigma": g["sigma"] * 300.0, "mid": 1.0} for g in grid])
summ = []
for kind in ("pair parent", "hedge leg", "one-leg parent"):
    c = [x for x in cases if x["kind"] == kind]
    print(kind, "n", len(c), "x", min(x["x"] for x in c), max(x["x"] for x in c), "sigma", min(x["sigma"] for x in c), st.median(x["sigma"] for x in c), max(x["sigma"] for x in c), "eta", min(x["eta"] for x in c), st.median(x["eta"] for x in c), max(x["eta"] for x in c))
    for d in (1.0, 0.8, 0.5, 0.44):
        r = [x for x in out["recorded"] if x["kind"] == kind and x["delta"] == d]
        f = lambda k: max((x[k] for x in r), key=abs)
        s = {"kind": kind, "delta": d, "n": len(r), "kappa_h_min": min(x["kappa_h"] for x in r), "kappa_h_median": st.median(x["kappa_h"] for x in r), "kappa_h_max": max(x["kappa_h"] for x in r),
             **{k + "_worst": f(k) for k in ("first_child_diff_pct", "max_child_diff_pct", "max_child_diff", "max_child_diff_lots", "cost_diff_pct", "cost_diff_bps", "impact_diff_bps")},
             "cost_diff_bps_median": st.median(x["cost_diff_bps"] for x in r), "cost_exact_bps_max": f("cost_exact_bps"), "over_one_lot": sum(x["max_child_diff_lots"] > 1 for x in r), "over_0.1bps": sum(abs(x["cost_diff_bps"]) > 0.1 for x in r)}
        summ.append(s); print({k: (round(v, 4) if isinstance(v, float) else v) for k, v in s.items() if k != "kind"})
out["summary"] = summ
json.dump(out, open(R + "block_g_11dec/g1c/g1c_table.json", "w"))
```
Independent check of the exact path:
```python
import numpy as np
from scipy.optimize import minimize
from new_backtest.impact_fit import exact_path_rate
n=200;H=1.;dt=H/n;a=9.;eta=1.;d=.5
def J(z):
    c=np.exp(z);c=c/c.sum();x=1-np.concatenate([[0],np.cumsum(c)]);return (eta*(c/dt)**d*c).sum()+a*(dt*(x[:-1]**2+x[:-1]*x[1:]+x[1:]**2)/3).sum()
r=minimize(J,np.zeros(n),method="L-BFGS-B",options={"maxiter":5000,"maxfun":10**7,"ftol":1e-15})
ex=np.array(exact_path_rate(1.,H,dt,3.,eta,1.,d)["children"]); c=np.exp(r.x);c/=c.sum()
print("J numeric",r.fun,"J exact path",J(np.log(ex)),"max path gap",np.abs(np.cumsum(c)-np.cumsum(ex)).max())
```

## Added in the follow-up
- **New files:** `g1c/g1c_table.json` (results). No source file.
- **New classes:** none.
- **New functions:**
  - `ems/venue_selector.exact_path_rate`: the exact path; used by `adaptive_child` and by the table.
  - `impact_fit.g1c_error_table`: the code's path against the exact one.
  - `impact_fit.g3b_depth_form_check`: the depth form against the book walk.
  - `impact_fit.g8e_hedge_eta_medians`: candidate eta0 and sigma0 of the hedge leg.
- **New constants:** `SIGMA0_BASES`, `ADAPTIVE_PATHS` (venue_selector).
- **New settings keys, absent in every profile:** `sigma0_basis` in both settings blocks; `path` in the parent block.
- **New run arm:** `exact_d05` in `run_speed.sh`, a smoke only.
