#!/bin/zsh
# User 7 Dec ("Yes, build both"): cost-chain split (metrics.py) + incident risk state (live_feed.py, session.py, paper_live.py). Gates: tests (the gates list of 6 Dec plus the touched files),
# v1_18 3h identity vs identity_baselines_3dec, G0, and one smoke: v1_20 3h (cost_chain on) to read the new parts on real replay rows. G1/G3 not run.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/cost_chain_incident_7dec/gates; S=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/src
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
(cd crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -p no:cacheprovider -n 6 $(cat /Users/vaibhav/Documents/Newproject/$G/test_files.txt) > /Users/vaibhav/Documents/Newproject/$G/tests.out 2>&1; echo "tests rc=$?" >> /Users/vaibhav/Documents/Newproject/$G/tests.out)
C=(--size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $S)
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h 180 $C > $G/runs/v118_off_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$S')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_3dec/v118_off_3h', '$G/runs/v118_off_3h')
open('$G/runs/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str)); print('v118_off_3h', r.get('equal'), r.get('files_compared'), r.get('different'))
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $G/runs/v120_smoke_3h 180 $C > $G/runs/v120_smoke_3h.log 2>&1; echo "v120 smoke rc=$?" >> $G/runs/compare.log
tail -2 $G/tests.out; cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt
