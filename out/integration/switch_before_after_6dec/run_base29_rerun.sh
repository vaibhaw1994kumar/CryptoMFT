#!/bin/bash
# 29 Oct BASE on the newer code (user 6 Dec: "the decision-identity check against BASE on the newer code ... 29 Oct, one day"). Same frozen stage as run_stale_rerun.sh (tags vm-stale-rerun-2026-12-06-outer
# 305a8bc / -core 2645af8) and the same 29 Oct arguments, without the stale-rule override. Waits until the fill-parity paper hour (~/cmft_fillparity_20261206T074547) has done.txt, so it adds no load
# to that measurement. nice 10, 4 GB free-disk guard. EXPLORATORY.
cd "$(dirname "$0")"; D=$PWD; PY=/home/ec2-user/cmft/venv/bin/python; FP=/home/ec2-user/cmft_fillparity_20261206T074547
REC29=/home/ec2-user/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42
ARGS29=(--recording $REC29 --date 2026-10-29 --dataset mar2024 --label EXPLORATORY --label "recorder quality REJECTED; host clock UNKNOWN" --label "settled funding from venue history (downloaded 6 Dec)"
        --label "S1 table out-of-period (SOL, fitted March 2024)" --label "no own orders on the venues: simulated fills show mechanics only"
        --funding-rates $D/funding/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $D/funding/funding_BYBIT_SOLUSDT_20261029.jsonl
        --label "BASE on the newer code (6 Dec), for the STALE rerun's identity check: v1_20, 29 Oct two venues; EXPLORATORY")
echo "$(date -u +%FT%TZ) waiting for the fill-parity paper hour ($FP/done.txt)" >> $D/base29oct.status
until [ -f $FP/done.txt ] || [ -f $FP/NOT_QUIET ]; do sleep 60; done
echo "$(date -u +%FT%TZ) paper hour finished; starting BASE (load $(awk '{print $2}' /proc/loadavg))" >> $D/base29oct.status
name=base29oct; O=$D/out_$name; mkdir -p $O
(cd $D/stage/crypto_MFT_arb_platform && PYTHONPATH=src nice -n 10 /usr/bin/time -v $PY -B -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_20 $O "${ARGS29[@]}") > $D/$name.log 2> $D/$name.err &
P=$!
while kill -0 $P 2>/dev/null; do
  FREE=$(df -k ~ | awk 'NR==2{print $4}'); if [ "$FREE" -lt 4194304 ]; then echo "STOPPED: free $FREE kB < 4 GB $(date -u)" >> $D/$name.err; kill $P; fi; sleep 30
done
wait $P; RC=$?
find $O -name '*.jsonl' -size +0 -exec gzip -f {} \;
echo "rc=$RC $(date -u)" > $D/done_$name.txt
