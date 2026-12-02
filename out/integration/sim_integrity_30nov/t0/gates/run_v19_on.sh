#!/bin/zsh
# The A2 refresh gap: the v1_18 3-hour window has no taker fill (0 re-checks), so the cost and the effect are measured on the G3 day: v1_9 full day, own_take_refresh on_book_event, against
# identity_baselines_28nov/g3_v19_1sol (= the switch-off run; the pre-push G3 reproduced it 14/14 at 1,005 s). Run alone.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sim_integrity_30nov/t0/gates; T=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treeT0
s=$(date +%s)
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_9 $G/runs/v19_on_fullday --size 1 --gross 5 --set own_take_refresh=on_book_event --case t0-refresh-on --src $T/crypto_MFT_arb_platform/src > $G/runs/v19_on_fullday.log 2>&1
echo "v19 on wall_s $(( $(date +%s) - s ))" > $G/runs/v19_on.log
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_28nov/g3_v19_1sol', '$G/runs/v19_on_fullday')
open('$G/runs/compare_v19_on_fullday.json', 'w').write(json.dumps(r, indent=1, default=str)); print('v19_on', r.get('equal'), r.get('files_compared'), r.get('different'))
m = json.load(open('$G/runs/v19_on_fullday/session_manifest.json'))
print('cost', json.dumps((m.get('manifest') or {}).get('own_take_refresh')))
" >> $G/runs/v19_on.log 2>&1
cat $G/runs/v19_on.log
