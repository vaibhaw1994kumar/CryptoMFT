# Tier 2 curve (record) and split evidence (record) in v1_21, 6 Dec 2026

Owner, 6 Dec, choosing from the "switch all these on" list: **"Tier 2 curve (record), Split evidence (record)"**, in the TEST profile `perp_perp_maker_taker_v1_21` only, one change at a time, each measured off against on. **"Keep both refusals"**: Tier 3 in a profile stays refused (`LEVEL3_PROFILE_REFUSED`), and dislocation stays notify-only. v1_20 (CANDIDATE), v1_22 and the frozen profiles are not touched.

Both blocks are OBSERVATION ONLY. They add keys to the EMS journal's intent and child records (`impact`, `order_split`); nothing reads them back and nothing is sent from them (`ems/layer.py` `set_evidence_provider`: "Observation only: nothing reads it back and nothing is sent from it"). The expected result of each off/on pair is therefore: every decision output byte-identical, only the journal differs.

## Reuse note (written before the change)

**EXISTS**
- Tier 2 curve: `crypto_stat_arb/simulation/impact.py` `ImpactConfig` (level 0 to 3, form `depth` or `volume`, calibrated ranges, `out_of_range`) and `CurveImpact.peak_mid_move_bps`. The replay builds it when `impact.level >= 2` (`new_backtest/session_replay.py:689`) and journals the peak with each decision through `_routing_evidence` (`:1213`). Profiles load the block through `new_backtest/profiles.py` (`"impact": ImpactConfig`, `:595`) and `refuse_unsafe_impact` (`:622`, level 3 refused in a profile). Searched: `grep -n "impact" profiles.py session_replay.py`, `grep -ln "^impact:" profiles/*.yaml` (no profile sets one today).
- Split evidence: `crypto_stat_arb/ems/venue_selector.py` `SplitConfig` and `split_single_venue` (Cont and Kukanov, one venue); the replay's `_split_evidence` (`session_replay.py:1238`) journals the market and limit parts. Prerequisites checked at start (`:692-699`): `venue_state.depth_quality` (v1_21 has it) and `volume_window_s <= venue_state.dq_flicker_window_s` (10 s default).
- Fitted numbers: `out/integration/sim_integrity_30nov/partC/fit/impact_overlay_settings_partC.json` (Part C, form (b) volume; Part C2 recommends keeping form (b)). Split numbers: `out/integration/cost/split_settings.json` (every number ASSUMED) and its sample file `out/integration/cost/outflow_ratios_binance_2s.json` (5,058 samples).
- Off/on runs: `out/integration/day1/run_day.py` (29 Oct recording, the gate flags of `out/integration/phase4_15oct/batch2_P3_P4_P9/gates/run_gates.sh`); comparison `new_backtest.session_replay.compare_sessions`.

**CHANGE**
- `profiles/perp_perp_maker_taker_v1_21.yaml`: add an `impact:` block (level 2, form volume, the Part C numbers, calibrated ranges, `out_of_range: warn`), then, as a separate measured step, a `split:` block.
- `tests/test_feed_health.py` and `tests/test_phase3.py`: the two tests that list how v1_21 differs from v1_20 and how v1_22 differs from v1_21 gain the new keys (v1_22 does NOT get the blocks: the owner named v1_21 only).

**NEW**
- No source file, class or function. One results folder (this one) and its run wrapper `gates/run_gates.sh` (no logic).

**Amended after the edits (said plainly: these two were found while building, after the note above was written):**
- CHANGE `new_backtest/session_replay.py` (two lines, existing functions): (1) `SessionReplay.__init__` reads a RELATIVE `split.outflow_ratio_file` from the platform root (`profiles.PLATFORM_DIR`), the rule the profile's other pinned files already use; an absolute path is read as before (the only caller with a file, `tests/test_order_split.py`, uses an absolute temp file). Without it the profile would need a machine-specific absolute path, which also breaks frozen copies and VM syncs. (2) `live_paper_setup` names `impact` and `split` in the paper summary's `replay_only_outputs_not_produced_in_paper` (paper has no evidence provider: it accepts the blocks and now says it does not produce them; before, it ignored them silently).
- NEW data file `config/outflow_ratios_binance_2s_capture_v1.json`: a byte copy (sha256 4ccee207aad766b8869257e316c1e652416fcbc915085ce4bf60d64afe3d70d3) of the untracked `out/integration/cost/outflow_ratios_binance_2s.json`, so a frozen copy or a VM sync has it. Force-added (config/ is ignored).
- CHANGE `tests/test_order_split.py`: one test, the relative path read from the platform root whatever the working directory, with v1_21's own blocks.

## Steps 1 and 2: Tier 2 curve (record), then split evidence (record)

### Written before the comparison was read

Runs: the 29 Oct recording, first 180 minutes, `out/integration/day1/run_day.py perp_perp_maker_taker_v1_21 ... 180 --size 1 --hedge-min-notional 5 --regime-boundaries <day1 in-sample boundaries> --s0-audit`, each from its own frozen copy (`git archive` of outer 4fb4e64 + core 8379c5e; ON copies add the edited profile, the ON+split copy also the edited `session_replay.py` and the config sample file). Wrapper: `gates/run_gates.sh`.

Files allowed to differ, OFF against ON (anything else differing = the change is NOT record-only, and it is reported, not committed):
- `session_intent_journal.jsonl`: intent and child records gain `impact` (Tier 2) and then `order_split` (split); every other key of every record identical.
- `session_manifest.json`, `session_run_record.json`: the profile's sha256 and settings, the config notes, wall time and code identity.
- Any file that records wall time only (checked by name in the comparison output).

Positive check: the ON folders must contain `peak_bps` (Tier 2) and `order_split` (split) in the journal on disk. If they do not, the record cannot be seen in a run, and that is reported as a finding.

### Results (EXPLORATORY: 29 Oct recording, REJECTED quality, host clock UNKNOWN; v1_21 TEST; 1 SOL clip; first 180 minutes)

| Pair | Files compared | Different | Verdict |
|---|---|---|---|
| OFF vs Tier 2 ON | 32 | `session_intent_journal.jsonl`, `session_manifest.json#effective_settings_sha256` | record only: inside the allowed list |
| Tier 2 ON vs Tier 2 + split ON | 32 | the same two | record only: inside the allowed list |

- Journal check: every record identical once `impact` (step 1) and `order_split` (step 2) are removed (4 records each: intent, state, child, state). Signals 1, orders 1, fills 0, ledger events 618 in all three runs. Compare output: `runs/compare_off_vs_tier2.json`, `runs/compare_tier2_vs_tier2_split.json`, `runs/compare_v121.log`.
- Positive check: the records are on disk. Tier 2 (`impact`, on the intent and the child): BYBIT `peak_bps` 0.1767 for 1 SOL, form volume, `depth_k` 8,168.3 SOL within 5 bps. Split (`order_split`, same two records): BYBIT market 0.0, limit 1.0, p 1.405, status OK, closed form; inputs queue ahead 385.9 SOL, recent volume 91.0 SOL, 5,058 samples, half spread 0.50 bps, taker fee 3.2 bps, rebate -1.0 bps, impact 0.18 bps, lambda_u 2.6 bps, cap 15,712 SOL, survival mean 0.949.
- The journal cap is a record COUNT (`ems/layer.py` `JOURNAL_MAX` 200,000), so larger records change no count.

### What these runs do NOT show (findings)

1. **Thin window.** The CANDIDATE rules gave one signal and one order in 3 hours, no fill and so no hedge. The identity of decisions holds on that one decision; a fuller check needs more decisions (the full 29 Oct day, or the Tokyo VM). NOT RUN here.
2. **Every peak is an extrapolation.** At 1 SOL, Q / V_daily = 1 / 19.1M = 5.2e-08, below the fit's calibrated range (7.6e-08 to 1.1e-03): each record is counted out of range (`out_of_range: warn`). The curve's sigma and V are March 2024 Bybit values, not 29 Oct values. The 0.18 bps is therefore a PROXY extrapolation.
3. **The split record sits on the maker order.** The evidence provider writes `order_split` for every intent and child, including the Bybit PostOnly entry. For a maker order the market / limit split is a counterfactual for a different order type; the record that matters is the Binance HEDGE intent, and none occurred in this window. Also, the outflow samples were built from BINANCE prints and are applied here to the Bybit book: a venue mismatch the evidence code does not check. Reported, not changed (a per-venue sample file is a design choice for the owner).
4. **In-sample samples.** The outflow samples come from the whole 29 Oct capture, so on 29 Oct they include the prints after each decision. Record only, so no decision is fitted on them.
5. **Paper.** A paper session accepts v1_21 (its setup ran: `live_paper_setup('perp_perp_maker_taker_v1_21')`), the parity command's core config built from v1_21 loads through `config_schema` (neither block reaches the core config), and the paper summary now lists `impact` and `split` as replay-only outputs. No live paper smoke was run (no network session started).

## Gates (the code committed: split_on's frozen copy = outer 4fb4e64 + core 8379c5e + this batch's files)

- Targeted tests, the ten files in full (`test_order_split`, `test_feed_health`, `test_phase3`, `test_session_replay`, `test_core_accounting`, `test_core_hedge_scenarios`, `test_execution_layer`, `test_requote`, `test_single_candidate`, `test_impact_model`): **882 passed, 3 xfailed**, 0 failed (`gates/tests.log`).
- v1_18 3-hour identity against `out/integration/identity_baselines_3dec/v118_off_3h`: **26/26 equal** (`gates/compare.log`, `gates/compare_v118_off_3h.json`).
- G0: **PASS** (`gates/g0_hashes.txt`: pass 31, fail 0).
- Not run: full G1 / G3 (owner rule 1 Dec), a live paper smoke, the full 29 Oct day.

## Added in this order

- Files: `config/outflow_ratios_binance_2s_capture_v1.json` (a byte copy of the untracked sample file, so frozen copies and VMs have it); this results folder and `gates/run_gates.sh` (a run wrapper).
- Source files and classes: none.
- Functions: none new. Changed: `SessionReplay.__init__` (relative sample file read from the platform root) and `live_paper_setup` (names the two blocks as replay-only outputs), both in `new_backtest/session_replay.py`.
- Tests: one new test, `JournalEvidence.test_a_relative_sample_file_is_read_from_the_platform_root` (`tests/test_order_split.py`); two existing tests widened for v1_21's two blocks.
