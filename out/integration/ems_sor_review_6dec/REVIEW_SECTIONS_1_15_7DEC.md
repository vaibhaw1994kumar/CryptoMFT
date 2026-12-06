# EMS and SOR comprehensive review (18 Nov), sections 1 to 15: requirement by requirement (7 Dec 2026)

Question (user, 7 Dec): "From 1 to 15, go in depth of the entire document, is every issue satisfied? Every requirement fully fulfilled?"

**Answer: no.** Of 86 requirements in sections 1 to 15: 31 MET, 30 PARTLY, 3 OFF, 20 NOT MET, 2 NOT CHECKED.

Read at core 0eb23ac / outer 5ab5ee9. Candidate = `perp_perp_maker_taker_v1_20`. This is a reading of the review, the code, the profile and results files. No run was made for it, except that I read real rows of today's v1_20 3-hour run.

Status words: **MET** = built, tested and on in the candidate (simulation or testnet; never mainnet). **PARTLY** = one part done. **OFF** = built, not in the candidate. **NOT MET**. **NOT CHECKED** = I could not settle it.
Basis column: T = checked against code, profile or run output today. S = taken from the 6 Dec status file, not rechecked.

## Count by section

| Section | MET | PARTLY | OFF | NOT MET | NOT CHECKED |
|---|---|---|---|---|---|
| 1. Decision and scope | 0 | 0 | 0 | 1 | 0 |
| 2. Economic benchmark and complete pair lifecycle | 2 | 4 | 0 | 1 | 0 |
| 3. Cost attribution that reconciles | 6 | 1 | 0 | 0 | 1 |
| 4. Markouts, adverse selection and opportunity cost | 3 | 2 | 0 | 1 | 0 |
| 5. Tier 1: book walk, liquidity survival and holes | 3 | 0 | 0 | 3 | 0 |
| 6. Tier 2 and Tier 3 | 1 | 2 | 1 | 0 | 0 |
| 7. Calibration programme | 0 | 3 | 0 | 3 | 0 |
| 8. Quote policy, hedge timing and IOC caps | 1 | 3 | 0 | 1 | 1 |
| 9. OMS and amend semantics | 2 | 0 | 0 | 2 | 0 |
| 10. Pair closing and inventory ownership | 4 | 1 | 0 | 1 | 0 |
| 11. Residuals, dust, kill behaviour and emergency routing | 2 | 3 | 2 | 0 | 0 |
| 12. Time integrity, feed protection, new market regime | 2 | 2 | 0 | 2 | 0 |
| 13. Risk limits, fees, margin and rate capacity | 0 | 5 | 0 | 1 | 0 |
| 14. What the SOR should optimise | 3 | 2 | 0 | 1 | 0 |
| 15. Router modes, capital placement and capacity | 2 | 2 | 0 | 3 | 0 |
| **Total** | **31** | **30** | **3** | **20** | **2** |

Basis: 60 rows checked today, 25 taken from the 6 Dec status, 1 not found.

## Corrections against the 6 Dec status file

- **F05 (section 10).** It said "Close reservation, triggers and maximum hold: ON". Only the edge trigger is on. The time stop, the funding trigger, the end-of-session trigger and the maximum pair hold are built and inert, so a pair whose close quote never fills has no other close path. F05 is PARTLY, not ON.
- **Route cost (section 14).** A real route record from today's run evaluates 3 of 10 cost terms. The 6 Dec file said so in its open list; my summary on 7 Dec ("scored on 11 cost terms") overstated it.
- **F09 and F16.** Closed further since 6 Dec: the chain's catch-all term is split (core 0eb23ac), and the incident capture keeps the risk state, on in v1_20 to v1_22 since 7 Dec.

## 1. Decision and scope

| Requirement | Status | Evidence | Basis |
|---|---|---|---|
| Next milestone: a frozen, time-synchronised, fully reconciled calibration pilot, after the operational gates close | NOT MET | v1_20 is the candidate, not frozen and not pinned (`GATES.md`). No mainnet pilot: no transport accepts a mainnet host. | T |

## 2. Economic benchmark and complete pair lifecycle

| Requirement | Status | Evidence | Basis |
|---|---|---|---|
| Closed-pair P&L from the actual entry and exit prices, all four fill fees, funding at settlement | MET | Pair ledger (`metrics.py:1324-1337`): entry and close fees observed, funding booked by the core FundingEngine from settled-rate files when a run is given them. Simulation only. | T |
| Three separate valuations: trading economics, risk and liquidation on each venue's own mark, financial reconciliation | PARTLY | Trading economics (pair ledger) and reconciliation (`economic_reconciliation.json`) exist. Risk on the venue's own mark exists only in a live session; a replay marks from the book mid and uses ASSUMED tiers. | T |
| F15: a book mid must not stand in for venue marks or for executable closeout | PARTLY | Open pairs are valued at the executable walk of the end book, UNKNOWN when the book is stale. Replay marks are still mids (`mark_from_mid`, replay only). | T |
| F15 fix: missing values stay unknown, never zero | MET | Closeout UNKNOWN; `mark_missing` list in the reconciliation; a missing margin price pauses new risk at once. | T |
| The experiment cannot silently cross a funding event | PARTLY | No NEW quote within 30 s of a funding time. An open position does cross it; the settlement is booked when a rate file is given. March 2024 has no funding file. | T |
| Replace the 8-hour holding assumption and the 30 s blackout by the planned holding time and each instrument's funding calendar | NOT MET | `funding_expected_holding_s 28800` and `funding_window_s 30` are still ASSUMED. The funding-horizon switch was measured on 6 Dec and left off. The funding interval is instrument metadata (`contract_master.py`). | T |
| Book real funding credits; report how much the conservative rule suppresses trading and whether it biases routes | PARTLY | Credits are booked; `floor_zero` applies to entry permission only. `funding_counterfactual` records the suppressed decisions. The bias on route comparison is not reported. | T |

## 3. Cost attribution that reconciles

| Requirement | Status | Evidence | Basis |
|---|---|---|---|
| The accounting identity with reference marks at maker execution, local receipt and hedge arrival | MET | `CHAIN_TERMS` (9 terms, `metrics.py:757`) include notification/processing drift, routing drift and execution walk. The residual row closes to about 1e-9. | T |
| A quantity-weighted chain per hedge child | MET | The chain is built per hedge child. | T |
| An unobserved arrival is labelled estimated | MET | Each row carries a basis label (OBSERVED or ESTIMATED). | T |
| Net reconciliation: actual minus expected fees and funding on the same horizon | MET | `fee_diff_bps` and `funding_bps` are chain terms. | T |
| Partial or failed hedges get separate realised, outstanding and marked-residual terms | PARTLY | The chain skips a row that is not fully hedged and counts it as excluded. The pair ledger carries those pairs; the chain does not split them. | T |
| F09: two reports, a data dictionary, an explicit unexplained residual | MET | Chain plus opportunity report; `docs/metric_dictionary.md`; since 7 Dec the catch-all term is split into four parts with `quote_price_unattributed_bps` (core 0eb23ac). Checked on 91 simulated rows only. | T |
| No second subtraction of the book walk when the reference already uses the hedge VWAP | MET | The route cost has no separate impact term for the hedge venue; the signal row shows `hedge_walk_bps` once. | T |
| Confirm the 8.15 against 3.83 bps figures use the same weights, notional, fees and horizon | NOT CHECKED | Not rechecked. I found no file that redoes that comparison. | N |

## 4. Markouts, adverse selection and opportunity cost

| Requirement | Status | Evidence | Basis |
|---|---|---|---|
| Markout definition whose two parts sum exactly, fee apart | MET | `markout_bps` and the decomposed markouts. Not re-derived today. | S |
| Maker-venue markout, hedge-venue move, combined pair P&L, and the horizon start stated | MET | `hedge_completion_markouts` gives both legs and the completion time; the timestamp basis is written per venue. | T |
| Horizons 50, 100, 250, 500 ms, 1, 5, 30 s and hedge completion, with no false precision | MET | `markout_horizons_s` in v1_20; `markout_support` drops a horizon the book spacing cannot support. | T |
| The five groups of required cuts | PARTLY | Side, venue, entry against close and hedge completion are there. I found no cut by fee tier, volatility, flow or liquidity regime, and no forecast-calibration or tail table. Not every cut was checked. | T |
| F12: keep every signal, rejected quote, cancel and expiry; net P&L per parent; fill probability; capital occupancy | PARTLY | Opportunity report and quote record keep them, and a cancel is not treated as a fill. The signal row itself says no fill-probability model is used. | T |
| Compare policies by a full rerun, with day-clustered uncertainty and the number of independent days | NOT MET | Reruns are done per switch. There is one accepted recorded day, so no day-clustered uncertainty. | T |

## 5. Tier 1: book walk, liquidity survival and holes

| Requirement | Status | Evidence | Basis |
|---|---|---|---|
| Both the executable VWAP and the worst marginal price; the marginal price forms the limit | MET | `execution.hedge.cap size_aware` (the level the size reaches) and `arb.entry_hedge_price vwap`. | T |
| Subtract own liquidity; hold a reservation across competing intents | NOT MET | Every sizing record says `own_unrefilled_netted: false`. The own-take rule is built and off in v1_20. | T |
| Correct sequencing, RPI handling, resynchronisation after a broken chain | MET | Core book gate and `rpi_flag_any_case`. Taken from the 6 Dec status. | S |
| F10: a causal distribution of arrival depth from past data and measured latency, frozen, with conservative quantiles and a raw baseline | NOT MET | What trades is the raw book times `depth_utilisation 0.5` (ASSUMED). The survival range is built, off, with assumed 0.8 and 1.2. The March 2024 proxy study found survival adds nothing (MAE 0.370 against 0.372 bps), which is the evidence the review asks for, on old data. | T |
| Cancellation activity compared on matched bands with confidence intervals by day | NOT MET | Flicker ratios are measured on one capture; not matched, no intervals. | S |
| Hole policy: defined gap, data faults first, a hole inside the size cuts a new quote, an approved path after a fill | MET | `arb.hole_policy size_to_gap`, 1 s persistence, `FEED_FAULT` never read as a cliff; after a fill the retry, unwind and no-venue alarm path. The gap threshold itself is ASSUMED. | T |

## 6. Tier 2 and Tier 3

| Requirement | Status | Evidence | Basis |
|---|---|---|---|
| Units, label and dependent variable of the fitted curve are fixed | MET | Form (b), peak mid move, stated in the v1_21 profile and the Part C results. | T |
| Label the regressions observational; controls, shrinkage, uncertainty ranges | PARTLY | Labelled EXPLORATORY PROXY, observational, never checked against own fills. Controls and ranges not rechecked. | S |
| F11: an incremental market response validated on round trips and overlapping orders, or else cost overlays and stressed bands | OFF | Tier 3 stays refused in profiles, so the review's fallback applies: cost overlays only. | S |
| Separate fits; continuity where Tier 1 hands over to Tier 2; no double counting | PARTLY | Continuity fix committed 2 Dec. Tier 2 is record-only in v1_21, so nothing is charged twice, and nothing is charged at all. | S |

## 7. Calibration programme

| Requirement | Status | Evidence | Basis |
|---|---|---|---|
| A. Fresh observation from the production location, normal and stressed | PARTLY | One accepted three-venue day (3 Dec, Tokyo). The recorder stalled at each rotation that day. No recorder is running; the Tokyo disk has room for about one more day. | S |
| B. Exchange mechanics drills on testnet | PARTLY | Ten forced cases on three venues on 4 Dec, all PASS except Bybit cancel on disconnect, which the venue blocks for this account. A private-stream interruption drill was not found. | S |
| C. Small mainnet probes | NOT MET | Not run. Needs the owner's go, a cost cap and mainnet keys. | S |
| D. Walk-forward economics on untouched days | NOT MET | One accepted day; no train, selection and holdout split. | S |
| E. Size ladder | PARTLY | Replay runs only (desk sizes on 3 Dec, EXPLORATORY). | S |
| Hedge-failure probability, loss and delay calibrated jointly | NOT MET | `p_fail 0.07` and `loss_fail_bps 7.8` are placeholders; the signal row labels both ASSUMED. | T |

## 8. Quote policy, hedge timing and IOC caps

| Requirement | Status | Evidence | Basis |
|---|---|---|---|
| Stale quotes: recompute on every causal change, withdraw on a violated entry rule, urgent cancels outside churn delays | MET | `arb.quote_withdraw` runs on every book update; cancels have the whole rate window. | T |
| Fit the 1.5 bp hysteresis, 1 bp band, 1 s interval, 1 s no-requote and 15 s age | NOT MET | All five are ASSUMED; the reprice source is labelled ILLUSTRATIVE_NOT_FITTED. | T |
| Hedge cap allowance from measured delay, size and regime; tick grid and rounding that never loosens; refuse an entry whose hedge cannot fit | PARTLY | 5 bps floor and 15 bps bound are ASSUMED and `vol_k` is 0. The entry is refused when the hedge side is short (`refuse_short`). The rounding direction was not checked. | T |
| F13: separate entry, hedge and emergency budgets, a residual deadline, bounded escalation, query before replace, latched alarm | PARTLY | Built and on: 15 bps hedge, 2 retries, 15 bps unwind three times, 30 bps aggressive unwind, hold at 5 s, kill at 30 s, query before replace, no-venue alarm, restart latch. Every number is ASSUMED. | T |
| At larger sizes compare sweep, capped chunks and a bounded schedule on residual-risk tails | PARTLY | `hedge_schedule_study.py` and the desk reruns (router 95.2% filled, VWAP 88.4%), EXPLORATORY, test profile. | S |
| The hedge clock starts at the maker execution, including the notification delay | NOT CHECKED | The residual clock starts at the timestamp of the event that opens the residual (`oms.py:1295`). I did not confirm whether that is exchange time or local receipt. | T |

## 9. OMS and amend semantics

| Requirement | Status | Evidence | Basis |
|---|---|---|---|
| F04: crossing post-only amend modelled per venue, simulator aligned, drill repeated, evidence pinned | MET | Simulator aligned, testnet drill PASS, flags true since v1_18, v1_18 pinned. Testnet only. | S |
| The seven invariants (monotonic fills, one booking per execution, worst-case reservation, amend quantity, lineage, reservation release, no duplicate fees) | MET | Unit and scenario tests; the suite of 99 files passes apart from a timing test. Not re-read one by one. | S |
| A venue and product conformance matrix, OKX included before it is added | NOT MET | No such document in `docs/` or the results. OKX drills exist as separate results files. | T |
| Reduce-only minimum-notional exemption established per venue and product | NOT MET | Open since the coverage note: seen once on Binance testnet only. | S |

## 10. Pair closing and inventory ownership

| Requirement | Status | Evidence | Basis |
|---|---|---|---|
| F05: tagged entry and exit pairs, closable quantity reserved per venue, closing child capped, reduce-only only where it reduces | MET | `arb.close_pairs reduce_only_quote` with `close_reservation` on in v1_20. | T |
| The six exit cases shown (partial then partial or failed hedge close, concurrent exit, late entry fill, restart, manual close) | MET | `test_core_hedge_scenarios.py` cases 1 to 6, scripted venues. Two owner design questions from the testnet reruns stay open: a late hedge after a non-retryable reject, and an unwind priced from a stale hedge book. | T |
| Close triggers defined, with a maximum holding time and an alternative close path when the quote never fills | NOT MET | `close_triggers: [edge]` only. Time stop, funding and end-of-session triggers are built and inert; `max_pair_hold_s` is read by none. A close quote resting 60 s is reported, nothing else. The 6 Dec status called this ON; that was wrong. | T |
| Terminal inventory at conservative executable closeout, reported apart | MET | Pair ledger: `closeout_vs_end_mid_usdt` reported, not in the total. | T |
| The candidate states that pair close is on and which fallback closes risk | PARTLY | Pair close is on and stated. The only fallback is the breaker or kill-switch flatten. | T |
| Virtual pair ledgers reconciled to venue positions | MET | `pair_ledger` on; one strategy, one symbol. | S |

## 11. Residuals, dust, kill behaviour and emergency routing

| Requirement | Status | Evidence | Basis |
|---|---|---|---|
| F06: dust bounded by venue, symbol, direction, base, USDT and age, plus an aggregate cap that stops new risk | PARTLY | Aggregate 50 USDT per direction stops new risk. The 300 s age only raises an event. Both are ASSUMED placeholders. | T |
| Carry state and age survive a restart and session-end reporting | MET | Persisted as `DUST_ADJUST` plan events and replayed on restart (`oms.py:4936`). | T |
| Dust stays in delta, P&L, margin and the unhedged-risk budget | PARTLY | It is a ledger position, so P&L sees it. Margin and the breaker exemption were not traced today. | T |
| Hedge remainder = target minus confirmed minus outstanding, atomic, summed across venues in a split | OFF | `settle_split_hedge` does this; split hedging is test profile only. | T |
| Kill switch: late fills still hedged, cancels and reconciliation never held, exchange limits still respected | MET | `late_fill_after_close reopen`; risk-reducing requests are queued with priority inside the full rate window, never sent beyond it (`rate_limits.py`). | T |
| Unhealthy data: trusted emergency price source, bands, when a human must act | PARTLY | Hedges are never held by feed health. No emergency price source is defined; pricing an unwind from a stale hedge book is an open owner question. | S |
| F08: fall back to the fixed pair only when it passes every check; same-venue hedge refused | OFF | `route_fallback` and `hedge_order_problems` are built and tested, dynamic routing is off, and no recorded day has produced the case (EMS01 not proven). | T |

## 12. Time integrity, feed protection, new market regime

| Requirement | Status | Evidence | Basis |
|---|---|---|---|
| Feed actions: degraded blocks quotes, unsafe cancels and pauses, own lag blocks entries, risk reduction never held | MET | `feed_health.actions` in v1_20. | T |
| F03: offset and uncertainty budgeted apart, chrony on the production host, monotonic intervals, step detection | MET | `clock_offset` block; Tokyo clock gate PASS on 22 Nov. The 5 ms offset limit is ASSUMED (owner to set). | T |
| Tolerance derived from the shortest horizon; a drift budget for the 900 s freshness cap | NOT MET | 5 ms and 900 s are as first given. | T |
| Re-measure after Bybit's move: latency, lead-lag, queue behaviour, arrival depth | PARTLY | Feed latency measured on Tokyo (5.00 and 3.31 ms). Order entry and cancel are 5 ms ASSUMED, not measured on mainnet. The move table and queue fits are still March 2024. | T |
| Health thresholds calibrated per stream; a relative detector with an absolute ceiling; frozen baselines | NOT MET | The profile says every threshold is ASSUMED. No relative detector on feed health. | T |
| Private stream health tracked apart; alerts de-duplicated with live status and escalation | PARTLY | Private streams built and passed on testnet, off in the session as of 23 Nov (not rechecked). Alerts built, off, never delivered; no acknowledgement or escalation. | S |

## 13. Risk limits, fees, margin and rate capacity

| Requirement | Status | Evidence | Basis |
|---|---|---|---|
| F07: effective account rules read; fee and risk-tier snapshots kept apart | PARTLY | Read on testnet and demo. Production tiers and fees were never read. OKX account tiers built, off. | S |
| A precise denominator for the free-margin test and the resulting maximum gross exposure | PARTLY | Denominator is the hard-cap initial margin; entries need each venue to fund the cap, every resting quote and the exit at a 190 bps move. 190 is ASSUMED. | T |
| Loss stop in absolute USDT, drawdown and per venue, with reset, timezone and a persistent latch | NOT MET | Still -5 USDT per SOL of clip. Reset at 00:00 UTC and the restart latch exist. | T |
| Missing mark: stop new exposure at once, then a stale-valuation policy | PARTLY | A missing margin price pauses new risk at once and kills after 60 s. No separate stale-valuation policy found. | T |
| F14: budgets per account, connection and IP; reserved emergency capacity; an aggregate burst test with queue age and p99 | PARTLY | Priority tiers with reserved capacity are on. Burst measured on the Mac only; the Tokyo idle-host run has no result. 40 symbols not built. | S |
| Fees refreshed under versioning and reconciled to fills; a fee change never blocks emergency hedging | PARTLY | Checked once at start-up (a mismatch refuses the start). Fill-fee reconciliation is partial. No refresh during a session. | S |

## 14. What the SOR should optimise

| Requirement | Status | Evidence | Basis |
|---|---|---|---|
| Candidate eligibility before scoring | PARTLY | Nine checks, run in shadow in the candidate. In a replay three have no reader (account, position mode, margin reserved) and are passed and listed. | T |
| Objective: all-in cost plus a residual-risk penalty with a tail measure | NOT MET | Ten cost terms are named. A real route record from today's v1_20 run evaluates three (two fees and the book walk); seven are not evaluable: adverse move, missed hedge, latency drift, funding, capital, tail risk, residual risk. | T |
| The hedge deadline is a constraint, not a cost | MET | Residual clock and `sor.parent_hedge_deadline_s`. | T |
| Revalidate at fill time, reserve quantity and margin atomically, record scores, reasons, versions and as-of inputs | PARTLY | Route records with inputs, versions and a hash chain are on (shadow). Atomic multi-venue reservation exists in the test profile only. | T |
| State the time-in-force; prefer a capped IOC with the remainder lifecycle | MET | Hedge is `IOC_CAPPED`; `hedge_order_problems` checks type and time-in-force. | T |
| Shadow decisions labelled as counterfactual; any learning versioned and causal | MET | Every shadow record says COUNTERFACTUAL. No online learning exists. | T |

## 15. Router modes, capital placement and capacity

| Requirement | Status | Evidence | Basis |
|---|---|---|---|
| Mode 1 (fixed pair): operational gates closed; actual fee, latency and fill behaviour measured; paired exits complete | NOT MET | Paired exits work in simulation and on testnet. Nothing is measured on mainnet. | S |
| Mode 2 (choose hedge venue): report-only alternatives first | MET | `execution.routing {mode: shadow}`. | T |
| Modes 3 and 4: full lifecycle comparison, shared parent residual, correlated-failure tests, validated benefit | NOT MET | Built, test profile only. With two venues the reverse route costs 3.2 bps against 2.7, so the fixed pair wins on fees alone. No validated benefit. | T |
| Parent size tested against conservative executable depth under latency and cap; slicing respects the deadline | PARTLY | Desk-size replays on 3 Dec, EXPLORATORY. | S |
| F02: a per-symbol envelope with every cell marked assumed, measured or approved | PARTLY | The stressed-move rule is on. I did not open the envelope table today. | S |
| Capital placed on each venue first; entry stops when either venue cannot fund a stressed fill and exit | MET | The margin rule above, with no transfer assumed. 190 bps is ASSUMED. | T |
| Capacity stated as the minimum over maker demand, adverse selection, hedge cost, exit liquidity, capital, model decay, margin and system | NOT MET | No capacity statement beyond the research sample. | S |

## Not covered

Sections 16 to 21 (validation lanes, reproducibility and restart, the nine release gates, the finding register, the fifteen questions, the fee check) were not asked for. The gates and findings F16 and F17 are in `STATUS_AGAINST_DOCS_6DEC.md`.

## Added in this order

- New files: this results file. No source file.
- New classes: none.
- New functions: none.
