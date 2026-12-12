# Strategy contract — cross-venue perpetual arb (`perp_perp_maker_taker_v1`)

Canonical. Written 2026-11-01. `docs/strategy_contract_maker_taker.md` is superseded by this file. Where a report disagrees with
this document or with `tests/test_edge_dispatch_acceptance.py` / `tests/test_perp_arb_legs.py`, the report is wrong.

## 0. What the code computed before this contract (STEP 0 findings, 2026-11-01)

| where | expression | sides / reference | fees | markout |
|---|---|---|---|---|
| `arb_strategy.py` taker/taker (old line 437) | `(sell_bid − buy_ask) / buy_ask × 1e4` | sell venue best bid, buy venue best ask, top of book only; ref = buy venue ask | both taker fees + safety buffer | no |
| `arb_strategy.py` maker bid (old line 519) | `(hedge_bid − max_bid) / max_bid × 1e4`, `max_bid = hedge_bid × (1 − required)` | taker venue best bid now; ref = our maker price | maker + taker + buffer | no |
| `arb_strategy.py` maker ask (added 2026-11-01) | `(min_ask − hedge_ask) / hedge_ask × 1e4` | taker venue best ask now; ref = hedge price | maker + taker + buffer | no |
| `backtester.py` realised edge (line ~928) | `(sell_vwap − buy_vwap) / buy_vwap × 1e4` on matched qty | actual fills | separate (`fees_paid`) | no |
| live `crypto_stat_arb/strategy.py` | `(sell_best_bid − buy_best_ask) / buy_best_ask × 1e4 − taker fees` | top of book; ref = buy ask | taker fees | no |
| `backtester_design_report.html` (document only) | `(ask_B − bid_A) / mid × 1e4 − fees`, "minus adverse selection" | **not in any code**; the venue orientation in the doc is reversed and no code subtracts adverse selection from P&L | | |

Depth entered the old code only through the quantity cap (`_tradeable_depth`: depth within `max_walk_bps`), never through the
price. The quantity-weighted edge over the levels a size consumes did not exist.

## 1. Product and instruments

USDT linear perpetuals on Bybit (`linear`) and Binance (USDⓈ-M), same instrument on both venues. The Jan-2022 replay data is
that product on both legs (integer contract quantities and 0.001 ticks on Binance; sub-0.01 ticks on Bybit). Fee presets are
the perpetual ones on both legs.

## 2. One edge function (`src/new_backtest/edge.py`)

* **taker/taker:** `taker_taker_edge_bps(buy_book, sell_book, size, buy_fee_bps, sell_fee_bps)` = `1e4 × (vwap_bid_sell(size)
  − vwap_ask_buy(size)) / ref − fees`, VWAP over the levels the size consumes on each book; `insufficient_depth` when either
  book cannot fill the size. **ref = the buy venue's mid at decision time** (documented in the docstring; the two directions are
  evaluated as two explicit calls, never by a sign trick).
* **maker/taker (conditional):** `maker_taker_expected_edge_bps(q, side, hedge_book_now, size, ...)` =
  `E[hedge executable price at hedge time | maker filled] − q` (in bps of ref) `− maker_fee − taker_fee − E[hedge slippage]
  − funding/holding − p_fail × loss_fail`. The expected hedge price is the hedge touch now moved by the conditional hedge-move
  estimate (`expected_hedge_move_bps_bid/ask`), which comes from the replay's own `legging_report.hedge_exec_move_bps` (quote-time hedge touch → executed hedge VWAP, conditional on a fill, by side: the touch move up to the fill plus the flight move and slippage; `hedge_move_bps` reports the touch-only part) — i.e. the hedge venue
  price move between quote time and fill time, conditional on a fill, by side) — never from assuming the current opposite quote
  is locked. `p_fail` and `loss_fail_bps` default to the hedge-failure study values (7%, 7.8 bps) and are parameters. **`p_fail` is a PLACEHOLDER,
  not a measured rate**: a replay with no injected failures cannot measure a production hedge-failure rate (the zero failures
  seen there are only the simulator's own depth misses). Every result that uses it carries `p_fail_status =
  PLACEHOLDER_NOT_MEASURED`; sensitivity at 0.02 / 0.05 / 0.07 / 0.10 is reported in `perp_mechanics_report.html`.
* Every signal logs both the **naive** edge (current opposite quote locked) and the **conditional** edge; the gate under
  `perp_perp_maker_taker_v1` uses the conditional one.
* `legacy_v0` keeps the old expressions (moved into `edge.py` as `legacy_*` functions, bit-identical) so earlier results can be
  reproduced. No module other than `edge.py` computes an edge.

## 3. Dispatch (`ArbConfig.dispatch_mode`)

| mode | what is sent on the signal | hedge | exposure it creates | used by |
|---|---|---|---|---|
| `fill_triggered` (**canonical**) | the passive leg only | sent in `_on_fill` when the maker fill is confirmed, **for the confirmed filled quantity, partial fills included** | legging: the hedge venue moves between fill and hedge (measured in `legging_report`) | every report produced to date (both HTML reports now say so; the earlier "simultaneously hits the book" sentence was a documentation error) |
| `simultaneous` | passive leg and the full-size hedge together | none later | an **orphan hedge** when the maker never fills (or fills partially): the un-matched hedge quantity is reported (`orphan_hedges`, `orphan_qty`) and unwound by the residual policy | no report; available for comparison only |

`taker_taker` always sends both legs at the same instant (independent latency draws); that is a different strategy, not a
dispatch mode of maker/taker.

Pending hedge, retries, rejects, timeouts, residual (all in `backtester.py` / `hedge_faults.py`):

* a hedge is **pending** from its send until it lands (`entry_delay` + any injected delay); a second maker fill while a hedge
  is pending sends a second hedge for the second quantity — hedges are per confirmed fill, never netted against each other;
* a hedge that **misses** (book moved beyond `max_walk_bps`) or is **rejected** (injected) is a hedge failure: `response`
  decides — `legacy`: instant flatten at the touch (charged to `unhedged_loss`); `retry`: resend up to `max_retries` with
  `retry_delay_s`; `unwind`: trade the maker fill back on the maker venue as a real order; `carry`: keep the residual as
  inventory (reported as `residual_qty`, never silently as P&L);
* a maker order that reaches `maker_max_age_s` is cancelled; a fill that lands before the cancel takes effect is hedged;
* a signal resolves when every leg has filled or missed and the maker order is no longer resting; any imbalance at that point
  is residual inventory handled as above;
* timestamps recorded per signal: maker first/last fill, hedge first send, hedge last fill, hedge quantity, the hedge venue's
  executable price at quote time and at fill time (`legging_report.rows`), together with the executed hedge VWAP, from which `legging_s`, `hedge_move_bps` (touch at quote → touch at fill) and `hedge_exec_move_bps` (touch at quote → executed VWAP) are
  reported with mean / p10 / p50 / p90.

Any code path that sends a hedge before the maker fill runs **only** under `dispatch_mode="simultaneous"`. The live engine
`trading_platform_poc/opportunity.py` now carries the same distinction explicitly: `OpportunityRequest.dispatch_mode` is
`DispatchMode.CONCURRENT` (every leg at once — the `taker_taker` contract) or `DispatchMode.FILL_TRIGGERED` (Method A: the leg
flagged `LegRequest.maker=True` is dispatched alone; the hedge legs are persisted and dispatched only after the maker leg
reaches its fill deadline or a terminal state, sized to the confirmed filled quantity, partial fills included; if the maker
never fills the hedge legs are `BLOCKED` and never transmitted; `OpportunityResult.legging` carries the maker-fill and
hedge-dispatch timestamps). A request that marks a maker leg under `CONCURRENT` is refused at construction, so Method B
cannot be run by accident. Limitation of this first version: the hedge is sent once, after the maker leg's fill window, not
after each partial fill inside the window. The live `CrossVenueSpreadStrategy` still emits taker/taker opportunities only; a
maker/taker opportunity must be built explicitly with `maker=True` and `FILL_TRIGGERED` before `maker_taker` goes live.

## 4. P&L accounting

* The cash/inventory ledger is the only P&L: `ending_equity = Σ cash + Σ base × mark`, where every venue's mark is its mid at
  the COMMON timestamp — the last time all venues had data (`valuation.py`; R11). Marking each venue at its own last mid
  (`last_mark_equity`, reported as a diagnostic, selectable with `ArbBacktestConfig.valuation="last_mark"`) overstates a hedged
  pair whenever one feed stops early and is NOT a P&L figure. `realized_pnl = gross_pnl − fees_paid − unhedged_loss −
  funding_paid` is an attribution. Markouts (`markout_summary`) and adverse-selection figures are diagnostics; they are never
  subtracted from P&L (pinned by `test_perp_arb_legs.AccountingTests`).
* Fees are charged once per execution, on the fill (`Fill.fee`), including a liquidation's fee (taker fee + liquidation fee on
  that fill). `fees_paid` is the sum of every fill's fee; `margin_report.liquidation_fees` shows the liquidation part;
  `funding_paid` is separate.
* **Equity bridge** (checked at the end of every run, tolerance `1e-6` USDT scaled by traded notional): cash rebuilt from the
  trade log (fills and fees) + funding + transfers must equal the ledger cash, and `ending_equity` must equal that cash plus
  the open position marked at ONE common timestamp, which the bridge computes itself from the recorded marks (so a
  last-mark figure fails the bridge on days such as SOL 2022-01-05). A mismatch raises `EquityBridgeError` (or warns under
  `equity_bridge="warn"`). The check is skipped and flagged when the trade log was truncated (`max_trade_log`).

## 4b. Timing model (WP3, `src/new_backtest/timing.py`, opt-in via `ArbBacktestConfig.timing`)

* Six timelines per venue, each its own seeded stream: entry (decision → venue arrival), ack_report, fill_report (match →
  the strategy learns → hedge dispatch), cancel (request → venue), cancel_report, feed (public data delay). No ack
  round-trip is charged twice: with `timing` set the passive leg's arrival comes from the entry timeline only.
* The strategy learns of a maker fill at max(receipt of the public event that revealed it, exchange time on the host clock +
  fill_report): never before the simulator itself can know.
* Clock: raw `exchange_ts` / `local_ts` are kept; the host offset is a MEASURED input (`ClockConfig`, with uncertainty and
  source tag) — the aligner never learns it from the data. Per-venue delivery delay stays in the data.
* Timer wheel: funding settlements, maker lifetimes (request and effective cancel) and in-flight arrivals fire at their own
  times between market events. Equal-time policy: `market_first` (v1: an event stamped exactly at a cancel's effective time
  is applied first) or `cancel_first` (legacy tie rule). A timer-fired cancel is never deferred.
* Dead-feed detection per venue on ABSOLUTE age: valid / stale (> max_book_age_s) / dead (> dead_feed_s); a dead venue or
  all venues stale blocks entry.
* Two books per venue: the venue-truth book (exchange time; taker arrivals execute against it, post-only is checked on it
  at arrival when the look-ahead window covers that time) and the strategy view (receive time; the only book the strategy
  reads). Counters in `timing_report`.

## 4c. Market data and fill model (WP4)

* Trades de-duplicate by native id when the record carries one, by content key otherwise (legacy). Native fields stay in
  the payload. Raw and aggregated prints are never mixed as independent volume.
* Book states: invalid (no snapshot yet) → valid → recovering (sequence gap: Binance U/u/pu, Bybit seq) → valid (next
  snapshot); stale by age. With `enforce_book_state` no signal and no taker execution uses a non-valid book. Captured depth
  per side is recorded at every snapshot.
* Absent level (`MakerConfig.unknown_queue_model="depth_aware"`): inside the captured depth → queue 0 (legitimately
  empty); outside → UNKNOWN queue (floor or calibrated lognormal) and the order is flagged `queue_unknown`. Legacy: the
  `min_queue_ahead` floor on every absent level.
* Level-creator rule (opt-in `level_creator_trade_only`): the order that created its level fills by public trades only.
* One print fills own orders once in total; the same execution published as trade and depth decrease is charged once,
  whichever arrives first (pinned by `tests/test_wp4_market_data.py`).
* The Jan-2022 SOL files carry no trade ids and no sequence numbers: on that data every id-based path is inert and the
  content-key rule applies.

## 4d. Funding, margin and ledger (WP5)

* Funding: linear (quote-settled) perps only — payment = position × contract_multiplier × mark × rate at each venue's
  settlement time; every settlement is logged (`funding_report.settlements`: venue, time, position, mark and its source,
  rate, payment). A missing mark is flagged (`mark_source=book_mid`); an inverse contract is refused. Predicted financing
  (Σ signal notional × funding_holding_bps) is reported next to the realised figure.
* Margin per venue: tiers → initial / maintenance; `mode` cross (whole account backs the position) or isolated (only the
  position's initial margin and its unrealised P&L); initial margin reserved for RESTING orders; liquidation price per venue;
  ADL exposure flagged when the venue's captured book cannot absorb the liquidation; `max_utilisation` limit. No cross-venue
  collateral; transfers have delay, fee and watermark policy.
* Ledger: fee reconciliation on every fill (schedule × notional, plus the declared liquidation fee on a liquidation) and
  per-venue cash and base identities (1e-9 scaled by the venue's traded notional) are part of the equity bridge and fail it.
* `attribution_pnl` = gross − fees − unhedged − funding is a diagnostic; `realized_pnl` is its deprecated alias. The headline
  is the ledger (cash + common-timestamp open position).

## 4e. Risk, recovery and failure handling (WP6)

* Reachable exposure: resting remainders, in-flight orders, PostOnly-pending arrivals and (opt-in) UNKNOWN orders count
  toward the per-venue cap, the net ceiling (`net_ceiling_multiple` × max_position_base, legacy 2; the perp profile uses 1) and the
  gross long / short limits. `fill_headroom_base` is a SEPARATE parameter (profile starting value 0.25 × max_position_base, the
  assistant's choice, DECISION_PENDING_CALIBRATION); what it buys is sizing room — the cap is ceiling + headroom — so the effective
  limit in the profile is 1.25 × max_position_base, and headroom 0 gives the bare 1× ceiling.
* UNKNOWN orders: the strategy never replaces them blind; the status query has its own failure probability and a bounded
  number of attempts; exhaustion raises an ALARM.
* Unwind: price-banded (`unwind_band_bps`, 0 = market; profile 15 bps) **around the TOUCH of the unwinding venue** (a sell: best bid x (1 - band), a buy: best ask x (1 + band), rounded to the tick; owner 10 Nov 2026, as the OMS does). The reference profiles (`legacy_v0`, `v1`, `v1_1`, `v1_2`, `v1_3`) keep the old backtester's band around the MID unchanged, byte for byte with `unwind_max_attempts` total sends (profile 3, independent of
  the hedge retries); exhaustion raises a persistent ALARM that
  blocks new risk (counted) until `reset_alarm()` — an operator action, never automatic. Exposure retained is reported.
* Breaker (corrected 2026-11-01: the earlier text said "six triggers, each tested" — that was true of the `CircuitBreaker` class
  in isolation only; through the backtester the breaker crashed at its first call (`len()` of a generator) and the gateway-down
  and UNKNOWN triggers were never fed, so no earlier backtest result contains breaker behaviour). Now wired and pinned through
  the backtester (`tests/test_r12_breaker.py`). Owner's starting values (DECISION_PENDING_CALIBRATION, in the profile): 3
  consecutive hedge failures; > 5% failures in the last 20 hedges (needs a full window); any failed unwind; |net| != 0 for more
  than 5 s; an order UNKNOWN for more than 2 s; gateway down (silent for `heartbeat_timeout_s`, ASSUMED 10 s). Counting rule: one
  hedge FAILURE per hedge chain (its first failed attempt) — a rejected hedge and its retries count once; only a clean
  first-attempt hedge counts as a success; unwind failures feed the separate failed-unwind trigger. UNKNOWN age starts when the
  ack timeout expires and stops at resolution. Reset is MANUAL ONLY (`reset_breaker()`). A trip blocks new signals AND cancels every
  resting maker order (implemented 2026-11-01 at the owner's request; two earlier reports had claimed it before it existed): each
  order gets a cancel request at the trip with its own cancel latency, fills inside that window are kept and hedged, an order
  that lands after the trip is cancelled at placement, and the handler runs once per trip (a manual reset re-arms it). The 5 s
  net-exposure rule is kept as specified.
  Fault injector: `reject_prob` 0 / 0.1 / 0.3 changes failed-hedge counts and cash (pinned); the stressed
  preset no longer hits a hedge with both the hedge and the by-venue reject probability (`venue_reject_applies_to_hedges`).
  Restart is a MODELLED scenario (`restart_s`, `restart_at_fills`), not the live `RestartCoordinator` path.
* Order-state parity with the specification, under the OMS02 resolver (`crypto_stat_arb.oms._resolve_order_state`): a late
  acknowledgement clears UNKNOWN (D-04), a cancel in flight is CANCEL_PENDING, still live and fillable (D-05;
  `OMS.note_cancel_requested` records it), a reject after a fill keeps the fill, re-queries the venue
  (REJECT_AFTER_FILL_REQUERIED) and records REJECT_AFTER_FILL_ALARM once per order (D-06). Names against
  `order_state_machine`: SENT = SUBMITTED, CANCEL_PENDING = CANCEL_REQUESTED, TIMED_OUT = UNKNOWN; stored state
  "CANCEL_REQUESTED" (the 1 Nov local design) reads as CANCEL_PENDING. Still open and documented:
  D-01 (the simulator cannot reject a resting order after acceptance), D-02 (no acknowledgement state in the simulator),
  D-03 (resolved only under `cancel_time_basis="exchange"`).

## 5. Strategy specification

| review item | value for this strategy |
|---|---|
| residual / spread construction | price difference of the same perpetual on two venues; no residual model |
| point-in-time universe | the single configured pair (`ArbBacktestConfig.pair`); multi-pair runs are independent pairs (`batch_backtest`) |
| hedge ratio and estimation cutoff | N/A — same instrument on both venues, hedge ratio fixed at 1 (1 contract hedges 1 contract) |
| warm-up | books must be `ready` and fresh (`max_book_age_s`), touch confirmed within `max_touch_age_s`; venue state EWMAs start at the first event |
| stationarity / regime checks | `block_on_toxic` (trade-sign and depth-collapse), `cross_venue_skew` gate, lambda regime bucket feeds the fill gate; no cointegration test (N/A, same instrument) |
| entry rule | conditional net edge ≥ `min_net_edge_bps` after fees and buffer; fill-probability / adverse / TTF gates when a temporally valid `FillModelV2` is loaded |
| exit / rebalance rule | the hedge is the exit of the maker leg; positions are per-venue (long one venue / short the other) and are not rebalanced across venues by the strategy; the margin model's transfers move equity, not position |
| portfolio constraints | `max_position_base`, per-venue imbalance cap, hard net ceiling, pending-exposure counting, margin gate (opt-in) |
| model expiry | `FillModelV2` is refitted per walk-forward fold and refused by the leakage guard when `trained_until_ts` is after the run start |

Backtest vs live code paths: the backtest signal/edge/dispatch code is `src/new_backtest/{arb_strategy,edge,backtester}.py`. The
live/paper path is `src/crypto_stat_arb/strategy.py` (`CrossVenueSpreadStrategy`, taker/taker only, top-of-book edge with the buy
ask as reference, `taker_fee` from the dated fee table) executed by `trading_platform_poc/opportunity.py` (concurrent dispatch).
They are **different code**: the live strategy has no maker/taker signal, no depth-weighted edge and no conditional edge; the
live engine does have fill-triggered dispatch (`DispatchMode.FILL_TRIGGERED`, 2026-11-01) but nothing in the live strategy
produces a maker leg yet. `crypto_stat_arb/sdk.py` maps a `MAKER_TAKER` execution mode onto the backtest only.

## 6. Known defects kept for reproducibility

`ArbBacktestConfig.delta_uses_book_size=False` is a known defect (level removals never drained a queue); it is kept only so
results published before the fix can be reproduced. The default is the fixed behaviour. A label is not a fix: results that still
rely on the legacy setting are wrong by the amount the followup report measured.

## 4f. Perp order lifecycle (2026-11-02)

* **Calibration is product-checked.** `perp_perp_maker_taker_v1` names `config/lifecycle_calibration_perp_bybit.json` in its `calibration:` block. `profiles.resolve_calibration`
  refuses a file whose `product` is not `perp` (the spot file has none and is read as spot), whose venue differs, or whose content hash no longer matches. The file's sha256, content hash,
  venue, product and networks go into `release_identity["calibration"]`. The files hold TESTNET measurements taken from the Mac; there is no mainnet order-event data.
* **`postonly_reject_model` is MANDATORY in a perp profile.** Arrival = decision + a latency drawn from the measured entry grid (REST round trip / 2, local clock only).
* **Venue message semantics** live in `new_backtest/venue_semantics_perp.py`. A PostOnly would-cross is `postonly_reject` on both venues (Bybit: Cancelled + EC_PostOnlyWillTakeLiquidity with no New before it;
  Binance: REST -5022 observed, stream EXPIRED on a GTX order not cancelled by us = spec, not observed). An unmapped status raises `ORDER_TRANSITION_UNEXPECTED`.
* **MakerExecutor has explicit REJECTED and UNKNOWN states** (`lifecycle_state`, bookkeeping only) and `venue_reject_notice` (a reject after a fill keeps the fill, one alarm). The legacy-default
  engine keeps D-01..D-03 on purpose (legacy_v0 bit-identical); the parity matrix has a `maker_perp` column in which nothing is expected to fail.
* **Injector additions:** `outage_on_fill_venue` ("hedge" | "maker") and `ack_unknown_scope` ("both" | "hedge" | "maker"); defaults reproduce the old behaviour.

## 4g. Canonical execution layer, phase 0 (2026-11-03)

* **One place decides how an order is worked.** `new_backtest/execution/` holds `ExecutionIntent` (what the strategy wants: role, side, qty, venues, `worst_price`, urgency, deadline, reason), the tactic registry (three tactics, see 4h.6) and `ExecutionLayer`. `CrossVenueArbBacktester._send_leg` requires an intent, so every order that goes through the in-flight queue has one. Every child `InFlightOrder` carries `intent_id`. **Not yet routed (named, not hidden):** the margin model's liquidation and flatten fills (`_margin_step`) and the legacy latency-free `_unwind` execute against the book directly without a child order; the latter is journaled (`note_instant`), the former is not.
* **Phase 0 changes no behaviour.** The maker leg is a `PASSIVE` intent with placement `deep` (price: the edge-required quote the strategy computes), the fill-triggered hedge an `IOC_CAPPED` intent for the filled quantity (cap rule `touch_slack`: hedge-venue touch moved by `max(arb.max_walk_bps, 5)` bps, re-taken on every attempt, computed in the layer independently of `ArbStrategy.hedge_leg` and checked against it), the price-banded unwind a `MARKET_BANDED` intent; the latency-free legacy `_unwind` is journaled, not routed. Intents draw nothing random and touch no engine counter. Gate 0 (2026-11-03): `legacy_v0` and `perp_perp_maker_taker_v1` on 2022-01-05 and 2022-01-13 (singapore, bybit_perp_mm, clean) are identical before and after: trades, fill events, fill-bucket stats and model settings byte for byte, every `summary.json` field except `wall_s`, `release_identity` and `switch_table` (those change by design: code hash, profile hash, the `execution` block, two new switch rows).
* **Rules enforced in the layer.** The intent is journaled before its first child. Every intent but unwind / flatten carries a `worst_price` and each child stays inside it (`price_cap_required`, CALIBRATED: true in both profiles, may be changed only by the cap decision; see 4h.7). A hedge intent exists only for a quantity already filled on its parent (except `dispatch_mode: simultaneous`, which hedges before the fill on purpose). One live hedge child per hedge intent (`one_hedge_child`, MANDATORY in perp, never `off`; owner decision 21 Nov, item 2b): In the arb session this setting COUNTS violations (execution_layer.layer.counts.one_hedge_child_violations and the violations list); it does not stop a send (the IntentObserver catches the layer's refusal). The protection is the chain state machine: one live hedge child per chain (a child is sent only from HEDGE_PENDING or RETRYING), two chains may each have one. A timed-out child is queried before it is replaced (the chain waits in UNKNOWN until the venue answers); a ghost (an order the venue accepted that we did not see) can still become live after a replacement. Result: `one_hedge_child_violations` is 0 in all 107 evidence runs of 17 to 21 Nov (execution_layer.layer.counts; mode enforce in all). Finding of 3 Nov 2026, BEFORE `query_before_replace`: a probe (out/exec_layer/one_hedge_child_probe.txt) showed the ghost outage policy plus retries putting up to four hedge children live at once. The hedge counter is named `retries` (owner decision 21 Nov). Its causes: a reject that permits a resend; a query that did not find the order; the remainder of a partly filled hedge; and a child that filled completely but was short of the chain's exposure (confirmed by a scripted-venue test; it arises only when a venue reports a cumulative filled quantity below the order quantity; none in the 107 evidence runs). A filled schedule piece (C5) must not spend this budget.
* **Profile.** Both `legacy_v0` and `perp_perp_maker_taker_v1` carry an `execution:` block with the values that reproduce today. `pairing` must equal `arb.mode`; `maker_maker` raises until phase 3. The resolved block and its hash are in `release_identity["execution"]` and the result's `execution_report`.

## 4h. Canonical execution layer, phase 0 hardening (2026-11-03) — SPECIFICATION

Written before the code. Phase 1 (policy optimisation) does not start until every rule below has a test, and the four
mutation tests in `tests/test_execution_contract.py` fail when the rule is broken. Nothing here promotes a tactic to production.

### 4h.1 Intent lifecycle

States: `accepted, working, partially_done, done, escalated, failed, unknown`. `done` and `failed` are terminal. A transition not
in the table raises `IntentError`; nothing in the engine moves a state any other way (`ExecutionIntent.move`).

| from \ to        | working | partially_done | done | escalated | failed | unknown |
|------------------|:-:|:-:|:-:|:-:|:-:|:-:|
| accepted         | x |   |   |   | x |   |
| working          | x | x | x | x | x | x |
| partially_done   | x | x | x | x | x | x |
| escalated        |   | x | x | x | x | x |
| unknown          | x | x | x | x | x |   |
| done / failed    |   |   |   |   |   |   |

* `accepted -> working` when the first child is sent. `failed` straight from `accepted` = refused or never sent (a primary whose
  maker order was rejected before it rested, a hedge whose cap was unreachable on every attempt).
* A child that the strategy has given up on but that is still delivered later (`ghost`, an acknowledgement lost) makes the intent
  `unknown`. **An `unknown` intent is never settled and never gets a second live child**: a hedge retry waits for the outcome of
  the first (the venue is queried once the ghost's release time plus the acknowledgement delay has passed). `unknown -> working`
  when the child is resolved.
* `settle(intent)` is the only way to a terminal state: `done` if the filled quantity covers the intent, otherwise `failed`
  (a partial fill that was closed short is `failed` with `filled_qty > 0`). It is a no-op while any child is live.
* A fill after a terminal state is an **overfill**: counted, journaled, never a transition.

### 4h.2 Atomic risk reservation

* Only a `primary` intent adds exposure; hedge, unwind, flatten and rebalance intents reduce it and are exempt from the check.
* `open_intent`/`open_group` run **check and reserve as one call**: the worst-case exposure with the new legs added is compared to
  the limits, and only if it fits are the legs reserved, the intent created and journaled. A refusal changes nothing: no serial
  number, no journal line, no reservation, no counter other than `risk_refusals`. A signal with several primary legs is reserved
  as a group, all or none.
* Limits mirror `ArbStrategy._inventory_room` (per-venue cap `max_venue_imbalance_base` or `net_ceiling_multiple x max_position_base
  + fill_headroom_base`; net ceiling `max_net_base_hard` or the multiple, plus headroom), applied to the venues the intent touches
  and to the net. Worst case, nothing nets off: reserved buys count on the buy venue, reserved sells on the sell venue. The layer
  keeps its **own** reservation book; it does not read the engine's `PendingExposure`.
* A reservation is consumed by fills (`note_filled`) and released in full at the intent's terminal state (`settle`) and at
  `finalize`. `reservations_open` must be zero for every settled intent; a leak is reported and, in `enforce`, fails the run.
* `execution.risk_reservation`: `off | count | enforce` (MANDATORY, never `off` in a perp profile). `count` records what would be
  refused; `enforce` refuses and the engine drops the signal (`signals_refused_by_risk`).

### 4h.3 IOC cap semantics

* A taker child carries the intent's `worst_price` at the moment it is sent (`cap_at_send`). A buy never fills above it and a sell
  never below it. The engine checks this **again at booking time** from the fill, independently of the tactic that built the order.
* A cap may be re-taken from the then-current touch only under the `touch_slack` rule (and the banded unwind): `retarget` takes the
  touch and refuses a cap looser than `touch -/+ max(max_walk_bps, slack_bps_floor)` bps. Any other cap rule (phase 1: the break-even
  cap) is fixed when the intent is opened and `retarget` raises.
* A partial-fill remainder keeps its cap: the retry is for `intent.qty - intent.filled_qty` at most (counted as
  `retry_exceeds_remaining`; refused under `one_hedge_child: enforce`) and is re-capped by the same rule.
* A cap that no price can satisfy (phase 1: break-even unreachable) sends nothing, is counted (`hedge_cap_unreachable`), and the
  chain goes down the ladder to the price-banded unwind.

### 4h.4 One live hedge child, fill-triggered

* A hedge intent is opened only after the maker fill that creates it, for at most the filled quantity (`dispatch_mode:
  simultaneous` is the one deliberate exception, a comparison mode).
* `execution.one_hedge_child` is `enforce` in `perp_perp_maker_taker_v1` (in the arb session `enforce` counts violations; it does not stop a send: see the layer rules above) and stays `count` in `legacy_v0`, so the legacy
  behaviour is reproducible bit for bit while the canonical contract is the default for the new profile. Clean runs (no injected
  fault) are identical under both; the two differ only when a ghost order is live, which `count` lets the retry overlap.

### 4h.5 Independent reconciliation

`execution/reconcile.py` rebuilds the books from the fill journal **only** (every fill the engine books is journaled by
`_on_fill`, with the intent that sent it or an explicit kind: `instant_unwind`, `margin_liquidation`, `margin_flatten`,
`synthetic`) and compares them with the engine:

1. every fill is attributed — to an intent whose venue and side it matches, or to an explicit kind;
2. fee = qty x price x bps from the venue schedule, recomputed (plus the declared liquidation fee), equals the booked fee;
3. per-venue base and cash rebuilt from the journal equal the inventory ledger; total cash less funding equals `cash_pnl`;
4. the journal and the engine's `trade_log` hold the same fills (count, notional, row by row);
5. every taker child fill is inside the cap it was sent with;
6. no intent is filled beyond its quantity (an overfill is reported; under `enforce` it fails).

It runs at the end of every replay; a failure raises `ExecutionReconciliationError` unless `equity_bridge == "warn"`. It is a
second ledger over the same fills, so it cannot detect a wrong fill *price*, only a fill that is mis-booked, mis-fee'd, lost,
double-counted, unattributed, or booked outside its cap. The fill model itself is validated elsewhere (`probe_crosscheck`).

### 4h.6 Tactic set (decision 2026-11-03, replaces the seven-tactic registry of 4g)

Only three tactics exist. There is no speculative-IOC and no scheduled tactic, and no code path or stub for them.

| tactic | used for | notes |
|---|---|---|
| `PASSIVE` | the maker leg | PostOnly. `placement` in `{touch, improve, deep}`; one order type, fill model, lifetime and cancel/replace rule for all three |
| `IOC_CAPPED` | the hedge, and taker_taker legs | capped at the intent's `worst_price` |
| `MARKET_BANDED` | breaker flatten and unwinds only | the only tactic that may carry no `worst_price`; its band is +/- `band_bps` around the venue's TOUCH, not the mid (owner 10 Nov 2026; reference profiles keep the old mid band) |

* `touch` = best bid (buy) / best ask (sell). `improve` = one tick inside the spread when the spread is wider than one tick, else the
  touch. `deep` = the price the edge requires, or `deep_ticks` ticks behind the touch when `execution.primary.deep_ticks` is set.
  Every placement is capped by the edge price: a buy never rests above it, a sell never below it, and a price that would cross the
  book falls back to the touch. The intent's `worst_price` is the edge price, so the cap check applies to all three.
* **Today's behaviour is placement `deep` in both profiles** (confirmed from `ArbStrategy.evaluate_maker_taker`: the order rests at
  `max_bid`/`min_ask`, the price the edge requires; `legacy_v0` computes it from the naive edge — `price_rule: naive_edge` — and
  `perp_perp_maker_taker_v1` from the conditional edge — `price_rule: conditional_edge`; neither quotes at the touch, and
  `ArbConfig.maker_improve_ticks` is declared but never read). `deep` without `deep_ticks` sends the strategy's price unchanged, so
  replays are bit-identical. `touch` and `improve` re-price the maker leg in `_fire`, after the intent and its reservation exist.
* The profile `execution:` block names `tactic: PASSIVE` / `IOC_CAPPED` / `MARKET_BANDED`; any other name (including the retired
  `PASSIVE_TOUCH`, `PASSIVE_IMPROVE`, `PASSIVE_DEEP`, `IOC_SPECULATIVE`, `SCHEDULED`) is a startup error.

### 4h.7 Observation records and the public-book invariant (brief steps 6-8, 2026-11-03)

* **Observation only.** `execution/observation.py` and the `obs` dict on a maker `Fill` are written by the engine and read by nothing in it
  (a test greps the source); they draw no random number and change no state, so replays are identical with them on or off
  (`ArbBacktestConfig.record_maker_obs`, default on; `maker_observations.jsonl` is written with `output_dir`).
* **Per maker order, at placement:** relative queue position (queue ahead / level size), near-side and opposite-side size at our price,
  the touch imbalance (B - A) / (B + A) on BOTH venues, the hedge venue's touch at the decision. **At each maker fill:** the same,
  plus the fill record: cause tag (`trade`, `trade_through`, `trade_after_front`, `delta_share`, `delta_vanish`, `snapshot`,
  `opposite_cross`) and the print's own id when the record has one (Jan-2022 files carry none), volume offered by the event and
  consumed by the queue ahead and by the fill, the queue estimate before the fill, the netting credit (`dedupe_trade_depth`) used,
  the cancel model, and uncertainty flags: `queue_unknown` / `outside_captured_depth` (level absent and outside the captured depth),
  `queue_proxy` (absent level standing in `min_queue_ahead`), `ambiguous_trade_depth` (a netting credit or fill-evidence rule
  attributed volume, or the fill came from a depth decrease). **At each hedge arrival:** the hedge venue's touch at arrival and at the decision.
* **Invariant (`tests/test_public_book_invariant.py`).** A reference engine fed the same public events and no orders is the public
  reconstruction. An own MAKER fill never changes the engine's book. An own TAKER fill never does either when
  `consume_liquidity` is off. **With `consume_liquidity` on (the engine default, used by both profiles) a taker fill removes what it
  walked from the hedge venue's VIEW book until a feed update overwrites that level — a deliberate own-impact model, not a violation
  of the maker rule, and counted in `maker_observations.own_taker_book_consumption`.** Switching it off changes every replay's
  P&L slightly, so it is a decision for the user, not part of a no-behaviour-change phase.

## Switches required for real orders (owner 13 Nov)

Two tables, two jobs. `MANDATORY_CONTROLS` (`crypto_stat_arb/config.py`) lists what every non-legacy profile must have on. `REAL_ORDER_REQUIRED` (same file, checked by `check_real_order_profile`) lists the switches that are
OFF in the older reference profiles, so they cannot be mandatory for those, but that a profile used with REAL orders (live, paper against a venue, testnet drills) must have ON. A replay writes the result of the
check into its manifest (`config_notes.real_order_requirements`: `met`, or the list of what is missing). **`perp_perp_maker_taker_v1_18` is the production candidate (owner 20 Nov; NOT FROZEN, the owner pins it) and meets every row; see "Production candidate v1_18" below.** (Until 20 Nov this sentence named `perp_perp_maker_taker_v1_10`, which stays the profile of the 16 Nov testnet drill.) v1_9 meets the first two rows only (it lacks `dust_carry`, so it is refused for real orders); v1_8 and earlier do not, and say so.

| Key | Required | Why |
|---|---|---|
| `oms.maker_ack_deadline` | `true` | A sent PostOnly quote is watched from the send, not only from its ack. An unanswered submit is queried after the report timeout, never resent, and after `max_queries` is TIMED_OUT with the kill switch. Without it a lost submit sat SENT and unwatched for 565 s in the 2l replay. |
| `hedge_faults.silent_carry_bound` | `below_one_lot` | A failed hedge always acts. When a hedge chain exhausts its retries the residual is unwound with MARKET_BANDED at the touch band (`unwind_band_bps`, 15) whatever its size; an unwind that cannot be done is the persistent alarm (`UNWIND_EXHAUSTED_ALARM`, no new risk until an operator reset). Only a remainder below one hedge-venue lot, which the venue cannot be sent, is carried silently, with the end-of-day warning. The key sets the residual bound (`oms.residual.max_residual_base` and `risk.max_residual_base`) to the hedge venue's lot; `position_size` (the older profiles) sets it to the position size, so a failed 0.0876 SOL hedge under a 1.0 SOL bound was carried with no action. |
| `hedge_faults.dust_carry` | `next_hedge` | Owner 16 Nov. A hedge chunk below the hedge venue's minimum quantity or notional is carried in one signed balance per venue and instrument, added to the next hedge, sent alone as soon as it reaches the minimum, never refused and left open; one age alarm after `dust_alarm_after_s` (ASSUMED 60 s). v1_10 and later. Reduce-only exemption from the minimum notional is UNVERIFIED and is item 1 of the testnet drill. |

**The failed-hedge-always-acts behaviour exists only with `silent_carry_bound: below_one_lot`** (v1_9 and later, and every profile used with real orders). With the older bound (`position_size`, the setting of v1_5 to v1_8) a hedge chain that exhausts its retries on a residual below the position size is carried with no action. So **v1_7 and v1_8 results predate the behaviour**: their failed hedges were carried, not unwound, and their P&L and residual figures must not be compared with v1_9's without saying so. The 2c rerun of 13 Nov shows the difference on one plan: the 0.0876 SOL plan whose 0.08 hedge failed three times was carried under v1_7/v1_8 and is unwound (filled in full, 0.0 bps against the maker price) under v1_9, leaving 0.0076 SOL, below the lot.

Exchange-side restart reconciliation (`OMS.reconcile_account_after_restart`, same date): after a restart the OMS asks every venue for its account (`account_snapshot(since_ns)`: orders open and closed, executions, positions),
closes `restart_reconcile_gate` first, books what happened while it was down once (cumulative, executions de-duplicated by execution id and required to add up to the venue's order state), sends the hedge a missed maker fill
triggers, and opens the gate only when every order, execution and position agrees. A venue order that is no plan's is flagged and holds new risk; it is never cancelled automatically. A venue whose account cannot be fetched stays
unreconciled. Tests: scripted venues (`tests/test_restart_resilience.py`, `ExchangeSideRestartReconciliationTests`) and, for the live adapters, hand-written recorded messages in each venue's response shape (`tests/test_perpetual_path.py`, `AccountSnapshotTests`, and one OMS end-to-end case). **Live adapters (owner 13 Nov, built):** `TestnetVenueAdapter.account_snapshot(since_ns)` over the perpetual transports in `testnet.py` (Bybit v5 linear, Binance USDⓈ-M), read-only (`ACCOUNT_SNAPSHOT` asks for the read permission, never the trade one). Orders and executions are keyed by the CLIENT order id the platform sent (Bybit `orderLinkId`, Binance `clientOrderId`; a Binance trade carries only the venue's order number, which is mapped through the order, or fetched once by that number); an order or execution with no client id is reported as `venue-order:<id>` and the OMS flags it. Limits used (venue documentation read 13 Nov): Bybit order history and execution list in windows under 7 days, cursor paging, 50 orders and 100 executions a page, execution rows of type Trade only; Bybit keeps a Cancelled, Rejected or Deactivated order with no fill only 24 hours; Binance `allOrders` and `userTrades` windows under 7 days (6 used), 1000 rows a page, 90 days of history, an order cancelled or expired with no fill is dropped after 3 days. A `since` older than 90 days, a page that never ends, an unmapped order status, a position in hedge mode a Binance order window that returns a full page (1000) and any HTTP failure raise, so the OMS keeps the gate closed. With nothing persisted to start from (no open plan, no execution) the OMS asks for the last 24 hours (`restart_default_lookback_ns`), never from the epoch. **A gap since the last persisted state longer than that lookback is not reconciled automatically** (owner 13 Nov): nothing is fetched, every venue gets the problem `restart_gap_exceeds_lookback:<gap>h><lookback>h`, the ledger records `RESTART_GAP_EXCEEDS_LOOKBACK`, the report carries `gap_hours`, and the restart gate stays closed (an operator reconciles, or raises the lookback knowingly). A venue that refuses the window (older than it keeps: 90 days at Binance, 24 hours for a Bybit order cancelled or rejected with no fill) keeps the gate closed with `account_snapshot_refused:<reason>`. NOT confirmed from the venue pages: Binance `userTrades` ordering inside a window (the pager moves forward by the last trade's time and de-duplicates by trade id) and the `positionRisk` sign convention (a wrong sign shows as `venue_position_differs`, never as a pass): both are for the testnet restart drill, which is not built yet.

**Replays run with the profile's own safety values (owner 13 Nov).** `SessionReplay(profile_safety=True)` (every v1_9 acceptance replay) takes the layer risk gate's mode from `execution.risk_reservation` (mandatory: enforce) and the circuit breaker from the profile's `breaker` block, instead of the replay's own defaults (gate in count mode, no breaker); an explicit `layer_risk_mode` or `breaker_config` still wins, and without the flag every earlier replay is unchanged. The layer route mode and the shadow reconciliation mode have no profile key (count), and the session's pre-send risk gate is off; the manifest's `safety_from_profile` says what ran. 13 Nov result: the enforce gate refused nothing in 22 runs and changed no order, fill or gate decision of any v1_9 case (stated explicitly); the breaker changes four cases (see the acceptance report findings).

**Circuit breaker: dust and flatten (owner 13 Nov).** (1) The net-exposure trigger ignores a net residual below one lot of the hedge venue (`on_net_update(..., dust_below=)`, the session passes the hedge venue's `quantity_step`): untradeable dust, still counted in the exposure (breaker summary `dust_residual_base`, the end-of-day report `breaker_dust`, an end-of-day warning), but it never starts the `net_exposure_s` timer. One lot or more held past the limit trips as before. (2) After a trip a flatten remainder below the venue's minimum quantity or notional is DUST: `BREAKER_FLATTEN_DUST` (or `UNWIND_DUST` for a flatten plan inside the OMS) is recorded ONCE with the minimums and the lot, it is never retried, the trip stays latched until the manual reset, and the dust is shown in the alarm payload and the end-of-day report. (3) A flatten skipped because the venue is unavailable is retried 1 s, 2 s, 4 s ... capped at 30 s (not on every event). (4) Logging: one `UNWIND_VENUE_SKIPPED` per state change (reason change) plus the counters `unwind_venue_skips`, `unwind_venue_skip_retries_suppressed`, `unwind_dust_plans` and the breaker's `breaker_flatten` counters; never one per event (the case that wrote 168,133 such events now writes none). An arb residual above the OMS bound but below the venue minimum is still the 5 s hold and the kill-switch alarm of the residual rule, logged once.

**Breaker trip: closed once (owner 13 Nov, found in the end-to-end rehearsal preparation).** On a trip every hedge chain with no order in flight (not sent, rejected, waiting to retry, partly filled) is escalated at once (`HEDGE_CHAINS_ESCALATED`) and unwinds ONCE through its own deterministic path; a chain with an order in flight or unknown is left to resolve (the order may have executed). The breaker flatten covers only the net that no open plan manages (`open_plan_position_by_venue`): `BREAKER_FLATTEN`, or `BREAKER_FLATTEN_DUST` below the venue minimum. Before this the flatten and a retrying chain's own unwind exited the same exposure twice (4.07 SOL of unwind volume for 2.09 SOL of exposure in 2c). A breaker flatten plan counts only its own fills in the residual totals (`_flatten_shadow`), so carried plus open residual equals the ledger net; a liquidation flatten still counts its inherited exposure in full. The alarm of a trip is the `BREAKER_TRIP` event with its alert payload, latched until the manual reset; `BREAKER_ALARM` is the additional alarm when a flatten cannot be sent.

**Production limits approved (owner 13 Nov)** as proposed in `out/integration/production_limits_proposal.md` with two changes: silent residual carry only below one hedge-venue lot (0.01 SOL) and failed hedges always unwind or alarm (not 0.10 SOL); hedges are never refused by the limiter (they queue with priority and may use the whole window), new quotes use at most 70% of each window with at least 2 requests free (`oms.rate_limits.quote_share 0.7`, `quote_min_free 2`, now read from the profile), cancels unrestricted; every value without data is ASSUMED. They are in `perp_perp_maker_taker_v1_9.yaml` (the `oms.rate_limits` block, `arb.max_venue_imbalance_base 2.0` gross per venue, and a documentation block `_production_limits_approved_13nov` that says, item by item, what is ENFORCED or CONFIG and what is NOT BUILT: new orders per second, daily loss stop, funding quiet window, clock-offset gate, margin WARNING stop, kill after 60 s of missing marks, tier table at startup, account-settings check wired into the session, the 1 s re-quote delay, the 10,000 events/s proof) and the real-orders table (`oms.rate_limits.quote_share`, `quote_min_free`). The proposal's "layer gate in count until validation" conflicts with the earlier order to run v1_9 in the profile's enforce mode: the later order stands (it refused nothing in 22 runs). The run scripts still set their own gross per venue (scenarios.py 5.0); `run_day.py` uses the profile's value unless `--gross` is given.

## Market-making quote: pairing none (owner 13 Nov, CR-MQ part 2)

A market-making quote is a PASSIVE intent with `execution.pairing: none` on the ems layer, through the existing plan model: `OMS.execute_quote` sends ONE post-only GTC child, with no hedge spec, no hedge and no unwind; fills book to inventory once; the quote is amended with `request_amend` (REPLACE, AMEND_PENDING, a fill during the pending amend counts once) and cancelled like any resting order; its plan closes when its order (the whole amend lineage) has ended (`QUOTE_FILLED`, `QUOTE_PARTIAL_THEN_ENDED`, `QUOTE_ENDED_UNFILLED`). Admission has two gates beside each other: the layer's per-pair inventory cap (`execution.quote.inventory_cap_base`: filled net base plus resting quotes plus the new quote, per side; a leg that reduces the inventory is never refused by the cap; `execution.risk_reservation` count or enforce as for arb) and the core notional / margin / position reservation for the ONE leg (`RiskEngine.reserve(..., only_side=)`: no legging-exposure term and no carried-residual term, because there is no package to leg out of). A quote's fills are inventory, not an arb residual: they are left out of `carried_residual_base`, the residual snapshot and every residual rule (bound, unwind, alarm, hold on breach), so a market-making inventory is never read as an arb residual (no HEDGE_UNWIND, no unwind order, nothing carried, also after a restart: the `QUOTE_PLAN` marker is persisted), while the alarms and holds on new risk still hold new quotes. **One OMS instance is either a quote book (pairing none) or an arb book, never both** (owner 13 Nov): `execute_quote` needs the layer's pairing none and `execute` refuses an arb package under pairing none; a process that runs both strategies runs two OMS instances. An amend's replacement order belongs to the quote's intent, so the layer's fill journal and the cap arithmetic count every fill once. Pairing none is refused for every arb profile at load (`ProfileError`), `ExecutionConfig(pairing="none")` needs `quote.inventory_cap_base`, and the `quote` key is absent from `as_dict` unless set, so every existing profile's execution hash is unchanged (checked for v1 to v1_9 and legacy_v0). There is no `oms` switch and no new plan-kind enum. Replay identity of the arb path after this change is stated in the plan entry of 13 Nov with what was actually rerun. **Session-level quote interface (owner 13 Nov, CR-MQ part 3; off unless a strategy opts in).** A strategy with the exact attribute `quote_book = True` is called by `TradingSession.on_event` (the one call site: the session replay and `LivePaperSession` both go through it) after the timers have run, the book is applied and the gate has allowed: `strategy.quotes(books, now_ns)` returns a list of actions (`strategy.py`): `PlaceQuote(quote_id, venue, side, price, qty)` -> `oms.execute_quote`; `AmendQuote(quote_id, price, qty=None)` -> `request_amend` (REPLACE with AMEND_PENDING, the fill on the old price kept; a quantity change is refused); `CancelQuote(quote_id)` -> the normal urgent cancel of the quote's whole lineage; `ExitInventory(quote_id, venue, side, qty, cap_price)` -> `oms.execute_exit`, one reduce-only UNWIND child, IOC, limited at the cap (the worst price, MARKET_BANDED in the layer's vocabulary), a quote-book plan whose fills are inventory moves and never an arb residual, never held by the stops that block new quotes. A new quote is refused with a reason when the session is flattening, the breaker is paused or tripped, the margin price is missing (`blocked:<why>`), or the rate-limit quote share is used up (`rate_limit_skipped`); the layer's per-pair inventory cap applies inside `execute_quote` (`rejected:<why>`). Callbacks, keyed by the strategy's own quote id and each optional: `on_quote_ack(quote_id, accepted, reason, ts)`, `on_quote_fill(quote_id, qty, price, fee, liquidity, ts)` (each unique execution once: they are driven by the ledger's de-duplicated FILL events, so a repeated report or a late fill on the old order during an amend is one callback; the replacement order is the same quote), `on_quote_closed(quote_id, reason, ts)` (`filled`, `cancelled`, `cancelled_after_partial_fill`, `rejected:<why>`, `blocked:<why>`, `rate_limit_skipped`, `ioc_partial_fill`, `ioc_not_filled`, `amend_refused:<why>` when no live order is left) and `on_quote_amend_refused(quote_id, reason, ts)` (an amend refused while the quote is still live: reported separately so the strategy does not read a live quote as closed). Callbacks are delivered in the order ack, fills, closed, at the next pump (every event and every trade). Not built: a quote the book gate leaves resting when a book goes invalid is not withdrawn by the session (the order lifetime watchdog and the strategy's own cancel apply); `AmendQuote` cannot change the quantity. Tests: `tests/test_oms_amend.py` `SessionQuoteBookTests` (placed, amended, partly filled, cancelled; a late fill after the cancel request booked and reported once; the inventory cap; an exit IOC; a blocked quote; an arb-like strategy without the exact opt-in is never called), and the arb suites are unchanged (the hook is absent).

Not built: the two-book eligibility alignment does not apply to a one-venue quote (the book gate still stops quoting on an invalid book), and the market-making strategy that calls it is the MM session's.

## Funding window, funding in the edge, participation limit, S0 repricing in the session runtime (owner 13-14 Nov)

**Funding in the edge.** `arb.funding_expected_holding_s` (v1_9: 28800 s = 8 h, ASSUMED, to be replaced by the measured median holding time from the stage-0 logs, owner-approved) with `arb.funding_credit floor_zero`: `funding_holding_bps` = the NET funding of the pair, the long venue's paid minus the short venue's received, per direction, from each venue's current predicted rate (the derivative stream, `TradingSession.on_derivative`); a net credit counts 0. With no rate (a replay without derivative data) the term is 0 and counted (`funding_term_unavailable`).
**Funding stop-quoting window.** `arb.funding_window_s` (v1_9: 30): no new quote within 30 s before a funding timestamp on either venue (the next funding time from the derivative stream), every resting primary quote withdrawn when the window starts (reason `funding_window`), quoting resumes when the stream shows the next settlement, or `funding_window_after_s` (ASSUMED 30 s) after the timestamp. No next-funding time = NOT EVALUABLE: counted (`funding_window_not_evaluable`), nothing blocked, labelled in the replay's config notes.
**Fees at start-up.** A session that sends real orders reads the account's maker/taker rates on both venues and refuses to start if one cannot be read or differs from the profile (`fees.verify_account_fee_rates`); a replay books the profile's fee presets and says so.
**Participation limit (E3, ASSUMED, owner to approve).** `arb.participation_max` 0.10 over `arb.participation_window_s` 60: a NEW quote's size is capped at that share of the public volume printed at its price level on the maker venue in the window (`VenueState.level_volume`); a cap below the minimum clip refuses the quote (reject `participation`), a cap that only shrinks it is counted (`participation_size_capped`). Hedges keep their depth cap and are never blocked by it. `maker.participation_cap` (v1_9 on): one budget per public print across every own order; `new_backtest.session_replay.participation_audit` checks a whole replay's own passive fills per level against the public volume printed there. Own taker depth consumption (hedge then retry sees the reduced depth) is the adapter's rule (`DeterministicVenueAdapter`, tested in `tests/test_e3_participation.py`).
**S0 repricing in the session runtime (v1_9s).** ONE controller per resting quote (`TradingSession._reprice_quotes`), on every book update after the quote-validity withdrawals: (a) validity withdraws a quote whose edge is gone; (b) otherwise the strategy's `quote_targets` (`requote_target`: the edge at the current hedge-venue VWAP for the quote's remaining size, the S1 table at `adverse_requote_horizon_s`) goes to the layer's `decide_reprice` (stickiness band, `min_interval_ms`; the 15 s lifetime stays the OMS backstop), amend first through `OMS.request_amend`, cancel-and-replace as the fallback (the OMS sends nothing in place of a cancelled quote: the replacement is a fresh signal through validity and the risk gate); (c) otherwise keep. The layer decides, the OMS transports. A request is a request: a quote counts as repriced only on the venue's confirmation (`AMEND_CONFIRMED`); until then the old order is live at the old price and its fills count; an amend is quote-tier rate-limit traffic and is skipped (never queued) with no room; hedges and cancels are never refused. v1_9 keeps S0 off; v1_9s = v1_9 + S0 on + quote_withdraw on (hysteresis 1.5 bps so the 1.0 bp band sits inside the withdrawal tolerance). The values are ASSUMED and labelled ILLUSTRATIVE_NOT_FITTED until the trader's or stage-0-measured values are approved. The backtester's own `new_backtest/requote.py` still serves the older backtester path (same rule, same target function); it is NOT yet a caller of the session controller.

## Depth quality: gap depth and flicker (owner 14 Nov; OFF by default)
`VenueStateConfig.depth_quality` turns on two APPROXIMATE per-venue, per-side fields (L2 at the feed's update rate): `depth_to_first_gap` (size before the first near-empty stretch longer than `dq_gap_stretch_bps`, and where it starts) and `flicker` (unexplained depth decrease of the best `dq_top_levels` over `dq_flicker_window_s`, divided by the volume printed against that side; the split is the depletion ledger's two-way netting rule). A gap seen with a sequence gap is FEED_FAULT, not a cliff; the end of the captured depth is NO_GAP_WITHIN_CAPTURE. All thresholds are ASSUMED. `choose_tactic` reads them only with `TacticChoiceConfig.gap_aware` (default False) and never for the arb hedge, which does not call it. The intent journal carries them with every intent and child when an evidence provider is set. On the 2026-10-29 capture neither field predicted hedge slippage change or maker markout (out/integration/dq/factor_tables.md): not kept.

Step B (owner 14 Nov) extends the same tracker: a tick is thin when absent or below `dq_thin_ratio` x the rolling median level size at that distance, a gap is `dq_gap_min_ticks` or more consecutive thin ticks or a jump above `dq_gap_stretch_bps`; per side it reports the size before the first gap, its distance, the gap count within `dq_gap_within_bps`, the persistence class, and per venue the gap asymmetry; survival (min of size now and at the next update, over size now, any decrease counted), cancel-to-trade (= flicker) and the flicker spike (z-score against a rolling baseline). A gap or spike with a sequence gap or an unhealthy feed is FEED_FAULT. APPROXIMATE, off by default, no rule reads survival or the spike yet.

## Execution cost model, follow-ups 1-5 (15 Nov 2026; report only, nothing committed; full text in out/integration/cost/G_RESULTS.md, rules FOLLOWUP_RULES.md)
Large sizes: T1 out to 400% of D10 (Bybit March 12 days, capture both venues; HOLDOUT not read again): displayed depth stays the better predictor at every size, effective depth worse (+0.003 to +0.29 bps MAE, more on 100 ms feeds); cost curve delta 0.69 over f 0.25 to 4 (0.53 for small sizes). Repeated hedging: with own consumption (per-level refill tau 3.5 s, an assumption) a 1 s spaced sequence of full-depth hedges pays 10.0 against 6.3 bps per unit, under 0.1 bps extra at 10 s spacing; thinner books and the capture are worse. T5 at 100 / 500 SOL on the capture with real Binance depth: time-slicing never pays (saves 0.005 to 0.05 bps, costs 0.3 to 0.75 bps in unhedged time at risk weights 0.5 to 1); E saves 0.17 to 0.22 bps of cost and loses at weight 1. T1 CAVEAT (owner 15 Nov): with ~100 ms books the outcome 0.1 s later is often the same or the next snapshot (97% on the Binance capture, ADA and MNT; on Bybit March it is read after about 64 updates), so the small error is partly BY CONSTRUCTION; T1 does not test other participants' reaction to our order, nor book changes below 100 ms.
CORRECTION: the G T5 fill rule counted prints at any price; fills are now price-aware (`--price-aware`), the G T5 gains are an upper bound and E's advantage at risk weight 1 disappears (fill rate of the rested part 55 to 65%, not 97%). At the probe's maker-fill moments the all-market hedge costs 2.30 bps against 1.76 at random moments; E is no better than all-market at weight 1. ADA / MNT (Bybit perp April, from ~/Downloads/bybit_data; no Binance depth exists): effective depth worse than displayed, the cliff flag is meaningless on ADA (tick 4.1 bps exceeds the 3 bps stretch limit; a rule defect, not fixed), error 2 to 4 times larger in volatile blocks on every coin. On the 100 ms feeds 97% of the 0.1 s outcomes are the next snapshot: the small T1 error is partly by construction. Perp queue validation plan: out/integration/cost/PERP_QUEUE_VALIDATION_PLAN.md (owner approval needed).

## Profile line (owner 16 Nov 2026)

* `perp_perp_maker_taker_v1_9` is **FROZEN** as the v1_9 reference (it was edited in place in five commits). Pinned by sha256 `f798ac62497da2f26b93c845b383ea5f47dd6d7409e6122c3f733d7b857be8cb` in `profiles/perp_perp_maker_taker_v1_9.freeze.json` (with v1_9s, unchanged), tested in `tests/test_audit_decision_a.py::FrozenV1_9`. A change is a new profile version, never an edit. `perp_perp_maker_taker_v1_8` stays as it is.
* `perp_perp_maker_taker_v1_10` = v1_9 + quote withdrawal ON (`arb.quote_withdraw`, hysteresis 1.5 bps ASSUMED, wider than the S0 band) + S0 repricing ON (`execution.primary.reprice`: band 1.0 bp, min interval 1000 ms, max age 15 s, amend first, queue hold; `source ILLUSTRATIVE_NOT_FITTED`) + hedge dust carry (`hedge_faults.dust_carry next_hedge`, alarm after 60 s ASSUMED) + the 1 s no-requote after a validity withdrawal (`arb.requote_delay_after_withdraw_s 1.0` ASSUMED) + the 5 s mark rule by the mark's own timestamp (`margin.mark_stamp own_timestamp`) + seeds as profile keys (`seed 7`, `hedge_faults.seed 11`, the current defaults) + the real-order amend guard flags in `decision_status`. A test lists exactly these keys. The profile named in the real-orders table and the testnet drill is v1_10. The new limits (Order 3), feed health (v1_11) and pair close (a separate switch, not in v1_10) come after.

**Hedge dust carry (owner 16 Nov; `hedge_faults.dust_carry next_hedge`, off by default).** A hedge chunk below the hedge venue's minimum quantity or notional is not sent and not unwound. It is carried in ONE signed balance per (hedge venue, instrument), shared by every plan (`HEDGE_DUST_CARRIED` once per carried chunk, with venue, signed exposure, price and plan). The next hedge on that venue is its own quantity plus the signed balance (an opposite balance reduces it; the lot rounding never loosens; what cannot be sent stays carried); the carried part taken in is journaled on the hedge intent (`dust_included`) and in `HEDGE_DUST_INCLUDED`. As soon as the balance alone reaches the minimum it is sent at once as an ordinary hedge chain (size-aware IOC cap, retries, unwind and alarm path), on the plan whose fill lifted it, or on a small dust-host plan when a price move did. The balance can never exceed one minimum order. The sub-lot remainder of a plan joins the same balance (no per-plan `HEDGE_LOT_RESIDUAL`, no persistent lot-residual alarm with the switch on). `HEDGE_DUST_ALARM` fires once when dust has been carried longer than `dust_alarm_after_s` (ASSUMED 60 s; it carries the `alert_context` fields, blocks no new risk, does not trip the breaker, and clears at zero balance). Carried dust is in the residual totals once (as `carried_dust_base`, in `total_residual_base`), not in any plan: the residual bound, the 5 s hold, the 30 s kill stage and the breaker's net-exposure trigger ignore it; anything not carried still trips. `RESIDUAL_LIMIT_BREACH` is recorded once per breach with the switch on. A restart keeps the balance (plan-store events `DUST_ADJUST`). Whether a reduce-only order is exempt from the minimum notional is UNVERIFIED and goes into the testnet drill; the dust hedge is not reduce-only and does not rely on it.

**Aggregate dust bound (F06, owner 20 Nov; `hedge_faults.dust_max_notional_usdt`, `dust_max_age_s`; absent in every profile before `perp_perp_maker_taker_v1_16`, where nothing is built; v1_16: 50 USDT and 300 s, both ASSUMED owner placeholders; needs `dust_carry next_hedge`).** The carried dust balances are valued in USDT per direction over every venue and instrument; only the SAME instrument is netted across venues (nothing else is netted), at the mid of a valid book of that instrument, else at the price the balance was last carried at. The bound is reached when either direction is at or above `dust_max_notional_usdt`, or a balance is older than `dust_max_age_s`. At the bound: (1) new risk stops: the session sends no new quote (`dust_bound` in the stop reasons, counted `signals_blocked`); hedges, unwinds, cancels and reduce-only closing quotes continue; (2) ONE alarm, `DUST_BOUND_REACHED` (reasons, long and short USDT, oldest age, the bounds, label ASSUMED, the alert context); (3) the remedy: the resting opening quotes are withdrawn once (`DUST_BOUND_CANCEL`), every balance that passes the hedge venue's own checks is hedged at once on the ordinary dust-host chain, and every balance that does not is reported once as `DUST_BOUND_UNSENT` (venue minimums); `DUST_BOUND_REMEDY` sums it up. It clears (`DUST_BOUND_CLEARED`) when the dust is back under every bound. In a session it LATCHES: with no new quote there is no maker fill to take the carried dust in, so it clears only by a price move that makes the balance sendable, an opposite closing fill, or a manual step. With one instrument on one hedge venue the 50 USDT cap cannot be reached (a balance never exceeds one minimum order, about 5 USDT on Binance): the age bound is the one that binds. No maker-venue reduce of the dust is built (with one instrument it is below the maker venue's minimum too). Where the carried dust is counted: the strategy net and gross exposure (risk, from the fills), the margin engine (from the fills), the A2 daily-loss equity (ledger positions) and the residual totals (`carried_dust_base`), because the carried dust is an unhedged maker fill; the breaker's net-exposure timer stays exempt (`session._net_abs`). End-of-day report: `hedge_dust_carry.bound` (episodes, signals blocked, quotes withdrawn, remedy hedges, unsent reports, largest dust per direction, the dust at the end).

**Private order streams (owner 23 Nov: "yes, build the private streams"; `crypto_stat_arb/private_stream.py`; OFF: a SESSION switch, not a profile key).** Switch: `LivePaperSession(private_streams=[...])` / `TradingSession.attach_private_stream(router)`; default None (nothing built, no key, no output row), refused outside a VENUE_TESTNET session with venue adapters. It is not a profile key because the real-order candidate v1_18 is pinned and `venue_testnet` refuses overrides; no profile changes and every replay, internal paper run and simulated adapter is unchanged. With it on, a real-order session reads Bybit's v5 private stream (`order.linear`, `execution.linear`) and Binance USD-M's user data stream (`ORDER_TRADE_UPDATE`), testnet hosts only (a mainnet host raises), and feeds each order message to the OMS as a PRIVATE_STREAM update after the OMS timers (`TradingSession.on_private_stream_message`). Dedupe: a stable update id per message (an exact repeat is suppressed); the fill is the largest cumulative over every source and the ledger books only the delta, so a fill reported by the stream and by REST is booked once and a late lower cumulative never lowers it; the stream carries no fee. Not applied, an immediate venue query owed instead (the tested query path decides): an order of an amend lineage, an unmapped status, a cumulative outside 0..quantity, an update the reducer refuses; a client id no OMS order has is counted and never ingested. Gap: DOWN until the venue accepts the login and subscription; any drop is DOWN (`PRIVATE_STREAM_DOWN`) and new risk touching that venue is refused (`NEW_RISK_HELD_PRIVATE_STREAM`, stop reason `private_stream`; hedges, unwinds and cancels never); on reconnect every live order on the venue is owed a query and the venue stays GAP until each has answered (`PRIVATE_STREAM_GAP_CLOSED`). Messages are held until the restart reconciliation has run. UNVERIFIED until a testnet run (owner's yes needed): the stream hosts, Bybit's auth details, the real field names, the client id across an amend, ordering against REST replies, reconnect behaviour, the latency gain. Tests: `tests/test_private_stream.py` (fake venues and fake websockets).

**Late maker fill after a kill (F06 c, owner 20 Nov; tests in `tests/test_core_hedge_scenarios.py` `LateFillAfterKill`).** A maker fill reported after a kill gets its hedge at once: the A2 / A5 kills cancel the quote but keep the plan open (`OMS.activate_kill_switch(keep_risk_reducing=True)`), the late fill runs the ordinary hedge path, and the hedge is risk-reducing, which the kill switch lets through (`LEGGING_CONTROL_OVERRIDE` with `GLOBAL:kill_switch`). Covered: kill then Filled, kill then partial, kill then restart then the late fill, and the default kill (manual, hedge unknown, liquidation), after which the late fill is closed too. Found and fixed behind a switch: a venue that CONFIRMS the cancel at a lower fill and reports the fill after (Bybit's cancel says CANCELLED with nothing filled when its order-state query is not yet visible; `testnet.py` Bybit `cancel`) closed the plan, and the later fill was refused and raised (`CLOSED_PLAN_UPDATE_REJECTED`), never hedged. `hedge_faults.late_fill_after_close: reopen` (v1_16; `refuse`, the old behaviour, by default and in every earlier profile): a fill reported for an order of a closed plan, with a cumulative quantity above what was booked, is booked once, `LATE_FILL_AFTER_CLOSE` is recorded (alarm, the alert context, the late quantity, counted `late_fill_after_close`), the plan reopens (PARTIAL, persisted `PLAN_REOPENED_LATE_FILL`) and the ordinary path hedges only the new part; a repeat of the same report is a duplicate.

**Per-pair close reservation and exit rules (F05, owner 20 Nov; `arb.close_reservation` and the exit keys, absent or off in every profile; `perp_perp_maker_taker_v1_16` writes `close_pairs: off` and `close_reservation: false` explicitly, so v1_16 and v1_17 do NOT close pairs; the production candidate `perp_perp_maker_taker_v1_18` (owner 20 Nov) turns pair close and the reservation on TOGETHER; every number ASSUMED).** (a) A PAIR is an entry plan (an arb package with a hedge leg); its pair id is its parent id. A closing plan (`close_pair`) reserves quantity on named pairs at its creation, oldest first (ASSUMED), each at most the pair's closable quantity on BOTH venues (its leg there less the outstanding reservations on it), in total at most the ledger position on each venue less every outstanding reservation there (a hand-closed or otherwise unknown change of position caps it), and at most the requested size: `CLOSE_RESERVED` (requested, reserved, capped, the allocations, the caps), persisted on the plan; nothing closable: `CLOSE_NOTHING_CLOSABLE` and the plan is refused. Pair legs are computed from the fills (the entry plan's own, less what closing plans' fills closed of it, allocated in order), never stored, so a restart rebuilds them; the allocation is rebuilt from `CLOSE_RESERVED`, the closing-plan marker from the hedge spec, and the beyond-flat alarm flag from `CLOSE_PAIR_ALARM`. The reservation holds until the closing plan is CLOSED; then what was not used is released (`CLOSE_RESERVATION_RELEASED`, closed and reserved per pair). The strategy sizes a closing quote from the OMS (`closable_quantity`) instead of |position| less resting closing quotes, so a pending amend can no longer be counted twice. (b) With the switch on, reduce-only is decided by the venue position when the child is built: the closing quote and the closing hedge are reduce-only only when they reduce the ledger position on their venue without crossing flat; an UNWIND is reduce-only only when it reduces (the reversal of a closing fill re-opens the position and is NOT reduce-only, else the venue would refuse it and leave the residual open). An entry hedge is never reduce-only. The simulated venue ignores the flag, so every case test asserts the flag of every child. (c) Cases with both venues reconciled at the end (`tests/test_core_hedge_scenarios.py` `PerPairCloseReservation`): partial maker close then partial hedge close (the rest completed on the hedge venue, reduce-only); partial maker close then a FAILED hedge close (unwound on the maker venue, not reduce-only; all of it closable again); a second exit while the first closes (capped at what is left, a third refused); a late entry fill during a close (a new pair, only it closable); a restart mid-close (reservation, closable quantity and pair legs equal; only the new part hedged); inventory partly closed by hand (capped at the venue position, flat and never beyond). (d) Exit rules (`ArbConfig`, read only with `close_pairs` on): `close_triggers` (default `[edge]`, the Order 3 B rule) and, each resting the closing quote at the maker touch whatever the edge (ASSUMED; post-only, nothing aggressive), `time_stop` (oldest open pair older than `max_pair_hold_s`, needs `close_reservation`), `funding` (a funding time within `funding_window_s + funding_close_lead_s` on either venue), `inventory_limit` (no inventory room left in the pair's opening direction), `margin_limit` (the A4 margin stop is active), `end_of_session` (UTC second of day at or after `end_of_session_utc_s`); `close_unfilled_after_s`: a closing quote resting longer is reported once as `CLOSE_UNFILLED` and left alone. The signal row carries `close_trigger`. (e) `CLOSE_PAIR_BEYOND_FLAT` stays 0 in every case test; the end-of-day report has `stop_quoting.close_reservation` when the switch is on.

**Account risk at start-up (F07, owner 20 Nov; `oms.session_limits.account_tier_check`, absent before `perp_perp_maker_taker_v1_16`; real-order and credentialed sessions only, a replay reads nothing).** (a) Each account's EFFECTIVE rules are read (read-only) into the account snapshot with source and time: Bybit from `/v5/position/list` (riskId, riskLimitValue, leverage, tradeMode, autoAddMargin, markPrice), `/v5/account/info` (marginMode) and the symbol ladder `/v5/market/risk-limit` (the row with the position's riskId gives the maintenance and initial rates); Binance from `/fapi/v1/leverageBracket` and `/fapi/v2/positionRisk` (Binance has no risk id: the bracket in force at the ACCOUNT leverage is reported as the risk id; maxNotionalValue is the tier limit; the initial rate is 1 / the account leverage, not the bracket's maximum). Every missing field is UNKNOWN, never defaulted (`testnet.account_rules_bybit`, `account_rules_binance`; adapter `account_rules`). (b) `margin.check_account_tier`: the session refuses to start unless, for every venue, nothing is UNKNOWN, the account tier limit covers the hard-cap notional (risk.max_position_base x the account's mark), the engine's tier at the hard cap has the account tier's maintenance rate, and the engine's initial rate is not below the account's (else the engine would under-reserve and the A4 denominator would be too small). Binance maintenance is read from the account bracket that covers the hard-cap notional (the leverage only bounds the notional). When the account's own tiers were read (A6), the engine's initial rate on every tier is raised to 1 / the account leverage (`margin.with_account_leverage`; a bracket's own rate is 1 / its MAXIMUM leverage, so before this the engine reserved at 50-75x for a 10x account and the A4 denominator was too small); with ASSUMED tiers a mismatch refuses. (c) The fee-rate snapshot (`account_fee_snapshot`) and the risk snapshot (`account_risk_snapshot`: verify_account, tier_table, account_rules) are separate keys of `paper_summary.json`; no balance and no account id is kept. Margin reserved for resting orders is counted on both venues (test); recorded, not changed: the reserved position is one signed sum per venue, so a resting bid and ask on the SAME venue would offset (the arb rests one side per venue). The A4 figures: `margin.max_usable_gross_usdt` (hard-cap notional per venue, the initial margin at it, the free margin A4 needs). Also fixed: the profile path used margin mode CROSS whatever the profile said (every profile says cross, so nothing changed).

**Amends for real orders (F04, owner 20 Nov).** (a) A post-only amend to a crossing price that ENDS the order is reported at once by the perpetual testnet transports, as the v1_15 simulator does: REJECTED for the amend, then CANCELLED for the order it targeted with the venue's cumulative fill (booked once by the cumulative reducer; `testnet.amend_ended_events`, the adapter reports it for the targeted order). The reason is `AMEND_CROSS_ENDED` (the simulator's text, pinned by a test) ONLY when the venue's own response or order record says post-only would take liquidity, quoted with the field and value (Bybit `rejectReason=EC_PostOnlyWillTakeLiquidity`; Binance code -5022); otherwise the true end state with reason UNKNOWN and the fields seen. An amend whose response really timed out keeps `AMEND_TIMEOUT` and the owed query in the journal before the venue's answer decides. (b) Fake venues with fault injection through the real-order chain (OMS, TestnetVenueAdapter, perpetual transport; `tests/test_perpetual_path.py` `F04bAmendFaultsThroughTheRealOrderPath`): crossing with and without the reason, an amend timeout (lost and landed), a disconnect during an amend (queries until the gateway answers), a duplicate Filled; the shared contract: one order ever placed, never two live primary orders, fills booked once. (c) Every real-order session ends with the amend journal audit (`session_audit.real_order_audit`, the rule moved from `new_backtest.session_replay.s0_audit`, which now calls it): `paper_summary.real_order_audit`; a non-zero two-live-orders, booked-twice or overfill count records ONE `REAL_ORDER_AUDIT_ALARM`. (d) The testnet drill (`scripts/testnet_amend_drill.py --profile`, testnet only) sets `oms.amend_enabled` directly; `testnet_amend_drill_passed` and `case2i_passed` stay false in every profile until the owner flips them, and they certify only the simulator, adapter and profile they were measured on.

**Dust bound, aggregate rule (Phase 2 F06 change, owner 20 Nov; `hedge_faults.dust_bound_rule`, default `latch` = the Phase 1 rule above, unchanged for `perp_perp_maker_taker_v1_16`; `aggregate` in `perp_perp_maker_taker_v1_17`; needs `dust_carry next_hedge`).** (1) The age bound blocks nothing: at `dust_max_age_s` a balance raises ONE `DUST_AGE_REACHED` (venue, instrument, signed balance, USDT, age, label ASSUMED, the alert context), again only after that balance has cleared; the balance is in the end-of-day report (`hedge_dust_carry.bound`) and in the operator summary (`paper_summary.operator_open_items`). (2) Only the aggregate notional bound (`dust_max_notional_usdt`, per direction, every venue and instrument, the same instrument netted across venues, valued as in Phase 1) stops new risk. While it is active the strategy is still asked; its opportunity goes out only when the hedge of its maker fill REDUCES the carried dust of a direction at the bound, on the quote's own instrument: carried dust > 0 (long) owes a SELL hedge, so the quote let through is a maker BUY (hedged by a SELL), which adds maker-venue exposure while its hedge takes the dust in. Every other new quote is blocked (`opportunities_blocked`; `loop_passes_while_active` counts the strategy passes, the Phase 1 figure). Note from the code: with the existing netting an OPPOSITE fill also clears the dust when the combined hedge passes the venue minimum; the rule allows only the reducing direction. At the bound the resting opening quotes are withdrawn once EXCEPT a resting maker quote whose hedge would reduce the dust (`resting_reducing_kept`); what is sendable is hedged at once, as in Phase 1. It clears by itself when both directions are below the bound: one `DUST_BOUND_REACHED` and one `DUST_BOUND_CLEARED` per episode (`state_changes`). A market-making (quote-book) strategy is still blocked whole while the bound is active (its quotes carry no hedge, so none reduces the carried dust). (3) End of session: every carried balance is an OPEN ITEM for the operator (`open_items_at_end` / `operator_open_items.carried_dust`: venue, instrument, signed base, USDT, age); no automatic order.

**Clock: offset limit, chrony source, monotonic session clock (Phase 2 F03, owner 20 Nov; keys of `oms.session_limits.clock_offset`, absent before `perp_perp_maker_taker_v1_17`, where A3 is unchanged).** (a) `max_offset_ms` (ASSUMED 5.0 in v1_17; the owner sets it): the gate checks the offset and the uncertainty SEPARATELY. States `ok`, `unknown`, `uncertain` (uncertainty above `max_uncertainty_ms`, 5 ms) and `offset` (|offset| above `max_offset_ms`). The offset is checked first: the chrony uncertainty contains |offset|, so a large offset raises both and is reported as `offset`. The offset checked is the measured offset plus the session-clock gap (below) minus, when the profile applies the host-offset correction (`time.correct_host_offset`, on in every session profile), the correction in force: the limit then applies to the RESIDUAL after the correction, and the limits report says so (`clock_gate.offset_limit.offset_checked`). The correction is the time monitor's low-quantile estimate of (receive - exchange); it corrects the feed-latency check only, never a timestamp. Both numbers are recorded with every evaluation: per-state counters with the largest |offset| and uncertainty, the newest in `last`, both on every `LIMIT_STATE` change, and one `CLOCK_MEASUREMENT` row per chrony reading in a live session. (b) `source: chrony`: `chronyc tracking` (human-readable; "seconds fast/slow of NTP time" gives the sign) is read every `chrony_every_s` (ASSUMED 60 s) into a measurement: offset = local minus NTP (fast = +), uncertainty = |system offset| + root dispersion + root delay / 2, measured at chrony's Ref time (its last update), so the 900 s age rule also catches a chrony that stopped updating (a chrony that polls less often than every 900 s goes `unknown` between updates). The 5 ms uncertainty and 900 s age stay. The venues' server time (best of 5 probes, every 300 s) stays as a cross-check only: a venue whose offset differs from chrony's by more than that probe's own uncertainty raises ONE `CLOCK_CROSS_CHECK_DISAGREE` per episode (`CLOCK_CROSS_CHECK_AGREE` when it ends); it does not stop quoting and never replaces chrony. (c) No fallback: chrony unsynchronised (leap status "Not synchronised", reference id 00000000 or stratum 0), absent, failing or missing a needed field gives NO measurement; the gate is invalidated at once (`unknown`, `CLOCK_SOURCE_UNAVAILABLE` row) and new quotes stop. A host without a working chrony (this development Mac: its chronyc does not start) does not pass; no limit is loosened. The parser follows the documented format and is UNVERIFIED until `ollog hostmeasure` records real output on the production host. (d) `monotonic_clock` (live sessions only; a replay runs on the data's timestamps and is unchanged): the paper/live session's clock is anchored once to the wall clock and advanced by the monotonic clock, so every interval and deadline (OMS, session, feed) ignores a wall-clock step; a change of the wall-minus-session gap above `step_threshold_ms` (ASSUMED 50) is recorded once as `WALL_CLOCK_STEP` (row and ledger alarm); there is no re-anchoring, and the gap is added to the gate's offset, so a step that leaves the session clock wrong stops new quotes through the offset limit. An injected clock (tests) is left as it is. (e) The latency figures (`singapore` preset, the pre-12 Nov measurements) stay ASSUMED and are labelled pre-migration in v1_17 until `ollog hostmeasure` (24 h: chrony records, REST and websocket latency per venue, cross-venue lead-lag, book publication interval; PUBLIC mainnet data, no keys, no orders) runs on the production host. `alignment.py` is not a time source: it merges per-venue streams by receive time (then exchange time, source time, venue, sequence, event id) and judges book age as now minus the last receive time; it never reads a clock, so it needs no change: with the monotonic-anchored session clock the receive stamps stay on one timeline.

**Size envelope, size ladder, capital (Phase 2 F02, owner 20 Nov).** (a) The per-symbol envelope (`out/integration/phase2/f02/ENVELOPE.md`, `envelope.json`) has one row per symbol and every cell labelled ASSUMED, MEASURED, APPROVED or NO DATA. Venue filters (tick, step, min quantity, limit / post-only / market maximum, min notional, open-order limit) come from one public read of Binance `exchangeInfo` and Bybit `instruments-info` (`contract_master.perp_envelope_filters`; current rules, not historical), Bybit initial / maintenance margin from its public `risk-limit` tiers at the account leverage (A8, 10, ASSUMED); Binance tiers need a signed call and are NO DATA (SOL: the v1_17 ASSUMED table). Market cells (within-cap arrival depth on the hedge venue, exit capacity) exist only for SOLUSDT, the one symbol with two-venue depth; every other symbol is NO DATA, never extrapolated from SOL. (b) The SOLUSDT size ladder (parents 1k to 50k USDT; child = parent capped at the 25,000 USDT clip cap, and child held at 1k while the parent rises): capacity limits follow the rung (the net ceiling, the per-venue gross at 2x the parent, the capital per venue); risk limits stay at their v1_17 values (order rate, hedge chain, dust bound, margin multiple, missing-mark kill, clock gate, participation); the daily loss stop keeps its per-SOL-of-clip rule. A rung that would need a looser risk limit is FAILED. Per-rung figures: `new_backtest.session_replay.size_rung_metrics`. (c) `oms.session_limits.margin_warning.stressed_move_bps` (v1_17: 190, ASSUMED: the largest 60 s trade move of 29 Oct 2026, 188.9 bps on Bybit, 183.5 on Binance): no new entry (the A4 stop, reason `stressed_headroom`) unless EACH venue funds, without a transfer, the initial margin of the hard cap plus every resting maker quote filling, and the exit of that notional at the stressed move; the need per venue is in the limits report (`stressed_headroom_need_usdt`). Absent: A4 as before.


**Real-order amend guard (owner 16 Nov).** With real orders (testnet, mainnet, paper with sends) a profile that reprices by amend sends no amend until `decision_status` records BOTH `case2i_passed` and `testnet_amend_drill_passed` as true; until then every reprice is a cancel and a fresh quote through all the gates (counted `amend_guard_cancel_instead`, labelled `REAL_ORDER_AMEND_GUARD`). Withdrawal is not restricted. Replays are not restricted.

**5 s mark rule (owner 16 Nov, v1_10 onward).** `margin.mark_stamp own_timestamp`: a mark older than 5 s by its own timestamp pauses new risk; nothing is re-stamped. Boundary: 4.9 s and 5.0 s count, 5.1 s is missing. Every earlier profile keeps `restamp` (a mark lives 9-10 s), labelled LEGACY in the manifest (`config_notes.mark_stamp`). Every session manifest records the effective seeds (`config_notes.effective_seeds`).

**Testnet drill (owner 16 Nov): the profile is `perp_perp_maker_taker_v1_10`.** Items the replays cannot settle, in this order: (1) whether a Binance reduce-only order is exempt from the minimum notional (Order 1 rule 8, UNVERIFIED: the dust path does not rely on it); (2) the amend drill on the testnet (place, amend, fill during AMEND_PENDING, reject, timeout, disconnect, duplicate Filled), after which `decision_status.testnet_amend_drill_passed` may be set to true; (3) `case2i_passed` is set only after the case 2i replays on v1_10 show every amend path acting on real amends, not on emptiness (see the coverage matrix row 2i v1_10). Until both flags are true every reprice is a cancel plus a fresh quote, counted and labelled `amend_guard_cancel_instead`.

**Feed health and clock (W1, owner 17 Nov; profile `perp_perp_maker_taker_v1_11` = v1_10 + the `feed_health` block; absent in every earlier profile, where nothing is built and every output is byte-identical).** OBSERVATION in v1_11: nothing in it changes an order.
* **State model** (`time_integrity.FeedHealthMonitor`, one per session): HEALTHY / DEGRADED / UNSAFE per (venue, instrument, stream). DEGRADED when the corrected venue-to-host delay is above `delay_degraded_ms` (500) or a BOOK stream is silent longer than `silence_degraded_ms` (500, the book age limit) or the host clock is UNSYNCED; UNSAFE above `delay_unsafe_ms` (2000) or `silence_unsafe_ms` (5000, the resubscribe trigger). Limits are strict (exactly at a limit is still the better state). Worse states apply at once; a better state needs `recover_s` (2 s) of observations that are all better (no flapping). A trade stream is judged on delay only (its silence is not a fault) and does not make the book stream healthy. Every threshold is ASSUMED. A venue reads its worst stream.
* **OWN_LAG** is a flag beside the state, not a state: a frame processed more than `own_lag_ms` (100) after its arrival (needs arrival stamping; 0 in a replay). A message whose own age is beyond a silence limit has the cause `own_lag`, not `silence`.
* **Records:** one `FEED_HEALTH_STATE` ledger event per transition (venue, stream, previous, state, cause, own_lag); a worsening carries the alert context. The report (`breaker_report()["feed_health"]`, the run's limits file, `paper_summary.feed_health`) has, per feed, events, rate, delay mean / p50 / p99 / max, the largest gap, bursts, own lag, episodes and seconds in each state. No delivery channel exists (alerts are ledger and log rows); a network sender needs its own decision.
* **Actions, both OFF in v1_11 and each waiting for the owner:** `feed_health.actions.block_new_quotes_on` and `withdraw_quotes_on` (none | UNSAFE | DEGRADED). Block: no new quotes while any feed is at or above the level (hedges, unwinds and cancels are never held); while a book is stale the existing book gate already stops the strategy, so the switch adds the cases the gate does not see (a delayed but fresh book, own lag, an unsynced clock, the recovery hold). Withdraw: at a transition to the level or worse every resting maker quote is withdrawn once. WITHOUT the withdraw action a resting maker quote stays live when the hedge venue's feed goes silent (quote validity never withdraws on an edge it cannot measure): this is the behaviour today and is now on record by test and by replay. `feed_health.feed_delayed_ms` (null) turns the existing blocking FEED_DELAYED flag on; the threshold (1000 or 2000 ms) is not decided.
* **Clock:** the A3 server-time probe is now also the host clock monitors' independent reference (`TimeIntegrityMonitor.record_clock_reference`; before, the monitor was fed only by its own low-quantile estimate, which cannot see a host clock ahead of the venue). The estimate is kept as a cross-check (`reference_cross_check` in the time report). Live only: a replay has no probe.
* **Fixes (no policy change):** a corrected-negative event beyond the delay limit is now FEED_DELAYED (the check used to be skipped for it; reachable only with a delay limit set); the live service's time monitor reads a real feed age with arrival stamping on (it was always 0, so STALE_FEED never fired; unchanged without arrival stamps, labelled LEGACY); `paper_summary.json` names the gate that acted (`book_integrity_gate_acting`, the service's) and labels the session's own block as not evaluated in a live session.
* **Recorder:** with arrival stamping on, each book wire record (`wire_schema_version` 1.1.0) and the trace row of its canonical event carry `receive_mono_ns`, the monotonic stamp taken at arrival (the same stamp as the A9 fix: no second stamp). The canonical `MarketEvent` is NOT changed (a new field there would change every recorded and replayed event file). Frames with no exchange time of their own are counted (`exchange_ts_substituted`; a Binance REST snapshot always is one). `LiveFeedSettings.feed_health_block` (on through `feed_health.recorder_health_block`) writes a `feed_health` block into each part manifest.
* **Data side (0.3b):** `quality_preflight.scan_venue_day_checks` records a venue feed restart (the update id back to 1 after a larger one) as `sequence_resets` with the time of the next full snapshot, and `data_manifest.gate` passes them on as `sequence_reset_windows`. The manifest writer (`scripts/queue_v2_manifest.py`) and the spot validation's hard-coded 04-23 window (another worktree) are not changed.
* **Report:** `feed_health_config_table` (session_replay) gives the effective feed-health settings of any profile through the loaders; a v1_11 run carries them in `config_notes.feed_health`.

**Pair close (owner 16 Nov, Order 3 B; `arb.close_pairs: reduce_only_quote`; OFF in every profile, v1_10 included: a separate switch for the owner's approval, measured on and off).** Maker-taker mode only, needs `count_pending_exposure`. While a pair is open (a net position on a maker venue), the strategy ALSO quotes the opposite maker side (a sell against a long, a buy against a short) for at most the open size less what a closing quote already rests for, by the SAME edge formula in the reducing direction (fees, S1 table, VWAP hedge, funding: the ordinary ask or bid evaluator with the size capped at the open size). The closing quote is a reduce-only post-only order (`ChildOrder.reduce_only`), and the hedge that follows a fill closes the other leg and is reduce-only. It never opens risk (the side is always opposite to the position and the size never above it) and never takes a position through flat: if a fill ever did (the position moved under the quote), `CLOSE_PAIR_BEYOND_FLAT` is a persistent alarm, once per plan (a real venue clips a reduce-only order; this platform's simulated venue does not). A resting closing quote is counted as `pending.closing`, not as pending exposure and not as a live opening quote, so the opening side is still evaluated. It passes every gate the opening quote passes: the risk gate and the layer reservation (as a package), the order-rate bucket, the clock and margin stops, the kill switches. Lineage (amend replacements stay reduce-only), the dust rule (a closing fill below the hedge minimum is carried) and the hedge minimum notional are the ordinary ones: the reduce-only exemption from the minimum notional is UNVERIFIED (Order 1 rule 8), so the closing hedge is validated at the real minimum. Counters and events: `CLOSE_PAIR_QUOTE` per closing quote, `close_pair_quotes`, `close_pair_beyond_flat`; the strategy counts `close_pair_signals`. With the switch off nothing is built and every output is byte-identical.

**Session limits (owner 16 Nov, Order 3; v1_10 onward; `oms.session_limits`, off in every earlier profile, byte-identical when absent).** Each limit has a profile key, a counter, one `LIMIT_STATE` event per state change (ACTIVE / CLEARED), a unit test and an injected replay case. They sit in `session.py` (A1-A5), `rate_limits.py` (A1 bucket), `time_integrity.py` (A3 source) and `testnet.py`, `sdk.py`, `paper_live.py` (A6, A8).
* **A1 order rate** (`order_rate: {per_s 2.0, burst 5}`): new maker orders and amends per venue, a token bucket on the event clock; skipped and counted, never queued. Hedges, unwinds, flattens and cancels never pass through it. It stacks on the window limiter (`oms.rate_limits`, which can queue); both apply. Under the amend guard the fresh quote of a cancel-plus-requote also takes a token.
* **A2 daily loss stop** (`daily_loss_stop_usdt_per_sol_of_clip: -5.0`): cash plus positions at the book mids (the replay's `equity_at_book_mids`; funding is not included) against the value at 00:00 UTC, or at the session start for the first evaluation (every 1 s of event time). At or below the limit (the key times the run's clip in SOL: -5 at 1 SOL, -25 at 5 SOL clip; the labelled "5.0 SOL gross per venue" run has a 1 SOL clip) it trips a latched kill switch with `keep_risk_reducing`: quotes cancelled, hedges and unwinds in flight finish, no new risk. Cleared only by a logged manual reset (`oms.recover_kill_switch`), which re-bases the daily baseline. A book that is not VALID gives no equity, so the check waits.
* **A3 clock-offset gate** (`clock_offset: {max_uncertainty_ms 5.0, max_age_s 900}`): no new quotes while the clock offset is unknown, older than `max_age_s` (ASSUMED; the probe repeats every 300 s) or its uncertainty is above 5 ms; hedges continue. The source is the venues' server time, read the way ollog does it (five probes, the lowest round trip wins, offset = server minus the local midpoint, uncertainty = half the round trip; the worse venue counts). `HostClockMonitor` is NOT a source (audit A1: its reference is the estimate itself). A session that can send real orders refuses to start without a clock source; a replay with no measured clock reports "not evaluable" (counted `clock_not_evaluable`) and is never blocked.
* **A4 margin WARNING stop** (`margin_warning: {free_margin_multiple 10.0, resume_hysteresis_s 5.0}`): a real margin WARNING (a buffer below its requirement; a WARNING that only means a missing price is the pause's business and A5's), or free margin below 10x the initial margin at the hard cap (gross per venue times the mark through the venue's tiers), stops new quotes; resumes after 5 s clear (ASSUMED).
* **A5 missing marks** (`missing_marks_kill_s: 60.0`): a margin price pause longer than 60 s trips a latched kill switch (same action as A2). This amends "the price pause never trips the kill switch" for v1_10 onward; earlier profiles are unchanged.
* **A6 tier table** (`tier_table: read_at_start`): real-order modes read the venue's risk tiers at start-up (Binance `leverageBracket`, signed; Bybit `risk-limit`, the symbol's tier ladder) and replace the ASSUMED margin tiers (`source ACCOUNT_READ`); the session refuses to start if they cannot be read. The endpoint shapes are from the public documentation and UNVERIFIED against the live endpoints (tested on hand-written recorded messages; the testnet drill confirms them). The Bybit endpoint is the symbol's ladder, not the account's selected risk limit: reading that is a drill item. Replays keep the ASSUMED tiers, labelled.
* **A7** is `arb.requote_delay_after_withdraw_s: 1.0` (Order 2).
* **A8 account check** (`verify_account: {enabled, margin_mode cross, leverage 10}`): at paper/live start-up `testnet.verify_accounts_for_start` requires one-way mode, the margin mode and the leverage of the symbol (Binance `positionRisk`, Bybit position list), and reduce-only acceptance, which is DERIVED from one-way mode and labelled UNVERIFIED (the check sends no order; the testnet drill sends one). Leverage 10 is ASSUMED (the instrument rule used in the replays). Refuses to start on any mismatch or failed read; a purely simulated session with no account does not run it and says so.
* **A9** is a measurement (`scripts/stress_feed.py`), not a switch; its two fixes (owner 17 Nov): the live recorder flushes at a bounded interval (`LiveFeedSettings.recorder_flush_writes` 200 write calls, `recorder_flush_interval_seconds` 0.25 s, the monitor tick for a quiet feed, always at part close and shutdown; the files written are byte-identical, tested against the old recorder's output), and **`feed_arrival_stamp`** (`oms.session_limits.feed_arrival_stamp: true`, a REAL_ORDER_REQUIRED row, v1_10 onward): each book frame is stamped at ARRIVAL, so a processor that falls behind shows as book age and a backlog beyond the book age limit resynchronises the connection (`FEED_BACKLOG`). It is a live-feed switch, off in every earlier profile and in the default `LiveFeedSettings`; a replay has no live feed, so no replay output changes. Result: see `out/integration/order3/ORDER3_A9_FIX_RESULTS.md` (the 10,000 events/s target is still NOT met on this Mac).
All of these are REAL_ORDER_REQUIRED rows; v1_10 meets every row, v1_9 and v1_9s meet none of the new ones and are refused for real orders.


## Session builder, journals, run record, replay interlock (W2a, owner 17 Nov 2026)

No profile changes with this step; nothing here alters a decision, an order or a fill.

**One session builder.** `new_backtest.session_replay.profile_session_rules` is the one place the profile's rules become `TradingSession` arguments: dispatch policy, maker venues, hedge policy, latency model, gate on every event, breaker, execution config, layer risk mode, intent journal, markout horizons, feed health, session limits. `SessionReplay` and `live_paper_setup` both call it, so a paper session and a replay of the same profile are the same session. `profile_safety_default` decides whether the profile's own breaker block and layer risk mode (enforce) are used: yes for v1_9 and later (recognised by `hedge_faults.silent_carry_bound: below_one_lot`), no for earlier profiles, which keep the replay defaults (count, no breaker). A paper session adds one argument only, the amend guard, which is read only when real orders are sent. Before this step a paper session ran without the breaker, the execution config, the layer risk mode and the intent journal. Not done: `live_paper_setup` still lives in `new_backtest` (the core reaches it by name from `cli.py`); moving it needs the profile loader in the core first.

**Durability policy, stated separately for the two kinds of file.**

| Files | Policy | What a hard kill of the process can lose |
|---|---|---|
| Recorder files: wire, raw, canonical, trace, trades (one or more rows per market frame) | The A9 bounded flush: every `recorder_flush_writes` write calls (200) or `recorder_flush_interval_seconds` (0.25 s), the monitor tick for a quiet feed, always at part close and shutdown | At most that window of the newest frames |
| Journals of a paper session: `paper/ledger_stream.jsonl` (every ledger event: decisions, orders, fills, state changes), `paper/session_intent_journal.jsonl`, and the non-EVENT rows of `paper/paper_timestamps.jsonl` | Appended and flushed PER RECORD (they are few) | Nothing |
| EVENT rows of `paper_timestamps.jsonl` (one per market frame) | The recorder's bound | The same window |

fsync (power loss, not process death) happens only with `durable`, and for the journals at the same bounded interval, never per record. `paper/journal_manifest.json` is written at start with `sealed: false` and rewritten at the normal end with `sealed: true`, the record counts and the largest time from an event to its row on disk; a recording whose manifest says `sealed: false` ended without finalize, and its journals hold every record up to that moment. `LivePaperSession(journal_stream=False)` writes none of these files. The intent journal still stops at 200,000 records; every record not kept is now counted, and the layer report carries `journal_truncated` and `journal_records_dropped` when the count is not zero.

**Replay interlock** (`replay_interlock`). A replay refuses to run on a session that is not `INTERNAL_SIMULATION` or that has an adapter other than the simulated venue, and refuses to write into a directory that is a live recording or sits inside one (`live_manifest.json`, `live_part_manifest.json`, `part-*`).

**Run record** (`write_run_record`, file `session_run_record.json`, written last). Every input file the replay actually opened, with its size, the sha256 of the file on disk and, for a gzip file, of its content; where the recorder's part manifest holds a hash for the file, that hash and whether the content equals it. Every output file with size and sha256. `data_start_ns`, `data_end_ns`, `wall_s`, `speed_x` (data seconds per wall second), the effective seeds, the Python version and the hash seed setting. The hashes are in this file and not inside `session_manifest.json`: a file cannot hold its own hash, and the wall time differs from run to run. The run wrappers' evidence files (safety events, limits and stops, participation, impact, stage trace) are written by `write_evidence` and `write_stage_trace` in the same module; `trace_rejects` is a profile key (false everywhere).

**Session compare** (`compare_sessions(dir_a, dir_b)`). File by file: a `.jsonl` file gives the first differing row and field; a `.json` file the first differing key path; anything else the first differing byte. `session_run_record.json` is left out, and `session_manifest.json` is compared without `run` and `manifest.release_identity`. It is a function of the replay module for now; the `session` mode of `scripts/compare_baselines.py` is not added (that script belongs to the gates session).

**Intentional non-determinism.** For the same input files, code and profile a replay writes the same bytes in every output file, in separate processes. What is allowed to differ, and is therefore outside the comparison:

* `run.wall_s`, the run record's `wall_s` and `speed_x`: wall time.
* `manifest.release_identity`: git commit and dirty flag, the code hash, absolute paths.
* Python's per-process string hashing. The run wrappers start Python with `-I`, which ignores `PYTHONHASHSEED`, so every replay runs with a different hash seed; the identity replays are byte-identical all the same, which is the evidence that no output depends on set or dictionary order. Setting `PYTHONHASHSEED=0` in the pool scripts would have no effect under `-I` and was not done; the run record states the setting.
* The seeds are fixed and recorded (`effective_seeds`: run seed 7, hedge-fault seed 11, the latency seed): they make the latency draws and the injected faults repeatable, not random.

A LIVE paper session is not deterministic and is not meant to be: it runs on the wall clock. Table of what must be equal between a paper session and a replay of its own recording, and what can only be compared as counts or distributions:

| Exact (must be equal, row for row) | Statistical (compared as counts, rates, distributions) |
|---|---|
| Input events and their order; the books | Processing time per event and per stage |
| Decisions: signals, quotes, withdrawals, reprices | Feed-control and feed-health transitions that come from the wall clock: a staleness timer that fires between two frames, a stalled event loop |
| Intents and their children; simulated acknowledgements, fills, hedges | Cancels caused by those transitions (`FEED_CONTROL_VENUE_CANCEL`) |
| Ledger economics: fills, fees, positions, cash, P&L | Start-up and shutdown rows (state before the first frame, the finalize-time reconciliation row) |
| Positions and residual at the end | Margin and kill-switch rows that follow from a stale interval (a missing mark) |
| | `ledger_event_id` (derived from the event's position in the ledger, so extra rows shift it) |

**The 860 against 837 ledger rows of the 8 Nov paper run (d7d-run2), explained.** The replay of 9 Nov was not stored, so the recording was replayed again (read-only) and its feed-control rows matched to the live ledger by venue, state and time. Of the 23 extra live rows, 17 are `FEED_CONTROL_STATE_TRANSITION`: 1 is a start-up row (the live session records Bybit as syncing before its first snapshot; a replay starts at the first frame); 16 are the two rows of 8 short stale episodes (22 ms to 1.9 s) that the live staleness timer saw between two frames and that ended at the next frame, where a replay, which evaluates the gate only at recorded events, sees a fresh book. The other 9 stale episodes are on both sides at shifted times (the live timer fires up to 3.8 s before the replay notices at its next event). 9 are `FEED_CONTROL_VENUE_CANCEL`, one per extra transition into the restricted state (8 episodes and the start-up row). 1 is `RMS_RECONCILIATION`, the last ledger row, written at finalize. The remaining difference is 4 rows the REPLAY had and the live run did not (1 kill-switch transition, 1 margin alert, 2 margin state transitions): every live kill-switch and margin-alert row, and 18 of the 19 live margin transitions, sit inside a stale interval or within 6 s after one, so they follow the stale intervals, which differ as above; these 4 could not be matched row by row because today's code no longer writes the 9 Nov replay (817 rows now: the mark rules changed on 11 and 16 Nov). No fill, order, position or cash figure is part of the difference.

**Paper parity on v1_10 (offline, 17 Nov).** Both wirings (the replay's session and an offline `LivePaperSession`, each built from the one builder) on 60 minutes of the 8 Nov recording, marks included: 757 ledger rows on each side, the same rows, positions, cash, plans and strategy counters. It rests on one signal and one quote that was withdrawn unfilled, so it is wiring parity, not statistical parity. One condition: the paper side's clock gate (limit A3) was given an INJECTED measurement. Without it the paper session logs one `LIMIT_STATE` and never quotes, because an offline run has no server-time probe and the gate treats an unknown clock as a stop (a replay is "not evaluable" and is never stopped). That is the gate doing its job, and it is also what a live v1_10 paper session from this Mac would do today: the probe's uncertainty is about 85 to 95 ms against the 5 ms limit (open owner decision). A LIVE paper run of v1_10 was not made (network use needs the owner's go-ahead).

## Incident capture (W2b, owner 17 Nov 2026)

Profile `perp_perp_maker_taker_v1_12` = v1_11 + the `incident_capture` block. It is read by the live feed service only (paper and live); a replay has no recorder and never reads it, so every replay output of v1_12 equals v1_11's. Without the block nothing is built and no directory is made. It records; it changes no decision, no order and no file of the session recording. No new source file: the capture is in `live_feed.py` next to the recorder, the diagnostics in `session_audit.py`.

**What an incident is.** A short window of the live recording, kept as a small recording of its own: `<session>/incidents/<id>/part-000001/` in the recorder's own layout (wire, raw, canonical, trades, derivatives, trace, quarantine: the same rows as the session's files), the paper journals of the same window under `paper/`, and `incident_manifest.json`. `iter_recorded_events` and the session replay open it with no change.

**Ring.** Every `mark_seconds` (5 s) the service takes a mark: the size of every recorder file and a copy of each venue's book. Nothing is buffered per frame: the rows are already on disk. A mark costs about 0.12 ms on this Mac with the real Binance book (about 3,300 levels).

**Window.** From the newest mark at least `pre_seconds` (90 s) before the trigger to `post_seconds` (5 s) after it; because the start is aligned to a mark it can be up to one mark longer than asked. The byte ranges between the two marks are copied in a worker thread, so the event loop does not wait for the copy.

**Seed books.** A window starts in mid-stream, so each venue's book at the first mark is written as the first row of `canonical.jsonl` and `trace.jsonl`: a BOOK_SNAPSHOT with `quality_flags: [SEEDED_AT_WINDOW_START]`. It is a COPY of the real book at that mark, never built. For Binance USD-M (deltas chain by `pu`) the seed's sequence is written as the next delta's first id minus one when that delta follows the seed (`pu` equals the book's sequence); the true sequence stays in `native.book_sequence`. A venue whose book was not usable at the mark gets no seed and the manifest says `NO_VALID_BOOK_AT_WINDOW_START`. A seed is constructed state: a window is never used for a profit figure.

**Trigger table** (`live_feed.INCIDENT_RULES`; each rule can be switched off in the block):

| Rule | Raised by |
|---|---|
| `feed_unsafe` | ledger `FEED_HEALTH_STATE` with state UNSAFE; the service's book-stream silence |
| `book_invalid` | a book entering GAP_DETECTED, INVALID_DATA, PRICE_ANOMALY or CHECKSUM_FAILED |
| `breaker_trip` | ledger `BREAKER_TRIP` |
| `kill_switch` | ledger `KILL_SWITCH_STATE_TRANSITION` to ACTIVE |
| `hedge_unfilled` | ledger `HEDGE_ALARM`, `UNWIND_EXHAUSTED_ALARM`, `HEDGE_LOT_RESIDUAL_ALARM` |
| `ghost_hedge` | ledger `HEDGE_LATE_FILL`, `LATE_REPORT_FOR_CLOSED_PLAN` |
| `unknown_order_state` | ledger `NEW_RISK_HELD_HEDGE_UNKNOWN`, `HEDGE_CHAINS_ESCALATED`, `AMEND_TIMEOUT` |
| `reconciliation_mismatch` | ledger `RECONCILIATION_DISAGREEMENT` |
| `limit_stop` | ledger `LIMIT_STATE` going ACTIVE |
| `manual` | a file named `TRIGGER` in `<session>/incidents/` (renamed when taken, not deleted) |
| `markout_worse_than` | NOT BUILT (needs the markout trigger, W7) |
| `venue_dislocation` | NOT BUILT (needs the dislocation episode record, W6) |

A trigger inside an open window joins that incident. A trigger within `cooldown_seconds` (30 s) of the last capture, beyond `max_captures` (50 per session) or for a rule that is switched off is counted and not captured.

**Never silent.** The manifest's `completeness` is COMPLETE or INCOMPLETE with the reason: `PRE_WINDOW_SHORT` (the session is younger than the window asked for), `POST_WINDOW_SHORT` (the session ended inside the post window), `MARK_GAP` (a gap between two marks inside the window: a stalled loop or an overload; the rows are still whole), `DISK_PRESSURE` (free space below `min_free_bytes`, 1 GiB: the window is not copied and the manifest is the record), `WRITE_ERROR`, `RECORDER_ERROR`, `SOURCE_MISSING`. The session summary carries every count (`incident_capture`).

**Manifest.** Rule, every trigger with its time and source, instrument, venues, the window (start, trigger, end, seconds before and after, what was asked), frame counts per stream, each file's sha256 and, separately, the sha256 of the copied rows alone (so the copy can be checked against the session's own files), the seeds, the source ranges, and a note that the window's wire file is a cut of the session's hash chain.

**The same cut offline** (`cut_recording_window`, command `incident-cut`): from a recording that already exists, plain or gzip parts, read-only on it. The seed is then the book rebuilt by applying the recording's own events up to the window start, and says so.

**Diagnostics on a window** (`session_audit.audit_incident`, command `incident-audit`): manifest, file hashes and row counts, every wire record's own hash, trace references, the books applied from the seed; with the source recording, the window's book state and sequence are compared with it event for event. A replay never writes into an incident (the replay interlock).

Not done in this step: a stored LIVE capture of each trigger type (no live session was run: it needs the network; the triggers are exercised by tests and the cut by the 8 Nov recording); the two triggers named above; a comparison report of decisions, orders, fills and ledger between a live incident and its replay (the window replay starts flat, so only the books are comparable today).

## Amend at the venue, exits and quote callbacks: the 2i fixes (owner 17 Nov 2026)

Found by case 2i on the MM route (MM session, 14 Nov) and the arb route. Each item has a test that fails on the code before the fix.

1. **Amend confirmation.** An amend counts only on the venue's report that the replacement is live at the new price (ACKNOWLEDGED, PARTIAL or FILLED). A REPLACED report alone is counted (`amend_replaced_reports`) and confirms nothing; a reject of the replacement is AMEND_REJECTED and the old order is queried. The REPLACE now carries the venue's book, as any maker order does: until 17 Nov it carried none, the simulated venue cancelled the old order, rejected the replacement ("no valid book at arrival"), and the OMS still recorded AMEND_CONFIRMED, so every confirmed amend ended the quote (73 of 73 on the MM route; every amend of the arb on v1_9s, v1_10 and later replays).
   The simulated venue amends IN PLACE, as Bybit does: every check (order open, quantity left, book valid at arrival, no cross) is made before the resting order is touched. A failed check rejects the amend and the order rests unchanged; a passed one moves the order to the new price with its queue place lost (conservative) and reports REPLACED then ACKNOWLEDGED. ASSUMED, not checked against the venue documentation: an amend of a PostOnly order to a crossing price is rejected and the order kept. The deterministic test venue follows the same rule.
2. **Every amend timeout ends in a venue query** about the old order (`VENUE_ORDER_QUERY`, purpose `amend_timeout`). The query waits while the router still holds a request of either order (a blackholed request is released at the reconnect), is retried while the venue does not answer, and is made whatever the local state is by then. Until it has answered, no new decision is taken on that quote: `request_amend` refuses (`REFUSED:amend_query_owed`) and `withdraw_quote` returns False (counted, `decisions_held_amend_query_owed`). Kill-switch and risk cancels are not held. Before the fix the disconnect variant of case 2i ended with no query at all.
3. **A lost amend is a timeout, not a reject.** When the venue says it never had the replacement (a query answers "unknown to venue", or a cancel sent for it is refused as "cancel target is not open"), the ledger records AMEND_TIMEOUT with `lost: true` and the old order is queried. The simulated venue no longer stores a refused cancel of an order it never had as that order's state (that is what turned a lost amend into AMEND_REJECTED in 3 of 6 MM cases).
4. **Market-making exits.** A quote or exit refused before anything was sent ends with its child REJECTED (ledger `ORDER_NOT_SENT_REJECTED`), not CREATED (which counts as live). A quote-book exit's UNWIND child is covered by its own package reservation and is no longer also counted as an open risk order (`open_risk_orders`, `locked_balances`): on spot that locked the same base twice, and a refused exit locked it for the rest of the day (740 and 2,201 asks refused from 04:35 UTC on the MM day). Quote-book plans only; an arb plan is unchanged.
5. **`on_quote_fill`** passes this fill's fee (`fee_delta`), not the order's running total (54 of 314 MM fills).
6. **Cost growth.** `Ledger.audit_order_fills` (run at every plan close) reads only the events recorded since its last call; its issues equal the full rescan's, in the same order (tested step by step against `audit_order_fills_full`). The quote callback pump reads the open quotes only. Outputs are byte-identical.
7. **MM interface.** `on_quote_amended(quote_id, price, ts)` when the venue confirms an amend (once; never on a request or a reject). `strategy.single_venue: true` declares a one-venue session: exactly one venue, and no default cross-venue strategy is built in it.
8. **Settings hash.** `MakerConfig.exclude_rpi_trades` is left out of the maker settings hash when it is off (like `depletion_ledger` and `participation_cap`), so every earlier profile's hash is again what it was before core 1509601 (v1_9: d8a79567..., equal to a v1_9 run of 13 Nov 15:11). `rpi_volume_excluded` is counted beside `rpi_trades_excluded`.

What this changes in replays: v1_9 and the frozen profiles have S0 off and send no amend, so their orders, fills and ledger are unchanged; their maker observations carry the restored settings hash (item 8). Replays of v1_9s, v1_10 and later that amend change: a confirmed amend now leaves the quote resting at its new price. Every earlier amend figure of those profiles (case 2i, the pair-close day with 23 amends, the 8-against-23 `amends_confirmed` open item, the rehearsal rows with an amend) is superseded and needs a rerun.

## Feed health actions, owner decisions of 16 Nov (queue item d, applied 17 Nov)

The W1 state model now lives in `crypto_stat_arb/feed_health.py` (`time_integrity` re-exports it). v1_11 carries the owner's decisions; v1_10 is unchanged; v1_12 follows v1_11. FEED_DELAYED at 1000 ms. No new quotes while either feed is DEGRADED or worse. At a transition of the HEDGE venue's feed (Binance) to DEGRADED or worse every resting maker quote is withdrawn, once per transition (`withdraw_quotes_scope: hedge_venue`); a maker-feed DEGRADED withdraws nothing by feed health (the book gate's own rules for a stale book are unchanged). UNSAFE on ANY feed cancels every resting quote and pauses new quotes until it recovers (`unsafe: cancel_quotes_and_pause`). OWN_LAG blocks new quotes (`own_lag: no_new_quotes`). Hedges, unwinds and cancels are never held. Every threshold stays ASSUMED and labelled; the time-of-day baseline is a later item; the A3 clock gate is unchanged. On the 29 Oct capture: 637 withdrawal triggers, 2 quotes withdrawn, 45,007 new-quote evaluations blocked, the two fills of v1_10 at 12:30 UTC replaced by two fills at 20:37 and 20:41 UTC (`out/integration/w1d/W1D_RESULTS.md`).

## Real-order session: order books from the live feed (queue item c, owner 17 Nov)

Design: `out/integration/designs/C_real_order_session_design.md`. A real-order session (venue adapters, e.g. VENUE_TESTNET) runs the profile's strategy on views fed from the LIVE feed, through `build_live_views` (`simulation/queue_adapter.py`): the one builder of the strategy's float view books and venue states, which the simulated venue (`build_queue_simulation`) also uses. The per-event feeder (`SimulatedVenueFeeder`) takes its simulated adapters as optional: a venue without one gets the view and state update only, so no simulated fill can exist in a real-order session; with every adapter present (replay, simulated paper) nothing changes. The queue simulator's books and executor stay replay and simulated-paper only. Real orders stay OFF: `LivePaperSession(real_order_strategy=True)` is required and nothing sets it (the CLI refuses `venue_testnet`); it is also refused while the profile misses a real-order requirement (`live_paper_setup(...)["real_order_problems"]`: empty for v1_10 and later, 11 rows for v1_9). The one session builder and the journals written as each record is made are W2a.


## Dislocation episodes, notify-only (W6, owner decision 5 of 16 Nov; built 17 Nov)

- Profile `perp_perp_maker_taker_v1_13` = v1_12 + the `dislocation` block. Every earlier profile has no block and builds nothing.
- `cross_venue.DislocationMonitor` watches the gap between the two venues' mids against a rolling baseline (median over `baseline_window_s`, sampled every `sample_every_s`). An episode opens when the deviation passes `open_bps` and closes after it stays under `close_bps` for `close_hold_s` (hysteresis), or when a venue is unobservable for `max_unobservable_s`, or at `max_episode_s`, or at the end of the run.
- Each episode is classed from evidence: DATA (feed not healthy, clock not synced, a book not valid, sequence gaps, own lag, feed delayed); VENUE_EVENT (persistence beyond the p99 of the non-DATA episodes, with at least `venue_event_min_baseline_n` of them, AND a venue signal from the derivative ticker); TRADEABLE (a positive net edge at size on the books at the open, books valid, a feed-health monitor present); otherwise UNCLASSIFIED with the reason. A DATA episode is never TRADEABLE. Without a feed-health monitor nothing is TRADEABLE.
- NOTIFY-ONLY: the monitor imports nothing from the OMS, risk or EMS; nothing reads an episode back; no action is wired into quoting or hedging. `fail_closed` is a definition (`FAIL_CLOSED_RULE`, the action it WOULD take is written on each record) and `fail_closed.enabled: true` is refused, as is `reference.enabled`.
- Outputs (only with the block): `session_dislocation_episodes.jsonl` (one record per episode, `decision: NOTIFY_ONLY`) and a `dislocation` key in the manifest. `dislocation_scan` runs the same monitor over recorded events offline; `false_alarm_report` counts what a fail-closed rule would have blocked. Every threshold is ASSUMED.

## Pre-trade estimate per order (W7 7.D only, owner 17 Nov)

- Profile `perp_perp_maker_taker_v1_14` = v1_13 + `cost_records.estimate_at_decision: true`. Every other `cost_records` key (shortfall, benchmarks, reconciliation, markouts, pair join) is NOT built and is refused at load.
- With the switch, each maker-taker `ArbSignal` carries `estimate`, read from the variables the gate used (never recomputed): the gross, naive, conditional and net edge and its reference price, maker and taker fees, the expected hedge move (inside the gross) and slippage, funding/holding, failure cost (`p_fail` x `loss_fail_bps`, ASSUMED placeholders), the safety buffer, the hedge walk against the touch and its basis (VWAP for size or touch), the maker half spread, and `total_cost_bps` with its terms. Impact, delay, fill probability and opportunity cost are `{"missing": reason}`: the arb strategy does not use them, and none is ever filled from the simulator's own fills.
- The primary (maker) intent record in `session_intent_journal.jsonl` and the signal row in `session_signals.jsonl` gain the key; the hedge intent joins through `parent_id`. The join from a fill is fill.order_id -> order.intent_id -> intent record; the layer's `signal_id` is its own serial, so `opportunity_id` is inside the estimate.
- It changes no decision: orders, fills and positions with the switch equal those without it; only those two files differ, by the new key. A paper session writes it through the same intent journal (flushed per record). The daily-partitioned 30-day store and its query helper are NOT built.

## Post-only amend to a crossing price ends the order (v1_15, owner 18 Nov)

- `MakerConfig.postonly_amend_cross`: `reject_keep` (default; every profile up to v1_14) rejects the amend and the order rests unchanged; `cancel_order` (v1_15) rejects the amend AND ends the order: the simulated venue cancels it, reports CANCELLED with what it had filled, and nothing rests or fills afterwards. This is what both testnets did on 17 Nov. ASSUMED: the venue's reply to the amend itself (the drill's REST path timed out); the end state is proven.
- Any other amend refusal (no valid book at arrival, target not open, nothing left) keeps the order as before.
- The key is left out of the fill model's settings hash while it is `reject_keep`, so every earlier profile's hash is unchanged. The case-2i audit counts `amends_ended_by_crossing` and `amend_queries_owed`.

## Production candidate v1_18 (owner 20 Nov)

`perp_perp_maker_taker_v1_18` = v1_17 + the candidate order: every built, relevant capability that a profile key can turn on is on. NOT FROZEN; the owner pins it. No core change, no new feature, no tuning; every value without data stays ASSUMED; the dust bounds (50 USDT, 300 s) are unchanged. v1_9 to v1_17 are byte-unchanged.

Changed against v1_17 (three keys):
- `arb.close_pairs: reduce_only_quote` and `arb.close_reservation: true`, always together (a test on the file, `tests/test_core_accounting.py` `V118CandidatePairClose`; no loader rule). Pair close WITHOUT the reservation keeps the Order 3 B sizing rule (|position| less resting closing quotes), which counts a pending amend twice.
- `arb.close_unfilled_after_s: 60` (ASSUMED, report only: `CLOSE_UNFILLED`, nothing aggressive).
- `arb.close_triggers` stays `[edge]`. `time_stop` and `funding` rest the closing quote at the maker touch whatever the edge, so they wait for the owner's decision; they are measured in the CASE profile `perp_perp_maker_taker_v1_18_case_exit_triggers` (`max_pair_hold_s` 3600, `funding_close_lead_s` 300, both ASSUMED), which is not a candidate and not for real orders.

Already on in v1_17 and unchanged: the aggregate dust rule, late fills after a close (`reopen`), the account tier check, the clock gate (chrony source, offset and uncertainty limits apart, monotonic session clock), arrival stamps, the 16 Nov feed-health actions, the session limits, stressed headroom (190 bps), `postonly_amend_cross: cancel_order`, dust carry, quote withdrawal, S0 repricing, the participation limit, the breaker, dislocation episodes (notify only), the pre-trade estimate, incident capture. The amend journal audit at the end of a real-order session and the exchange marks from derivative frames have no key (always on where they apply); the captured-depth counter is on by default in flag mode; `maker.exclude_rpi_trades` (false) is listed in every run record.

`decision_status.testnet_amend_drill_passed` and `case2i_passed` are TRUE in v1_18 only (item 7, owner 20 Nov). Evidence: the v1_15 drill, the five fake-venue fault tests, the dense 2i case, N1 and N2 not on the arb path. They certify only the v1_15 simulator rule, the perp testnet adapters at core b00d80e and this profile line, and change nothing on a replay (both-false against both-true on 29 Oct). Real-order sessions are still not started: Binance testnet leverage must be set to 10 first; no key use or real order is authorised by the flags. The CASE profile and v1_9 to v1_17 keep them false.

OFF BY DECISION: the level 3 ImpactOverlay price shift (`own_impact: overlay`, the shadow book of our own taker consumption, is as in v1_17); `arb.block_on_toxic` (did not pass the 10 Nov holdout); dislocation `fail_closed` and `reference` (no false-alarm rate yet); the fill-range rule and gap-aware tactic choice (ASSUMED thresholds, the arb hedge does not use them; no profile key); dynamic or split routing (not connected to live decisions); captured-depth refusal mode (flag first). Depth-quality evidence (`venue_state.depth_quality`) is a replay setting the core session never reads, so it is not set.

Limits: a live-data session on a host without chrony cannot quote under v1_18 (the clock gate has no fallback), so every live-data run needs the production host. Evidence, NEEDS CODE items and gates: `out/integration/v118/V118_RESULTS.md`.

## Phase 3 batch 1: timing evidence and routing evidence (owner 21 Nov)

- **A5, event order.** Two exchange-time events on two venues are AMBIGUOUS when |t_a - t_b| <= u_a + u_b (PROPOSED rule, owner decision 5), on timestamps corrected by each venue's own measured offset; u = that measurement's uncertainty + the venue timestamp resolution (NOT_RECORDED when not recorded: the window is then a lower bound). Only a server-time probe of that venue bounds its clock against another venue's; a host chrony reading or a replay gives NOT_EVALUABLE, never a number. Two receive times on our host are ordered exactly by the monotonic clock and reported separately. Core `time_integrity.py`; nothing calls it in a session yet.
- **A1, causal intervals (observe-only, ON in v1_18).** Per hedge chain: decision to maker send, send to ack, ack to fill, fill to hedge send, hedge send to last hedge fill (LOCAL) and send to venue match (CROSS), from the router trace and the ledger; count, p50, p99. In a replay every time is the simulated clock and latency model (MODEL_DERIVED, not a measurement); host and network path NOT_RECORDED unless recorded. File `causal_intervals.json` (profile key `causal_intervals`). The core latency report and `order_timestamps.jsonl` exist on the paper and run_backtest paths only.
- **B1 to B3, routing evidence (pure, not wired).** Eligibility per venue and role with a reason code per failed check (a check with no reader is NOT_EVALUABLE and fails unless named); a cost score whose terms each name where they already live (the hedge slippage is the VWAP walk for the size, so no separate impact term); every ordered (rest, hedge) pair of N venues with rest != hedge; the best route is COUNTERFACTUAL and the fixed route trades. The route record carries its as-of inputs and a hash chain: TAMPER-EVIDENT (a changed, removed or reordered record fails verification), not tamper-proof. `assign_rest_hedge` (two venues) is unchanged.
- **Hedge block (to be built):** `max_slippage_bps` replaces `max_slip_bps` (15.0, ASSUMED) and is the same limit PER ATTEMPT, measured from the touch at send time; a touch that moved past the planned price is logged HEDGE_TOUCH_PAST_PLANNED_LIMIT and is not bounded by it; each retry re-takes the cap; `slack_bps_floor` (5.0) stays its own cap-rule key; `unwind_band_bps` is separate. No total-slippage budget field (owner 21 Nov).

## Profile lifecycle and the one candidate (owner 21 Nov, single-candidate order PART 2)

- Every profile file has a lifecycle (`crypto_stat_arb.config.PROFILE_LIFECYCLE`), a field of its own beside REFERENCE / CONTROL (the accounting route, unchanged; v1_1 stays the CONTROL): CANDIDATE (`perp_perp_maker_taker_v1_18`, the only one), FROZEN_BASELINE (v1_2, v1_9: the two with freeze files), ARCHIVED (every other arb profile, the exit-trigger case file included), OUT_OF_SCOPE (legacy_v0, the two spot profiles). No new numbered or case profile files: a file not in the registry fails the tests.
- A session that sends orders (VENUE_TESTNET: paper with sends, testnet) starts only from the CANDIDATE; the core session refuses any other profile. Mainnet has no path. Paper without sends may run any profile; its summary says which lifecycle, and only the candidate's output is candidate evidence. An ARCHIVED replay says ARCHIVED_PROFILE (release identity and at start).
- Replays run through `python -m new_backtest.batch_backtest session`. A run override (`--set a.b=value`) needs a case label (`--case`); the overrides, the label and the effective-settings hash (the profile after overrides) are in the release identity and the run record, the profile file hash is unchanged, and the session comparison treats a different effective hash as a difference.
- The candidate sets `session_economics: true`: the session replay also writes the core economics files and the economics gate's verdict, as the paper session does.


## Item 6: testnet command, the common session files, the non-edge close withdrawal (owner 21 Nov)

**(a) Testnet command.** `crypto-stat-arb live-paper --execution-mode venue_testnet --real-orders-testnet --strategy-setup new_backtest.session_replay:live_paper_setup --strategy-profile perp_perp_maker_taker_v1_18 --config CFG --max-runtime-seconds N` (no `--queue-sim`).
- Without `--real-orders-testnet` it refuses, as before.
- Every refusal that needs no account runs before any secret is read:
  - the config's origin is not the `--strategy-profile` (the lifecycle check reads the config's origin, so the two must be the same profile);
  - the profile is not CANDIDATE;
  - `real_order_problems` is not empty;
  - an amend proof (`case2i_passed`, `testnet_amend_drill_passed`) is not recorded;
  - there is no `oms.session_limits`;
  - the clock gate names no source;
  - `--max-runtime-seconds` is missing.
- Then the adapters come from `cli.TESTNET_ADAPTER_FACTORY`, called once. The keys come from **environment variables** (owner 21 Nov): `BYBIT_TESTNET_KEY`, `BYBIT_TESTNET_SECRET`, `BINANCE_FUT_TESTNET_KEY`, `BINANCE_FUT_TESTNET_SECRET` (`testnet.TESTNET_KEY_ENV`).
  - A missing variable refuses before any request; the message names the variables, never a value.
  - The source is labelled testnet-only and non-production (`EnvironmentTestnetSecretManager`, broker `production=False`). A variable is read at each request and not stored.
  - The broker's metadata and access audit (no secret) go to `OUTPUT_DIR/testnet_credentials`. Testnet hosts only.
- The account start-up checks (A8 account, A6 tiers, F07 rules, the fee check) then run on the venues' answers, before any order.
- Bounds come from the profile's `session_limits`: the order rate, the daily loss stop and the latched kill switch. Flatten and cancel-all start `--flatten-lead-seconds` before the run length ends.
- The terminal shows aggregates only. Order-level files stay in the run directory.
- Tested with fake adapters only.

**(b) The common session files (guard B).**
- `session_replay.COMMON_SESSION_SET`: `session_orders`, `session_fills`, `session_signals`, `session_intent_journal`, `session_pair_economics` (.json, .jsonl), `economic_reconciliation.json`, `funding_report.json`, `latency_report.json` and `session_manifest.json`.
- `session_decision_events.jsonl`: absent means none.
- One function builds the rows (`session_records`) and one writes them (`write_session_common`), for the replay and for the paper session. The paper session's writer comes in through `live_paper_setup` (`session_writer`), so the core imports no backtester.
- The paper session's manifest has no replay-only sections.
- The replay's `latency_report.json` is the core report, with the host's wall-clock stage timings left out (counts only), so a replay repeats byte for byte. Switch `latency_report`, observe-only, on in v1_18.

**(c) Non-edge close withdrawal.**
- `arb.close_withdraw`: `all` (the default, every profile) | `edge_closes_only`.
- With `edge_closes_only`, a resting closing quote whose signal's `close_trigger` is not `edge` is exempt from the validity withdrawal and from the funding-window blanket withdrawal. It lives until its order lifetime, and `close_unfilled_after_s` reports it.
- Counted in `breaker_report.close_withdraw`.
- It needs `close_reservation`.
- It changes behaviour, so it is OFF in v1_18; time_stop stays off.

## Phase 3 B4/B5: shadow routing (owner 21 Nov)

`execution.routing.mode`: `fixed` (absent, every profile: the first maker venue rests, the other hedges) | `shadow`.
- **What shadow records:** each passive primary and hedge decision adds one route record: eligibility (B1, the 9 checks with reason codes) and cost (B2) of every (rest, hedge) pair, with the B3 hash chain.
- **Inputs:** read from the session's own state by `TradingSession.route_inputs`, one rule for replay, paper and live:
  - book state and feed health;
  - the instrument master;
  - positions against the gate's venue cap;
  - the router's quote share of the rate-limit window (read-only);
  - the fee schedule;
  - the hedge book's VWAP walk for the size.
- **Not recorded:** a taker primary, an unwind or a flatten. These keep their venue.
- **Not evaluable:** account, position mode and margin reservation have no reader for a counterfactual route. They are passed and listed in `not_evaluable_passes`; cost terms with no reader are listed as not evaluable by the score.
- **The order flow is unchanged:** the fixed route trades, and `best` is COUNTERFACTUAL. A provider error is counted (`route_record_errors`), never raised.
- **Refused at load:** `dynamic_role` (MAKER_MODEL_NOT_PERP_CALIBRATED, until the owner decides at Part D) and `split` (Part D).
- **Hash:** absent from the execution hash while fixed.
- **Manifest:** `execution_layer.layer.routing` gives the record count, the chain head, and how often `best` differs from the fixed route.
- **Not built:** the B5 item "one action per market state with a reason code" (a policy table) is NOT DONE.

## Phase 3, parts 2 to 5: budget blocks, cap and schedule, route record file, hedge schedule (owner 21 Nov)

**Part 2, budget blocks.** `execution.budgets.hedge {retries, max_slippage_bps}` and `execution.budgets.emergency {unwind_attempts, max_slippage_bps}`. The key path is the coordinator's engineering call (21 Nov), reversible while the blocks are off.
- **Mapping, one to one, no new counter:**
  - `hedge.retries` -> `hedge_faults.max_retries` (HedgePolicy.retry_limit; its causes are listed in the `retries` section);
  - `hedge.max_slippage_bps` -> `execution.hedge.max_slip_bps` (15.0, per attempt, from the touch at send time; `slack_bps_floor` stays its own key);
  - `emergency.unwind_attempts` -> `hedge_faults.unwind_max_attempts` (the PLAN counter; FLATTEN_MAX_ATTEMPTS 20 and the breaker's `tripped_unwind_retries` stay outside);
  - `emergency.max_slippage_bps` -> `hedge_faults.unwind_band_bps` (15.0). It sets THREE things: the OMS unwind price, the breaker flatten band and the risk-gate band.
- **One source of truth:** blocks absent = the old keys rule. A block set = its fields rule and are written into their old keys. An old key written with a different value refuses at load, naming both. A field left out keeps its old key.
- **Refused at load:** an entry block (it stays absent), an unknown block or field (including `max_seconds`), and a bad value.
- **Manifest:** when a block is set, `config_notes.budget_blocks` shows each value, its source, and the governing deadlines: the shared residual clock, and `kill_after_ms` 30,000 (FIXED_IN_CODE).
- **Hashes:** the execution hash is unchanged with blocks at the mapped values; the effective-settings hash records the block.

**Part 2, the shared residual clock.** `oms.residual.max_residual_age_ms`, default 5,000 when absent (every profile; no hash moves).
- **Uses:** the hedge chain age (ESCALATED at the limit), the plan residual duration bound, the unwind urgency (AGGRESSIVE past it), the working-unwind wait, and the OMS policy report.
- **Refused at load** when longer than the breaker's `net_exposure_s`. Every current profile passes.

**Part 3, cap `dynamic` and the hedge schedule.**
- **Cap rules:** `execution.hedge.cap` must be one of touch_slack, size_aware, conditional_edge_breakeven, breakeven_plus_buffer, dynamic. An unknown value is refused (no alias `fixed`).
- **`dynamic` at load:** it needs both blocks' `max_slippage_bps` and the shared residual clock set, or the profile refuses to load.
- **`dynamic` at runtime: NOT DONE.** The dynamic quantile is not fitted (it needs A1 timing numbers from the production host). Every runtime (session replay, paper, testnet, the old loop) refuses it. No value is invented.
- **`execution.hedge.schedule`:** `fast` (default, also when absent; absent from the hash) | `capped_chunks` | `slices`.
- **Non-fast schedules at runtime: NOT APPROVED.** Scheduled hedge slices in the OMS (9B) are not built. Every runtime refuses them.

**C5, the hedge schedule function** (`ems/venue_selector.py`, pure; called by no session).
- `hedge_schedule(qty, mode, lot, ...)`:
  - fast: `[(0, qty)]`;
  - capped_chunks: pieces of `chunk_qty`, one every `chunk_interval_s`;
  - slices: N pieces over T on an AC-SHAPED trajectory with `kappa_h` set by the caller (linear at 0). This is not Almgren-Chriss fitted from risk aversion, volatility and impact.
- Pieces are lot multiples that sum exactly to the quantity; a piece below the minimum merges into the next.
- `schedule_refusal`: the last piece plus one round trip must fit inside the shorter of the residual clock and the breaker's `net_exposure_s`, checked before the first send.
- The parameters are the caller's, not profile keys.

**Part 4, the route record file.** `session_route_decisions.jsonl`, written only in shadow mode.
- One record per line, each with its hash and the previous record's hash; `verify_route_chain` checks the file as read.
- The run record hashes the file like every output.
- Past `ems.layer.ROUTE_RECORDS_MAX` (200,000), records are counted as dropped. The file ends with `{"truncated": true, "records_dropped": N}`, and the manifest's `execution_layer.layer.routing` shows `truncated` and `route_records_dropped`.
- A paper session writes the file through the same writer.

## Phase 3 batch 3: entry refusal on hedge depth (C3), the policy table (B5), stale-rule book ages (C4), the parity report (owner 23 Nov)

**C3, `arb.entry_hedge_depth_check`** (`off` default, every profile; CHANGES ENTRIES, OFF in v1_18).
- `refuse_short`: an entry whose hedge quantity does not fit inside the hedge cap's bound on the recorded hedge book at the decision is refused (reject `hedge_depth_short_at_cap`). The bound is `arb.entry_hedge_depth_cap_bps`, copied from `execution.hedge.max_slip_bps` (the size-aware cap never goes further past the touch); a profile with neither refuses to load.
- Depth SHORT (the book shows a level past the cap price) is kept apart from depth UNKNOWN (the visible book ends inside the cap with less than the quantity: a captured or best-bid/ask-only book). `refuse_short` counts unknown (`hedge_depth_unknown_at_cap_admitted`) and admits; `refuse_short_and_unknown` refuses it (`hedge_depth_unknown_at_cap`).
- The entry already sizes the quote from the visible hedge depth inside `max_walk_bps` (times `depth_utilisation`), so the check can refuse only when the walk band is wider than the cap bound. In v1_18 (2 bps band, 15 bps bound) it never refuses. No synthetic depth: the recorded book only. Valid on captures with real hedge-venue depth (29 Oct 2026); not on March 2024 (Binance best bid/ask only) or Oct 2024 (the Binance "book" is a trade copy).

**B5, the policy table** (`ems/tactics/base.py` `POLICY_TABLE`; observe-only, read by nothing at run time).
- One row per market state: (action, reason_code, component, status). Actions: maintain, amend, cancel, reduce, pause. Status: BUILT (acts in v1_18), BUILT_OFF (exists, switch off), NO_CONSUMER (observed or named, nothing acts).
- The reason code is the string the component itself writes. The test finds it in the named function; the cheap components are driven, and their answer must equal the row.
- A NO_CONSUMER row (book thinning, dislocation, toxic flow) fails its test once a decider reads it, so the table cannot fall behind silently.

**C4 remainder.** A `stale_rule:*` withdrawal's `QUOTE_WITHDRAWN` record carries `book_ages_ms {maker, hedge}`. Every other withdrawal record is unchanged. The re-check of resting quotes on risk changes is NOT BUILT.

**Parity report** (`batch_backtest parity`).
- Beside the row files it compares the strategy counters and the closed-gate windows (feed health, breaker, session limits; the live book-integrity gate is listed as live-only) and the time-integrity block counts.
- `verdict` is NOT_EVALUABLE (`equal` null) when neither side had a signal, an order or a fill; otherwise EQUAL only when every part agrees, else DIFFERENT.

## Phase 3 batch 4: the cap `dynamic` mechanism (C1) and Part D's D1 and D2 on fake venues (owner 23 Nov)

**C1, cap `dynamic` takes a fitted table as an explicit input.**
- The table is named in the profile: `execution.hedge.dynamic_table {path, sha256}`, read only with `cap: dynamic`.
- While it is absent, every runtime refuses cap dynamic as before (RUNTIME_REFUSED_CAP).
- The loader (`ems/layer.py` `load_dynamic_cap_table`) checks the file's sha256 and refuses:
  - a table whose `status` is not FITTED (no value is invented);
  - a table without `source` or `delay_basis`;
  - a quantile outside (0, 1);
  - empty, unordered or bad rows;
  - any regime but `all` (the hedge path has no regime provider: NOT BUILT).
- The cap (`hedge_cap_dynamic`): the hedge touch moved against us by the row's `cap_bps` for the hedge size, never past `max_slip_bps`, on the venue's grid without loosening.
  - A size beyond the table is capped at the absolute limit and counted (`hedge_cap_dynamic_beyond_table`).
  - The OMS records every decision as `HEDGE_CAP_DYNAMIC` (the table's sha256, the row, the cap).
- Only the session runtime's OMS prices from the table. The execution layer refuses cap dynamic unless its caller says so (`oms_prices_dynamic_cap`, set by the session when its hedge policy holds a table). So the old backtester loop refuses it even with a table, rather than run with another cap.
- No fitted table exists (it needs the A1 numbers from the production host), so no profile can run it yet.

**Parity report, offsets.** When both sides have the same number of windows for a gate, each pair's start and end offset (paper minus replay, ms) and the largest one are listed. Equality stays strict; the offsets only tell a clock skew apart from a structural difference.

**D1, candidate reservations** (`ems/risk.py` `ReservationBook`; read by no runtime).
- One parent may reserve its leg on every candidate venue at once: all or none.
- At fill time the chosen venue is checked again against what everything else holds now. The unchosen candidates are then released.
- A split across venues is not atomic: each piece is its own intent.

**D2, fallback and per-order hedge checks** (`ems/venue_selector.py`; read by no runtime).
- `route_fallback`: the dynamic choice when it passed its fill-time check. Otherwise the fixed pair, but only if it is eligible NOW on every B1 check (NOT_EVALUABLE never passes). Otherwise NO_ROUTE: block new entries and leave the reduction path to run.
- `hedge_order_problems`: the maker and the hedge are never the same contract on the same venue, and a hedge is a capped IOC (never GTC, never uncapped).
- `dynamic_role` and `split` stay REFUSED. Wiring D1 and D2 into the OMS waits for them (D3, D4).

## Entry size under Option 2 (Step 4, owner 2 Dec 2026; every switch OFF in v1_18)
- **`arb.entry_size_rule`**: `walk_band` (default, today) sizes at `depth_utilisation` × the depth within `max_walk_bps` of the hedge touch. `hedge_cap` sizes at min(the visible depth of the side, `depth_utilisation` × the depth within the hedge cap's own bound `entry_hedge_depth_cap_bps`, which is `execution.hedge.max_slip_bps`, 15 bps ASSUMED). `hedge_cap` requires C3 (`entry_hedge_depth_check` `refuse_short`, the default to use, or `refuse_short_and_unknown`); the strategy and the profile loader refuse it otherwise. Our own unrefilled takes are NOT netted at the decision (P2 (b)); every sizing record and the run's manifest say `own_unrefilled_netted: false`.
- **The bound is placed on the price grid** the way the OMS cap is (Decimal, then rounded without loosening: a sell hedge rounds up, a buy hedge down). This applies to C3 and to `hedge_cap` (P1). Before, the float form dropped a level at a bound that lands on the grid (touch 100.00, 15 bps). `walk_band` keeps its float band (unchanged, v1_18 byte-identical).
- **The interlock:** under `hedge_cap` the size never exceeds the depth inside the bound C3 checks, so C3 refuses only when the two read different books or own-take netting.
- **`arb.edge_size`**: `pre_participation` (default, today) walks the edge at the size before the participation cut; `final` (2b) at the size the quote will have.
- **`arb.sizing_record`** (P3, observation only): each maker-taker signal carries `sizing` (depth, inventory or close, clip and participation caps, the binding one with ties, the rule and bound). The maker-taker paths count `clip_binding`; until this switch is on, the coverage table's maker sizing fields are false zeros on maker-taker runs (`out/integration/option2_tier1_holes_30nov/CLIP_BINDING_FALSE_ZERO_READERS.md` lists the reports that read them).
- No size search (2c).

## The speed controllers: state, actions and risk (Block G items G4 and G5, owner 11 Dec 2026; every switch OFF in every profile)
Three callers of one pure function, `venue_selector.adaptive_child`:
- **Hedge leg**: `execution.hedge.adaptive_schedule`, solved in `OMS._hedge_adaptive_decide`.
- **Pair parent**: `sor.parent.algo.adaptive`, solved in `TradingSession._sor_adaptive`.
- **One-leg parent**: the same parent controller with `sor.parent.one_leg`.

Each rule names the function and the test that pins it. **NO TEST** marks a gap; the gaps are listed again at the end. This section describes the code as it is; it changes nothing.
Tests: FT = `test_fill_triggered.py` (HLC = `HedgeLegControllerOrder11Dec`, OLC = `OneLegParentChildOrder11Dec`), P3 = `test_phase3.py` (S7F = `SorPart7Fix`, P2E = `SorPart2ParentExecutor`), VS = `test_venue_selector.py` (S1 = `AdaptiveChildS1`, N4 = `ControllerCorrectionsN4`), CHS = `test_core_hedge_scenarios.py`, EL = `test_execution_layer.py`.

### The plan and the re-solve
- At each decision the controller plans over `tau = min(T*, time left)`, sends only the first child, and solves again from where it stands at the next decision.
- With constant inputs it reproduces the fixed sinh curve **only when T* is at least the time left** (VS S1 `test_s1_c_constant_inputs_reproduce_hedge_schedule_slices_to_the_lot`).
- The even split is the special case of zero urgency (no risk or lambda 0), not the result of a long T* (VS S1 `test_s1_b_kappa_zero_splits_what_is_left_evenly_over_the_time_left`).
- When T* is below the time left, each re-solve plans a fresh T*, so with constant inputs every child is the same fraction of what is left. The path does not end at T*. It ends by rounding to the lot, the minimum child, the message limit, or the rule that the last decision takes the rest. **NO TEST** of a multi-step path with T* below the time left.
- `path` in every record is "sinh". With delta other than 1, or eta_source book_fit, it is "sinh path, non-linear horizon": only T* carries the exponent. A parent may set `adaptive_settings.path: exact` (12 Dec): the exact path over the time left, recorded as "exact" (VS `test_g1d_exact_path_child`; P3 S7F `test_g1d_path_exact_on_the_parent`). Without it, and always with book_fit or on a hedge leg, enforce is refused there (FT HLC `test_g1e_enforce_refused_on_a_non_linear_horizon`; P3 S7F `test_g1e_enforce_refused_on_a_non_linear_horizon_and_shadow_records_the_sinh_path`).
- The change band can hold the previous kappa while T* is computed from the new inputs. **NO TEST**.

### Hedge leg
| Question | Rule | Function | Test |
|---|---|---|---|
| Known: quantity | `remaining` is what this fill's schedule has not opened yet. It is not the position still unhedged | `OMS._hedge_schedule_open_due` | FT HLC `test_enforce_hand_calculated_even_split_at_zero_urgency_and_finishes_by_the_deadline` |
| Known: time | min(residual clock, breaker net-exposure limit, parent hedge deadline) less one round trip, less the time since the clock started (the maker's venue execution time, else local receipt) | `OMS._hedge_adaptive_decide` | FT HLC `test_a_shorter_breaker_limit_shortens_the_deadline`. Parent hedge deadline and venue-time clock: **NO TEST** |
| Known: sigma | Standard deviation of 1 s changes of the hedge venue's mid over 30 s | `AdverseFeatures.vol_abs` | FT HLC `test_no_reaction_to_the_price_path` |
| Known: eta | `book_eta` of the whole quantity left on the side the hedge takes (BUY walks asks, SELL walks bids), net of our own unrefilled takes when OWN-1 is on | `book_eta`, `OMS._decision_book` | FT HLC `test_g8d_t_star_equals_t0_on_the_stated_basis`. Netted book: **NO TEST** |
| Allowed: no child sent, or any earlier child | Open one capped IOC chain of the child's size now; keep the rest for the next timer | `OMS._hedge_schedule_open_due` | the even-split test above |
| Allowed: earlier child unacknowledged, partly filled, retrying or UNKNOWN | The next child still opens on its timer. The controller never amends, cancels or re-sizes a child | `OMS._hedge_schedule_open_due` | **NO TEST** |
| Allowed: a chain escalated or failed | No more children; what is left goes to the unwind | `OMS._hedge_schedule_open_due` | FT HLC `test_an_escalated_chain_drops_what_is_left_into_the_unwind` (the unwind's size: **NO TEST**) |
| Allowed: cancel-all or breaker trip | No more children | same row list as 9B | 9B rows only: FT `test_a_cancel_all_sends_no_further_piece`, `test_a_breaker_trip_drops_the_pieces_not_yet_sent`. Adaptive rows: **NO TEST** |
| Fill | The child's chain closes. `remaining` does not change; it fell when the child was opened. Exposure falls by the fill | `OMS._hedge_child_changed` | the even-split test above (residual 0 at the end) |
| Partial | The unfilled part stays in its own chain (retry, then unwind). It never returns to the controller, so exposure can exceed `remaining` | `OMS._hedge_child_changed` | generic FT `test_a_partly_filled_hedge_retries_only_the_remainder`. Adaptive child: **NO TEST** |
| Reject | The chain's reject table: retry, or escalate. An escalation cancels what is left of the schedule | `OMS._hedge_child_changed` | the escalation test above. Retried adaptive child: **NO TEST** |
| No reply | The child becomes UNKNOWN and is queried before any replacement. The timer goes on | `OMS._hedge_child_changed` | generic FT `test_lost_acknowledgement_is_resolved_by_a_query_and_the_hedge_is_never_resent`. Adaptive child: **NO TEST** |
| Late fill | Recorded as HEDGE_LATE_FILL, exposure changes, `remaining` does not | `OMS._hedge_child_changed` | **NO TEST** on an adaptive child |
| Cancel too late | Not applicable: the children are IOC | none | none |
| Missing sigma, missing table, or empty book | Fallback: everything left goes now, which is today's single capped hedge | `OMS._hedge_adaptive_decide`, `adaptive_child` | sigma: FT HLC `test_a_missing_input_falls_back_to_the_whole_hedge_now`. Empty book and missing depth form: **NO TEST** |
| Stale book | The controller has no staleness check and can answer "ok". The child is then held at dispatch | `OMS._hedge_dispatch_refusal` | **NO TEST** with the controller |
| Stale sigma | `vol_abs` has no age check: a venue that went quiet returns its last value | `AdverseFeatures.vol_abs` | **NO TEST** |
| Basis of eta0 or sigma0 absent or different | Enforce is refused at start: eta0 must be on this dt and venue and on both book sides, sigma0 must be outright. Shadow records the check. A decision on a venue the start check did not see sends everything left now | `adaptive_basis_check` | FT HLC `test_g8bc_enforce_needs_a_pooled_basis_and_a_one_sided_one_is_refused_at_start`. The unseen venue: **NO TEST** |
| Restart | The schedule rows are not stored. A remainder not opened before the restart is ordinary residual afterwards | `OMS._recover_hedge_state` | **NO TEST** |

### Pair parent
| Question | Rule | Function | Test |
|---|---|---|---|
| Known: quantity | The parent's quantity less its maker fills. The child sent is the controller's child less what is working | `TradingSession._sor_adaptive` | P3 S7F `test_s1_enforce_sends_the_adaptive_child_and_a_missing_input_falls_back_to_the_fixed_schedule` |
| Known: time | The parent's deadline less now. Decisions happen at the fixed schedule's slice times; with TWAP jitter the real spacing differs from the dt solved with | `TradingSession._sor_adaptive`, `_sor_slice` | P3 S7F `test_s1_enforce_takes_at_the_last_decision_and_never_below_the_minimum_notional`. Jitter against dt: **NO TEST** |
| Known: sigma | Standard deviation of 1 s changes of the net gap (maker mid less hedge mid) over 30 s, or the measured table over the time left | `AdverseFeatures.vol_abs`, `measured_waiting_sigma` | P3 S7F `test_g8d_pair_parent_t_star_equals_t0_on_its_own_basis`; the table: VS N4 `test_n4_measured_gap_risk_is_the_ou_variance_over_the_horizon` |
| Known: eta | `book_eta` of the fixed child (not of what is left) on the hedge side of the hedge venues' merged book | `TradingSession._sor_adaptive` | P3 S7F `test_s1_shadow_records_the_adaptive_child_beside_the_fixed_one_and_sends_the_fixed_one` |
| Allowed: nothing working | On schedule: one post-only child at the maker touch. At the last decision: a capped IOC | `TradingSession._sor_slice` | P3 S7F last-decision test above |
| Allowed: a child resting, unacknowledged or UNKNOWN | It counts as working at its unfilled size. A new slice sends only the difference; the controller does not amend or cancel the old child | `ExecutionLayer._parent_working` | **NO TEST** with the controller |
| Allowed: filled at or past the adaptive path | Further increments are refused (AHEAD_OF_ADAPTIVE_PATH) | `IntentObserver._parent_refusal` | P3 S7F `test_s1_enforce_the_oms_ahead_check_reads_the_adaptive_path_not_the_fixed_schedule` |
| Allowed: parent done or expired | No new increment; resting post-only children are cancelled at expiry | `_parent_refusal`, the expiry step | P3 P2E `test_observer_refuses_packages_outside_the_parent` |
| Fill or partial | `filled_qty` rises by the maker fill; the unfilled rest stays working. The fill opens a hedge of its own (the hedge-leg table) | `ExecutionLayer.note_filled` | EL `test_increments_roll_up_expiry_and_amend_in_place` |
| Reject | The increment fails, working falls, and the quantity comes back at the next slice or resend | `ExecutionLayer.settle` | fixed path: P3 S7F `test_refused_slice_records_refused_by`. Adaptive: **NO TEST** |
| No reply | The increment is UNKNOWN and still counts as working until the query settles it | `ExecutionLayer.settle` | **NO TEST** |
| Late fill, or cancel too late | The fill is added to the parent and counted as an overfill. The parent can end above its quantity when the remainder was already sent again | `ExecutionLayer.note_filled` | generic: `test_execution_contract.py`. At the parent: **NO TEST** |
| Hedge fails and the fill is unwound | `filled_qty` is never reduced. The parent still counts a fill that no longer exists as a pair | `ExecutionLayer.note_filled` | **NO TEST** |
| Missing sigma, eta or table | The fixed schedule's child is sent | `_sor_adaptive`, `adaptive_child` | sigma: the S1 enforce test above. Missing eta in a session: **NO TEST** |
| Gap risk "measured" with no table | Sigma 0: the even split, not the fallback | `measured_waiting_sigma` | P3 S7F `test_n4a_gap_with_no_table_is_urgency_zero_in_the_session` |
| Stale book | No check in the controller; the OMS gates refuse at the send | `TradingSession._sor_slice` | **NO TEST** |
| Restart | The parent and its schedule are restored. The controller's last inputs and the sigma window are not: until 5 samples exist the fixed child is sent | `TradingSession._sor_parent_setup` | **NO TEST** of the controller's state |

### One-leg parent
As the pair parent, except:

| Question | Rule | Function | Test |
|---|---|---|---|
| Known | Sigma of the execution venue's own mid; eta on the side its own child takes (a buy walks asks) | `TradingSession._sor_adaptive` | P3 S7F `test_one_leg_adaptive_reads_the_execution_venue_outright`, `test_g8d_one_leg_parent_t_star_equals_t0_on_its_own_basis` |
| Allowed | One post-only child on schedule, one capped IOC when behind. No hedge, no chain, no unwind | `OMS.execute(one_leg=True)` | FT OLC `test_a_resting_child_fills_with_no_hedge_and_the_plan_closes`, `test_behind_child_is_a_primary_ioc_at_the_cap_never_reduce_only` |
| Fill | The fill is the parent's position. It is never residual | `OMS.execute`, `carried_residual_base` | the first OLC test above |
| Reject, no reply, late fill, missing input | As the pair parent | as above | **NO TEST** on a one-leg parent |
| Restart | The one-leg marker is restored | `OMS` restart | FT OLC `test_the_one_leg_marker_survives_a_restart` |
| Limits on the position held | The risk gate, the layer's reservation and the venue caps at admission; no residual limit applies | `ExecutionLayer._open_parent` | after admission: **NO TEST** |

### Which risk each order carries (G5)
Checked against the code on 12 Dec 2026.

| Order | Risk | Measured by | Outside the objective |
|---|---|---|---|
| Hedge leg; one-leg parent | Outright: the variance of that venue's mid | 30 s tracker | Residual clock, hedge price cap, breaker |
| Pair parent | Gap: sA^2 + sB^2 - 2 rho sA sB, reduced over the horizon by its reversion | 30 s tracker of the gap, or the measured table (`risk_source: measured`) | Parent deadline, cost band |
| Emergency residual | **No controller and no loss quantile sizes it.** The whole residual goes at once, reduce-only | Nothing | Unwind band, alarm, operator |

- **Corrected line.** The 11 Dec review gives the emergency residual's risk as `z x sigma x sqrt(time left) x quantity x price`, from the plan chooser. The code differs:
  - `OMS._execute_residual_unwind` sends the whole `abs(residual_base)`, rounded to the lot (one lot or more less under `unwind_leave_closable`). It reads no sigma. Its urgency turns aggressive at the residual clock.
  - The plan chooser (`split_hedge(..., plans=...)`) prices a term of that form, `z x sigma x sqrt(deadline)` in bps (`plan_risk_pricing`), but in the score of a **hedge being placed**. It weighs the share of that hedge the plan may leave open, uses the plan's whole deadline and not the time left, and multiplies the deadline-miss term by the age of the exposure. It applies only when `risk_pricing` is set, and the unwind never calls it.
  - Tests: CHS `UnwindLeavesAClosableRemainder`, FT `UnwindMakerVenueFirst` (the unwind); CHS `test_10dec_risk_pricing_prices_the_residual_and_deadline_terms_in_bps` (the chooser's term).
- A gap basis is refused on a hedge leg (FT HLC `test_g5_a_gap_basis_is_refused_on_a_hedge_leg`). A gap basis on a one-leg parent and an outright basis on a pair parent are refused at session start (P3 S7F `test_g5_risk_basis_per_kind_of_parent`).
- Price jumps, a refused hedge and liquidity that leaves are in none of the three.

### Gaps (no test pins the line)
- **Hedge leg (14):** child sent while an earlier one is unacknowledged or UNKNOWN; cancel-all and breaker trip on adaptive rows; the unwind's size after an escalation; partial, retried reject, no reply and late fill on an adaptive child; parent hedge deadline; venue-time clock; netted book; rest below the venue minimum; empty book or missing depth form; a venue the start check did not see; stale sigma; stale book; two maker fills each with a live schedule; restart.
- **Pair parent (11):** an UNKNOWN increment counted as working; a new child beside a resting one; a refused adaptive slice; no reply; overfill after a resend; an unwind that reverses a counted fill; missing eta in a session; stale book; jitter against dt; controller state after a restart; the S1 and N4 slice tests run a pair parent on an outright basis, which a session refuses.
- **One-leg parent (4):** reject or no reply; late fill; missing input; limits on the position after admission.
- **Algebra (2):** a multi-step path with T* below the time left; kappa held by the change band beside a new T*.
