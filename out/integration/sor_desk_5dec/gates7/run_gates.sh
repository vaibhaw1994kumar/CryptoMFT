#!/bin/zsh
# SOR AND DESK ORDER 5 Dec, owner answers D11 (d: no parent hold blocks a risk-reducing primary) and D9 (self-cross price preference on the IOC slice, sor.self_cross_preference OFF; STP expiries recorded). Frozen copy = committed heads core f117834 / outer 70f06a2 + this diff.
# Gates: touched + related tests (the gates4 list: every test file importing oms / session), v1_18 3h identity vs identity_baselines_3dec, G0. G1/G3 not run (owner rule).
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sor_desk_5dec/gates7; T=/private/tmp/claude-501/s/706343286242/scratchpad/sor_tree7
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
C=(180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src)
# tests: run from the live tree on the same diff (tests.out), as in gates4
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h $C > $G/runs/v118_off_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
for base, run in (('out/integration/identity_baselines_3dec/v118_off_3h', 'v118_off_3h'),):
    r = compare_sessions(base, '$G/runs/' + run)
    open('$G/runs/compare_' + run + '.json', 'w').write(json.dumps(r, indent=1, default=str)); print(run, r.get('equal'), r.get('files_compared'), r.get('different'))
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt
echo GATES_DONE
