#!/bin/zsh
# EMS and routing order 4 Dec: v1_18 3h identity vs identity_baselines_3dec; v1_20 with its five switches off vs v1_19 (3 h); G0. Frozen copy of the working tree. G1/G3 not run (owner rule).
cd /Users/vaibhav/Documents/Newproject
G=out/integration/ems_routing_4dec/gates; T=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/7aea8909-3333-4423-bb64-a9ee66f3af2f/scratchpad/ems_tree
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
C=(180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src)
OFF5=(--set arb.entry_size_rule=walk_band --set arb.edge_size=pre_participation --set arb.sizing_record=false --set arb.hole_policy=off --set arb.respect_route_map=false)
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h $C > $G/runs/v118_off_3h.log 2>&1 &
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_19 $G/runs/v119_3h $C > $G/runs/v119_3h.log 2>&1 &
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $G/runs/v120_five_off_3h $C --case v1_20_five_switches_off $OFF5 > $G/runs/v120_five_off_3h.log 2>&1 &
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $G/runs/v120_all_off_3h $C --case v1_20_five_switches_and_prerequisites_off $OFF5 --set arb.entry_hedge_depth_check=off --set venue_state.depth_quality=false > $G/runs/v120_all_off_3h.log 2>&1 &
wait
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
for base, run in (('out/integration/identity_baselines_3dec/v118_off_3h', 'v118_off_3h'), ('$G/runs/v119_3h', 'v120_five_off_3h'), ('$G/runs/v119_3h', 'v120_all_off_3h')):
    r = compare_sessions(base, '$G/runs/' + run)
    open('$G/runs/compare_' + run + '.json', 'w').write(json.dumps(r, indent=1, default=str)); print(run, r.get('equal'), r.get('files_compared'), r.get('different'))
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt
