#!/bin/zsh
# W12 item 1 measurement (not a gate): v1_9 full day 29 Oct (the G3 day, which has fills) with --dataset none against the G3 baseline (mar2024).
cd /Users/vaibhav/Documents/Newproject
SES=/Users/vaibhav/Documents/Newproject/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42
python3.12 -I -c "
import sys; sys.path.insert(0, '/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treeW1/crypto_MFT_arb_platform/src')
from new_backtest.batch_backtest import main
raise SystemExit(main(['session', 'perp_perp_maker_taker_v1_9', 'out/integration/w12_batch/item1/gates/runs/g3_v19_none', '--size', '1', '--gross', '5', '--recording', '$SES', '--date', '2026-10-29', '--dataset', 'none', '--label', 'EXPLORATORY', '--label', 'W12 item 1: dataset none measurement']))
" > out/integration/w12_batch/item1/gates/runs/g3_v19_none.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treeW1/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_28nov/g3_v19_1sol', 'out/integration/w12_batch/item1/gates/runs/g3_v19_none')
open('out/integration/w12_batch/item1/gates/runs/compare_g3_none_vs_mar2024.json', 'w').write(json.dumps(r, indent=1, default=str)); print('g3_none_vs_mar2024', r.get('equal'), r.get('files_compared'), r.get('different'))
" > out/integration/w12_batch/item1/gates/runs/compare_g3.log 2>&1
