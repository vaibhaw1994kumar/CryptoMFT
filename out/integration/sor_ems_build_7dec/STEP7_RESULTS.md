# Step 7. Plan choice (taking only)

Core commit: 5bf2801. Outer commit: the commit that adds this file (its parent is 406fc0c). Gate tree: outer 5b498a5 / core 560f77d plus this step's files. Profile: none edited; the pair uses the TEST profile `perp_perp_maker_taker_v1_22` with per-run settings. Switches on: none in any profile; per run `execution.hedge.plan_choice` shadow, then enforce. Data window: 29 Oct 2026, first 180 minutes (recorded session). Host: Mac.

All P&L here is EXPLORATORY: v1_22, one TWAP parent of USD 500k (735 SOL size argument), 29 Oct first 180 minutes, venue fee schedules of the profile.

No resting-order logic in this step.

## 7a. Candidate plans and the score

### Reuse note (written before any code)

**EXISTS** (searched `ems/venue_selector.py` for `split_hedge`, `split_taker`, `rank_routes`, `route_score`, `COST_TERMS`, `hedge_schedule`, `route_fallback`; `oms.py` for `_hedge_split_start`):

| Job | Where |
|---|---|
| One hedge across the hedge venues by the cheapest-next-unit rule, on each venue's lot and minimums | `split_hedge`, `split_taker`, `_fit_split_to_rules` |
| Every (rest, hedge) route scored on its cost terms; the names `tail_risk_bps`, `residual_risk_bps` and `miss_cost_bps` exist, each with weight 1 and no value today | `rank_routes`, `route_score`, `COST_TERMS` |
| One shot or chunks | `hedge_schedule` (`fast`, `capped_chunks`) |
| The arrival-cost quantiles per venue, size and regime | Step 5: `DynamicCapTable.row_for(venue=...)` |
| The fall back to the fixed pair | `route_fallback` |
| The hash-chained decision record | `route_record`, `verify_route_chain` |
| Candidate plans compared on one score | nothing in the core. A first version was written on 6 Dec before these instructions arrived and parked unused (`_backups/srt_hedge_cost_20261206T2140/`): two new functions, which the instructions do not allow. Its arithmetic is reused inside `split_hedge` |

**CHANGE**

| Where | What |
|---|---|
| `split_hedge` | optional argument `plans`. With it the answer gains `plan_choice`: every candidate with its terms and score, the one chosen and why. `pieces`, `unplaced`, `reason` and the rest of the answer are exactly as before, so a caller that does not read `plan_choice` is unchanged |
| `rank_routes` | optional argument `weights`. With it each scored route gains `objective`: the same score, with the three weighted terms taken from the route's own `tail_risk_bps`, `residual_risk_bps` and `miss_cost_bps`; `best` is then the lowest objective. Without it the answer is exactly as before |

**The candidates** of one hedge of quantity Q:

- venues: each usable venue alone (`single:<venue>`), and all of them together (`split`, when there are two or more);
- price caps: each cap in `caps_bps` (two or three), in bps through the best price on the consumed side over every venue that has a book, before fees. A venue the risk checks dropped still gives the market's best price; it is only kept out of the candidates. The reference is the same for every candidate;
- timing: one shot, or n equal chunks every `chunk_interval_s`, for each n in `chunks`.

**The score** (bps of the reference price, lower is better):

J = expected cost + l_tail × tail cost + l_residual × expected unhedged residual + l_deadline × P(miss the deadline)

| Term | How it is computed | Status |
|---|---|---|
| expected cost | the walk of the candidate's levels inside its cap, after each venue's taker fee, plus the fitted arrival p50 (by quantity share) when every venue used has a fitted row; never above the ceiling | exact arithmetic on the books given; the arrival part only when FITTED |
| ceiling | cap + fee + sign × cap × fee / 10,000 (sign + for a buy, − for a sell), by quantity share: an IOC pays at most its cap, and the fee is charged on the capped price | exact |
| tail cost | with fitted rows: min(walk + arrival p95, ceiling) − expected cost. Without: ceiling − expected cost (a bound, said so) | fitted, or BOUND |
| expected unhedged residual | the share the books inside the cap cannot fill (after lot and minimum rules when given), plus for chunks the mean share still open while waiting, as a fraction of the deadline: interval × (n − 1) / (2 × deadline) | exact on the books; the waiting part is arithmetic |
| P(miss the deadline) | 1 when the schedule's length plus the venue latency is past the deadline, else 0 | ASSUMED: no fitted completion model; timing only |

A chunk is priced on the book as displayed now, which assumes the book refills between chunks. This is said on every chunked candidate (`ASSUMED: the book refills between chunks`).

The weights `tail`, `residual` and `deadline` have no default and must come with a `label` that says ASSUMED, the date and the owner. The fourth, `cost`, is optional and is 1 when absent. All are configuration until fitted.

**Dropped before scoring (7c):** `plans["dropped"]` = {venue: reasons} from the risk checks; such a venue is in no candidate and is listed. A candidate that fills nothing is listed as not eligible. With no eligible candidate the choice is `None` and the caller falls back to the fixed pair.

**Ties:** lower J, then the larger fill, then fewer venues, then the name. The same inputs give the same choice.

**NEW**: nothing. No function, class or file. Constants `PLAN_WEIGHTS`, `PLAN_RISK_TERMS`, `HEDGE_PLAN_SCHEMA`.

## 7b. Rejected candidates in the hash-chained route record

### Reuse note (written before any code)

**EXISTS** (searched `ems/layer.py` for `_shadow_route`; `ems/venue_selector.py` for `route_record`, `reproduce_route_decision`, `verify_route_chain`; `session.py` for `route_inputs`; `oms.py` for `HEDGE_CHAIN_BOOK_COST`):

| Job | Where |
|---|---|
| One hash-chained record per routed leg, with the inputs it was decided on | `ExecutionLayer._shadow_route` → `rank_routes` → `route_record` |
| Re-running a decision from its own record | `reproduce_route_decision` |
| The as-of inputs of a route decision | `Session.route_inputs` |
| The per-hedge book cost row | `Oms._hedge_open_chain`, ledger event `HEDGE_CHAIN_BOOK_COST` (Step 3) |

**CHANGE**

| Where | What |
|---|---|
| `Oms._hedge_open_chain` | with the switch on, calls `split_hedge(..., plans=...)` on the books the Step 3 record already collects and puts `plan_mode` and `plan_choice` (every candidate, its terms and score, the winner, the margin over the second, why) on the `HEDGE_CHAIN_BOOK_COST` row |
| `Oms._hedge_try_dispatch` | holds the chain's plan choice in `hedge_plan_now` while that chain's leg is dispatched, and clears it after |
| `Session.route_inputs` | for the hedge role, adds `hedge_plan` (the choice and the books it was scored on) |
| `ExecutionLayer._shadow_route` | for the hedge leg, the decision gains `plan_choice`, the inputs gain `hedge_plan`, the versions gain `plan_model` |
| `reproduce_route_decision` | when the record holds `hedge_plan`, re-runs `split_hedge(plans=...)` from it and returns `plan_choice` |

**NEW**: nothing. OMS attributes `_chain_plan_record`, `hedge_plan_now`.

## 7c. The risk checks decide

### Reuse note (written before any code)

**EXISTS** (searched `ems/layer.py` for `validate_pretrade`, `IntentObserver`, `plan_opened`; `ems/venue_selector.py` for `eligible`, `route_fallback`; `oms.py` for the hedge venue refusals):

| Job | Where |
|---|---|
| The pre-trade checks of a plan | `validate_pretrade`, `IntentObserver.admit`, `plan_opened`. They act on the entry plan, before any hedge exists |
| Whether a venue may take the hedge role now | `eligible(VenueRoleState)` over `Session.route_inputs(role="hedge")` |
| The OMS's own refusal of a hedge venue (no book, stale, margin, limits) | `Oms._hedge_open_chain` (`refused`) |
| The fall back to the fixed pair, with a reason | `route_fallback` |

**CHANGE**

| Where | What |
|---|---|
| `Session.__init__` | with the switch on, gives the OMS a hook (`hedge_venue_reasons`) that returns each hedge venue's `eligible` reasons |
| `Oms._hedge_open_chain` | a venue the OMS refused, or the hook gave a reason for, goes into `plans["dropped"]` and is in no candidate |
| `split_hedge` | `on_fixed_pair` is `route_fallback`'s answer: `DYNAMIC_CHOICE` only when the winner is the fixed hedge venue alone in one shot; otherwise `NO_ELIGIBLE_PLAN`, `PLAN_NEEDS_CHUNKS` or `PLAN_NEEDS_OTHER_VENUES` and the fixed pair trades |

How the three named checks apply: a plan that fails `validate_pretrade`, `IntentObserver.admit` or `plan_opened` is refused at entry, so no maker order rests and no hedge decision is ever made for it. The chooser therefore only runs for plans that passed all three. At the hedge, candidate venues are dropped by the OMS's own refusals plus the session's hedge-role checks. The three functions are not called a second time at the hedge.

**NEW**: nothing. OMS attribute `hedge_venue_reasons`.

## 7d. The latency-aware IOC cap on the session hedge path

### Reuse note (written before any code)

**EXISTS** (searched `ems/ioc_policy.py` for `solve`, `choose`, `limit_price`; `ems/ioc_runtime.py`; `new_backtest/backtester.py` for its caller; `oms.py` for `_hedge_cap_value`):

| Job | Where |
|---|---|
| The policy (solve, choose, limit price) | `ems/ioc_policy.py`. Untouched |
| The runtime object that loads the fitted law and answers one attempt | `ems/ioc_runtime.IocRuntime` (existing class; until now built only by the old backtester) |
| The hedge child's price cap | `Oms._hedge_cap_value` |

**CHANGE**

| Where | What |
|---|---|
| `ems/layer.hedge_policy_fields` | with `execution.hedge.ioc_policy` on, builds the `IocRuntime` from the profile's `flicker_model` and `v0_bps` |
| `Oms._hedge_cap_value` | asks the runtime for this attempt's limit and writes `HEDGE_CAP_IOC_POLICY` (rule cap, policy limit, mode, applied, attempts left, offset, fill probability). Shadow sends the rule's cap. Enforce sends the policy's limit, never looser than the rule's. An unreachable cap keeps the rule's price |

**NEW**: nothing. Ledger event name `HEDGE_CAP_IOC_POLICY`.

## 7e. Shadow and enforce

### Reuse note (written before any code)

**EXISTS** (searched `config.py` for `PROFILE_LIFECYCLE`, `profile_lifecycle`, `TEST`; `ems/config.py` for the hedge keys; `new_backtest/profiles.py` for the switch registry):

| Job | Where |
|---|---|
| Which profiles are TEST (may never send orders) | `config.PROFILE_LIFECYCLE`, `profile_lifecycle` |
| The hedge block's keys and their checks | `ems/config.py` |
| The switch registry | `new_backtest/profiles.py` (`Switch` rows) |

**CHANGE**

| Where | What |
|---|---|
| `ems/config.py` | keys `execution.hedge.plan_choice` (off, shadow, enforce), `execution.hedge.plan`, `execution.hedge.ioc_policy` (off, shadow, enforce), each checked at load |
| `hedge_lifecycle.HedgePolicy` | fields `plan_choice`, `plan`, `ioc_policy`, `ioc`; all off by default |
| `Session.__init__` | enforce on either switch is refused at start unless the profile's lifecycle is TEST |
| `Oms._hedge_open_chain`, `_hedge_cap_value` | enforce: when the winner is the fixed hedge venue alone in one shot, its price cap tightens that chain's cap. It never loosens the rule's cap |
| `new_backtest/profiles.py` | two `Switch` rows |

**NEW**: nothing. OMS attribute `_chain_plan`.

## Results

### Gates (tree: outer 5b498a5 / core 560f77d plus this step's files)

- Tests (`gates/test_files.txt`, 99 files, `-n 4`): 3056 passed, 4 skipped, 13 xfailed, 46 warnings, 159 subtests passed in 70.65s (0:01:10). No failure. The recorder timing file alone: 33 passed in 46.55s.
- v1_18 3-hour identity against `identity_baselines_3dec/v118_off_3h`: `v118_off_3h True 26 []` (26 files equal).
- G0: `SUMMARY pass=31 fail=0 not_checked=101 info=5 | goldens 0/101 checked | G0 PASS`.
- G1 and G3: NOT RUN.

### The pair (v1_22 TEST profile, TWAP parent of USD 500k, 29 Oct first 180 minutes; EXPLORATORY, mechanics only)

Plan block of the run, all ASSUMED (7 Dec 2026, owner: not fitted): caps 2, 5 and 15 bps; one shot or two chunks 0.5 s apart; deadline 2.0 s; weights tail 1, residual 1, deadline 1.

Identity with the switch off: the off arm on this tree equals the off arm made before Step 7 existed (`gates/5/runs/pair_off`), every file.

Off against shadow: orders, fills and signals are equal apart from the ledger row id ({"session_orders.jsonl": true, "session_fills.jsonl": true, "session_signals.jsonl": true}). The files that differ are the ones that carry the new rows and the settings hash.

| | off | shadow | enforce |
|---|---|---|---|
| Orders | 576 | 576 | 576 |
| Fills | 554 | 554 | 554 |
| Hedge chains opened | 277 | 277 | 277 |
| Rows with a plan choice | 0 | 277 | 277 |
| Chains where the plan's cap was applied | 0 | 0 | 277 |
| ... of which tighter than the rule's cap | 0 | 0 | 277 |
| Route records with the plan, reproduced from the record | 0 | 277 of 277 | 277 of 277 |
| Route chain verifies | True | True | True |
| Equity at book mids (USDT) | -210.46 | -210.46 | -210.46 |

Hedge events by type:

| Event | off | shadow | enforce |
|---|---|---|---|
| `HEDGE_CHAIN_OPENED` | 277 | 277 | 277 |
| `HEDGE_DUST_ALARM` | 2 | 2 | 2 |
| `HEDGE_DUST_ALARM_CLEARED` | 1 | 1 | 1 |
| `HEDGE_DUST_CARRIED` | 5 | 5 | 5 |
| `HEDGE_DUST_CLEARED` | 2 | 2 | 2 |
| `HEDGE_DUST_INCLUDED` | 7 | 7 | 7 |
| `HEDGE_STATE` | 1108 | 1108 | 1108 |

Shadow arm, what the chooser said:

- Candidates per hedge: {"6": 277}; eligible per hedge: {"6": 276, "3": 1}.
- Winner: {"single:BINANCE@2/1": 277}. Reason against the fixed pair: {"DYNAMIC_CHOICE": 277}.
- Tail basis of the winner: {"BOUND": 277}.
- Winner's J (bps): median 3.6997, p95 3.6997, max 3.6997. Margin over the second (bps): median 0.1250, min 0.1250.

**Read this before the numbers.** With no fitted table the tail of every candidate is its ceiling (cap plus fee). A tighter cap therefore always scores lower whenever the book inside it fills the whole hedge. The chooser picked the tightest cap on every hedge for that reason alone. This shows the mechanism works and is recorded; it is not evidence that 2 bps is the right cap. In the enforce arm the plan's cap was tighter than the rule's on all 277 hedges: the 277 hedge orders differ from the off arm in their limit price only (for example a sell limit of 100.22 where the rule gave 100.19). Every hedge still filled at once inside the tighter cap, so every fill has the same price, quantity and fee, and the equity is the same to the last digit. In this window a 2 bps cap cost nothing and gained nothing. One window, a calm three hours, ASSUMED weights: no conclusion about caps follows.


## Limits (read before using any figure)

- **Enforce acts on one thing only:** the price cap of the hedge child on the fixed hedge venue, in one shot. A winner that splits across venues or uses chunks is recorded, and the fixed pair trades (`PLAN_NEEDS_OTHER_VENUES`, `PLAN_NEEDS_CHUNKS`). Sending a split or chunked hedge from the chooser is not built.
- **No fitted table, no fitted law.** Without a Step 6 table every tail is a BOUND (the ceiling), not a fitted p95. No fitted flicker law file exists in the repository, so 7d has unit tests on a SYNTHETIC law only and no run on data. The fit code (`flicker_fit.py`) exists only in old `snap` folders; restoring it needs the owner's yes.
- **P(miss the deadline) is timing only** (0 or 1): no completion model is fitted.
- **Chunks assume the book refills** between chunks; said on each chunked candidate.
- **Caps, chunk interval, deadline and weights in the pair are ASSUMED** (7 Dec 2026, owner: not fitted). No tuning was done.
- **Two venues in the pair.** v1_22 hedges on one venue, so the pair exercises single-venue candidates. Three-venue candidates are covered by unit tests only, until Step 8.
- The arrival row is looked up at the hedge's whole size per venue, not at each venue's piece.

## What was run and what was only read

- Run: the 18 new tests; the nine related test files; the gate suite, the v1_18 3-hour identity, G0 and the recorder timing file on the gate tree; the off / shadow / enforce pair.
- Only read: `ems/ioc_policy.py`, `ems/ioc_runtime.py`, `new_backtest/backtester.py` (the old caller).
- Order of work: the 7a tests were written before the code; the 7b, 7c and 7e tests before their code; the 7d code before its tests (the hand values matched on the first run).
- NOT RUN: G1, G3 (owner's gate rule of 1 Dec); `ioc_policy` on data; any three-venue replay with the chooser (Step 8).

## Added in this order

- New files: none (results and gate wrappers in `out/` only: `STEP7_RESULTS.md`, `gates/pair_7.sh`).
- New classes: none.
- New functions: none.
- New arguments: `split_hedge(plans=)`, `rank_routes(weights=)`: the chooser and the weighted route score live in the functions that already split and rank.
- New constants: `PLAN_WEIGHTS`, `PLAN_RISK_TERMS`, `HEDGE_PLAN_SCHEMA` (`ems/venue_selector.py`): the names the checks and the record use.
- New `HedgePolicy` fields: `plan_choice`, `plan`, `ioc_policy`, `ioc`: the switches' state on the hedge path.
- New OMS attributes: `hedge_venue_reasons`, `_chain_plan`, `_chain_plan_record`, `hedge_plan_now`: the session's venue checks, the enforced cap per chain, and the choice handed to the route record.
- New ledger event: `HEDGE_CAP_IOC_POLICY`; new fields on `HEDGE_CHAIN_BOOK_COST`: `plan_mode`, `plan_choice`, `plan_enforced`.
- New config keys: `execution.hedge.plan_choice`, `execution.hedge.plan`, `execution.hedge.ioc_policy`; two `Switch` rows in `new_backtest/profiles.py`.
- New tests: 18 (`Step7PlanChoice` 7, `Step7PlanChoiceAtTheHedge` 5, `Step7dIocPolicyOnTheHedgePath` 4, `Step7PlanChoiceInTheRouteRecord` 2).
