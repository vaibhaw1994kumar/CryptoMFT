# Step 4: Phase 1 check on three venues (build instructions of 7 Dec)

**Status: run done, written 7 Dec 2026.** EXPLORATORY: simulated fills, mechanics only. v1_21 at size 1, 3 Dec three-venue recording; the OKX fee and latency are ASSUMED.

## Run

- **Host:** Tokyo. The instructions say Singapore, but Singapore was not reachable from the Mac when this was launched. The instructions let one VM take the other's job.
  - Folder `~/cmft_step2_20261207T052812`, from the pushed heads outer 5b498a5 / core 560f77d.
  - Wrapper: `run_step4.sh`.
- **Profile:** `perp_perp_maker_taker_v1_21` (TEST) with `execution.hedge.full_book_cost=record`.
  - The three venues are set by overrides: `venues=[bybit,binance,okx]`, OKX fee `okx_perp_regular`, `oms.book_gate_rule=valid_pair`, routing shadow with the map BYBIT→BINANCE.
  - Funding comes from the 3 Dec files.
- **Recording:** `rec3v` of 3 Dec 2026, the only three-venue day on Tokyo. Its data span is 80,690 s (22.4 h).
- **Two runs:** r1 ended 14:13 UTC and r2 ended 14:10 UTC, both rc 0. Each took about 8.7 hours of wall time beside 5 to 7 other replays.
- **Before the pin:** this ran on v1_21 before the 7 Dec fee change (Bybit VIP 5, not Supreme).
  - The fee change moves the edge gate, so it can change which signals trade. It does not change how the calculator walks a book.
  - Step 13b names only Steps 2 and 10 for the rerun on the pinned version, so Step 4 is not rerun.
- **Collection:** `collect.py` was run on the VM; the aggregates are in `summary_tokyo.json`. The per-row split below was computed on the VM, and only aggregates were copied out.

## Results

| Item | r1 | r2 |
|---|---|---|
| Decision hash (sha256 over the 7 decision files) | 702d88c1…4a9a | 702d88c1…4a9a (EQUAL) |
| Orders / fills | 207 / 36 | 207 / 36 |
| Hedge chains opened / opened twice | 18 / 0 | 18 / 0 |
| Chains not closed at the end / over the 2 s deadline | 0 / 0 | 0 / 0 |
| Hedge rejects then retried (cap found nothing) | 3 | 3 |
| Residual at the end | 0, FLAT_NET, 0 limit breaches | same |
| Economics gate | PASS, 0 failures | PASS, 0 failures |
| Equity at book mids | −0.039 USDT | −0.039 USDT |

**Full-book cost record** (identical in r1 and r2):
- 18 rows, one per cost-chain row. They cover 14 distinct hedge orders: a split maker fill gives one row per fill.
- Every row listed two venues, BINANCE and OKX. No row was refused, and no row had an unfilled remainder.
- **Consumed depth above displayed depth: 0** (required 0).
- **Refusals by reason: none.** Every row carries an empty refusal.
- Book gap class at the row: every row has at least one venue in a gap, from under 1 s up to over 60 s on OKX. Counts are in `summary_tokyo.json`.
- The calculator's choice was BINANCE alone for every row, at 1.7 bps. That is the VIP 9 taker fee with no walk, at 1 SOL.

**Calculator against realised cost** (the calculator minus realised, bps, all rows at size up to 1 SOL, Binance):

| n | mean | median | p95 | min | max |
|---|---|---|---|---|---|
| 18 | 2.36 | 1.52 | 13.59 | 0.00 | 13.59 |

Where the difference comes from (computed per row on the VM). Calculator minus realised equals `routing_drift_bps + execution_walk_bps`; the largest remainder is 0.0023 bps in both runs.
- **Routing drift** is the touch move between the decision book (H2, the strategy's view book) and arrival (H3, the truth book). It is non-zero on 3 rows: mean 1.19 bps over all 18, largest 10.57 bps.
- **Execution walk** is the hedge filling past the touch on the arrival book, where the H2 view book needed no walk at 1 SOL. It is non-zero on 9 rows: 8 against us, up to 4.78 bps, and 1 in our favour, −6.12 bps. The values are whole ticks: 0.01 at about 66 USDT is about 1.5 bps.
- **Fee and lot rounding:** 0 in the difference. Rows where the fee differs carry it in `fee_diff_bps` (up to 5.0 bps on the 0.6 SOL rows), not in this difference.

## Gate (Phase 1 exit)

- **Zero double-use cases: MET.** No row used more depth than was displayed. No hedge chain opened twice.
- **"Differences explained by fee and lot rounding only": NOT MET as worded.** Fee and lot rounding explain none of the difference. Two things explain all of it, to within 0.0023 bps:
  - the book moving between the decision (H2, view book) and arrival (H3, truth book): routing drift and the walk at the arrival book;
  - so against the book it read, the calculator reconciles exactly.
  - That difference is the arrival cost, which Steps 5 and 6 predict as a separate term. It is not a calculator error.
  - The wording of the gate assumed the decision book equals the execution book. With `hedge_arrival_book: truth` it does not.
- **Decision hashes: EQUAL** (r1 = r2).
- **Sample is small:** 18 rows on one day at 1 SOL. No size band above 1 SOL was exercised, because the strategy's own entries are 1 SOL.

## Not run

- The Singapore host (4 Dec three-venue day).
- Sizes above 1 SOL on three venues.
- The pinned v1_21 (the fee change).

## Added in this order

None. Results only: this file and `summary_tokyo.json`.
