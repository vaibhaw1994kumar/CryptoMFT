# Phase 3 gaps, owner order of 25 Nov (relayed by the coordinator; testnet yes for D1/D2 in this chat)

The batch of 24 Nov is done and committed (core 77cb7ee, outer 9ba31cd); the testnet rerun is in `tokyo_vm/stream_t6_25nov/RESULTS_25NOV.md`.

Order:
1. **C2-C5:** why each is OFF, and how each would be turned on and measured. Answer only, nothing built. Measuring needs ON against OFF economics, which the 24 Nov run rule 6 forbids on the 29 Oct and 8 Nov recordings, so it waits for the server recordings.
2. **Drill runs v1_18's rules.** Copy from `live_paper_setup` and the strategy layer into the drill's `build()`: `close_reservation`, `layer_risk_mode` enforce, the breaker. Record which settings were applied. Reason: both T6 runs sent a reduce-only unwind that Binance refused (-2022), and in count mode the reservation book can never refuse.
3. **D1/D2 + D3 as ONE piece of work.**
   - The chain: `rank_routes` (shadow already computes it), choice, `reserve_candidates` (all or none), `route_fallback` (the fixed pair only if it is eligible now), `keep_candidate` on a fill or `release_candidates` when the plan closes, `hedge_order_problems` on every hedge child.
   - The opportunity must be RE-PRICED for the chosen roles (the strategy prices one maker venue): check whether `CrossVenueArbStrategy` can evaluate both maker venues.
   - `dynamic_role` is accepted only when the config also carries `maker_model_label: ASSUMED_SPOT_FIT_NOT_PERP_CALIBRATED`. Every other profile stays refused; v1_18 is untouched (`--set`/`--case`; the drill builds its own `ExecutionConfig`).
   - **Testnet can show:** candidate reservations on both venues, all or none; release of the unchosen; fallback when the choice is not eligible (forced with a labelled stale-book override); the per-order hedge checks; Binance as maker (GTX) with a Bybit IOC hedge (0.1 SOL meets both minimums).
   - **Report, don't force:** whether the cost score picks Binance as maker on its own. A forced choice is labelled as a drill override.
4. **D4 split**, on fake venues only, with 3 venues. With 2 venues a hedge cannot be split (it may never go to the maker's own venue). Switch OFF.
5. **C1 fit:** fit only from the timings that exist, labelled by source:
   - TESTNET send-to-ack and hedge timings (VM);
   - production-host REST round trips (hostmeasure 24 h).
   The loader is not relaxed: a testnet fit is not `FITTED`, and turning the cap on is the owner's decision.
6. The A3 drills T2, T4, T7 and the graceful-stop half stay NOT RUN (owner: not vital).
7. **K1:** OKX market data only. The production host is the Tokyo VM (owner, 25 Nov); recorded data arrives tomorrow.

Gates for the code batch (2-5): G1 once, G3, the v1_18 3-hour identity and G0, because `session.py` and `ems/layer.py` are on the replay path. Write a purpose line before each run over 10 minutes. Label new reports "production host: Tokyo VM".
Open owner item, not to be changed without the owner's word: the 1c unwind went to a stale hedge venue; the B1 eligibility checks would be the natural fix.
