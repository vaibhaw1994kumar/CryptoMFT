#!/bin/zsh
# SOR AND DESK ORDER 5 Dec, part 9 (every switch OFF; second pass: AccountMsg dataclass, v1_22, STP drill step): v1_18 3h identity vs identity_baselines_3dec and G0, frozen copy (committed heads + this diff). G1/G3 not run (owner rule).
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sor_desk_5dec/gates2; T=/private/tmp/claude-501/s/706343286242/scratchpad/sor_tree2
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
C=(180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src)
OFF5=(--set arb.entry_size_rule=walk_band --set arb.edge_size=pre_participation --set arb.sizing_record=false --set arb.hole_policy=off --set arb.respect_route_map=false)
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h $C > $G/runs/v118_off_3h.log 2>&1 &
wait
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
for base, run in (('out/integration/identity_baselines_3dec/v118_off_3h', 'v118_off_3h'),):
    r = compare_sessions(base, '$G/runs/' + run)
    open('$G/runs/compare_' + run + '.json', 'w').write(json.dumps(r, indent=1, default=str)); print(run, r.get('equal'), r.get('files_compared'), r.get('different'))
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt
# v1_22 start check (not a gate): 30 min of 29 Oct, two venues, the sor block on (margin step, route financing); proves the profile starts and runs
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/runs/v122_smoke_30m 30 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $G/runs/v122_smoke_30m.log 2>&1
echo "v122 smoke rc=$?"
