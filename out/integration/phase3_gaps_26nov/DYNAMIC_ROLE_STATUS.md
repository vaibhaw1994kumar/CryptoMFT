# dynamic_role: what is wired, what is still missing (26 Nov, read from the code; nothing changed)

## The coordinator's correction is right
"D1–D3 ... not wired" does not hold for `dynamic_role`. It was wired on 25 Nov (core f6760d6, outer f2efeea):
- **Load:** `ems/config.py` accepts `execution.routing.mode: dynamic_role` only together with `maker_model_label: ASSUMED_SPOT_FIT_NOT_PERP_CALIBRATED`. Without the label it is refused.
- **Session:** `session.py` `_dispatch` calls `_dynamic_route` in FILL_TRIGGERED. The route steps:
  - the strategy's priced maker venue;
  - its B1 eligibility (`rank_routes`);
  - D2 `route_fallback`, which falls back only to the fixed pair, and only when it is eligible now; a fallback to the other direction is skipped, never traded at the wrong price;
  - one `DYNAMIC_ROUTE_DECISION` per call.
- **Layer:** `ems/layer.py`:
  - D1 candidate reservations on both venues, all or none;
  - keep or release at fill;
  - the D2 per-order checks on every hedge child.
- **Replay:** `new_backtest/session_replay.py` refuses it.
- **Testnet:** D1/D2 drill PASS on the Tokyo VM (`tokyo_vm/d1d2_25nov/RESULTS_25NOV.md`):
  - a real Binance maker fill hedged on Bybit;
  - release, fallback-skip, no-route and all-or-none, each shown.
- **What `split` still lacks** is the OMS wiring, which is the D4 plan.

## Still missing
1. **The maker model is not calibrated for a perp.** The label says so, and the queue parameters are `SPOT_PRIOR_PERP_UNVALIDATED` (decision E). A Binance resting quote is priced and simulated with a Bybit-spot fit. There is exactly one real Binance perp maker fill, from the testnet drill.
2. **No evidence that the cost score picks Binance as maker on its own.** In both drill cases the score's best route was "Bybit rests, Binance hedges". Binance rested only because the drill named it.
3. **No profile carries it.** v1_18 is fixed-route. Turning it on is a new profile version (G4), the owner's call.
4. **Stale text, harmless:**
   - `ems/config.py` lines 14–15, and `ROUTING_REFUSED["dynamic_role"]` ("refused ... until the owner decides at Part D");
   - `ems/risk.py` line 81 ("read by no runtime").

   All three now describe only the missing-label case. A one-line fix goes in the D4 batch if the owner wants it.

## The replay refusal stays
It should be lifted only with all four of the following:
1. **A recording with the resting venue's full depth for both directions.**
   - March has Binance best bid/ask only, and Oct 2024's Binance "book" is a copy of the trades. Neither can model a Binance resting quote's queue.
   - The Tokyo VM recordings do carry Binance full depth (diff stream `@depth@100ms` plus snapshot) and trades.
   - Two caveats: 100 ms batching hides the order of events inside a batch, and there is no per-order queue data.
2. **A perp maker-fill check on Binance from real fills, never the simulator's own.** Either the queue fit validated on Binance perp, or a stated error bound against real resting-order outcomes. Today there is one fill.
3. **The replay engine shown to produce the same route decisions as a paper session on the same recording.** This is the A2 parity for a dynamic route; it inherits the open A2 timing difference.
4. **ON-against-OFF only on the server recordings,** never the 29 Oct or 8 Nov recordings (rule 6 of 24 Nov).

**Evidence available now without lifting anything:** `routing.mode: shadow` already runs in a replay. It records, per signal, the counterfactual best (rest, hedge) route. It could count, on the VM recordings, how often the score would choose Binance to rest. That is an observation, not economics.
