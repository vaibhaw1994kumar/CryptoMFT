#!/bin/zsh
# OMS fix 4 Dec (CANCEL_PENDING head keeps a part-filled lineage PARTIAL): v1_18 3h identity + G0, on a frozen copy (HEADS.txt)
cd /Users/vaibhav/Documents/Newproject
G=/Users/vaibhav/Documents/Newproject/out/integration/client_proof/walk_forward/oms_fix_gates; F=/private/tmp/claude-501/s/075878119550/scratchpad/frz_oms_fix
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $F/crypto_MFT_arb_platform/src > $G/runs/v118_off_3h.log 2>&1
echo "replay rc $?"
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$F/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_3dec/v118_off_3h', '$G/runs/v118_off_3h')
open('$G/runs/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str))
print('v118_off_3h equal', r.get('equal'), r.get('files_compared'), 'different', r.get('different'))
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt; grep -E 'FAIL' $G/g0_hashes.txt | head -5
