# Singapore second host, item (b): data sanity on the Singapore three-venue recording (client proof, 3 Dec 2026)

**What was run:**
- **Host:** the Singapore VM (`[SG_VM_HOST_REDACTED]`, 2 CPU, 3.8 GB RAM), interpreter `/opt/cryptomft/venv/bin/python` (3.12). Nothing was installed or changed.
- **Recording:** `~/cmft_sg_rec_20261203/rec3v_sg`, the coordinator's 24 h three-venue recording (recorder pid 85619, 8 MB parts, untouched; still running). It records Binance, Bybit and OKX SOLUSDT perps: books, trades, mark/index/funding.
- **What was scanned:**
  - Parts 1 to 543, every part that was **closed and fully gzipped** at 20:07 UTC: 18:01:42 to 20:03:46 UTC, 2.03 h.
  - Read through symlinks in `~/cmft_sg_checks/data_sanity/view_rec3v_sg`, so no part being written or compressed was read.
- **Code:** the build session's scripts, byte-identical to `out/integration/client_proof/data_checks/` (sha256 902ac988… and 7258f4da…):
  - `proof_2a_scan.py`: the core reader, the core OrderBook and the venue sequence rules;
  - `proof_2b_normalisation.py`: raw against canonical.
  - They run against the coordinator's frozen copy `~/cmft_sg/crypto_MFT_arb_platform` (outer 93124c1 / core 3884247). The Tokyo runs used outer adb3227 / core dd2c6b3.
- **Runner:** `run_sg_data_sanity.sh` (this folder), one process at a time at nice 19, 20:07:11 to 20:09:37 UTC. Outputs in `~/cmft_sg_checks/data_sanity/out/`, copied to `data_sanity/`.
- **Not committed:** the owner's yes is needed.

## 2a: sanity per venue (2.03 h, parts 1–543)

| Venue | Book events | Real seq gaps (deltas checked) | Core-book gaps / resyncs / out-of-order | Crossed or locked | End state | Not VALID s | Silences > 1 s | Time backwards (receive / exchange) | Checksum (canonical set / venue field / non-zero) |
|---|---|---|---|---|---|---|---|---|---|
| Binance | 70,663 | 0 (70,660) | 0 / 1 (the start) / 0 | 0 | VALID | 0.077 (the start) | 0 | 0 / 1 | 0 / 0 / 0 |
| Bybit | 337,437 | 0 (337,435) | 0 / 0 / 0 | 0 | VALID | 0.0 | 0 | 0 / 0 | 0 / 0 / 0 |
| OKX | 73,145 | 0 (73,143) | 0 / 0 / 0 | 0 | VALID | 0.0 | 0 | 0 / 0 | 0 / 73,145 / 0 |

- **The recorder's own health block** (last part, cumulative): 0 reconnects, 0 book gaps, 0 resyncs, 0 parse or normalisation errors, and 0 feed-delayed events on every venue.
  - Host clock: SYNCED (source `EXCHANGE_TIMESTAMP_LOW_QUANTILE`, offset 0).
- **The replay's preflight checks** (Binance, Bybit): 0 price jumps, wide spreads, invalid levels, crossed books or stale intervals.

## 2b: raw against canonical, 1,000 raw frames per venue

**The sample:** frames sampled evenly over 61 of the 543 parts, seed 20261203, book and trade channels only. Each canonical row made from a frame is compared field by field. OKX sizes are compared as contracts × ctVal 1.

| Venue | Frames (book / trade) | Field comparisons | Mismatches |
|---|---|---|---|
| Binance | 128 / 872 | 14,128 | **0** |
| Bybit | 905 / 95 | 16,728 | **0** |
| OKX | 552 / 448 | 12,896 | **0** |

- **The negative control** (`--okx-ct-val 10`, same sample): OKX bids 551/552, asks 550/552 and trade quantity 448/448 are flagged (1,549 mismatches); Binance and Bybit still 0.
  - So the check can fail, and the recorder's OKX factor is 1.
  - The recorder took that factor from OKX's instruments endpoint at its start (`run_three_venue_record.py`: `okx_base_units` → `okx_contract_value`).
- **Not compared:** ticker, mark/index/funding and control frames, as on Tokyo.

## 2c: REST cross-check

**BLOCKED / not applicable.** This recorder does not set `rest_reconcile_seconds` (its `LiveFeedSettings` in `run_three_venue_record.py` has no REST cross-check), so there is nothing for `proof_2c_crosscheck.py` to compare.

## Did the scan disturb the live recorder?

**Method:** the late book events (receive − exchange above 500 ms) were counted with `calib_followup.py` (the step 6 script) in two sets of parts:
- 74 parts written in the 20 minutes before the scan (19:47:00–20:07:06);
- 8 parts written during it (20:07:06–20:08:49).

The last 48 s of the scan (to 20:09:37) were in parts not yet gzipped and were not read.

| Venue | Before: late / book events | During: late / book events | Above 2 s, before / during | Late in the first 1 s of a part, before / during |
|---|---|---|---|---|
| Binance | 20 / 11,564 (0.17%) | 1 / 998 (0.10%) | 0 / 0 | 0 / 0 |
| Bybit | 19 / 53,289 (0.04%) | 3 / 4,895 (0.06%) | 0 / 0 | 0 / 0 |
| OKX | 5 / 12,006 (0.04%) | 1 / 1,028 (0.10%) | 0 / 0 | 0 / 0 |

- **PROVEN within what was read: no sign that the scan disturbed the recorder.**
  - Late events during the scan are 1–3 per venue, the same order as before.
  - None was above 2 s, and none fell at a part rotation.
  - Late trade prints during the scan: Binance 0 of 6,923 (before: 2,748 of 61,509), Bybit 0, OKX 5 of 610.
- **On this host, so far, the recorder does not stall at part rotation:** 0 late events in the first second of a part, before or during.
  - Tokyo's rec3v showed the rotation stall growing from its fifth hour (`calibration/CALIBRATION_REPORT.md` section 3), and this recording is only 2 h old.
  - So whether Singapore avoids it is **NOT PROVEN** yet.

## Status

| Claim (Singapore rec3v_sg, 18:01–20:04 UTC) | Status |
|---|---|
| No real sequence gaps on any venue; the core book never left VALID after start-up | **PROVEN** |
| No crossed or locked book | **PROVEN** |
| Receive time never goes backwards; Binance exchange time once (the venue's E stamp, as on Tokyo) | **PROVEN** |
| Book checksum verified | **NOT APPLICABLE / NOT PROVEN**: Binance and Bybit send none; OKX sends the field but it is 0 on every delta (73,145), as on Tokyo |
| Normalisation, raw vs canonical, 1,000 frames per venue | **PROVEN**: 0 mismatches in 43,752 comparisons; the ctVal 10 control is caught |
| OKX contract value 1 applied | **PROVEN** (2b passes at 1 and fails at 10) |
| REST cross-check (2c) | **BLOCKED**: not enabled on this recorder |
| The scan did not disturb the recorder | **PROVEN** for the parts read (20:07:06–20:08:49) |
| Later hours of the recording | **NOT CHECKED**: only the first 2.03 h was scanned |
