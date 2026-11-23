#!/bin/zsh
# Cancel-owed fix gates (owner 23 Nov, "Yes, both"): serial. G1 on the working tree (not edited while it runs); replays read the frozen snapshot out/integration/phase3_build/cancel_owed/snap/src.
cd /Users/vaibhav/Documents/Newproject
(cd crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -rfE --continue-on-collection-errors -p no:cacheprovider tests > ../out/integration/phase3_build/cancel_owed/g1_serial.log 2>&1; python3.12 scripts/compare_baselines.py tests ../out/integration/phase3_build/cancel_owed/g1_serial.log > ../out/integration/phase3_build/cancel_owed/g1_compare.txt 2>&1); echo done > out/integration/phase3_build/cancel_owed/g1.done
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_9 out/integration/phase3_build/cancel_owed/runs/g3 --size 1 --gross 5 --src out/integration/phase3_build/cancel_owed/snap/src > out/integration/phase3_build/cancel_owed/runs/g3.log 2>&1; echo $? > out/integration/phase3_build/cancel_owed/runs/g3.done
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 out/integration/phase3_build/cancel_owed/runs/v118_off --size 1 --hedge-min-notional 5 --regime-boundaries /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json --s0-audit --src out/integration/phase3_build/cancel_owed/snap/src > out/integration/phase3_build/cancel_owed/runs/v118_off.log 2>&1; echo $? > out/integration/phase3_build/cancel_owed/runs/v118_off.done
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 out/integration/phase3_build/cancel_owed/runs/v118_on --size 1 --hedge-min-notional 5 --regime-boundaries /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json --s0-audit --set oms.cancel_owed_resends=2 --case cancel_owed_resends_2 --src out/integration/phase3_build/cancel_owed/snap/src > out/integration/phase3_build/cancel_owed/runs/v118_on.log 2>&1; echo $? > out/integration/phase3_build/cancel_owed/runs/v118_on.done
python3.12 -I -c "
import json, sys; sys.path.insert(0, 'out/integration/phase3_build/cancel_owed/snap/src')
from new_backtest.session_replay import compare_sessions
for name, a, b in (('G3', 'out/integration/w1d/identity_1sol_v19', 'out/integration/phase3_build/cancel_owed/runs/g3'), ('v118_off_vs_c4', 'out/integration/phase3_build/c4/runs/v118_off', 'out/integration/phase3_build/cancel_owed/runs/v118_off'), ('on_vs_off', 'out/integration/phase3_build/cancel_owed/runs/v118_off', 'out/integration/phase3_build/cancel_owed/runs/v118_on')):
    try: r = compare_sessions(a, b)
    except Exception as e: r = {'error': repr(e)}
    open('out/integration/phase3_build/cancel_owed/runs/compare_' + name + '.json', 'w').write(json.dumps(r, indent=1, default=str)); print(name, r.get('equal'), r.get('different'))
" > out/integration/phase3_build/cancel_owed/runs/compare.log 2>&1; echo done > out/integration/phase3_build/cancel_owed/all.done
