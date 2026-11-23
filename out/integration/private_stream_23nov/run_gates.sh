#!/bin/zsh
# Private order streams (owner 23 Nov; switch OFF, nothing attached) on top of the uncommitted follow-up items 3 and 4: gates G1 (working tree, not edited while it runs), G3 v1_9 identity 14/14 and the v1_18 full 29 Oct day (from the frozen snapshot ./snap,
# one replay at a time), G0 pins. v1_18 full day compared with batch 3's v1_18 full day (switches off): every change since batch 3 must leave a v1_18 replay unchanged, or the difference is shown.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/private_stream_23nov
(cd crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -rfE --continue-on-collection-errors -p no:cacheprovider tests > ../$G/g1_pytest.log 2>&1; python3.12 scripts/compare_baselines.py tests ../$G/g1_pytest.log > ../$G/g1_compare.txt 2>&1); echo done > $G/g1.done
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_9 $G/runs/g3 --size 1 --gross 5 --src $G/snap/src > $G/runs/g3.log 2>&1; echo $? > $G/runs/g3.done
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_full --size 1 --hedge-min-notional 5 --regime-boundaries /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json --s0-audit --src $G/snap/src > $G/runs/v118_full.log 2>&1; echo $? > $G/runs/v118_full.done
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1; echo $? > $G/g0.done
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$G/snap/src')
from new_backtest.session_replay import compare_sessions
for name, a, b in (('G3', 'out/integration/w1d/identity_1sol_v19', '$G/runs/g3'), ('v118_full_vs_batch3', 'out/integration/phase3_build/batch3/runs/v118_off', '$G/runs/v118_full')):
    try: r = compare_sessions(a, b)
    except Exception as e: r = {'error': repr(e)}
    open('$G/runs/compare_' + name + '.json', 'w').write(json.dumps(r, indent=1, default=str)); print(name, r.get('equal'), r.get('different'))
" > $G/runs/compare.log 2>&1; echo done > $G/all.done
