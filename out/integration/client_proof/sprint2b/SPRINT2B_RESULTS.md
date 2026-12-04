# Sprint item 2b: v1_19 re-pinned with the evidence set (4 Dec 2026)

**Owner:** "Do 2b and 6 at the end ... yes go ahead"; option (A), "go ahead with your recommendations" (4 Dec). All P&L in this folder is EXPLORATORY: v1_19, size 1.0 SOL, recd4 only, fees `bybit_perp_vip5` + `binance_perp_vip9` (PUBLIC_SCHEDULE_UNVERIFIED).

## What changed
- **`profiles/perp_perp_maker_taker_v1_19.yaml`** (sha 398d815c…, was 5bac641f…), the CANDIDATE:
  - `recorded_truth_books`, `session_cancel_time_basis`, `session_equal_time_policy`, `rpi_flag_any_case`: true. The first three CAN change replay fills; the fourth only when a recording has upper-case RPI prints.
  - `markout_resolve: exact`; `markout_mid_max_age_s: 2.0` (ASSUMED). Observation only.
  - `--keepalive-notes` stays a flag of `batch_backtest session` (no profile key). A run that sets it records it in the manifest's config notes.
- **Option (A), outer `session_replay.live_paper_setup`:** a paper session accepts the four replay-only settings (`recorded_truth_books`, `session_cancel_time_basis`, `session_equal_time_policy`, `markout_resolve` exact). Its setup summary lists them under `replay_only_settings_not_applied_in_paper`, as for the Phase 4 outputs on 3 Dec. Until now each was refused, which would have kept the re-pinned candidate out of paper and testnet. `equity_curve` and `equity_curve_exclude_unsafe` stay refused.
- **Switch notes** (`profiles.py`) and the candidate record (`out/integration/GATES.md`, v1_19 row and group 2 sha) are updated.
- **Not changed:** the two TEST profiles (`perp_perp_test_routing_dynamic_role`, `perp_perp_test_routing_split`) were generated from v1_19 before this re-pin and do not carry the set.

## Tests
- `tests/test_single_candidate.py::PaperAcceptsReplayFidelitySwitches` (4), written first: 2 failed before the build (`paper_before_build.log`); all pass after.
- Touched files (13, the profile-wide checks included): **629 passed**, 0 failed (`touched_tests.log`).

## Gates (`gates/`; frozen copy: outer 73e9627 + core b8d5b57 + this batch, `gates/tree_frozen_at.txt`)
| Run (3 h, 29 Oct) | Against `identity_baselines_3dec/v118_off_3h` |
|---|---|
| v1_18 | **26/26 identical** |
| v1_19 with every switch it adds over v1_18 turned off (the 2b six included) | identical except the manifest's profile name and settings hash (as at the breaker gate, 3 Dec) |
| v1_19 as written | the observation outputs (ONLY_B), and one order whose cancel takes effect 6.5 ms later (`session_cancel_time_basis`, exchange basis): its terminal time and the intent journal's ts. Fills and positions unchanged in this window |

G0: **PASS** 31/31, with the new sha in GATES.md. Not run: full G1, G3 (owner rule).

## Before / after on the ACCEPTED day (Tokyo VM, 4 Dec)
**EXPLORATORY:** v1_19, size 1.0 SOL, recd4 only (Binance+Bybit, 3 Dec 05:42-17:57 UTC, ACCEPTED in `client_proof/data_checks/RECORDING_QUALITY_TABLE.md`), whole recording. Fees bybit_perp_vip5 + binance_perp_vip9 (PUBLIC_SCHEDULE_UNVERIFIED); funding NOT included.

Both runs used frozen code outer 73e9627 / core b8d5b57 in `~/cmft_2b_20261204`, at nice 10, in parallel, with `--recording-quality`. They started after the three-venue runs finished, as the owner ordered; both ended rc 0 (07:33 and 07:53 UTC). Files: `vm_recd4/` (logs, start script, and per run: manifest, economics gate, pair economics, recording quality, limits and stops).
- **BEFORE:** v1_19 as committed before the re-pin.
- **AFTER:** the six switches as labelled overrides plus `--keepalive-notes` (case `evidence_set_2b`), which equals the re-pinned v1_19.

| | BEFORE | AFTER |
|---|---|---|
| Signals / orders | 74 / 139 | 76 / 143 |
| Fills (maker + hedge) | 44 (22 + 22) | 44 (22 + 22) |
| Positions at end | BYBIT +2.0 / BINANCE -2.0 (net flat) | BYBIT +1.0 / BINANCE -1.0 (net flat) |
| Pair net, USDT (22 hedged maker fills) | +0.3468 (mean 4.60 bps) | +0.1655 (mean 3.53 bps) |
| Equity at book mids, USDT | +0.3268 | +0.1555 |
| **Breaker trips** (BREAKER_* events; `stop_quoting.breaker.trip_count`) | **0** (signals blocked by breaker 0) | **0** (signals blocked by breaker 0) |
| Order rejects classified (ORDER_REJECT_CLASSIFIED; cause of the change NOT TRACED) | 2 | 5 |
| Markout rows left out (every horizon; `markout_decomposed.excluded_counts`, where AFTER's `markout_mid_max_age_s` 2.0 (ASSUMED) counts `stale_mid_at_fill`) | 0 (rule off) | 0 |
| Qty-weighted maker markout at 1 s (bps; resolved differently in each run) | +3.82 | +2.34 |
| Economics gate | FAIL: missing funding data only | FAIL: missing funding data only |
| Recording quality (report only; the same in both) | Binance: 10 snapshots, 2 sequence gaps, 227 crossed-after-delta messages, 1 price jump. Bybit: 0 gaps, no book-check findings | same |
| Wall time | 6,533 s | 7,613 s |

- **Where they part:** the fill counts are equal, but the fill sequences part at 05:50:18 UTC. There, the first Binance hedge fill is at 68.22 in AFTER vs 68.24 in BEFORE (a SELL, one tick worse). Compared row by row, 25 of the 44 rows differ in price and 18 in time; after the first difference 12 rows also differ in venue, side or quantity, so the sequences are out of step. **Which of the six switches causes which difference is NOT TRACED:** this run turns them on together. Another session's sprint 2a ran the switches one at a time on rec3v: `session_equal_time_policy` changed nothing there and `session_cancel_time_basis` changed fills (outer 59c6056).
- **P&L:** pair net is 0.18 USDT lower in AFTER on one day (22 pairs each). One day is not evidence of size or sign. The end positions also differ (2 vs 1 SOL hedged pairs open), so equity is not like for like.
