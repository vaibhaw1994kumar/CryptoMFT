#!/bin/zsh
# Phase 4 batch 1 ON run: v1_18 3 h with quote_record, opportunity_report, arb.funding_counterfactual, arb.funding_horizon settlements, arb.planned_holding_s 28800 (ASSUMED, the old 8 h) (case batch1_on)
cd /Users/vaibhav/Documents/Newproject
G=out/integration/phase4_15oct/batch1_P5_P7/gates; T=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/51a2f2a3-1451-4f63-bd49-98f10aa5d708/scratchpad/batch1_frozen
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_on_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --set quote_record=true --set opportunity_report=true --set arb.funding_counterfactual=true --set arb.funding_horizon=settlements --set arb.planned_holding_s=28800 --case batch1_on --src $T/crypto_MFT_arb_platform/src > $G/runs/v118_on_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_3dec/v118_off_3h', '$G/runs/v118_on_3h')
open('$G/runs/compare_v118_on_3h.json', 'w').write(json.dumps(r, indent=1, default=str))
print('v118_on_3h equal', r.get('equal'), 'different', r.get('different'))
for n in r.get('different', []):
    print(n, json.dumps(r['files'][n])[:400])
" > $G/runs/compare_on.log 2>&1
cat $G/runs/compare_on.log
