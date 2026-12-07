# Owner decisions of 7 Dec 2026 (typed in the code-gaps session)

The owner's words, then what each one unblocks, who does it and what it waits on. Written before any action on them.

> "Yes, u can go for testnet, let's ignore alerts, disk space (we can delete some files there to create space), we can go for mainnet probe after two days, we can calibrate real values for loss stop (1f), we can keep it assumed now. yes, parents should come from strategies, yes pin v1_20 (3b), I have provided testnet keys for Binance and Bybit, demo trading for OKx, use that, Fee tiers are: VIP level 9 Binance Spot Fees: 0.011% maker / 0.023% taker (or 0.00825% / 0.01725% with the 25% BNB discount), SUPREME Bybit (Spot Fees: 0.0300% maker / 0.0450% taker. Perpetual & Expiry Contracts Fees: 0.0000% maker / 0.0300% taker), Okx (VIP 9, Black, Spot Fees: -0.0050% maker (rebate) / 0.0150% taker.), Which model to use for the route-cost terms that have none -> go with your recommendation"

| # | Decision | Build-instruction item | What it means here | Status / waits on |
|---|---|---|---|---|
| 1 | Testnet: yes, with the Binance and Bybit testnet keys and the OKX demo account | Step 10 | Orders on the Bybit testnet, the Binance USD-M futures testnet and OKX demo only. The keys are in the Tokyo VM's key files (mode 600, read only by the drill through `--keys env`); the Mac has the OKX demo file only and its network blocks OKX, so drills run on Tokyo. Step 13b asks for Step 10 to be rerun on the pinned v1_20. | First part (the existing self-trade-prevention drill and three-venue start, v1_20 + `sor.stp`) run in this session. The rest of Step 10 (one small parent per venue, purpose on every order, the IOC-unfilled and post-only-reject cases against the simulator) is the SOR build session's, after the pin. |
| 2 | Alerts: ignore | Step 9a | Alerts stay file-only, reported as never delivered. | Closed by decision (not built). |
| 3 | Disk: files may be deleted on the VM to make space | Step 6 (new recording days) | A deletion list is drawn up first; each folder named is deleted only after the owner's yes on that list. Recordings (`~/data`, `okx_rec*`) and running folders are never on it. | List given to the owner, waiting for a yes on it. |
| 4 | Mainnet probes after two days (about 9 Dec) | Steps 11 and 13 gates | Not now. They also need MAINNET keys, which have not been given. | Waits until about 9 Dec and for mainnet keys. |
| 5 | Absolute loss stop: calibrate real values later, keep ASSUMED now | Step 1f | `oms.session_limits.loss_stop_abs_usdt` stays off in profiles; run values stay ASSUMED. | Closed for now. |
| 6 | Parents come from strategies: yes | Step 13a | CHANGE `open_intent` / `_open_parent` (core `ems/layer.py`) to accept a strategy's parent, with a priority order among parents and shared reservations. | SOR build session (core `ems/` is its area and it is committing there now). |
| 7 | Pin v1_20: yes | Step 13b | Pin = a GATES.md row PINNED with the committed sha256 and a test that fails on any edit (as v1_18). | Waits on two v1_20 changes landing first, so it is pinned once: the uncommitted `maker.fill_lot_floor` edit (another session's; its after-arm re-measure never ran) and the Bybit fee tier (row 8). After the pin, Step 2 and Step 10 are rerun on the pinned version. |
| 8 | Fee tiers | fees in v1_20 | v1_20 trades perpetuals (`product_fee_consistency` requires perp tiers). Bybit Supreme perpetual 0.00 / 3.00 bps is a perp rate and already exists as `bybit_perp_supreme_vip`: v1_20 moves from `bybit_perp_vip5` (1.0 / 3.2) to it. This can change decisions (the edge gate reads fees), so it is one change, re-measured on the full 29 Oct day. The Binance VIP 9 and OKX VIP 9 rates given are SPOT rates; v1_20 does not trade spot, so they are not put on the perp tiers. Binance USD-M stays `binance_perp_vip9` (0.0 / 1.7) and OKX stays `okx_perp_vip9` (-0.5 / 1.5, rebate not credited), both PUBLIC_SCHEDULE_UNVERIFIED. The spot rates are recorded for the spot profiles' later use only (reference profiles stay byte-identical). | Bybit change waits for the v1_20 file to be free (row 7). Owner asked for the Binance USD-M and OKX swap VIP 9 rates. A live session still reads each account's own rates at start-up and refuses a mismatch. |
| 9 | Route-cost terms with no model: go with the recommendation | Step 7 | Recommendation below. | SOR build session (Step 7 is in progress there, in `ems/venue_selector.py`). |

## Recommendation for the route-cost terms with no model (decision 9)

The terms in `ems/venue_selector.COST_TERMS` with no model today: `capital_bps`, `tail_risk_bps`, `residual_risk_bps`; `miss_cost_bps` is a scenario (`p_fail x loss_fail_bps`) and `latency_drift_bps` is ASSUMED.

Rules for all of them: fit from recorded books and prints only, never from the simulator's own fills; fit on 29 and 30 Oct, hold out 3 and 4 Dec; each term stays ASSUMED (date, owner) until fitted; no term counts a cost another term already holds.

- `latency_drift_bps`: the mean signed move of the hedge venue's mid over the fill-to-hedge interval (the A1 causal intervals), adverse to the hedge side, from the recorded books, per venue and interval band.
- `tail_risk_bps`: the EXCESS of the 95% conditional tail (CVaR 95) of that same adverse move over its mean (the mean is already `latency_drift_bps`), times the share of the quantity expected to be unhedged over the interval. Same data, same bands.
- `residual_risk_bps`: only the residual the route leaves that the ledger does NOT already book (lot remainders below a venue's minimum that stay open until the dust close): expected residual quantity x the per-unit tail move over the expected time to the dust close. Dust the ledger books is not counted again.
- `capital_bps`: initial margin the route ties up (notional / leverage per venue, from `margin.py`) x a cost-of-capital rate x expected holding time, as configuration. Rate ASSUMED (no data for it) and labelled.
- `miss_cost_bps`: unchanged (scenario) until own hedge failures exist: testnet failure rates are not mainnet and are not used for it.

## Result 1: testnet self-trade-prevention drill (Step 10, first part), Tokyo, 7 Dec 07:15 UTC

Code: a new frozen folder on Tokyo, `~/cmft_testnet_stp_20261207T071443`, from the pushed heads outer f6d7955 / core f5c69f7 (git archive, sha256 checked). The committed v1_20 at those heads does NOT have the uncommitted `maker.fill_lot_floor` edit; that switch is not read by a testnet session anyway. Command: `scripts/testnet_amend_drill.py --keys env --steps STP --stp-override --profile perp_perp_maker_taker_v1_20` (v1_20 + `sor.stp={}`, as built and dry-started on 7 Dec, commit 7c2e586). Keys from the VM's key files, read by the drill only. Host: Tokyo, busy (load 7 on 8 CPUs); no timing is reported. Reports, aggregates only (scanned: no order ids): `testnet_stp_tokyo/run1_*.json`, `run2_*.json`.

| Check | Run 1 (07:15) | Run 2 (07:16) |
|---|---|---|
| Dry start on Tokyo (no key, no request) | PASS (0 requests; v1_22 still refused) | |
| Three-venue session start from v1_20 + sor.stp | PASS: BINANCE, BYBIT, OKX; origin `profile:perp_perp_maker_taker_v1_20`; accounts verified | PASS |
| STP field on every transport | true on all three | true on all three |
| Flat before and after, open orders | 0 / 0 on every venue; net 0 | 0 / 0; net 0 |
| Bybit testnet STP case | NOT RUN: spread one tick (our bid cannot be alone at the best price) | NOT RUN: same |
| OKX demo STP case | NOT RUN: spread one tick | NOT RUN: same |
| Binance testnet STP case | Reported SELF_TRADED, but NO self trade: our post-only bid was rejected by the venue (-5022, it would have crossed: the book moved between reading and sending), so nothing rested; the IOC then expired unfilled, the venue echoing `selfTradePreventionMode EXPIRE_TAKER` on the IOC; position change 0 | NOT RUN: spread one tick |

Findings:
1. The STP case was not exercised on any venue: no venue had our bid resting alone when the IOC arrived. STP stays UNVERIFIED on the venues (unchanged from before).
2. Drill label bug (`step_stp` in `scripts/testnet_amend_drill.py`): it calls a case SELF_TRADED whenever our bid is not resting afterwards, even when the bid was never accepted and nothing filled. It should be NOT RUN (maker rejected) unless a fill or position change shows a self trade. Not fixed here (Step 10 belongs to the SOR build session; one session edits code at a time).
3. Binance USD-M testnet echoes the STP mode on the IOC (`EXPIRE_TAKER`), so the field reaches the venue. Whether it acts is not shown.
4. The testnet and demo books are often one tick wide, so a case needing our order alone at the best price must wait for a wider spread (retry over time) rather than run once.

## Result 2: Tokyo disk, the deletion list (decision 3; nothing deleted yet)

Tokyo, 7 Dec 07:00 UTC: 50 GB disk, 9.3 GB free (82% used). Recordings and running folders are not on any list.

| List | Folders | Size | Why |
|---|---|---|---|
| A. Delete (results already in committed reports, not running) | cmft_ems_20261204, cmft_sor_20261205c, cmft_sor_funding_20261206T062102, cmft_fixa_20261206T061451, cmft_brk30_20261206T170353, cmft_clock_20261206T065527, cmft_wf_20261203, cmft_xv_20261206, cmft_sor_fix_20261206T102458, cmft_switch_20261206T071326, cmft_sweep_20261206, cmft_stale_rerun_20261206T170154, cmft_sor_r_20261206T065641, cmft_sor_r_20261206T074429 | about 1.9 GB | each is named in a committed results file |
| B. Delete if the owner agrees | cmft_fillparity_20261206T074547 (the 6 Dec paper hour; results committed 1988135) | 2.1 GB | its `run/` holds that hour's own output; the result tables are committed |
| C. Ask first | cmft_okx_rec_derivs_20261202b (the 2 Dec recording before its restart) | 2.3 GB | recorded market data; named in BOOK_SANITY_RESULTS.md |
| Keep | ~/cmft, ~/data, cmft_okx_rec_20261202c (3 Dec three-venue recording, 9.7 GB, read by the running Step 4), cmft_okx_rec_derivs_20261203 (5.5 GB), cmft_step2_*, cmft_step8_* (running or the build session's), cmft_burst_* (no result yet), cmft_ems_funding_*, cmft_ems_cost_*, cmft_execbench_*, cmft_stall_fit_* (not named in any committed result), this drill's folder | | |

A + B frees about 4 GB (to about 13 GB free); with C about 15.5 GB. One three-venue recording day was about 11 GB on 3 Dec, and the Step 2 wrapper stops a replay below 4 GB free, so even A + B + C leaves room for one recording day only while replays run.

**Deleted, 7 Dec (owner: "Delete A"):** the 14 folders of list A, rechecked first (each present, no process using it). Tokyo free disk 9.1 GB -> 11 GB (79% used). The running replays were not touched (8 still running). Lists B and C kept.

## Result 3: Singapore sync and the three-venue recording (owner 7 Dec: "we can go to singapore, port the codes from the mac there (which are all required) and we can run three venue recording there")

**Sync, 7 Dec 07:32 UTC.** Singapore `~/cmft_sg/crypto_MFT_arb_platform` now holds the pushed heads outer 0f5bd7d / core f5c69f7. Uncommitted Mac work is not synced: the VM mirrors committed code only.
- Method: a git archive of both heads; the staged copy is checked against 1,253 file hashes (STAGE_OK).
- Backup taken first: `~/cmft_sg/vm_backups/sync_20261207T073220`.
- Then `rsync -a --checksum`, deleting nothing: 486 files changed or new. The target hashes check out (TARGET_OK), the imports pass, and `cryptomft.service` was never touched and is still active.
- Recorded in `VM_SYNC_HEADS.txt`.

**Recording.** `~/cmft_sg_rec_20261207/rec3v_sg7`, started 7 Dec 07:35 UTC, runs 24 h (to about 07:35 UTC 8 Dec). It writes `PURPOSE.txt`, `run.out` and `run.err`.
- Data: public market data only, with no keys and no orders. Binance, Bybit and OKX SOL perpetuals: books, trades and mark/index/funding (OKX derivatives on).
- Recorder: 64 MB parts, with the close worker and the I/O thread on. The wrapper is committed at outer 0f5bd7d; its Singapore copy differs only in the code path.
- Loop: `gz_and_guard.sh` compresses each closed part every 5 min and stops the recorder (SIGTERM) below 4 GB free.
- Smoke run first (90 s, rc 0, 4,876 events): all three venues sent book deltas, trades and derivative tickers. `run.err` was empty one minute after the start.
- Stop it by its own pids only (`rec.pid`, `gz.pid`).
- **Fix, 07:53 UTC.** The first compression loop looked for parts in `rec3v_sg7/part-*`, but the recorder writes them one level down, in `rec3v_sg7/rec3v_sg7/part-*`. For the first 18 minutes nothing was compressed (454 MB raw, about 1.5 GB an hour). I stopped that loop (my own pid; the recorder was not touched) and restarted it on the right folder. Its first pass compressed the 6 closed parts, bringing the recording to 127 MB, and free disk went from 9.7 to 10 GB. The 4 GB guard was never at risk.

**Disk.** 11 GB free at the start. The 4 Dec Singapore day took 11 GB, so with the 4 GB guard this recording stops after roughly 15 h unless space is freed. Singapore deletion list:

| List | Folders | Size |
|---|---|---|
| A. Delete (results in committed reports, nothing running) | cmft_v121_vmg_20261204T162324 (VM test g), cmft_sor_fix_sg_20261206T104452, cmft_sor_lotf_sg_20261206T193604, cmft_sor_round_sg_20261206T173614, cmft_sor_lotfx_sg_20261206T204712, and the old sync stages in `~/sync_stage` (all except today's) | about 2.9 GB |
| B. Delete if the owner agrees | out_archive/e3_sweep (a 14 Nov sweep's output, named in SESSIONS_CORE_BACKTEST_INTEGRATION.md) | 6.5 GB |
| Keep | data, solusdt_oct30 (the 30 Oct recording), cmft_sg_rec_20261203 (the 4 Dec three-venue day, held-out data), jan2022_data, order_lifecycle_logger, cmft_sg_funding_20261204, cmft_sg_drill, cmft_sg, the new recording | |

A alone gives about 14 GB free, which is just short of a full day above the guard. A + B gives about 20 GB.

**Deleted, 7 Dec (owner: "Delete A and B").** Everything on lists A and B, each item rechecked first (present, no process using it):
- the five run folders;
- `out_archive/e3_sweep`;
- the 18 sync stages from 1–4 Nov. Today's stage is kept.

Free disk went from 10 GB to 20 GB (69% used). The recorder, its compression loop and `cryptomft.service` were untouched and are still running. The recording grows about 0.45 GB an hour compressed, so a full 24 hours (about 11 GB) fits above the 4 GB guard.

## Not established by this file

Rows 2 and 4-9 of the table were not acted on here. The STP case is unverified on every venue. Only list A was deleted.
