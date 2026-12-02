# W12 batch 2, items A-G (3 Dec): A, B, E and F built, all OFF (v1_18 unchanged); C checked; D and G are plans for the owner

- **Source:** the W12 review session's second batch on the owner's "Yes, send them" (mechanisms OFF by default; no preset or pinned profile changed; no VM, keys or new source file).
- **The user (3 Dec):** trim unnecessary steps. So: tests first, then only the touched test files; one gate run; no measurements.
- Each finding was re-checked in the code first.

| Item | Result |
|---|---|
| **C** processing time | **Works already; nothing built.** A profile's `timing.processing_ms` reaches the session replay's latency model without the command's flags (test W12B_C). **Note:** a `--processing-*-ms` flag REPLACES the profile's whole `processing_ms` (`batch_backtest.py`), rather than overriding one stage. |
| **B** ack and IOC report delay | `timing.accepted_ack_delay` (`zero` / `ack_report`) and `timing.ioc_fill_report_delay` (`zero` / `fill_report`) in core `simulation/timing.py`. Default zero: the router's `submit_ack` and IOC `fill` stages draw 0, as today (ASSUMED_ZERO, owner question Q-T1). Set, they draw from the venue's timeline, and the latency report adds `report_delays` with the draw counts. Shown in `describe()` and the report only when set. The old engine refuses a non-zero setting. |
| **A** measured Tokyo preset | NEW preset `tokyo_host_measured` in core `simulation/latency_model.py` (detail below). `singapore` and `tokyo` are unchanged (tested), and no profile uses it (tested). |
| **E** A2 parity tooling | `batch_backtest.parity_align`: rows paired by decision content (the compared fields) within a time window, each row used once. Reports paper-only and replay-only rows and the first real difference. `parity_report` adds it per file as `aligned`; the positional list is kept. Run on the A2 copy on the Mac (`vm_case_edge_m2`; the r0 and proc195 folders hold only the old report): detail below. |
| **F** S1 / S0 fit inputs | `market_hedge_move.day_labels(..., recording=DIR)` builds the S1 label rows from a recorded session (`recorded_venue_events`: snapshot, one raw delta per level, prints). Market-data labels only. The output names its source and its exchange-time span, so the TRAIN-before-run rule can be checked. **Nothing was fitted**: the post-12 Nov recordings are on the VM, and a run there needs the owner's yes. S0 reads the same table (its 1 s horizon), so it takes the same input. Note: a recording is read once per venue. |
| **D** walk-forward on the session path | **Plan only:** `D_WALK_FORWARD_PLAN.md` (four decisions for the owner). |
| **G** mainnet maker probes | **Plan only:** `G_MAINNET_MAKER_PROBES_PLAN.md` (go or no-go, cost cap, venues, host). |

## A: the measured Tokyo preset
- **Feed:** a lognormal fitted to A1 (22 Nov, exchange to receive), labelled MEASURED_TOKYO_HOST_22NOV.
  - Binance: p50 2.2 / p99 18.0 ms, so mean 3.31, std 3.72.
  - Bybit: p50 4.2 / p99 16.6 ms, so mean 5.00, std 3.23.
  - A sampled check reproduces the median and p99 within 25%.
- **Entry and cancel:** ASSUMED 5 ms one way (both engines in Tokyo), labelled ASSUMED and not measured on mainnet. The testnet REST round trips are not used.
- **Per-timeline labels:** `TimingConfig.from_latency_preset(..., sources=...)`; every other preset keeps "ASSUMED:latency_preset".
- **Not changed:** `crypto_stat_arb/cli.py`'s `--latency-preset` choices list. The c-calibration session is editing `cli.py`.

## E: the keyed alignment on the A2 case (`E/parity_aligned_vm_case_edge_m2.json`)
| File | Paper | Replay | Positional diffs | Keyed matched | Paper-only | Replay-only | First real difference |
|---|---|---|---|---|---|---|---|
| signals | 38 | 25 | 24 | 22 | **16** | 3 | replay-only at +210 s |
| orders | 46 | 30 | 39 | 25 | 21 | 5 | replay-only at +54 s |
| fills | 16 | 10 | 11 | 7 | 9 | 3 | paper-only at +54 s |

- The 16 paper-only signals (the ones to trace) all fall from about +46 min onwards.
- The first order and fill differences are at the same moment, +54 s (2 ms apart). That is the first place to trace.
- Tracing them on the VM needs the owner's typed yes.

## Tests and gates (frozen copy `treeW3`, `gates/`)
- **Tests, written first** (`tests/test_session_replay.py` W12B_A 2, W12B_B 1, W12B_C 1, W12B_E 1, W12B_F 1): all failed before the build, except C, which is a check (`A/`, `B/`, `E/`, `F/tests_before_build.log`).
- **Touched test files** (10: timing, presets, parity, hedge-move labels, the replay): **329 passed, 0 failed** (`touched_tests.log`).
- **v1_18 3-hour identity and G0:** `gates/runs/compare.log` and `gates/g0_hashes.txt`.
- G1 and G3: deferred (owner).

## Files
- **Core:** `simulation/timing.py`, `simulation/latency_model.py`.
- **Outer:** `new_backtest/profiles.py`, `backtester.py`, `batch_backtest.py`, `market_hedge_move.py`, `tests/test_session_replay.py`.
- **Backup:** `crypto_MFT_arb_platform/_backups/w12b2_20261203_001508/`.
