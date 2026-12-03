# Identity baselines, re-pinned 28 Nov 2026 (owner: "Intended, re-pin")

**Why:** on 27 Nov at 14:12:25 IST every file of the 29 Oct recording changed. Its contents and modification times are as before, but it now has a new change time:
- recording: `data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42`
- the files' `derivatives.jsonl.gz` were created 12 Nov.
- Since then the replay reads those files, so margin marks come from the recorded derivatives stream instead of the mid.
- The owner confirmed on 28 Nov that the change was intended.

**Results of the change:** every 29 Oct identity run differs from the earlier baselines in 4 files: G3 in 4 of 14, the v1_18 3-hour run in 4 of 26.
- The first G3 difference is `MARK_FROM_MID` ticks, 809,026 before and 4 now.
- The first signal moves by 0.001.
- The earlier baselines are kept as they were, for the record: `out/integration/w1d/identity_1sol_v19` and `out/integration/batch_24nov_four/runs/v118_off_3h` (and `private_stream_23nov/runs/v118_off_3h`).

## The pinned runs (use these from now on)
| Gate | Folder | Recipe | Inputs read |
|---|---|---|---|
| G3 (v1_9 identity, 14 files) | `g3_v19_1sol/` | `python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_9 OUT --size 1 --gross 5 --src SRC` | 5,808 files, 2,624,253,582 bytes, inputs sha256 `7acf73f1a82275c5cf5841e98a5d009032b7f7536faf84d11bc267bf8d679015` |
| v1_18 3-hour switch-off identity (26 files) | `v118_off_3h/` | `python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 OUT 180 --size 1 --hedge-min-notional 5 --regime-boundaries crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json --s0-audit --src SRC` | 636 files (159 of them `derivatives.jsonl.gz`), 307,689,564 bytes, inputs sha256 `1421c5eebbb5c0892d316ff83de4132685876f387231e410bc071fc52ea131a5` |

- **Produced by** the committed code: the D4 gate's frozen source `out/integration/phase3_gaps_26nov/gates_d4_split/snap/src` (core 7d670b1, outer 7dcc1c4).
  - No file under `crypto_MFT_arb_platform/src`, `profiles/`, `config/` or `out/integration/day1/` changed from 7dcc1c4 to outer HEAD 6d113ac.
  - The runs were made on 27 Nov, after 14:12 IST.
- **Copied from:** `out/integration/phase3_gaps_27nov/gates_k3_okx/ab/d4snap_g3` and `ab/d4snap_v118_off_3h`, unchanged (`cp -Rp`). The file hashes are in `SHA256SUMS` (42 files).
- **Compare** as before: `new_backtest.session_replay.compare_sessions(PINNED, NEW)`. `session_run_record.json` is skipped. The manifest excludes `run` and `release_identity`, so the run labels are not compared.
- **Checked against them:** the K3 build (uncommitted) is equal, G3 14/14 and v1_18 26/26 (`phase3_gaps_27nov/gates_k3_okx/runs/compare_*_new_baseline_vs_k3.json`).

## Known label problem (not fixed here)
`out/integration/day1/run_day.py` still labels every run "funding not included (no derivatives files locally); mark = mid". Since 27 Nov that is wrong for the mark: the run's own manifest label says marks come from the derivatives stream when present.
- The labels sit under `run` and are not compared, so fixing them would not move these baselines.
- Whether funding is now included was not checked: the funding report has a predicted mark price, and settlement was not looked at.
- The fix is the owner's call.

## Re-pin, 2 Dec 2026: the USDT totals in the pair-economics summary (owner: "add the USDT total to the pair economics summary", then "Always on, re-pin")
- **What changed:** one file per baseline, `session_pair_economics.json`. Its `summary` gains `pair_usdt`: gross and net totals in USDT, each with its notional and row count (core `metrics.pair_economics`).
- **Checked first:** the v1_18 3-hour identity and the G3 v1_9 full day, run on the new code (`out/integration/sim_integrity_30nov/pair_usdt/gates`), differ from these baselines ONLY in that file, and only by `summary.pair_usdt`. All other files are equal: 25/26 and 13/14 byte-equal plus the one file. No decision, order or fill changed.
- **Re-pinned:**
  - `v118_off_3h/session_pair_economics.json`: `294e519c…` → `b6a2f612…`
  - `g3_v19_1sol/session_pair_economics.json`: `5dc1d5d8…` → `20aa4f7f…`
- **Kept:** the old files are in `discarded/v1.18/identity_baselines_28nov_pre_pair_usdt/`.

## Re-pin, 3 Dec 2026: two labels from the 15 Oct gap order (owner: "Yes, re-pin it")
- **What changed:** two files of `v118_off_3h/`, labels only.
  - `session_limits_and_stops.json`: `limits_that_bound.rate_limiter.buckets[0..2].status` goes from ASSUMED to DOCUMENTED. These are the three Binance buckets, now cited from the venue's `exchangeInfo` (item A3). No limit value changed.
  - `session_manifest.json`: the new key `manifest.requirement_scope`, holding the ECO03 / ECO04 / ECO05 labels (item C4).
- **Checked first:** the run on the committed code (core e42c280, outer 49fbc5a; `out/integration/req_gaps_15oct/repin/`) differs from the old baseline ONLY at those four leaves (`diff_vs_old_baseline.txt`). The other 24 files are byte-equal, and the file list is the same. No decision, order, fill, ledger or economics file changed.
- **Re-pinned:**
  - `v118_off_3h/session_limits_and_stops.json`: `e4499689…` → `83c39e46…`
  - `v118_off_3h/session_manifest.json`: `d77b8c41…` → `ddf8a247…`
  - `SHA256SUMS` is updated, and all 42 files verify.
- **Kept:** the old files are in `discarded/v1.18/identity_baselines_28nov_pre_15oct_gaps/v118_off_3h/`.
- **NOT re-pinned: `g3_v19_1sol/`.** A G3 run on the new code would show the same two kinds of label difference: the Binance bucket status if a Binance bucket binds, and the manifest key. G3 was not run (the owner's current gate rule), so its baseline is stale for those labels until a G3 run re-pins it.

## Re-pin, 3 Dec 2026 (later): G3 takes the same two labels (owner, via the coordinator: "yes go ahead with all my decisions")
- **Checked first:** G3 (v1_9 full day) on the committed heads (core 8cc2595, outer 4da2d07; `out/integration/req_gaps_15oct/repin_g3/`). It differs from the old G3 baseline ONLY at the same four leaves as v1_18 (`diff_vs_old_baseline.txt`):
  - the three Binance bucket statuses, ASSUMED → DOCUMENTED;
  - `manifest.requirement_scope`.
  The other 12 files are byte-equal and the file list is the same. No decision, order, fill, ledger or economics file changed.
- **Re-pinned:**
  - `g3_v19_1sol/session_limits_and_stops.json`: `1fcab272…` → `07c2a36f…`
  - `g3_v19_1sol/session_manifest.json`: `ceef8cc7…` → `630033fd…`
  - The new baseline equals the run, 14/14. `SHA256SUMS` is updated and all 42 files verify.
- **Kept:** the old files are in `discarded/v1.18/identity_baselines_28nov_pre_15oct_gaps/g3_v19_1sol/`.
- With this, the "NOT re-pinned: g3_v19_1sol" note above no longer holds: both pinned runs now carry the 15 Oct labels.

