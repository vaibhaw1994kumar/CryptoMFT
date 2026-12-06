#!/bin/zsh
# Owner 6 Dec (cancel sweep, live risk): OMS._cancel_orders uses oms.order_may_be_live behind oms.session_limits.cancel_sweep_live_only (OFF; true in v1_20, v1_21, v1_22). Gate tree = git archive of
# the committed heads core 1f3894b / outer 2cf9c14 + only this session's diff (core oms.py, session.py, config.py; outer test_failure_injection.py, three profiles), scratchpad sor_tree11, untracked data linked
# read-only. Gates: tests (the gates10 list of 99 files, in the gate tree), v1_18 3h identity vs identity_baselines_3dec, G0. G1/G3 not run.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sor_desk_5dec/gates11; T=/private/tmp/claude-501/s/706343286242/scratchpad/sor_tree11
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

# not a gate: one real smoke, the candidate v1_20 starts with the new key (30 min of 29 Oct, size 1)
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $G/runs/v120_smoke_30m 30 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $G/runs/v120_smoke_30m.log 2>&1; echo "v120 smoke rc=$?"
echo GATES_DONE
