# Tokyo VM results, 22 Nov 2026 (A2, A1, A5, clock gate, A3 T1, hostmeasure)

EXPLORATORY. Host: AWS EC2 ap-northeast-1, [TOKYO_VM_INSTANCE_ID_REDACTED], Amazon Linux 2023, 8 vCPU, 31 GB; chrony on Amazon Time Sync (169.254.169.123). NOT_REPRESENTATIVE until the owner states this is the production host. Profile v1_18 (file f2f2f096, NOT FROZEN), 1 SOL clip (A2), fees Bybit VIP 5 + Binance VIP 9 (ASSUMED tiers). Public mainnet data for A2, A1, A5 and hostmeasure: no keys, no orders. Testnet keys only for A3, with the owner's yes in chat. Aggregates only: no order ids, no raw API responses. Copies of the aggregate files are in this folder; everything else stays on the VM under `~/cmft/out/`.

## Code on the VM
- Copied 22 Nov 16:00 UTC from the Mac working copy: core `aa3779e`, outer `d1b2961`, tracked code, profiles and config only (no data, outputs, keys or backups). A checksum re-run found 0 files out of sync.
- After that, for T1 only: core `fees.py` and `cli.py` with the testnet fee case (uncommitted on the Mac; tests pass, see below; not yet through G1). C4 is NOT on the VM.
- Python 3.12.16 venv from `pyproject.toml`'s runtime dependencies. **Package versions differ from the Mac** (numpy 2.2.6 vs 2.2.3, websockets 16.1.1 vs 15.0, msgspec 0.22.0 vs 0.21.1, pyarrow 26.0.1 vs 26.0.0, pyyaml 6.0.4 vs 6.0.3, pydantic 2.14.4 vs 2.10.6, requests 2.34.2 vs 2.32.3). Same-host comparisons (A2) are unaffected. Do not compare VM numbers with Mac results byte for byte until the versions are pinned (deferred with the clean copy, owner 22 Nov).
- The C++ `sim_engine` is not built and not needed: paper `--queue-sim` and the replay use the Python queue simulator; the C++ engine serves only `--maker-dry-run` and `simulate-maker`.

## Clock gate (v1_18 limits: offset 5 ms, uncertainty 5 ms, max age 900 s, source chrony)
- `ClockGate` on the host's chrony: 12/12 readings `ok`; offset at most 0.004 ms, uncertainty at most 0.51 ms (root delay 0.40 ms, root dispersion 0.29-0.30 ms). The chrony parser read the real output correctly ("slow" → negative offset). File: `clock_gate.json`.
- Inside the A2 paper session: 148,284 gate checks, all `ok`, worst offset 0.045 ms, worst uncertainty 0.69 ms.

## A2: paper against the replay of its own recording, 1 h, 16:15-17:15 UTC: **MECHANICS ONLY, NOT a parity pass**
- Command: `batch_backtest parity perp_perp_maker_taker_v1_18 ../out/integration/a2_parity/vm_1h --minutes 60`, with no override and no relaxed clock gate. Binance mainnet futures reachable from Tokyo (REST 20 ms).
- Input: 151,315 book events and 69,686 trade events. The replay took 134 s.
- Both sides: **0 signals, 0 orders, 0 fills**. `parity_report.json` says `equal: true`, but that is equality of four EMPTY row files.
- **No edge: the market was flat.**
  - At minute closes the Binance bid minus the Bybit bid was -1.42 to +1.42 bps, median 0.00 (one tick either way). Both venues held a one-tick spread all hour; the Bybit mid ranged 70.255-70.715.
  - v1_18 quotes only a Bybit bid hedged by selling Binance. Its costs before the hedge move are fees 2.7 + safety 0.5 + threshold 1.0 + p_fail x loss 0.55 = 4.75 bps, and the bid must also beat the touch by one tick (1.42 bps).
  - `best_edge_seen_bps` is null because the maker-taker path rejects `no_edge` at the quote-ceiling step (`arb_strategy.py:1088-1108`), before any net edge is computed. All 148,084 `no_edge` rejects are at that step.
- **The decision counts differ:**

  | | paper (live) | replay |
  |---|---|---|
  | evaluations | 148,224 | 148,625 (+401, +0.27%) |
  | no_edge | 148,084 | 148,488 |
  | cross_venue_skew | 280 | 274 |
  | FEED_HEALTH_STATE | 56 | 56 |
  | feed-control transitions / venue cancels | 52 / 26 | 35 / 17 (coordinator's count) |

  - Paper's gate closed 17 times for 29.6 s while 633 book events arrived: 10 for `market_data_stale`, 6 for a sequence gap, 1 for the start-up snapshot.
  - Likely cause (consistent, NOT proven event by event): `market_data_stale` is a live wall-clock check that a replay cannot reproduce on recorded event times.
  - `RMS_RECONCILIATION` (1, paper only) is the live periodic job, expected.
  - The parity report should also compare the strategy counters and the closed-gate windows, and say NOT_EVALUABLE when both sides are empty: NOT DONE.
- Recommendation (not run): one labelled CASE of A2, 1 h, with a lowered `arb.min_net_edge_bps` so signals happen in a flat market, together with the parity-report fix.

## A1: real host timings (MEASURED, 1 h of live feed after Bybit's matching engine moved to Tokyo on 12 Nov)
| | Binance (33,171 events) | Bybit (118,138 events) |
|---|---|---|
| exchange time to our receive, p1 / p50 / p90 / p99 / max (ms) | 1.8 / 2.2 / 4.1 / 18.0 / 403 | 2.7 / 4.2 / 5.9 / 16.6 / 509 |
| our receive to processed, p50 / p99 / max (ms) | 1.5 / 14.5 / 601 | 1.0 / 14.1 / 540 |

- The exchange-to-receive figures include each venue's clock offset against our host, which A5 bounds at about 1-3 ms.
- The model still uses the ASSUMED `singapore` preset (feed and ack terms of about 30-40 ms).
- Send to ack, ack to fill and hedge timings are **NOT MEASURED**: no order was sent (paper uses the queue simulator, and T1 sent none).
- The per-chain causal intervals file (`causal_intervals.json`) of the A2 replay is MODEL_DERIVED and empty (no chain).

## A5: event-order ambiguity (owner's PROPOSED rule)
- 20 server-time probe rounds of 5 probes, every 15 s, best probe kept.
  - Binance offset +0.21 ms (best) / -0.09 ms (median), uncertainty 1.6 / 1.8 ms.
  - Bybit offset -0.85 / -1.08 ms, uncertainty 2.3 / 2.9 ms.
  - Timestamp resolution RECORDED as 1 ms: every exchange timestamp in the recording is a whole millisecond.
- Ordering window for a Binance/Bybit pair: **5.95 ms** (best probes), 6.68 ms (median).
- Of 151,308 consecutive cross-venue event pairs in the A2 recording:
  - **13,234 AMBIGUOUS (8.7%)**; 15,037 with the median probes;
  - 137,844 ordered as received;
  - **230 ordered opposite to their receive order**, by more than the window.
- Own-host pairs used wall-clock receive stamps, not the monotonic clock (labelled).
- Label NOT_REPRESENTATIVE. File: `a5/a5_report.json`.
- On the Mac the server-time uncertainty was about 85-95 ms.

## A3: T1 clean start and stop (the owner chose T2-T8 NOT RUN): **NOT RUN, no quote rested**
Settings: 0.1 SOL run clip, testnet public feeds (Binance `fstream.binancefuture.com`, Bybit `stream-testnet.bybit.com`), 600 s, keys from the owner's `~/.cmft_testnet.env` (mode 600; never read or printed by me).

Three starts:
1. **Refused at start-up** by the account fee check. The testnet accounts are on retail rates (Bybit 2.0 / 5.5, Binance 2.0 / 4.0 bps) against v1_18's VIP presets. Nothing sent; flat.
2. With the owner's **testnet fee case**: refused at start-up because the Binance testnet SOLUSDT leverage was 20 against 10. Nothing sent; flat. The owner then set it to 10 with a testnet-only script.
3. **Ran 600 s, exit 0.**
   - Every start-up check passed: one-way, cross margin, leverage 10, the fee case, the clock gate 11/11 ok.
   - Flatten started at the planned end.
   - The book gate closed **406 times in 600 s**: 290 for `market_data_stale` (the thin Bybit testnet book) and the rest for sequence gaps on the Binance testnet depth stream. The strategy evaluated **once** (`no_edge`). There were also 23 TIME_INTEGRITY_BLOCK events.
   - Even with clean data, Bybit testnet traded about 8.5 bps ABOVE Binance, the wrong way for v1_18's only direction (a Bybit bid hedged on Binance).
   - Venue queries before and after: 0 orders in the window, 0 executions, position 0 on both venues.

Pass rules: P1 (end state flat) and P2 (no order mismatch: 0 = 0) hold trivially. The drill's core, "rest one quote, cancel on shutdown", did not happen, so T1 is NOT RUN, never PASS.

What T1 did prove: the testnet command builds the CANDIDATE session on real testnet accounts, runs every start-up refusal on the venues' own answers (it refused twice, correctly), keeps keys out of every file, and stops on its run-length bound.

Found while preparing (not built; they block T2 and harm T1's meaning):
- (a) `OMS.reconcile_account_after_restart` has no caller in the live session, so a restarted session would not find a quote a killed one left: T2 cannot pass as built.
- (b) SIGTERM/SIGINT ends the live session WITHOUT cancelling resting quotes (`finalize` drains the simulated OMS only); only the run-length bound flattens.

To make T1 runnable on the testnet (owner to choose; not built):
- (i) a labelled testnet drill case that also accepts `arb.maker_passive_side`, `arb.min_net_edge_bps` and `arb.max_book_age_s` overrides, so the session quotes on the thin testnet books;
- (ii) mainnet public books for the strategy with testnet orders (the item 6 open point: a PostOnly price from mainnet may cross or never fill on the testnet book);
- (iii) the earlier direct-order drill script for the order mechanics only (not a session test).

## hostmeasure (`ollog hostmeasure`, 24 h, PUBLIC mainnet data)
- Started 17:15:46 UTC on the venv Python. A first chain would have crashed, because the module imports aiohttp and websockets inside functions and the system Python has neither; found and relaunched before it started.
- Ends 23 Nov about 17:15 UTC; then `hostmeasure-derive`.
- Disk: 50 GB, 45 GB free (the owner resized it; the coordinator grew the filesystem).

## Testnet fee case (Mac working copy, uncommitted; backups in `crypto_MFT_arb_platform/_backups/a3_testnet_fee_case_20261122_230401/`)
- Core `fees.py`: tiers `bybit_perp_testnet` (2.0 / 5.5) and `binance_perp_testnet` (2.0 / 4.0), the testnet accounts' own rates; no profile names them (tested).
- Core `cli.py`: `testnet_override_problems`. `venue_testnet` accepts only `fee_presets.<venue>=<that venue's testnet tier>` with `--strategy-case`; every other override is refused as before.
- Tests `TestnetFeeCase` (3). The fee, testnet and profile test files: 177 passed. G1 (23 Nov, with the recorder timer and trade arrival stamps): UNCHANGED 93, 4,133 passed (`out/integration/phase3_build/post_c4/RESULTS.md`).
