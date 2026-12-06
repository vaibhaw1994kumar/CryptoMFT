# v1_20: add the kill-latch restore, its operator reset path and the unwind venue rule (owner 6 Dec)

Owner, 6 Dec 2026 (coordinator chat): "Yes, add both". This came from the coordinator's check of the client-document assessment: the two live-safety fixes that were built but not in the candidate.

## Reuse note (written before any edit)

- **EXISTS:**
  - `operations.persist_stops`: core `execution.py` `ResidualPolicy.persist_stops`, read in `config.py:383`. It is used in `oms.py` (`_restore_kill_switch`, the alarm restore loop), `session.py:611` (breaker restore) and `plan_store.py` (`session_stops`). Built 3 Dec (P10 fixes 3 and 5), OFF in every profile.
  - `oms.unwind_maker_venue_first`: core `ResidualPolicy.unwind_maker_venue_first` (`config.py:381`, `oms.py:1543`). Built 4 Dec (REMAINING ORDER Part 1.1, core a5fa925 + 544df9a). On in v1_21 and v1_22 only.
  - Found by grepping both keys in `src/`, `profiles/` and `tests/`.
- **CHANGE:**
  - `profiles/perp_perp_maker_taker_v1_20.yaml`: add `oms.unwind_maker_venue_first: true` and a new `operations:` block with `persist_stops: true`. Update the header comment and the description.
  - The two tests that pin which profiles carry these keys: `tests/test_core_hedge_scenarios.py` (unwind absent in v1_18 to v1_20) and `tests/test_feed_health.py` (the v1_20 → v1_21 difference).
  - The v1_21 header comment (comment only).
  - The `profiles.py` switch notes that say "absent in every profile" (note text only).
  - The v1_20 row of `out/integration/GATES.md` (hash).
- **NEW:** none. No new function, class or source file.

## What each switch does, and where it acts

| Switch | Effect | Replay | Paper / live |
|---|---|---|---|
| `operations.persist_stops` | A latched kill switch, a TRIPPED breaker, and the `UNWIND_NO_VENUE_ALARM` and `HEDGE_ALARM` holds are saved in the plan store and come back latched after a restart | No effect: `session_replay.py` has no plan store | Acts at restart |
| `oms.unwind_maker_venue_first` | An ENTRY plan's residual unwinds on its maker venue first, reduce-only. The other venue is used only if the maker venue cannot unwind, with an alarm. Closing plans keep the configured order | Changes a run only where an entry plan unwinds. The 3 Dec full days had 0 unwinds; the stressed 4 Dec day had 2 (both went to BINANCE without reduce-only). Not rerun here | Acts on every entry-plan unwind. Testnet cases 7 and 8 PASS ×6 with it on (4 Dec, `PART1_UNWIND_RESULTS.md` 1.4) |

## Third switch: `operations.operator_control` (owner 6 Dec, "go ahead with your suggestion")

**The gap that led to it.** With `persist_stops` on, a kill switch restored after a restart is cleared only by `TradingSession.operator_action("reset_kill_switch")`. In paper and testnet, that action is reached only through `operations.operator_control`, which polls `<run_dir>/control` at most once a second (`cli.py operator-reset`). That path is in `paper_live.py` (LivePaperSession, the paper and testnet session class) and nowhere else.

**A correction to the first version of this note.** It said a held session "stays held until a fresh run directory is used". That was wrong for a session that sends orders:
- such a session keeps its plan store OUTSIDE the session folder, by default `<output root>/plan_store.sqlite`;
- a restart gets a new session id under the same root;
- so without `operator_control`, the restored kill switch survives a new run directory, and only a different plan store path clears it, which also drops the open plans.

A paper session that does not send orders has no plan store, so `persist_stops` changes nothing there.

**EXISTS:** P10 fix 2, built 3 Dec: `poll_operator_requests` and `write_operator_request` (`paper_live.py`), `TradingSession.operator_action` (`session.py`), and `cli.py operator-reset`. Each reset names an operator and is REFUSED while its trigger holds:
- an open net position or an UNKNOWN order (breaker reset);
- a residual still open (unwind-alarm reset);
- an unreconciled account (kill-switch reset).

Tests are in `tests/test_session_breaker.py`.

**CHANGE:** `operations.operator_control: true` in v1_20, plus the same pin test and notes. **NEW:** none.

## Not changed

- v1_21 and v1_22 are TEST profiles and are left as they are: they already set the unwind rule, and they set neither `persist_stops` nor `operator_control`. The v1_20 → v1_21 difference is now `name`, `description`, `operations.paper_events_from_recording`, `operations.persist_stops` and `operations.operator_control` (the last two absent in v1_21).
- v1_18, v1_19 and every frozen profile: unchanged.

## Gates (`gates/`, run in the working tree)

- **Tests:** the gates13 list of 99 files gave 2,930 passed and 1 failed. The failure is `test_live_feed_a9.py::RecorderCloseWorker::test_a_rotation_no_longer_blocks_the_feed_path_with_full_windows`, the known timing test under load; alone it passes 6/6 (`tests_a9_alone.out`).
  - This run was made before `operator_control` was added.
  - After it was added, the targeted files were rerun: `test_feed_health`, `test_core_hedge_scenarios`, `test_session_breaker` and `test_session_replay` gave 457 passed.
- **v1_18 3h identity** against `identity_baselines_3dec`: equal, 26/26.
- **G0:** PASS, 31/31.
- **Smoke (not a gate):** v1_20, 5 minutes on 29 Oct, exit 0, RECONCILED. It ran on the final profile (sha256 43f1d826…, the same as the file).
- **Not run:**
  - G1 and G3.
  - A replay of the stressed 4 Dec day with the unwind rule on, which is the one known day where it changes decisions.
  - A testnet drill with `persist_stops` and `operator_control` on (keys and a yes needed).

**v1_20 is still NOT FROZEN and NOT PINNED.** The hash in the v1_20 row of `GATES.md` was stale (db39d1d2) and now reads 43f1d826.

## Added in this order

- Files: this results file and `gates/` (results and a short-lived run script).
- Source files, classes and functions: none. Changed: three profile keys, two profile comments, two test pins and two switch-note strings.
