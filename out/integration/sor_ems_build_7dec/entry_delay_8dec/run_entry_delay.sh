#!/bin/bash
# Entry-delay sensitivity of 8 Dec (user: "run the entry delay sensitivity at 1, 5 and 10 ms"). A run wrapper, no logic.
# The S3 twap parent (v1_22, USD 500k TWAP, 12 slices, 735 SOL; Bybit buys, Binance sell hedges) in the four Mac windows (29 and 30 Oct, w1 and w2), with the Binance entry timeline
# (the hedge's send to its arrival at Binance) set by timing.overrides_ms to mean 1 ms and 10 ms. The jitter keeps the preset's shape: jitter / mean = 3.72 / 5 = 0.744, so 1 / 0.744 and
# 10 / 7.44 (the preset tokyo_host_measured is 5 / 3.72, ASSUMED, the S3 twap runs). Every other timeline (Bybit, Binance cancel and fill report) is the preset's.
# Usage: run_entry_delay.sh TREE OUTROOT   (TREE = a frozen copy of the committed code). Output OUTROOT/d1, OUTROOT/d10; the 5 ms arm is OUTROOT/../s3/out_*_fixed_twap.
T=$1; OUT=$2
export ETA0=0.0009567 SIGMA0=0.0041384
L=$T/out/integration/sor_ems_build_7dec/entry_delay_8dec/list_entry_delay.txt; Q=$T/out/integration/sor_ems_build_7dec/speed_s3/queue_mac.sh
EXTRA_SET_MORE='timing.overrides_ms={"binance":{"entry":{"mean_ms":1.0,"jitter_ms":0.744}}}' bash $Q $T $OUT/d1 $L > $OUT/d1_queue.log 2>&1
EXTRA_SET_MORE='timing.overrides_ms={"binance":{"entry":{"mean_ms":10.0,"jitter_ms":7.44}}}' bash $Q $T $OUT/d10 $L > $OUT/d10_queue.log 2>&1
echo "all done $(date -u)" > $OUT/entry_delay.done
