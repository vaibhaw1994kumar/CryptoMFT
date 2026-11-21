# Phase 3 (W12, W8, W9): differences report before building (21 Nov 2026), read-only

Inputs: the design session's files in `out/integration/w12_phase3/` and the Phase 3 order, checked against the working tree at core `9a1906e` and outer `cae4c99`. The line-by-line check of the design files' 143 code claims is in `VERIFY_DESIGN_CLAIMS.md` (this folder): 76 hold, 33 moved, 17 changed, 0 not found, 17 earlier-UNVERIFIED now checked. This file lists what matters for the build. Nothing has been edited for Phase 3.

## 1. A rule conflict that needs the owner

| Source | Rule |
|---|---|
| Coordinator, Phase 3 rules (relayed 21 Nov) | "One new profile version for the phase (v1_19 if v1_18 stays the candidate, NOT FROZEN, v1_9 to v1_18 byte-unchanged)"; G4 = v1_19 with the new switches off equals v1_18 |
| Owner, single-candidate PART 2 item 3 (21 Nov) | "No new numbered or case files (v1_18_case_exit_triggers is the last)"; the registry test (`tests/test_single_candidate.py`) now fails on any profile file not in `PROFILE_LIFECYCLE` |
| Design files (X1) | "No new numbered profile": everything lands in the candidate behind switches |

**Question:** does Phase 3 add `perp_perp_maker_taker_v1_19` (and as what: a second CANDIDATE replacing v1_18, or ARCHIVED until it is promoted), or do the observe-only switches go ON in v1_18 itself (its hash changes on purpose; you re-pin)? Until answered, I build only core code with every new switch OFF and no profile edit. That part is the same under both answers.

## 2. The coordinator's five "open" budget points against the owner's addenda

`OWNER_DECISIONS_21NOV.md` addenda 1 to 4 already answer four of them:

| Point | Status | Where |
|---|---|---|
| 1 counter name `retries` vs `failed_retries` | **ANSWERED: `retries`** | addendum 3, item 3 (the contract now says so: applied in PART 2) |
| 2 `FLATTEN_MAX_ATTEMPTS` outside emergency `unwind_attempts` | **ANSWERED: stays outside**; two flatten limits never merged (20 FIXED_IN_CODE, `tripped_unwind_retries` 10 in the breaker block) | addendum 4, item 5; budget report update |
| 3 hedge `max_seconds` -> residual age, emergency `max_seconds` -> kill_after, load check vs the breaker's 5 s | **ANSWERED differently:** no `max_seconds` in either block; `oms.residual.max_residual_age_ms` is a shared clock outside the blocks (default 5,000 when absent); the blocks display it; load check refuses a residual clock longer than the breaker's `net_exposure_s`; with cap `dynamic` on, "the shared residual clock must be set" | addendum 2 item 1, addendum 3 item 2 |
| 4 which of `slack_bps_floor` / `max_slip_bps` `max_slippage_bps` replaces | **OPEN** | budget report point 4 |
| 5 refuse at load when an old key and a new field disagree | **ANSWERED: refuse**; blocks off = old key rules, blocks on = block rules, manifest states the source | addendum 1, item 7 |

So only point 4 blocks a part: the hedge block's `max_slippage_bps`. The emergency `max_slippage_bps` maps to `unwind_band_bps` (one key; but see 3c). Please confirm the coordinator should take these four as answered.

## 3. Code facts that change the design (checked today)

a. **`ExecutionConfig.as_dict` copies the whole `execution.hedge` block** (`ems/config.py:103`). A new hedge sub-key written in a profile (`schedule: fast`, the budget block, `cap: dynamic`) changes the execution settings hash unless `as_dict` drops it while off. The design's "absent from `as_dict` while fast" needs that code; today only `quote` and `tactic_choice` are dropped (:106-109).
b. **No list of allowed `cap` values exists.** `ems/config.py` only special-cases `size_aware` (:75) and `breakeven_plus_buffer` (:95); `ems/layer.py` has two cap tuples (`touch_slack`, `size_aware`) at :67 and :307. An unknown value such as `dynamic` loads silently today. Adding `dynamic` (owner decision 1) needs a validation list, which is also the right place to refuse unknown values. A refusal list changes nothing for existing profiles only if every value they use is on it: to be checked over all 24 files when built.
c. **`unwind_band_bps` sets three things,** not one: the OMS unwind price (`oms.py:1408`), the breaker flatten band (`session.py:1114`) and the risk-gate band (`session.py:1608`), through `unwind_price_slippage_bps` (`config.py:852`). A separate `execution.unwind.band_bps` exists and v1_18 does not set it. An emergency `max_slippage_bps` mapped to `unwind_band_bps` therefore moves all three; the contract must list them (the owner's "one value must not silently replace several" rule).
d. **`max_retries` reaches the core only through the backtester's session builders** (`session_replay.py:272`, `:1465`). A core-only session gets `retry_limit` 0 (`oms.py:313`). `retries` counts sends after the first (2 = at most 3 sends per chain).
e. **The residual clock is hard-coded in the profile route:** `raw_config_from_profile` writes `max_residual_age_ms: 5_000` and `kill_after_ms: 30_000` (`config.py:852-853`). Exposing `oms.residual.max_residual_age_ms` means reading the profile there, default 5,000, so no existing profile or hash moves.
f. **`hedge_cap_size_aware` is defined in `ems/layer.py:92`** (oms.py:4616 is only the call). Its grid rounding (`limit_on_grid`, :81-83) already rounds a buy down and a sell up after the clamp: the C1 rounding rule exists.
g. **Urgent cancels (C4):** only a no-edge cancel skips the repricing `min_interval` (`ems/tactics/passive.py:113-114`), and it still waits while a request is pending; validity, dust and kill cancels never pass `decide_reprice`. `quotes_to_withdraw` has two triggers today: the funding window (fires even with `quote_withdraw` off) and `edge_below_threshold` at the hedge-size VWAP. C4 is an extension of these, not new from nothing.
h. **`impact.py`** is `crypto_stat_arb/simulation/impact.py` (ImpactOverlay), not a top-level core file.
i. **The session replay writes neither `latency_report.json` nor `order_timestamps.jsonl`** (the core's `write_session_artifacts` does, on run_backtest and paper). A1 builds its intervals from the router trace in the replay, as the owner decided.
j. **Venue timestamp resolution (A5 decision 5):** no recorded value in any profile or manifest. Per the owner, it is written NOT_RECORDED until a recorded value exists. It could be MEASURED from the data (the granularity of `exchange_ts_ns` per venue in the capture); I will propose that, not guess it.
k. **N venues:** `assign_rest_hedge` raises unless exactly 2 venues; `session.py` calls `set_routing` only for 2 venues; the core has no OKX adapter. B1/B2 are new functions beside `assign_rest_hedge` (its two-venue tests stay), OKX only as a fake venue.

## 4. Stale statements in the design files (from `VERIFY_DESIGN_CLAIMS.md`)

- "The single-candidate order has not reported" / "PART 2 uncommitted": it reported and is committed (core `9a1906e`, outer `cae4c99`).
- "No session command in `batch_backtest.py` (last commit d35878d)" and the C5 harness block: the command exists (`build_session_arg_parser` :623, `session_main` :654, dispatch at `main` :730). **The C5 harness is unblocked.** It runs `batch_backtest session ... --set execution.hedge.schedule=... --case ...`; the command fixes the pair at SOLUSDT and takes `--recording`, `--date`.
- "Uncommitted W2b and outer edits", "registry does not exist yet", "`--set` being moved into src", "uncommitted `profile_lifecycle`": all now committed.
- "one_hedge_child texts not applied": applied in PART 2 (contract, v1_18 comment).
- Counts: **24 profile YAMLs** (plus 2 freeze files), not 23; 23 of them have a breaker block (legacy_v0 has none), so "all 23 profiles pass" in the residual-clock load check means the 23 with a breaker.
- `profile_hashes_before.txt` (out/integration/v118) holds v1_9 to v1_17 only; v1_18's hash `ebd077e3` is in GATES.md.
- Every v1_18 line number after :89 is +1 (`session_economics` at :90); core `config.py` +30 after ~:715, `session.py` +6 after ~:200 (PART 2 edits).
- The rate-limit 70% is the profile's value (v1_18:263); the code default is 0.8. The order-rate key is `oms.session_limits.order_rate`.

## 5. Build plan: parts that need no open answer (core only, every new switch OFF, no profile edit)

Order as the design's build table; each part gets G1 (serial against 93), G3 (14/14), pinned hashes, and with a switch off the byte-identical check on the full 29 Oct day.

| Step | Part | Depends on an open answer? | First? |
|---|---|---|---|
| 1 | **A5**: the pure ambiguity function `|t_a - t_b| <= u_a + u_b` (owner decision 5: u = clock uncertainty + the venue timestamp resolution, NOT_RECORDED where absent; exchange-time pairs and own-host pairs reported separately) and its report, `time_integrity.py`; offline tests; a Mac report says NOT REPRESENTATIVE | no | **YES: first** |
| 2 | A1 per-chain causal intervals from the router trace (observe-only, switch off in the core) | no | next |
| 3 | B1/B2 eligibility and cost score as pure N-venue functions beside `assign_rest_hedge`; B3 route record `session_route_decisions.jsonl` with the hash chain, TRUNCATED marker, run-record hash (owner decision 3); B4/B5 shadow mode and tests | no (turning shadow ON in a profile waits for question 1) | after A |
| 4 | C5 schedule function in `ems/venue_selector.py` (`fast` / `capped_chunks` / `slices`, owner decision 4), the refusal rule, `execution.hedge.schedule` whitelisted and dropped from `as_dict` while `fast`; harness `src/new_backtest/hedge_schedule_study.py` (owner decision 6) running through the session command | no | after B |
| 5 | Residual clock `oms.residual.max_residual_age_ms` (default 5,000) and the load check against `net_exposure_s`; `cap: dynamic` accepted with a cap validation list; budget blocks with `retries`, `unwind_attempts`, emergency `max_slippage_bps` and the both-set refusal | hedge `max_slippage_bps` waits for point 4 | after C5 |
| later | C1 dynamic cap values (need A1 numbers from the production host), C3, C4, D1 to D5 (D3 `dynamic_role` stays refused; Part D decision) | yes / data | not now |

What cannot be done on this Mac: A2 parity and real A5 numbers (clock uncertainty about 85 to 95 ms here, quoted from W2A_RESULTS.md, against the 5 ms gate), A3 drills (owner's yes, keys, a gate-passing host), CROSS intervals in real terms (chrony on the production host).
