#!/bin/zsh
# Pair-economics USDT total (owner 2 Dec: always on, re-pin). The v1_18 3-hour identity and the G3 v1_9 full day on a frozen copy (the calibration session's uncommitted fit files taken at HEAD),
# each compared with identity_baselines_28nov, then checked: the ONLY difference is summary.pair_usdt in session_pair_economics.json. Then G0.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sim_integrity_30nov/pair_usdt/gates; T=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treePU
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $G/runs/v118_off_3h.log 2>&1
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_9 $G/runs/g3 --size 1 --gross 5 --src $T/crypto_MFT_arb_platform/src > $G/runs/g3.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
for name, base, run in (('v118_off_3h', 'out/integration/identity_baselines_28nov/v118_off_3h', '$G/runs/v118_off_3h'), ('g3', 'out/integration/identity_baselines_28nov/g3_v19_1sol', '$G/runs/g3')):
    r = compare_sessions(base, run)
    open('$G/runs/compare_' + name + '.json', 'w').write(json.dumps(r, indent=1, default=str))
    a, b = json.load(open(base + '/session_pair_economics.json')), json.load(open(run + '/session_pair_economics.json'))
    only = {k: v for k, v in b['summary'].items() if k != 'pair_usdt'} == a['summary'] and {k: v for k, v in b.items() if k != 'summary'} == {k: v for k, v in a.items() if k != 'summary'}
    print(name, 'equal', r.get('equal'), r.get('files_compared'), 'different', r.get('different'), '| pair_economics differs ONLY by summary.pair_usdt:', only, '| pair_usdt', json.dumps(b['summary'].get('pair_usdt')))
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt
