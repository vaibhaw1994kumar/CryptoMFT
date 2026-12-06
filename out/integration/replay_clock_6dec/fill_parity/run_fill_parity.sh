#!/bin/bash
# Fill parity (order 6 Dec "REPLAY CLOCK: MEASURE BEFORE DECIDING" step 5; user 6 Dec: "Start the fill-parity paper hour after funding reruns"). Frozen code in stage/ (HEADS.txt, sha256 checked).
# 1) wait until both funding-rerun arms (~/cmft_sor_funding_20261206T062102) have done.txt; 2) wait for a QUIET host: 1-min load < 3.0 on 3 checks 60 s apart (give up after 6 h: NOT_QUIET, nothing run);
# 3) batch_backtest parity perp_perp_maker_taker_v1_20 --minutes 60 (live PUBLIC feeds, queue simulator, no key, no order to any venue; it also replays its own recording as profiled);
# 4) step11_paper_clock.py --profile v1_20 --rpi-from-profile: the replay on paper's processing times with paper's settings, fills matched within 1 s on venue, side, quantity and price.
# Disk guard: stops below 4 GB free. Never ~/cmft or the recorders. EXPLORATORY.
cd "$(dirname "$0")"; D=$PWD; PY=/home/ec2-user/cmft/venv/bin/python; F=/home/ec2-user/cmft_sor_funding_20261206T062102
log() { echo "$(date -u +%FT%TZ) $*" >> $D/status.txt; }
# --now (user 6 Dec "accelerate, start the paper hour without waiting"): skip steps 1-2; the load is kept in host_at_start.txt and load_during.txt.
NOW=0; [ "$1" = "--now" ] && NOW=1
if [ $NOW = 1 ]; then log "--now: starting without waiting for the funding reruns or a quiet host (load $(awk '{print $1}' /proc/loadavg))"; else
log "waiting for the funding reruns"
until [ -f $F/out_dyn_cap/done.txt ] && [ -f $F/out_split_cap/done.txt ]; do sleep 300; done
log "funding reruns done; waiting for a quiet host"
fi
T0=$(date +%s); quiet=0; [ $NOW = 1 ] && quiet=3
while [ $quiet -lt 3 ]; do
  L=$(awk '{print $1}' /proc/loadavg)
  if awk "BEGIN{exit !($L < 3.0)}"; then quiet=$((quiet+1)); else quiet=0; fi
  if [ $(( $(date +%s) - T0 )) -gt 21600 ]; then log "NOT_QUIET after 6 h (load $L); nothing run"; touch $D/NOT_QUIET; exit 3; fi
  sleep 60
done
{ date -u; uptime; nproc; df -h ~ | tail -1; ps -eo pid,etime,%cpu,comm --sort=-%cpu | head -8; } > $D/host_at_start.txt
log "starting the paper hour"
DATE=$(date -u +%F)
(cd $D/stage/crypto_MFT_arb_platform && PYTHONPATH=src $PY -B -m new_backtest.batch_backtest parity perp_perp_maker_taker_v1_20 $D/run --minutes 60) > $D/parity.out 2>&1 &
P=$!
while kill -0 $P 2>/dev/null; do
  FREE=$(df -k ~ | awk 'NR==2{print $4}'); if [ "$FREE" -lt 4194304 ]; then log "STOPPED: free $FREE kB < 4 GB"; kill $P; fi
  uptime >> $D/load_during.txt; sleep 60
done
wait $P; RC=$?; log "parity rc=$RC"
{ date -u; uptime; df -h ~ | tail -1; } > $D/host_at_end.txt
(cd $D/stage/crypto_MFT_arb_platform && PYTHONPATH=src $PY -B $D/stage/tools/step11_paper_clock.py $D/run $DATE $D/run --profile perp_perp_maker_taker_v1_20 --rpi-from-profile) > $D/step11.out 2>&1
log "step11 rc=$?"
touch $D/done.txt
