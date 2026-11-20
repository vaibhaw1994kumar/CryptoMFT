#!/bin/bash
# v1_18 candidate order: owner 20 Nov 22:58 "can we cut short the batch runs and accelerate??": batch 4 (G3, C) starts now beside batch 3 (G4, D) instead of after it (four replays at once);
# nothing is dropped. run_rest.sh's parent was stopped by its own PID after batch 2; its batch-3 subshells keep running and write their .done files. G1 still runs alone at the end.
cd /Users/vaibhav/Documents/Newproject
V=/Users/vaibhav/Documents/Newproject/out/integration/v118
day() { python3.12 -I out/integration/day1/run_day.py "$@" > "$V/$(basename $2).log" 2>&1; echo $? > "$V/$(basename $2).done"; }
day perp_perp_maker_taker_v1_9 $V/g3_v19 --size 1 --gross 5 &
( python3.12 -I out/integration/v118/run_c.py $V/c_recording_v118 > $V/c_recording_v118.log 2>&1; echo $? > $V/c_recording_v118.done ) &
wait
until [ -f $V/g4_v118_closeoff.done ] && [ -f $V/d_case_exit_triggers.done ]; do sleep 20; done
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
