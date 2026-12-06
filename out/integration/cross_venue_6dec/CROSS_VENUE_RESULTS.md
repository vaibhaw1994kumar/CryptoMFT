# Cross-venue dynamics: results, 6 Dec 2026

Rules: `CROSS_VENUE_RULES.md` (sha256 before its ADDENDUM 1: 9200ebf7b820ecb7bf825f94eb3272ff75305e8eaac3ae041f5d8016000a8c31; with it: e16fc1719c164e1e728986c1157a716cccfef65705a23ac59ec8ac8fea08bbea). Every number here is **EXPLORATORY DEBUGGING** (both days are in `impact_fit.DATE_REGISTER`), a PROXY on public prints and books, SOLUSDT perps, Bybit linear vs Binance USD-M. No profile, decision or runtime code changed.

## Reuse note

- EXISTS: `new_backtest/impact_fit.py` `cross_venue` (the 14 Nov Makarov–Schoar study: common and venue-specific flow and returns, the deviation's AR(1), `deviation_next_change_on_level_and_flow`), its helpers `_cv_bins` and `ols_block`; `new_backtest/impact_prep.py` `prep_capture` (the 100 ms grid of a recording); core `crypto_stat_arb/cross_venue.py` (the dislocation monitor, notify-only). Searched: `grep -rl Makarov`, `grep -n cross_venue impact_fit.py`, the plan's section 9 and work item D.
- CHANGE: none of the existing functions. `cross_venue` keeps its output byte for byte (it is not called differently).
- NEW: one study function, `impact_fit.cross_venue_close` (and its two constants `CVC_DELTAS`, `CVC_MIN_R2_GAIN`), in the existing module. Why not `cross_venue`: its regressions pair a bin's deviation change with the SAME bin's flow (contemporaneous) and draw each regression's bootstrap on its own; the new questions need predictive timing and one shared draw for two regressions (H2's closing share). Its bootstrap is `ols_block`'s arithmetic done by per-block sums (exactly the OLS of the resampled rows), so it is fast enough for 0.1 s bins.

## Build day: 29 Oct 2026 capture (local grid `out/integration/cost/impact/data_capture_2026-10-29.npz`, the pinned 14 Nov input)

Receive time (`cross_venue_close_29oct.json`), predictive timing:

| h | H1 trade flow: R2 gain, survives | H3 book flow: R2 gain, survives | H2 Bybit closing share [95%] | H2 verdict | H4 Binance next on Bybit now | H4 Bybit next on Binance now |
|---|---|---|---|---|---|---|
| 0.1 s | 0.0003, no | 0.0006, no | 0.08 [-0.08, 0.24] | BINANCE CLOSES | 0.22 [0.15, 0.32] | 0.03 [0.02, 0.04] |
| 1 s | 0.0011, no | 0.0024, no | 0.10 [-0.20, 0.31] | BINANCE CLOSES | 0.18 [0.10, 0.37] | 0.02 [-0.02, 0.07] |
| 5 s | 0.00003, no | 0.0015, no | 0.06 [-0.25, 0.47] | BINANCE CLOSES | 0.12 [0.02, 0.38] | 0.06 [0.00, 0.19] |

Post hoc (it led to ADDENDUM 1): prints reach the recording host later from Binance than from Bybit (receive minus exchange time: median 72 vs 24 ms, p90 1,145 vs 820 ms, p99 23.7 vs 5.2 s; the 29 Oct recording is REJECTED for recorder backlog). A receive-time lead of Bybit can be that delay.

Exchange time (ADDENDUM 1; last trade price at the venue's time; `cross_venue_close_29oct_exchange_time.json`):

| h | H1 trade flow: R2 gain, survives | H2 Bybit closing share [95%] | H2 verdict | H4 Binance next on Bybit now | H4 Bybit next on Binance now |
|---|---|---|---|---|---|
| 0.1 s | 0.0044, no | 0.48 [0.44, 0.52] | BOTH | 0.10 [0.09, 0.12] | 0.21 [0.16, 0.26] |
| 1 s | 0.0004, no | 0.54 [0.47, 0.61] | BOTH | 0.22 [0.20, 0.24] | 0.22 [0.19, 0.24] |
| 5 s | 0.0003, no | 0.67 [0.39, 0.92] | BOTH | 0.21 [0.16, 0.27] | 0.30 [0.23, 0.36] |

On the venues' own clock, neither venue leads on 29 Oct: each does about half of a gap's closing at 1 s, and about a fifth of one venue's 1-second move shows up on the other venue in the next second, in both directions. The receive-time "Binance closes" is the recording host's feed delay.

## Test day: 30 Oct 2026 (Tokyo VM, read once)

Grid: built on the Tokyo VM from the 30 Oct recording (session folder `~/data/live_sessions/solusdt/2026-10-30/<session>`, read only) by the code already synced there, `python -m new_backtest.impact_prep capture <session dir> <out> --validity` (no code change; 7.3 M events, about 90 min). Copied back as `data_capture_2026-10-30.npz` (90,107,918 bytes, sha256 2a07dc2b27896a8368c3fe3aa08a6af908d1645487d5dead9f6ed118f2fb9e32, equal on the VM and here; NOT committed, too large; `prep_30oct_tokyo.log` is). The capture command has no day option; it used its 2026 tick default (0.01), which is 30 Oct's tick. Span 24.0 h (29 Oct: 14.1 h). The 30 Oct grid has the validity code (29 Oct's pinned grid does not): book states not valid, Bybit 1,279 and Binance 1,725 of about 864,000; at 1 s, 86,128 of the 86,391 bins used have both books valid at every edge used (the counts are in the json; the regressions use every bin, as on 29 Oct). Prints reach the host later from Binance than from Bybit on this day too (receive minus exchange time, p50 59 vs 12 ms, p90 216 vs 198 ms, p99 18.3 vs 5.8 s).

Run once on each clock, after ADDENDUM 1 was written (`cross_venue_close_30oct.json`, `cross_venue_close_30oct_exchange_time.json`). The rules file read after the runs still has sha256 e16fc1719c164e1e728986c1157a716cccfef65705a23ac59ec8ac8fea08bbea (last changed 6 Dec 15:25, before the grid was copied back at 16:57): nothing in the rules was edited after 30 Oct was read.

Receive time:

| h | H1 trade flow: R2 gain, survives | H3 book flow: R2 gain, survives | H2 Bybit closing share [95%] | H2 verdict | H4 Binance next on Bybit now | H4 Bybit next on Binance now |
|---|---|---|---|---|---|---|
| 0.1 s | 0.0009, no | 0.0006, no | 0.17 [0.11, 0.20] | BINANCE CLOSES | 0.29 [0.23, 0.36] | 0.03 [0.03, 0.04] |
| 1 s | 0.0022, no | **0.0057, yes** (coef 5.4e-05 per SOL, [3.3e-05, 8.4e-05]) | 0.21 [0.16, 0.32] | BINANCE CLOSES | 0.26 [0.21, 0.39] | 0.05 [0.01, 0.08] |
| 5 s | 0.0021, no | 0.0028, no | 0.34 [0.08, 0.54] | BOTH | 0.28 [0.20, 0.44] | -0.07 [-0.13, 0.06] |

Exchange time:

| h | H1 trade flow: R2 gain, survives | H2 Bybit closing share [95%] | H2 verdict | H4 Binance next on Bybit now | H4 Bybit next on Binance now |
|---|---|---|---|---|---|
| 0.1 s | 0.0022, no | 0.44 [0.41, 0.48] | BINANCE CLOSES | 0.11 [0.09, 0.12] | 0.17 [0.13, 0.22] |
| 1 s | 0.0005, no | 0.56 [0.52, 0.61] | BYBIT CLOSES | 0.24 [0.20, 0.26] | 0.20 [0.17, 0.24] |
| 5 s | 0.0002, no | 0.73 [0.51, 0.92] | BYBIT CLOSES | 0.24 [0.15, 0.32] | 0.32 [0.26, 0.40] |

## Verdicts (the rules of `CROSS_VENUE_RULES.md`, with ADDENDUM 1; h = 1 s is the headline)

| | 29 Oct | 30 Oct | Verdict |
|---|---|---|---|
| H1 trade flow (the Makarov–Schoar design) | fails at every h, both clocks | fails at every h, both clocks (R2 gain at most 0.0022) | **FALSIFIED on both days.** Venue-specific trade flow does not predict the gap's next change beyond the gap itself. On 30 Oct the flow coefficient even changes sign with the clock at 0.1 s and 1 s (positive at receive time, negative at exchange time): what little there is depends on the clock. |
| H3 book flow | fails (1 s gain 0.0024) | **survives at 1 s only** (gain 0.0057, just above 0.005); fails at 0.1 s and 5 s | **NOT STABLE** (passes on one day of two, at one horizon, by 0.0007 over the bar; receive clock only, as the rules say). The rules name the case "survives on 29 Oct, fails on 30 Oct"; this is the mirror case, read the same way (a rule must hold on both days). Not used. |
| H2 which venue closes, receive clock | BINANCE CLOSES | BINANCE CLOSES | |
| H2 which venue closes, exchange clock | BOTH (0.54 [0.47, 0.61]) | BYBIT CLOSES (0.56 [0.52, 0.61]) | **NOT USABLE.** The clocks disagree on both days, so the receive-time "Binance closes" is the host's feed delay (ADDENDUM 1); on the venues' clock the exchange-time verdict also differs between the days. |
| H4 lagged transfer, receive clock | Binance follows Bybit at every h; Bybit follows Binance at 0.1 s and 5 s | Binance follows Bybit at every h; Bybit follows Binance at 0.1 s and 1 s | Binance on Bybit: transfer at 0.1, 1 and 5 s; Bybit on Binance: only at 0.1 s on both days. |
| H4 lagged transfer, exchange clock | both directions, every h | both directions, every h | **Rule PASS, CONFOUNDED.** The lagged coefficient excludes 0 with the same sign in both directions at every h on both days (1 s: about 0.22 each way on 29 Oct, 0.24 and 0.20 on 30 Oct), but stale Bybit prints inflate it (caveat below). |

What this means:
- **Nothing is USABLE, so nothing is built.** No runtime measure goes into core `cross_venue.py`; no profile, decision or runtime code changed. The dislocation monitor stays notify-only and Tier 3 stays refused in profiles (owner, "Keep both refusals").
- **The design's predictor is dead at our horizons.** Neither trade flow (H1) nor book flow (H3) adds a stable 0.5% of R2 over the gap's own level. The gap's mean reversion (AR(1) 0.93 at 1 s, half-life about 10 s on 29 Oct) is the only stable predictor found.
- **"Which venue closes" cannot be answered from this data.** On our host's clock Binance appears to do about 80 to 90% of the closing on both days, but that is the later arrival of Binance prints. On the venues' clock the split is near half and half at 1 s (0.54 and 0.56) and Bybit's share is higher at 5 s (0.67 and 0.73), but that arm uses last-trade prices and Bybit has no print in about a third of 1-second bins: a stale Bybit price catching up looks exactly like Bybit closing the gap (caveat below). The delay-drift use the plan named (deviation at quote time predicts the Bybit mid during the rest) is therefore not supported by this data.
- **H4 against Tier 3's 0.780 / 0.222: this data cannot test them as a transfer.** On the venues' clock the lagged coefficients pass the rule both ways (about 0.2 at 1 s), but non-synchronous trading inflates the less-traded venue's following coefficient, here "Bybit next on Binance now"; with that removed the true pattern could be asymmetric in Part C's direction or not. On our host's clock Binance follows Bybit (0.18 and 0.26 at 1 s) and Bybit hardly follows Binance, but that clock carries the Binance feed delay. The Tier 3 refusal is unchanged, as the rules say.

### Caveat found after reading 30 Oct (post hoc; it changes no USABLE / not-USABLE decision, but it weakens every reading of the exchange-time arm above)

The exchange-time arm uses each venue's LAST TRADE price. Bybit trades much less often: no Bybit print in 37% of 1-second bins on 30 Oct (33% on 29 Oct) against 5% (7%) on Binance; at 5 s, 4% against 0%. A venue whose last trade is stale moves in the next bin to catch up, which by itself makes that venue look like it "closes" the gap and makes lagged cross-returns positive (non-synchronous trading). So the exchange-time "Bybit closes" at 1 s and 5 s on 30 Oct, and part of the exchange-time H4 transfer, can be Bybit's thinner printing rather than price discovery. The rules accepted bid-ask bounce on this arm; they did not name staleness. A clean test needs each venue's book mid stamped with the venue's time, which the grid does not keep (it would be a new grid field in `impact_prep`, not built here).

## Gates (the code committed: a frozen copy = git archive of outer fb8b290 + core 2645af8 + this order's `impact_fit.py` and `test_impact_fit.py`; wrapper `gates/run_gates.sh`)

- Targeted tests, `tests/test_impact_fit.py` in full: **38 passed, 1 skipped** in the frozen copy (`gates/tests.log`; the skip is the existing sweep-script test, whose script is untracked and so not in an archive); in the working tree **39 passed**.
- Nothing in `src` imports `impact_fit` except itself (`gates/importers_of_impact_fit.txt`), so no replay or live path can reach the new function.
- v1_18 3-hour identity against `out/integration/identity_baselines_3dec/v118_off_3h`: **26/26 equal** (`gates/compare.log`, `gates/compare_v118_off_3h.json`).
- G0: **PASS** (`gates/g0_hashes.txt`: pass 31, fail 0).
- Not run: full G1 / G3 (owner rule 1 Dec; nothing on a decision path changed), and the full test suite.

## Added in this order

- Source: one new function `impact_fit.cross_venue_close` and its two constants `CVC_DELTAS`, `CVC_MIN_R2_GAIN`, in the existing module `new_backtest/impact_fit.py` (the new questions need predictive timing and one bootstrap draw shared by two regressions; `cross_venue` is contemporaneous and draws each regression on its own). No new source file, class or profile key.
- Tests: one new test class `CrossVenueClose` in the existing `tests/test_impact_fit.py` (a synthetic pair where Bybit lags Binance by 0.3 s: expects BYBIT CLOSES, share above 0.8, H1 and H3 not surviving).
- Files: this folder: `CROSS_VENUE_RULES.md` (with ADDENDUM 1), this results file, four result json files (29 and 30 Oct, two clocks), the 30 Oct prep log (from the VM), and `gates/run_gates.sh` (a run wrapper, no logic) with its logs. The 30 Oct grid npz stays local (sha256 above); moved 6 Dec to `discarded/v1.18/out_integration_cross_venue_6dec/` (MANIFEST line there).
