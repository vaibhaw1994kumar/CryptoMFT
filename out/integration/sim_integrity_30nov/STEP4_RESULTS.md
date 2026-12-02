# Step 4: Option 2 sizing (built 2 Dec; every switch OFF in v1_18)

**Owner.**
- The revised 2 Dec instructions, Step 4, relayed and confirmed in this chat ("Yes, start Step 4").
- **The order:**
  - P1 and P3 first;
  - P2: (b);
  - `hedge_cap` behind `arb.entry_size_rule`, OFF, requiring C3 (both settings allowed, `refuse_short` the default), tests on fake books including the interlock, and **no** SOL full-day study of `hedge_cap`;
  - 2b behind `arb.edge_size`, OFF, studied on `walk_band` with 2b off against on, at the 20k rung, on 29 Oct, mechanics only;
  - no 2c.
- **Answered in this chat:** P3 ships behind a switch, OFF, so v1_18's output stays byte-identical.
- **Gates** (owner 2 Dec): per batch, the targeted tests, the v1_18 3-hour identity and G0 ("we can go for it"). **G1 and G3 are deferred to the end:** they run once, on a frozen copy of the final tree, when all changes are in ("we will run the gates at once when all changes are finished"). G1 was stopped by PID at its start (`step4/gates/G1_STOPPED.txt`).
- **Design inputs:** `out/integration/option2_tier1_holes_30nov/PART2_PLAN.md` and `PART2_STEP0_BINDING_LIMIT.md`. The false-zero readers are listed in `CLIP_BINDING_FALSE_ZERO_READERS.md`.

**Status:** committed 2 Dec on the owner's "Yes, commit Step 4" (core `38173e9`). Not pushed.

## What was built (core `strategies/arb_strategy.py` unless noted)
| Item | Switch | What it does |
|---|---|---|
| **P1** (B01-1) | none: C3 and `hedge_cap` only | `_band_bound`: the bound `bps` past the hedge touch is computed in Decimal and placed on the hedge venue's price grid without loosening, exactly like the OMS cap (a sell hedge rounds up, a buy hedge rounds down). C3 (`_hedge_depth_at_cap`) and `hedge_cap` use it. At touch 100.00 and 15 bps the bound is 99.85 again; the float form gave 99.85000000000001 and dropped that level. `walk_band` keeps its float band unchanged. No profile turns C3 on, so no profile run changes. |
| **P3** | `arb.sizing_record` (false) | Each maker-taker signal carries `sizing`: `depth_cap`, `band_bps`, `inv_cap` (or `close_cap`), `clip_cap`, `participation_limit` (None when off), `binding` (the smallest, with ties listed), `edge_size_base`, `edge_size`, `qty`, `rule` and `own_unrefilled_netted: false`. Under `hedge_cap` it also carries `cap_bound_bps`, `cap_bound_price` and `visible_depth`. The maker-taker paths count `clip_binding` (depth, inventory, clip, participation). The coverage table gains `maker_sized_by_participation` only when counted. The signal writer (`session_replay.py`) writes `sizing` only when set. |
| **`hedge_cap`** (item 1, P2 (b)) | `arb.entry_size_rule` (`walk_band`) | `hedge_cap`: the depth cap = min(visible depth of the side, `depth_utilisation` × the depth within B), where B = touch ∓ `entry_hedge_depth_cap_bps` (`max_slip_bps` 15, ASSUMED) on the grid. Our own unrefilled takes are **not** netted. Every sizing record says so, and a `hedge_cap` run's manifest carries `config_notes.entry_size_rule` with `own_unrefilled_netted: false`. One helper (`_tradeable_depth`) feeds the edge's size, the signal's size and C3. |
| **C3 requirement** (item 3) | — | `hedge_cap` with `entry_hedge_depth_check` off is refused by the strategy and by the profile loader (`profiles.py`), before any data is read. `refuse_short` and `refuse_short_and_unknown` are both accepted. |
| **2b** (item 2) | `arb.edge_size` (`pre_participation`) | `final`: the edge is walked at min(the size before participation, the participation limit), the size the quote will have. A pure `_participation_limit` serves the cut, 2b and the record; `_participation_qty` behaves exactly as before. |
| No 2c | — | — |

**Profile switch table** (`profiles.py`): `arb.entry_size_rule`, `arb.edge_size` and `arb.sizing_record`, each `LEGACY_COMPAT`.
**Docs:** `docs/strategy_contract.md` has a new section, "Entry size under Option 2".

## Tests, written first (`tests/test_phase3.py::Step4OptionTwoSizing`, 10 tests, fake books)
- **Before the build:** 10/10 failed (`step4/step4_tests_before_build.log`).
  - The P1 test failed for the defect itself: `'short' is not None` at touch 100.00.
- **After the build:** 10/10 pass; the whole of `test_phase3.py` gives 78.
- **Revert check:** with the old code put back, 10/10 fail (`step4/step4_revert_check.log`).

**What the tests cover:**
- **P1:** the bound lands on the grid on both sides, and the level is kept.
- **`hedge_cap`:** it sizes 8.0 where `walk_band` sizes 3.0, on the same book, and C3 does not refuse. The visible-depth guard binds only when utilisation is above 1.
- **The C3 requirement:** enforced at load, both settings accepted, invalid values refused.
- **The interlock:** at touches 80, 100, 101, 120 and 133.37, both sides, utilisation 0.5 and 1, `hedge_cap`'s size never gets a C3 refusal on the same book. 100 and 120 are the touches where 15 bps lands on the grid.
- **The profile loader:** refuses `hedge_cap` without C3; v1_18 has all three switches off.
- **P3 off:** no `sizing`, nothing counted.
- **P3 on:** every cap is recorded, with the binding one (clip at 5.0), `own_unrefilled_netted: false`, and `walk_band` binding on depth.
- **P3 with participation:** participation binds, and `maker_sized_by_participation` appears only when counted.
- **2b:** `pre_participation` walks the edge at 8.0 while the quote is 3.0; `final` walks it at 3.0 and gives the better conditional edge.

**Related test files:** 260 passed, 1 skipped (`step4/step4_related_tests.log`).

## Gates (frozen copy `treeS4`, `step4/gates`)
- **v1_18 3-hour switch-off identity:** **26/26 equal** to `identity_baselines_28nov` (`step4/gates/runs/compare_v118_off_3h.json`).
- **G0:** **PASS 31/31** (`g0_hashes.txt`).
- **G1 and G3: deferred to the end of all changes** (owner, 2 Dec). G1 was stopped by PID at its start (`G1_STOPPED.txt`; `g1_pytest_STOPPED.log` is not a result).
- **Targeted tests:** listed above.

## Study: `walk_band`, 2b off against on, the 20k rung, 29 Oct — run on the Tokyo VM (owner 2 Dec), MECHANICS ONLY
**Where and how.**
- The first attempt on the Mac was stopped (owner, "just skip it"; `step4/study/STOPPED_NOT_A_RESULT.txt`). The owner then moved the study to the Tokyo VM ("run this study on the VM"; the yes typed in this chat).
- **Code:** the committed code (core `dade37b`, outer `071973b`) was copied to a new folder, `~/cmft_step4_20261202_1522`. `~/cmft`, `/opt/cryptomft` and the services were not touched, and no keys, `config.yaml`, `Documents*` or data were copied. Code tree hash: `ba313f36a4af2598`.
- **Data:** the VM's 29 Oct recording matches the Mac's, all 7,261 files sha256-equal.
- **Runs:** both on the VM venv, side by side, with i_20k's settings: v1_17, 204.1 SOL, gross 408.2, capital 12,000 per venue, pair close on, `arb.sizing_record` on. 2b on is `--set arb.edge_size=final`.
- **Comparison:** the two VM runs are compared only with each other. The VM's packages differ from the Mac's, so i_20k was not reused.
- **Labels:** MECHANICS ONLY (the capture is REJECTED / CRITICAL for economics); EXPLORATORY; one day, one symbol; singapore latency; profile fees. **`participation_max` 0.10 is ASSUMED.**
- **Files:** outputs in `step4/study/vm/`, summary in `study_summary.json` (`analyse_study.py`, read-only).

**The binding limit per quote** (P3's sizing record, 104 signals, the same in both runs):

| Binding limit | Quotes | Share |
|---|---|---|
| participation (10% of the volume at the level, ASSUMED) | 85 | 82% |
| inventory | 10 | 10% |
| clip | 7 | 7% |
| hedge depth (2 bps band) | 2 | 2% |
| ties | 0 | — |

**2b, off against on:**

| | 2b off | 2b on |
|---|---|---|
| The edge walked at a size of (mean) | 144.9 SOL | 58.6 SOL, the size quoted |
| Quoted size (mean) | 58.6 SOL | 58.6 SOL |
| Quotes cut by participation after the edge's size | 85 | 0 |
| Hedge walk in the edge (mean) | 0.031 bps | 0.017 bps |
| Conditional edge (mean) | 1.053 bps | 1.067 bps (per signal: +0.014 bps on average, +0.56 bps at most) |
| Signals, quote prices and sizes | 104 | **identical** |
| Orders, fills (339), pair economics | — | **identical files** |
| Pair net bps (mean, n 162) | 3.64 | 3.64 |
| Equity at book mids | 17.89 USDT | 17.89 USDT |

**Reading:**
- 2b does what it says: the edge is now priced at the size actually quoted, and the hedge walk it assumes is shorter.
- **On this day it changed no quote, order or fill.** The walk difference is a fraction of a bp, below one quote tick, so the rounded quote price is the same.
- Participation sets 82% of sizes here, so pricing the edge at the post-participation size matters only where the walk at the larger size crosses a tick. On 29 Oct that never happened.
- No decision follows from one REJECTED capture day.

**The coverage table** (now true numbers with `sizing_record` on) counts every evaluation that reached the sizing step, not only the signals sent. That is why `maker_sized_by_participation` is 152 (off) and 108 (on) against 85 signals. **Hedge depth bound 2 evaluations.**

## Runs skipped (owner, 2 Dec)
- **No `hedge_cap` full-day study,** as ordered.
- **The i_20k identity check:** not run. The VM's packages differ from the Mac's.
- **G1 and G3:** deferred (G1 ran at the end, on the committed code; G3 is before a push).

## Not done, and open
- **OWN-1** is approved by the owner ("Approve, build later") and not started. Ask the owner when.
- **No `hedge_cap` full-day study,** as ordered: step 0 showed hedge depth was never confirmed as the binding limit on 29 Oct.
- **The P3 false zeros stay in v1_18 output** until a profile turns `arb.sizing_record` on. The reports that read them are listed in `CLIP_BINDING_FALSE_ZERO_READERS.md`; `v1_9_ems_acceptance_report.html` draws a wrong conclusion from them, "not exercised".
- **The view-against-core book comparison per decision** (B01-2) is not built; it is a run.

## Files changed
- **Core:** `strategies/arb_strategy.py`, `metrics.py`.
- **Outer:**
  - `new_backtest/profiles.py`: the switch table and the loader refusal;
  - `new_backtest/session_replay.py`: the `sizing` key in signals and the `hedge_cap` config note;
  - `tests/test_phase3.py`;
  - `docs/strategy_contract.md` (ignored path: `git add -f`).
- **Backup:** `crypto_MFT_arb_platform/_backups/step4_20261202_125820/`.
