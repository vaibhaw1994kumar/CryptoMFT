# B-2 switch on the 30 Oct 3-hour window, Tokyo VM (29 Nov)

**EXPLORATORY.** The owner chose "30 Oct on the VM" in this chat.
- **Runs:**
  - OFF: `perp_perp_maker_taker_v1_18` as written; `own_take_snapshot_release` true (today's rule: a snapshot or resync releases our withheld takes at once).
  - ON: `--set own_take_snapshot_release=false --case b2_keep_takes_through_snapshots`.
- **Size and fees:** 1 SOL, hedge minimum 5 USDT; v1_18's assumed fee tiers (Bybit VIP5 maker 1.0 bps, Binance VIP9 taker 1.7 bps); latency `singapore`.
- **Window:** the first 180 minutes of the 30 Oct recording `93e115d7...`. Fills are simulated; no order went to a venue.
- **Code on the VM:** 2f62ca0 / 20746bf + the 29 Nov funding patch + ONLY the B-2 patch (`b2_vm.patch`: `execution.py`, `backtester.py`, `profiles.py`, `session_replay.py`).
  - **Checked before:** the 4 files matched `vm_before_b2.sha256`.
  - **Checked after:** they matched `vm_after_b2.sha256`.
  - **VM backup:** `crypto_MFT_arb_platform/_backups/b2_switch_20261129_160517/`.
  - **Tests:** the patched copy of the VM code passed 183 tests locally (replay, impact and adapter files). The VM has no pytest.
- **Run:** both ran side by side from 16:05:43 to 16:24:41 UTC and exited 0; the memory guard never fired.
- **Counters:** `vm_release_counters.py` ran the command unchanged and saved the adapters' in-memory counters (`*_release_stats.json`).

## Result: B-2 changed nothing here. No snapshot released any of our takes.
- **Orders, fills, hedge prices and quantities:** identical (26 orders and 4 fills in each run).
  - The fills: Bybit maker buy 1.0 at 95.45, hedged by a Binance taker sell at 95.50; then a Bybit buy at 95.54, hedged at 95.58.
  - `compare_sessions(off, on)`: 28 files compared, the only differences in `session_manifest.json`, all bookkeeping: the switch's config note, the case label and override, and `effective_settings_sha256`.
- **No differing row.**
- **Release counters** (both runs, the same):

| | Binance | Bybit |
|---|---|---|
| executed taker walks that withheld size (`consumption_events`) | 2 | 0 |
| snapshot / resync marker changes the walk saw | 1 (the first sight of the book, at the first hedge) | 0 |
| releases / takes released / size released | 0 / 0 / 0 | 0 / 0 / 0 |
| later executed takes on released size | 0 | 0 |

- **Why nothing changed:** no Binance snapshot or resync arrived while our two takes were withheld, as the audit's falsification pass predicted (snapshots at 00:00:07, then from 00:22:29; hedges at 00:01:02 and 00:01:09).
- **The OFF run reproduces the 27 Nov run of the same window** (`../../c4_30oct/off`, VM code before both patches): equal, 27 of 27 files. Neither patch changes v1_18 at its defaults.
- **Economics** (EXPLORATORY; the same in both runs): strategy equity P&L -0.0216 USDT = trading +0.0300 - fees 0.0516; no funding settlement in the window; economics gate PASS.
- **What this does NOT show:** whether B-2 matters at larger size or with more frequent hedges, where a snapshot can fall while a take is withheld. One 3-hour window with two hedges cannot show it.
