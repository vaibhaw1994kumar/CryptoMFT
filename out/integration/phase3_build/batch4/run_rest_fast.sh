#!/bin/zsh
# Owner 23 Nov ("cut it short"): the C3 tight-bound case runs beside the 3-hour off run (pid 3009); G5 on the March legacy baselines only (6 runs, as the CR-MQ 2 gate); the full-day C4 ages run dropped.
cd /Users/vaibhav/Documents/Newproject
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 out/integration/phase3_build/batch4/runs/v118_c3_tight_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json --s0-audit --set arb.entry_hedge_depth_check=refuse_short --set arb.entry_hedge_depth_cap_bps=1.0 --case c3_refuse_short_bound_1bp --src out/integration/phase3_build/batch4/snap/src > out/integration/phase3_build/batch4/runs/v118_c3_tight_3h.log 2>&1; echo $? > out/integration/phase3_build/batch4/runs/v118_c3_tight_3h.done
while kill -0 3009 2>/dev/null; do sleep 10; done; [ -d out/integration/phase3_build/batch4/runs/v118_off_3h ] && echo 0 > out/integration/phase3_build/batch4/runs/v118_off_3h.done
BASELINE_SNAP=/Users/vaibhav/Documents/Newproject/out/integration/phase3_build/batch4/snap BASELINE_ONLY=mar python3.12 -I out/integration/baselines/run_baselines.py p3b4 3 > out/integration/baselines/logs/orchestrator_p3b4.log 2>&1
python3.12 -I crypto_MFT_arb_platform/scripts/compare_baselines.py compare b1 p3b4 subset > out/integration/phase3_build/batch4/g5_compare_b1_p3b4.txt 2>&1; echo $? > out/integration/phase3_build/batch4/g5.done
python3.12 -I -c "
import json, sys; sys.path.insert(0, 'out/integration/phase3_build/batch4/snap/src')
from new_backtest.session_replay import compare_sessions
for name, a, b in (('G3', 'out/integration/w1d/identity_1sol_v19', 'out/integration/phase3_build/batch4/runs/g3'), ('off_3h_vs_cancel_owed', 'out/integration/phase3_build/cancel_owed/runs/v118_off_3h', 'out/integration/phase3_build/batch4/runs/v118_off_3h'), ('c3_tight_vs_off_3h', 'out/integration/phase3_build/batch4/runs/v118_off_3h', 'out/integration/phase3_build/batch4/runs/v118_c3_tight_3h')):
    try: r = compare_sessions(a, b)
    except Exception as e: r = {'error': repr(e)}
    open('out/integration/phase3_build/batch4/runs/compare_' + name + '.json', 'w').write(json.dumps(r, indent=1, default=str)); print(name, r.get('equal'), r.get('different'))
" > out/integration/phase3_build/batch4/runs/compare.log 2>&1; echo done > out/integration/phase3_build/batch4/all.done
