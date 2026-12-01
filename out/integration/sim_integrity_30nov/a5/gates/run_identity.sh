#!/bin/zsh
# A5 (1 Dec): v1_18 3-hour switch-off identity on a frozen copy of the A5 tree, then G0. G1/G3 not run (owner 1 Dec: "just accelerate").
cd /Users/vaibhav/Documents/Newproject
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 out/integration/sim_integrity_30nov/a5/gates/runs/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json --s0-audit --src /private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treeA5/crypto_MFT_arb_platform/src > out/integration/sim_integrity_30nov/a5/gates/runs/v118_off_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treeA5/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_28nov/v118_off_3h', 'out/integration/sim_integrity_30nov/a5/gates/runs/v118_off_3h')
open('out/integration/sim_integrity_30nov/a5/gates/runs/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str)); print('v118_off_3h', r.get('equal'), r.get('files_compared'), r.get('different'))
" > out/integration/sim_integrity_30nov/a5/gates/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > out/integration/sim_integrity_30nov/a5/gates/g0_hashes.txt 2>&1
echo done > out/integration/sim_integrity_30nov/a5/gates/all.done
