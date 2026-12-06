# Are we done? Status against the client documents and the two pasted assessments (6 Dec 2026)

Question (user, 6 Dec): "Are we done with all of these mentioned in the attached docs? Do we have all these functionalities ready and tested? Count them even if they are built and off." Then, on two pasted assessments: "Are we done with all these? Are all these closed?"

**Answer: no.** Most of the EMS is built, tested in simulation and on in the candidate. The SOR is built and runs only in the test profile. Nothing has been checked against a mainnet venue, and the items that need real fills, production keys or an owner decision are open.

Read at core 59d4ac4 / outer 9eeba27. This is a reading of documents, code, profiles and results files. No test or run was made for it. "Tested" below means unit tests plus replay on recorded data, and testnet drills where named. It never means mainnet.

Status words:
- **ON**: built, tested, and switched on in the candidate profile v1_20 (or always on).
- **OFF**: built and tested, but off in v1_20: test profile only (v1_21, v1_22), shadow or record-only.
- **NOT RUN**: built with unit tests only; never run on recorded data or a venue, or no caller on the session path.
- **PARTLY**: one part done, another part missing or waiting on a run, keys or an owner decision.
- **NOT BUILT**.
- **NOT TRACED**: I did not check it for this file.

## 1. The count

| Document | Items | ON | OFF | NOT RUN | PARTLY | NOT BUILT / not done | NOT TRACED |
|---|---|---|---|---|---|---|---|
| EMS Note Follow-up (18 Nov): 13 areas | 13 | 13 | 0 | 0 | 0 | 0 | 0 |
| EMS Note Follow-up: 7 remaining steps | 7 | 3 done | 0 | 0 | 2 | 1 | 1 |
| EMS Note Coverage (17 Nov): 119 status marks | 119 | 96 as written on 17 Nov, plus 8 closed since | 0 | 0 | 9 open | 0 | 6 |
| EMS Comprehensive Review (18 Nov): 17 findings | 17 | 4 | 3 | 0 | 9 | 1 | 0 |
| EMS Comprehensive Review: 9 release gates | 9 | 1 met | 0 | 0 | 4 | 4 not met | 0 |
| SOR Architecture Guidance (19 Nov), as the Design Report's 35 requirements | 35 | 6 proven | 17 run in simulation (test profile) | 8 | 0 | 3, plus 1 that differs by owner decision | 0 |
| Pasted assessment A (EMS and routing): 6 priority items | 6 | 1 closed | 0 | 0 | 1 | 4 open | 0 |
| Pasted assessment A: 5 other gaps | 5 | 1 closed | 0 | 0 | 1 | 3 open | 0 |
| Pasted assessment B (cost framework v2): 6 priority items | 6 | 0 | 0 | 0 | 2 | 4 open | 0 |
| Pasted assessment B: 9 "built, not ready" items | 9 | 1 | 5 | 0 | 0 | 3 | 0 |

The rows overlap: the same gap (for example the mainnet probes) appears in several documents. Do not add the rows together.

## 2. What is open, in one list

Needs real orders, keys or the owner:
1. **Mainnet maker probes** (review F12 and gate G7; follow-up step 6; assessment B P0 1 and 2). NOT RUN. The gates and launch steps were written on 6 Dec (`perp_queue_probe_6dec/`). The owner's go, the cost cap and mainnet keys are needed. Until then the perp queue model, the fill probability, the hedge-failure cost (`p_fail 0.07 x 7.8 bps`), the cap allowance (`vol_k 0`) and the 8-hour holding time stay ASSUMED.
2. **Production fee tiers and the OKX entity** (review F07 and gate G3; assessment A P1). Never read: production read-only keys were not supplied. Route rankings depend on them.
3. **Testnet runs left NOT RUN by the owner's word:** the self-trade order per venue, the SOR session start, and a three-venue session through the normal command.
4. **Freeze and pin the candidate** (review F17, gate G1; follow-up step 5). v1_20 is the candidate and is not pinned. The 93 known test failures are unchanged against their baseline; I found no severity ruling on them.
5. **Alerts to a person** (review F16, gate G5). Not built: no alarm leaves the process (`phase4_15oct/P10/P10_ALERTS_REPORT.md`). The restart-surviving kill switch and the named operator reset are built and on in v1_20. The liquidation alarm has no operator clear.

Needs a run or a small build:
6. **Feed burst** (assessment A P0; coverage). The owner ruled on 6 Dec that 10,000 events/s is not a hard target. The Mac re-measure gave 5,102 Bybit frames/s (63,245 level updates/s, about 108 times the recorded live rate). The idle-host measurement on Tokyo is queued and has no result yet.
7. **EMS01** (assessment A P0; gate G9). Still NOT PROVEN. No recorded day produced a SKIP or NO_ROUTE decision; only tests force them.
8. **Funding in the dynamic-role P&L, the cost-term shadow run and the three-venue equity curve** (assessment A). The run scripts exist (`ems_routing_4dec/tokyo_funding/`, `tokyo_cost/`); no results are in the folders.
9. **Six route cost terms** (adverse move, missed hedge, latency drift, capital, tail risk, residual risk). No model; the owner chooses one per term. 3 of 10 terms are measured, 4 with the funding reader.
10. **Cost chain** (review F09; assessment B P0 3). The heading mapping is done (core 8379c5e). The explicit unexplained residual is not in the chain: tick rounding, price improvement and the reference basis still sit together in `quote_price_rest_bps`.
11. **Hedge-cost tail errors** (assessment B P1). p95 and p99 were never computed.
12. **Fresh data** (review F03; assessment B P1). A three-venue recording of 2 to 3 Dec exists, after Bybit's move, and latency was measured on Tokyo. The cost studies were not rerun on it. There is one accepted day, so no train, selection and holdout split.
13. **Gap thresholds** (assessment B P1). ASSUMED; `dq_gap_min_bps` is not set in the candidate.
14. **Economics** (review F01, F15, gate G8). No walk-forward on untouched days: one fold exists, with a too-short train day. All P&L is EXPLORATORY.
15. **Incident replay** (review F16; assessment B). The market-data window is built and on. The risk state at the window start is not captured.
16. **Kill at every boundary** (Ariel's best practices, section 2). Simulator fault injection exists. A process-kill matrix was not found.

SOR, built and not finished (Design Report, checked in `EMS_SOR_REVIEW.html`):
17. A strategy cannot submit a parent; a session runs one parent from the run configuration.
18. The desk's 10% depth and 10% volume child caps are not applied to slices (`hedge_schedule` mode parent has no caller on the session path).
19. `retarget` (amend a parent) and `volume_profile` have no caller on the session path.
20. Purpose and self-trade mode are set only on the parent's children.
21. Not built: a one-leg parent (owner: two-leg only), analytics tables per exchange, size band and tactic, and 40 underlyings.
22. Spot and borrowing are built with no recorded day. OKX spot is not connected.

Off on purpose, after a run or by the owner's word (not defects):
- Tier 2 size curve (record-only in v1_21), Tier 3 price shift (refused in profiles), the market-against-limit hedge split, dynamic and split routing, toxic-flow and dislocation blocking (the monitor only notifies), the stale-quote rule and the funding-horizon switch (6 Dec before and after: keep both off), the replay-clock switch (waits for the fill-parity hour, running on Tokyo).

## 3. Per document

### EMS Note Follow-up (18 Nov)
All 13 areas are built, tested and in v1_20: dust carry (with the aggregate bound), pair close (`arb.close_pairs`, `close_reservation`), session limits A1 to A9, the amend fixes, feed health with its actions, gates and audit, the one session builder, incident capture, the real-order session (testnet and demo hosts only), the testnet amend drill, dislocation episodes (notify-only), the pre-trade estimate (`cost_records`), and the rehearsal rerun.

The 7 remaining steps: (1) time reference: done, chrony on the Tokyo host, clock gate PASS on 22 Nov. (2) Simulator aligned to the crossing post-only amend: done. (3) Amend flags: done, true since v1_18. (4) Live paper from the synced host: done; a forced incident trigger on testnet: not found in the records I searched. (5) Pin the profiles: v1_18 is pinned, the candidate v1_20 is not. (6) Mainnet probes: NOT RUN. (7) Smaller items: NOT TRACED.

### EMS Note Coverage (17 Nov)
The document carries 119 status marks: 96 built and tested, 14 partly, 8 not built, 1 failed. I took the 96 as written.

Of the other 23:
- Closed since (8): feed-health actions on; the clock source; a command that builds a real-order session from a profile; the testnet amend drill on the core path; case 2i; S0 reprice on the target price; the minimum-change rule; case 2g (accepted as replaced by restart reconciliation).
- Still open (9): the latency and volatility allowance; the hedge-failure cost and 8-hour holding placeholders; 10,000 events/s; a fill-probability and incomplete-hedge model; reprice frequency from measured latency and decay; the sampled tail-latency mixture; the timer against event-driven comparison; queue-priority evidence; the reduce-only minimum exemption (seen on Binance testnet only).
- NOT TRACED (6).

Its parked list of 13: built since: the dislocation classes, the routing alternatives and venue selector, the cost dictionary, a paper session from a synced host. The others (book detectors, VPIN, imbalance and depth-collapse detectors, skill against luck, the diagnostics page and the rest) are NOT TRACED; a search for a book-risk signal in the core found nothing.

### EMS Comprehensive Review (18 Nov)
| Finding | Status | Note |
|---|---|---|
| F01 evidence lanes | PARTLY | Labels and lanes exist. Accepted data and full lifecycle economics do not. |
| F02 size envelope and ladder | OFF (simulation) | Built in v1_17; desk-size runs on 3 Dec. Replays only. |
| F03 clock and fresh data | ON | Tokyo chrony; a post-move recording. Feed thresholds stay ASSUMED. |
| F04 crossing post-only amend | ON | Simulator aligned, drill PASS, flags true. |
| F05 paired exits and ownership | ON | Close reservation, triggers and maximum hold. Simulation only. |
| F06 dust bounds | ON | Aggregate bound 50 USDT, 300 s age. |
| F07 account risk and fees | PARTLY | Account checks and brackets exist. Production fee tiers never read; OKX tier reader open. |
| F08 dynamic SOR fallback and split | OFF | Built, test profiles only. The fallback is tested and not seen on data. |
| F09 attribution | PARTLY | Chain, opportunity report, pair ledger and mapping are on. No unexplained residual in the chain. |
| F10 causal impact claims | PARTLY | Labels say observational. No live calibration. |
| F11 Tier 3 consistency | OFF | Fixes of 30 Nov and 1 Dec done; Tier 3 stays refused. |
| F12 perp probes | NOT DONE | Needs mainnet. |
| F13 caps and budgets | PARTLY | Hedge 15 bps, unwind 15 bps, aggressive unwind 30 bps. All ASSUMED. |
| F14 throughput | PARTLY | Rate budgets on; burst re-measure pending; 40 symbols not built. |
| F15 exit fees, funding, marks | PARTLY | Pair ledger on; settled funding files on some runs; funding horizon off. |
| F16 durability and alerts | PARTLY | Plan store and restart latch on. No delivered alert, no risk-state checkpoint. |
| F17 release | PARTLY | Candidate not pinned; no ruling on the 93 failures. |

Gates: G4 (native lifecycle) is met. G2 (time and data), G5 (recovery and risk), G6 (live paper) and G9 (dynamic routing) are partly met. G1 (freeze one candidate), G3 (account truth), G7 (small probes) and G8 (economic and size acceptance) are not met.

### SOR Architecture Guidance (19 Nov) and the Design Report (6 Dec)
The Design Report counts 35 requirements: 7 proven, 15 run in simulation, 9 built and not wired or never run, 3 not built, 1 differing by owner decision. Two changes since:
- "Every order goes through the risk gate" is not proven as written (`EMS_SOR_REVIEW.html`, C1): it moves to run in simulation.
- VWAP has now run on recorded data (Singapore, 6 Dec: 88.4% filled, EXPLORATORY): it moves to run in simulation.

That gives 6 proven, 17 run in simulation, 8 built and not run, 3 not built, 1 differing. The router step also has a result on the fixed code now, with a fixed-pair control: 95.2% filled at -5.25 bps against 95.0% for the fixed pair (EXPLORATORY, v1_22, a 90-minute cut).

### Pasted assessment A (EMS and routing order of 4 Dec)
| Item | Status |
|---|---|
| P0 feed burst | PARTLY: the owner dropped the hard target; the Tokyo idle-host measurement is queued |
| P0 EMS01 | OPEN: NOT PROVEN |
| P1 `valid_pair` through the normal factory | CLOSED in code (core 68a0ed1, 2,932 tests pass). A three-venue testnet session through that command is not run |
| P1 real fees | OPEN: needs production keys and the OKX entity |
| P1 funding in P&L | OPEN: rerun script written, no result in the folder |
| P1 route cost model | OPEN: 3 of 10 terms, 4 with the funding reader |
| Equity curve | OPEN: the switch exists; the rerun has no result |
| SKIP and NO_ROUTE on a recorded day | OPEN |
| Split hedge beyond 1 SOL | PARTLY: a 735 SOL split arm ran on 3 Dec; a stressed split run is not run |
| Venue fee assumptions | OPEN |
| Stress-fault regression tests | CLOSED: kept in the suite |

### Pasted assessment B (cost framework v2)
| Item | Status |
|---|---|
| P0 perp fill and queue model | OPEN |
| P0 live calibration programme | OPEN: plan, gates and launch steps written; nothing sent |
| P0 cost-chain decomposition | PARTLY: mapping done, residual not |
| P1 hedge-cost tails | OPEN |
| P1 fresh data | PARTLY |
| P1 gap thresholds | OPEN |
| Tier 2, Tier 3, hedge split, dynamic and split routing, toxic and dislocation blocking | OFF, as the assessment asks |
| Order-milestone latency | ON: `causal_intervals` in v1_20. Replay figures come from the latency model; host figures are testnet |
| Execution-side book-risk signal | NOT BUILT (nothing found in the core) |
| Incident replay risk state | NOT BUILT |
| Regression failures | OPEN: no ruling found |

## Reuse note
- EXISTS: `out/integration/OPEN_ITEMS_29NOV_6DEC.md` (the open-items list by order) and `w12_phase3/REVIEW_VS_EMS_DOCS_21NOV.md` (the 21 Nov check against the review). Neither counts by document, and both belong to other sessions.
- CHANGE: none to them, and none to any source, test or profile.
- NEW: this file, in this review's own folder.

## Added in this order
New file: `STATUS_AGAINST_DOCS_6DEC.md` (this count). New classes: none. New functions: none.
