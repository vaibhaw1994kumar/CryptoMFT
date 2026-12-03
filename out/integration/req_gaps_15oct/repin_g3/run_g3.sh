#!/bin/zsh
# G3 (v1_9 full day) on the committed heads (owner 3 Dec via the coordinator: "yes go ahead with all my decisions"), for the 15 Oct label re-pin.
cd /Users/vaibhav/Documents/Newproject
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_9 /Users/vaibhav/Documents/Newproject/out/integration/req_gaps_15oct/repin_g3/g3 --size 1 --gross 5 --src /private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/7aea8909-3333-4423-bb64-a9ee66f3af2f/scratchpad/g3_111034/crypto_MFT_arb_platform/src > /Users/vaibhav/Documents/Newproject/out/integration/req_gaps_15oct/repin_g3/g3.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/7aea8909-3333-4423-bb64-a9ee66f3af2f/scratchpad/g3_111034/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_28nov/g3_v19_1sol', '/Users/vaibhav/Documents/Newproject/out/integration/req_gaps_15oct/repin_g3/g3')
open('/Users/vaibhav/Documents/Newproject/out/integration/req_gaps_15oct/repin_g3/compare_g3.json', 'w').write(json.dumps(r, indent=1, default=str))
print('g3 equal', r.get('equal'), r.get('files_compared'), 'different', r.get('different'))
" > /Users/vaibhav/Documents/Newproject/out/integration/req_gaps_15oct/repin_g3/compare.log 2>&1
cat /Users/vaibhav/Documents/Newproject/out/integration/req_gaps_15oct/repin_g3/compare.log
