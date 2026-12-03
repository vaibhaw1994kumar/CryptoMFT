# 15 Oct item 6: v1_19, the CANDIDATE from 3 Dec 2026

Owner 3 Dec: "Yes, as proposed" (the switch list) and "v1_19 becomes CANDIDATE" (v1_18 ARCHIVED). EXPLORATORY; mechanics only on the 29 Oct capture (recorder REJECTED / CRITICAL).

## What v1_19 is
`profiles/perp_perp_maker_taker_v1_19.yaml` = v1_18 as re-pinned on 3 Dec (81a7e92d) + the 15 Oct item 6 candidate switches:
| Switch | Value | Changes a decision? |
|---|---|---|
| quote_record, markout_views, opportunity_report, pair_ledger, cost_chain | true | No: replay outputs (full 29 Oct day on the VM: same signals, orders, fills) |
| markout_horizons_s | [0.05, 0.1, 0.25, 0.5, 1, 5, 30] | No: markout outputs only |
| arb.funding_counterfactual | true | No: record only |
| oms.persistent_http | true | No: live connections only (latency gain unmeasured) |
| oms.cancel_on_disconnect | {window_s 60, refresh_s 15, venues [BINANCE]} (ASSUMED values) | Live safety: Binance cancels our resting orders if the session stops re-arming; replay never reads it |
Not in v1_19: Bybit / OKX cancel on disconnect, arb.funding_horizon settlements, venue max size / price band (owner's proposal). sha256 22e6456c...; real-order requirements met (`check_real_order_profile` empty).

## Lifecycle change
- `config.PROFILE_LIFECYCLE`: v1_19 CANDIDATE (the only profile a session that sends orders may start from); v1_18 ARCHIVED (its replays say ARCHIVED_PROFILE; it stays PINNED in GATES.md, file unchanged).
- Paper sessions: the five Phase 4 observation switches were refused in paper ("replay only"); a CANDIDATE carrying them could not have run paper or testnet. They are now ACCEPTED in paper and listed in the paper summary as `replay_only_outputs_not_produced_in_paper` (they never change a decision). The other replay-only switches stay refused.
- Tests that named v1_18 as the candidate or started an order-sending session from it now use v1_19 (`test_single_candidate.py`, `test_paper_queue_sim.py` CANDIDATE constants, `test_safe_config.py`, `test_forward_testnet_calibration.py`); the two tests that list profiles by runtime / latency preset include v1_19.
- GATES.md: v1_19 added as NOT_FROZEN (observed hash, INFO); v1_18 stays PINNED. G0: PASS 31/31, info 5.

## Tests and gates
- 18 touched test files (single candidate, paper queue sim, hedge scenarios, core accounting, depth quality, forward testnet, funding term, impact model, A9 live feed, OKX K3, release, safe config, residual exposure, phase 3, session replay, profiles, wp7, restart resilience): **911 passed, 3 xfailed**.
- Gate runs (`gates/gates.out`, `gates/runs/compare.log`): v1_18 3-hour identity against its pinned baseline; G4 = v1_19 with every new switch set off against the v1_18 baseline; v1_19 ON against the v1_18 baseline (decisions must be equal).
- Not run: full G1, G3 (owner rule of 1 Dec); no paper or testnet run of v1_19 (keys / network need a yes).

## Gate results (3 Dec)
- v1_18 3-hour identity (now ARCHIVED, file unchanged): **26/26 equal** to `identity_baselines_3dec/v118_off_3h`.
- G4, v1_19 with every new switch off (`--set` quote_record, markout_views, opportunity_report, pair_ledger, cost_chain, arb.funding_counterfactual false, horizons [1, 5, 30], oms.persistent_http false, oms.cancel_on_disconnect null; case `v119_new_switches_off`): every file equal to the v1_18 baseline except the manifest's `profile` name (and the excluded release_identity) and the effective-settings hash.
- v1_19 as written: signals, orders, fills and every other decision file equal; only the six Phase 4 outputs, their manifest blocks, the extra markout horizon keys, the profile name and the settings hash differ.
- G0: PASS 31/31 (v1_19 listed NOT_FROZEN, INFO).

## Funding horizon (owner 3 Dec through the coordinator: "use your recommendations")
`arb.funding_horizon` stays `linear` in v1_19 (settlements mode OFF, no planned_holding_s): it changes the edge, and the 29 Oct capture has no funding data to measure it. To measure first on the three-venue recording (it has mark, index and funding) before any profile turns it on.

## Open (owner)
- Freeze or pin v1_19 when you want it fixed (GATES.md procedure).
- CLAUDE.md "Current state" now names v1_19 as the CANDIDATE (owner 3 Dec: "update CLAUDE.md to say v1_19 is the candidate"); the 3-hour identity gate stays v1_18's baseline.
