# Part 9 follow-up (owner, 5 Dec, revised): cheap checks first, one run only

**Status.** Items 1–5 are done (read-only on existing files; outer `a32e9cd`). **Owner's answers in this chat:** item 6 "Yes, rebuild D12"; item 7 **No**. So item 8 is **NOT RUN**.

**Reuse note** (owner rule, 5 Dec). Items 1–5 are reading only.
- **EXISTS:** the run outputs on the Tokyo VM (`~/cmft_sor_20261205c`, `~/cmft_sor_20261205d`) and the 3 Dec recording (`~/cmft_okx_rec_20261202c/rec3v`).
- **Code read, not changed:** `oms._recompute_plan_economics`, `economics.py` (`plan_net_pnl_matches_equity_pnl`), `session._margin_warning_step`, `ems/venue_selector.split_hedge`, and the `hedge_arrival_book: truth` path in `simulation/queue_adapter.py`.
- **CHANGE:** none.
- **NEW:** six short-lived readers in `part9_followup/` (results only; no reusable logic).

**Everything here is EXPLORATORY.**
- Data: v1_22, 3 Dec (rec3v), the ASSUMED desk limits of the Part 9 rows.
- Raw outputs stay on the VM. The report holds aggregates only, with no order ids.

## 1. dyn_cap: the 2.91 plan-to-equity residual (22.90 against 19.99). EXPLAINED

**Neither the 17.49 SOL pending at the trip nor the 13 dust-carry events.**
- The trip plan is clean: it bought 17.5 on Bybit, then unwound 17.4 on Bybit and 0.09 on Binance, leaving +0.01 SOL.
- Dust carry moves sub-lot amounts of 0.01 SOL.

**The cause is how the two sides value the hedged inventory still open at the end.**
- **A plan's `net_pnl`** (`oms._recompute_plan_economics`) is: cash − fees − unwind cost + **net residual across venues × one average mid**.
  - A hedged pair left open (long one venue, short another) nets to 0, so the plan values it at 0.
- **Equity** marks each venue's position at that venue's own end mark.
  - The end marks were Bybit 67.795, Binance 67.805 and OKX 67.775.
- **dyn_cap ends with 218 SOL of hedged entries open:** Bybit +181.94, OKX +36.40, Binance −218.33 (net +0.0074 SOL).

| | USDT |
|---|---|
| Plans' cash (fees included), summed from the 283 fills | 22.398 |
| + the 0.0074 SOL net residual of one plan, marked at about 67.7 | +0.50 → **22.90** (the gate's plan figure) |
| Equity: the same cash + the open inventory at the per-venue end marks (−2.407) | **19.99** (the gate's equity figure) |
| **The open inventory's cross-venue mark term** (short Binance at the highest mark, long Bybit and OKX at lower marks) | **−2.911 = the residual** |

**The same term in the other arms:**

| Arm | Term | Result |
|---|---|---|
| split_cap | **+0.892** (long Bybit 536 against shorts on Binance and OKX; OKX's lower mark helps) | under the tolerance of 1, PASS |
| dyn_asrun | −0.411 | PASS |
| split_asrun | −0.318 | PASS |

**Reading.**
- The ledger is right (identity residual 0). The check compares two valuations of an open hedged book, and the difference is the cross-venue mark spread × the open size.
- At desk size (hundreds of SOL left open) one tick of spread exceeds the fixed 1 USDT tolerance. So the check FAILs on a correct ledger.

**Correction, verified 6 Dec (owner: "Valuation check").**
- **The fix already exists:** `operations.economics_open_basis` (P8, owner 3 Dec; `economics.open_basis_term`, applied by `runner.write_economic_artifacts`, which the replay calls). It adds Σ venue position × (its closing mark − the mean mark) to the plan − equity difference before the tolerance.
- **v1_22 turns it on** (SOR open item 4, outer 3c417d7, 5 Dec, after these runs).
- **The dyn_cap run's own numbers** (Tokyo `~/cmft_sor_20261205c/out_dyn_cap`, read only):
  - End marks, derived as (closing equity − USDT balance) ÷ SOL position: Binance 67.805, Bybit 67.795, OKX 67.775; mean 67.791667.
  - Positions: Bybit +181.937436, OKX +36.40, Binance −218.33.
  - Open-basis term **−2.911275**; the check's difference **+2.911176**.
  - **Difference + open basis = −0.000099 USDT: PASS** (tolerance 1).
- **The other arms** would carry the same term (split_cap −0.892 is offset by its own +0.89 basis). They already pass.
- **Not done:**
  - The four arms were not rerun with the switch on. This is arithmetic from their stored outputs, by the switch's own formula.
  - **v1_20 (the CANDIDATE) does not set the switch.** At its sizes (two venues, up to about 400 SOL gross) the term is the end spread × the open hedged size and can pass 1 USDT. Turning it on in v1_20 changes the candidate profile, so it needs the owner's yes.
  - `operations.economics_plan_tolerance` (1e-6 + one tick × Σ|q|, owner 3 Dec) also exists, OFF, and is not used here.
- **Also:** "flat at end" in the Part 9 rows meant net flat only. Every arm ended with hedged entries open on each venue: 218 / 536 / 41 / 32 SOL.

**Found in passing.** The 0.0074 SOL odd amount comes from the maker-fill model splitting Bybit maker fills into non-lot pieces (for example 5.237435998306 SOL). One plan's pieces do not sum to whole lots. It is the same 0.0074 in dyn_cap and split_cap.

**A fix is NOT built; the owner's call.** The options:
- mark a plan's open legs per venue;
- scale the tolerance with the open notional;
- or report this term separately.

## 2. Parent cut (ii): why the strategy recorded zero evaluations. EXPLAINED

- **The cuts differ only by `--gross 8000`,** which sets `arb.max_venue_imbalance_base` to 8,000 SOL.
- **The session's margin-warning step** (`session._margin_warning_step`, A4) checks free margin against `free_margin_multiple` × the initial margin **at the hard cap**:
  - 8,000 SOL × about 72.7 = about USD 580k notional;
  - the ASSUMED margin tiers end at USD 500k, so the tier table returns no initial margin;
  - the check treats "no value" as a breach (`BYBIT:free_margin`).
- **Result:**
  - a margin WARNING from the first event (19:32:33, `LIMIT_STATE margin_warning ACTIVE`) that never cleared: one episode;
  - `stop_quoting_reasons: {margin_warning: 264,751}`;
  - **every strategy call was skipped** (`signals_blocked_by_limits` 264,751; evaluations 0).
- **The SOR parent kept running,** because its slices are not strategy signals.
- **Cut (i)** (1,500 SOL, about USD 109k) is inside the tiers: no warning, and it evaluated normally.
- **The same in folder d** (the D4 IOC rerun).
- **Reading.** An ASSUMED input: a cap beyond the ASSUMED tier table. Not a strategy defect. The tier table, or the cap, would need to cover USD 580k for cut (ii) to quote.

## 3. split_asrun: why 19 split events sent no OKX hedge. EXPLAINED

- **The rule:** `split_hedge` (`ems/venue_selector.py`) gives each next unit to the venue that is cheapest **after its taker fee** (book walk included, `walk_cost` true).
- **One event per split hedge:** the OMS writes a `HEDGE_SPLIT` event for every split hedge, also when it lands on one venue (its reason is then `ONE_VENUE`).
- **As-run fees:**
  - OKX 5.0 bps (`okx_perp_regular`, ASSUMED) against Binance 1.7 bps;
  - Binance's book would have to be more than 3.3 bps worse at the child's size before OKX gets a unit. It never was at these sizes.
  - So all 19 split hedges went to Binance only, and all 72 hedge fills are on Binance.
- **Capital-plan fees (split_cap):** OKX 1.5 bps is below Binance's 1.7, and OKX got 10 hedges.
- **Not shown directly:** the `HEDGE_SPLIT` event's `pieces` field is not exported (it lives in the in-memory ledger). The answer comes from the rule and the fees.

## 4. The three failure times: why the first hedge found nothing inside its cap. EXPLAINED

**Every counted failure** (all arms; `part9_followup/marks_and_fail_iocs.txt`) is a first hedge IOC on Binance:

| Time | Arms | Hedge | Cap | The strategy's view at arrival |
|---|---|---|---|---|
| 07:08:16.55 | as-run | sell 2.9 | 67.24 | bid 67.27 × 868 |
| 09:24:24.86–.875 | capital plan | buys of 0.1 / 0.1 / 0.2 / 2.6 / 19.4 SOL | 66.28 | ask 66.24–66.25 |
| 09:49:29.06 (as-run) / .20 (capital plan) | all | sell 6.2 / 17.5 | 65.42 | bid 65.45 |

- **In each case the view's touch was inside the cap.** The IOC still found nothing, because:
  - the hedge executes on the **venue-truth book at its exchange-time arrival** (`hedge_arrival_book: truth`, recorded truth books);
  - the strategy and the OMS decide on the **view**, which applies events at their **receive** time.

**What the recording shows** (`part9_followup/fail_*.txt`, by exchange time):
- **07:08:16:**
  - .300–.400: sellers hit Binance's bid at 67.26, then 67.25–67.24.
  - .500: buyers took 1,086 SOL at **67.24**, so 67.24 was the ask and the bid was at most 67.23 when the 67.24-capped sell arrived at .546.
  - The same sweep hit our Bybit maker bid (2.9 at 67.23).
- **09:24:24:** from .500 Binance traded 66.29–66.31, buyers lifting 66.30–66.31. So the ask was at least 66.30 when the 66.28-capped buys arrived at .862–.875. Bybit printed 66.30–66.32 while our Bybit maker sells filled at 66.28.
- **09:49:29:** a sell sweep took Binance from 65.45 to **65.36–65.38** (.000–.100) and Bybit to 65.37–65.38, before the 65.42-capped sells arrived at .061 and .20.

**Why the view was old: the recording's receive lag** (`part9_followup/fail_lag.txt`, receive − exchange time). Normal is Binance 2–3 ms and Bybit about 4 ms. Around the failures:

| Time | Binance book | Binance trades | Bybit |
|---|---|---|---|
| 07:08:16 | **0.30–0.45 s** | 0.2–0.33 s | normal |
| 09:24:24 | **0.6–1.0 s** | up to 1.1 s | 0.5–0.8 s for about 0.75 s |
| 09:49:29 | **0.4–1.1 s** | 0.4–1.2 s | up to 0.84 s |

- The lag builds up and drains over about 2 s during a burst of trades. That fits a processing backlog.
- Whether it was on our recording host or upstream is NOT CHECKED. The recorder's close-worker stall fix of 4 Dec came after this 3 Dec recording.
- **So the strategy and the OMS saw a book up to about 1 s old, while the hedge met the market of that moment.**

**The 0.1 SOL hedges failed for the same reason, not because of size:** at 09:24:24 nothing on Binance was at or below 66.28 at the exchange-time arrival, so a 0.1 SOL IOC found nothing either.

**Reading.**
- These breaker counts come from a receive-lag gap in the recording, during fast moves, not from thin books or sizing.
- In live trading the same gap would be real if our feed lags like this, and the hedge would then miss too.
- Whether the replay's view should be timed by exchange time for these windows is a modelling choice: NOT CHANGED.

**Not done.** A full level-by-level rebuild of both books for 5 s either side. Binance sends diffs after a snapshot taken hours earlier, so rebuilding means replaying hours of deltas, which is not a cheap check. The trades (aggressor, price, size) pin the touch at each moment.

**Where the lag came from, traced 6 Dec (owner: "Then Feed lag").** These are read-only readers over the recorder's wire frames, which keep each exchange's own stamps: Binance `T` (match) and `E` (send), Bybit `cts` and `ts`, OKX `ts`. Outputs: `part9_followup/wire_lag.txt`, `rotation_stall.txt`.
- **How our receive stamp is taken:** a reader task on the recorder's single asyncio loop stamps each frame when it takes it from the connection (`live_feed._ArrivalBox`). So a stall of our process delays every exchange at once, and an upstream delay shows on one exchange only.
- **09:24:24 and 09:49:29: our recorder.**
  - A part rotation came 0.78 s and 0.86 s before the failure.
  - After it, no frame from any exchange was received for 500 ms.
  - Then Binance, Bybit and OKX, on three separate connections, all lagged about 750 ms at the same instant.
  - Each exchange's own internal delay stayed at 7 ms or less.
  - Binance ran on to 1.0–1.2 s while its heavy trade stream drained.
- **07:08:16: upstream, Binance only.**
  - Binance's book lagged 450 ms and its trades up to 880 ms; Binance's internal delay (E − T) stayed at 16 ms or less.
  - Bybit's book stayed at 24 ms or less and OKX's at 116 ms or less, so our loop was free.
  - No rotation fell in the window.
  - The delay is after Binance's send stamp: its gateway or the network path. Live trading would see this too.
- **Every rotation on 3 Dec blocked the recorder** (`rotation_stall.py`, 4,276 parts from 00:00 to 17:57 UTC, from the head of each part's wire file):
  - The block is the largest receive gap in the 2 s after a rotation: median **754 ms** (p10 683, p99 868, max 1,060).
  - Rotations came about every 15 s, so **3,198 s (4.95%) of the 17.95 h had no frame received from any exchange.**
  - In the 2 s after a rotation all three exchanges were delayed by more than 500 ms in 4,231 of 4,276 parts. In the window 5–7 s into each part, 0 were.
  - Parts rotate by size (8 MB), so rotations bunch up in fast markets (12:09:26, :29, :32), which is when hedges matter. The worst delays came there: 1.1–3.4 s.
- **What this means for 3 Dec results:**
  - The replay decides on receive time, so about 5% of the day the strategy and the OMS read books about 0.75 s old, while hedges execute on the exchange-time truth book.
  - The 3 Dec hedge failures, breaker counts, hedge success rates and pair P&L carry this recorder artifact. Do not rely on them as market facts.
  - Two of the three breaker failures are rotation blocks; one (07:08) is a real Binance-side delay.
  - The replay's recording-quality report does not see the blocks: sequence gaps 0 and stale intervals 0 on both venues in the 3 Dec cache runs.
- **Live:**
  - The block is our recorder's synchronous part close (code before 4 Dec), not an exchange property.
  - The 4 Dec fixes, `feed_health.recorder_close_worker` and `recorder_io_thread`, are ON only in v1_21 (TEST). In the Singapore VM test (outer ba0d466) the loop block at a close fell from a 426 ms median (max 847) to 20 ms (max 221). That verdict was INCONCLUSIVE.
  - **v1_20 (the CANDIDATE) has both OFF.** So a v1_20 paper or live session that records in-process would carry the same block.
- **The 3 Dec hedge outcomes, split by time since the last rotation** (owner: "Yes, re-measure").
  - **How:** `hedge_by_rotation.py` reads each hedge order (not post-only), its decision time (the intent's `created_ts`, on the replay's receive-time clock) and its fill. Read only; the desk arms were read on Tokyo, with no file written there.
  - **Results:** `hedge_by_rotation_v120.txt`, `hedge_by_rotation_desk.txt` and `hedge_by_rotation_fine.txt` (0.1 s bins).

| Run (3 Dec, rec3v) | Hedges decided 0–1 s after a rotation (time share) | Not full there | Hedges ≥ 2 s after | Not full there |
|---|---|---|---|---|
| v1_20, 1 SOL (the scan-cache proof run) | 4 of 17 (8.1%) | **2 of 4** | 13 | 2 of 13 |
| v1_22 dyn_cap (desk size) | 24 of 150 (5.0%) | **7 (29%)** | 126 | 1 (0.8%) |
| v1_22 split_cap | 20 of 160 (7.1%) | **7 (35%)** | 140 | 0 |
| v1_22 dyn_asrun | 14 of 76 (7.6%) | **1 (7%)** | 62 | 1 (1.6%) |
| v1_22 split_asrun | 15 of 75 (7.6%) | **2 (13%)** | 60 | 1 (1.7%) |
| **Four desk arms** | **73 of 461 (16%) in about 7% of the time** | **17 (23%)** | **388** | **3 (0.8%)** |

  - **Every near-rotation hedge is decided 0.7–1.0 s after the rotation**, the moment the block ends and the recorder's backlog (frames up to about 0.75 s old) is processed. None falls inside the block, when nothing is received, and none falls 1.0–2.1 s after.
    - These hedges are triggered by the stale burst: a burst of late trades fills our maker quote at once, and the hedge then meets the exchange-time book of that moment.
  - **Reading:**
    - **17 of the 20 desk-arm hedge misses (85%) on 3 Dec are this recorder artifact.**
    - Away from the blocks, the desk hedges missed 3 of 388 (0.8%) and the 1 SOL v1_20 hedges 2 of 13.
    - The breaker trips on 3 Dec are counts of these misses, so they inherit the same artifact.
    - The 3 Dec pair P&L includes the cost of those misses (unwinds) and the 16% of hedges taken on the stale burst. A clean P&L figure needs a replay that does not decide on the blocked windows, or a recording without them. **NOT RUN.**
  - EXPLORATORY: v1_22 (TEST) desk arms with ASSUMED desk limits; v1_20 at 1 SOL; simulation only.
- **Not done (owner decisions):**
  - Turn on the two recorder switches in v1_20, which changes the candidate profile.
  - A report-only recording-quality line for receive blocks, which would be new code.

**v1_20 gets the recorder fixes (owner 6 Dec: "Yes, turn them on").**

**Reuse note (written BEFORE the change):**
- **Searched:** grep for `recorder_close_worker`, `recorder_io_thread` and `perp_perp_maker_taker_v1_20` in core, `new_backtest`, `tests` and `profiles`.
- **EXISTS:**
  - the two switches `feed_health.recorder_close_worker` (core 0617b77) and `recorder_io_thread` (core 0af3916);
  - `config.feed_health_from_profile`, which puts them in the block only when a profile sets them;
  - `paper_live.LivePaperSession`, which turns the recorder's settings on from the block;
  - v1_21, which sets both today;
  - the test `test_feed_health::test_v1_21_is_v1_20_plus_the_two_recorder_switches...`, which pins v1_21 = v1_20 + four switches.
- **CHANGE:**
  - `profiles/perp_perp_maker_taker_v1_20.yaml`: the two lines in `feed_health`, plus a header line and the description.
  - The pin test now says v1_21 = v1_20 + two switches (`oms.unwind_maker_venue_first`, `operations.paper_events_from_recording`), that v1_20 sets both recorder switches, and that v1_18 and v1_19 still do not.
  - A comment line in v1_21's header. Its keys are unchanged.
- **NEW:** none.
- **Live only:** a replay has no recorder, so replays of v1_20 are unchanged.
- **Behaviour a v1_20 live or paper session gains** (from the I/O thread's design and the Singapore VM test, outer ba0d466):
  - file I/O moves off the feed loop;
  - writer lag over 500 ms holds NEW quotes, never hedges, unwinds or cancels (47 evaluations held in 30 min on Singapore).
- **v1_20 still does not set `operations.paper_events_from_recording`** (paper's event retention fix, which is in v1_21). It is a separate switch and was not asked for.
- **Tests:** the pin test before the change fails on v1_20 as it should (`part9_followup/v120_switches_revert_check.log`); after it, the related files give 877 passed and 1 timing failure (`test_live_feed_a9`, under parallel load), which passes alone (6 passed; `v120_switches_related_tests.log`, `v120_switches_rerun_alone.log`).
- **Gates** (frozen tree outer 7219626 / core b2a7990 + this diff, `part9_followup/v120_switches_gates/`): v1_18 3h identity 26/26, G0 PASS 31/31, and a 5-minute v1_20 replay smoke that exits 0, RECONCILED, 0 gate failures. G1/G3 were not run. No live or paper session was started, so the live effect is unmeasured here; it rests on the Singapore test of v1_21.
- **Added in this order:** none.

## 5. The USD 500k parent: reruns with the D4 IOC against before

From the existing rows (`SOR_DESK_RESULTS.md`, "Part 9 rows: the USD 500k parent rerun with D4 IOC"). Tokyo VM, v1_22 dynamic_role, as-run fees, a 90-minute cut of 3 Dec, ASSUMED caps and capital.

> **Owner 6 Dec:** the cut (i) column is **no valid result** (owner: "fix only, no rerun"); it is kept as a run record only. Cut (ii) is the only figure: venue cap lifted to 8,000 SOL (ASSUMED), pre-D12 code, all taker, no price impact. See "Reading as of 6 Dec" at the top of `SOR_DESK_RESULTS.md`.

| | Cut (i): cap 1,500 SOL (no valid result) | Cut (ii): cap 8,000 SOL |
|---|---|---|
| Passive, before D4 (folder c) | 106.5 of 1,500 SOL **(7.1%)**; net −2.7 bps | 127.1 of 6,879.6 SOL **(1.8%)**; net −3.6 bps |
| With the D4 IOC (folder d) | 1,374.3 of 1,500 **(91.6%)**, USD 99,917 | 6,716.2 of 6,879.6 **(97.6%)**, USD 488,275 |
| How it filled with D4 | all by 9 taker IOCs at the cap; 0 maker fills; 20 IOCs found nothing | 9 + 1 partial IOCs; 0 maker fills; 21 found nothing |
| Pair cost with D4 (hand-computed) | net **−5.88 bps** (taker fees 4.90 bps + crossing 0.98 bps) | net **−6.32 bps** (4.90 + 1.42) |
| Hedges, ledger, breaker | every IOC fill hedged in 1.4–7.7 ms; RECONCILED; breaker not tripped | the same |

- **Caveat:** level 3 price impact is OFF in v1_22, so about USD 488k of taker buying moves no later price. The fill share and prices are optimistic; do not read 97.6% as a live completion rate.
- **Item 2 above also covers cut (ii):** the strategy did not quote there in either folder, because of the margin warning.

## 6. Symbol cap (owner decision)

**The order says:** one cap summed across venues (the desk's rule), not a cap per leg's venue. "Rebuild D12 to that unless the owner says otherwise."

**Today (core 05bcfb2):** D12 applies each leg's venue cap, `venue_cap`, on top of the net symbol cap for an unhedged parent (the deviation stated in the fix section).

**Update 6 Dec:** the "NOT BUILT yet" below is out of date. The calibration session built the D12 answer (core 71cd0c1 / outer 4c75f2a; then the slice clip and the owner's B, core 5391aa6). D12 stays with that session; nothing is built here.

**Owner: "Yes, rebuild D12".** The reuse note already in `SOR_DESK_RESULTS.md` ("Owner's D12 answer 5 Dec") follows the desk's verbatim definition: one USD cap per underlying in the profile; long and short sides summed across all venues; hedge, exit and residual parents never blocked. **NOT BUILT yet.** The SOR order's code belongs to the c-calibration session, so it was asked who builds it, to keep one writer in `ems/layer.py`.

## 7. Labelled simulated reset (owner decision)

The existing path, `CircuitBreakerConfig.simulated_operator_reset_s` and `CircuitBreaker.maybe_simulated_operator_reset`, needs one constructor line in `session_replay.profile_safety_values`; that reuse note is already written. **Owner: No.** The day after the trip stays NOT RUN.

## 8. The one run: NOT RUN

The owner answered item 7 No. Item 1 is explained anyway:
- the residual is a valuation term of the open hedged inventory;
- the run itself would show it again unless the check changes.

## Added in this order
- **Files:** `part9_followup/` with six read-only readers (`plan_resid.py`, `marks.py`, `fail_iocs.py`, `fail_obs.py`, `rec_books.py`, `rec_lag.py`) and their text outputs (aggregates only, no order ids).
- **Source files, classes and functions:** none.

## Update (coordinator, 5 Dec, later)
- **D12:** the c-calibration session is building it, with the owner's full definition from the coordinator chat. This session does NOT build it (one code writer).
- **Simulated reset:** the four 3 Dec desk arms with a labelled simulated operator reset (300 s after flat) are already running on Tokyo in `~/cmft_sor_20261205e`: c-calibration's runs, on the owner's order in the coordinator chat. They differ from the "No" given to item 7 in this chat, which was about one more dyn_cap run from this session. No run was started here.

## Funding rerun of the two capital-plan arms (user 6 Dec: "Yes, rerun on Tokyo")

**Why.** The folder c arms dyn_cap and split_cap say funding INCOMPLETE in their economics files: they ran with an OKX funding file that ended at 2 Dec 16:00, so the 3 Dec 00:00 / 08:00 / 16:00 OKX settlements were missing. On 5 Dec they were corrected by hand (`okx_funding_3dec/funding_correction.json`: dyn_cap +0.383 USDT, split_cap −2.947 USDT). This rerun lets the run itself book them.

**Reuse note (written BEFORE the run):**
- **EXISTS:**
  - `run_sor.sh` and the frozen code of folder c (core 05bcfb2 / outer 01de532, `sor_code.tgz`);
  - the `--funding-rates` option (core `funding.py`, `FundingRateBook`);
  - the OKX 3 Dec settled file `okx_funding_3dec/okx_SOL-USDT-SWAP_funding_3dec.jsonl` (outer 3c417d7, sha256 d67ed98b…).
- **CHANGE:** none in code. `funding_rerun/run_sor_funding.sh` is `run_sor.sh` with:
  - a new folder;
  - one more `--funding-rates` (the 3 Dec OKX file, after the old one; their one shared row, 2 Dec 16:00, is equal);
  - "FUNDING RERUN" added to the label.
- **NEW:** none.

**Run.**
- Tokyo `~/cmft_sor_funding_20261206T062102`, a new folder.
- Its inputs pass folder c's `manifest.sha256`; the extracted code has an empty diff against folder c's code.
- Launched 6 Dec 06:21 UTC, both arms in parallel, 1440 minutes each. On 5 Dec each took about 8.7 h.
- ~/cmft, the recorders and folder c are not touched.

**What to check when done:**
1. The funding report says COMPLETE, with no OKX FUNDING_RATE_MISSING.
2. The OKX funding equals the hand figures.
3. Fills and orders are identical to folder c. The strategy's funding-window rule reads the recording's derivative stream, not the rate files, so only the accounting should change.
4. The equity change is +18.04 (dyn_cap) and +15.71 (split_cap).

**Result: DONE, all four checks PASS** (read 7 Dec). split_cap finished 6 Dec 15:18 UTC and dyn_cap at 20:35 UTC (about 9 h and 14 h; dyn_cap ran slower, alongside the fill-parity paper hour on the same host). Both exited with rc=0. The check was a read-only comparison on Tokyo against `~/cmft_sor_20261205c/out_<arm>`. Aggregates only.

| Check | dyn_cap | split_cap |
|---|---|---|
| 1. Funding report | INCOMPLETE (3 OKX FUNDING_RATE_MISSING) → **COMPLETE**, no flags | INCOMPLETE (2 blocking OKX FUNDING_RATE_MISSING) → **COMPLETE**, no flags |
| 2. OKX funding booked by the run (hand figure) | **+0.382608** (+0.382608) | **−2.947494** (−2.947494) |
| OKX funding events in the ledger | 0 → 3 | 0 → 2 (flat at the 00:00 settlement) |
| 3. Orders / signals / intent fills | 749 / 362 / 283 rows, byte-identical | 542 / 262 / 305 rows, byte-identical |
| 3. Fills, decision events, routing events | same rows; the only field that differs is `ledger_event_id` (279 / 378 / 4,931 rows) | same rows; only `ledger_event_id` differs (52 / 109 / 1,329 rows) |
| Funding total, USDT | −2.329 → **−1.947** | +0.275 → **−2.673** |
| Trading / fees, USDT | +47.110 / −27.120, unchanged | +38.856 / −20.472, unchanged |
| 4. Equity change, USDT | +17.661 → **+18.044** | +18.659 → **+15.711** |
| Economics gate | FAIL → FAIL. The funding failure is gone. `plan_net_pnl_matches_equity_pnl` still fails (difference 2.911, unchanged): the open-basis valuation case (item 4 valuation check). Folder c's code does not set `operations.economics_open_basis`. | FAIL → **PASS** |

- Why `ledger_event_id` moves: the new OKX funding events take ledger sequence numbers, so every later row's id shifts. The fills' prices, sizes, times and venues are unchanged; the 5 Dec note "only the accounting should change" holds.
- Pair figures do not change in either arm: gross mean 2.44 / 2.36 bps, net mean 0.68 / 0.61 bps. Neither do the end positions or the end residual (0.0074 SOL).
- The hand correction of 5 Dec (`okx_funding_3dec/funding_correction.json`) is now confirmed by the run itself, to the last printed digit.

**Caveat that stays.** These 3 Dec arms still carry the recorder-stall artifact (item 4: 17 of 20 desk hedge misses decided at a rotation block end). The rerun fixes the funding label, not that. EXPLORATORY, v1_22, size 735 SOL, ASSUMED limits and capital.

**Added in this order (funding rerun result):** none. No code change; the comparison was read-only on Tokyo.
