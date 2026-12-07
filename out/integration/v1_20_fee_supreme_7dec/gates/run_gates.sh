#!/bin/zsh
# Owner 7 Dec (Bybit Supreme fee tier in v1_20/21/22, then pin v1_20). Gates: tests (the same 99 files), v1_18 3h identity vs identity_baselines_3dec, G0. G1/G3 not run.
# Run beside one full-day replay (the after arm), so -n 2; test_live_feed_a9.py again alone afterwards. G0 is run again after the commit (it compares the pin with git HEAD).
cd /Users/vaibhav/Documents/Newproject
G=out/integration/v1_20_fee_supreme_7dec/gates; S=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/src
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
(cd crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -p no:cacheprovider -n 2 $(cat /Users/vaibhav/Documents/Newproject/$G/test_files.txt) > /Users/vaibhav/Documents/Newproject/$G/tests.out 2>&1; echo "tests rc=$?" >> /Users/vaibhav/Documents/Newproject/$G/tests.out)
C=(--size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $S)
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h 180 $C > $G/runs/v118_off_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$S')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_3dec/v118_off_3h', '$G/runs/v118_off_3h')
open('$G/runs/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str)); print('v118_off_3h', r.get('equal'), r.get('files_compared'), r.get('different'))
" >> $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
(cd crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -p no:cacheprovider tests/test_live_feed_a9.py > /Users/vaibhav/Documents/Newproject/$G/tests_a9_alone.out 2>&1)
tail -2 $G/tests.out; cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt; tail -1 $G/tests_a9_alone.out
