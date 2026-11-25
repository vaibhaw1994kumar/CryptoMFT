# D1/D2 (with the D3 route step) on the real testnets: PASS

Owner, 25 Nov: "yes, D1/D2 on testnet". The run used the production host (Tokyo VM, owner-named 25 Nov) and was a TESTNET run: Bybit and Binance testnet only, keys from the VM's environment. Run 24 Nov, 20:33 UTC.

- **Code:** the working tree after core 77cb7ee and outer 9ba31cd, plus the uncommitted D1–D3 batch, synced by rsync. The 7 key files matched the Mac byte for byte, and the offline tests passed on the VM.
- **Rules applied:** v1_18's own session rules: FILL_TRIGGERED, layer risk mode **enforce**, route mode count, `close_reservation` **true**. **One drill override:** `execution.routing.mode dynamic_role` with `maker_model_label ASSUMED_SPOT_FIT_NOT_PERP_CALIBRATED`. The v1_18 profile was not edited.
- **Size:** 0.1 SOL, the larger of the two venues' minimums.
- **Orders:** 5 sent, out of a budget of 12. Accounts flat before and after. A hedged pair from case 1 (Binance +0.1, Bybit -0.1) was closed by the drill's cleanup.
- **Report:** aggregates only, no order ids (`testnet_d1d2_drill.json`).

| Case | What happened | Shows |
|---|---|---|
| 1. Binance rests | Route DYNAMIC_CHOICE (rest BINANCE, hedge BYBIT). Candidate reservations on **both** venues while the bid rested. **A real Binance maker fill**, then the chosen candidate revalidated (passed) and kept; Bybit's candidate (0.1) released. The hedge went to **Bybit** (IOC SELL) and FILLED. Plan RECONCILED, then CLOSED. | D1 reservations and release; D2 per-order hedge checks passed; Binance as maker works end to end |
| 2. Bybit rests (the fixed pair through the dynamic step) | ROUTE; both candidates held while resting; no fill; withdrawn; **every candidate released** | D1 release when unfilled |
| 3. Fallback (drill override: Binance's quote budget forced used up) | **SKIP**: the chosen route was not eligible (`MESSAGE_BUDGET_EXHAUSTED`). The fixed pair was healthy, but the signal was priced for the other direction, so it was not traded at the wrong price. **0 orders sent.** | D2 fallback rule |
| 4. No route (drill override: Binance book forced STALE for one decision) | **NO_ROUTE**, `FIXED_NOT_HEALTHY` (the fixed pair needs Binance as its hedge venue). **0 orders sent.** | D2: falls back only to a fixed pair that is eligible now |
| 5. All or none (drill override: the layer sees a venue cap of 0.15 and a Bybit base of -0.06) | The chosen Binance bid fits but Bybit's candidate does not, so the **package is refused**. 0 reservations held afterwards, **0 orders sent**. | D1 all-or-none |

**The cost score on its own:** in cases 1 and 2 the score's best route was **Bybit rests, Binance hedges**. Binance rested in case 1 only because the drill named it. So on this data the score would not pick Binance by itself. This is on record, not a finding about live economics.

**Testnet cannot show:**
- A split. With two venues, a hedge may never go to the resting venue, so D4 is shown on fake venues with three venues.
- Whether the strategy's edge would choose Binance on real prices. The roles here were named by the drill.
- A hedge refused by its per-order checks. That is a unit test only.
