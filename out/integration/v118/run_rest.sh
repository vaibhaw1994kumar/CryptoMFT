#!/bin/bash
# v1_18 candidate order, after item 7 was authorised (owner 20 Nov, relayed): v1_18 now has both decision flags TRUE. The first A run (started with the flags false) becomes the BOTH-FALSE side of
# item 7 (case7_flags_false = v1_18 with both flags false: the file at that moment differed from today's v1_18 only in those two keys and their comments). A is rerun twice on the final file.
# At most two replays at once; G1 serially alone at the end. Same settings as run_all.sh (1 SOL clip, singapore, hedge minimum 5 USDT, regime boundaries, S0 audit).
cd /Users/vaibhav/Documents/Newproject
V=/Users/vaibhav/Documents/Newproject/out/integration/v118
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
COMMON="--size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit"
day() { python3.12 -I out/integration/day1/run_day.py "$@" > "$V/$(basename $2).log" 2>&1; echo $? > "$V/$(basename $2).done"; }
until [ -f $V/a1_v118.done ] && [ -f $V/b_v117.done ]; do sleep 30; done
mv $V/a1_v118 $V/case7_flags_false; mv $V/a1_v118.log $V/case7_flags_false.log; mv $V/a1_v118.done $V/case7_flags_false.done
day perp_perp_maker_taker_v1_18 $V/a1_v118 $COMMON & day perp_perp_maker_taker_v1_18 $V/a2_v118 $COMMON & wait
day perp_perp_maker_taker_v1_18 $V/g4_v118_closeoff $COMMON --set arb.close_pairs=off --set arb.close_reservation=false --set arb.close_unfilled_after_s=0.0 &
day perp_perp_maker_taker_v1_18_case_exit_triggers $V/d_case_exit_triggers $COMMON & wait
day perp_perp_maker_taker_v1_9 $V/g3_v19 --size 1 --gross 5 &
( python3.12 -I out/integration/v118/run_c.py $V/c_recording_v118 > $V/c_recording_v118.log 2>&1; echo $? > $V/c_recording_v118.done ) & wait
PYTHONPATH=crypto_MFT_arb_platform/src python3.12 -I -c "
import json,sys; sys.path.insert(0,'crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
V='$V'
for name,a,b in (('A_repeat',V+'/a1_v118',V+'/a2_v118'),('G4',V+'/b_v117',V+'/g4_v118_closeoff'),('item7_flags',V+'/case7_flags_false',V+'/a1_v118'),('G3','out/integration/w1d/identity_1sol_v19',V+'/g3_v19')):
    r=compare_sessions(a,b); json.dump(r,open(V+'/compare_'+name+'.json','w'),indent=1,default=str)
    print(name,'equal' if r['equal'] else 'DIFFERENT',len(r['files']),r['different'])" > $V/compares.txt 2>&1
echo done > $V/replays.done
( cd crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest tests -q -p no:cacheprovider -rfE --continue-on-collection-errors > $V/g1_serial.log 2>&1; python3.12 scripts/compare_baselines.py tests $V/g1_serial.log > $V/g1_compare.txt 2>&1 )
echo done > $V/all.done
