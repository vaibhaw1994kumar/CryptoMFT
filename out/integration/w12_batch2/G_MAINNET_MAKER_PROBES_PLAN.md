# W12 batch 2, item G: mainnet maker probes for perp fill validation (PLAN ONLY: no keys, no orders; the owner decides)

**Why:** every maker fill in the replays is simulated (queue model, spot prior, perp-unvalidated). Testnet books are not real queues. Only real resting orders on mainnet show whether the simulator's queue position, fill timing and markouts are right.

## What to probe
| Item | Proposal |
|---|---|
| Venues | Bybit SOLUSDT linear (the maker venue) first; then **Binance USD-M as a maker** (the open "Binance maker" question) |
| Size | each venue's minimum: Bybit 0.1 SOL; Binance 5 USDT notional (about 0.07 SOL) |
| Orders | PostOnly at the touch and one or two ticks behind it; each rests up to 60 s, then is cancelled; on a fill, closed at once with an IOC on the same venue (reduce-only), so no position is carried |
| How many | 20 orders per venue per session, 3 sessions across busy and quiet hours: about 120 orders in all |
| Recording | the same three-venue recorder runs at the same time, so each probe can be replayed against the recording (the A2 parity rule, keyed alignment from item E) |

## Cost cap (owner to set)
- **Per probe, filled:** about the spread plus the taker fee plus the move over the close: about 1-3 bps of about 7 USDT, so under 0.01 USDT. Unfilled probes cost nothing.
- **Proposed hard caps** (checked before every order, refusing the rest):
  - the realised loss in a session at most 2 USDT;
  - 120 orders in all;
  - one open order per venue;
  - a flat position after every probe, with the drill stopping if not flat.

## What it validates
- **Queue:** the displayed size ahead at placement against the time to fill. The simulator's `queue_ahead` and its fill against the real fill.
- **Fill timing:** our order's placement, the first print through or at its price, and our fill report (venue and private stream). The simulator's fill time against the real one.
- **Markouts:** the maker fill's 0.05, 0.1, 0.25, 1 and 5 s markouts, real against replayed.
- **Binance maker:** whether a Binance PostOnly at the touch fills in a way the model can follow (today the March data has no Binance depth).

## Which script it extends
- **`scripts/testnet_amend_drill.py`**, whose T3 and T6 steps already place one real maker order each and wait for a fill. A new `--steps PROBE` would add:
  - a mainnet mode refused unless a run flag AND an environment confirmation are both present;
  - the cost caps above;
  - the probe loop;
  - an aggregates-only report (no order ids, no raw responses).
- The script's testnet-host refusal stays the default.
- **Keys:** mainnet keys only from environment variables, trade permission limited to SOLUSDT if the venue allows it, no withdrawal permission.

## Open decisions for the owner
1. Go or no-go at all, and the cost cap.
2. Bybit only first, or Bybit and Binance together.
3. Where it runs: the Tokyo VM, the production host.
