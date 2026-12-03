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

## Before / after on the ACCEPTED day
Queued on the Tokyo VM (`~/cmft_2b_20261204`, code outer 73e9627 / core b8d5b57). The runs are:
- **BEFORE:** v1_19 as committed before this re-pin.
- **AFTER:** the same with the six switches as labelled overrides, plus `--keepalive-notes`. This equals the re-pinned v1_19.

Both run on recd4 (Binance+Bybit, 3 Dec 05:42-17:57 UTC, ACCEPTED in `client_proof/data_checks/RECORDING_QUALITY_TABLE.md`), whole recording. The table, with the breaker trip count, is filled in when they finish.
