#!/bin/zsh
# Step 1 (owner 2 Dec): B follow-up (a-c) + Part C, one gate set on a frozen copy. G1 with -n 8 FIRST and alone (no replay alongside), then the v1_18 3-hour switch-off identity, then G0. No G3 (owner).
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sim_integrity_30nov/step1/gates; T=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treeS1
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
(cd $T/crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -n 8 -q -rfE --continue-on-collection-errors -p no:cacheprovider tests > /Users/vaibhav/Documents/Newproject/$G/g1_pytest.log 2>&1)
(cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform && python3.12 scripts/compare_baselines.py tests ../$G/g1_pytest.log > ../$G/g1_compare.txt 2>&1)
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $G/runs/v118_off_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_28nov/v118_off_3h', '$G/runs/v118_off_3h')
open('$G/runs/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str)); print('v118_off_3h', r.get('equal'), r.get('files_compared'), r.get('different'))
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
echo done > $G/all.done
