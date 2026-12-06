# Perp queue model: mainnet probe gates (written 6 Dec 2026, BEFORE any perp mainnet order)

Owner, 6 Dec: "switch it on, let's validate the perp queue model" → **"Gates + launch steps"**; OKX: **"Phase 2 after Bybit/Binance"**.

Nothing in this folder sends an order. I (Claude) do not place real orders; the owner launches the probe with the typed confirmation (`ollog/mainnet.py`). This file fixes the pass and fail rules **before** a perp order exists, as `out/sim_validation_spot/TOLERANCES.md` did for spot. Once committed, a threshold here is never moved: a missed one is reported as missed. Changes are appended as dated ADDENDA with the reason and the previous file's sha256, as on spot.

Plan this implements: `out/integration/cost/PERP_QUEUE_VALIDATION_PLAN.md` (approved 15 Nov with the limits of its REVISION block). Gates there: "the same ones as spot steps 2b, 2c and 3 ... written down BEFORE any perp order is placed; the data is split by day (earlier days fit, later days check), and the check days are read once."

## Reuse note

- EXISTS: `order_lifecycle_logger/ollog/fillprobe.py` (`--plan perp_v2`, `--paper`, mainnet guarded by `mainnet.violations_v2`, `LIMITS_V2`, `CONFIRM_PHRASE`), `ollog/replay.py` (injects each real order at its exchange-created time, cancels it at its real end, scores hit / premature / late / unfilled / false_fill with Wilson intervals, configs `off`, `vanish_clears_queue`, `confirm_delta_20ms`, ...), `ollog/calibrate.py` (real orders → `fill_events.jsonl` for the fill model), the spot gates `out/sim_validation_spot/TOLERANCES.md`, the spot results `out/sim_validation_spot/notes.md` and `HANDOFF_integration.md`.
- CHANGE: none in this step (documentation only).
- NEW: this file and `LAUNCH_STEPS.md`. Two scoring gaps in `ollog/replay.py` are listed below (G-1, G-2); they are new functions in that existing module, to be built and tested on the testnet and paper runs BEFORE the CHECK days are read. Not built today.

## Scope

| Phase | Venue (ollog market) | Coins | Cells (coin x placement) |
|---|---|---|---|
| 1 | Bybit linear (`bybit_linear`) | SOLUSDT, ADAUSDT, MNTUSDT | 6 |
| 1 | Binance USD-M (`binance_futures`) | SOLUSDT, ADAUSDT (no MNTUSDT perpetual on Binance, plan finding 15 Nov) | 4 |
| 2 | OKX swap (not in ollog today, see `OKX_PHASE2.md`) | SOL-USDT-SWAP, ADA-USDT-SWAP, MNT-USDT-SWAP if listed (checked at phase 2 start, a missing one is left out and recorded) | up to 6 |

Placement arms per cell: at the touch, one tick back (50/50, the perp_v2 plan). Within each arm: random time vs after a sharp move (25%), and amended (20%) vs not.

The cells that decide the hedge-venue split (Cont and Kukanov, record-only in v1_21): **Binance SOLUSDT** (the hedge venue today) and, after phase 2, OKX SOL. The cells that decide the maker leg: **Bybit SOLUSDT**. ADA and MNT are for thinner books and a larger tick in bps; they do not decide a switch alone.

## Day split (fixed now)

- A day is a UTC day with the probe running for at least 20 h. Shorter days are kept as FIT days only.
- The first 60% of the qualifying days (rounded down, at least 3) are FIT days; the rest are CHECK days (at least 3). With the plan's 10 days: FIT 1–6, CHECK 7–10.
- FIT days fit the fill model (Q4) and are used to build and test G-1 and G-2. They do NOT choose the replay configuration: the headline configuration is fixed below, now. CHECK days are scored once, with the fitted model and the scoring code frozen and their sha256 written in the results before the CHECK rows are read.
- Phase 2 (OKX) has its own FIT and CHECK days by the same rule.

## P0: before the first mainnet order (all must hold; a miss = do not start)

- P0a Rehearsal: the exact command line (with `--paper` in place of the mainnet flags) ran for at least 1 h on the host that will run the probe, within the 48 h before the start, with 0 errors and every order in a terminal state.
- P0b Keys: a sub-account with only these markets, trade permission, no withdrawal; keys only in environment variables of the run shell (`BYBIT_MAINNET_KEY` / `_SECRET`, `BINANCE_FUT_MAINNET_KEY` / `_SECRET`); never in a file, never printed.
- P0c Limits: `mainnet.violations_v2` returns no violation for the command (symbols, at most 5,000 orders, at most 25 USDT per order, 200 USDT inventory, 2 open per coin and venue, loss cap 20 USDT per UTC day and 200 USDT in total).
- P0d Clock: the host clock offset is measured at the start and recorded in the run (chrony on a VM; the Mac has no chrony, and a Mac run is labelled HOST CLOCK UNKNOWN).
- P0e Capture: the probe's own public capture (Bybit orderbook.50 + publicTrade, Binance depth@100ms + aggTrade) is running and its first REST check is exact.

## D: per-day data checks (a day that fails one is EXCLUDED from Q1–Q3 and reported with the reason)

- D1 REST reconciliation: at least 99% of the 30-second REST depth checks exact (the touch-match threshold of spot T3 / T4).
- D2 Feed: no kill-switch stop for an invalid book (over 5 s) during the day; a stop excludes the day from its time on.
- D3 Order states: every order of the day reached a terminal state (filled, cancelled, expired, rejected); an order in an unknown state excludes the day.
- D4 Rejections are counted per cell (they are Q3's input), never dropped silently.

## Q: the gates (CHECK days only, per cell; spot steps 2a, 2b, 2c, 3 applied to perps)

The replay places each real order at its exchange-created time and cancels it at its real end (`ollog/replay.py`). **Headline configuration, fixed now: `trade_confirm_20ms`** (`fill_evidence: trade_confirm`, `evidence_window_ms: 20`, no vanish clearing: the fill-evidence settings of the CANDIDATE profile `perp_perp_maker_taker_v1_20`, `maker:` block). The replay applies only those keys; v1_20's other maker settings (`cancel_model: proportional`, `maker.opposite_cross_confirm_ms: 500`) are whatever the fill engine's defaults are in the frozen `--src`, and the results must say which. Every other configuration in `replay.CONFIGS` is reported beside the headline, and a verdict that differs between configurations is reported as CONFIGURATION-DEPENDENT.

- **Q1 False fill** (spot 2a), over real-unfilled orders (cancelled or expired, never filled): simulated fill before the real end. Wilson 95% interval. PASS = point estimate <= 5% AND upper bound <= 10%. FAIL = lower bound > 10%. Otherwise INCONCLUSIVE.
- **Q2 First-fill timing** (spot 2b, its rule unchanged), over real-filled orders: hit = simulated first fill within ±1 s of the real one; premature (earlier by more than 1 s), late, unfilled. PASS = hit within 5 percentage points of 80.5% (75.5% to 85.5%: the earlier proportional result spot 2b was checked against; spot measured 83.9% [81.5, 85.9], `out/sim_validation_spot/notes.md`) AND premature <= 10%. A hit above 85.5% is OUTSIDE THE BAND, not a pass, as on spot (its post-hoc 88.2% was "outside the two-sided band"). FAIL = outside the band or premature > 10%. With fewer orders than the minimum sample below: INCONCLUSIVE.
  - A one-sided rule (hit >= 75.5%: a better-than-spot simulator passes) was considered and NOT taken, to keep the plan's "the same ones as spot"; changing it is the owner's choice, before any CHECK row is read.
  - As on spot, the public tape contains our own fills, so a really-filled order always has its print in the data: Q2 is an UPPER BOUND on the hit rate and is reported as such.
- **Q3 PostOnly** (spot 2c): real rejected vs accepted against a simulated reject at arrival. PASS = sensitivity (real rejects the simulation also rejects) >= 70% AND false-reject rate on real accepted orders <= 2%. Needs G-1.
- **Q4 Fill model** (spot 3): the fill model fitted on FIT days (`ollog calibrate` → `fill_events.jsonl`, IPCW as fill_model_v1) counts as an improvement only if, on the CHECK days, its Brier score is at least 5% lower than the base-rate Brier AND no worse than the base rate on at least 70% of CHECK days AND its calibration slope is within 0.8 to 1.2. Output tag MEASURED_PERP_2026. Not approved as a quote filter by passing.
- Minimum sample: a cell with fewer than 100 real-filled orders (Q2), 100 real-unfilled orders (Q1) or 10 real rejects (Q3) on its CHECK days is INCONCLUSIVE for that gate, whatever the point estimate.

Reported beside the gates, not gated: Q1 and Q2 split by after-a-sharp-move vs random placement (a difference whose 95% intervals do not overlap is reported as a REGIME EFFECT); markouts real vs simulated at +1, +5 and +30 s after the fill (side-signed mid move, bps); the queue ahead at send against the volume the fill needed; the touch vs one-tick-back arms.

## Amended orders

`ollog/replay.py` injects an order at its first price only, so an amended order is scored as if it was never amended (the spot run found 58 probable amendments that distorted 2b and 2c: `HANDOFF_integration.md`). Until G-2 is built, amended orders are LEFT OUT of Q1–Q3 and their count is reported per cell; the amend's queue loss is NOT MEASURED.

## Scoring gaps to build before the CHECK days are read (new functions in `ollog/replay.py`, no new file)

- G-1: a reject-at-arrival check (PostOnly crossing the replayed book at the order's arrival) and the Q3 counts. Today `replay.load_orders` skips rejected orders.
- G-2: amends replayed as a cancel and a new order at the amend's exchange time (the queue position is lost on a price amend), so Q1–Q3 can include amended orders and the amend arm can be scored.

Both are tested on the testnet runs of 15 Nov and on the paper rehearsal before any CHECK row is read.

## What each verdict decides (owner's decision each time; nothing switches by itself)

- Q1 and Q2 PASS on Binance SOLUSDT (and, after phase 2, OKX SOL): the split evidence in v1_21 may be proposed for a decision role (still TEST, still the owner's yes).
- Q1 and Q2 PASS on Bybit SOLUSDT: the maker gains measured on the simulator (S0, T5, E) may be cited with the perp queue model labelled VALIDATED ON <days>, instead of "perp unvalidated".
- FAIL anywhere: the cell's gains stay labelled "perp queue model unvalidated", and the failing gate is reported with its numbers.

## Stop rules during the run (the probe's own, unchanged)

Loss cap 20 USDT per UTC day (cancel all, flatten, pause until the next day) and 200 USDT in total (kill switch); kill switch on an invalid book over 5 s, an order in an unknown state, the private stream down with orders resting, or the stop file. Fees in the loss account are ASSUMED (2 bps maker, 5.5 bps taker); the exchange's own fee is in the raw events.

## Not established (stated in advance)

- The replay places orders with zero entry latency at the exchange-created time: it checks the queue and fill rules, not our latency.
- Minimum-size orders (up to 25 USDT) sit at the back of the queue like any order but are far smaller than the arb's clip; size effects are not tested.
- The sharp-move threshold (3 bps in 1 s) is ASSUMED.
- One host, one region, one period. A pass is a pass for these days.
- Phase 2 (OKX) uses the same gates; its tooling does not exist yet (`OKX_PHASE2.md`).

## Added in this order

- Files: this file, `LAUNCH_STEPS.md` and `OKX_PHASE2.md` (the owner asked for gates and launch steps; OKX phase 2 after Bybit/Binance).
- Source files, classes and functions: none. G-1 and G-2 are named here as future functions in `ollog/replay.py`, not built.
