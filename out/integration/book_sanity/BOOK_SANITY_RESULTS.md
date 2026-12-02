# BOOK SANITY (owner, 3 Dec): items 2 and 3 done; item 1 next; item 4 with the design session

- **Owner:** the BOOK SANITY order, relayed by the design session; "Yes, run them" (typed in the build chat, 3 Dec) for the two VM items.
  - Item 4 (the daily book-health summary) moved to the design session's worktree, at its request.
  - Item 1 (the OKX REST cross-check) is next here.
- Public market data only; no keys. The running recorders were not touched: 3 recorder processes were up before and after.

## Item 2: the REST cross-check in the VM recordings (read-only)
- **Off on every venue.** The running recorders (`~/cmft_okx_rec_wrapper/run_record_modes2.py` and `run_record_modes3.py`: three venues, and Binance + Bybit with derivatives) build `LiveFeedSettings` without `rest_reconcile_seconds`, whose default is None = off. So there is no interval, and no checks, exact matches, mismatches or cross-check resyncs.
  - Those counters would be `reconciles_ok`, `reconcile_mismatches`, `reconcile_deep_diffs`, `reconcile_skipped` and `reconcile_fetch_errors` in `VenueLiveStats`; they are absent from the part manifests.
- There is no cron job. The "daily recording" is these recorder runs.
- **Yesterday (2 Dec UTC), from each part's `live_part_manifest.json`:** the fields are `.feed_health.venues.<VENUE>.book_gaps`, `.reconnects` and `.resyncs`. They are running totals per recorder run (checked: never decreasing).

| Recording (2 Dec) | Venues | Parts | Book gaps | Reconnects | Resyncs |
|---|---|---|---|---|---|
| `cmft_okx_rec_derivs_20261202` (first ~35 min) | Binance, Bybit | 1 | 0, 0 | 0, 0 | 0, 0 |
| `cmft_okx_rec_derivs_20261202b` (from 18:43 UTC; still running) | Binance, Bybit | 126 | 0, 0 | 0, 0 | 0, 0 |
| `cmft_okx_rec_20261202` (first ~35 min) | Binance, Bybit, OKX | 1 | 0, 0, 0 | 0, 0, 0 | 0, 0, 0 |
| `cmft_okx_rec_20261202b` (18:43-19:32 UTC) | Binance, Bybit, OKX | 89 | **3**, 0, 0 | **3**, 0, 0 | **3**, 0, 0 |
| `cmft_okx_rec_20261202c` (from 19:32 UTC; still running) | Binance, Bybit, OKX | 66 | 0, 0, 0 | 0, 0, 0 | 0, 0, 0 |

- The three Binance events of `b` are all in its first part.
- The recorders were restarted on 2 Dec at 18:43 (256 MB parts stalled the feeds) and at 19:32 (OKX derivatives added), per their STOPPED notes.

## Item 3: forced disconnect drill on the VM (public data, books only)
- **How:** `vm_drill/disconnect_drill.py`, a run wrapper. It starts its own feed (books only, not durable) in `~/cmft_book_drill_20261203/`, next to the recorders, on the VM's synced code (outer 82a0c4b / core ba2ba1a). Its connector wraps the public one, keeps each venue's sockets and closes them once on a schedule. Every book's state is sampled every 20 ms.
- **Results:**

  | Venue | States after the close | Reset | Reconnect attempt | Connected | VALID again |
  |---|---|---|---|---|---|
  | Bybit (run 2) | SYNCING -> VALID | 21.6 ms | 1,039 ms | 1,055 ms | **1,084 ms** |
  | Binance (run 1) | STALE -> SYNCING -> VALID | 0.4 ms | 3,037 ms | 3,050 ms | **3,113 ms** |
  | OKX (run 1) | SYNCING -> VALID | 26.5 ms | 1,041 ms | 1,077 ms | **1,389 ms** |

  Each venue: 1 reconnect. Binance: 1 resync (its REST snapshot rebuild).
- **Run 1's Bybit row is void.** It showed the book "staying VALID", but the drill awaited the close handshake in the sampling loop, so the sampler was paused through the outage (about 1 s). Fixed (the close runs as its own task) and rerun for Bybit alone: run 2 above.
  - The feed itself invalidates the book on any disconnect (`live_feed._invalidate_connection` -> `start_resync("connection_lost")`).
  - Binance's and OKX's closes returned at once, so run 1 is valid for them.
- **Binance takes about 3 s, against about 1 s for the others:** its reconnect waits about 3 s before the first attempt. That is the feed's backoff after the drill's earlier Bybit event or its own state; not traced.
- **OKX maintenance reset on fakes** (`tests/test_adapters_pipeline.py::OkxMaintenanceResetOnFakes`, 2 tests): OKX frames go through the real adapter into the order book.
  - A frame with seqId below prevSeqId (OKX's documented reset after maintenance) invalidates the book (GAP_DETECTED, `sequence_reset`). Later updates are ignored while it waits, and the next snapshot (prevSeqId -1) makes it VALID.
  - A prevSeqId that is not the last seqId is a gap (`sequence_gap`).
  - A no-change keepalive (prevSeqId == seqId, no levels) changes nothing.
  - The rule already existed (`orderbook._apply_okx_delta`); no test covered it before.
- **Files:**
  - `vm_drill/disconnect_drill.py`;
  - `vm_drill/vm_run1_all_venues_report.json` (its Bybit row void);
  - `vm_drill/vm_run2_bybit_report.json`.
  - The VM keeps the logs under `~/cmft_book_drill_20261203/`.

## Not done
- **Item 1** (OKX REST cross-check): next. `live_feed.py` has another session's uncommitted edits; mine will be committed by hunk.
- **Turning the cross-check on in the recorders:** not done; the owner's call. It would mean restarting the recorders.
