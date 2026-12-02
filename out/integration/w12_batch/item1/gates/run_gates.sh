#!/bin/zsh
# W12 item 1 (owner 2 Dec): v1_18 3-hour switch-off identity and G0 on a frozen copy. G1 and G3 deferred (owner).
cd /Users/vaibhav/Documents/Newproject
G=out/integration/w12_batch/item1/gates; T=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treeW1
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $G/runs/v118_off_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_28nov/v118_off_3h', '$G/runs/v118_off_3h')
open('$G/runs/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str)); print('v118_off_3h', r.get('equal'), r.get('files_compared'), r.get('different'))
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt
# W12 item 1 measurement: the same 3-hour window with --dataset none (the profile's own maker windows, 0.05 s / 20 ms) against the mar2024 baseline. Not a gate.
SES=/Users/vaibhav/Documents/Newproject/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42
(cd /Users/vaibhav/Documents/Newproject && python3.12 -I -c "
import sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.batch_backtest import main
raise SystemExit(main(['session', 'perp_perp_maker_taker_v1_18', '$G/runs/v118_none_3h', '180', '--size', '1', '--hedge-min-notional', '5', '--regime-boundaries', '$RB', '--s0-audit', '--recording', '$SES', '--date', '2026-10-29', '--dataset', 'none', '--label', 'EXPLORATORY', '--label', 'W12 item 1: dataset none measurement']))
" > $G/runs/v118_none_3h.log 2>&1)
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_28nov/v118_off_3h', '$G/runs/v118_none_3h')
open('$G/runs/compare_none_vs_mar2024.json', 'w').write(json.dumps(r, indent=1, default=str)); print('none_vs_mar2024', r.get('equal'), r.get('files_compared'), r.get('different'))
" >> $G/runs/compare.log 2>&1
