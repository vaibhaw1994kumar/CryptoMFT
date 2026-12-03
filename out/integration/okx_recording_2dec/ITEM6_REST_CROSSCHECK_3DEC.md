# Item 6 (owner 3 Dec, typed in the build session: "Both: re-pin and VM"): REST book cross-check in the VM recorders

## What changed on the VM
- New run wrapper `~/cmft_okx_rec_wrapper/run_record_modes4.py` = `run_record_modes3.py` + an optional 6th argument `REST_RECONCILE_SECONDS` (absent = off, as before). No reusable logic.
- **Binance + Bybit recorder (mode `derivs`) restarted with the cross-check at 60 s (ASSUMED):**
  - old: pid 560864, `~/cmft_okx_rec_derivs_20261202b/recd` (run_record_modes2.py). SIGINT sent 05:41:14.9 UTC was IGNORED (a process started in the background by a non-interactive shell inherits SIGINT as ignored: SigIgn bit 2 set); SIGTERM sent 05:42:56.2 UTC, stopped 05:42:57.2 UTC. Its last part is `part-001142` (complete: compressed files and its live_part_manifest.json); no final session manifest (killed, not drained). The replay reads only the `part-*` folders (`session_replay.iter_recorded_events`), so the recording still loads; at most the seconds between the last rotation and the kill are lost, and the overlap with the new recording covers them.
  - new: pid 602729, started 05:42:15.0 UTC, `~/cmft_okx_rec_derivs_20261203/recd4`, `run_record_modes4.py 86400 ... recd4 derivs 8388608 60`, ends about 05:42 UTC 4 Dec.
  - **No recording gap:** the two overlap from 05:42:15.0 to 05:42:57.2 UTC (42 s recorded twice).
  - Checked: 3 `rest-reconcile` frames per venue in the first 3.3 minutes (first after 60 s).
- **Three-venue recorder (mode `three`, pid 563939, `~/cmft_okx_rec_20261202c/rec3v`): NOT restarted.** The VM code (core ba2ba1a) refuses `rest_reconcile_seconds` with OKX in the venue list ("there is no OKX REST book cross-check yet"); the OKX cross-check is core 212940f. It restarts once, after the coordinator syncs the VM to core >= 212940f, with `run_record_modes4.py 86400 ~/cmft_okx_rec_<stamp> <session> three 8388608 60`.
- Stopping a recorder: SIGINT does nothing (see above); SIGTERM kills it without the final manifest. A clean end is the `max_runtime_seconds` timer (86400 s).

- **Missed at the restart (caught by the coordinator, 3 Dec):** the new recorder had no gzip loop and wrote about 2 GB/h uncompressed (4.2 GB after 2 h; 15 GB free = full in about 7 h, which would also have stopped the three-venue recording). The coordinator started the same loop the other recorders use: `~/cmft_okx_rec_derivs_20261203/gz_closed_parts.sh`, pid 611509, closed parts only, nice 19; the replay reads `.jsonl.gz`. Every future recorder start includes its gzip loop.

## REST cost per check (each check = one GET per venue)
| Venue | Request | Cost per check | Limit | At 60 s |
|---|---|---|---|---|
| Binance USD-M | `GET /fapi/v1/depth?symbol=SOLUSDT&limit=100` | request weight 5 (limit 5-50: 2, 100: 5, 500: 10, 1000: 20) | 2,400 weight per minute per IP | 5 per minute, 0.2 % of the limit |
| Bybit | `GET /v5/market/orderbook?category=linear&symbol=SOLUSDT&limit=50` | 1 request (no weight scheme on public market endpoints) | 600 requests per 5 s per IP | 1 per minute |
| OKX | `GET /api/v5/market/books?instId=SOL-USDT-SWAP&sz=50` | 1 request | 40 requests per 2 s per IP (checked 3 Dec from the VM, docs) | 1 per minute (code floor 1 s) |

Binance and Bybit figures are from the venues' public API docs as known to the build, NOT re-read on 3 Dec. The book snapshot after a resync is a separate cost (Binance limit=1000, weight 20) and is unchanged.

## Not done (listed)
- `rest_reconcile_seconds` is not yet in `live_feed._service_summary`, so `cycle_report.book_health` still prints `NOT_RECORDED` for the interval. `live_feed.py` holds another session's staged changes today; the one-line addition waits so their work is not swept into a commit.
