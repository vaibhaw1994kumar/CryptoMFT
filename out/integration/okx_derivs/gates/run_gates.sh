#!/bin/zsh
# OKX derivatives (2 Dec work order) gates on a frozen copy: outer HEAD + core HEAD + this batch's 4 core files (the build session's uncommitted config.py and queue_adapter.py excluded).
cd /Users/vaibhav/Documents/Newproject
G=out/integration/okx_derivs/gates; T=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/7aea8909-3333-4423-bb64-a9ee66f3af2f/scratchpad/okxfreeze_000855
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $G/runs/v118_off_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_28nov/v118_off_3h', '$G/runs/v118_off_3h')
open('$G/runs/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str))
print('v118_off_3h equal', r.get('equal'), r.get('files_compared'), 'different', r.get('different'))
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt
