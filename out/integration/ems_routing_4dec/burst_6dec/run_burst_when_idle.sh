#!/bin/bash
# Owner 6 Dec ("10,000 events/s is not a hard target; re-measure on an idle host"): the load test on Tokyo (production host) once it is idle: 1-minute load < 1.0 at three checks 60 s apart.
# Gives up after 24 h (writes NOT_IDLE). Same input as the Mac run (recd4 first 6 parts), 20 passes, no nice. Usage: D=<folder> run_burst_when_idle.sh
W=${D:?}; PY=~/cmft/venv/bin/python; REC=~/cmft_okx_rec_derivs_20261203/recd4; ok=0
for i in $(seq 1 1440); do
  L=$(cut -d' ' -f1 /proc/loadavg)
  if awk "BEGIN{exit !($L < 1.0)}"; then ok=$((ok+1)); else ok=0; fi
  [ $ok -ge 3 ] && break
  sleep 60
done
if [ $ok -lt 3 ]; then echo "NOT_IDLE $(date -u) load $(cat /proc/loadavg)" > $W/burst.done; exit 0; fi
echo "start $(date -u) load $(cat /proc/loadavg) nproc $(nproc)" > $W/burst_start.txt
cd $W/code/crypto_MFT_arb_platform || exit 2
for v in BYBIT BINANCE; do
  PYTHONPATH=src $PY -B scripts/load_test.py --capture $REC --max-parts 6 --config config/perp_research.json --instrument-rules config/instrument_rules_solusdt_perp.json --venue $v --passes 20 --output $W/tokyo_$v.json > /dev/null 2> $W/tokyo_$v.err
  echo "$v rc=$? $(date -u) load $(cat /proc/loadavg)" >> $W/burst_start.txt
done
echo "done $(date -u)" > $W/burst.done
