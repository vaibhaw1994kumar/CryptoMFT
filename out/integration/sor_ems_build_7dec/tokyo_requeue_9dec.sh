#!/bin/bash
# 9 Dec (after the Tokyo disk guard of 20:17-20:18 UTC 8 Dec; GAPS_8DEC_RESULTS.md "Tokyo finding of 9 Dec"). A run wrapper, no logic; runs on the VM.
# 1. Moves the outputs of the runs the guard killed (rc=143) aside into <folder>/killed_disk_8dec/ (moved, never deleted), and the two 30 Oct stressed_enforce runs that crashed
#    on the route_fallback KeyError into step8p/crashed_keyerror_8dec/.
# 2. Requeues, behind one host cap of 8 replays and each run's own 4 GB disk guard, on the SAME frozen trees as their first runs:
#    the 3 Dec S3 queue (it skips finished runs), Step 8a s2_stressed (29, 30) and the three 3v rotation arms, Step 2's four 30 Oct arms, Step 4 r1 at 100 SOL.
#    The 30 Oct stressed_enforce pair runs from a new frozen tree (FIX, outer 84d82d7 / core e27b510, the fix) in its own folder.
# NOT requeued: Step 8a 30 Oct stressed_fixed. Its one-lot residual flood wrote 4.36 GB of safety rows and filled the disk; a rerun would do it again. Its partial output stays (log gzipped,
# sha checked) and a NOT_RERUN.txt says why.
# Usage: tokyo_requeue_9dec.sh S3DIR STEP8P STEP2P STEP4S FIXDIR REC3V F3
set -u
S3=$1; P8=$2; P2=$3; P4=$4; FX=$5; REC3V=$6; F3=$7
mvk() { local d=$1 to=$2; shift 2; mkdir -p $d/$to; for n in "$@"; do for f in $d/$n $d/$n.done $d/$n.err $d/$n.log $d/$n.pid; do [ -e $f ] && mv $f $d/$to/; done; done; }
mvk $P8 killed_disk_8dec out_29_s2_stressed_fixed out_30_s2_stressed_fixed out_3v_rotation_fixed out_3v_rotation_enforce out_3v_rotation_enforce_r2
mvk $P8 crashed_keyerror_8dec out_30_stressed_enforce out_30_stressed_enforce_r2
mvk $P2 killed_disk_8dec out_30_all_on_r2 out_30_off_r2 out_30_p_vwap_sessions out_30_thin_book
mvk $P4 killed_disk_8dec out_step4_r1_s100
echo "NOT RERUN (9 Dec): the run was stopped by the disk guard; its safety log (UNWIND_VENUE_SKIPPED/AVAILABLE and RESIDUAL_DETECTED on a 0.01 SOL residual) had reached 4.36 GB and a rerun would fill the disk again. See GAPS_8DEC_RESULTS.md, Tokyo finding of 9 Dec." > $P8/out_30_stressed_fixed.NOT_RERUN.txt
for d in $P8 $P2 $P4; do [ -e $d/all.done ] && mv $d/all.done $d/all.done.first_pass_8dec; done
[ -e $S3/all.done ] && mv $S3/all.done $S3/all.done.stopped_disk_8dec
cp -n $P8/fast_move_30.json $FX/      # the day's own threshold, measured by the first pass (never borrowed from another day)
slots() { sleep 10; while [ "$(pgrep -fc 'batch_backtest session|run_obs')" -ge 8 ]; do sleep 30; done; }
bash $S3/code/out/integration/sor_ems_build_7dec/speed_s3/queue_speed_tokyo.sh $S3 $S3/code/out/integration/sor_ems_build_7dec/speed_s3/list_s3_tokyo_03dec.txt $REC3V $F3 >> $S3/queue.out 2>&1 &
sleep 60
( export W=$FX F3; for m in enforce enforce_r2; do slots; bash $FX/run_step8a.sh 30 stressed $m & done; wait; date -u > $FX/all.done ) &
( export W=$P8 F3; for d in 29 30; do slots; bash $P8/run_step8a.sh $d s2_stressed fixed & done
  for m in fixed enforce enforce_r2; do slots; bash $P8/run_step8a.sh 3v rotation $m & done; wait; date -u > $P8/all.done ) &
( export W=$P2; for a in all_on_r2 off_r2 thin_book p_vwap_sessions; do slots; bash $P2/run_step2.sh 30 $a & done; wait; date -u > $P2/all.done ) &
( export W=$P4 F=$F3; slots; SIZE=100 bash $P4/code/out/integration/sor_ems_build_7dec/step4_3v/run_step4.sh r1; date -u > $P4/all.done ) &
wait; date -u > $FX/requeue_9dec.done
