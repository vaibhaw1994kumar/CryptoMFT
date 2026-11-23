#!/bin/zsh
# Owner 23 Nov ("cut short and accelerate"): the switch-on check on the FIRST 3 HOURS of 29 Oct, off and on in parallel, from the same frozen snapshot; the full-day switch-off identity (pid 54176) runs on.
cd /Users/vaibhav/Documents/Newproject
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 out/integration/phase3_build/cancel_owed/runs/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json --s0-audit --src out/integration/phase3_build/cancel_owed/snap/src > out/integration/phase3_build/cancel_owed/runs/v118_off_3h.log 2>&1 &
p1=$!
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 out/integration/phase3_build/cancel_owed/runs/v118_on_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json --s0-audit --set oms.cancel_owed_resends=2 --case cancel_owed_resends_2 --src out/integration/phase3_build/cancel_owed/snap/src > out/integration/phase3_build/cancel_owed/runs/v118_on_3h.log 2>&1 &
p2=$!
wait $p1; echo $? > out/integration/phase3_build/cancel_owed/runs/v118_off_3h.done; wait $p2; echo $? > out/integration/phase3_build/cancel_owed/runs/v118_on_3h.done
python3.12 -I -c "
import json, sys; sys.path.insert(0, 'out/integration/phase3_build/cancel_owed/snap/src')
from new_backtest.session_replay import compare_sessions
for name, a, b in (('G3', 'out/integration/w1d/identity_1sol_v19', 'out/integration/phase3_build/cancel_owed/runs/g3'), ('on_vs_off_3h', 'out/integration/phase3_build/cancel_owed/runs/v118_off_3h', 'out/integration/phase3_build/cancel_owed/runs/v118_on_3h')):
    try: r = compare_sessions(a, b)
    except Exception as e: r = {'error': repr(e)}
    open('out/integration/phase3_build/cancel_owed/runs/compare_' + name + '.json', 'w').write(json.dumps(r, indent=1, default=str)); print(name, r.get('equal'), r.get('different'))
" > out/integration/phase3_build/cancel_owed/runs/compare_3h.log 2>&1; echo done > out/integration/phase3_build/cancel_owed/fast.done
