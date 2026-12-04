# Evidence sprint item 3: walk-forward with hedge-fault presets

**This is ONE fold: TRAIN = 2 Dec piece 19:32-24:00 UTC (4.46 h, TOO_SHORT), TEST = 3 Dec 00:00-17:57 UTC (ACCEPTED). EXPLORATORY.**

**Current pair (same code, same profile pin): clean net +0.0284 USDT, FULL stressed net −0.0368 USDT, so stressed minus clean is −0.065 USDT on one day, with no standard error.** Both ran on outer da6b611 / core 62fcd48, after the OMS fix for the first FULL crash. The earlier clean and PARTIAL rows (net 0.4087) used the v1_19 pin from before the sprint 2b re-pin and can't be compared with FULL.

- No accepted TRAIN day exists. In the build session's table (`client_proof/data_checks/RECORDING_QUALITY_TABLE.md`), 3 Dec is the only accepted day, and the 6-hour rule is ASSUMED.
- The three-venue recording `rec3v` was replayed as **two venues**: Bybit maker and Binance hedge (`--recording-venues BYBIT,BINANCE`).

Run details:
- Design session, 4 Dec 2026, on the Tokyo VM (owner yes for sprint 3; the FULL rerun: owner 4 Dec, "Yes, fix and rerun").
- Profile `perp_perp_maker_taker_v1_19`, size 1 SOL, `--hedge-min-notional 5`, `--dataset none`.
- Fees from the profile: Bybit `bybit_perp_vip5`, Binance `binance_perp_vip9`.
- `session-wf --train 1 --window expanding`. The S1 adverse table was refitted from TRAIN market-data labels: 19,810 label events, table sha256 `d54d68fb…1e73`, the same in every run (all five).
- **Funding is NOT in the P&L.** No settled-rate files cover December (`funding_report.json`: INCOMPLETE, FUNDING_RATE_MISSING). Positions were open across the 08:00 and 16:00 UTC settlements. Downloading the files needs the owner's yes.
- **Net = `equity_at_book_mids`** (the ledger's equity, equal to `pair_ledger.reconciliation.equity_pnl_usdt`). See the finding on `walk_forward.json` `net_usdt` below.

## Results (TEST day 2026-12-03, two venues)

**"Realistic" = clean by definition** (coordinator rule): the session path refuses a separate `realistic` preset.

### Current: fixed core, v1_19 after the sprint 2b re-pin (compare these two)

| Preset | Code (outer / core) | Fills | Pairs (fully hedged) | Gross USDT | Fees USDT | Net USDT (equity) | End position | Status |
|---|---|---|---|---|---|---|---|---|
| clean (= realistic) | da6b611 / 62fcd48 | 30 | 14 | 0.2700 | 0.2116 | **+0.0284** | Bybit +0.1 / Binance −0.1 (net flat); 1 residual limit breach, 1 unwind | DONE, rc 0 |
| FULL stressed (`--hedge-faults stressed`, `fast_move_bps` = 9.16) | da6b611 / 62fcd48 | 40 | 20 | 0.1748 | 0.2116 | **−0.0368** | flat on both venues, 0 breaches | DONE, rc 0 |

- Stressed minus clean: **−0.065 USDT** in net, and −0.82 bps in pair net mean (0.70 vs 1.53 bps). One day and one block, so there is no CI or SE.
- clean: gross minus fees is 0.0584. Equity is 0.0284 because the open 0.1 pair is closed out at the end mid (−0.0389, `closeout_vs_end_mid_usdt`) and the unwind is included. The pair-row total in `walk_forward.json` (0.0753) counts fully hedged rows only.
- FULL: the pair-row total equals equity (−0.0368).
- **FULL made more fills than clean** (40 vs 30, 86 Bybit quotes vs 59). A HYPOTHESIS, not checked: `latency_scale` also covers the cancel stage, so a quote being withdrawn rests ~5x longer and can be filled. This is a path difference, not new opportunity.

**Per-pair figures, from `session_pair_economics.json`:**

| | clean (62fcd48) | FULL (62fcd48) |
|---|---|---|
| Pairs | 14 | 20 |
| Gross bps mean (median, p5, p95) | 4.23 (4.63, 0.98, 6.11) | 3.40 (4.50, −0.08, 6.11) |
| Net bps mean (median, p5, p95) | 1.53 (1.93, −1.72, 3.42) | 0.70 (1.80, −2.78, 3.42) |
| Unhedged interval median (p95) | **3.4 ms** (7.5 ms) | **20.7 ms** (298 ms) |

### FULL stressed: which faults fired

Fault values come from the `stressed` preset (`hedge_fault_injection` in the manifest). Counts come from `injected_by_venue` and the output files.

| Fault | Setting | What happened on the TEST day | Status |
|---|---|---|---|
| `latency_scale` (hedge entry and cancel) | x5 | Unhedged interval median 3.4 → 20.7 ms, p95 7.5 → 298 ms (clean vs FULL, same code) | **EXERCISED** |
| Bybit passive reject (`reject_prob_by_venue`) | 0.0303 (rule-of-three bound, n=99) | 2 of 86 quotes rejected | EXERCISED |
| Binance hedge reject (`reject_prob`) | 0.0233 (rule-of-three bound, n=129) | 0 of 20 hedges. P(0 in 20) = 0.62 | **NOT EXERCISED** |
| Fast-move hedge reject | p = 0.5 when the 1 s move ≥ 9.16 bps | 1 hedge sent in a fast move (`hedges_sent_in_fast_move` 1); the draw did not reject it | REACHED, no reject |
| `ack_unknown` | 0.002 | Counted once (`BYBIT fault:ack_unknown` 1). No order or quote in the outputs carries it, so its effect can't be traced | UNVERIFIED |
| Disconnects (gateway, blackhole) | 2/day per venue, ≥1 guaranteed, median 300 s | 6 windows: Binance 01:22 (233 s), 01:23 (156 s), 03:04 (331 s), 09:17 (207 s); Bybit 07:37 (350 s), 08:23 (259 s). **0 quotes live and 0 fills in every window.** The first quote of the day was at 05:30 UTC | **NOT EXERCISED** |
| Ghost hedges | — | 0 held, 0 delivered on both venues | not reached |
| Not simulated on the session path | feed darkness, `delay_prob`, `partial_prob`, restart | refused by the engine, not ignored | — |

**What this means:** the FULL result measures mostly slower hedges (`latency_scale`) plus 2 maker rejects. The disconnect and hedge-reject paths did not touch a single order on this day, so FULL says nothing about how the strategy handles them.

### Markouts (current pair)

Quantity-weighted, in bps, positive = good for us. Sources: `session_manifest.json` → `markout_summary`, `markout_by_venue_role`, `markout_decomposed.by_venue_role` (net after fee).

| Horizon | clean all (30) | clean Bybit maker (15) | clean Binance taker (15) | clean maker net | clean taker net | FULL all (40) | FULL Bybit maker (20) | FULL Binance taker (20) | FULL maker net | FULL taker net |
|---|---|---|---|---|---|---|---|---|---|---|
| 0.05 s | −1.14 | −1.03 | −1.26 | −1.97 | −2.55 | −1.16 | −1.03 | −1.29 | −2.33 | −2.84 |
| 0.1 s | −1.09 | −1.04 | −1.14 | −1.98 | −2.45 | −0.93 | −1.05 | −0.81 | −2.33 | −2.30 |
| 0.25 s | −0.27 | −0.68 | +0.15 | −1.67 | −1.13 | −0.15 | −0.91 | +0.61 | −2.25 | −1.54 |
| 0.5 s | −0.10 | −1.39 | +1.19 | −2.56 | −0.02 | +0.56 | −0.77 | +1.88 | −3.18 | +0.96 |
| 1 s | +0.52 | −2.00 | +3.04 | −3.04 | +1.78 | +0.87 | +0.14 | +1.59 | −1.85 | +1.80 |
| 5 s | +0.75 | −0.63 | +2.12 | −1.87 | +0.66 | +0.74 | +2.50 | −1.02 | +0.75 | −1.18 |
| 30 s | −1.80 | −4.93 | +1.33 | −2.38 | −1.95 | +0.99 | +1.93 | +0.04 | +9.56 | −9.02 |

n = 15 to 20 fills per side on one day. The 5 s and 30 s columns are not read as a finding.

### Superseded: v1_19 before the sprint 2b re-pin (not comparable to FULL)

| Preset | Code (outer / core) | Faults injected | Fills | Pairs | Gross USDT | Fees USDT | Net USDT | Status |
|---|---|---|---|---|---|---|---|---|
| clean (= realistic) | 93124c1 / 3884247 | none | 42 | 21 | 0.6400 | 0.2313 | 0.4087 | DONE, rc 0. SUPERSEDED |
| PARTIAL stressed: hedge `reject_prob` = 0.0233 | 93124c1 / 3884247 | 0 | 42 | 21 | 0.6400 | 0.2313 | 0.4087 | DONE, rc 0, identical to clean. SUPERSEDED; **not rerun** on the new heads |
| FULL stressed (first run) | 45420ab / e09a612 | unknown | — | — | — | — | — | **FAILED, rc 1** (OMS crash, fixed; section below) |

**Why clean moved from 0.4087 to 0.0284.** v1_19 was re-pinned on 4 Dec (sprint 2b, owner option A, outer 804fe5d). That turned ON `recorded_truth_books`, `session_cancel_time_basis`, `session_equal_time_policy` and `rpi_flag_any_case`, all marked in the profile as "CAN CHANGE FILLS". The profile sha changed from `5bac641f…` to `398d815c…`.
- In the new clean run, 5 quotes were rejected as `postonly_would_take_liquidity`, checked against the truth book at arrival; there were none before.
- Fills caused by trades fell from 13 to 7.
- The core also moved from 3884247 to 62fcd48 (other sessions' commits plus the OMS fix). No run separates the profile change from that core drift.
- The OMS fix did not change a decision here: neither new run withdrew a quote after a part fill (see below).
- `client_proof/sprint2b/` has the owner's before/after for those switches.

The superseded clean markouts (42 fills; PARTIAL byte-identical) are in the backup `crypto_MFT_arb_platform/_backups/sprint3_full_fx_results_20261204T111144Z/`. In short: Bybit maker −2.17 bps at 0.05 s and +2.54 at 30 s; Binance taker +2.60 and +3.92.

#### Why PARTIAL stressed equalled clean (checked by hand, superseded run)

On this code, `reject_prob` reaches **hedges only** (IOC LIMIT orders, `queue_adapter.py:256`), not the Bybit PostOnly quotes. The draw is a hash, `sha256("11:<order_id>:reject")`, so it can be recomputed. Over 21 hedges, the lowest draw was 0.0367, above p = 0.0233, and P(0 rejects in 21) = 0.61. `injected_by_venue` was empty, and 30 of the 33 output files were byte-equal to clean. The reject path was **not exercised**: the equal result is a chance outcome of 21 draws, not robustness to rejects.

## FULL stressed: the first crash, its cause and the fix

**`fast_move_bps` used: 9.16** in both FULL runs (MEASURED on the TEST day, never borrowed):
- Venue Binance, 3 Dec TEST piece `rec3v_d1203`: 619,733 book events, 53,459 s.
- Rule (that of `scripts/fast_move_threshold.py`): last VALID mid in each whole exchange second, consecutive seconds only, |move| in bps of mid, `sorted[int(p*(n-1))]` over 53,442 pairs.
- p50 1.46, p90 4.38, **p99 9.16**, p99.9 17.99, max 41.38.
- For the record only (not used): the TRAIN piece `rec3v_d1202` p99 is 4.18 over 16,057 pairs.

**First run (outer 45420ab / core e09a612):** started 01:04 UTC 4 Dec, stopped at 03:36 UTC with rc 1 and no session output.
- Error: `ValueError: illegal parent transition PARTIAL -> ACKNOWLEDGED`.
- Path: `session._withdraw_invalid_quotes` → `oms.withdraw_quote` → `urgent_cancel` → `note_cancel_requested` → `_derive_execution_state` → `_transition`.

**Cause (proven by a unit test):** `_lineage_part_filled` in `oms.py` kept a part-filled maker lineage PARTIAL only while its head was ACKNOWLEDGED or AMEND_PENDING.
- The sequence: a maker quote part filled; its hedge was acknowledged but not yet filled; an amend was confirmed, so the head became the replacement with no fill of its own.
- A quote withdrawal then moved that head to CANCEL_PENDING, and the plan re-derived as ACKNOWLEDGED, which the OMS refuses after PARTIAL.
- This is the same class as the 16 Nov (8879905) and 20 Nov fixes.

**Fix:** core **62fcd48**: a CANCEL_PENDING head with lineage fills now counts as part filled. No new switch.
- The failing test came first, in outer **da6b611**: `test_oms_amend.py::test_a_quote_withdrawal_on_an_amended_part_filled_quote_with_an_acknowledged_hedge_keeps_the_plan_partial`. It reproduced the exact error before the fix.
- Gates: targeted tests 1,324 passed, 2 skipped, 4 xfailed (37 files); v1_18 3h identity 26/26; G0 PASS. G1/G3 were not run.
- Gate evidence: `oms_fix_gates/`.
- While the gates ran, another session made docs-only commits (core e4a0b06, outer 77b9be6). `oms.py` and the gated code are byte-identical to the committed heads.

**The rerun did not exercise the fixed branch.** In the FULL rerun, no quote ended part filled, and in neither new run was a quote withdrawn after an earlier part fill in the same intent. So FULL rc 0 shows only that this day's path no longer crashes. It is not a proof of the fix: the unit test is.
- The rerun's path differs from the crashed run because of the sprint 2b re-pin.
- The same check means the fix changed no v1_19 decision on this day.

**Still true:** the replay stops on one illegal transition instead of quarantining the plan, so one such bug loses the whole day.

The crashed run's files are in `runs/wf_stressed_FAILED/`.

## Findings and limits

| Item | Status |
|---|---|
| **FULL stressed crash** (`PARTIAL -> ACKNOWLEDGED` on a quote withdrawal after amend + part fill) | FIXED in core 62fcd48 (test in outer da6b611). Not exercised by the rerun |
| **session-wf markout bug.** `wf_day_result` (`batch_backtest.py:1134`) reads `man.get("manifest", man)`. The session manifest has a nested `manifest` key without markouts, so `walk_forward.json` and `fold.json` carry **empty** `markout_bps` for every fold. The markouts above come from the top-level manifest | FINDING. Not fixed here: a code change for the build session |
| **session-wf net is not the ledger net when a pair stays open or an unwind happens.** `walk_forward.json` `net_usdt` is the pair-row total of fully hedged rows (clean: 0.0753). Ledger equity is 0.0284: the open 0.1 pair at the end mid (−0.0389) and the unwind are left out | FINDING. This file reports equity |
| `latency_scale` on the session path | EXERCISED in the FULL rerun (unhedged interval median x6, p95 x40) |
| Disconnects and Binance hedge rejects in FULL | NOT EXERCISED on this day (0 orders in any window; 0 of 20 hedge draws) |
| A clean on the same core and profile is required for any stressed-minus-clean figure | The 0.4087 clean is superseded (profile re-pin 804fe5d plus core drift) |
| The recording-quality cross-check column (`--recording-quality` on 30 Oct, rec3v, recd4) was **dropped for time** (owner, 4 Dec: "accelerate and finish fast on VM"). Its 3 replays were stopped at 19:42 UTC 3 Dec, with no output. The build session's table stands alone | DROPPED |
| The 30 Oct recording cannot be used by session-wf: its parts have no `live_part_manifest.json` | NOT USABLE |
| Bybit fill realism (queue, PostOnly, latency preset from the profile) is the simulator's. Each fill has a real trade behind it | MODEL |
| The v1_19 lifecycle reads ARCHIVED in the new runs (v1_20 is now the candidate). The replay runs anyway; a session that sends orders would refuse it | NOTE |

## Reproduce

Launch scripts:
- `runs/run_all.sh` (the superseded clean and PARTIAL)
- `runs/wf_stressed_FAILED/run_stressed.sh` (the crashed FULL)
- `runs/fx_62fcd48/run_fx.sh` (the current clean and FULL, run in parallel at nice 10). VM folder `~/cmft_fx_20261204`: a git archive of outer da6b611 / core 62fcd48 (1,248 files, sha256-checked against the local archive; `HEADS.txt`).

To print the summary:
```
python3.12 -I wf_extract.py clean=runs/fx_62fcd48/wf_clean full=runs/fx_62fcd48/wf_stressed
```

`runs/wf_*` and `runs/fx_62fcd48/wf_*` are copies of the VM outputs. The three largest files in each fold are gzipped.
