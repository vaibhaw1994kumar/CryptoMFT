# The closing-pair lookup that slows down with the session's age (`oms.pair_positions`)

Owner, 14 Dec 2026, passed on by a side chat: "yes, ask it to build the pair_positions fix,". A yes to build and test behind a switch that is OFF. Not a yes to commit, to turn it on in a profile, or for a new file or class.

Core `e8bbf0e`, outer `50f1e11`. Built on top of the uncommitted concurrency work, kept as a separate change (section "Separate from the other work").

## Reuse note (written before any code)

Searched: `pair_positions`, `_signed_fills`, `_close_consumed`, `close_outstanding`, `closable_quantity`, every write of `filled_quantity`, `plan.children`, `self.plans`, `_close_alloc`, `_hedge_specs`, `_close_pair_plans`, `_dust_host_plans`, `_quote_plans` and every plan state
change, in `src/` and `tests/`.

- EXISTS: `OMS.pair_positions` and `OMS.close_outstanding` (the answers), `_signed_fills`, `_close_consumed`, `_is_entry_pair` (the sums for one plan). Nothing in the code keeps a pair's legs up to date. `ledger.positions` is kept up to date, but per exchange, not per pair.
- What was read and confirmed: with `arb.close_reservation` on, the strategy asks `pair_positions` once and `closable_quantity` once per exchange, so three full walks with two exchanges. Each walk adds up the fills of every plan since the start and, through `_close_consumed`, of every
  closing plan, finished ones included. `close_outstanding` skips finished closing plans but still walks their list.
- CHANGE: `pair_positions` and `close_outstanding` read kept answers when the switch is on. **The sums themselves stay the old functions**, called only for the pairs something changed on. The places that can change an answer mark the plan: the one place a fill is written to an order
  (`_apply_order_update`), a plan's state change, a late fill that reopens a plan, a close allocation, and the hedge leg's registration (the moment a plan becomes a pair).
- NEW: functions only, in `oms.py`: `_pair_touch` (marks a plan), `_pair_sync` (recomputes the marked ones), `_pair_checked` (compares old and new in check mode). Setting: `oms.pair_positions`: absent or `recompute` (today), `incremental`, `check` (works out both, stops on a difference). No class, no file.

While building, two of the planned marks turned out different: the write of a fill is in `ingest_order_update`, not a function of its own, and the mark at the hedge leg's registration was not needed (a pair has no legs before its first fill), so it was left out.

---

## What was built

`oms.pair_positions`, absent in every profile = `recompute` = today.

| Value | What it does |
|---|---|
| `recompute` (default) | today's code, unchanged |
| `incremental` | the answers are kept. Only a plan something changed on is added up again, from its own fills, with today's functions. A pair closed on both exchanges leaves the kept list and comes back when a late fill touches it |
| `check` | works out both and compares entries, order and every decimal. A difference stops the run |

After a restart nothing kept is read back: the first read starts from the plan store, as today. A caller gets a copy, never the kept figures.

## How much of the slowdown it removes (Tokyo, 23-minute live runs, fills from recorded trades, two seeds)

A first set with fills at random times was stopped after 5 minutes: it was not like the run behind the 5.6 to 14.3 ms. Each cell: first fifth of the run to last fifth; seed 41 / seed 42. About 600 plans in 23 minutes, far more than a normal session.

| | Switch off | `incremental` |
|---|---|---|
| Time in the pair reads per decision step (mean) | 1.18 to 6.51 / 1.06 to 5.04 ms | 0.12 to 0.03 / 0.08 to 0.04 ms |
| The whole decision step (mean) | 1.56 to 7.16 / 1.42 to 5.63 ms | 0.48 to 0.62 / 0.46 to 0.67 ms |
| A book message that sends no order (mean) | 4.2 to 7.6 / 4.0 to 7.6 ms | 3.1 to 5.1 / 3.0 to 5.2 ms |
| Fill to hedge, all fills (median) | 13.3 to 59.1 / 14.6 to 57.0 ms | 12.1 to 43.5 / 12.1 to 38.6 ms |
| **Fill to hedge, plain path with the host free** (median; 1 to 37 fills a cell) | 8.4 to 20.5 / 9.1 to 20.2 ms | **9.3 to 21.0 / 9.1 to 19.9 ms** |
| A fill report that sends a hedge: the rest of its handling after the hedge left (median) | 36 to 156 / 35 to 156 ms | 35 to 159 / 34 to 147 ms |

- It removes about 95% of the growth of the decision step, about 40% of the growth of a book message, and about a third of the growth of the typical fill to hedge time.
- **Of the 5.6 to 14.3 ms rise it removes nothing.** That figure was the plain path, and the plain path grows the same with the switch on. The concurrency results named `pair_positions` as its cause: **that was wrong**. The fix shortens the wait in front of a fill, not the fill's own path.
- **What is left:** at every order event the account state (`ledger.recalculate_account_state`) and the exposure check (`risk._exposure_values`) read the whole ledger again: under the profiler 3.6 to 25.6 ms and 3.4 to 25.6 ms per call, early against late in the same run. Smaller: `_breaker_inputs`,
  `_hedge_timer_candidates` and `_hedge_progress_all` walk every plan at every message (together about 0.2 to 1.4 ms, profiled). Not changed: that is accounting and risk code, outside this yes. Proposal in `../c5_14dec/RESULTS.md`.

## Same answers as today

| Check | Compared | Differences |
|---|---|---|
| 60 minutes of 29 October, v1_20 with a low edge (408 fills, 204 closing quotes), `incremental` against today | all 30 output files | 0 in decisions, orders, fills and ledger; only the settings' fingerprint, the overrides line and the run time differ |
| The same 60 minutes in `check` | every read inside the run | 0 |
| A 90-second burst on Tokyo in `check` | every read inside the run | 0 |
| 1,023 existing tests (14 test files) with every order manager forced to `check`, read again at every saved step (`~/cmft_conc/tools/pp/pairplug.py`) | 113,392 steps | 0. They cover amended quotes with `oms.stream_amended_fills` on and off, dust carry, unwinds, restarts and order splits |
| New test: 12 random sessions of 60 steps (two instruments, entries both ways, part fills, closes, failed and part-filled closing hedges, unwinds, late fills after a close, a restart in the middle) | every step, all three values | 0, and the ledger is the same event for event |

Not covered: a busted fill (a fill taken back). The platform does not accept one today: a lower cumulative is refused.

**Deliberate breaks: 13 of 13 caught** by the repository's own tests. Four are missed updates (a fill, a plan's end, a reopened plan, a reservation). The first round caught only 8 of 14: the tests then read at every saved step, a missing test was added, and one mark that did nothing was removed.

## Gates (all new switches off, frozen copy `c18`)

| Gate | Result |
|---|---|
| v1_18, 3 hours (pair close and its reservation are on there) | 26 of 26 files equal |
| G0 | PASS (32 checks, 0 failed) |
| Targeted tests: the 19 files of the concurrency order | 1,205 passed, 0 failed, 1 skipped, 6 expected failures |
| Targeted tests: 6 more files (hedge scenarios with the new tests, pair close, OMS, fill-triggered hedges, residuals, unwind alarm) | 352 passed, 0 failed |
| Config schema entry, schema test, smoke run with the key set | done |
| Full suite, G1, G3 | NOT RUN |

## Separate from the other work

The change touches four core files (`oms.py`, `execution.py`, `config.py`, `config_schema.py`) and, outside the core, `profiles.py` and `test_core_hedge_scenarios.py`. It also applies **alone** on the committed code (`e8bbf0e` / `50f1e11`): 188 tests pass there without the concurrency work. So either can be
committed without the other. Patches: `pair_core.patch` and `pair_outer.patch` in the backup folder. Two generated documents (`docs/sdk_surface.md`, `docs/sdk_capabilities.md`) list the switches of both and are generated again for whichever is committed.

## Added in this order

- New files: none in the code. This results file.
- New classes: none.
- New functions, `oms.py`: `_pair_touch`, `_pair_sync`, `_pair_checked` (reasons in the reuse note). `pair_positions` and `close_outstanding` take `fresh=True` (always from the fills), used by the check.
- New setting: `oms.pair_positions`.
- New tests, in the existing class `PerPairCloseReservation`: 6, with two helpers (`pair_mode`, `long_session`).
- Outside the repository: `~/cmft_conc/tools/pp/` (the comparing plug-in, the breaks, the clocks for the timing runs).
