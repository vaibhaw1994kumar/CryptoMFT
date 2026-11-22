# Phase 3 C4: the stale-quote rule (owner 22 Nov, "Start C4 now"): results

EXPLORATORY. v1_18 (file f2f2f096, NOT FROZEN), full 29 Oct 2026 day, 1 SOL clip, singapore latency (ASSUMED, pre-migration), hedge minimum 5 USDT, fees Bybit VIP 5 + Binance VIP 9 (ASSUMED tiers). Replays read the frozen snapshot `c4/snap` (core aa3779e + the uncommitted C4 diff, listed in `snap/core_head.txt`). Uncommitted. Backups: `crypto_MFT_arb_platform/_backups/c4_stale_quote_20261122_224200/`.

## What C4 is, and how much already existed
`arb.stale_quote_rule`: `off` (default, every profile, v1_18 included) | `entry_checks`. It extends quote validity (`quotes_to_withdraw` → `quote_validity`); it is refused unless `quote_withdraw` is on.

| C4 part (W12 design) | Before C4 | With C4 on |
|---|---|---|
| re-check on every causal book change | EXISTED: validity runs on every event that passes the book gate; a closed gate already cancels open orders (`BookIntegrityGate`) | unchanged |
| urgent cancels bypass churn delays | EXISTED: cancels get the whole rate window, are never refused and are queued with priority (EMS02, 2f); S0's 1 s interval applies to reprices only | unchanged |
| adverse-selection cost | PARTLY EXISTED: validity re-prices with the entry's expected hedge move | unchanged |
| hedge availability | MISSING: no hedge price, stale hedge touch or hedge depth short kept the quote ("valid") | NEW: withdrawn, reasons `stale_rule:no_hedge_price`, `stale_rule:hedge_touch_stale`, `stale_rule:hedge_depth_short` |
| book state and cross-venue skew | MISSING: entry checks only | NEW: withdrawn when either book fails the entry's book check (`stale_rule:<maker or hedge>_<not_ready, stale, crossed, wide_spread or toxic>`) or the skew is above `max_cross_venue_skew_s` (`stale_rule:cross_venue_skew`) |
| re-check on risk changes (A3 clock, A4 margin hold new quotes) | NOT BUILT: resting quotes stay | NOT BUILT |
| re-check right after a partial fill | waits for the next book event that passes the gate | unchanged |

- **One rule, not two:** the entry's book check moved into `_book_problem` and the skew check into `_cross_venue_skew_exceeded`. The entry (`_venue_tradeable`, in the same order with the same reject counters) and C4 both call them. G3 and the switch-off identity below confirm the entry is unchanged.
- **Thresholds:** the entry's own (`max_book_age_s`, `max_spread_bps`, `max_touch_age_s`, `max_cross_venue_skew_s`), each as labelled in the profile (ASSUMED where the entry's is). There is no hysteresis on these checks.
- **Closing quotes:** C4 applies to them as the edge rule does, honouring `close_withdraw`, because the close signal also needs both books tradeable.
- **Counted:** `ArbSessionStrategy.stale_rule_withdrawals` by reason (only quotes the OMS actually withdrew), and `breaker_report.stale_quote_rule` only when the rule is on.
- **Files:**
  - core `strategies/arb_strategy.py` (field, validation, helpers, rule, counter);
  - core `session.py` (report block; Counter import);
  - outer `new_backtest/profiles.py` (switch row);
  - tests `tests/test_phase3.py::C4StaleQuoteRule` (6).

## Gates (one set for this batch)
| Gate | Result |
|---|---|
| G1, full suite against 93 | **UNCHANGED** (93: 92 failed + 1 error; 4,125 passed = 4,119 + 6 new); `g1_serial.log`, `g1_compare.txt` |
| G3, v1_9 identity, full 29 Oct day | **14/14 equal** to `w1d/identity_1sol_v19` (`runs/compare_G3.json`) |
| Switch-off identity, full day: v1_18 with the C4 code, C4 off, against batch 2's full-day v1_18 run (`batch2/runs/v118_off`, shadow off) | every trading, ledger and economics file equal; only `session_manifest.json`, its effective-settings hash and `session_route_decisions.jsonl` differ, which is shadow routing ON in today's v1_18 (`runs/compare_v118_off_vs_batch2.json`) |
| Full-day shadow routing (asked for by the design session; until now only the first 3 hours, 1 record) | 88 route records, 0 TRUNCATED, chain written; fixed route eligible in 84; best route differs from the fixed one in 3 (COUNTERFACTUAL; the fixed route trades). Not eligible: 3 × `rest:BYBIT:INVENTORY_NOT_AVAILABLE`, 1 × `rest:BYBIT:LOT_TICK_NOTIONAL_INVALID`. Shadow changes nothing in the trading files (row above) |

## C4 ON against OFF, full 29 Oct day (`runs/v118_off`, `runs/v118_c4on`; ON = `--set arb.stale_quote_rule=entry_checks --case c4_stale_quote_rule_on`)
| | OFF (today's rule) | ON (entry_checks) |
|---|---|---|
| strategy evaluations | 2,099,136 | 2,099,136 |
| signals | 70 | 66 |
| orders (maker) | 91 (73) | 81 (67) |
| maker orders with a fill | 6 | 4 |
| fills | 37 | 29 |
| quotes withdrawn, edge below threshold | 53 | 45 |
| quotes withdrawn by C4 | n/a | **14**: 12 cross_venue_skew, 2 hedge_touch_stale |
| withdrawn by feed health | 4 | 2 |
| PostOnly would take liquidity | 5 | 1 |
| linked pairs (maker fill rows) / fully hedged with a net | 19 / 17 | 15 / 13 |
| pair net, mean (bps) | 3.66 | 4.19 |
| pair net, sum over rows (bps) | 62.2 | 54.4 |
| equity at book mids, end of day (USDT, from 2,000) | +0.106 | +0.059 |
| position at the end | Bybit +2.00 / Binance -1.99 SOL | the same |

- **Churn:** of the 14 C4 withdrawals, 2 were followed within 2 s by a new signal on the same venue and side (1 skew, 1 hedge touch) and 8 within 10 s. The 1 s no-requote delay keeps it from looping; edge-below-threshold withdrawals show 3 within 2 s both ON and OFF.
- **The stale-quote loss C4 removes on this day: none.**
  - ON kept 15 of OFF's 19 pair rows exactly and added none.
  - The 4 rows only OFF had are 2 maker fills, both PROFITABLE: a 1.0 SOL buy at 20:37 UTC (pair net +3.38 bps) and a 1.0 SOL sell at 21:01 UTC in 3 parts (+1.46 bps).
  - So on 29 Oct the rule cost two winning fills and 0.047 USDT at mids; it avoided no losing fill.
- **One day, 1 SOL:** too few fills (4 to 6 maker fills) for a conclusion either way. The owner decides; **the switch stays OFF in v1_18.**
- Review note from the design session: hedge `max_slippage_bps` 15.0 and `unwind_band_bps` 15.0 are the same figure, so the hedge and emergency budgets are separate in structure only until values are fitted.

## Review notes (design session, 23 Nov), answered
1. **"Depth short" and "depth unknown" are one case in the code.**
   - With the rule on, `_hedge_vwap_view` returning None withdraws as `stale_rule:hedge_depth_short`, whether the book really lacks depth or the capture never had depth beyond the touch. The book object cannot tell the two apart; only the dataset knows its depth.
   - On 29 Oct it fired 0 of 14 times: full-depth capture, a 1 SOL clip.
   - **The rule is valid only on captures with full hedge-venue depth** (the 29 Oct live capture, the live feeds). It is NOT valid on March 2024: Binance there is best bid/ask only, so any size above the touch would withdraw nearly every quote.
   - Telling them apart needs the dataset's depth label passed in. That is a code change, not made.
2. **Which book was older at the 12 `cross_venue_skew` withdrawals** (`runs/c4_skew_book_ages.json`; read-only APPROXIMATION from the recorded capture, taking the last recorded book event per venue before each decision time; the replay's view books are rebuilt from those events):
   - **all 12: Binance (the hedge venue) was the older.**
   - Each decision came on a fresh Bybit update (Bybit age 0 ms); the Binance book's last update was 202-415 ms old (median about 265 ms), just above the 0.2 s skew limit; by exchange time, 239-465 ms.
   - Binance's depth@100ms stream sends only on a change, so a quiet Binance book stops updating without being broken.
   - So the skew check fired on a QUIET HEDGE BOOK, below the stale-book and stale-touch limits. It is not the case the review suggested (a quiet Bybit book).
   - Whether a 0.2-0.4 s quiet hedge book should withdraw a resting quote is the owner's decision. The withdrawal record still carries no book ages; adding them is a small observe-only change, not made.
3. **Uncommitted files outside the C4 gate:** core `cli.py`, `config.py`, `fees.py`, `live_feed.py`, `paper_live.py` and outer `tests/test_live_feed_a9.py`, `tests/test_paper_queue_sim.py` (the testnet fee case, the recorder timer and trade arrival stamps). They are NOT in this gate's evidence and stay out of a C4 commit. Their own suite run: `out/integration/phase3_build/post_c4/`.
4. **Reference for the next switch-off identity:** `c4/runs/v118_off` is now the full-day v1_18 run WITH shadow on, so the next batch compares against it and expects every file equal.

## Not done in this batch
C3 (entry refusal on hedge depth), B5 policy table, C1 mechanism, Part D D1/D2: not started. Commit: waiting for the owner's go.
