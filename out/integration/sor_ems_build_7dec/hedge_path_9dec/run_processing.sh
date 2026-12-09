#!/bin/bash
# User 9 Dec, Test A (internal latency): the S3 twap parent (v1_22, USD 500k TWAP, 12 slices, 735 SOL; Bybit maker buys, Binance taker sell hedges) in the four Mac windows, with the host's
# processing time charged in the simulation: --processing-strategy-ms 1 and 5 (a constant the router adds to EVERY order it sends: quotes, cancels and hedges). 0 = the S3 twap runs (all
# replays so far). 5 ~ the Step 13c hedge-path median on the Tokyo host (5.12 ms); 1 ~ the quote path (feed to strategy 0.19 + strategy 0.71 ms) and a target for an optimised hedge path.
# A run wrapper, no logic. Usage: run_processing.sh TREE OUTROOT   (TREE = a frozen copy of the committed code; the same tree3 as the entry-delay runs)
T=$1; OUT=$2
export ETA0=0.0009567 SIGMA0=0.0041384
L=/Users/vaibhav/Documents/Newproject/out/integration/sor_ems_build_7dec/entry_delay_8dec/list_entry_delay.txt; Q=$T/out/integration/sor_ems_build_7dec/speed_s3/queue_mac.sh
XARGS="--processing-strategy-ms 1" bash $Q $T $OUT/p1 $L > $OUT/p1_queue.log 2>&1
XARGS="--processing-strategy-ms 5" bash $Q $T $OUT/p5 $L > $OUT/p5_queue.log 2>&1
echo "all done $(date -u)" > $OUT/processing.done
