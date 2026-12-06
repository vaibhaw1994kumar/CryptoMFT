#!/bin/zsh
# User 6 Dec ("Yes, round the parent to a tradable step at open"): the session start check carries the schedule step (maker venue; no algo: largest of the venues); ExecutionLayer._open_parent floors
# the admitted size to it after the caps (BELOW_ONE_LOT when it floors to 0; lot_floor journalled). Gate tree = git archive of core 3b190c1 / outer 1dfdf9e + only this diff (core session.py, ems/layer.py;
# outer tests/test_phase3.py), scratchpad sor_tree19. Gates: tests (files that import venue_selector / session / session_replay / ems.layer), v1_18 3h identity, G0. G1/G3 not run.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sor_desk_5dec/gates18; T=/private/tmp/claude-501/s/706343286242/scratchpad/sor_tree19
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
(cd $T/crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -p no:cacheprovider -n 6 $(cat /Users/vaibhav/Documents/Newproject/$G/test_files.txt) > /Users/vaibhav/Documents/Newproject/$G/tests.out 2>&1; echo "tests rc=$?" >> /Users/vaibhav/Documents/Newproject/$G/tests.out)
C=(180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src)
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h $C > $G/runs/v118_off_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_3dec/v118_off_3h', '$G/runs/v118_off_3h')
open('$G/runs/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str)); print('v118_off_3h', r.get('equal'), r.get('files_compared'), r.get('different'))
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt

