#!/bin/bash
# Gates for the cross-venue order (no logic). Code under test: frozen copy = git archive of outer fb8b290 + core 2645af8 + this order's impact_fit.py and test_impact_fit.py.
cd /Users/vaibhav/Documents/Newproject
R=out/integration/cross_venue_6dec/gates; F=/private/tmp/claude-501/s/345198069233/scratchpad/cv_frozen/crypto_MFT_arb_platform
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
(cd $F && PYTHONPATH=src python3.12 -m pytest -q tests/test_impact_fit.py) > $R/tests.log 2>&1; tail -1 $R/tests.log
grep -rln impact_fit $F/src --include='*.py' | sed "s#$F/##" > $R/importers_of_impact_fit.txt
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $R/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $F/src > $R/v118_off_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$F/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_3dec/v118_off_3h', '$R/v118_off_3h')
open('$R/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str))
print('v118_off_3h equal', r.get('equal'), r.get('files_compared'), 'different', r.get('different'))
" > $R/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $R/g0_hashes.txt 2>&1
cat $R/compare.log; tail -1 $R/g0_hashes.txt
