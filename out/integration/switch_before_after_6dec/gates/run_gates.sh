#!/bin/zsh
# Gates for the stale_quote_rule limits-file fix (6 Dec): targeted tests, v1_18 3-hour identity against the 3 Dec pin (26 files), G0. Working copy (src = crypto_MFT_arb_platform/src).
cd /Users/vaibhav/Documents/Newproject
G=out/integration/switch_before_after_6dec/gates; SRC=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/src
(cd crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q tests/test_session_replay.py tests/test_phase3.py) > $G/tests.out 2>&1; echo "tests rc=$?" >> $G/tests.out
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json --s0-audit --src $SRC > $G/runs/v118_off_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$SRC')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_3dec/v118_off_3h', '$G/runs/v118_off_3h')
open('$G/runs/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str))
print('v118_off_3h equal', r.get('equal'), r.get('files_compared'), 'different', r.get('different'))
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
echo DONE > $G/done.txt
