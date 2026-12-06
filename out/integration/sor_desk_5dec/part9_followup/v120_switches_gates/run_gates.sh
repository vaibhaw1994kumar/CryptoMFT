#!/bin/zsh
# v1_20 recorder switches (owner 6 Dec "Yes, turn them on"; live recorder only): the v1_18 3-hour switch-off identity against identity_baselines_3dec and G0, on a frozen copy. G1 deferred to the next group, G3 to before a push (owner).
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sor_desk_5dec/part9_followup/v120_switches_gates; T=/private/tmp/claude-501/s/591954114838/scratchpad/treeV120REC
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $G/runs/v118_off_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_3dec/v118_off_3h', '$G/runs/v118_off_3h')
open('$G/runs/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str)); print('v118_off_3h', r.get('equal'), r.get('files_compared'), r.get('different'))
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt
# v1_20 smoke (5 min of 29 Oct, 1 SOL): the profile still loads and replays with the two keys set
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $G/runs/v120_smoke_5min 5 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --src $T/crypto_MFT_arb_platform/src > $G/runs/v120_smoke_5min.log 2>&1; echo "v120 smoke exit $?"
