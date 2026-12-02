# Impact model, calibration and replay audit (29 Nov 2026)

Written in response to the owner's 9-instruction brief of 29 Nov ("Audit and improve SRT's existing market-impact cost model, calibration pipeline, and backtesting engine").

**This is an audit only.** No source, test, profile or data file was changed. Four read-only sub-audits read the code. Each finding below carries a check mark:
- **[C]** I re-checked it at the file and line myself.
- **[A]** A sub-audit reported it and I did not re-check it.

Paths are relative to `crypto_MFT_arb_platform/src/` unless they start with `out/`.

## 0. Falsification pass (29 Nov, at the owner's request: "falsify and reanalyse")

Each headline claim was re-tested to try to disprove it, by running code where possible. What changed:

| Claim | Result | How it was tested |
|---|---|---|
| No profile and no current run uses levels 2 or 3 | **Holds** | Every profile was grepped. Only `run_impact_sweep.sh` passes `--impact`. Neither C4 run record has an impact block. |
| B-1: the replay doesn't use the shared feeder for book events | **Holds; impact lowered** | At runtime, `SessionReplay._book` starts at line 790, the inline copy. It differs from the feeder in three narrow ways only. The A2 hint is withdrawn. |
| B-2: simulated takes return on any snapshot | **Holds as a mechanism; no effect on C4** | Snapshot times were read from the 30 Oct VM recording. None fell near a C4 hedge. |
| B-3: booked funding gives a reconciliation cash mismatch | **Holds** | `ledger._record_funding` adds to `cash_deltas`, and the build session confirmed it in the VM's code. It shows only at the end of the run and cannot stop trading. |
| R-1: level 3 sells the same liquidity more than once | **Holds, now reproduced** | In-memory run: one 50-lot level was sold three times. |
| R-2: under level 3 the strategy and venue see different prices | **Holds, but the strategy's side was wrong (corrected 30 Nov by the build session's A5, re-checked)** | The arb strategy reads the replay's SHIFTED view books (`session_replay.py:321-322` `view_books=lambda: self.views`, used at `arb_strategy.py:1740`). The hedge cap (`oms.py`), PostOnly at arrival and valuation read the RAW core books. So the mismatch is strategy and queue (shifted) against OMS, PostOnly and valuation (raw), not strategy against venue as R-2 says. |
| "None of the fitted parameters has an interval" (said in chat) | **Wrong** | phi and cross have intervals; a, b, δ and Y do not. |
| P-1: the sweep can't be reproduced | **Overstated** | The original settings survive in `impact_overlay_settings_first_fit.json`. |
| P-2: the size never reached the fills | **Wrong reading** | All four large runs filled 263.19 SOL. The fill limit is the public prints, which is expected. |
| Scenarios 1–3 MISSING | **Overstated for 1 and 2** | Lifecycle tests exist (115 pass); no book-and-P&L round trip exists. |
| (Said in chat) "None of the missing ones is buy-then-sell…" | **Wrong wording** | The missing and partial scenarios ARE buy-then-sell, sell-then-buy and round trips. |

The earlier version of this file is kept as `IMPACT_AUDIT.before_falsify.md`.

## 1. What exists, under which names

The brief's model is already built, but under different names:

| Brief's term | What the code has | Where |
|---|---|---|
| "Tier 1" | No "tier" term exists anywhere in the code or docs [C][A]. The nearest is **level 1** `DisplayedDepthImpact`: the exact VWAP walk on displayed × survival depth. | `crypto_stat_arb/simulation/impact.py:160-210` |
| `C_avg = a + b(Q/D)^delta` | **level 2** `CurveImpact`, form (a). It also has form (b): `Y × sigma × (Q/V)^delta`. | `impact.py:213-245` |
| "Tier 2" / market response | **level 3** `ImpactOverlay`: later prices move by `sign × peak × (phi + (1-phi) g(age))`, and the other venue by a cross coefficient. | `impact.py:248-327`; applied in `new_backtest/session_replay.py:576-598, 802, 827-831` |
| Book consumption | Not in `impact.py`. Two other things handle it: the adapter's taker walk with `consume_liquidity=True`, and the profile switch `own_impact: overlay \| refill` (refill uses `OwnTakeLedger`, tau 3.5 s, ASSUMED). | `simulation/queue_adapter.py:62, 275-300`; `crypto_stat_arb/execution.py:639-716` |
| Calibration pipeline | 13 scripts under `out/integration/cost/` (`impact_prep.py`, `impact_lib.py`, `impact_fit.py`, `impact_fit_follow.py`, `cross_venue.py`, `t1_*.py`, `t5_*.py` and others), with rules written before the fit (`IMPACT_FIT_RULES.md`, 14 Nov). | `out/integration/cost/` |

### Scope: what this touches today
- **No profile sets `impact:`.** This was re-checked over every `profiles/*.yaml` [C]. Levels 1–3 come in only through the command-line option `batch_backtest.py --impact <json>` (`new_backtest/batch_backtest.py:683-685`) [C].
- **So no current P&L figure includes the fitted impact.** That covers v1_18 and the C4 runs.
- **Findings marked "research only" below affect only:**
  - the impact sweep (`impact_100/1000/5000_on`, 14 Nov);
  - the offline studies `t1ov/` and `t5l2/`;
  - any future run started with `--impact`.
- **Findings marked "current baseline" can affect v1_18 runs.** After the falsification pass (section 0), none of them has been shown to change a v1_18 result.

## 2. Findings that affect the current baseline (v1_18)

| # | Finding | Evidence | Severity |
|---|---|---|---|
| B-1 | **The live replay path is not the shared feeder.** `SessionReplay` defines `_book` twice (lines 729 and 790), and also `_impact_sync`, `_ets`, `_coverage`, `_book_only_suspension`, `_common_window_ns`, `_seconds_by_day` and `_book_only_seconds`. Python uses the later one. The first `_book` calls `self.feeder.on_book(event)` (the core `SimulatedVenueFeeder`, which paper also uses). The second, which is the one that runs, re-implements it inline. The duplicate came in with `d32f9d8` (8 Nov, "replay driver on the shared feeder (outputs byte-identical)"). So the replay's book path has not gone through the shared feeder since then. Trades do go through it (`_trade` calls `self.feeder.on_trade`). The run loop calls `self._book(event)` (line 445), so it is the inline copy that runs. | `new_backtest/session_replay.py:445, 729/790`; `git show d32f9d8` shows `_book` at 258 and 319; at runtime `SessionReplay._book.__code__.co_firstlineno` is 790 [C] | **Inconsistency, lowered after the falsification pass.** The copy that runs differs from the feeder's `on_book` (`queue_adapter.py:615-646`, used by `paper_live.py`) in only three ways:<br>- the level-3 shift (inline only);<br>- `mark_from_mid` (inline only);<br>- seeding the view from the core book when a delta arrives while the view is not ready (feeder only).<br>The view is "ready" when both sides are non-empty and is cleared only by a snapshot (`simulation/order_book.py:190, 309-313`). So on recorded data that starts with a snapshot, the feeder's extra branch fires only if one side of the view empties before the next snapshot. That case is not measured. The A2 hint is withdrawn: its cause was confirmed as host processing time. |
| B-2 | **In recorded-session runs, our simulated takes come back on any snapshot or resync.** `_refresh` clears every withheld take when the book's `(snapshots, resyncs)` marker changes. A historical snapshot never reflects a simulated take, so the consumed size reappears at once. **Where it applies:**<br>- **Recorded live sessions (29 and 30 Oct, the C4 runs, A2):** no truth books are built (`recorded`, `session_replay.py:188, 226`), so the hedge walks the real core book and the release fires.<br>- **March research data:** v1_18's `hedge_arrival_book: truth` walks a fresh truth copy whose marker is always `(1, 0)`. The release never fires there. Withheld takes leave only through a depth decrease (`current < published`, which treats others' depletion as reflecting ours) or a vanished level. They come back through the release only when the walk falls back to the real book.<br>On every path, a level that drops out and returns is restored. | `crypto_stat_arb/execution.py:639-659`; `queue_adapter.py:414-424`; `session_replay.py:188, 226` [C] | Inconsistency (Instruction 5: "consumed liquidity must not instantly reappear"). On 30 Oct there were 16 Binance snapshots (8 of them in 00:22:29–00:23:03) and 6 Bybit, read from the VM recording. **No snapshot fell near any C4 hedge** (hedges about 00:01:02, 00:01:09 and 17:02:03; Binance snapshots at 00:00:07, then 00:22:29, and at 14:56 and 18:52). So it changed nothing in C4. It can matter at larger size or with more frequent hedges; not measured. |
| B-3 | **Booked funding will show as a cash mismatch in the execution reconciliation.** `reconcile_session` passes `funding_by_venue={}` and sets `funding_not_modelled = True`. Its cash comes from `ledger.cash_deltas`. Booked funding is added to that (`ledger._record_funding`), and the 29 Nov `--funding-rates` change books it. | `crypto_stat_arb/ems/reconcile.py:152-154`, `crypto_stat_arb/ledger.py:430-435` [C]; mode is `count` by default (`session_replay.py:137`) [C] | Bug, from today's uncommitted change. It records and does not raise. **I warned the build session before it reads the C4 rerun.** |
| B-4 | **The pinned hedge move is measured at simulated probe fills.** The v1_18 pin's `method`: "PROBE … the Binance mid move (bps) from each simulated probe fill". The label itself is a market-data mid move, but the times it is measured at are chosen by the simulator's own fills. | `config/hedge_move_arrival45ms_mar2024_train_0301_0307_v1.json`; `profiles/perp_perp_maker_taker_v1_18.yaml:43-44` [C] | An owner decision (6 Nov) that sits against "never train a model on the simulator's own fills". It is not look-ahead: the file is pinned by sha256 and its days precede the run [A]. |
| B-5 | **IOC hedge fills reach the OMS with zero report latency.** `timing.py` has no fill-report stage for IOC, so the OMS can react at the arrival. An unfilled IOC waits for `ack_report`. | `crypto_stat_arb/simulation/timing.py` (documented there as owner question Q-T1) [A] | A known open owner question; listed for Instruction 5. |
| B-6 | **Profitability is in bps per unit, and the ledger has no cost breakdown.** The ledger's event types are `TRADE_FILL, FEE, FUNDING, …`, with no impact or slippage type. Spread, walk and impact all sit inside the fill price. The only breakdown is the after-the-fact `shortfall_split` (delay, latency, `hedge_impact` = walk only, fee), in bps. No total-USDT cost reconciliation exists. | `crypto_stat_arb/economics.py:45-61`, `metrics.py:553-558` [A] | Missing (Instructions 1 and 7). |
| B-7 | **The calibration code lives in `out/`.** All 13 fit scripts are logic in `out/integration/cost/`, against the project rule. Nothing in `src/` or `tests/` imports them; they import from `src/`. | [C] listing; imports [A] | Inconsistency. Moving them means creating files in `src/`, which needs the owner's yes. |

## 3. Findings that affect impact-on runs only (research)

### 3a. Units and meaning (Instruction 1, F10)
| # | Finding | Evidence |
|---|---|---|
| U-1 | **One method, two quantities.** `ImpactModel.cost_bps` is documented as "the peak impact in bps". At level 1 it returns the **average execution cost per unit against the touch** (`abs(VWAP - touch)/touch`). At level 2 it returns the **peak side-signed mid move** from just before a run to its last print (`IMPACT_FIT_RULES.md:14` "This is the PEAK"). `ImpactOverlay(model=…)` accepts either, so the overlay could be fed an average cost as if it were a price move. | `impact.py:150-153, 182-186, 202, 257` [C] |
| U-2 | **The fit form is fitted to two different variables under one name.** The impact fit uses the peak mid move (δ 0.34 form a, δ 0.44 form b). `t1_fit.py` fits the same form to a VWAP walk cost per unit (δ 0.53 to 0.90). Both are called `cost_bps`. | `out/integration/cost/t1_fit.py`, `impact/impact_fit.json` [A] |
| U-3 | **No conversion from average to total, and no USDT anywhere.** Nothing computes `total_usdt = notional × avg_bps / 1e4`. No test converts an impact output to USDT. F10 holds here: a sublinear average cost does not mean a sublinear total. With δ = 0.5 and a ≈ 0, doubling Q multiplies the average by 1.414 and the total by 2.828. This is conditional on the form. | [A] (searched and not found) |
| U-4 | **The peak is charged as a per-unit cost on the remainder.** `venue_selector.py:230` charges `(lambda_u_bps + impact_bps) × (l − filled)`, where `impact_bps` is the level-2 peak for the whole qty. This is observation only ("nothing was sent from this split"). | `session_replay.py:637-642`, `ems/venue_selector.py:230` [A] |
| U-5 | **Units are consistent.** Q, D_k and V_daily are all base SOL. The reference is the touch at level 1 and the mid before the run at level 2. The sign is positive against the aggressor. The level-3 shift is in bps, +1 for a buy, applied as whole ticks (half a tick or less rounds to zero). | `impact.py:34, 186, 327`; `impact_prep.py:15-25` [C][A] |

### 3b. Tier / level boundary and double counting (Instructions 6, 7)
| # | Finding | Evidence |
|---|---|---|
| T-1 | **There is no handoff.** `ImpactConfig.level` is a single exclusive integer, 0–3. Level 1 is used only for routing evidence and is not what a run charges: the real walk uses displayed size with no survival factor. Level 2 is journaled. Level 3 moves the feed, taking its peak from the level-2 curve. No test sits exactly at a boundary (qty = depth, or exactly half a tick). | `session_replay.py:329-336, 635`; tests [A] |
| T-2 | **Depletion may be charged twice.** The fitted peak is the mid move of a run, which already contains the effect of the run eating levels. With `own_impact: refill` plus level 3, the next order sees the consumed size removed AND the whole book shifted by the peak. `single_platform_plan.md:333` says both apply, and the offline studies stack them ("refill + overlay default", `LARGE_GAPS_RESULTS.md:79`). | `queue_adapter.py:281-283` [C] |
| T-3 | **The fit's unit of an order differs from the simulator's.** The fit treats a run of prints less than 0.1 s apart as one order. The overlay adds one peak per filled IOC child, and orders add. With δ = 0.44, n children shift about n^0.56 times as much as one run of the same total. | `queue_adapter.py:372-384`, `impact.py:253` [A] |
| T-4 | **The cross shift is co-movement used as a causal transfer.** The coefficient is a regression through the origin of the other venue's mid move on the run venue's move: co-movement, not split by buy and sell, not lead-lag. The overlay applies the h = 0 value at every age. With phi = 1 this leaves a permanent, model-made basis between the venues. `cross_venue.py` is contemporaneous OLS, but is named "cross-venue impact". | `impact_fit.py:233`, `impact.py:316-323`, `cross_venue.py:62-64` [A] |

### 3c. Replay causality and liquidity under level 3 (Instructions 4, 5)
| # | Finding | Evidence |
|---|---|---|
| R-1 | **Bug: the same liquidity can be sold more than once.** With level 3, each taker walk runs on a fresh shifted `CoreBook` copy (`_impact_shifted`). Every copy reports the same `(1, 0)` snapshot marker, so withheld takes are never reset and stay keyed by shifted prices. Once the tick shift changes, they point at the wrong levels. **Reproduced** with the test helpers in memory, without writing any repo file (script: `/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/9fa278c5-4c41-4529-9543-aae9f7bf14d4/scratchpad/falsify/r1_double_sale.py`). Book: bids 100.00 × 50 and 99.99 × 100; three 50-lot IOC sells.<br>- Control, no level 3: 100.00, 99.99, 99.99.<br>- Level 3, shifts 0 → −1 → 0: real 100.00, real 100.00, real 100.00 (the same level sold three times).<br>- Level 3, shift held at 0: 100.00, 99.99, 99.99 (correct).<br>It happens on every move between the real book and a shifted copy, and on every change of the shift. | `queue_adapter.py:357-368`, `execution.py:641, 703-715` [C, reproduced] |
| R-2 | **Bug: the strategy and the venue live in two frames.** Level 3 shifts only the replay's view books and the trade prints. The session's core books get the raw event (`session_replay.py:800`). The strategy (`session.py:660`), the hedge cap (`oms.py:5103`), PostOnly at arrival (`queue_adapter.py:430-439`), markouts, valuation and gates all read the unshifted books. Queues and fills run on the shifted view and shifted prints. The quote and the PostOnly check agree with each other (both unshifted). The mismatch is between quoting and filling. Effects: a quote that passes PostOnly on the unshifted book can sit crossed against the shifted queue view, hedge IOCs expire against a touch the OMS never saw, fills valued against unshifted marks (the permanent part is never in equity), and a strategy that never sees its own impact. | [C] read; scenarios [A] |
| R-3 | **The shift is timed by receive time.** `_impact_sync(now_s)` uses the event's local receive time; the order's `ts` is its arrival. A Binance delta stamped at the exchange before our order, but received after it, gets shifted. | `session_replay.py:793-802`, `queue_adapter.py:384` [A] |
| R-4 | **The shift creates queue changes with no data behind them.** Each re-seed applies the view's own levels moved by the delta and calls `feed_snapshot`, so the size at our price changes with nothing in the data behind it. With `opposite_cross_fills` on, a shifted ask can arm a cross that a shifted print then confirms. That strains "a fill needs a real trade". | `session_replay.py:587-597` [C read] |
| R-5 | **depth_k is read after the fill.** The overlay's depth_k is read from the view at record time, after the fill. The fit used the depth before the first print. | `queue_adapter.py:378-383` [C] |
| R-6 | **No refusal on the old engine.** `backtester.py` reads only `impact.own_refill_tau_s` and has no refusal for level 2 or 3. | `backtester.py:599` [A] |
| R-7 | **The fill range is not wired.** Nothing sets `own_unrefilled_qty` or `displayed_depth_in_cap`, and the arb never calls `choose_tactic` (a test asserts this). `own_unrefilled` with tau None counts a take as missing forever. | `ems/tactics/base.py:156, 349`, `impact.py:82` [C][A] |
| OK | **Checked and correct:** an order's own fill is not shifted by itself (`o.ts < t`; `add_order` runs after the walk). Trades and book get the same shift. The cross term is one hop, and maker fills never add. Event order is deterministic. Prices sit on ticks, and hedge quantities are floored to the lot with the residual carried. Partial fills and cancels reconcile. | `impact.py:306`, `queue_adapter.py:287-288` [C]; others [A] |

### 3d. Calibration (Instructions 2, 3, 8)
| # | Finding | Evidence |
|---|---|---|
| K-1 | **The holdout leaked into the settings.** The default overlay takes `sigma_daily_bps` and `daily_volume` from the 29 Oct capture, the declared holdout. The capture was looked at twice ("SECOND look"). Y_per_window includes it. | `out/integration/cost/impact_fit_follow.py:3, 120-131` [C] |
| K-2 | **The fit used 3 of 15 March days, and a March holdout exists.** The rules say "THERE IS NO MARCH HOLDOUT LOCALLY". But `data/bybit/book_events/pair=SOLUSDT/date=2024-03-13..15` and the Binance trades exist, and the T1 study read them (212,399 orders). The fit used TRAIN 03-01 (1 of 7 days) and SELECT 03-08 and 03-11 (2 of 5). The default Y and δ pool TRAIN and SELECT, although the rules say TRAIN only. | `IMPACT_FIT_RULES.md:4-5`; `ls data/` [C]; `impact_fit_follow.py:98-103` [C] |
| K-3 | **One config mixes venues.** Y and δ come from Bybit March runs; phi, tau and the volatility and volume come from Binance (the decay, and the capture). That one `ImpactConfig` is then applied to both venues. Y was fitted with Bybit's own sigma and volume, so pairing it with Binance's volume changes its scale. | `impact_fit_follow.py:126-134` [C] |
| K-4 | **Parameters are weakly identified, and some are clipped silently.** The default comes from isolated runs, 0.4% of all runs: 297 on Bybit and 426 on Binance. phi is fitted at 2.62, 1.20 and 1.12, or with intervals spanning negative values, and is capped to [0, 1]. tau sits at the grid edges (0.5 and 200 s) and is fitted to 2 horizons. δ sits at the grid floor (0.2) in several fits. phi and the cross coefficients do have 95% block-bootstrap intervals (for example, isolated Bybit phi 0.657 [−1.892, 4.279]; isolated Bybit→Binance cross 0.78 [0.638, 0.93]). a, b, δ and Y have none. Cross coefficients are floored at 0. No shrinkage. | `impact_fit_follow.py:113-114, 131-134`; values re-read from `impact/impact_fit_follow.json` [C] |
| K-5 | **The fitted form (a) cannot be loaded.** a = −0.204 (n = 30,377, δ 0.34), and `ImpactConfig` refuses negative numbers. The chosen k is 10 bps; the config default is 5. Every settings file therefore uses form (b). | `impact/impact_fit.json`; `impact.py:30, 51-54` [C] |
| K-6 | **Nothing guards against extrapolation.** The median Q/D is 0.004 for runs and 0.0008 for orders. The large-size studies test 0.1 to 4 × D10. The settings record no fitted range, and `impact.py` has no range check. | [A] |
| K-7 | **Book validity is not checked in the fit.** The sampler only requires both sides non-empty. It doesn't check the book's valid status, sequence gaps, crossing or age. T1 does gate on age > 1 s. | `order_book.py:189-190`, `t1_hedge_cost.py:80` [A] |
| K-8 | **No stratification.** Fits pool buys and sells, and do not split by volatility, spread, participation, duration, concurrent flow or BTC move. They split by venue (form a on Bybit only), size band and window. | [A] |
| K-9 | **Clocks and grids are mixed.** The run breaks (dt) use exchange time in March and local receive time on the capture. Mids come from a 100 ms grid, which gives a negative mean peak for small orders (−0.95 bps; called a measurement artifact for orders only, though runs use the same grid). The bootstrap uses 500 or 1,000 resamples against the 2,000 in the rules. | `impact_lib.py:32, 42-48`, `t1_fit.py:63`, `cross_venue.py:11` [A] |
| K-10 | **Labels are honest.** The runs are called a "metaorder PROXY" from "public prints, no trader ids". Nothing calls them SRT's or any trader's parent orders. But nothing says "observational" either, and the cross term is called "impact". | [A] |

### 3e. Reproducibility of the 14 Nov impact sweep
| # | Finding | Evidence |
|---|---|---|
| P-1 | **The sweep cannot be reproduced from its script as it now stands.** `run_impact_sweep.sh` passes `impact_overlay_settings.json`. That file was overwritten at 16:59 by `impact_fit_follow.py` (now y 0.0287, phi 1.0, tau 3.5). The three on-runs, finished 16:17 to 16:37, used y 0.1132, phi 0.25, tau 30, as their `session_impact.json` records. Rerunning the script now would silently use other settings. **Correction (falsification pass):** the original settings survive. `impact_overlay_settings_first_fit.json` was copied before the overwrite, and it matches every on-run's recorded overlay settings; only the defaults of fields absent from the file differ. So the sweep is reproducible with that file and the `snapC` code. No fit output pins its inputs by hash. | [C] |
| P-2 | **The size sweep produced no size evidence.** `session_fills.jsonl` is byte-identical between `impact_1000_on` and `impact_5000_on`, and between `impact_1000_off` and `impact_5000_off`. **Corrected reading (falsification pass):** the total filled is 263.19 SOL in all four runs, against 414–464 SOL in the 100 SOL runs. Fills need a real print through our price, so a 1,000 and a 5,000 SOL quote get the same prints. This is probably the expected print limit, not a defect: the sweep simply gives no evidence beyond about 263 SOL of fills. Impact on against off changed the fills at 100 SOL (414 vs 464 SOL) but not at 1,000 or 5,000. | md5 and fill sums [C] |
| P-3 | **The study notes don't match the code.** `LARGE_GAPS_RESULTS.md:74-75, 180` says "cross shift on … whole ticks". `t1_hedge_cost.py` uses one venue (`{"x": 0.01}`, so no cross term) and a continuous shift, and divides ADA and MNT quantities by SOL's daily volume. | [A] |

## 4. The 12 validation scenarios against existing tests

All 21 relevant test files pass: 0 failures, 0 skips, run from the working tree by the sub-audit [A].

| # | Scenario | Status | Main gap |
|---|---|---|---|
| 1 | Buy then sell | PARTIAL (lifecycle only) | `test_core_hedge_scenarios.py` (S04, U1: hedge then unwind) and `test_close_pairs.py` (closing quotes) check order flow, not book and P&L. No walk-buy, then updated book, then walk-sell, with book, inventory, cash, cost and P&L checked together. |
| 2 | Sell then buy | PARTIAL (lifecycle only) | As above. Every taker-walk test sells only. |
| 3 | Round trips, no artificial profit | MISSING | Nothing bounds round-trip P&L ≤ −costs on a static book, with or without level 3. |
| 4 | Concurrent parents | PARTIAL | Same-instant reuse is covered. A tie-break at the same ns and interleaved parents in a replay are not. R-1 is untested. |
| 5 | Refill | PARTIAL | Exponential refill is covered. Delayed refill and the snapshot release (B-2) are not. |
| 6 | Fills against the current book | COVERED | — |
| 7 | Cross-venue response | PARTIAL | One horizon only; Bybit→Binance is not tested in a replay. |
| 8 | Tick / lot | PARTIAL | The refill walk gives fills that are not lot multiples (31.606 / 8.394). The exact half tick is untested. |
| 9 | Partial fills / cancel | COVERED | — |
| 10 | Cost reconciliation | PARTIAL | Only bps decomposition. No walk + impact + fee = total in USDT. |
| 11 | Stress | PARTIAL | No combined stress of the cost path, no delayed refill, no degraded cross-venue response. |
| 12 | Reproducibility | PARTIAL | No repeat run with level 3 or refill on. |

## 5. The brief's instructions: where each stands

| Instruction | Status | Main blockers |
|---|---|---|
| 1 Units and conversions, F10 | Not met | U-1, U-2, U-3, B-6 |
| 2 Depth D | Mostly met in the fit (side, touch, band, base units, timing) | K-7 (validity), R-5 (read after the fill), K-5 (k 10 vs 5); alternative bands tested only k ∈ {2, 5, 10} on SELECT |
| 3 Observational, not causal | Labels are PROXY, but not "observational" | K-8, K-10, T-4 |
| 4 No look-ahead | The overlay is causal in its own arithmetic | R-2, R-3, R-4, K-1 |
| 5 Consistent execution and book | The default path is mostly sound | B-1, B-2, B-5; under level 3: R-1, R-2 |
| 6 Tiers | Not defined | T-1, T-2; needs an owner decision (below) |
| 7 Three cost components | Not separated in the ledger | B-6, T-2 |
| 8 Stability and uncertainty | Not met | K-2, K-4, K-6 |
| 9 Validation suite | 2 of 12 covered | Section 4 |

## 6. Decisions for the owner

1. **Tier definitions.** I propose these, but they are candidates, not existing design:
   - **Tier 1, immediate execution:** spread + book walk + fee on the current simulated book. The adapter's taker walk owns book consumption. Output: average cost in bps against a named reference (arrival mid recommended), and total USDT.
   - **Tier 2, response after the order:** a temporary part and a persistent part, observational unless identified, with the depletion that Tier 1 already charged taken out of it.
   - Confirm, change or reject these.
2. **What the level-2 curve predicts.** Keep two separately named outputs: `avg_exec_cost_bps` (the walk, Tier 1) and `peak_mid_move_bps` (the response, Tier 2). Stop calling the peak a "cost".
3. **Level 3 until R-1 to R-4 are fixed.** Recommended: refuse `--impact` level 3 at startup and label the 14 Nov sweep results unreliable, rather than keep running it.
4. **Refit, and which holdout.**
   - Pin every input by sha256. Use all 7 TRAIN days and use SELECT only for choices. Fit per venue and direction, with intervals and a recorded range. This reads `data/` but does not write to it.
   - **A holdout question for the owner:** both candidate holdouts are already spent.
     - The March holdout (03-13..15) was read once by T1 and T5 (`G_RESULTS.md:3`).
     - The 29 Oct capture was looked at twice by the impact fit (K-1).
   - **The options:**
     - reuse March 03-13..15, labelled as a second look;
     - name a fresh holdout from a later recording, such as the 30 Oct recording on the VM, which no fit has read.
5. **Move the fit code into `src/new_backtest/`.** This means new files.
6. **B-2 (snapshot release) and B-3 (funding in reconciliation).** Fix each as a switch, with v1_18 unchanged by default: v1_18 is pinned, and B-2 would change its results.
7. **B-1 (duplicate `_book`).** Ask the build session to check whether the inline and feeder paths differ in behaviour, before deciding which one stays.
8. **B-4 and B-5** are existing owner decisions or questions (6 Nov hedge-move pin, Q-T1). They are listed here only so the brief's Instruction 5 sees them.

## 7. Proposed build order, once decisions are made (one change at a time, each measured)

1. **Names, units and conversions.** No behaviour change. Tests for the bps ↔ notional ↔ USDT conversions and the F10 case (δ = 0.5: average × 1.414, total × 2.828), plus tests at the level boundary.
2. **B-1 duplicate methods.** Remove the dead copies after the behaviour check; the v1_18 identity must be unchanged.
3. **Level-3 refusal (or R-1 to R-4 fixes)** behind a startup check.
4. **The missing tests from section 4:** scenarios 1–3, 5, 7, 8, 10, 11, 12.
5. **B-2 and B-3** as switches, measured against v1_18 with the switch off and on.
6. **Calibration redo** under item 4 of section 6, with results labelled EXPLORATORY and PROXY (observational).

The build session holds the code. It has uncommitted core edits and a VM run in progress, so none of this starts until the owner approves.
