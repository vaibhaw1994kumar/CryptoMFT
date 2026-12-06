# Time-stop close trigger on the candidate: before and after (owner, 7 Dec: "Yes, run it")

Question put to the owner: "Run a before and after of the time-stop close trigger, the one close-path gap that needs no new data?" Answer: "Yes, run it".

## Reuse note (written before the runs)

**EXISTS**
- The trigger: `arb.close_triggers` may list `time_stop` (`strategies/arb_strategy.py`, `ArbConfig`): when the oldest open pair is older than `arb.max_pair_hold_s` (3600 s in v1_20, ASSUMED, inert today) a closing quote is sent at the maker touch whatever the edge. It is post-only and never aggressive.
- `arb.close_withdraw: edge_closes_only` (built 21 Nov, item 6 c, OFF in every profile): a non-edge closing quote is exempt from quote withdrawal. Without it a time-stop quote is withdrawn at once and sent again.
- **Two earlier measurements, both on v1_18, full 29 Oct day, singapore latency, 0.001 grid:**
  - `out/integration/v118/V118_RESULTS.md` run D (20 Nov): time_stop and funding on; the churn finding (2,510 time-stop signals, 13 maker fills at -5 to -8 bps).
  - `out/integration/single_candidate/ITEM6_REPORT.md` 6 c (21 Nov): the same with `edge_closes_only` on: 256 fills against 87, end position 0.92 against 1.90 SOL a side, equity at mids -1.664 against -0.342 USDT.
- I asked the owner for this run before I had found those two. They are the same experiment on an older profile. What this run adds: the candidate v1_20 (Tokyo latency, the dated tick grid, recorded truth books, hedge_cap sizing, the replay clock), and time_stop alone, without the funding trigger.

**CHANGE**: none. No code, no profile. Three runs with run overrides and a case label.

**NEW**: nothing in `src/`. One run script in this folder.

## Runs

Core commit 2b75d78, outer commit 88deb99 (working tree, 7 Dec; the three runs started together and read the same source). Profile `perp_perp_maker_taker_v1_20`. Switches on per run: `ts` = `arb.close_triggers ["edge","time_stop"]`; `ts_keep` = the same plus `arb.close_withdraw edge_closes_only`; `off` = none. Data window: 29 Oct, the full day, recorded session with truth books, 1 SOL clip. Host: Mac. All three ended rc 0 after about 89 minutes each.

All figures EXPLORATORY: v1_20, 1 SOL, one day (29 Oct), profile fees, no funding, simulated fills.

## Result: the time stop sent nothing on this day

| | off | ts | ts_keep |
|---|---|---|---|
| Signals (opening / edge close / time-stop close) | 16 / 21 / 0 | 16 / 21 / 0 | 16 / 21 / 0 |
| Orders | 67 | 67 | 67 |
| Fills (Bybit / Binance) | 12 / 12 | 12 / 12 | 12 / 12 |
| End position a side | 0.4 SOL | 0.4 SOL | 0.4 SOL |
| Equity change at book mids | -0.0837 USDT | -0.0837 USDT | -0.0837 USDT |

`compare_sessions` over the 33 output files: `ts` differs from `off` only in the settings hash of the manifest; `ts_keep` only in the settings hash and the one line of the limits file that echoes the `close_withdraw` setting. Every signal, order, fill and ledger row is the same.

## Why

- The circuit breaker tripped at 21:06:22 UTC (three consecutive hedge failures) and it resets only by hand. From then to the end of the day it blocked 516,733 signal evaluations, closing quotes included.
- Before the trip no open pair was older than about 31 minutes (entries at 20:33 and 20:36, closes from 20:54, oldest first), under the 60-minute limit.
- The 0.4 SOL left open was entered at 21:05. It reached 60 minutes at 22:05, an hour after the trip, so the time stop never had a quote to send.

So this day cannot measure the time stop on v1_20. The two older v1_18 measurements above stay the only evidence (churn without `edge_closes_only`; more fills and a worse equity figure with it).

## What this does and does not show

- Shown: with the time stop listed, v1_20 reproduces the baseline exactly on a day where it never becomes active. The setting is inert until a pair is 60 minutes old.
- Not shown: any effect of the time stop on v1_20. That needs a day (or an arm) where a pair stays open past 60 minutes while the breaker is not tripped: a second day (30 Oct is on the Tokyo VM), or this day with the breaker's simulated operator reset.
- Found on the way: after a breaker trip a hedged pair stays open until an operator resets the breaker, because the breaker blocks closing quotes as well as opening ones. That is the rule as written (manual reset only), stated here because it decides this result.

## Not run

Gates: none needed (no code or profile changed). No second day. No run with the breaker reset.

## Added in this order

New files: `run_arms.sh` (a run wrapper in this folder, no logic). New classes: none. New functions: none.
