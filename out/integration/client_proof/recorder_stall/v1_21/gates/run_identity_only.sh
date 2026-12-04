#!/bin/zsh
# identity step rerun alone (the runs/ folder was missing in the first call of run_gates.sh), same frozen tree, checked by sha256 first
cd /Users/vaibhav/Documents/Newproject
G=out/integration/client_proof/recorder_stall/v1_21/gates; T=/private/tmp/claude-501/s/635364759725/scratchpad/v121_gate_tree
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $G/runs/v118_off_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_3dec/v118_off_3h', '$G/runs/v118_off_3h')
open('$G/runs/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str))
print('v118_off_3h', 'equal', r.get('equal'), r.get('files_compared'), 'different', r.get('different'))
" > $G/runs/compare.log 2>&1
cat $G/runs/compare.log
