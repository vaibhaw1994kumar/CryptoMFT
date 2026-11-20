#!/bin/bash
# SUPERSEDED after batch 1 by run_rest.sh (item 7 authorised mid-run; this parent was stopped by its own PID). v1_18 candidate order (owner 20 Nov): evidence runs and gates, at most two replays at once (8 GB Mac), G1 serially alone at the end. Rehearsal settings (17 Nov): 1 SOL clip, singapore latency
# (the profile's), hedge minimum 5 USDT; the regime boundaries and the S0 audit as in the Phase 1/2 pair-close runs. EXPLORATORY, mechanics only: the 29 Oct capture is REJECTED quality (waiver).
cd /Users/vaibhav/Documents/Newproject
V=/Users/vaibhav/Documents/Newproject/out/integration/v118
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
COMMON="--size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit"
day() { python3.12 -I out/integration/day1/run_day.py "$@" > "$V/$(basename $2).log" 2>&1; echo $? > "$V/$(basename $2).done"; }
# batch 1: A1 (v1_18; also the both-false side of item 7) and the fresh v1_17 (B and G4)
day perp_perp_maker_taker_v1_18 $V/a1_v118 $COMMON & day perp_perp_maker_taker_v1_17 $V/b_v117 $COMMON & wait
# batch 2: A2 (second process) and G4 (v1_18 with pair close off, the reservation off, close_unfilled_after_s 0)
day perp_perp_maker_taker_v1_18 $V/a2_v118 $COMMON &
day perp_perp_maker_taker_v1_18 $V/g4_v118_closeoff $COMMON --set arb.close_pairs=off --set arb.close_reservation=false --set arb.close_unfilled_after_s=0.0 & wait
# batch 3: D (exit-trigger CASE profile) and item 7 CASE (v1_18 with both decision flags true; not a candidate)
day perp_perp_maker_taker_v1_18_case_exit_triggers $V/d_case_exit_triggers $COMMON &
day perp_perp_maker_taker_v1_18 $V/case7_flags_true $COMMON --set decision_status.testnet_amend_drill_passed=true --set decision_status.case2i_passed=true & wait
# batch 4: G3 (v1_9 identity, as every earlier G3) and C (the 8 Nov recording)
day perp_perp_maker_taker_v1_9 $V/g3_v19 --size 1 --gross 5 &
( python3.12 -I out/integration/v118/run_c.py $V/c_recording_v118 > $V/c_recording_v118.log 2>&1; echo $? > $V/c_recording_v118.done ) & wait
PYTHONPATH=crypto_MFT_arb_platform/src python3.12 -I -c "
import json,sys; sys.path.insert(0,'crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
V='$V'
for name,a,b in (('A_repeat',V+'/a1_v118',V+'/a2_v118'),('G4',V+'/b_v117',V+'/g4_v118_closeoff'),('item7_flags',V+'/a1_v118',V+'/case7_flags_true'),('G3','out/integration/w1d/identity_1sol_v19',V+'/g3_v19')):
    r=compare_sessions(a,b); json.dump(r,open(V+'/compare_'+name+'.json','w'),indent=1,default=str)
    print(name,'equal' if r['equal'] else 'DIFFERENT',len(r['files']),r['different'])" > $V/compares.txt 2>&1
echo done > $V/replays.done
# G1: the full suite, serially, alone
( cd crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest tests -q -p no:cacheprovider -rfE --continue-on-collection-errors > $V/g1_serial.log 2>&1; python3.12 scripts/compare_baselines.py tests $V/g1_serial.log > $V/g1_compare.txt 2>&1 )
echo done > $V/all.done
