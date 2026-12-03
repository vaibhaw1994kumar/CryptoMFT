#!/bin/zsh
# v1_19 + breaker.count_per_maker_order true (owner 3 Dec: "yes, turn it on in v1_19"). Frozen copy = outer HEAD 1bd60cf + core HEAD f659628 + the v1_19 YAML.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/req_gaps_15oct/item6_v1_19/breaker_per_maker/gates; T=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/51a2f2a3-1451-4f63-bd49-98f10aa5d708/scratchpad/v119b_frozen_180541
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
OFFS=(--set quote_record=false --set markout_views=false --set opportunity_report=false --set pair_ledger=false --set cost_chain=false --set arb.funding_counterfactual=false --set 'markout_horizons_s=[1.0,5.0,30.0]' --set oms.persistent_http=false --set oms.cancel_on_disconnect=null --set breaker.count_per_maker_order=false)
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $G/runs/v118_off_3h.log 2>&1
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_19 $G/runs/v119_switches_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit $OFFS --case v119_new_switches_off --src $T/crypto_MFT_arb_platform/src > $G/runs/v119_switches_off_3h.log 2>&1
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_19 $G/runs/v119_on_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $G/runs/v119_on_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
B = 'out/integration/identity_baselines_3dec/v118_off_3h'
for name in ('v118_off_3h', 'v119_switches_off_3h', 'v119_on_3h'):
    r = compare_sessions(B, '$G/runs/' + name)
    open('$G/runs/compare_' + name + '.json', 'w').write(json.dumps(r, indent=1, default=str))
    print(name, 'equal', r.get('equal'), r.get('files_compared'), 'different', r.get('different'))
    for n in r.get('different', []):
        print('   ', n, json.dumps(r['files'][n])[:300])
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt; grep -E 'FAIL' $G/g0_hashes.txt | head -5
