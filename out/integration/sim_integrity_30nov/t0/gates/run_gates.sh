#!/bin/zsh
# The A2 refresh gap (owner 2 Dec): v1_18 3-hour switch-off identity + G0 on a frozen copy, then the SAME window with own_take_refresh on_book_event (would this as the default change v1_18? and its cost).
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sim_integrity_30nov/t0/gates; T=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treeT0
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
cmp_to_base() {
  python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_28nov/v118_off_3h', '$G/runs/$1')
open('$G/runs/compare_$1.json', 'w').write(json.dumps(r, indent=1, default=str)); print('$1', r.get('equal'), r.get('files_compared'), r.get('different'))
" >> $G/runs/compare.log 2>&1
}
s=$(date +%s)
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $G/runs/v118_off_3h.log 2>&1
echo "off wall_s $(( $(date +%s) - s ))" >> $G/runs/compare.log
cmp_to_base v118_off_3h
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
s=$(date +%s)
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_on_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --set own_take_refresh=on_book_event --case t0-refresh-on --src $T/crypto_MFT_arb_platform/src > $G/runs/v118_on_3h.log 2>&1
echo "on wall_s $(( $(date +%s) - s ))" >> $G/runs/compare.log
cmp_to_base v118_on_3h
python3.12 -c "
import json; m = json.load(open('$G/runs/v118_on_3h/session_manifest.json'))
print('cost', json.dumps((m.get('manifest') or {}).get('own_take_refresh')))
" >> $G/runs/compare.log 2>&1
cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt
