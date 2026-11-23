#!/bin/zsh
# Fixes (a) restart reconciliation at live start-up and (b) graceful stop (owner 23 Nov): G1 on the working tree (not edited while it runs) and, in parallel (owner: accelerate),
# the 3-hour switch-off identity from the frozen snapshot out/integration/phase3_build/live_fixes_ab/snap/src against out/integration/phase3_build/cancel_owed/runs/v118_off_3h.
cd /Users/vaibhav/Documents/Newproject
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 out/integration/phase3_build/live_fixes_ab/runs/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json --s0-audit --src out/integration/phase3_build/live_fixes_ab/snap/src > out/integration/phase3_build/live_fixes_ab/runs/v118_off_3h.log 2>&1 &
p1=$!
(cd crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -rfE --continue-on-collection-errors -p no:cacheprovider tests > ../out/integration/phase3_build/live_fixes_ab/g1_serial.log 2>&1; python3.12 scripts/compare_baselines.py tests ../out/integration/phase3_build/live_fixes_ab/g1_serial.log > ../out/integration/phase3_build/live_fixes_ab/g1_compare.txt 2>&1); echo done > out/integration/phase3_build/live_fixes_ab/g1.done
wait $p1; echo $? > out/integration/phase3_build/live_fixes_ab/runs/v118_off_3h.done
python3.12 -I -c "
import json, sys; sys.path.insert(0, 'out/integration/phase3_build/live_fixes_ab/snap/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/phase3_build/cancel_owed/runs/v118_off_3h', 'out/integration/phase3_build/live_fixes_ab/runs/v118_off_3h')
open('out/integration/phase3_build/live_fixes_ab/runs/compare_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str)); print('off_3h', r.get('equal'), r.get('files_compared'), r.get('different'))
" > out/integration/phase3_build/live_fixes_ab/runs/compare.log 2>&1; echo done > out/integration/phase3_build/live_fixes_ab/all.done
