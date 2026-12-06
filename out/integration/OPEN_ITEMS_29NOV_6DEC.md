# Open items and instructions, 29 Nov – 6 Dec 2026

Written 6 Dec 2026, about 06:50 UTC, by the coordinator session.

**How this was built.** I read the owner's typed instructions in all 13 sessions from 29 Nov to 6 Dec (553 items after dropping system events), the open-item and status sections of the results files changed in that window, both repos' `git log`, and what is running on Tokyo and the Mac. Most instructions are done and committed; this file lists only what is still open, plus a short table of the orders and where each stands.

Update, 6 Dec: both repos are pushed to GitHub under the owner's PUSH AND SYNC ORDER (6 Dec), which replaces the never-push rule; hashes in `out/integration/push_6dec/PUSH_RESULTS.md`.

## 1. Running now

| What | Where | Session | Expected |
|---|---|---|---|
| R, the router step per slice (SOR): committed core f795d18 / outer 61b1b1e, VM synced. Not run on data: a three-venue run needs the owner's yes | Mac, Tokyo | c-calibration | done (build); run waits on the owner |
| OWN-1 fix A, 29 Oct off/on rerun (fix A is built, switch OFF) | Tokyo `~/cmft_fixa_20261206T061451` + Mac own1-off arm | dust-carry fork | about 1 h |
| Funding rerun of the two capital-plan desk arms, with the OKX 3 Dec funding file | Tokyo `~/cmft_sor_funding_20261206T062102` | dust-carry fork | about 15:30 UTC |
| Cancel-sweep counts | Tokyo `~/cmft_sweep_20261206` | (another session) | running |

Tokyo disk: 79% used, 11 GB free.

## 2. Waiting on the owner (decisions)

**SOR and desk order**
1. **Cut (i) of the USD 500k parent has no valid result.** Owner: "Fix only, no rerun". The slice clip and B are built (core 5391aa6). A rerun on Tokyo is the only way to see them on the 3 Dec day.
2. **Option A** (admission checks the venues' summed room): not built. The owner chose B.
3. **A clean 3 Dec P&L**: 17 of 20 desk-arm hedge misses came right after a recorder rotation block. A replay that skips the blocked windows is NOT RUN.
4. **Testnet**: the self-trade order per venue and the three-venue session start stay NOT RUN (owner: "Leave it NOT RUN"; v1_22 is TEST and cannot send).
5. **VWAP on a day**: NOT RUN (it needs an earlier day's volume profile).
6. **Spot and borrowing**: built, NOT PROVEN (no spot day). OKX spot: the missing pieces are listed, not built.

**Simulator realism**
7. **OWN-1, the B-2 finding**: the snapshot release never fires on the real walk path under truth arrival. Fix A is built. Fixes B and C are not chosen.
8. **Hole rule, step 6** (a band-limited scan): owner said later and separate. The scan cache is built, switch OFF.
9. **Walk-forward defaults** (expanding window, REJECTED recordings refused, S1 only) are ASSUMED until the owner confirms them.

**Recording and VMs**
10. **Enlarge the Tokyo disk** before the three-venue recorder restarts (about 10 GB a day even gzipped).
11. **Singapore 24-hour recording**: only the first 2.03 h has been checked (sanity PASS); the later hours and the recorder decision are open.
12. **Acceptance (g)** was INCONCLUSIVE: accept it, or rerun on Tokyo.
13. **List the Azure blob archive** (about 737 GiB, BTC and SOL): needs the owner's yes.
14. **The raw OKX instruments row**: one public GET from the VM; needs a yes.

**Live readiness**
15. **Plan-store fill-to-hedge time**: measure it once in the next testnet drill (owner 5 Dec). Needs keys and a yes.
16. **Mainnet maker probes**: go or no-go, the cost cap, which venues. The plan is written.
17. **Bybit DCP**: excluded (needs an institutional account).

**Gates and push**
18. **Full G1/G3** on the final heads: not run since 2 Dec (owner rule: targeted tests, identity and G0 per batch).
19. **Push**: done 6 Dec under the owner's PUSH AND SYNC ORDER (push as it is, repos stay public). The history still holds VM ids in five commits (b4242b1, 2f62ca0, 800d7b5, c494b1d, 7adf626); the owner chose no rewrite. The current files are redacted (outer 773b34b). CI on GitHub has not been checked.

## 3. Housekeeping

- **Committed 6 Dec with the push:** `out/integration/SESSIONS_CORE_BACKTEST_INTEGRATION.md` and this file.
- **Tokyo folders kept until the owner says** (deleting needs a yes): `~/cmft_holecost_20261205T181634`, `~/client_proof/realism_2a/trace3_6dec/` (58 MB), the stopped reset arms `~/cmft_sor_20261205e` (partial), and the SOR run folders c, d and f.
- **Credential stores** on Tokyo (run/ and run2/) stay locked (owner, 4 Dec).
- **Known cosmetic bug, not fixed:** a never-sent child stamped `STALE:market_data_stale` by a later stale-book sweep. The sweep fix itself is built and ON in v1_20–v1_22 (core da8fd6f); v1_18 is untouched.

## 4. The orders of the last seven days

| Date | Order | State |
|---|---|---|
| 29 Nov | Funding gap and reconciliation, impact audit, duplicates clean-up | DONE, committed |
| 29–30 Nov | Option 2 sizing, Tier 1, book holes (Parts 1–3) | DONE, committed |
| 30 Nov – 2 Dec | Simulator integrity: Part A, A2, A5, B2–B5, Part C/C2, Part D, R1/R2, Step 4, half-tick, Part 3, OWN-1, tiers | DONE, committed; G1/G3 last run 2 Dec |
| 2 Dec | OKX Phase 2 (steps 0–7), OKX recording, OKX derivatives | DONE, committed |
| 2–3 Dec | Backtester gaps, book sanity, stale-mid fix, W12 batches | DONE, committed |
| 3 Dec | 15 Oct gaps, Phase 4 (P1–P10), v1_19, fee normaliser, v1_18 re-pin | DONE, committed; v1_19 since ARCHIVED |
| 3–4 Dec | Client proof order (steps 1–7), evidence sprint, calibration report | DONE except the stage F 30-minute testnet row (BLOCKED / NOT RUN) |
| 3–4 Dec | Parity diagnosis | DONE: replay-clock switch, RPI fix; fill parity untested |
| 4 Dec | EMS and routing order, v1_20 as CANDIDATE | DONE, committed |
| 4 Dec | REMAINING ORDER (unwind venue rule, proof 5b) | DONE; proof 5b PASS except Bybit DCP (excluded) |
| 4–5 Dec | Recorder stall: close worker, event retention, I/O thread, v1_21, GC freeze | DONE; v1_20 recorder switches ON since 6 Dec (a76a32f) |
| 5 Dec | SOR and desk order, parts 1–9, owner answers (D4, D9, D11, D12, B) | Built and committed; open items in section 2 |
| 5–6 Dec | Part 9 follow-up, OWN-1 paper wiring and trace, hole-rule cache, hot-path cost, trace 3 | DONE, committed; reruns in section 1 |
| 6 Dec | Pre-push secret scan and redaction | DONE; pushed under the 6 Dec push order |
| 6 Dec | SOR algo four small fixes, R (router step per slice) | fixes committed (core 21e19ad); R committed (core f795d18 / outer 61b1b1e), not run on data |
| 6 Dec | Push and sync order | both repos pushed, tag sync-2026-12-06 (see `out/integration/push_6dec/PUSH_RESULTS.md`) |

## Added in this order

- Files: this one (`out/integration/OPEN_ITEMS_29NOV_6DEC.md`): the owner asked for the open items and instructions of the last seven days.
- Source files, classes and functions: none.
