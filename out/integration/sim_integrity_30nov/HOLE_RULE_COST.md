# Hole rule cost (owner 5 Dec: "HOLE RULE COST", then "see the instructions, then build scan cache")
**Status:** in progress.
- **The switch** is OFF by default and absent in every profile.
- **No commit without the owner's yes** (this order overrides the standing local-commit yes).

**Why:** the Tokyo VM timing (PART3_RESULTS.md addendum, outer 800d7b5) puts the depth-quality tracker at about 290 µs per book event and the hole rule at about 373 µs per decision evaluation. The hole rule rescans the book on every call.

## Step 1: read first (no code)
**1. Where the 1 s persistence history lives.**
- It is `VenueState._dq_gaps[side]` (start price → [first seen, last seen]), written only by `VenueState._dq_track`.
- `_dq_book` calls `_dq_track` from `VenueState.on_book`, at most once every `dq_gap_eval_s` (0.1 s) per venue, on a book event.
- **It is NOT kept on every book change.** Between two evaluations, book changes are not tracked.
- The hole rule (`_hole_size` → `gap_depth`) only READS it: the age of the first gap is `now - first_seen` of the gap's start price. It never writes it.

**2. Which book the hole rule reads.**
- `books[taker_venue]` in `_evaluate_maker_taker` / `_evaluate_maker_taker_ask` is the strategy's view books (`view_books()`). The hole rule reads the HEDGE venue's book, on the side the hedge consumes.
- With OWN-1 off (v1_20 today), that is the plain float view (`simulation/order_book.OrderBook`), the same object the tracker scans in `on_book`.
- With `own_take_decisions` on, it is the `NetView` (the view net of own withheld takes), which the tracker never scans.

**3. Does any check read the rule's result before the entry gates? Yes.**
- `_entry_quote_qty` sizes the edge (`vwap_entry`, `edge_size`). It calls `_hole_size(..., count=False)` BEFORE the `no_edge` gate, and that size feeds the expected edge.
- So the rule runs on every maker-taker evaluation that reaches the edge, whether or not a signal follows. That is why there were 388,354 calls in 3 h with 0 signals.
- The signal path calls it again (`count=True`) after the `no_edge`, `stale_touch`, `no_depth` and `inventory` gates.

**Consequence for step 3 (skip the rule when it cannot act).** The order allows skipping ONLY if the persistence history is kept on every book change. It is not: it is kept per 0.1 s evaluation, independently of the rule. **So this order builds the cache alone, with no skip.**
- **Not built, for the owner:** because the rule never writes the history, a skip would not lose history. But it would change the reject counts (`hole_*`), and it needs the owner's decision.

## Reuse note (written BEFORE the code; owner rule 5 Dec)
**Searched:** `grep` in core and `new_backtest` for `_dq_scan`, `gap_depth`, `_dq_track`, `_dq_gaps`, `_hole_size`, `levels(`, `updates`, `seq_last`, `_set_bid`, `NetView`, `dq_stats`, `scan` / `cache` in `simulation/venue_state.py` and `simulation/order_book.py`. No view-book level is written outside `simulation/order_book.py`.

**EXISTS:**
- `simulation/venue_state.VenueState._dq_scan(book, side)`: the one gap scan, called by `_dq_book` (every 0.1 s, both sides) and by `gap_depth` (every hole-rule call).
- `gap_depth` reads the levels a second time (`book.levels`).
- `simulation/order_book.OrderBook`:
  - `updates` counts deltas only, not snapshots, tape repairs, trims, uncrossing or `consume`, so it is not a complete update id;
  - `seq_last` is the exchange's sequence, not set for every feed.
- `NetView` holds `_withheld(side)`, the own-take state.
- OWN-1's cache in `simulation/queue_adapter.own_take_decision_books` (the pattern: an exact state key, never age).
- No existing scan cache.

**CHANGE:**
1. **`VenueStateConfig`:**
   - one switch, `dq_scan_cache: bool = False` (OFF; profile key `venue_state.dq_scan_cache`, schema entry; absent in every profile);
   - the median tracker gets a version number, bumped when `_dq_update_medians` runs, because a median update can turn a tick thin or solid with no book change.
2. **`VenueState`:**
   - the scan's loop moves into `_dq_scan_levels(lv, side)` (pure, unchanged body);
   - `_dq_scan` calls it;
   - with the switch on, `_dq_scan_lv(book, side)` reuses the last scan of that side ONLY when the key is equal: venue + book update id + own-take state (the book's `scan_key`) + the median version + the venue tick. **Never by age:** the age of a gap is computed outside the scan, at `now`, as before;
   - `gap_depth` uses the same scan's levels instead of reading them again;
   - counts `hits`, `misses` and `uncacheable` (a book with no `scan_key`, such as a core book) per venue.
3. **`simulation/order_book.OrderBook`:**
   - an exact update id, `book_version`, bumped in every method that changes a level (`_set_bid`, `_set_ask`, `apply_snapshot`, `_trim`, `_uncross`);
   - `scan_key(side)` = (venue, the object, `book_version`).
4. **`NetView`:** `scan_key(side)` = ("net", the view's key, the withheld takes of that side, tick).
5. **Replay (`session_replay.py`):** with the switch on, the manifest's `config_notes` carries `dq_scan_cache_counts` per venue (observation only).

**NEW:**
- **No new file, no new class.**
- **New functions:**
  - `VenueState._dq_scan_levels` (the old loop, moved) and `VenueState._dq_scan_lv` (the cached entry);
  - `OrderBook.scan_key` and `NetView.scan_key`.
- **New fields:**
  - `VenueStateConfig.dq_scan_cache`;
  - `OrderBook.book_version`;
  - `VenueState._dq_med_version`, `_dq_scan_memo` and `dq_scan_cache_stats`.
- **Tests** go in the existing `tests/test_depth_quality.py`, as methods of an existing class.
- **Added during the build:** the switch is registered in the outer `profiles.SWITCHES`, because the candidate guard requires every config field to be registered or labelled (`test_single_candidate::GuardA` caught it). `OrderBook` uses `__slots__`, so it gains two slot names (`book_version`, `_scan_token`) and a module counter `_SCAN_TOKENS`.

## Built as noted (uncommitted; owner: no commit without yes)
- **Core `simulation/venue_state.py`:**
  - `VenueStateConfig.dq_scan_cache = False`;
  - `_dq_scan` → `_dq_scan_lv` (the cache) → `_dq_scan_levels` (the old loop, unchanged);
  - `gap_depth` reads the scanned levels once when the switch is on;
  - `_dq_med_version` is bumped by `_dq_update_medians`;
  - `dq_scan_cache_stats` holds hits, misses and uncacheable.
- **Core `simulation/order_book.py`:**
  - `OrderBook.book_version` is bumped in `_set_bid`, `_set_ask`, `apply_snapshot`, `_trim` and `_uncross`. Every level change goes through these: `apply_delta`, `on_trade` repair and `consume` use the setters, and no code outside the class writes the levels;
  - `OrderBook.scan_key` = (venue, a per-object token, `book_version`);
  - `NetView.scan_key` = ("net", the view's key, that side's withheld takes, tick).
- **Core `config_schema.py`:** `venue_state.dq_scan_cache`.
- **Outer:**
  - `session_replay.py`: `config_notes.dq_scan_cache_counts` when on;
  - `profiles.py`: the switch registry line.
- **Backup:** `crypto_MFT_arb_platform/_backups/hole_scan_cache_20261205_234240/`.

## Tests (`hole_cost/`)
- **New:** 9 tests in `tests/test_depth_quality.py`; the `-k` selection is in `test_selection.txt`.
  - **The switch:** off by default and absent in every profile; it reaches the live tracker and the profile loader.
  - **Hits:** an unchanged book is a hit, and the record equals the uncached one.
  - **Never by age:** the same book is reused 0.05 s to 29 s later, and the gap's age is recomputed at `now`.
  - **The key:** each part forces a new scan (a delta, a snapshot, a median update, the tick, another book object).
  - **Own takes:** the own-take state is part of the key (`NetView`).
  - **Uncacheable:** a book with no update id is never cached.
  - **Random sequence:** over 3,000 random book changes (deltas, prints with repair, snapshots, `consume`, median updates), the cached and uncached trackers give the same records and the same persistence history.
  - **The replay (v1_20, synthetic March stream):** cache off against on gives identical fills, orders, signals, positions, cash, ledger counts AND reject counts, and the counts are written only when on.
- **Before the build:** 9/9 fail (`tests_before_build.log`).
- **After the build:** `test_depth_quality.py` 75/75 pass (`tests_after_build.log`).
- **Revert check** (old code, scratch copy): 8 fail and 1 is skipped. The replay test cannot find the March slices from the copy; it fails before the build with `KeyError: dq_scan_cache_counts` (`revert_check.log`).
- **Related files** (73: every test file that uses the view book or VenueState, plus the Part 3 set), on the frozen gated tree: **1,945 passed, 2 failed** (`related_tests_frozen.log`).
  - **GuardA:** that run started before the registry line reached the frozen tree.
  - **`test_live_feed_a9` ArrivalStamp:** the known timing test.
  - **Both pass when rerun alone** (`rerun_alone.log`).
  - The working-tree run (`related_tests.log`) also picked up another session's uncommitted edits; it is not the reference.

## Gates (frozen copy = outer 800d7b5 / core f3f29f2 + this diff, `hole_cost/gates`)
- **v1_18 3-hour switch-off identity:** **26/26 equal** to `identity_baselines_3dec/v118_off_3h`.
- **G0:** **PASS 31/31**.
- Run twice: before the registry line (`gates/first_pass_without_registry/`) and after it, with the same result.
- **Not run:** G1 (end of the group) and G3 (before a push).

## Steps 4 and 5: proof and timing (Tokyo VM, 5–6 Dec; `hole_cost/vm_out/`, `proof.json`, `timing_table.md`)

**Run setup:**
- **Day:** rec3v 2–3 Dec (3 Dec ACCEPTED), replayed whole, BINANCE + BYBIT.
- **Profile and settings:** v1_20, 1 SOL, settled funding included, singapore latency, v1_20 fee presets. EXPLORATORY.
- **Code:** frozen at outer 800d7b5 / core f3f29f2 plus this diff, the same tree as the gates.
- **Order:** OFF (v1_20 as written), then ON (`--set venue_state.dq_scan_cache=true`), serial, with `measure_hotpath.py` timers on both.

**Was the host alone?**
- The runner waited until no other venv python was running, and started at 18:21:32 UTC.
- c-calibration's VM job ended at 18:21:43, so the first 11 s of the OFF run overlapped it.
- Load average: 1.07 at the start, 1.00 at the end (8 vCPU Xeon 8259CL). Nothing else ran.
- Wall time: OFF 14,277 s, ON 13,145 s (**−7.9%**, with all timers on).

### Step 4: proof (`compare_cache_runs.py`), IDENTICAL

| Must be identical | OFF | ON |
|---|---|---|
| Signals (rows; counter) | 51; 75 | byte-equal; 75 |
| Orders | 84 | byte-equal |
| Fills (BYBIT: trade 6, confirmed cross before 7) | 26 | byte-equal |
| Pair net (13 pairs) | +0.0326 USDT; mean +1.17 bps | equal |
| Positions at end, cash by venue, equity at book mids, residual (FLAT_NET) | | equal |
| Evaluations | 3,088,059 | 3,088,059 |

- **Reject counts by reason:** all 14 are **equal**, for example `no_edge` 3,685,956, `hole_beyond_size` 55 and `hole_transient_counted` 1. None differs.
- **Files:** every output file is byte-equal except `session_manifest.json` and `session_run_record.json` (the case label, the cache counts and the wall time).

**Cache hit rate (ON):**

| Venue | Hits | Misses | Uncacheable | Hit rate |
|---|---|---|---|---|
| BINANCE | 3,110,325 | 1,388,370 | 0 | **69.1%** |
| BYBIT | 118 | 1,295,640 | 0 | 0.01% |

- The misses equal the scans actually computed (`_dq_scan_levels`) on each venue.
- The hole rule reads only the hedge venue (BINANCE), and its decisions repeat on a Binance book that has not changed. That is where the hits come from.
- BYBIT's scans are the tracker's own 0.1 s scans on book changes, so they never repeat.

### Step 5: timing per decision and per book event (µs, mean and p99 upper bound; quarter-octave buckets, about 19% coarse)

| | OFF mean | OFF p99 ≤ | ON mean | ON p99 ≤ | Mean ON/OFF |
|---|---|---|---|---|---|
| **Per decision**, bid side, maker BYBIT > taker BINANCE (3,080,730) | 485.6 | 881.7 | **175.1** | 623.5 | **0.36** |
| **Per decision**, ask side, BYBIT > BINANCE (605,544) | 579.9 | 881.7 | **195.8** | 741.5 | **0.34** |
| **Per decision**, BINANCE > BYBIT (3,080,730; no hole rule) | 2.1 | 3.4 | 1.9 | 3.4 | 0.91 |
| The hole rule `_hole_size` (BINANCE tracker, 3,171,667) | 425.5 | 623.5 | **55.2** | 524.3 | **0.13** |
| `gap_depth` (BINANCE) | 415.6 | 623.5 | 45.7 | 524.3 | 0.11 |
| **Per book event** `on_book`, BINANCE (771,156) | 918.0 | 2,493.9 | 1,002.7 | 2,493.9 | **1.09** |
| **Per book event** `on_book`, BYBIT (3,220,482) | 153.9 | 1,763.5 | 160.2 | 1,763.5 | **1.04** |
| Untouched pieces (`_dq_update_medians`, `_dq_baselines`) | | | | | 1.00–1.05 |

**Totals over the day:**
- Decision time: 1,853 s with the cache OFF and 664 s with it ON (−1,189 s).
- Book-event time: 1,203 s OFF and 1,289 s ON (+86 s).

The full per-venue table is in `timing_table.md`.

**What it means:**
- **The cache cuts a decision's mean cost by about two thirds,** and the hole rule's by 87%, on the venue pair where the rule runs.
- **p99 falls less** (882 → 623 µs), because a miss still pays a full scan. The band-limited scan (step 6, later and separate) is the tool for the tail.
- **The per-book-event cost rises 4–9%.** Untouched pieces moved 0–5% between the two runs, so the run-to-run noise is about 5%. The rest is the key and memo work on the tracker's own scans, which almost never hit (BYBIT 0.01%).
  - A possible later refinement: use the cache only for the readers (`gap_depth`), not for `_dq_book`'s own scans. Not built.
- **Timers nest, and their overhead is included,** so compare OFF against ON, not against the untimed wall time.

## Added in this order
- **New files:**
  - `hole_cost/compare_cache_runs.py`: an `out/` results reader for the proof.
  - `part3/livepath/hotpath/run_session.py`: a run wrapper in `out/` that starts `batch_backtest session` under the timing wrapper.
  - `measure_hotpath.py` was extended, not copied: per-venue timers and the `--runner` option.
- **New classes:** none.
- **New functions:**
  - core `VenueState._dq_scan_lv`: the scan with its memo; `_dq_scan` returns `[0]` of it.
  - core `VenueState._dq_scan_levels`: the old loop, moved out unchanged.
  - core `OrderBook.scan_key` and `NetView.scan_key`: the cache key (venue, book token, book version; own takes for `NetView`).
- **New config key:** `venue_state.dq_scan_cache` (OFF). It has a `config_schema` entry and a `profiles.SWITCHES` line.
