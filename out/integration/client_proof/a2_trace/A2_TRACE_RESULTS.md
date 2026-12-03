# Evidence sprint item 5: the A2 trace (3 Dec 2026, read-only, time-boxed)

**What this covers:**
- **Case:** the 23 Nov A2 parity case. A 1-hour paper session on the Tokyo VM is compared with the session replay of its own recording.
- **Inputs:** the local copies only, nothing run: `out/integration/a2_parity/vm_case_edge_m2/{paper,replay}`, and `vm_case_edge_m2_proc195/replay`, the 26 Nov VM rerun with `timing.processing_ms.strategy=1.95`.
- **Time origin:** t = 0 at the paper's first signal-file timestamp, 1795461405.7148 s.
- **Not committed:** the sprint rule needs the owner's yes.

## 1. The first difference at +54 s: cause already found and confirmed (26 Nov)

**PROVEN** (`phase3_gaps_26nov/A2_CASE_STATUS_AND_RERUN.md`):
- **The difference:** paper's quote withdrawal at +53.68 s was requested about 3.15 ms later than the replay's.
- **The race:** with the identical cancel-effect draw (5.86 ms), paper's cancel took effect after a trade print 4.4 ms later, so 0.3 SOL filled. The replay's cancel took effect before the print.
- **The cause:** host processing time. Paper stamps decisions with the host clock; the replay uses the recorded receive time plus `timing.processing_ms`, which is 0 in v1_18.
- **Confirmed by the rerun (R1, +1.95 ms):** the 0.3 SOL fill appears in the replay at the same nanosecond as in paper.

## 2. The 16 paper-only signals from about +46 min

**Finding: they reduce to ONE divergence at +2748.25 s. Everything after it follows from it.**

| Time (s) | Paper | Replay R1 |
|---|---|---|
| 2637.46, 2681.84 | Closing quote (close trigger "edge"), SELL 1.0 on Bybit, conditional edge −1.90 / −1.91 bps, withdrawn unfilled | **The same** (withdrawn at 2637.889 / 2681.862, within 1 ms of paper) |
| **2748.25** | Closing quote SELL 1.0 on Bybit at 73.209, **conditional edge −1.904 bps**. Acknowledged 2748.256, **0.3 filled at 2748.261**, withdrawn 2748.277 (`edge_below_threshold`), hedge BUY 0.3 on Binance filled 2748.296 | **No signal and no record** in any replay output file within ±0.4 s |
| 2755.56 to 3122.23 | 10 more signals, all **0.9 SOL** (the 1.1 SOL position changes the closing and opening sizes); fill 0.8 at 3122.25 | none |
| 3494.78 to 3546.98 | 6 signals: 3494.78 is matched by the replay; 3494.79 (0.9), 3498.64, 3514.60, 3520.10 and 3546.98 are paper-only; fill 1.0 at 3498.67 | only 3494.78 |

**Why the rest follows:**
- Positions match exactly up to +2748 in R1: Bybit +1.4 / Binance −1.4 after the 1255.26 fill, in both runs.
- After paper's 0.3 close the position is 1.1, not 1.4. Every later closing quote has a different size and timing, so the later signals and fills cannot be keyed one to one.
- Of the 16 "paper-only" rows, 15 sit after +2748.25 and depend on it. The 16th is the +2748.25 quote itself.

**The +2748.25 quote passed in paper by a hair.** Its conditional edge, −1.904 bps, sits between the two closing quotes the replay DID make: −1.90 at 2637 and −1.91 at 2681. So the edge was not far from where the replay also quotes. The quote lived for 27 ms (2748.250 to 2748.277) before its own edge fell below the threshold.

**Most likely cause: NOT PROVEN.** Most likely, the same processing-time mechanism as section 1, acting on a decision rather than a cancel. Two time-dependent inputs could tip a near-threshold close quote:
- the S1 adverse-table features (`expected_hedge_move_bps` −0.18 here comes from hedge-mid volatility and flow windows);
- the moment the quote is evaluated relative to the two source book events (`ROUTE_ELIGIBILITY` source ids 649354ba… and c1a6dbff…).

Paper reads both against host time; the replay against receive time + 1.95 ms.

**Why it can't be proven from the saved files:**
- The replay keeps strategy rejects only as counters (no per-evaluation trace).
- The replay outputs hold no row near +2748 s.

**The next step that would prove it:** rerun R1 on the VM with the reject trace on, so the replay's own conditional edge at the event that follows the two source ids is recorded. That is one replay, about 3 minutes. Per the sprint it runs after 19:32 UTC and needs the owner's yes.

## 3. The VM rerun with the reject trace (R2, owner: "yes, run the A2 trace rerun on VM", 3 Dec)

**The run:**
- Where: Tokyo VM, code `~/cmft2` (outer 2f62ca0 / core 20746bf, as on 26 Nov), output in the new folder `~/cmft_a2trace_20261203`.
- Settings: R1's settings (processing 1.95 ms) plus `trace_rejects=true`. Ran 17:59:56 to 18:04:52 UTC, after the recorders had stopped.
- Wrapper: `vm_a2_trace_rerun.sh`.
- Copied back to `r2/`: the parity report, the replay's signals, orders and fills, and a 2-second slice of the 10 MB reject trace (`reject_trace_2747_2749.jsonl`).

**Results:**
- **R2 equals R1** (the trace is observation only): orders 27, fills 10, signals 22. The first differences are at the same rows (26, 7, 21).
- **The two source book events paper decided on** (`ROUTE_ELIGIBILITY` source ids), read from the recording:

| Event | Venue | Exchange time | Received | What it changed |
|---|---|---|---|---|
| 649354ba… | Binance delta | +2748.0692 | +2748.0715 | deep levels only (touch ask 73.23) |
| c1a6dbff… | Bybit delta | +2748.1742 | **+2748.2011** | **the 73.200 ask removed; 0.6 left at 73.210** (bids 73.200 / 73.190) |

- **Paper decided 48.9 ms after the Bybit event arrived** (+2748.2011 to +2748.2500). That is far above the 1.95 ms median processing gap of section 1; the host was behind.
  - Paper's quote: a SELL at 73.209, joining 73.21, right behind the 0.6 SOL left there.
  - A buyer took 0.3 SOL of it 11 ms later.
- **The replay never evaluated that book state.** Its reject trace has evaluations at +2748.1458 and +2748.2612 s and none between.
  - That 115 ms gap is unusual: around this hour the replay evaluates about every 20 ms (p50), with a maximum gap of 173 ms.
  - At +2748.2612 the replay rejected with `no_edge`: by then paper's own fill and later events had moved the book.
  - Every evaluation in the 2-second window is `no_edge`.

**First cause found (stopping here, per the time box):**
- **The difference is when the strategy evaluates the book, not what the books hold.**
  - Paper evaluated the book after the Bybit update, late, once its backlog cleared, and found a closing quote that cleared the threshold by a hair (−1.904 bps).
  - The replay had no evaluation between that update and the next market change.
- **Why the replay skipped evaluating after the Bybit event at +2748.2011 is NOT PROVEN.** The trace records rejects only: an evaluation that returns without a reject (a held or throttled path) leaves no row. The next step would be a per-evaluation trace (every call, with its outcome).


- **First difference (+54 s): PROVEN,** cause host processing time (26 Nov rerun).
- **The 16 paper-only signals:** **PROVEN** that they collapse to one divergence at +2748.25 s, from the positions and orders.
- **That divergence:** **PROVEN** to be evaluation timing (R2). Paper evaluated 49 ms after a Bybit book update (host backlog) and quoted a near-threshold close; the replay made no evaluation of that book state.
- **Why the replay skipped that evaluation:** **NOT PROVEN** (rejects-only trace).
- **Stopped here per the time box.**
- **Not committed:** the sprint rule needs the owner's yes.
