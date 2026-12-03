# Identity baseline, re-pinned 3 Dec 2026: the v1_18 3-hour run (owner: "Both: re-pin and VM")

**Why:** v1_18 was re-pinned as one profile change (the design session's order, items 1, 2, 3 and 7):
- `arb_ticks_from_dataset: true` (the strategy rounds with the instruments' dated grid, 0.01 in 2026, not `arb.venue_ticks` 0.001);
- `oms.aggressive_unwind_band_bps: 30` (ASSUMED) and `oms.exhausted_flatten: true` (core a012e94);
- `latency_preset` and `timing.from_latency_preset`: `tokyo_host_measured` (the 35 ms singapore Binance floors no longer apply).
File hash f2f2f096 -> 81a7e92d. GATES.md section 3 and the pin block carry the new hash.

## The pinned run (use this from now on for the v1_18 3-hour identity)
| Gate | Folder | Recipe |
|---|---|---|
| v1_18 3-hour identity (26 files compared; `session_run_record.json` skipped) | `v118_off_3h/` | `python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 OUT 180 --size 1 --hedge-min-notional 5 --regime-boundaries crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json --s0-audit --src SRC` (unchanged) |

- **G3 is NOT moved:** it stays `out/integration/identity_baselines_28nov/g3_v19_1sol` (v1_9 is frozen and untouched).
- **Produced by:** outer 13d0ff4 / core f0d1787 (`git archive` of both heads) + the re-pin batch's files (the edited v1_18, `session_replay.py` with the paper tick wiring, which no replay reads); run `out/integration/owner_items_3dec/repin/runs_ok/after_3h`, copied unchanged (`cp -Rp`). File hashes: `SHA256SUMS`.
- **Checked first:** the same heads with the OLD v1_18 (f2f2f096) equal the 28 Nov baseline 26/26 (`runs_ok/before_3h`), so the only change is the profile. After vs before differs in 8 files (`owner_items_3dec/repin/compare_before_after_3h.json`).
- **Compare** as before: `new_backtest.session_replay.compare_sessions(PINNED, NEW)` (26 files plus the effective-settings hash entry).
- **Kept:** the 28 Nov folder is unchanged, for the record and for G3.
