#!/bin/zsh
# Pre-push G3 (owner 2 Dec: "Run G3, then push"; relayed by the coordinator): the v1_9 full-day identity against identity_baselines_28nov/g3_v19_1sol, on a frozen copy (core ba66764, outer a68aced). Run alone.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sim_integrity_30nov/pre_push_g3; T=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treeG3
date +%s > $G/start_epoch
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_9 $G/runs/g3 --size 1 --gross 5 --src $T/crypto_MFT_arb_platform/src > $G/runs/g3.log 2>&1
date +%s > $G/end_epoch
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_28nov/g3_v19_1sol', '$G/runs/g3')
open('$G/runs/compare_g3.json', 'w').write(json.dumps(r, indent=1, default=str)); print('G3', r.get('equal'), r.get('files_compared'), r.get('different'))
" > $G/runs/compare_g3.log 2>&1
cat $G/runs/compare_g3.log; echo wall_s $(( $(cat $G/end_epoch) - $(cat $G/start_epoch) ))
