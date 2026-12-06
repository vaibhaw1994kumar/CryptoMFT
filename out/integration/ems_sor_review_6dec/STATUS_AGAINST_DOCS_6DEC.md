# Are we done? Status against the client documents and the two pasted assessments (6 Dec 2026)

Question (user, 6 Dec): "Are we done with all of these mentioned in the attached docs? Do we have all these functionalities ready and tested? Count them even if they are built and off." Then, on two pasted assessments: "Are we done with all these? Are all these closed?" Then: "Falsify and rethink."

**Answer: no. The second pass did not change that.** Most of the EMS is built, tested in simulation and on in the candidate. The SOR is built and runs only in the test profile. Nothing has been checked against a mainnet venue, and the items that need real fills, production keys or an owner decision are open.

**What the second pass did change:** nine rows of the first version were wrong. Seven of them understated what exists (built and off, or already drilled on testnet), which is what the question asked me to count. Section 0 lists them.

First version: outer cc3a120, read at core 59d4ac4 / outer 9eeba27. This version: read at core 59d4ac4 / outer c925675. It is a reading of documents, code, profiles and results files. No test or run was made for it. "Tested" means unit tests plus replay on recorded data, and testnet or demo drills where named. It never means mainnet.

Status words:
- **ON**: built, tested, and switched on in the candidate profile v1_20 (or always on).
- **OFF**: built and tested, but off in v1_20: test profile only (v1_21, v1_22), shadow, record-only, or a switch no profile sets.
- **NOT RUN**: built with unit tests only; never run on recorded data or a venue, or no caller on the session path.
- **PARTLY**: one part done, another part missing or waiting on a run, keys or an owner decision.
- **NOT BUILT**.
- **NOT FOUND**: I searched the code and the results and found nothing.
- **NOT TRACED**: I did not check it.

## 0. What the second pass found

Method: for each claim in the first version I asked what it rested on. Claims that rested on one search, on memory, or on a report older than later fixes were checked again against the code at the current head, the v1_20 profile and the results folders.

### Wrong in the first version

| # | First version said | What is true | Source |
|---|---|---|---|
| 1 | Alerts to a person: "Not built: no alarm leaves the process" | **Built, OFF.** A file sink and a Telegram sink exist behind `operations.alerts_outbound`. No profile sets it. No real message was ever sent: that needs the owner's bot token and chat id. There is no acknowledgement or escalation. I had cited the 3 Dec report, which predates the fix made the same day | core 2e1462f, `alerting.py:197-266`; `owner_items_3dec/P10_P8_FIXES.md` |
| 2 | Three more built-and-off switches were not counted at all | `operations.monitor_session_state` (session state in the live 1 s monitor), `operations.lot_residual_alarm_blocks`, `operations.economics_open_basis`, and the incident rule `unwind_no_venue`. All OFF: v1_20 sets only `persist_stops` and `operator_control` | core 3dfe164, 057f6dd; v1_20 line 434 |
| 3 | "A forced incident trigger on testnet: not found"; testnet restart drill NOT TRACED | **Ten forced cases ran on three venues on 4 Dec** (Bybit testnet, Binance futures testnet, OKX demo; v1_20 with drill overrides): place, cancel, kill switch, rate limit, cancel on disconnect, hedge, rejected IOC hedge, IOC retry, residual unwind with the hedge held, restart by a real process kill, reconcile against the venues' own records. All PASS except Bybit cancel on disconnect, which the venue blocks on a non-institutional account (owner: excluded). What is still NOT FOUND is narrower: a forced trigger of the incident capture in a live session | `client_proof/proof_5b/PROOF_5B_RESULTS.md` |
| 4 | Follow-up step 5 "pin the profiles": PARTLY, because v1_20 is not pinned | The step reads "freeze and pin the hashes of v1_11 to v1_14". **Done on 18 Nov.** I misread it as pinning the candidate, which is a different item (review F17, gate G1) and is still open | `GATES.md` lines 36-39 |
| 5 | Coverage note: 119 status marks | **116.** I counted the three symbols of the legend. 95 built and tested, 13 partly, 7 not built, 1 failed | recount of the extracted text |
| 6 | Coverage: 8 closed since, 9 open, 6 NOT TRACED | **10 closed, 10 open, 1 not traced.** Closed in addition: the testnet restart drill (row 3), reduce-only orders accepted by a real order in one-way mode (row 3), and the Bybit effective account tier (row 7) | section 3 |
| 7 | F07: "OKX tier reader open"; coverage: Bybit tier NOT TRACED | Bybit: the account's effective tier is read from the position's risk id since 20 Nov. OKX: the account tier read is built behind `operations.okx_account_tiers`, OFF. Both on testnet and demo only. Production tiers are still never read, so F07 stays PARTLY | `testnet.py:511`, `testnet.py:1804-1889` |
| 8 | "Execution-side book-risk signal: NOT BUILT (nothing found in the core)" | **PARTLY.** The depth-quality tracker (depth to the first gap, gap distance, flicker) is built and ON in v1_20, and entry sizing reads it (`arb.hole_policy size_to_gap`). The W3 book-risk detector is not built, and the code says so itself (`NO_CONSUMER:W3_book_risk_not_built`). VPIN, imbalance and depth-collapse detectors are not built. My first search used the wrong words | `ems/tactics/base.py:110,132-136`; v1_20 line 348 |
| 9 | F02 size envelope: "OFF (simulation)" | **PARTLY.** Part c is ON in v1_20: no new entry unless each venue funds the hard cap, every resting quote filling, and the exit at a 190 bps move, without a transfer (190 is ASSUMED). The size ladder is replay runs only | v1_20 line 296 |

### Imprecise in the first version

- **Cost chain (item 10).** I wrote that the chain has no unexplained residual. It has a `residual_bps` row, but that row only checks the arithmetic (about 1e-9). Everything not attributed (tick rounding, price improvement, the reference basis) sits in `quote_price_rest_bps`, which has no framework heading. The finding stands; the wording was wrong (`metrics.py:177-180`).
- **Kill at every boundary (item 16).** I wrote "a process-kill matrix was not found". Two boundaries are covered: a crash between "persisted" and "sent" (unit test `S15CrashBetweenPersistedAndSent`) and a real kill with a quote resting, on three venues (row 3). Scripted-venue tests cover a lost submit, a late success, a missed execution and a lost lease. A kill at each boundary, for example between the maker fill and the hedge send, is still not there. PARTLY.
- **SOR child caps (item 18).** On the session path a slice is clipped by margin room, the child ceiling and venue room, and under VWAP by 5% of the bucket's live volume. The desk's two caps, 10% of printed volume and 10% of depth inside the price cap, are never supplied: nothing sets `printed_volume` or `depth_in_cap`.
- **SOR `volume_profile` (item 19).** VWAP does run on the session path. The profile shares are built offline (`sor_desk_5dec/tokyo_fix/vwap_profile.py`) and passed as a run input. Only `retarget` has no caller on the session path: its three callers are in the old `backtester.py`.

### Checked again and held

- The 13 follow-up areas are on in v1_20: I read each key in the profile.
- v1_20 is not pinned (`GATES.md` line 46).
- The mainnet probes are not run. No transport accepts a mainnet host.
- EMS01 is NOT PROVEN (`ems_routing_4dec/EMS_ROUTING_RESULTS.md` rows 14 and 69).
- `tokyo_funding/` and `tokyo_cost/` hold only run scripts. `burst_6dec/` holds the Mac result and the Tokyo launcher. I did not query Tokyo, so a result may exist there and not here.
- p95 and p99 of the hedge-cost error were never computed (`framework_reissue_6dec/REISSUE_NOTES.md` lines 29 and 84).
- No ruling on the 93 known test failures: two earlier files say the same, and a search for one found nothing.
- The liquidation alarm has no operator clear: `clear_liquidation_alarm` exists and is not in `OPERATOR_ACTIONS`.
- The daily loss stop is per SOL of clip (-5 USDT), not an absolute amount per venue.
- The incident capture writes the market-data window only. I found no risk state in it.

### Not rechecked

- The coverage note's 95 "built and tested" marks: taken as written on 17 Nov.
- The Design Report's 35 SOR requirements one by one. I checked its 16 main claims in `EMS_SOR_REVIEW.html`; the count below moves two requirements and takes the rest from the report.
- "`valid_pair` through the normal factory: closed" and "stress-fault regression tests kept in the suite": taken from the 4 Dec results file.
- Follow-up step 7 (the 30-day estimate store, the timing measurement, the test-only dependency pin): searched, NOT FOUND, which is weaker than "not built".
- The S1 table's count and uncertainty per cell (one coverage mark).

## 1. The count (corrected)

| Document | Items | ON | OFF | NOT RUN | PARTLY | NOT BUILT / not done | NOT FOUND / NOT TRACED |
|---|---|---|---|---|---|---|---|
| EMS Note Follow-up (18 Nov): 13 areas | 13 | 13 | 0 | 0 | 0 | 0 | 0 |
| EMS Note Follow-up: 7 remaining steps | 7 | 4 done | 0 | 0 | 1 | 1 | 1 |
| EMS Note Coverage (17 Nov): 116 status marks | 116 | 95 as written on 17 Nov, plus 10 closed since | 0 | 0 | 10 open | 0 | 1 |
| EMS Comprehensive Review (18 Nov): 17 findings | 17 | 4 | 2 | 0 | 10 | 1 | 0 |
| EMS Comprehensive Review: 9 release gates | 9 | 1 met | 0 | 0 | 4 | 4 not met | 0 |
| SOR Architecture Guidance (19 Nov), as the Design Report's 35 requirements | 35 | 6 proven | 17 run in simulation (test profile) | 8 | 0 | 3, plus 1 that differs by owner decision | 0 |
| Pasted assessment A (EMS and routing): 6 priority items | 6 | 1 closed | 0 | 0 | 1 | 4 open | 0 |
| Pasted assessment A: 5 other gaps | 5 | 1 closed | 0 | 0 | 1 | 3 open | 0 |
| Pasted assessment B (cost framework v2): 6 priority items | 6 | 0 | 0 | 0 | 2 | 4 open | 0 |
| Pasted assessment B: 9 "built, not ready" items | 9 | 1 | 5 | 0 | 1 | 2 | 0 |

Changed against the first version: follow-up steps (was 3 done, 2 partly, 1 not done, 1 not traced), coverage (was 119 marks, 8 closed, 9 open, 6 not traced), review findings (was 3 OFF, 9 PARTLY), assessment B second row (was 0 PARTLY, 3 not built).

The rows overlap: the same gap (for example the mainnet probes) appears in several documents. Do not add the rows together.

## 2. What is open, in one list

Needs real orders, keys or the owner:
1. **Mainnet maker probes** (review F12 and gate G7; follow-up step 6; assessment B P0 1 and 2). NOT RUN. The gates and launch steps were written on 6 Dec (`perp_queue_probe_6dec/`). The owner's go, the cost cap and mainnet keys are needed. Until then the perp queue model, the fill probability, the hedge-failure cost (`p_fail 0.07 x 7.8 bps`), the cap allowance (`vol_k 0`) and the 8-hour holding time stay ASSUMED.
2. **Production fee tiers and the OKX entity** (review F07 and gate G3; assessment A P1). Never read: production read-only keys were not supplied. Route rankings depend on them. The readers exist for testnet and demo (Bybit effective tier on; OKX account tiers built, OFF).
3. **Testnet runs left NOT RUN by the owner's word:** the self-trade order per venue, the SOR session start, and a three-venue session through the normal command. Bybit cancel on disconnect cannot run on this account.
4. **Freeze and pin the candidate** (review F17, gate G1). v1_20 is the candidate and is not pinned. The 93 known test failures are unchanged against their baseline; no severity ruling on them was found.
5. **Alerts to a person** (review F16, gate G5). Built, OFF, never delivered. To close: the owner's Telegram token and chat id, a yes to send one real message, and `operations.alerts_outbound` in the candidate. No acknowledgement or escalation is built. The restart-surviving kill switch and the named operator reset are on in v1_20. The liquidation alarm has no operator clear.

Needs a run or a small build:
6. **Feed burst** (assessment A P0; coverage). The owner ruled on 6 Dec that 10,000 events/s is not a hard target. The Mac re-measure gave 5,102 Bybit frames/s (63,245 level updates/s, about 108 times the recorded live rate). The idle-host measurement on Tokyo has no result in the folder.
7. **EMS01** (assessment A P0; gate G9). NOT PROVEN. No recorded day produced a SKIP or NO_ROUTE decision; only tests force them.
8. **Funding in the dynamic-role P&L, the cost-term shadow run and the three-venue equity curve** (assessment A). Run scripts exist; no results are in the folders.
9. **Six route cost terms** (adverse move, missed hedge, latency drift, capital, tail risk, residual risk). No model; the owner chooses one per term. 3 of 10 terms are measured, 4 with the funding reader.
10. **Cost chain** (review F09; assessment B P0 3). The heading mapping is done (core 8379c5e). The chain's residual row checks arithmetic only; the unattributed part sits in `quote_price_rest_bps` and is not split into tick rounding, price improvement and reference basis.
11. **Hedge-cost tail errors** (assessment B P1). p95 and p99 were never computed.
12. **Fresh data** (review F03; assessment B P1). A three-venue recording of 2 to 3 Dec exists, after Bybit's move, and latency was measured on Tokyo. The cost studies were not rerun on it. There is one accepted day, so no train, selection and holdout split.
13. **Gap thresholds** (assessment B P1). ASSUMED; `dq_gap_min_bps` is not set in the candidate.
14. **Economics** (review F01, F15, gate G8). No walk-forward on untouched days: one fold exists, with a too-short train day. All P&L is EXPLORATORY.
15. **Incident replay** (review F16; assessment B). The market-data window is built and on. The risk state at the window start is not captured. A forced trigger in a live session was not found.
16. **Kill at every boundary** (Ariel's best practices, section 2). PARTLY: two boundaries and four scripted cases (section 0). Not a kill at each boundary.
17. **Built and off, each waiting for a yes or a run:** live monitor session state, the lot-residual alarm hold, the open-basis term in the plan-against-equity check, the `unwind_no_venue` incident rule, OKX account tiers.

SOR, built and not finished (Design Report, checked in `EMS_SOR_REVIEW.html`):
18. A strategy cannot submit a parent; a session runs one parent from the run configuration.
19. The desk's 10% depth and 10% printed-volume child caps are never supplied to a slice. Margin room, the child ceiling, venue room and (VWAP) 5% of live volume are applied.
20. `retarget` (amend a parent) has no caller on the session path.
21. Purpose and self-trade mode are set only on the parent's children.
22. Not built: a one-leg parent (owner: two-leg only), analytics tables per exchange, size band and tactic, and 40 underlyings.
23. Spot and borrowing are built with no recorded day. OKX spot is not connected.

Off on purpose, after a run or by the owner's word (not defects):
- Tier 2 size curve (record-only in v1_21), Tier 3 price shift (refused in profiles), the market-against-limit hedge split, dynamic and split routing, toxic-flow and dislocation blocking (the monitor only notifies), the stale-quote rule and the funding-horizon switch (6 Dec before and after: keep both off), the replay-clock switch (waits for the fill-parity hour, running on Tokyo).

## 3. Per document

### EMS Note Follow-up (18 Nov)
All 13 areas are built, tested and in v1_20: dust carry (with the aggregate bound), pair close (`arb.close_pairs`, `close_reservation`), session limits A1 to A9, the amend fixes, feed health with its actions, gates and audit, the one session builder, incident capture, the real-order session (testnet and demo hosts only), the testnet amend drill, dislocation episodes (notify-only), the pre-trade estimate (`cost_records`), and the rehearsal rerun.

The 7 remaining steps:
1. Time reference: done. Chrony on the Tokyo host, clock gate PASS on 22 Nov.
2. Simulator aligned to the crossing post-only amend: done.
3. Amend flags: done, true since v1_18.
4. Live paper from the synced host: done. "Then a forced incident trigger on testnet": the forced failure cases ran on three venues (4 Dec); a forced incident-capture trigger in a live session was NOT FOUND. PARTLY.
5. Freeze and pin v1_11 to v1_14: done, 18 Nov.
6. Mainnet stage-0 probes: NOT RUN.
7. Smaller items (30-day estimate store, timing of the core speed-up, test-only dependency pin): NOT FOUND in the core or the results.

### EMS Note Coverage (17 Nov)
116 status marks: 95 built and tested, 13 partly, 7 not built, 1 failed. I took the 95 as written.

The other 21:
- **Closed since (10):** feed-health actions on; the clock findings (the Tokyo host, chrony as the source, the Bybit effective tier read); reduce-only accepted by real orders in one-way mode (testnet and demo); a command that builds a real-order session from a profile; S0 reprice on the target price; the minimum-change rule; the testnet amend drill on the core path; the testnet restart drill (a real kill, three venues); case 2g (accepted as replaced by restart reconciliation); case 2i.
- **Still open (10):** the latency and volatility allowance (0, ASSUMED); the hedge-failure cost and 8-hour holding placeholders; the 10,000 events/s proof (two marks: the failed proof and the tolerance row that depends on it); whether reduce-only orders are exempt from the minimum order value; a fill-probability and incomplete-hedge model; reprice frequency from measured latency and decay; the sampled tail-latency mixture; the timer against event-driven comparison; queue-priority evidence.
- **NOT TRACED (1):** count and uncertainty in every S1 cell.

Its "partly implemented" table of 7: closed since: the pre-trade estimate per order, the live paper against replay comparison, the latency interval list (`causal_intervals`). Still partly: extra feed signals (book-to-trade ratio), time-of-day baselines (limits stay fixed and ASSUMED), taker book risk (depth quality is on; a "maximum safe size now" from the W3 detector is not built). The full timestamp list was not rechecked.

Its parked list of 13: built since: the dislocation classes, the routing alternatives and venue selector, the cost dictionary, a paper session from a synced host. Not built: the eight book-detector scenarios, VPIN, imbalance and depth-collapse detectors. The rest (resilience per level, Cont-Kukanov and Almgren-Chriss with CVaR, extra fill context, skill against luck, the diagnostics page, the final reconciliation table, the USDe fact check) are NOT TRACED.

### EMS Comprehensive Review (18 Nov)
| Finding | Status | Note |
|---|---|---|
| F01 evidence lanes | PARTLY | Labels and lanes exist. Accepted data and full lifecycle economics do not. |
| F02 size envelope and ladder | PARTLY | The stressed-move funding rule is on in v1_20 (190 bps, ASSUMED). The size ladder is replay runs only (desk sizes on 3 Dec). |
| F03 clock and fresh data | ON | Tokyo chrony; a post-move recording. Feed thresholds stay ASSUMED. |
| F04 crossing post-only amend | ON | Simulator aligned, drill PASS, flags true. |
| F05 paired exits and ownership | ON | Close reservation, triggers and maximum hold. The reservation rule was also exercised on testnet (proof 5b reruns 2 and 3), which raised two owner design questions: a late hedge after a non-retryable reject, and an unwind priced from a stale hedge book. |
| F06 dust bounds | ON | Aggregate bound 50 USDT, 300 s age. |
| F07 account risk and fees | PARTLY | Account checks, brackets and the Bybit effective tier are read on testnet. The OKX account tier read is built, OFF. Production fee tiers were never read. |
| F08 dynamic SOR fallback and split | OFF | Built, test profiles only. The fallback is tested and not seen on data. |
| F09 attribution | PARTLY | Chain, opportunity report, pair ledger and mapping are on. The unattributed part of the chain is one term, not split. |
| F10 causal impact claims | PARTLY | Labels say observational. No live calibration. |
| F11 Tier 3 consistency | OFF | Fixes of 30 Nov and 1 Dec done; Tier 3 stays refused. |
| F12 perp probes | NOT DONE | Needs mainnet. |
| F13 caps and budgets | PARTLY | Hedge 15 bps, unwind 15 bps, aggressive unwind 30 bps. All ASSUMED. |
| F14 throughput | PARTLY | Rate budgets on; burst re-measure pending; 40 symbols not built. |
| F15 exit fees, funding, marks | PARTLY | Pair ledger on; settled funding files on some runs; funding horizon off. |
| F16 durability and alerts | PARTLY | Plan store (WAL, synchronous FULL), restart latch and operator reset on. Restart, kill switch, disconnect and reconcile drilled on three venues. Alert sender built, OFF, never delivered. No risk-state checkpoint in an incident. |
| F17 release | PARTLY | Candidate not pinned; no ruling on the 93 failures. |

Gates: G4 (native lifecycle) is met. G2 (time and data), G5 (recovery and risk), G6 (live paper) and G9 (dynamic routing) are partly met. G1 (freeze one candidate), G3 (account truth), G7 (small probes) and G8 (economic and size acceptance) are not met.

G5 in detail, because the first version understated it. The gate asks for session-level restart, disconnect and kill drills; a durable recovery contract; bounded dust and residual; delivered alerts; and an independent close procedure. Drills: done on three venues, except Bybit cancel on disconnect. Durable recovery: on. Dust and residual bounds: on. Delivered alerts: built, off, never delivered. Independent close procedure: NOT FOUND as a command or a script (the drill has its own cleanup step, which is not a procedure for a live session). So G5 stays partly met, and two things remain, not five.

### SOR Architecture Guidance (19 Nov) and the Design Report (6 Dec)
The Design Report counts 35 requirements: 7 proven, 15 run in simulation, 9 built and not wired or never run, 3 not built, 1 differing by owner decision. Two changes since:
- "Every order goes through the risk gate" is not proven as written (`EMS_SOR_REVIEW.html`, C1): it moves to run in simulation.
- VWAP has now run on recorded data (Singapore, 6 Dec: 88.4% filled, EXPLORATORY): it moves to run in simulation.

That gives 6 proven, 17 run in simulation, 8 built and not run, 3 not built, 1 differing. The other 33 were not rechecked one by one. The router step also has a result on the fixed code, with a fixed-pair control: 95.2% filled at -5.25 bps against 95.0% for the fixed pair (EXPLORATORY, v1_22, a 90-minute cut).

### Pasted assessment A (EMS and routing order of 4 Dec)
| Item | Status |
|---|---|
| P0 feed burst | PARTLY: the owner dropped the hard target; no Tokyo idle-host result in the folder |
| P0 EMS01 | OPEN: NOT PROVEN |
| P1 `valid_pair` through the normal factory | CLOSED in code (core 68a0ed1; not rechecked). A three-venue testnet session through that command is not run |
| P1 real fees | OPEN: needs production keys and the OKX entity |
| P1 funding in P&L | OPEN: rerun script written, no result in the folder |
| P1 route cost model | OPEN: 3 of 10 terms, 4 with the funding reader |
| Equity curve | OPEN: the switch exists; the rerun has no result |
| SKIP and NO_ROUTE on a recorded day | OPEN |
| Split hedge beyond 1 SOL | PARTLY: a 735 SOL split arm ran on 3 Dec; a stressed split run is not run |
| Venue fee assumptions | OPEN |
| Stress-fault regression tests | CLOSED: kept in the suite (not rechecked) |

### Pasted assessment B (cost framework v2)
| Item | Status |
|---|---|
| P0 perp fill and queue model | OPEN |
| P0 live calibration programme | OPEN: plan, gates and launch steps written; nothing sent |
| P0 cost-chain decomposition | PARTLY: mapping done; the unattributed term is not split |
| P1 hedge-cost tails | OPEN |
| P1 fresh data | PARTLY |
| P1 gap thresholds | OPEN |
| Tier 2, Tier 3, hedge split, dynamic and split routing, toxic and dislocation blocking | OFF, as the assessment asks |
| Order-milestone latency | ON: `causal_intervals` in v1_20. Replay figures come from the latency model; host figures are testnet |
| Execution-side book-risk signal | PARTLY: depth quality on and read by entry sizing; the W3 detector, VPIN, imbalance and depth collapse not built |
| Incident replay risk state | NOT BUILT |
| Regression failures | OPEN: no ruling found |

## 4. Follow-up checks (user, 6 Dec 18:30 UTC: "check for this why there is no result?", "Compute p95 and p99??")

Read-only checks. No code, test or profile changed. Nothing was started or stopped on a VM.

**Why the Tokyo runs have no result (items 6 and 8).** Nothing failed. Tokyo was at load 10 on 8 CPUs at 18:34 UTC with ten replays running.
- Feed burst: the queued job (`burst_6dec/run_burst_when_idle.sh`, launched 07:24 UTC) starts only when the 1-minute load is below 1.0 at three checks 60 s apart. It is still waiting. It gives up at 07:24 UTC on 7 Dec and writes NOT_IDLE.
- Funding in the dynamic-role P&L: the as-run arm finished at 17:23 UTC, rc 0, after about 10 h on the loaded host. Read on the VM, not yet copied to this repository by its owning session: 134 dynamic-route decisions (equal to step 10), 134 signals, 16 fills, economics gate PASS, funding COMPLETE with 4 settlements booked, day P&L at mids +0.094 USDT, maximum drawdown 1.31 USDT on 3,000 opening capital, 78,979 equity samples (1,729 missing). EXPLORATORY, 1.0 SOL, fees ASSUMED, mechanics only.
- The capital-plan funding arm and both cost-term shadow arms were still running after about 11 h.

**Hedge-cost tail errors (item 11): computed.** From the stored per-order arrays `cost/t1/march_2024-03-13..15.npz` (HOLDOUT) and `03-08..12` (SELECT), error = predicted minus realised cost in bps. Check: the HOLDOUT mean absolute error reproduces the published 0.3702 (212,399 rows). No fit and no choice was made from these numbers.

| Window | Prediction | MAE | abs p50 | abs p95 | abs p99 | abs p99.9 | max | signed p1 | signed p99 |
|---|---|---|---|---|---|---|---|---|---|
| HOLDOUT 03-13..15 | displayed book (Tier 1) | 0.370 | 0.121 | 1.559 | 3.100 | 7.106 | 21.12 | -2.491 | +2.240 |
| HOLDOUT 03-13..15 | measured survival | 0.372 | 0.122 | 1.560 | 3.098 | 7.100 | 21.10 | -2.485 | +2.248 |
| SELECT 03-08..12 | displayed book (Tier 1) | 0.291 | 0.076 | 1.262 | 2.633 | 6.394 | 69.71 | -2.052 | +1.901 |

A negative signed error means the realised cost was above the prediction. By size (HOLDOUT, share of the displayed depth within 10 bps): p95 1.68 / 1.67 / 1.56 / 1.45 / 1.43 and p99 3.14 / 3.21 / 3.11 / 3.01 / 3.00 bps at 5 / 10 / 25 / 50 / 100%.

Labels, as for the 0.37 figure: EXPLORATORY, PROXY. Hypothetical market-style orders on Bybit every 1 s, March 2024, 00:00-02:00 UTC only; the target is a walk of the same feed 0.1 s later; no fees; not hedges after maker fills. The numbers were computed with a one-off read of the arrays; the analysis code does not write them yet.

**Data (items 7, 12, 13, 14).** One accepted day exists (3 Dec; `client_proof/data_checks/RECORDING_QUALITY_TABLE.md`). No recorder was running on Tokyo at 18:34 UTC, and the disk had 11 GB free against about 10 GB for a three-venue day. EMS01, the fresh-data reruns, the gap threshold and the walk-forward all wait on more accepted days, not on code.

## Reuse note
- EXISTS: `out/integration/OPEN_ITEMS_29NOV_6DEC.md` (the open-items list by order) and `w12_phase3/REVIEW_VS_EMS_DOCS_21NOV.md` (the 21 Nov check against the review). Neither counts by document, and both belong to other sessions.
- CHANGE: this file, rewritten after the second pass, and three rows of `EMS_SOR_REVIEW.html` (alerts, kill at every boundary, reconcile). None to any source, test or profile.
- NEW: none.

## Added in this order
New files: none in the second pass (`STATUS_AGAINST_DOCS_6DEC.md` was added in the first). New classes: none. New functions: none.
