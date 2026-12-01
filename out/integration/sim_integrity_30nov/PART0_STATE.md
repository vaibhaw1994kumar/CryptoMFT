# Part 0: state of the tree against the 30 Nov order (report only)

**The order:** "Simulator and accounting integrity before any impact-model work" (owner, 30 Nov).
- Written 30 Nov from the code at the commits below. No code was changed for this report and no run was made.
- **Applied:** the owner's decisions on the coordinator's four notes, and "Funding and reconciliation issue is already handled".

## 0. What is committed now (owner's typed yes, 30 Nov; not pushed)
| Batch | Core | Outer | Gates on that commit's own tree |
|---|---|---|---|
| Impact audit items 1, 3, 4, 5 (B-2 switch) | 75c00a5 | 2031ac8 | G1 = 93 baseline, G3 14/14, v1_18 3 h 26/26, G0 31/31 |
| C4 funding-rates option | 91834d8 | 4eadf52 | the same |
| Funding reconciliation fix | c2e98a4 | b0d26c6 | the same |

- **Gate folders:**
  - `impact_audit_29nov/gates_commit_staged`
  - `c4_30oct_fullday_funding/gates_commit_funding_option`
  - `c4_30oct_fullday_funding/gates_commit_reconcile`
- **How each tree was gated:** from a `git checkout-index` export of that commit's index.
- **The impact tree's G1:** two run artefacts were rerun and pass (`G1_RERUN.txt`).
- **The impact tree's G3:** it ran after that commit. Its result files are uncommitted.

**Still uncommitted in the tree:**
- The duplicates clean-up: 8 dead `SessionReplay` methods removed, plus `tests/test_no_duplicate_definitions.py` and `gates_duplicates/`.
- The OKX User-Agent: `testnet.py`, `scripts/testnet_amend_drill.py`, `tests/test_okx_demo_k3.py`.
- `CLAUDE.md`, which is not this session's edit.

**The order's Part 0 list of core files:**
- `reconcile.py`, `ledger.py`, `funding.py`, `simulation/impact.py`, `session.py` and `execution.py` are now committed (above).
- Only `testnet.py` (the User-Agent) is still uncommitted.

## 1. Item by item
| Item | Status | Evidence, and what is not covered |
|---|---|---|
| **A1** Level 3 sells the same liquidity more than once | **NOT FIXED.** Level 3 is refused at startup on every runtime (`refuse_unsafe_impact`, 75c00a5), so no run can reach it. | **Test:** `test_4_R1_level3_must_not_sell_the_same_level_twice` (`tests/test_impact_model.py`), expectedFailure today. It is the audit's case: bids 100.00 × 50 and 99.99 × 100, three 50-lot sells, shift 0, then −1, then 0.<br>**Cause, as diagnosed by the audit (R-1) and reproduced in memory but not yet proven by a test that isolates it:** each Level-3 taker walk runs on a fresh shifted `CoreBook` copy (`queue_adapter.py _impact_shifted`). Every copy carries the same snapshot marker (1, 0), and `_consumed` is keyed by the shifted price, so a change of shift points the withheld take at another level. That is the order's candidate 2, "consumption recorded at shifted prices, looked up at other prices". Part A must confirm it, not assume it.<br>**Not yet written:** the order's exact unit test (asks 100,000 × 0.50 / 100,001 × 0.80 / 100,002 × 1.50, buy 0.80) and the other acceptance tests. |
| **A2** When consumed liquidity counts as refilled | **NOT DONE.** Per the owner: no count, fake-book tests instead. | **Correction to the order's premise:** see section 2. `own_impact: overlay` is not the rule v1_18's hedges use on the session runtime. |
| **A3** Snapshot or resync must not restore consumed hedge liquidity | **BUILT AS A SWITCH, OFF.** `own_take_snapshot_release` (profile key, default true = today's rule); `DeterministicVenueAdapter.release_withheld_on_snapshot`. | **Tests:** `test_5_B2_switch_keeps_our_take_through_a_historical_snapshot` (passes) and `test_5_B2_..._must_not_bring_our_take_back_at_once` (expectedFailure on the default, by design while v1_18 is pinned).<br>**Gap:** the order's "take, snapshot, **resync**" test does not exist. Only a snapshot is tested; a resync moves the same marker but is not exercised.<br>**Measured, EXPLORATORY:**<ul><li>29 Oct 3 h: 1 order, 0 fills, nothing to release.</li><li>30 Oct 3 h (VM): 2 Binance takes, 0 releases, OFF = ON.</li></ul>No snapshot fell near the C4 hedges. |
| **A4** Duplicate `_book` definitions | **NOT DONE.** The dead copies are removed, but in the uncommitted duplicates batch. The replay does not use the shared feeder. | **Count:**<ul><li>`HEAD` has two `SessionReplay._book`, at lines 737 and 798. Python runs the later one, the inline copy.</li><li>The working tree has one, at line 717, also the inline copy. It does not call `SimulatedVenueFeeder.on_book` (`queue_adapter.py:615`).</li><li>No third `_book` exists on the book path. The other `_book` methods are unrelated economic-event bookers: `funding.py:376`, `periodic.py:64`, `borrow.py:377`.</li><li>`backtester.py` has none.</li></ul>**Still to do, per the owner's rule:** consolidate onto `on_book`, carrying `mark_from_mid` and the level-3 shift (now refused) into the feeder, with the v1_18 3 h identity at 26/26. The feeder also seeds a not-ready view from the core book, which the inline copy does not; the effect is not measured. |
| **A5** One causally consistent market state | **NOT DONE.** | **Audit R-2:** the session's core books get raw events only. The strategy, the hedge cap, PostOnly at arrival, valuation and gates read them. Queues and fills run on the shifted view and prints. **R-3:** the shift is timed by receive time. **R-4:** a re-seed changes queues with no data behind it.<br>None of this can run today (level 3 is refused). **No test yet.** |
| **A6** Funding in reconciliation | **DONE** (owner: "already handled"). Committed core c2e98a4, outer b0d26c6. | **Tests:** `FundingInTheExecutionReconciliation`: booked funding is no mismatch; a run without funding is unchanged; a wrong fee is still caught with funding booked; a reversed settlement nets out.<br>**Gates:**<ul><li>Its commit tree: G1 = baseline, G3 14/14, 26/26, G0.</li><li>The C4 30 Oct full-day funding rerun on the VM: both economics gates PASS.</li><li>The saved exec reconciliation, recomputed with funding: passes.</li></ul>**Not on the VM:** the VM has only the funding-option patch. **Not reworked.** |
| **A7** Round-trip financial tests | **PARTLY.** | **Item 4 scenarios in `test_impact_model.py`, on the core adapter walk:**<ul><li>1 and 2: buy then sell, sell then buy. They assert inventory flat, walk cost in USDT, P&L = −cost = cash, and the real book untouched.</li><li>3: round trips on a static book never make money, in both own-consumption modes.</li><li>5: refill on the curve.</li><li>7: cross-venue at several horizons.</li><li>10: walk + fee = total USDT.</li><li>11: stress invariants.</li><li>12: repeat run identical.</li></ul>**Not covered:** fees and realised P&L as separate ledger lines, funding, position limits, partial fills moving only executed quantity, concurrent parent orders against the same liquidity, recovery only by market events.<br>**`test_core_hedge_scenarios.py`** (80 tests): fills, positions, per-venue cash and fees on hedge, retry and unwind paths. No book depletion, no realised P&L, no funding.<br>**`test_close_pairs.py`** (15 tests): close-quote decisions only, no money.<br>**A1's double sale is still expectedFailure,** so "fails when reintroduced" holds only once A1 is fixed. |
| **B1** Average cost against peak move | **DONE** (item 1, 75c00a5). | `avg_exec_cost_bps` (level 1) and `peak_mid_move_bps` (level 2); `cost_bps` stays as the alias. **Test:** `UnitsAndNames`. |
| **B2** Costs in total USDT, in one place | **HELPERS DONE.** | `notional_usdt`, `total_cost_usdt` and `avg_cost_bps_of_total` (`impact.py`); scenario 10 uses them.<br>**Not written:** the order's exact test (200.00 × 40 / 200.10 × 30 / 200.20 × 30, buy 100: 20,009 against 20,000, 9 USDT, 0.09 per SOL, 4.5 bps), and "Level 3 never charges again what Level 1 charged" (audit T-2: with `refill` plus level 3, the consumed size is removed AND the book shifted by a peak that already contains the walk). |
| **B3** Negative intercept | **NOT DONE.** | The fitted form (a) has a = −0.204 (n 30,377, `out/integration/cost/impact/impact_fit.json`). `ImpactConfig.__post_init__` refuses every field below 0, so every settings file uses form (b) (K-5). No admissibility decision or test. |
| **B4** Unsupported order sizes | **NOT DONE.** | No fitted range is recorded; `impact.py` has no range check (K-6). Median Q/D is 0.004 for runs and 0.0008 for orders. |
| **B5** Cross-venue response | **NOT DONE.** | `ImpactConfig` has `cross_bybit_to_binance` and `cross_binance_to_bybit`, but they are contemporaneous co-movement, OLS through the origin, not split by side, h = 0 at every age (T-4). No causal estimate. |
| **C1** Data split | **NOT DONE.** | **K-1:** sigma and volume from the 29 Oct holdout. **K-2:** 3 of 15 March days used (TRAIN 03-01, SELECT 03-08 and 03-11), and the March holdout 03-13..15 exists locally. **No date register exists.** |
| **C2** Definition of D | **NOT DONE as a record per fit.** | The audit found the definition mostly met (side, touch, band, base units), but not recorded per fit, with K-7 (book validity not checked), R-5 (depth read after the fill) and K-5 (k 10 against 5). |
| **C3** Parameter uncertainty | **NOT DONE.** | Intervals exist only for phi and the cross terms (block bootstrap); none for a, b, delta and Y. Silent clipping exists: phi to [0, 1], and tau and delta at the grid edges (K-4). |
| **C4** Impact sweep | **NOT DONE.** Per the owner: no rerun. | `run_impact_sweep.sh` points at `impact_overlay_settings.json`, which was overwritten at 16:59 on 14 Nov. `impact_overlay_settings_first_fit.json` matches all three on-runs (P-1).<br>**To do:** fix the reference, record the settings per run, and write the repeat test on fake books with the owner's corrected figures, 200,023 total and 100,011.50 average. |
| **D** Gate for Level 3 | Level 3 is refused at startup (`refuse_unsafe_impact`). Per the owner, the refusal stays until A and B pass and the owner removes it. | — |

## 2. A2: the own-take rule v1_18 actually runs (from the code, no run)
There are **two** own-take mechanisms. Which one applies depends on the engine, not on `own_impact` alone.

**1. `own_impact: overlay`: the view book's shadow overlay** (`simulation/order_book.py`).
- **What it does:** a take is written to `overlay_bid` / `overlay_ask` by `consume_overlay`.
- **When it is cleared:** any public update of that price level pops the entry (`apply_delta`, line ~368), whatever size the update shows, and so does a trade-tape repair through the level (line ~426).
- **Who uses it:** the only caller of `consume_overlay` is `TakerExecutor` (`fill_engine.py:127`). The old engine `backtester.py` uses it, through the REFERENCE profiles and the March pool scripts.
- **On the session runtime** (`batch_backtest session`, the path v1_18 runs on): the view books are built with `own_overlay=True`, but nothing calls `consume_overlay`. So this rule never applies to v1_18 session runs.

**2. The core adapter's withheld takes** (`execution.py DeterministicVenueAdapter._consume` / `_refresh`).
- **Who uses it:** this is what the session runtime's hedges (core OMS → `QueueAwareVenueAdapter`) use.
- **What a take records:** `[taken, published]`, where `published` is the displayed size at the take. The core book itself is never changed by our fill.
- **At the next read of that instrument's book** (`available`, `_execute`):

| What the venue's book shows at that price | What happens to our take |
|---|---|
| a snapshot or resync since the take (the marker changed) | **released at once**, all of it (B-2), unless the B-2 switch is off |
| the level is gone | dropped |
| a **smaller** size than `published` | the decrease is read as reflecting ours: `taken -= published − current`, and dropped at ≤ 0 |
| the **same** size | kept unchanged (the venue has not reflected it) |
| a **larger** size | kept unchanged; `published` becomes the new size, so the increase is new size we may take |

- **On recorded sessions (29 and 30 Oct):** the hedge walks the real core book, so all five rows apply.
- **On March data with `hedge_arrival_book: truth`:** each walk uses a fresh truth copy whose marker is always (1, 0), so the release never fires, and only rows 2 to 5 apply.
- **The refill mode** (`own_impact: refill`, tau 3.5 s, ASSUMED) is a third path through `OwnTakeLedger`. It is off in every profile.

**For the fake-book tests the owner asked for (same, larger, smaller):**
- They should test **mechanism 2**, the one v1_18 runs.
- Three cases already appear inside `test_5_B2_switch_...`, with the switch off: shrink by 30, grow to 80, vanished.
- There is no same-size case, and none on the default path. Part A2 adds them as their own tests and proposes the rule.

## 3. Runs skipped under the run rule
- **None made.**
- **Not to be made, per the owner:**
  - the A2 count on 29 Oct (no count);
  - the C4 sweep rerun.
- **Would need the owner to name them:**
  - any B-2 run with hedges beyond 30 Oct 3 h;
  - any full-day run.

## 4. Open points for the owner before Part A code
1. **A4:** confirm the order. The duplicates batch (dead copies removed, guard test) is uncommitted; consolidating onto `on_book` builds on it. Commit it first (its gates are in `gates_duplicates/`, run on the tree of its time), or include it in the A4 change?
2. **A2:** the order's premise names `own_impact: overlay`, but v1_18's session hedges run mechanism 2. Proceed with tests and a rule proposal for mechanism 2, and note mechanism 1 as REFERENCE-engine only?
3. **A3:** add the resync case. The switch stays OFF by default, so v1_18 is unchanged.
