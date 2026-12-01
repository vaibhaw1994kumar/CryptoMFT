#!/bin/zsh
# usage: run_g3.sh GATE_DIR EXPORT_ROOT
cd /Users/vaibhav/Documents/Newproject
G=$1; EXP=$2
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_9 $G/runs/g3 --size 1 --gross 5 --src $EXP/crypto_MFT_arb_platform/src > $G/runs/g3.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$EXP/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
try: r = compare_sessions('out/integration/identity_baselines_28nov/g3_v19_1sol', '$G/runs/g3')
except Exception as e: r = {'error': repr(e)}
open('$G/runs/compare_G3.json', 'w').write(json.dumps(r, indent=1, default=str)); print('G3', r.get('equal'), r.get('files_compared'), r.get('different'))
" > $G/runs/compare_g3.log 2>&1
echo done > $G/g3.done
