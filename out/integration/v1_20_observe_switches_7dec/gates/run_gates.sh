#!/bin/zsh
# Owner 7 Dec ("Yes, all four"): incident_capture.risk_state, incident_capture.rules.unwind_no_venue, operations.monitor_session_state and operations.economics_open_basis ON in v1_20.
# Gates: tests (the gates list of 7 Dec plus every test file naming v1_20/21/22), v1_18 3h identity vs identity_baselines_3dec, G0, and a v1_20 3h run compared with the
# v1_20 3h run made earlier on 7 Dec with the four off (cost_chain_incident_7dec/gates/runs/v120_smoke_3h). G1/G3 not run.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/v1_20_observe_switches_7dec/gates; S=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/src
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
(cd crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -p no:cacheprovider -n 6 $(cat /Users/vaibhav/Documents/Newproject/$G/test_files.txt) > /Users/vaibhav/Documents/Newproject/$G/tests.out 2>&1; echo "tests rc=$?" >> /Users/vaibhav/Documents/Newproject/$G/tests.out)
C=(--size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $S)
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h 180 $C > $G/runs/v118_off_3h.log 2>&1
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $G/runs/v120_on_3h 180 $C > $G/runs/v120_on_3h.log 2>&1; echo "v120 rc=$?" > $G/runs/compare.log
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$S')
from new_backtest.session_replay import compare_sessions
for name, base in (('v118_off_3h', 'out/integration/identity_baselines_3dec/v118_off_3h'), ('v120_on_3h', 'out/integration/cost_chain_incident_7dec/gates/runs/v120_smoke_3h')):
    r = compare_sessions(base, '$G/runs/' + name)
    open('$G/runs/compare_' + name + '.json', 'w').write(json.dumps(r, indent=1, default=str)); print(name, r.get('equal'), r.get('files_compared'), r.get('different'))
" >> $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
tail -2 $G/tests.out; cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt
