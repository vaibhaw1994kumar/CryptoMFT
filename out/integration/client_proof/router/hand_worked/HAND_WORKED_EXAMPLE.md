# Step 5a (i): the venue selector, worked by hand (3 Dec 2026)

**Label: mechanics only, inputs ASSUMED.** Every book and fee below is made up for the example; none comes from a recording. The point is to show the rule computes what it says. It says nothing about whether a route makes money.

**The code:**
- `crypto_stat_arb/ems/venue_selector.py`:
  - `rank_routes`: eligibility checks (B1) plus a cost score (B2) for N venues;
  - `route_fallback` (D2);
  - `split_hedge` / `settle_split_hedge` (D4);
  - `route_record` / `verify_route_chain` / `reproduce_route_decision` (B3).
- The session builds the inputs in `crypto_stat_arb/session.py` `route_inputs`. Each number here was computed by hand first. `check_hand_worked.py` then runs the code on the same inputs and compares; its output is in `hand_worked_check.json` and `hand_worked_check.log`.

## What the score contains in a session (read this before any routing claim)
`session.route_inputs` fills three of the ten cost terms:
- `maker_bps`: the resting venue's configured maker rate.
- `hedge_taker_bps`: the hedge venue's taker rate.
- `hedge_slippage_bps`: the walk of the hedge venue's book for the size, against its touch.

The other seven are passed as None, so they are NOT_EVALUABLE and left out of the total:
- `adverse_bps`, `miss_cost_bps` and `latency_drift_bps`;
- `funding_bps`, `capital_bps`, `tail_risk_bps` and `residual_risk_bps`.

A shadow "best route" is therefore the cheapest route on **fees plus hedge-book depth only**. The three eligibility checks a replay has no reader for are passed and listed in every record (`ROUTE_NOT_EVALUABLE_PASSES`): `account_confirmed`, `position_mode_ok` and `margin_reserved`.

## Example 1: rank three venues for one resting buy of 1.0 SOL
The passive leg rests a bid; its hedge SELLS 1.0 into the hedge venue's bids.

**Fees** (bps; the raw configured rate, as `route_inputs` reads it):

| Venue | Maker | Taker | Source |
|---|---|---|---|
| BYBIT | 1.0 | 3.2 | `bybit_perp_vip5` (PUBLIC_SCHEDULE_UNVERIFIED) |
| BINANCE | 0.0 | 1.7 | `binance_perp_vip9` (PUBLIC_SCHEDULE_UNVERIFIED) |
| OKX | 2.0 | 5.0 | ASSUMED for this example; `fees.FEE_TIERS` has no OKX tier yet |

**Hedge books (bids) and the walk for 1.0.** Slippage = (touch − VWAP) / touch × 10 000 for a sell.

| Venue | Bids | VWAP for 1.0 | Slippage |
|---|---|---|---|
| BYBIT | 100.00 × 0.4, 99.99 × 1.0 | (40.000 + 0.6 × 99.99) / 1 = 99.994 | 0.6 bps |
| BINANCE | 100.00 × 0.2, 99.99 × 0.2, 99.98 × 5 | (20.000 + 19.998 + 59.988) / 1 = 99.986 | 1.4 bps |
| OKX | 100.00 × 2 | 100.00 | 0.0 bps |

The cost of hedging on each venue is its taker fee plus its slippage: BYBIT 3.2 + 0.6 = 3.8, BINANCE 1.7 + 1.4 = 3.1, OKX 5.0 + 0.0 = 5.0.

**Route totals.** Total = maker fee of the rest venue + hedge cost of the hedge venue. All six ordered pairs; a venue is never paired with itself.

| Rest → hedge | Total (bps) | |
|---|---|---|
| BINANCE → BYBIT | 0.0 + 3.8 = **3.8** | best |
| BYBIT → BINANCE | 1.0 + 3.1 = **4.1** | the fixed route (what trades) |
| BINANCE → OKX | 0.0 + 5.0 = 5.0 | |
| OKX → BINANCE | 2.0 + 3.1 = 5.1 | |
| OKX → BYBIT | 2.0 + 3.8 = 5.8 | |
| BYBIT → OKX | 1.0 + 5.0 = 6.0 | |

Expected result: `best` = BINANCE → BYBIT and `best_differs_from_fixed` = true. The fixed route costs 0.3 bps more on these inputs.

### 1b. The best venue is out of message budget
Set BINANCE's rest-role `message_budget_ok` to false. BINANCE → BYBIT and BINANCE → OKX become INELIGIBLE with the reason `rest:BINANCE:MESSAGE_BUDGET_EXHAUSTED`. The cheapest eligible route is BYBIT → BINANCE at 4.1, which is the fixed route, so `best_differs_from_fixed` = false.

### 1c. A venue's feed is not healthy, and the fallback
Set BINANCE's `feed_healthy` to false in both roles. Every route that touches BINANCE is INELIGIBLE, including the fixed route BYBIT → BINANCE, with the reason `hedge:BINANCE:FEED_NOT_HEALTHY`.

Eligible routes: OKX → BYBIT at 5.8 and BYBIT → OKX at 6.0, so `best` = OKX → BYBIT. `route_fallback` then gives:
- the dynamic choice passes revalidation (failure ""): ROUTE OKX → BYBIT, reason `DYNAMIC_CHOICE`;
- the dynamic choice fails revalidation (`REVALIDATION_FAILED`) and the fixed route is not eligible now: NO_ROUTE, `block_new_entries` true, `fixed_reasons` ["hedge:BINANCE:FEED_NOT_HEALTHY"]. New entries stop, and unwinds and the breaker still run.

### 1d. Nothing passes silently
Run the inputs of Example 1 with no `not_evaluable_passes`. The three checks without a reader are None, so every route carries `rest:<v>:ACCOUNT_NOT_CONFIRMED:NOT_EVALUABLE`, `...MARGIN_NOT_RESERVABLE:NOT_EVALUABLE` and `...POSITION_MODE_MISMATCH:NOT_EVALUABLE`, plus the same three for the hedge leg. No route is eligible, and `best` = None.

## Example 2: the split hedge across two hedge venues
The maker filled on BYBIT (SOL-USDT-PERP); hedge: SELL 1.0. BYBIT is given as a candidate too and must be excluded, because the same contract on the same venue is no hedge.

The rule takes the next unit where the price after the taker fee is highest (for a sell). Effective price = price × (1 − taker / 10 000):

| Level | Effective price | Order taken |
|---|---|---|
| BINANCE 100.00 × 0.2 | 100.00 × 0.99983 = 99.983 | 1st, 0.2 |
| BINANCE 99.99 × 0.2 | 99.99 × 0.99983 = 99.9730017 | 2nd, 0.2 |
| OKX 100.02 × 0.5 | 100.02 × 0.9995 = 99.96999 | 3rd, 0.5 |
| BINANCE 99.98 × 5 | 99.98 × 0.99983 = 99.9630034 | 4th, 0.1 (the remaining quantity) |
| OKX 100.00 × 2 | 99.95 | not reached |

Expected result:
- pieces BINANCE 0.5, OKX 0.5; `excluded` ["BYBIT"]; reason SPLIT; unplaced 0;
- average effective price (0.2 × 99.983 + 0.2 × 99.9730017 + 0.5 × 99.96999 + 0.1 × 99.9630034) / 1.0 = 99.97249568.
- With venue rules (lot 0.01, minimum quantity 0.01, minimum notional 5 USDT on both venues), nothing changes.
- With an OKX minimum quantity of 1.0 (hypothetical), the OKX piece of 0.5 is below its minimum and moves to the cheapest venue that can take it (BINANCE, the higher effective touch). The result is BINANCE 1.0, reason ONE_VENUE.

**Settling one split** (`settle_split_hedge`, parent 1.0). ONE parent residual across venues:

| Outcomes | Groups | Expected |
|---|---|---|
| BINANCE sent 0.5, filled 0, `margin_insufficient`; OKX sent 0.5, filled 0.5 | none | filled 0.5, residual 0.5, RETRY on [OKX] |
| same | BINANCE and OKX in one group `tokyo` | OKX excluded CORRELATED:tokyo, UNWIND, correlated true |
| both filled 0, both `margin_insufficient` | none | the same non-retryable cause twice counts as correlated: UNWIND |

## Example 3: the decision record
- Records for 1a and 1c are chained with `route_record` (seq 0 and 1, the genesis hash first): `verify_route_chain` gives ok.
- Changing one cost term in record 0 makes it give "hash does not recompute" at seq 0.
- `reproduce_route_decision` on each record gives back the decision stored in it, from the record's own inputs alone.

## What this does and does not show
- PROVEN by this example, once the check passes: on these inputs the code reproduces the hand result for ranking, eligibility, fallback, split pieces, settlement and the record chain.
- NOT shown: that any route is cheaper in practice. Seven of the ten cost terms are not evaluated in a session, the OKX fee is ASSUMED, and the books are invented. The over-the-day comparison is step 5a (ii), on the three-venue replay.
