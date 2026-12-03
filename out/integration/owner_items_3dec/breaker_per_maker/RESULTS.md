# Decision 1 (owner 3 Dec: "yes, use your recommendations for all decisions"): the breaker counts hedge failures per maker order

EXPLORATORY. 29 Oct 2026 recording (REJECTED), v1_18 (81a7e92d) + recorded_truth_books, 1 SOL, `--dataset none`, cut at 674 min (about 21:10:52 UTC). `run_window.sh`.

| | switch OFF (`truth_off`) | `breaker.count_per_maker_order` ON (`truth_on`) |
|---|---|---|
| The 4 hedge chains of maker order d0bc93 at 20:54:13.745-.753 | 4 REJECTED first outcomes = 4 consecutive failures | the same 4 REJECTED = ONE failure |
| Breaker | TRIPPED 20:54:13.777, "consecutive_failures: 3 >= 3"; the residual escalated and unwound | no trip; the retries HEDGED at 20:54:13.998 |
| Signals (after 20:48) | 17 (5) | 45 (33) |
| Fills | 9 | 18 |

Orders, fills and signals before 20:54:13.777 are identical in both runs (checked row by row), so the only cause of the difference is the per-maker-order count.

**Read with care:**
- The four IOC hedges at 96.92 fail under recorded_truth_books because the Binance ask was already 96.93 at their arrival; the bot's view was about 300 ms late. That is realistic. The switch changes only how ONE missed maker order is COUNTED, not whether the hedge failed.
- Three failures on three different maker orders still trip (test `BreakerCountsPerMakerOrder`).
