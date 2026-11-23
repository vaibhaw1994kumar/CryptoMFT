#!/bin/zsh
cd /Users/vaibhav/Documents/Newproject
G=out/integration/private_stream_23nov
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_9 $G/runs/g3 --size 1 --gross 5 --src $G/snap/src > $G/runs/g3.log 2>&1; echo $? > $G/runs/g3.done
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_full --size 1 --hedge-min-notional 5 --regime-boundaries /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json --s0-audit --src $G/snap/src > $G/runs/v118_full.log 2>&1; echo $? > $G/runs/v118_full.done
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$G/snap/src')
from new_backtest.session_replay import compare_sessions
for name, a, b in (('G3', 'out/integration/w1d/identity_1sol_v19', '$G/runs/g3'), ('v118_full_vs_batch3', 'out/integration/phase3_build/batch3/runs/v118_off', '$G/runs/v118_full')):
    try: r = compare_sessions(a, b)
    except Exception as e: r = {'error': repr(e)}
    open('$G/runs/compare_' + name + '.json', 'w').write(json.dumps(r, indent=1, default=str)); print(name, r.get('equal'), r.get('different'))
" > $G/runs/compare.log 2>&1; echo done > $G/all.done
