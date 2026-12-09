#!/bin/bash
# User 9 Dec: "run Test D after Test A finishes". Test D = the combined changes on the S3 twap parent's four Mac windows (v1_22 TEST, USD 500k, 29/30 Oct w1/w2):
#   C  the S1 speed controller in enforce (run_speed.sh arm "adaptive", the S3 settings: ETA0/SIGMA0 from the 29 Oct w1 shadow medians, ASSUMED)
#   B  the hedge plan chooser in enforce with enforce_scope plan (it SENDS the winning plan's venue pieces and chunks), caps 2/5/15 bps, chunks 1/2, 0.5 s apart, deadline 2 s,
#      weights 1/1/1 and unknown_term_bps 5 (ASSUMED 7-8 Dec, not fitted; the batch 2 gate settings)
#   A  host processing charged: dp1 = 1 ms per order (the faster path), dp5 = 5 ms (today's measured hedge path), so dp5 - p5 = B+C and dp1 - p5 = all three.
# Waits for Test A's marker (OUTROOT/processing.done), then runs on TREE (git archive of the pushed heads in TREE/heads.txt; it has the 9 Dec route_fallback fix the plan chooser needs).
# A run wrapper, no logic. Usage: run_test_d.sh TREE OUTROOT
T=$1; OUT=$2
until [ -e $OUT/processing.done ]; do sleep 60; done
export ETA0=0.0009567 SIGMA0=0.0041384
PLAN='{"caps_bps":[2,5,15],"chunks":[1,2],"chunk_interval_s":0.5,"deadline_s":2.0,"enforce_scope":"plan","weights":{"tail":1.0,"residual":1.0,"deadline":1.0,"unknown_term_bps":5,"label":"ASSUMED_7Dec2026_owner_not_fitted"}}'
L=/Users/vaibhav/Documents/Newproject/out/integration/sor_ems_build_7dec/entry_delay_8dec/list_entry_delay.txt
LD=$OUT/list_test_d.txt; sed 's/ twap$/ adaptive/' $L > $LD
Q=$T/out/integration/sor_ems_build_7dec/speed_s3/queue_mac.sh
for p in 1 5; do
  EXTRA_SET_MORE="execution.hedge.plan_choice=enforce execution.hedge.plan=$PLAN" XARGS="--processing-strategy-ms $p" bash $Q $T $OUT/dp$p $LD > $OUT/dp${p}_queue.log 2>&1
done
echo "all done $(date -u)" > $OUT/test_d.done
