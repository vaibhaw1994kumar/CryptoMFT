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
| **2. On the live decision path** | core `config.py` / `config_schema.py` (`venue_state.depth_quality` → `AppConfig.depth_quality`, set from a profile only when the profile sets it); `simulation/queue_adapter.py` (`build_live_views`, the one builder for paper and live, builds the tracker when it is on); `session.py` (`TradingSession.attach_depth_quality`, the one wiring of the feed gap hook); `paper_live.py` (calls it); outer `session_replay.py` (now calls the same method) | A paper or live session builds and wires the tracker exactly as the replay does. Absent in every profile, so nothing is built. **Hot-path cost not measured** (the plan's note: a scan per 0.1 s per venue). **SUPERSEDED 5 Dec, see the addendum at the end:** "exactly as the replay" was not true (no venue tick, no other `venue_state` keys), and the block is ON in v1_20/21/22 since 4 Dec. |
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

## Addendum 5 Dec: the live-path gap, closed (owner: "This is a gap, close it")
**What was wrong in this file:**
- Row 2 says "absent in every profile, so nothing is built". That is out of date since 4 Dec: `venue_state.depth_quality: true` is in v1_20 (the CANDIDATE), v1_21 and v1_22, together with `arb.hole_policy: size_to_gap`. So paper and live on v1_20 do build the tracker, and the hole rule reads it.
- Row 2 also says paper and live build and wire the tracker "exactly as the replay does". They do not. The replay (`session_replay.py`):
  - builds each venue's `VenueState` from the profile's whole `venue_state` block (`VenueStateConfig` through the profile loader);
  - calls `set_tick(venue tick)`, which turns on the thin-tick run rule (m = `dq_gap_min_ticks` consecutive thin ticks is a GAP).

  `build_live_views` (paper and live) builds `VenueStateConfig(depth_quality=True)` only, and never calls `set_tick`. **So on paper and live only the jump rule and the absolute level-size rule find a gap, and the hole evidence the size rule reads differs from the replay's.** The core config also carries only `depth_quality`; any other `venue_state` key is refused at start by the schema.
- **The tests did not catch it.** The item 2 test checks that the flag reaches `AppConfig` and that `build_live_views` builds a tracker. It never compares the tracker's tick or config with the replay's, and never builds a v1_20 paper session.

### Reuse note (written BEFORE the code; owner rule 5 Dec)
**Searched:** `grep` in core and `new_backtest` for `VenueState(`, `VenueStateConfig`, `set_tick`, `depth_quality`, `venue_state`, `build_live_views`, `attach_depth_quality`.

**EXISTS:**
- `simulation/queue_adapter.build_live_views`: the one builder of views and states for paper and live.
- `simulation/venue_state.VenueState.set_tick`: the tick hook; the replay is its only caller.
- `VenueStateConfig`: the config.
- `config.AppConfig.depth_quality` and `config.raw_config_from_profile`: the profile → core config mapping, which passes only `depth_quality`.
- `config_schema` `venue_state: {depth_quality}`.
- `session.TradingSession.attach_depth_quality`: the feed gap hook. This part is already the same in all three paths.
- **Replay:** `session_replay.py` builds `VenueState(v, config.venue_state)` and calls `st.set_tick(self.ticks[v])`.

**CHANGE:**
1. **`build_live_views`:**
   - builds each `VenueStateConfig` from the core config's whole `venue_state` block (with `depth_quality` as now);
   - with depth quality on, calls `set_tick` with the venue's instrument tick (`instruments.get(venue, instrument_id).tick_size`, the tick the replay hands to the core config).
2. **The core config:**
   - `AppConfig` keeps `depth_quality` and gains one field, `venue_state` (the profile's block, a dict; empty = today);
   - `raw_config_from_profile` passes the profile's whole block when the profile has one (only v1_20/21/22 do, and their block is `depth_quality` alone, so their config is unchanged);
   - `config_schema` accepts the `VenueStateConfig` field names, with a test that the two lists match.
3. **No change** to the replay, `attach_depth_quality` or `paper_live.py`.

**NEW:**
- One new dataclass field, `AppConfig.venue_state`.
- No new function, class or file.
- **Tests** go in the existing `tests/test_depth_quality.py`:
  - a v1_20 paper session (simulated venue) and a real-order view build both have trackers equal to the replay's: same config and tick, with the feed gap hook wired;
  - a thin-tick run gap is found on the live-built tracker the same as on the replay-built one;
  - the schema test.
- **The hot-path cost** is measured by a short-lived run wrapper in `out/` (timers around `VenueState.on_book`, `_dq_book` and the strategy's `_hole_size` on the 29 Oct recording, v1_20), not by new code in `src/`.

### Built as noted
- **Core `simulation/queue_adapter.build_live_views`:**
  - each venue's `VenueStateConfig` comes from the core config's whole `venue_state` block, with `depth_quality` as before;
  - with depth quality on, the tracker gets `set_tick(float(instruments.get(venue, instrument_id).tick_size))`.
- **Core `config.py`:**
  - new field `AppConfig.venue_state`, loaded from `raw["venue_state"]`;
  - `raw_config_from_profile` passes the profile's whole block when it has one. That is v1_20/21/22 only, whose block is `depth_quality` alone, so their raw config is byte-identical.
- **Core `config_schema.py`:** `venue_state` accepts the 28 `VenueStateConfig` field names. An unknown key is still refused at start.
- **No change** to the replay, `session.attach_depth_quality` or `paper_live.py`.

### Tests (`tests/test_depth_quality.py::Part3HolePolicy`, 5 new; logs in `part3/livepath/`)
| Test | What it proves |
|---|---|
| `test_item2_v1_20_paper_tracker_equals_the_replays` | A v1_20 paper session built the real way (`LivePaperSession` + `live_paper_setup`, simulated venue) has, per venue, the replay's tracker: same `VenueStateConfig`, same tick (= the instrument tick), `hole_policy` `size_to_gap`. The session's feed gap hook reaches that tracker. |
| `test_item2_v1_20_real_order_views_equal_the_replays` | The real-order builder (`build_live_views`, venue adapters, no simulated venue) gives the same trackers for v1_20. |
| `test_item2_a_thin_tick_run_is_a_gap_on_the_live_tracker_as_on_the_replays` | **The behaviour:** three absent ticks after the touch, well under the 3 bps jump rule. The replay's tracker says GAP; the live tracker now gives the identical record. Before the fix it said `NO_GAP_WITHIN_CAPTURE`. |
| `test_item2_a_profiles_other_venue_state_keys_reach_the_live_tracker` | A block with `dq_gap_min_ticks` and `dq_gap_min_bps` reaches every live tracker, and an unknown key is refused. |
| `test_item2_the_schema_lists_every_venue_state_field` | The schema and the dataclass cannot drift apart. |

- **Before the build:** 5/5 new tests fail (`tests_before_build.log`, with reasons in `tests_before_build_reasons.log`):
  - tick 0.0 against 0.001;
  - `NO_GAP_WITHIN_CAPTURE` against GAP;
  - the keys refused by the schema.
- **After the build:** `test_depth_quality.py` 66/66 pass (`tests_after_build.log`).
- **Revert check:** old code on a full scratch copy, 5/5 new tests fail (`revert_check.log`).
- **Related files** (20: depth_quality, phase3, session_*, paper_queue_sim, live_feed*, config_schema, profile_config, queue_adapter, single_candidate, impact_model, book_gate, arb_session_strategy, strategy_*, no_duplicate_definitions): **890 passed, 3 xfailed, 0 failed** (`related_tests.log`).

### Gates (frozen copy, `part3/livepath/gates`)
- **v1_18 3-hour switch-off identity:** **26/26 equal** to `identity_baselines_3dec/v118_off_3h`.
- **G0:** **PASS 31/31**.
- **Not run:** G1 (deferred to the end of the group) and G3 (before a push only).

### Hot-path cost
Pending: the 3-hour runs are queued after the OWN-1 measurement (`part3/livepath/hotpath/run_hotpath.sh`). This section is filled in when they finish.

### Added in this order (live-path gap)
- **New files in `src/`:** none.
- **New classes:** none.
- **New functions:** none.
- **New field:** `AppConfig.venue_state`. It is the profile's `venue_state` block, which `build_live_views` builds each `VenueStateConfig` from, as the replay does.
- **Schema:** the 27 other `VenueStateConfig` field names under `venue_state`, so a profile's block is not refused at start.
- **Tests:** 5 new test methods in the existing `Part3HolePolicy` class (no new test class).
- **Run wrapper (`out/`, short-lived, no logic for `src/`):** `part3/livepath/hotpath/measure_hotpath.py` and `run_hotpath.sh`. They put timers around the tracker for the hot-path measurement.
