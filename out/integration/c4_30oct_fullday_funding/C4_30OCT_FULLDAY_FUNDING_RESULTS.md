# C4 ON against OFF, 30 Oct 2026 full day, WITH the venues' settled funding (Tokyo VM, 29 Nov)

**EXPLORATORY.** This is the same pair of runs as `../c4_30oct_fullday/` (28 Nov), with one change: the session books funding from the venues' settled rates.
- **Approval:** the owner typed "Yes, build and rerun" in the coordinator chat, and "Yes, sync and rerun" in this chat.
- **Profiles:**
  - OFF: `perp_perp_maker_taker_v1_18` as written.
  - ON: v1_18 plus `arb.stale_quote_rule=entry_checks`, case `c4_stale_quote_rule_on_30oct`.
- **Size:** 1 SOL; hedge minimum 5 USDT.
- **Fees:** v1_18's assumed tiers, Bybit VIP5 maker 1.0 bps and Binance VIP9 taker 1.7 bps. The account rates were not read.
- **Latency:** `singapore`.
- **Data:** the same recording `93e115d7...`, from 00:00:06 UTC on 30 Oct to 00:00:01 UTC on 31 Oct.
- **Fills:** simulated. No orders went to any venue.
- **Funding input:** `funding_history/funding_{BINANCE,BYBIT}_SOLUSDT_20261030.jsonl`, the coordinator's fetch from Bybit `/v5/market/funding/history` and Binance `/fapi/v1/fundingRate`.
  - The files' sha256 are 53506ee3... and 0cb9831c..., the same on the VM. The run record hashes both files.
  - They are passed with the new run option `--funding-rates FILE` (repeatable).
- **Code on the VM:** outer 2f62ca0 / core 20746bf, the same as the 28 Nov run, plus ONLY the funding-option patch (`funding_option_vm.patch`).
  - **Checked before:** the 7 touched files matched those commits (`vm_before.sha256`).
  - **Checked after:** the hashes matched `vm_after.sha256`.
  - **How it got there:** the VM has no `patch` tool, so the 7 files were copied from a local tree built from the same commits plus the patch, then hash-checked.
  - **VM backup:** `crypto_MFT_arb_platform/_backups/c4_funding_option_20261129_095833/`.
- **Run:**
  - Wrapper `vm_c4_30oct_fullday_funding.sh`. Both runs ran side by side from 09:59:17 to 12:12:01 UTC, and both exited 0. Run time was 7,848 s for OFF and 7,712 s for ON.
  - Memory guard: never fired; at least 30,604 MB free throughout. Each run stayed at or below 206 MB.

## Result: both economics gates now PASS; funding adds about +0.045 USDT to each run; no trading decision changed
| | OFF | ON |
|---|---|---|
| signals / maker orders / fills | 44 / 46 / 6 | 30 / 33 / 4 |
| quotes withdrawn: edge / stale rule / feed health | 29 / 0 / 8 | 12 / 7 / 5 |
| closing equity (from 2,000 USDT) | 2,000.0782 | 2,000.0429 |
| strategy equity P&L, **funding included** | **+0.0782 USDT** | **+0.0429 USDT** |
| of which trading / fees / funding | +0.1100 / -0.0772 / **+0.0454** | +0.0500 / -0.0516 / **+0.0445** |
| the same P&L without funding (28 Nov run) | +0.0328 | -0.0016 |
| pair net per maker fill | 1.85 bps (n=3) | 2.01 bps (n=2) |
| end position | +1 Bybit / -1 Binance | +2 Bybit / -2 Binance |
| funding status / data coverage | COMPLETE / COMPLETE | COMPLETE / COMPLETE |
| ledger reconciliation (economics) | RECONCILED | RECONCILED |
| execution reconciliation, as saved by the VM code | cash and cash_pnl mismatch = the booked funding (see below) | same |
| execution reconciliation, recomputed with funding | all pass | all pass |
| **economics gate** | **PASS** (was FAIL on funding data) | **PASS** (was FAIL on funding data) |

- **What funding changes:**
  - OFF still beats ON, by 0.0353 USDT against 0.0344 without funding. ON gets 0.0009 less funding. It held one more SOL pair than OFF at the 31 Oct 00:00 settlement, where the pair's net paid.
    - Bybit long received +0.006874 per SOL; Binance short paid -0.007766 per SOL; so the pair's net was -0.000892 per SOL.
  - ON is now positive (+0.0429), but only because of funding. The 17:02 split from the 28 Nov report is unchanged: OFF's +0.014 closing fill, plus the +0.02 mark effect of ON's extra open SOL.
- **These are small figures:** 1 SOL clips, one day, simulated fills, assumed fee tiers. They are not evidence about C4's edge.

## Funding per settlement and per venue, as booked by the session
Positive means received. The amount is minus the position × the record's mark × the rate. Every mark came from the funding record (`mark_sources`: funding record mark price 6). The position counts fills strictly before the settlement.

| settlement (UTC) | venue | rate | settlement mark | position OFF / ON (SOL) | OFF | ON |
|---|---|---|---|---|---|---|
| 30 Oct 08:00 | Bybit | -0.00010587 | 97.28 | +2 / +2 | +0.020598 | +0.020598 |
| 30 Oct 08:00 | Binance (venue time +1 ms) | +0.00004334 | 97.29238922 | -2 / -2 | +0.008433 | +0.008433 |
| 30 Oct 16:00 | Bybit | +0.00000898 | 94.836 | +2 / +2 | -0.001703 | -0.001703 |
| 30 Oct 16:00 | Binance | +0.00010000 | 94.82431563 | -2 / -2 | +0.018965 | +0.018965 |
| 31 Oct 00:00 | Bybit | -0.0000714 | 96.28 | +1 / +2 | +0.006874 | +0.013749 |
| 31 Oct 00:00 | Binance (venue time +2 ms) | -0.00008065 | 96.29576830 | -1 / -2 | -0.007766 | -0.015533 |
| **total** | Bybit / Binance | | | | **+0.025769 / +0.019632** | **+0.032644 / +0.011866** |
| **total, both venues** | | | | | **+0.045401** | **+0.044509** |

- **Against the offline figures** (OFF +0.0454, ON +0.0445): equal to the last digit, per settlement and per venue. There is nothing to explain.
- **Schedule snapping:** the two Binance stamps (+1 ms and +2 ms) snapped to 08:00:00 and 00:00:00 within the 1 s tolerance (`records_snapped_to_schedule` 2). The venue stamp is kept on the event.
  - No record was rejected or off schedule; 6 settlements were processed and 6 booked.
  - 30 Oct 00:00 is before the data starts (00:00:06), so it is not a settlement of this run.
- **The 31 Oct 00:00 settlement** is booked at the end of the data. The last event is at 00:00:01, and the final settle runs up to the last event with no 5 s lag.

## Did any trading decision change? No
Each run was compared file by file with its 28 Nov counterpart (`compare_with_without_funding.py`, output `compare_with_without_funding.json`):
- **Identical byte for byte:** `session_orders.jsonl`, `session_signals.jsonl`, `session_route_decisions.jsonl`, `session_intent_journal.jsonl`, `session_intent_fills.jsonl`, `maker_observations.jsonl`, `session_pair_economics.*`, `session_s0_audit.json`, `session_lifecycle_report.json`, `latency_report.json` and the other outputs not listed below.
- **Identical once `ledger_event_id` is removed:** `session_fills.jsonl` (OFF lines 5 and 6) and `session_decision_events.jsonl`. The six FUNDING ledger events now sit in the ledger sequence, so the ids of every later ledger event change. Nothing else in those rows changed: the same fills, times, prices and quantities, and the same withdrawals and reasons.
- **`session_safety_events.jsonl`:**
  - Besides the ids, only `liquidation_buffer` on `MARGIN_STATE_TRANSITION` rows differs: 38 rows in OFF and 12 in ON. For example, 997.7621 against 997.7537, the funding received now being in equity.
  - The transitions themselves are the same: the same rows, times and states.
- **`session_limits_and_stops.json`:** the only difference is the new `FUNDING: 6` count.
  - Neither run, with or without funding, has a `LIMIT_STATE` event, so no limit went ACTIVE.
  - **The daily loss stop:** v1_18 sets -5.0 USDT per SOL of clip, on "realised + marked P&L since 00:00 UTC" (profile line 269). With funding in equity, that reading can only be higher, by at most the funding booked so far (+0.045). It was far from -5 in both versions and never fired.
- **Also different, as expected:** `economic_events.jsonl` (the 6 FUNDING rows), `economic_reconciliation.json`, `funding_report.json`, `economics_gate.json` and `session_run_record.json` (the two funding files are hashed among the inputs).
- **`session_manifest.json`,** checked key by key against 28 Nov (OFF). Only these differ, and none is a decision:
  - `cash_by_venue` and `equity_at_book_mids`: the funding;
  - `exec_reconciliation`: below;
  - `ledger_event_counts.FUNDING`;
  - the `funding_rates` config note;
  - `run.funding_rate_files`, the new funding label and `wall_s`;
  - `release_identity.code.sha256_sources`: the VM code now includes the patch. The profile and the effective-settings identity are unchanged.

## Execution reconciliation (the coordinator's point, 29 Nov)
- **What the VM saved:** the VM code still calls `reconcile(..., funding_by_venue={})`, so the saved `exec_reconciliation` in `session_manifest.json` shows `ok: false`:
  - `cash` on both venues;
  - `cash_pnl` (journal +0.0528 against engine +0.0982 in OFF).
- **Each venue's gap is exactly the funding booked there,** a funding gap, not a trading one:

| venue | OFF: ledger minus journal / booked funding | ON: ledger minus journal / booked funding |
|---|---|---|
| Binance | 0.019632 / 0.019632 | 0.011866 / 0.011866 |
| Bybit | 0.025769 / 0.025769 | 0.032644 / 0.032644 |

- **Recomputed with the booked funding:** done from the saved doc (each venue's journal and ledger cash) with `reconcile()`'s own tolerances, 1e-9 × the notional. Every cash check and the cash_pnl check pass, and no other problem was saved.
- **The local fix** (`reconcile_session` passes the ledger's funding per venue) would have written exactly this recomputed result. That fix is local and uncommitted. It is not on the VM.
- **`RECONCILIATION_DISAGREEMENT` events:** 0 in both runs.
  - v1_18's `reconciliation_mismatch` is an incident-capture rule that reads that ledger event, which only the OMS writes when checking against venue snapshots.
  - The execution reconciliation runs once at the end, in count mode, and nothing reads it during the run. It cannot fire a stop.

## Files
- **This folder:**
  - `off/`, `on/` (28 files each), `off.stdout`, `on.stdout`, `mem_guard.log`, `vm_c4_30oct_fullday_funding.log`, `all.done`, copied back from the VM;
  - `funding_option_vm.patch`, `vm_before.sha256`, `vm_after.sha256`, `vm_apply_funding_option.sh`, `vm_c4_30oct_fullday_funding.sh`;
  - `compare_with_without_funding.py` and `.json`.
- **Gate sets for the local code** (not on the VM), each with its `PURPOSE.txt`:
  - `gates/`: the funding option;
  - `gates_reconcile/`: the reconciliation fix;
  - `gates_duplicates/`: one funding key, SessionReplay duplicates, guard test.
  - For each: G1 equals the baseline, the v1_18 3-hour identity is 26/26 equal, and G0 passes.
  - The `snap/` folders are NOT to commit.
- **Nothing is committed, pushed or synced** beyond the VM steps above.

## The VM tree now matches neither a commit nor the local code (owner decision)
- The VM has 2f62ca0 / 20746bf plus the 29 Nov funding patch, which uses the key `funding.rates_paths`. The local code has since folded it into one key, `funding.rates_path` (a path or a list), and also has the reconciliation fix, the SessionReplay clean-up and the OKX User-Agent.
- **A rerun on the local code would give the same numbers.** The raw config would hold `rates_path` instead of `rates_paths`, and the code hash in the release identity would differ.
- **The choice is the owner's:**
  - leave the VM as it is until the next commit and sync;
  - restore its 7 files from `_backups/c4_funding_option_20261129_095833/`;
  - or sync the local code once it is committed.
- Nothing was done about it.
