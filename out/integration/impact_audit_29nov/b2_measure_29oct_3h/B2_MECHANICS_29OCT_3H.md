# B-2 switch, mechanics only, 29 Oct 3-hour window (29 Nov)

**MECHANICS ONLY.** No P&L, equity or bps comparison: the owner's run rule of 24 Nov allows no on-against-off economics on the 29 Oct or 8 Nov recordings.
- **Runs:**
  - OFF: `perp_perp_maker_taker_v1_18` at the default, `own_take_snapshot_release` true (today's rule).
  - ON: `--set own_take_snapshot_release=false --case b2_keep_takes_through_snapshots`.
  - Both: 1 SOL, hedge minimum 5 USDT, the first 180 minutes of the 29 Oct recording (`run_day.py`), the batch snapshot `../gates_items_1_3_4_5/snap`.
- **Counters:** `run_with_release_counters.py` read the adapters' in-memory counters after each run (`off_release_stats.json`, `on_release_stats.json`). The run outputs are what `run_day.py` writes.

## Result: nothing differs, and nothing could. The window has no taker walk.
- **Orders, fills, hedge prices and quantities:** identical. Both runs have 1 order and 0 fills.
  - `compare_sessions(off, on)` finds 27 files compared. The only differences are in `session_manifest.json`, all bookkeeping:
    - the switch's config note;
    - the case label and the override;
    - `effective_settings_sha256`.
- **OFF against `identity_baselines_28nov/v118_off_3h`:** equal, 26 of 26 files. The B-2 code at its default changes nothing.
- **Release counters (both runs, both venues):**
  - 0 marker changes, 0 releases, 0 takes released;
  - 0 executed takes on released size;
  - 0 consumption events.
  - No taker walk ran in the window, so no withheld take existed for a snapshot to release.
- **No differing row.**
- **What this shows:** only that the switch and the counters are inert on this window. It is not evidence about B-2's effect.
- **An informative mechanics run needs hedges.** Two options:
  - the full 29 Oct day, locally (mechanics only, about 2 h side by side);
  - the 30 Oct recording, which has hedges at 00:01:02, 00:01:09 and 17:02:03. It is on the VM only, so it needs the owner's VM decision and a yes typed in this chat; that run could also carry an economics view.
  - The impact audit's falsification pass found no Binance snapshot near any 30 Oct hedge, so B-2 is expected to change nothing there either.
