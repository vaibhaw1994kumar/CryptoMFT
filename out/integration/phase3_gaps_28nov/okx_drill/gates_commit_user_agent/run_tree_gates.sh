#!/bin/zsh
# usage: run_tree_gates.sh GATE_DIR (relative to Newproject) TREE_ROOT: G1 in the tree, G3 + v1_18 3-hour identity from the tree's src, G0.
cd /Users/vaibhav/Documents/Newproject
G=$1; T=$2; mkdir -p $G/runs
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
(cd $T/crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -rfE --continue-on-collection-errors -p no:cacheprovider tests > /Users/vaibhav/Documents/Newproject/$G/g1_pytest.log 2>&1; cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform && python3.12 scripts/compare_baselines.py tests ../$G/g1_pytest.log > ../$G/g1_compare.txt 2>&1) &
p1=$!
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_9 $G/runs/g3 --size 1 --gross 5 --src $T/crypto_MFT_arb_platform/src > $G/runs/g3.log 2>&1 &
p2=$!
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $G/runs/v118_off_3h.log 2>&1 &
p3=$!
wait $p2 $p3
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
for name, a, b in (('G3', 'out/integration/identity_baselines_28nov/g3_v19_1sol', '$G/runs/g3'), ('v118_off_3h', 'out/integration/identity_baselines_28nov/v118_off_3h', '$G/runs/v118_off_3h')):
    try: r = compare_sessions(a, b)
    except Exception as e: r = {'error': repr(e)}
    open('$G/runs/compare_' + name + '.json', 'w').write(json.dumps(r, indent=1, default=str)); print(name, r.get('equal'), r.get('files_compared'), r.get('different'))
" > $G/runs/compare.log 2>&1
wait $p1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
echo done > $G/all.done
