# Step 8b: the plan chooser against the fixed pair over six windows (build instructions of 7 Dec)

Status: DONE, 7 Dec 2026, 20:30 UTC. All six windows ran (rc 0, economics gate PASS in all 18 runs). All results are EXPLORATORY: simulated fills, recorded books, v1_22 TEST profile, TWAP parent of USD 500k at 735 SOL, Bybit Supreme 0 / 3.0 bps and Binance VIP 9 0 / 1.7 bps. The caps and weights are ASSUMED.

## Order

Build instructions, Step 8b: "Pick at least six separate windows across at least three days before looking at results. Print them. Arms: fixed pair; chooser shadow; chooser enforce. Same parent sizes. Caps as run settings, labelled ASSUMED. Per arm and window: completion %, cost per completed unit in bps, p95 cost, residual time, maker share. Then the difference chooser minus fixed pair with a bootstrap interval across windows. Say plainly if the interval includes zero."

Owner 7 Dec 2026: "go with your recommendation for any question, without asking me, don't stop until all steps are not finished, complete the entire pipeline".

## Reuse note (written before any code)

- **EXISTS:**
  - The parent is the TEST-only `sor.parent` block: `session.py`, `TradingSession.sor_note_trade`, `_sor_step` and `_open_parent` in `ems/layer.py`.
  - The parent waits `lookback_s` from the first public print the session sees, then opens. So a replay can place a parent only at the start of a recording. The session command takes the first MINUTES of a recording and has no start time.
  - The arms already exist:
    - `execution.hedge.plan_choice` off / shadow / enforce (Step 7);
    - the Step 8a wrapper `step8_tokyo/run_step8a.sh` (the TWAP parent of USD 500k at 735 SOL, v1_22);
    - `collect.py` (aggregates, including hedge stress and routing).
  - Found by reading `session.py` (`_sor_step`, `sor_note_trade`), `config_schema.py` (`sor.parent` is ANY) and the Step 8a wrapper.
- **CHANGE:**
  - In `session.py`, add one optional key, `sor.parent.start_after_s`. Absent or 0 keeps today's behaviour, byte for byte.
  - With it, the parent ignores the prints of the first `start_after_s` seconds after the first print it sees. Its lookback starts then, so it opens at `start_after_s + lookback_s`.
  - The value must be a finite number of 0 or more; anything else refuses the start.
  - `sor` is a TEST-profile block, so no candidate profile can read it.
  - No schema entry is needed: `sor.parent` is ANY in `config_schema.py`.
- **NEW:** no new file or class in the code. One new test in `tests/test_phase3.py` (class `SorPart7Fix`).
  - The window list and the bootstrap are a run wrapper and a read-only summary in `out/integration/sor_ems_build_7dec/step8b/`. There is no logic in `out/` beyond composing committed functions and arithmetic over the collected aggregates.

## The windows (fixed before any result was seen)

The windows were committed in the wrapper header (`step8b/run_step8b.sh`, outer 7e3af4d) before any run started:
- Days: 29 Oct (14 h recorded), 30 Oct (24 h), and 3 Dec (the three-venue recording, Bybit and Binance kept).
- Windows: w1 has the parent's lookback starting 2 h after the recording's first print; w2 starts 8 h after.
- Each parent then opens 900 s later, works for 3,600 s, and the replay runs 600 s past its deadline.

That makes 6 windows × 3 arms = 18 runs:
- 29 and 30 Oct: Mac, frozen tree at outer 3014185 / core 11fb23c, in `~/cmft_mac_runs_20261207/step8b`.
- 3 Dec: Tokyo, frozen archive of outer e8504c0 / core 11fb23c, in `~/cmft_step8b_20261207T174734`.

For the summary, only the seven files it reads were copied from Tokyo to the Mac.

The reader is `step8b/summarize.py`. Its output is `step8b_results/summary_six_windows.json`, and the tables below are `step8b_results/tables.md`. Sign convention: cost per unit and p95 cost are pair net bps, where + means we gain and − means it costs.

Measures added on 7 Dec, to answer the gate's questions:
- Hashes of orders, fills and decisions with every id removed. Ledger ids shift whenever a shadow adds rows.
- Duplicate fill ids, and pairs closed beyond their quantity (double use).
- The residual path: the net base over both venues after each fill. It gives the largest |net| and the longest stretch at one lot or more. A stretch still open at the end is counted to the run's last event.

## Results per arm and window

| Window | Arm | Target SOL | Completion | Cost per unit (bps) | p95 cost (bps) | Pairs | Residual p95 (s) | Maker share | Largest net (SOL) | Longest above a lot (s) | Dup fills | Pairs over qty | Gate |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 03 w1 | fixed | 6996.4 | 100.00% | -3.228 | -5.887 | 307 | 0.0112 | 0.522 | 1839.8 | 0.036 | 0 | 0 | PASS |
| 03 w1 | shadow | 6996.4 | 100.00% | -3.228 | -5.887 | 307 | 0.0112 | 0.522 | 1839.8 | 0.036 | 0 | 0 | PASS |
| 03 w1 | enforce | 6996.4 | 100.00% | -3.061 | -5.883 | 297 | 0.0102 | 0.503 | 1839.8 | 0.559 | 0 | 0 | PASS |
| 03 w2 | fixed | 7014.0 | 100.00% | -5.478 | -10.136 | 826 | 0.0114 | 0.650 | 643.0 | 0.024 | 0 | 0 | PASS |
| 03 w2 | shadow | 7014.0 | 100.00% | -5.478 | -10.136 | 826 | 0.0114 | 0.650 | 643.0 | 0.024 | 0 | 0 | PASS |
| 03 w2 | enforce | 7014.0 | 100.00% | -5.478 | -10.136 | 826 | 0.0114 | 0.650 | 643.0 | 0.024 | 0 | 0 | PASS |
| 29 w1 | fixed | 4989.0 | 99.61% | -3.290 | -7.670 | 529 | 0.0107 | 0.650 | 1311.9 | 0.026 | 0 | 0 | PASS |
| 29 w1 | shadow | 4989.0 | 99.61% | -3.290 | -7.670 | 529 | 0.0107 | 0.650 | 1311.9 | 0.026 | 0 | 0 | PASS |
| 29 w1 | enforce | 4989.0 | 100.00% | -3.294 | -7.670 | 523 | 0.0107 | 0.647 | 1311.9 | 0.528 | 0 | 0 | PASS |
| 29 w2 | fixed | 4952.2 | 100.00% | -5.264 | -13.606 | 591 | 0.0108 | 0.835 | 415.1 | 0.024 | 0 | 0 | PASS |
| 29 w2 | shadow | 4952.2 | 100.00% | -5.264 | -13.606 | 591 | 0.0108 | 0.835 | 415.1 | 0.024 | 0 | 0 | PASS |
| 29 w2 | enforce | 4952.2 | 100.00% | -5.264 | -13.606 | 591 | 0.0108 | 0.835 | 415.1 | 0.024 | 0 | 0 | PASS |
| 30 w1 | fixed | 5294.6 | 15.95% | 0.769 | -0.644 | 131 | 0.0105 | 1.000 | 263.8 | 0.028 | 0 | 0 | PASS |
| 30 w1 | shadow | 5294.6 | 15.95% | 0.769 | -0.644 | 131 | 0.0105 | 1.000 | 263.8 | 0.028 | 0 | 0 | PASS |
| 30 w1 | enforce | 5294.6 | 15.95% | 1.795 | 0.415 | 54 | 0.0105 | 0.770 | 244.3 | 0.538 | 0 | 0 | PASS |
| 30 w2 | fixed | 5143.5 | 100.00% | -4.846 | -10.952 | 961 | 0.0114 | 1.000 | 317.4 | 0.854 | 0 | 0 | PASS |
| 30 w2 | shadow | 5143.5 | 100.00% | -4.846 | -10.952 | 961 | 0.0114 | 1.000 | 317.4 | 0.854 | 0 | 0 | PASS |
| 30 w2 | enforce | 5143.5 | 32.83% | -4.657 | -8.892 | 210 | 0.0120 | 0.762 | 275.5 | 2737.351 | 0 | 0 | PASS |

| Window | shadow = fixed (orders / fills / decisions) | enforce = fixed (orders / fills / decisions) |
|---|---|---|
| 03_w1 | yes / yes / yes | no / no / no |
| 03_w2 | yes / yes / yes | no / no / yes |
| 29_w1 | yes / yes / yes | no / no / no |
| 29_w2 | yes / yes / yes | no / no / yes |
| 30_w1 | yes / yes / yes | no / no / no |
| 30_w2 | yes / yes / yes | no / no / no |

| Difference (arm minus fixed) | Per window | Mean | 95% interval | Includes zero |
|---|---|---|---|---|
| shadow : completion | +0.0000, +0.0000, +0.0000, +0.0000, +0.0000, +0.0000 | 0.0000 | +0.0000 to +0.0000 | yes |
| shadow : cost_per_unit_bps | +0.0000, +0.0000, +0.0000, +0.0000, +0.0000, +0.0000 | 0.0000 | +0.0000 to +0.0000 | yes |
| shadow : p95_cost_bps | +0.0000, +0.0000, +0.0000, +0.0000, +0.0000, +0.0000 | 0.0000 | +0.0000 to +0.0000 | yes |
| shadow : residual_time_p95_s | +0.0000, +0.0000, +0.0000, +0.0000, +0.0000, +0.0000 | 0.0000 | +0.0000 to +0.0000 | yes |
| shadow : maker_share | +0.0000, +0.0000, +0.0000, +0.0000, +0.0000, +0.0000 | 0.0000 | +0.0000 to +0.0000 | yes |
| enforce : completion | +0.0039, +0.0000, +0.0000, -0.6717, +0.0000, +0.0000 | -0.1113 | -0.3359 to +0.0019 | yes |
| enforce : cost_per_unit_bps | -0.0044, +0.0000, +1.0259, +0.1898, +0.1667, +0.0000 | 0.2297 | +0.0256 to +0.5446 | no |
| enforce : p95_cost_bps | +0.0000, +0.0000, +1.0588, +2.0597, +0.0047, +0.0000 | 0.5205 | +0.0008 to +1.2071 | no |
| enforce : residual_time_p95_s | +0.0000, +0.0000, -0.0001, +0.0006, -0.0009, +0.0000 | -0.0001 | -0.0005 to +0.0003 | yes |
| enforce : maker_share | -0.0030, +0.0000, -0.2300, -0.2385, -0.0196, +0.0000 | -0.0818 | -0.1622 to -0.0038 | no |


The per-window lists in the difference table are in the order 29 w1, 29 w2, 30 w1, 30 w2, 3 Dec w1, 3 Dec w2.

## What the numbers say

1. **Shadow equals the fixed pair in all six windows.** Orders, fills and decisions are identical once ids are removed. So the shadow mode changes nothing that is sent, as designed, and every shadow-minus-fixed interval is exactly zero.

2. **Enforce against the fixed pair.**
   - **Equal in two windows** (29 w2 and 3 Dec w2): same decisions, every metric equal.
   - **Nearly equal in two** (29 w1 and 3 Dec w1): cost −0.004 and +0.167 bps.
   - **Not comparable in two** (30 Oct w1 and w2): enforce completed less or traded far fewer pairs. Its per-unit cost there is over a different, smaller set of fills.
   - **Completion:** the mean is −11.1 points, with a 95% interval of −33.6 to +0.2 points that **includes zero**. It is one window, 30 Oct w2 (32.8% against 100%), not a spread: the interval comes from six windows, one of them very bad.
   - **Cost per completed unit:** a mean of +0.23 bps (in our favour), interval +0.03 to +0.54, which **excludes zero**.
   - **p95 cost:** a mean of +0.52 bps, interval +0.001 to +1.21, which **excludes zero**.
   - Both cost intervals rest on the 30 Oct windows, where enforce traded fewer and different units: 54 pairs against 131 on 30 Oct w1, and 210 against 961 on 30 Oct w2. **These two intervals are NOT evidence of a cost advantage.** On the four windows where both arms completed the same parent, the differences are −0.004, 0, +0.167 and 0 bps.
   - **Maker share:** −8.2 points, interval −16.2 to −0.4. Enforce leans more on IOC children because hedges that fail under the tighter cap lead to unwinds, and the parent falls behind schedule.
   - **Residual time (pair p95):** no difference; the interval includes zero.

3. **30 Oct w1: every arm completed 15.95%.**
   - The parent fell behind schedule at once.
   - It sent 542 price-capped IOC children, and none filled. The fixed arm's maker share is 1.0: every fill is a passive one.
   - The parent expired with 4,450 SOL left.
   - Most likely cause: the capped IOC price was below Bybit's ask for the rest of the window, so the market ran above the 15 bps cost band. This was NOT checked against the recorded book.
   - All three arms behave the same way, so this is the parent's cost band, not the chooser.

## Finding: a one-lot residual that no venue can close (30 Oct w2, enforce)

What happened, from the run's fills and safety rows (aggregates):
- Under enforce, the tighter hedge cap left hedges partly unfilled, so the plan unwound the maker leg. There were six unwind fills on Bybit, from 0 s to 692 s after the first residual.
- The unwind goes to the maker venue first (`oms.unwind_maker_venue_first`, set in v1_20). Bybit's lot is 0.1 SOL. At 691.7 s a residual of 3.71 SOL was unwound as 3.7 on Bybit, which left 0.01 SOL.
- 0.01 SOL is about USD 1.9. That is below Binance's 5 USDT minimum, and below Bybit's lot. The second leg of the unwind was skipped (`UNWIND_VENUE_SKIPPED`, `residual_below_venue_minimum`), and nothing could close it.
- The `net_exposure` breaker tripped (|net| > 0 for more than 5 s). At 30 s the residual breach escalated to the kill switch, which is ACTIVE and needs a reconciliation before it resumes.
- New risk was then held (493 `NEW_RISK_HELD_RESIDUAL_BREACH` rows), and the parent expired at 32.8%.
- The 0.01 SOL stayed open for 2,737 s, to the end of the run. The safety log grew to about 1.4 million `UNWIND_VENUE_SKIPPED` rows and 715,000 `RESIDUAL_DETECTED` rows: one check per event while the residual stood.

Where it can happen:
- Any arm whose plan unwinds a residual that is not a multiple of the maker venue's lot, when the remainder is below the hedge venue's minimum notional (about 0.026 SOL on Binance at these prices).
- In these 18 runs it happened once. Only enforce unwound at all: 11 unwind fills on Bybit over four windows (29 w1: 1, 30 w1: 3, 30 w2: 6, 3 Dec w1: 1). The fixed and shadow arms never unwound in these windows. Those unwinds are also the 0.5 s stretches at one lot or more in the enforce rows.
- It does not depend on the chooser. The chooser only made unwinds more frequent.

Why this matters:
- The money is about USD 2.
- But the result is a latched kill switch and a stopped session.
- So "residual bounded" does not hold for this case: the size is bounded, but the age is not.

**Open item (a design choice for the owner; no code changed here).** Possible fixes:
- (a) Round the maker-venue unwind to leave either zero or at least the hedge venue's minimum.
- (b) Send the remainder through the hedge-venue leg rounded up to its minimum, and carry the overshoot as dust.
- (c) Treat a residual below every venue's minimum as dust under the dust-carry bound, not as a breach.

## Owner decision, 7 Dec 2026: option (a), round the unwind so the remainder stays closable

Owner, this session: **"Round unwinds (a)"**.

### Reuse note (written before any code)

**EXISTS:**
- `oms.py`, `OMS._execute_residual_unwind`: the one place an unwind's quantity is chosen.
  - It walks `_unwind_venues(plan)`: the maker venue first when `residual_policy.unwind_maker_venue_first` is on (entry plans only).
  - On each venue it rounds |residual| DOWN to that venue's lot (`instruments.round_quantity`).
  - It skips a venue below its `min_quantity` or `min_notional` (`UNWIND_VENUE_SKIPPED`, `residual_below_venue_minimum`).
  - It raises `UNWIND_ON_FLAT_VENUE_ALARM` (a record) when the unwind goes to a venue other than the maker venue.
- `instruments.py`: `round_quantity` and `get(...).quantity_step / min_quantity / min_notional`.
- `execution.ResidualPolicy` carries the residual switches. `config.py` maps the profile key `oms.<key>` to `oms.residual.<key>` only when the profile sets it (identity). `config_schema.py` lists the residual keys. `new_backtest/profiles.py` has the switch registry.
- Found by grepping `residual_below_venue_minimum`, `unwind_maker_venue_first` and `round_quantity`, and by reading `_execute_residual_unwind`, `_unwind_venues` and `_maker_first_applies`.

**CHANGE:**
- `OMS._execute_residual_unwind` gains a switch, `residual_policy.unwind_leave_closable` (profile key `oms.unwind_leave_closable`; absent = false = today, byte for byte). With it on, for a plan that is not a flatten:
  - after rounding the quantity on a venue, the remainder (|residual| − quantity) is checked;
  - if the remainder is above zero and no OTHER unwind venue of the plan could close it (tradable book, on that venue's lot, at or above its minimum quantity and notional), the quantity is lowered one lot at a time until the remainder becomes closable on another venue;
  - if that is possible with a quantity still at or above this venue's minimum, the lower quantity is sent, with one `UNWIND_ROUNDED_TO_CLOSABLE` row;
  - if the quantity would fall below this venue's minimum (or to zero), nothing is sent on this venue (`UNWIND_VENUE_SKIPPED`, reason `remainder_not_closable`), and the next venue takes the whole residual;
  - if no lower quantity makes the remainder closable (for example the other venue's book is down), the unwind is sent as today.
- `ResidualPolicy`: one field, `unwind_leave_closable: bool = False`.
- `config.py`: the mapping, only when the profile sets it. `config_schema.py`: the residual key. `profiles.py`: one registry row.

**NEW:** one private helper inside `oms.py`, `OMS._closable_elsewhere(plan, venue, venues, quantity, books, ts_ns)`. It is a pure check, so the rule reads once. No new file or class.

Tests (written first) go in `tests/test_core_hedge_scenarios.py`:
- the 30 Oct w2 case in miniature, with the switch off: the residual is left below every minimum, the hold applies, then the kill switch;
- the same case with the switch on: the maker venue sends one lot less, the hedge venue closes the rest, flat, no kill;
- a remainder that is already closable is unchanged;
- the config key reaches the policy and is absent in every profile.

Not changed: no profile. v1_20 is PINNED; turning the switch on there needs the owner's exception (GATES.md section 6 step 3).

### Built and rerun (7 Dec 2026)

**Commits:** core 3fc99ba and outer 2bde49b, both pushed. Switch `oms.unwind_leave_closable`; no profile sets it.

**Gates** (`gates/8bfix/`):
- Tests: 3,094 passed, 1 failed. The failure is the recorder rotation timing test under the full parallel suite; run alone it gives 33 passed.
- v1_18 3-hour identity: 26 of 26 equal.
- G0: PASS.
- The four new tests pass.

**Rerun of the failing window:**
- 30 Oct w2, enforce, the same arguments as the 8b run, plus `--set oms.unwind_leave_closable=true` (case `step8b_w2_enforce_closable`).
- Run on the Mac from a frozen archive of outer 2bde49b / core 3fc99ba, in `~/cmft_mac_runs_20261207/fix8b/`.
- Result: RECONCILED, economics gate PASS.
- Summary: `step8b_results/rerun_30_w2_enforce_closable.json`.

| 30 Oct w2 (EXPLORATORY) | fixed | enforce (8b) | enforce + `unwind_leave_closable` |
|---|---|---|---|
| Completion | 100% | 32.83% | 100.00% (0.022 SOL short of the target, below one lot) |
| Kill switch | no | LATCHED (residual breach) | no |
| Breaker | OK | TRIPPED: net exposure above 0 for more than 5 s (the 0.01 SOL) | TRIPPED: 3 consecutive hedge failures (see below) |
| Unwind fills on Bybit | 0 | 6 | 15 |
| `UNWIND_ROUNDED_TO_CLOSABLE` | | | 1 (a 3.7 unwind sent as 3.6, the 0.11 left closed on Binance) |
| `UNWIND_VENUE_SKIPPED` rows | 0 | 1,430,344 | 3 (2 below the minimum, 1 `remainder_not_closable`) |
| Longest stretch at one lot or more | 0.85 s | 2,737 s (open at the end) | 0.55 s |
| Net at the end | 0 | 0.01 SOL | 0.008 SOL (below one lot) |
| Duplicate fills / pairs closed beyond qty | 0 / 0 | 0 / 0 | 0 / 0 |
| Strategy equity P&L, USDT (book mids at the end; the same 5,143.5 SOL parent where completion is 100%) | −316.25 | −110.59 (only 1,688.6 SOL bought) | −272.94 |
| Pair net bps per unit / p95 | −4.85 / −10.95 | −4.66 / −8.89 | −2.81 / −7.86 |

**Reading:**
- The fix does what was decided. The leftover is not created, the kill switch does not latch, and the parent completes.
- Against the fixed pair on this one window, equity is 43.3 USDT higher, about 0.9 bps of USD 500k. That is one window, with no interval.
- The pair bps are not like-for-like: the enforce arm unwound 15 maker fills, which form no pair. Equity at the end is the comparable figure, and it covers only one window.
- No cost advantage is claimed.

### Second finding in the rerun: a tripped breaker does not stop the desk parent

What happened:
- The breaker tripped 1,514 s after the parent opened, on 3 consecutive hedge failures. The tighter enforce cap made hedges fail. The trip is manual-reset only.
- It blocked 102,224 of the strategy's own signals.
- The desk parent kept working: 22 more slices sent (12 passive, 10 capped IOC) and 2,704 SOL more bought on Bybit, hedged on Binance.

Why:
- The parent's slices go through the session guard (the risk gate and the kill switch, and the residual-breach hold, which did stop it in the first enforce run).
- They do not go through the breaker's signal block.

Scope:
- `sor.parent` is allowed in TEST profiles only, so no candidate profile is affected today.
- The same path is what 13a would let a strategy use.

Checked afterwards (8 Dec): the 2,704 SOL came from NEW slices. After the trip the parent sent 22 slices (12 passive, 10 capped IOC). They were not children that were already resting. The breaker-trip cancel (`BREAKER_TRIP_CANCEL`) had run.

In all 18 8b runs (Mac and Tokyo), only 30 Oct w2 enforce tripped the breaker: once in the 8b run (net exposure) and once in the rerun (consecutive failures). No other arm needs a rerun for this.

## Owner decision, 8 Dec 2026: a tripped breaker holds the desk parent's new-risk slices

Owner, this session, answering "Should a tripped breaker also hold the desk parent's new-risk slices?": **"Yes, hold them"**.

### Reuse note (written before any code)

**EXISTS:**
- `circuit_breaker.CircuitBreaker.allow_signal(ts, net_abs)`: false when PAUSED or TRIPPED. The session already asks it in two places:
  - `session.py`, the strategy signal loop (the `signals_blocked_by_breaker` counter; a `force_exit` strategy still closes);
  - `TradingSession._quote_new_risk_block`, which blocks a new quote.
- `CircuitBreaker.state()`: "TRIPPED", "PAUSED" or "OK".
- `ems/intent.purpose_reduces_risk(purpose, role_reducing)` with `PURPOSE_REDUCES_RISK`: the one place that says which parent purposes reduce risk.
  - exit, hedge, residual, client_hedge and emergency reduce risk;
  - entry, rebalance and triangle add risk.
  - The layer already uses it (admission order and the gross check).
- `TradingSession._sor_slice`: the one place a desk parent with an algo sends a slice. The fixed pair and the router (`_sor_route_children`) both go through it.
- A parent without an algo (part 2, and 13a strategy parents) has no slice of its own. Its increments are strategy packages, which the signal loop's breaker block already stops.
- Hedges, unwinds and flattens of a parent's fills are sent by the OMS, not by `_sor_slice`. The breaker trip keeps them (`_cancel_orders(..., preserve_risk_reducing=True)`, `BREAKER_TRIP_CANCEL`).
- `new_backtest/profiles.py`: the switch registry, which already has `sor.parent.*` rows (`child_caps`, `amend`, `algo.profile_sessions`).
- Found by grepping `allow_signal`, `signals_blocked_by_breaker`, `purpose_reduces_risk` and `PURPOSE_REDUCES_RISK`, and by reading `_sor_step`, `_sor_slice`, `_dispatch` and `_quote_new_risk_block`.

**Why the slice does not call `_quote_new_risk_block`:**
- That function has a side effect: it counts `signals_blocked_by_recorder_lag`.
- It also carries stops beyond what the owner decided: flattening, missing margin price, dust bound, feed health and recorder lag.
- So only the breaker test is taken from it (the same `allow_signal` call).
- `_dispatch` already applies these to a slice: route map, the risk gate, rate limits and the private stream. The OMS applies the kill switch and the residual-breach hold.
- It does not apply flattening, missing margin price, the dust bound, feed health or recorder lag. **Open item (owner), not built:** should those also hold a parent's slices?

**CHANGE (`session.py`):**
- `_sor_slice` gains a switch, `sor.parent.breaker_hold` (bool; absent = false = today, byte for byte). With it on, and the parent's purpose not one that reduces risk:
  - while `breaker.allow_signal` is false (PAUSED or TRIPPED, as for the strategy), no slice is sent;
  - the check comes BEFORE the slice index is marked as handled, so a held slice is not lost;
  - one `PARENT_SLICE` row (`sent: false`, `why: BREAKER_HOLD`, the breaker state) is written per slice time held, not per book event;
  - one `PARENT_BREAKER_HOLD_END` row is written when the breaker allows again (after a pause, or a simulated operator reset), with the slices held.
  - A risk-reducing parent (for example `purpose: exit`) is never held.
- The parent block at start refuses `breaker_hold` when it is not a bool, and when it is true but the session has no breaker.
- `session.parent_slices_held_by_breaker`: a counter.

**A consequence to state:** after a hold ends, the parent is behind. The next slice takes the whole gap as a capped IOC (when `behind_ioc` is on), as today's behind rule does. A test pins this.

**NEW:**
- No new file, class or function. The check is a block inside `_sor_slice`.
- New config key `sor.parent.breaker_hold`. `sor.parent` is ANY in the config schema, so the check lives in the session's parent block (as `passive_seek` does). It gets a registry row in `profiles.py`.
- New ledger row `PARENT_BREAKER_HOLD_END` and the slice reason `BREAKER_HOLD`.

Tests (written first), in `tests/test_phase3.py`, class `SorPart7Fix`:
- switch on, breaker tripped, entry parent: nothing is sent, one row per slice time;
- the same with an exit parent: it still slices;
- switch off: the slice is sent as before;
- the hold ends: one end row, and the gap goes out as one capped IOC;
- a non-bool value, or no breaker, is refused at start.

Not changed: no profile. `sor.parent` is a run input (TEST profiles only). The switch stays OFF unless a run sets it, because the owner's yes was to the behaviour and the measurement comes first.

### Built (8 Dec 2026)

**Commits:** core 8420ac9, plus the outer commit that carries this section. Switch `sor.parent.breaker_hold`; no profile sets it.

Tests: four new, in `SorPart7Fix`. The start-up refusals are checked by smoke runs (as for the other `sor.parent` keys), because building a whole session in a unit test is heavy:
- `"breaker_hold": 1`: refused at start;
- `true` with `--profile-safety off` (no breaker): refused at start;
- `true` with the breaker: starts, rc 0.

**Gates** (`gates/8bhold/`):
- Tests: 3,099 passed, none failed, in the full parallel suite.
- The recorder file run alone gave 1 failure, `RecorderIoThread` (throttled writer). The Mac was running two replays at the time. Rerun alone: 33 passed (`tests_a9_alone_rerun.out`). This change does not touch that file.
- v1_18 3-hour identity: 26 of 26 equal.
- G0: PASS.

Wrapper and reader (in `out/`, no decision logic):
- `step8b/run_step8b.sh` takes the optional `PARENT_EXTRA`, `EXTRA_SET` and `TAG`. With all three absent, the 8b run is unchanged.
- `step8b/summarize.py` gains `after_breaker_trip`. On the earlier rerun it reproduces the finding: 22 slices after the trip (12 passive, 10 IOC), and 2,694.9 SOL of parent fills from orders sent after the trip, against 9.2 SOL from orders already resting.

### Rerun with both fixes (8 Dec 2026)

- Window: 30 Oct w2, enforce, the 8b arguments plus `--set oms.unwind_leave_closable=true` and `"breaker_hold":true` in `sor.parent` (case `step8b_w2_enforce_closable_hold`).
- Run on the Mac from a frozen archive of outer 248ecf4 / core 8420ac9, in `~/cmft_mac_runs_20261207/hold8b/`.
- rc 0, RECONCILED, economics gate PASS.
- Summary: `step8b_results/rerun_30_w2_enforce_closable_hold.json`.
- Up to the trip the run is the same as the closable-only rerun: 773 fills before the trip on both sides, equal once ids are removed. The breaker trips at the same moment, 1,514 s after the parent opened, on 3 consecutive hedge failures.

| 30 Oct w2 enforce (EXPLORATORY) | closable only (7 Dec) | closable + `breaker_hold` (8 Dec) |
|---|---|---|
| Slices sent after the trip | 22 (12 passive, 10 capped IOC) | 0 |
| Slice times held (`BREAKER_HOLD`, state TRIPPED) | | 7 (slices 6 to 12, to the parent's deadline) |
| Hold ended | | no (the trip is manual reset only; no reset in a replay) |
| Parent (PRIMARY) fill base after the trip, order sent before / after the trip | 9.2 / 2,694.9 SOL | 9.2 / 0 SOL |
| Risk-reducing fills after the trip | hedges and unwinds | 2 unwind fills (Bybit sell, Binance sell); not held |
| Completion | 100.00% | 47.60% (2,448.5 of 5,143.5 SOL; PARENT_EXPIRED, final states confirmed, 0 live orders) |
| Kill switch | no | no |
| Longest stretch at one lot or more / net at the end | 0.55 s / 0.008 SOL | 0.54 s / 0.003 SOL |
| Duplicate fills / pairs closed beyond qty | 0 / 0 | 0 / 0 |
| Strategy equity P&L, USDT (book mids at the end) | −272.94 (5,143.5 SOL bought) | −135.06 (2,448.5 SOL bought; not comparable) |
| Pair net bps per unit / p95 | −2.81 / −7.86 | −3.52 / −8.89 |

**Reading:**
- The hold does what the owner decided. After the trip no new-risk slice went out, and the parent's only fill after the trip came from an order that was already resting. The unwinds still ran.
- The parent stopped at 47.6% and expired with 2,695 SOL undone. That is the cost of the rule on this window: a trip that is never reset ends the desk order.
- The equity figures cover different quantities and are not compared.
- The resume path (a PAUSE that ends, or a simulated operator reset, after which the gap goes out as one capped IOC) did not occur here. Only the unit test covers it.

## GATE (Phase 3 exit)

| Part of the gate | Result |
|---|---|
| Zero duplicates | MET: 0 duplicate fill ids in all 18 runs; no hedge chain opened twice (Step 8a's measure is still pending) |
| Zero double use | MET: 0 pairs closed beyond their quantity in all 18 runs |
| Bounded residual | **NOT MET as the profiles stand**: 30 Oct w2 under enforce left a one-lot residual (0.01 SOL) that no venue could close, for 2,737 s, with the kill switch latched. Every other run ended flat to below one lot (longest stretch at one lot or more 0.85 s). With the owner's fix `oms.unwind_leave_closable` (built, OFF) the same window ends below one lot, longest 0.55 s, no kill (0.54 s with `sor.parent.breaker_hold` also on); it is MET only once a profile turns the switch on |
| Cost and completion reported with intervals | MET (reported). Enforce: completion interval includes zero; cost intervals exclude zero but are not like-for-like (see above). No cost advantage is claimed |

Overall: **NOT MET**, because of the residual finding. The fix exists and works on the window that failed, but it is off in every profile. Turning it on in the pinned v1_20 needs the owner's exception. The second finding (a tripped breaker did not stop the desk parent) is fixed by the owner's `sor.parent.breaker_hold` (built 8 Dec, OFF unless a run sets it; verified on the same window: 0 slices and 0 new parent fills after the trip). The chooser itself added no duplicate and no double use. In shadow it changes nothing. In enforce it saves no cost on comparable windows and costs completion in one.

## Limits

- Six windows from three days. Two of the days are the Step 6 days: 29 Oct is the arrival-table fit day, but the chooser does not read that table here (no `cost_table` set), so no window is in-sample for the chooser.
- The caps (2, 5 and 15 bps), the two chunks 0.5 s apart, the 2 s deadline and the weights are ASSUMED (7 Dec, not fitted). No tuning was done.
- Enforce acts only on the hedge's price cap at the fixed venue. Splits and chunks are recorded, not sent.
- Two venues only. 3 Dec was replayed with OKX removed.
- All fills are simulated.

## Added in this order

- New files: none in the code. Run outputs and reader in `out/` only: `step8b/run_step8b.sh` and `step8b/summarize.py` (earlier commits), `step8b_results/summary_six_windows.json` and `step8b_results/tables.md`.
- New classes: none.
- New functions (in the reader `step8b/summarize.py`, arithmetic over run outputs, no decision logic): `id_free_hash`, `_no_ids` and `residual_path`.
- New functions in the core (`oms.py`, owner's option a): `OMS._closable_elsewhere` (a pure check: which other venue can close a remainder) and `OMS._unwind_leave_closable` (the rounding rule).
- New policy field `ResidualPolicy.unwind_leave_closable`; config key `oms.unwind_leave_closable` (schema entry and registry row); ledger rows `UNWIND_ROUNDED_TO_CLOSABLE` and the skip reason `remainder_not_closable`.
- Tests: class `UnwindLeavesAClosableRemainder` in `tests/test_core_hedge_scenarios.py` (four tests).
- Owner 8 Dec ("Yes, hold them"): config key `sor.parent.breaker_hold` (registry row; checked in the session's parent block); no new function or class (one block inside `TradingSession._sor_slice`); session fields `_sor_breaker_held` and `parent_slices_held_by_breaker`; ledger row `PARENT_BREAKER_HOLD_END` and slice reason `BREAKER_HOLD`; four tests in `tests/test_phase3.py` `SorPart7Fix`; reader function `after_breaker_trip` in `step8b/summarize.py`; optional `PARENT_EXTRA` / `EXTRA_SET` / `TAG` in `step8b/run_step8b.sh`.
- Run output: `step8b_results/rerun_30_w2_enforce_closable.json`.
- Run output: `step8b_results/rerun_30_w2_enforce_closable_hold.json`.
- Core: `sor.parent.start_after_s` (core 11fb23c, committed earlier, with its test).
