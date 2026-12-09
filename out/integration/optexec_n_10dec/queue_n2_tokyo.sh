#!/bin/bash
# N2 queue ON TOKYO (N2_PREREGISTRATION.md). A run wrapper, no logic: run_n2.sh per list line, behind a host cap of 7 replays (one slot left for the 9 Dec requeue), a 4 GB disk guard
# before each start, and each finished run gzipped in place. A finished cell (its .done) is skipped.
# Usage: queue_n2_tokyo.sh <frozen folder holding code/> <list file> [PYTHON]
D=$1; L=$2; PY=${3:-$HOME/cmft/venv/bin/python}
cd $D/code/crypto_MFT_arb_platform || exit 2
REC29=~/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42; REC30=~/data/live_sessions/solusdt/2026-10-30/93e115d71676480a9bd269194e7d22b9
F29=$D/code/out/integration/sor_desk_5dec/funding_29oct; F30=$D/code/out/integration/c4_30oct_fullday_funding/funding_history
echo "start $(date -u) load $(cut -d' ' -f1-3 /proc/loadavg) disk_free $(df -h ~ | awk 'NR==2{print $4}')" >> $D/queue.log
slots() { sleep 8; while [ "$(pgrep -fc 'batch_backtest session|run_obs')" -ge 7 ]; do sleep 30; done; }
guard() { [ "$(df -k ~ | awk 'NR==2{print $4}')" -gt 4194304 ] || { echo "STOP: free disk below 4 GB $(date -u)" >> $D/queue.log; wait; exit 3; }; }
one() { local day=$1 win=$2 kind=$3 side=$4 x=$5 h=$6; local o=$D/out_${day}_${win}_fixed_n2_${kind}_${side}_x${x}_$h
  [ -f $o.done ] && return
  if [ $day = 29 ]; then R=$REC29; F=$F29; else R=$REC30; F=$F30; fi
  bash $D/code/out/integration/optexec_n_10dec/run_n2.sh $D $day $R $F $win $kind $side $x $h $PY
  find $o -name "*.jsonl" -size +200k -exec gzip -f {} \; ; echo "$(date -u +%H:%M:%S) $o $(cat $o.done)" >> $D/queue.log; }
while read -r day win kind side x h; do
  case $day in ''|\#*) continue ;; esac
  guard; slots; one $day $win $kind $side $x $h &
done < $L
wait; date -u > $D/all.done
