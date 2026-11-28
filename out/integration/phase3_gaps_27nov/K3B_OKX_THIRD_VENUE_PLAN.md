# K3B: OKX as a full third venue (PLAN, not built; 28 Nov)

## Owner direction (28 Nov, typed in chat)
"the maker exchange would be bybit and okx and Binance would be for hedge, but it is not a fixed rule, if the opportunity is there, we can place maker on Okx and hedge on Bybit or Binance... the strategy is not our concern but the trader's... We are adding Okx as the third exchange in our system, okx position should be closed by the strategy layer itself, we need to have websocket connectivity with Okx as well, I will provide testnet keys for Okx"

## What this changes in K3
| K3 choice | Now |
|---|---|
| Decision 3: OKX hedge-only | **Reversed.** OKX is a full venue. It can rest the maker (post-only, amend, the S0 reprice) or hedge (IOC, market, reduce-only), with the role chosen per opportunity by the strategy. |
| Decision 4: a separate `hedge_venues` list | **Superseded.** OKX joins `strategy.venues` (two or more venues). `hedge_venues` and its start refusal are removed. |
| Decision 7: who closes the OKX position | **Answered: the strategy layer.** The platform still owns the safety exits on every venue: the breaker flatten, the kill switch, residual unwinds and the loss stop (question 1 below). |
| Decision 5: `close_reservation` with split | Unchanged, still open. It matters only for D4 split. |
| "Demo" | OKX's testnet IS "Demo Trading" (keys made under Trade > Demo Trading). It is the same thing as the Bybit and Binance testnets. Mainnet orders stay refused on every venue, as today. |

**Kept from K3 (built, uncommitted):**
- the demo REST transport, signing, the demo-header rule, sizes in contracts and the client-id map;
- the private `orders` stream, the reject table, the demo public feed, the keys and the account reads.

## The work, in phases (each phase: a plan check, then build, one gate set, the owner's yes to commit)
### Phase 1: OKX as a maker venue (transport and stream; no session change)
- Rest a post-only limit (`ordType post_only`), with GTC lifetime handled as on Bybit (the OMS's maker lifetime).
- Amend in place: `POST /api/v5/trade/amend-order` (`newSz`, `newPx`, by `clOrdId`), with the alias rule the Bybit and Binance transports use. The S0 reprice then runs on OKX through REPLACE, as on the other two.
- **A post-only that would cross:** OKX CANCELS it rather than refusing it. The order goes to `canceled` with a cancel source. The exact field and value are UNVERIFIED, so it maps to `postonly_reject` only once a demo order shows it; until then it is unclassified (fail closed).
- **Rate limits:** the amend bucket (60 per 2 s per instrument, from the docs).
- **Fakes first, then a demo drill** (needs your keys and your typed yes):
  1. the keyless public instruments call (SOL-USDT-SWAP's ctVal, lot, minimum and tick);
  2. the account check;
  3. one small IOC;
  4. one post-only rest, then an amend, then a cancel;
  5. the private stream reporting each step.

  This is the T8-style drill that turns the "spec" rows into "observed".

### Phase 2: the N-venue session (`strategy.venues` with three venues)
About 40 places read exactly two venues today. They group into:
- **config and start-up:**
  - `AppConfig.venues` is typed as a 2-tuple;
  - `_validate_strategy_venues`;
  - margin sections;
  - in `paper_live`: the feed-settings equality, `verify_accounts_for_start`, the fee check, the tier read, the clock probe, the restart reconciliation, and the private-stream router;
  - in `testnet.py`: `markets_for` and `environment_testnet_adapters`.
- **market data:**
  - in `session.py`: books for every venue, the book gate, the latency model, the time monitor, and the alignment policy.
- **risk and safety:**
  - the circuit breaker, which is built with exactly two venues (`CircuitBreaker(cfg, venues[0], venues[1])`);
  - the breaker flatten and `_flatten_surviving_leg`;
  - the dislocation monitor (two venues);
  - the residual hedge-venue priority;
  - per-venue limits and the loss stop.
- **routing:**
  - the fixed maker/hedge assignment (`set_routing` only when there are two venues);
  - `dynamic_role`, which ranks the two directions of one pair. With three venues it ranks every (rest, hedge) pair, six in all;
  - the D4 split's `_check_split_venues`.
- **The strategy interface:** the trader's strategy decides the pair and the maker venue for each opportunity, through the existing `Opportunity.buy_venue` / `sell_venue` and the maker venue.
  - The platform gives the strategy every venue's book, position and fees, and runs its choice with the same checks on every venue.
  - The built-in `CrossVenueSpreadStrategy` reads `venues[0]` and `venues[1]`. It stays a two-venue strategy, and a session can run one per pair.
  - **Closing positions** is the strategy's: it sends closing opportunities (reduce-only) like any other. The platform does not invent closes.
- **The rule kept:** every per-venue check covers EVERY venue an order may go to, or the session refuses to start (no venue trades unchecked).

### Phase 3: data and replay for three venues
- **Recorder:** the Tokyo VM recorder records Bybit and Binance. OKX's books (400 levels) and trades must be recorded too before any replay or backtest result with OKX can exist. The K1 1-hour check showed the public feed works, but it is not recorded into the session format yet.
- **Replay:** `new_backtest` replays two venues. Three venues need the replay feed, the maker queue simulation for an OKX maker (needs the OKX full book plus trades) and the latency preset for OKX (singapore, Tokyo measured about 9 ms p50 in K1).
- **Rule kept:** no profit figure with OKX until its recorded data exists. No synthetic depth.

### Phase 4: a profile
- A new profile version with three venues, the fee presets read from each account, and OKX latency.
- v1_18 stays as pinned. G4 (the new version with OKX off) must equal its parent.

## Keys (environment variables only)
- **Never paste a key in chat.** Set the variables in the shell that runs the drill (Mac), or in `~/.cmft_testnet.env` on the VM beside the Bybit and Binance keys. The code reads them at each request and never prints or logs them.
  - `OKX_DEMO_API_KEY`
  - `OKX_DEMO_API_SECRET`
  - `OKX_DEMO_PASSPHRASE`
- **On OKX:** make the keys under Demo Trading, with trade permission. Set the demo account once by hand: net position mode, cross margin, the leverage the profile names, and USDT in the trading account. The code only reads these settings.

## Questions for the owner
1. **Safety exits on OKX:** the strategy closes positions, but does the platform keep its own safety exits on every venue, OKX included?
   - The exits in question: the breaker flatten, the kill switch, residual unwinds and the loss stop.
   - Proposed: yes. Otherwise a strategy fault leaves an OKX position nobody closes.
2. **Order entry:** REST, as on Bybit and Binance, with the websocket for market data and the private order stream (proposed). OKX also takes orders over its private websocket; that could come later, measured against REST on the VM.
3. **Order of work:** Phase 1 first, because it is independent, and the demo drill can run as soon as the keys are set. Phase 2 next. Phase 3 can start in parallel on the VM recorder.
4. **Env names:** keep `OKX_DEMO_*`, or rename to `OKX_TESTNET_*` to match the Bybit and Binance names?
