# Option 2 sizing, Tier 1 consistency, book-hole policy: the read-only part (30 Nov 2026)

**What this is.** The read-only and writing part of the owner's order of 23 Nov. No file under `src/`, `tests/`, `profiles/` or `config/` was changed. No replay, sweep or study was run. Nothing was committed. The build session is the core's only writer, and these findings are handed to it.

## Status by item

| Item | Status | File |
|---|---|---|
| Part 1 B01 | **Agree on identical levels**: filled quantity, VWAP to 1e-14, and worst price = reach's deepest, on both sides. **One real difference:** C3's float bound drops the on-grid level that the OMS cap keeps (touch 100.00, 15 bps). It is rare on a 0.01 tick (3 of 5,001 touches) and errs toward refusing. **Not checked:** whether the view book and the core book hold the same levels at each decision. | `PART1_TIER1_REPORT.md` §1 |
| Part 1 B02 | No full-fill price for a size above depth, anywhere. The quote is kept unpriced when `stale_quote_rule` is off (v1_18). The hedge cap gives **no insufficient-depth flag on a short book with 2+ levels**; a 1-level book is flagged. | §2 |
| Part 1 B06 | Booked once, the remainder stays on the maker fill's clock, and a submission books nothing. Drafted. | §3 |
| Part 1 OWN | `walk` subtracts and `depth_within` does not: true, but **dormant on the session path.** There, every decision (size, C3, edge, cap) reads public depth, and only the simulated venue's execution walk withholds our takes. The real gap is between decision and execution. | §4 |
| Part 2 step 0 | **The runs do not record the binding limit.** Participation and clip can be identified; depth and inventory cannot be told apart. From the 10k rung up, participation sets 71–80% of sizes. Hedge depth is never confirmed binding. **The coverage counters `maker_clipped_by_hedge_depth` / `_inventory` / `_clip` are false zeros on maker-taker runs** (a bug). The fields needed are listed. | `PART2_STEP0_BINDING_LIMIT.md` |
| Part 2 plan | Items 1–4 answered; 3 prerequisites; 5 owner decisions. Item 2: today the quote moves further away, else it is dropped; the size is never reduced. **Item 4 conflicts with the standing rule on 29 Oct economics runs:** the owner decides. | `PART2_PLAN.md` |
| Part 3 plan | **H04 exact.** With the maker book valid, the exposure is unwound at 5 s. **With every unwind venue down it is NOT bounded:** no order is sent, no attempt is counted, the unwind-exhausted alarm never fires, the kill switch trips at breach + 30 s, and the exposure stays open until a book returns. This was traced on the OMS. By code reading, the session breaker trips at about 5 s, but its flatten skips plan-managed net, so it adds no bound (not traced). Recovery R1/R2 is proposed and R3 is optional; none is built. Item 5: the existing gate does block on gap, stale and empty side; a truncated snapshot does not. | `PART3_PLAN.md` |
| **OWN-1 proposal (owner 2 Dec, item 5)** | **Report only.** It proposes one rule, held by the venue adapter, which sizing, C3, the edge, the hedge cap (and the residual unwind) read through a pure query, behind switch `own_take_decisions` (OFF). **Found first:** the adapter updates withheld takes only when it is read, so fills can depend on walk timing (fake books; not measured on a replay), and A2's `provably_gone` misses an emptying no walk saw (2 draft tests). OWN-1 avoids this with a copy-based read; the timing fix (T0) is a separate switch. Six owner decisions. | `OWN1_PROPOSAL.md` |
| Part 4 note | IC01, MR05, MR06, survival. MR02/MR04 drafted on book classes R, T and T1. Overlaps are cited to the build order (A1, A2, A7, B2, C2), not redone. | `PART4_IMPACT_NOTE.md` |

## Test drafts (`test_drafts/`, for the build session to add to `tests/`)

The drafts were run from this folder with `python3.12 -I -B -m pytest -p no:cacheprovider`: **16 passed, 1 expected failure** (30 Nov). The expected failure pinned the B01 boundary difference. **Re-run 2 Dec on the committed code: 19 passed.** Step 4 P1 fixed the boundary (core `38173e9`), so the B01 test is now an ordinary test. `test_draft_own1.py` was added.
- `test_draft_part1_tier1.py`: B01, B02, OWN. 10 tests.
- `test_draft_b06_h04.py`: B06, and H04 case B as a characterisation test plus case C. 4 tests.
- `test_draft_mr02_mr04.py`: MR02/MR04 on R, T and T1. 3 tests.
- `test_draft_own1.py` (2 Dec): the adapter's refresh depends on when it is read. 2 tests; both pass on today's code.

The existing tests cited in the reports were run read-only against the working tree: **161 passed.** That tree includes the build session's uncommitted edits. Only the named classes and files were run, not the full suite.

## Scripts (`scripts/`; in memory or reading run outputs; no repo writes)

| Script | What it does |
|---|---|
| `part1_walk_compare.py` | The four comparisons D1–D4 of Part 1. |
| `float_bound_sweep.py` | The B01 boundary sweep. |
| `h04_trace.py` | Held-hedge cases A, B and C over time. |
| `step0_binding_limit.py` | The step 0 counts, from `out/integration/phase2/f02/ladder/i_*`. |

Each script's output is saved beside it as `*.out`.

## Not checked

- Whether the view book and the core book match level by level at decisions (B01). This needs a run.
- Depth against inventory in step 0, which the records cannot split. Series ii of the ladder was dropped by the owner on 20 Nov. The difference between 129 signals, 133 placed and 123 placement observations is unexplained.
- H04 case B at the session level: the breaker was read in the code, not traced.
- H04 on a real replay. It was traced only on the scripted-venue OMS, with v1_18's residual values.
- The ledger-volume risk of `RESIDUAL_*` rows written every evaluation was seen in a trace and not measured on a run.
- The hot-path cost of moving the gap tracker into live (Part 3 item 2).
- Paper and live behaviour.

## Runs skipped (each waits for the owner's yes and the build session)

- Part 2 step 4: the study, 8 runs. Its 29 Oct conflict with the standing rule needs the owner's decision first.
- The B01-2 view-against-core comparison run.
- Any rerun of the ladder with the new sizing fields.

## Housekeeping

- **One `.pyc` file was written in `src/`:** `src/crypto_stat_arb/strategies/__pycache__/arb_strategy.cpython-312.pyc` was refreshed in the last few hours. That was probably my first script run, before I added `-B`; it could also have been the build session. The file is ignored by git and harmless.
- **The changes `git status` shows in `src/` and `tests/` are the build session's, not mine:** `batch_backtest.py`, `session_replay.py`, `test_session_replay.py`, `test_okx_demo_k3.py`, `test_no_duplicate_definitions.py`, and others.
- Everything this session wrote is in this folder.

## Owner decisions, 30 Nov

The owner's words: "Approve R1 and R2; run the study as mechanics only".
- **R1 and R2 are approved; R3 is not.** Passed to the build session, which is the core's only writer.
- **The Part 2 step 4 study runs on 29 Oct, labelled MECHANICS ONLY.** The pair result is reported and used for no decision.
- **Still open, needed before the study can run:** the `hedge_cap` build choices: P2 (a)/(b), item 2 (2a/2b/2c), and whether `refuse_short_and_unknown` is allowed.
