# 29 Oct full-day checks (coordinator relay of 3 Dec): build-session notes

The design session took items 1 and 2 on the user's word (3 Dec). The build session stopped its one-switch runs (`run_one_switch.sh`, unfinished, no results). Below is what was found before the stop, handed over so it is not redone, plus item 3. EXPLORATORY: 29 Oct recording (REJECTED), v1_18, 1 SOL.

## Item 3: why my BEFORE (35 fills, +0.163 USDT) differs from the design session's base (40 fills, +0.109)
Read from the two manifests' release_identity:
- **Main difference: the dataset settings.** Mine run through `out/integration/day1/run_day.py`, which passes `--dataset mar2024`, so they carry the March-2024 matching windows (`maker.dedupe_window_s` 0.15 and `evidence_window_ms` 50). The design session passed `--dataset none` (the profile's own values).
- **Also different:**
  - Theirs add the observe-only overrides (equity_curve, markout_resolve exact, markout_mid_max_age_s 2) and two settled-funding files.
  - Code: theirs 3c71d13 / 212940f; mine 13d0ff4 / f0d1787. That adds items 2-3 (inert that day) and other sessions' B5 / B7 follow-ups.
- **Not separated by a run.** The AFTER runs nearly agree: mine 51 signals, 79 orders, 20 fills, +0.134; theirs 51, 80, 22, +0.134.
- **Consequence:** every `run_day.py` result on a 2026 recording, the pinned 3 h identity baselines included, uses the March-2024 windows. W12 item 1 called this "unasked" when it made `--dataset` required on the session command. Whether run_day should pass `none` is the owner's call; changing it would move the baselines.

## Item 1 (found before the stop): what TIME_INTEGRITY_BLOCK covers
- **Per event, not per window** (core session.py on_event). On a blocked event the book is still applied, a resync is scheduled and the dislocation monitor is fed. The strategy, oms.advance_time, oms.on_book_update and markouts are skipped.
- **46,614 blocks** (after_day run). Flags: PEER_FEED_DELAYED only 27,146; FEED_DELAYED + PEER 11,678; FEED_DELAYED only 7,790. They cover 747 distinct seconds (1.5% of the 14 h recording) in 53 minutes.
- **20:43 to 20:51 UTC:** 100% of BOOK events on BOTH venues are blocked; trade prints are never blocked. Binance book receive-minus-exchange delay has a median of 18 to 31 s (max 35 s); Bybit is mostly under 100 ms, so its books are blocked as PEER_FEED_DELAYED. For about 9 minutes, in the day's fastest market, the session makes no book-driven decision: no quote withdrawal or reprice, no OMS book triggers. Trade prints still reach the fill simulator.
- **Fills:** in my runs none occurred in that window, except the BEFORE run's fill at 20:41:19 as the backlog started.
- **Not verified:** a lag that builds to about 30 s during a message burst and drains afterwards looks like a host or recorder backlog rather than exchange latency.

## Item 2 (found before the stop): the all_on breaker trip
- **The 20:53:01 difference is not what trips the breaker.** In both runs the reprice ends with nothing resting (repin_set: the amend crosses and the order is cancelled by the venue; all_on: a bare postonly_would_take_liquidity reject). Later orders are the same.
- **The trip:** at 20:54:13.74 both runs get the same Bybit maker fill (1 SOL sell at 96.93, 4 parts) and send the same four Binance hedge IOCs at limit 96.92. In repin_set all four FILL. In all_on all four expire unfilled (ioc_expired_unfilled). Three-plus consecutive failures trip the breaker, and the residual is unwound with a 1 SOL buy at 97.02.
- **Candidate:** recorded_truth_books (a taker arrival is matched against the recorded truth book at its exchange arrival time, `queue_adapter._truth_book`). Not confirmed by a one-switch run.
- **Is it realistic?** Probably yes. Binance prints show buyers lifting the ask from 96.92 to 96.93 at exchange times about 20:54:13.56 to 13.69, 50 to 180 ms before the hedges arrived (about 13.74). Those prints reached the recorder only about 300 ms later (receive 13.86 to 13.90), so the bot's view still showed 96.92. Matched against the truth book at arrival, the IOCs meet 96.93 and expire; matched against the stale view (repin_set), they fill at 96.92, which is optimistic.
