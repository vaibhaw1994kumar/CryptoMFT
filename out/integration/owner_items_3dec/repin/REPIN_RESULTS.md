# v1_18 re-pin, 3 Dec 2026 (owner, typed in the build session: "Both: re-pin and VM")

EXPLORATORY. Profile v1_18, size 1 SOL, 29 Oct 2026 recording (recorder quality REJECTED, host clock UNKNOWN), --hedge-min-notional 5, VIP fees from the profile, funding as in the 28 Nov baselines.

## What changed in v1_18 (one profile change, file f2f2f096 -> 81a7e92d)
| Item | Key | Value |
|---|---|---|
| 1 | `arb_ticks_from_dataset` | true: the strategy rounds with the instruments' dated grid (0.01), not `arb.venue_ticks` (0.001). Paper sessions take the instruments' tick too (this batch; before, paper refused the switch) |
| 2 | `oms.aggressive_unwind_band_bps` | 30 (ASSUMED): after the residual clock the AGGRESSIVE unwind is a LIMIT IOC 30 bps through the touch, not an unbanded MARKET IOC |
| 3 | `oms.exhausted_flatten` | true: an unwind-exhausted residual joins the breaker's net flatten, or gets ONE flatten plan at the kill switch |
| 7 | `latency_preset`, `timing.from_latency_preset` | tokyo_host_measured (feed MEASURED 22 Nov, entry/cancel 5 ms ASSUMED); the 35 ms singapore Binance floors no longer apply |

The tables show all four changes TOGETHER (the owner asked for one re-pin); they are not separated one at a time.

## 3-hour window (first 180 min of 29 Oct)
Before = committed heads (outer 13d0ff4, core f0d1787) with the old v1_18: equal to the 28 Nov baseline, 26/26. After = the same + the edited v1_18 (+ the paper wiring, which no replay reads): differs in 8 files (`compare_before_after_3h.json`).

| Measure | Before (v1_18 f2f2f096) | After (v1_18 81a7e92d) |
|---|---|---|
| signals | 1 | 1 |
| orders | 1 | 1 |
| fills | 0 | 0 |
| fills_by_role | {} | {} |
| maker_orders | 1 | 1 |
| pairs | None | None |
| gross_usdt | None | None |
| net_usdt | None | None |
| unwind_orders | {} | {} |
| EXHAUSTED_RESIDUAL_FLATTEN | 0 | 0 |
| UNWIND_EXHAUSTED events | 0 | 0 |
| breaker trips | 0 | 0 |
| decision events | {'QUOTE_WITHDRAWN': 1} | {'QUOTE_WITHDRAWN': 1} |

Differences, by file: latency_report (the new preset's timelines), maker_observations / intent journal / orders (timestamps under the new latency: the single quote is withdrawn 1.2 ms earlier), session_limits_and_stops and session_s0_audit (3 S0 holds "inside band", counted on the 0.01 grid), the manifest (the tick-grid note, the effective-settings hash). No decision changed on this window: 1 signal, 1 maker order, withdrawn, no fill.

## Full 29 Oct day
Runs `runs_ok/after_day` and `runs_ok/before_day`: see the section added when they finish.

## Read with care
- **S1 table on the new grid:** the pinned S1 table's depth buckets (1, 2, 4, 8) were fitted in 0.001 ticks. With item 1 on, the strategy measures depth in 0.01 ticks, so a quote 1 tick behind the touch now falls in the bucket the table built for 1/1000 of a SOL price step, about 10 times shallower. That is now inside the pinned candidate and part of every delta here. A refit on the 0.01 grid (the walk-forward, item 4, fits with the dated tick) is the fix; not done here.
- Items 2 and 3 act only when a hedge fails and its unwind runs out; the 3-hour window has no fill, so they are inert there.

## Stale text (listed, not edited)
- CLAUDE.md "Latency preset is `singapore`" (the owner's re-pin moved v1_18 to tokyo_host_measured).
- `simulation/latency_model.py`: the comment "No profile uses this preset".
- `scripts/compare_baselines.py` line 134: "v1_18 ... PINNED at f2f2f096" (comment only; the pin block is the source).
- `profiles/perp_perp_maker_taker_v1_18_case_exit_triggers.yaml` header "= perp_perp_maker_taker_v1_18 + ...": the case profile was NOT re-pinned, so it now differs from v1_18 also in the four re-pin keys (test V118CandidatePairClose updated to say so). Owner: re-pin the case too, or leave it.
- `out/integration/day1/run_day.py` labels (unchanged; they do not name the preset).
