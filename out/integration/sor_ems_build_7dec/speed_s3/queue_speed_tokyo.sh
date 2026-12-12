#!/bin/bash
# Optimal-execution note of 8 Dec, S2 and S3 on the 3 Dec windows (the three-venue recording, Bybit and Binance kept), Tokyo. A run wrapper, no logic: speed_s3/run_speed.sh per list line,
# behind the host cap of 8 replays. Each finished run is gzipped in place. ETA0 / SIGMA0 = the 29 Oct w1 S1 shadow medians (S3_PREREGISTRATION.md). EXPLORATORY, simulated fills.
# 8 Dec: committed form of the VM queue of 03:38 UTC (stopped at 07:50 UTC by the S3 ahead-check finding; see the pre-registration's dated note); the run list is now a file.
# Usage (on the VM): queue_speed_tokyo.sh <frozen folder holding code/> <list file: WINDOW ARM per line> <3 Dec recording> <funding dir> [PYTHON]
# 12 Dec (five days): DAY, SLOTS and GUARD_KB from the environment; absent = 03, 8 replays, 4 GB, as before.
DAY=${DAY:-03}; SLOTS=${SLOTS:-8}; GUARD_KB=${GUARD_KB:-4194304}
D=$1; L=$2; REC=$3; F=$4; PY=${5:-$HOME/cmft/venv/bin/python}
cd $D/code/crypto_MFT_arb_platform || exit 2
export ETA0=0.0009567 SIGMA0=0.0041384
echo "start $(date -u) load $(cut -d' ' -f1-3 /proc/loadavg) mem_avail_mb $(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo) disk_free $(df -h ~ | awk 'NR==2{print $4}')" >> $D/queue.log
slots() { sleep 8; while [ "$(pgrep -fc 'batch_backtest session|run_obs')" -ge $SLOTS ]; do sleep 30; done; }
guard() { [ "$(df -k ~ | awk 'NR==2{print $4}')" -gt $GUARD_KB ] || { echo "STOP: free disk below $GUARD_KB KB $(date -u)" >> $D/queue.log; wait; exit 3; }; }
one() { local win=$1 arm=$2 o=$D/out_${DAY}_${1}_fixed_$2
  [ -f $o.done ] && return
  bash $D/code/out/integration/sor_ems_build_7dec/speed_s3/run_speed.sh $D $DAY $REC $F $win $arm $PY
  find $o -name "*.jsonl" -size +200k -exec gzip -f {} \; ; echo "$(date -u +%H:%M:%S) $o $(cat $o.done)" >> $D/queue.log; }
while read -r win arm; do
  case $win in ''|\#*) continue ;; esac
  guard; slots; one $win $arm &
done < $L
wait; date -u > $D/all.done
