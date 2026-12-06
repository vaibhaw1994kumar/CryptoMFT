#!/bin/bash
# Replay clock before/after on recd4 (order 6 Dec "REPLAY CLOCK: MEASURE BEFORE DECIDING" step 4; user: "Yes, on recd4"). Frozen committed heads (stage/HEADS.txt), sha256 checked. Never ~/cmft or the recorders.
# v1_20 as committed, the 4 Dec step 7 arguments (two venues, dataset none, recording quality report); clock_off = as profiled, clock_on = --set session_monotonic_clock=true. Both in parallel, nice 10. EXPLORATORY.
cd "$(dirname "$0")"; D=$PWD; PY=/home/ec2-user/cmft/venv/bin/python; REC=/home/ec2-user/cmft_okx_rec_derivs_20261203/recd4
COMMON=(--recording $REC --date 2026-12-03 --dataset none --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --recording-quality)
run() {
  name=$1; shift; O=$D/out_$name; mkdir -p $O
  (cd $D/stage/crypto_MFT_arb_platform && PYTHONPATH=src nice -n 10 /usr/bin/time -v $PY -B -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_20 $O "${COMMON[@]}" "$@" \
     --label "Replay clock before/after (6 Dec): v1_20 committed, recd4 3 Dec two venues, arm $name; EXPLORATORY") > $D/$name.log 2> $D/$name.err &
  P=$!
  while kill -0 $P 2>/dev/null; do
    FREE=$(df -k ~ | awk 'NR==2{print $4}'); if [ "$FREE" -lt 4194304 ]; then echo "STOPPED: free $FREE kB < 4 GB $(date -u)" >> $D/$name.err; kill $P; fi; sleep 30
  done
  wait $P; RC=$?
  find $O -name '*.jsonl' -size +0 -exec gzip -f {} \;
  echo "rc=$RC $(date -u)" > $D/done_$name.txt
}
run clock_off & run clock_on --set session_monotonic_clock=true --case monotonic_clock_on & wait
touch $D/done.txt
