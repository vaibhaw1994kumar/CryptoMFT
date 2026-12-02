# Part 3: book-hole policy (built 2 Dec; `arb.hole_policy` OFF in every profile)

**Owner.**
- "yes go ahead" (coordinator chat, 2 Dec), then these decisions:
  - **H02 persistence:** 1 s, ASSUMED.
  - **Feed faults:** a gap seen during a feed fault is never a hole.
  - **H03 and H04:** no new work; covered by R1/R2, committed in core `b979c93`.
  - **Truncated snapshots:** do not block. Beyond the last captured level the status is "no gap within capture", never a hole. One test: a 50-level snapshot ending inside the needed size gives no H02 cut.
  - "Keep it small; finish fast."
- **Plan:** `out/integration/option2_tier1_holes_30nov/PART3_PLAN.md`, items 1–3 and 5.
- **Gates** (owner): targeted tests, the v1_18 3-hour identity and G0. **Full gates (G1, G3) are deferred to the end of all changes.**

**Status:** committed 2 Dec on the owner's "yes" (core `dade37b`). Not pushed.

## What was built
| Item | Where | What |
|---|---|---|
| **1. The gap record** | core `simulation/venue_state.py` (`gap_depth`, `_dq_scan`) | **Every record:** `side`; `data_quality` (`book_state`, `feed_fault`, `captured_depth_reached`). **A GAP adds:** `width_bps` and `width_ticks` (the ticks strictly between the last level before the hole and the first after it), `distance_ticks` beside `distance_bps`, and `missing_notional` (width × the rolling median level size at that distance × price; **APPROXIMATE**, and None until the median has its samples or without the venue tick: never invented). Persistence (class and age) already existed. The scan now also returns each gap's end price. |
| **2. On the live decision path** | core `config.py` / `config_schema.py` (`venue_state.depth_quality` → `AppConfig.depth_quality`, set from a profile only when the profile sets it); `simulation/queue_adapter.py` (`build_live_views`, the one builder for paper and live, builds the tracker when it is on); `session.py` (`TradingSession.attach_depth_quality`, the one wiring of the feed gap hook); `paper_live.py` (calls it); outer `session_replay.py` (now calls the same method) | A paper or live session builds and wires the tracker exactly as the replay does. Absent in every profile, so nothing is built. **Hot-path cost not measured** (the plan's note: a scan per 0.1 s per venue). |
| **3. `arb.hole_policy: off \| size_to_gap`** | core `strategies/arb_strategy.py` (`_hole_size`, both maker-taker paths, `_entry_quote_qty`); outer `profiles.py` | Read from the hedge venue's tracker, on the side the hedge consumes, at the size the quote needs (before the participation cut). **H02:** a hole at least `hole_persistence_s` old (**1 s, ASSUMED**) inside that size cuts it to `depth_utilisation` × the depth before the hole; below `min_clip_notional` the quote is withheld (reject `hole_inside_size`). Counted as `hole_inside_size_cut`. A younger hole: `hole_transient_counted`. **H01:** a hole beyond the needed size or beyond the sizing band (`max_walk_bps`, or the cap bound under `hedge_cap`): `hole_beyond_size`, no veto. **FEED_FAULT:** never a hole (`hole_feed_fault_ignored`). **NO_GAP_WITHIN_CAPTURE** (a truncated capture included): never a hole. The edge's size reads the same rule without counting, so the edge and the signal cannot disagree. The profile loader refuses `hole_policy` without `venue_state.depth_quality`, before any data is read. Switch table: `arb.hole_policy` and `arb.hole_persistence_s` (`LEGACY_COMPAT`). |
| **5. End-to-end test** | tests | A sequence gap in a core book reaches the tracker through the session's hook; the gate refuses (the core book is not VALID); `gap_depth` says FEED_FAULT within 2 s; the hole rule makes no cut. |

## Tests, written first (`tests/test_depth_quality.py::Part3HolePolicy`, 9 tests, fake books)
- **Before the build:** 9/9 failed (`part3/part3_tests_before_build.log`).
- **After the build:** 9/9 pass; `test_depth_quality`, `test_phase3` and `test_profile_config` together give 142 passed.
- **Revert check:** with the old code put back, 9/9 fail (`part3/part3_revert_check.log`).

**What the tests cover:**
- **Item 1:** the fields on the record; `missing_notional` is None until the median exists and APPROXIMATE after.
- **Item 2:** the core config, `build_live_views` and `attach_depth_quality`.
- **Item 5:** end to end.
- **H02:**
  - persistent: 3.0 is cut to 1.0;
  - transient (0.5 s): counted only;
  - below the minimum: withheld.
- **H01:** the needed size of 1.5 sits before the hole: counted, no cut.
- **Truncated snapshot:** a 50-level capture ending inside the needed size gives no cut, and the same size as with the policy off.
- **The switch:** its values, the persistence threshold, v1_18 off, and the profile loader's refusal.

**Related test files:** 19 files (`test_depth_quality`, `test_phase3`, `test_session*`, `test_paper*`, `test_live_feed*`, `test_config*`, `test_profile*`, `test_queue_adapter`, `test_book_gate`, `test_venue_state`, `test_arb*`, `test_strategy*`, `test_no_duplicate*`, `test_ems*`, `test_execution_realism`).
- Result: 516 passed and 1 failed. The failure was `test_live_feed_a9.py::ArrivalStamp::test_a_processor_that_keeps_up_changes_nothing`, the arrival-stamp timing test seen failing under parallel load before.
- **Rerun alone, it passes** (`part3/timing_rerun_alone.log`).

## Gates (frozen copy, `part3/gates`)
- **v1_18 3-hour switch-off identity:** **26/26 equal** to `identity_baselines_28nov`.
- **G0:** **PASS 31/31**.
- **Full gates (G1, G3): deferred to the end of all changes** (owner).

## Open owner questions and not done
- **Truncated snapshots (plan decision 4):** answered by the owner as "do not block". Bybit's 50-level capture is by design, and beyond the last captured level nothing is known.
- **No run with the policy on.** The hot-path cost of the tracker on paper and live is not measured.
- **H03 observation** (recording the hole with each `HEDGE_SUBMIT`) is not built. The owner said "H03 and H04: no new work".

## Files changed
- **Core:**
  - `simulation/venue_state.py`, `strategies/arb_strategy.py`;
  - `config.py`, `config_schema.py`;
  - `session.py`, `simulation/queue_adapter.py`, `paper_live.py`.
- **Outer:**
  - `new_backtest/profiles.py`, `new_backtest/session_replay.py`;
  - `tests/test_depth_quality.py`.
- **Backup:** `crypto_MFT_arb_platform/_backups/part3_20261202_131408/`.
