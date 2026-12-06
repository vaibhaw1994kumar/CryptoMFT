#!/bin/bash
# Switch before/after on v1_20 (order 6 Dec, owner "both"). Frozen pushed tags vm-switches-2026-12-06-outer (31295eb) / -core (68a0ed1), git archive, sha256 checked (MANIFEST.sha256).
# Never ~/cmft, the recorders or other sessions' folders. Settled funding files copied into this folder (funding/, sha256 in funding/SHA256.txt).
# Arms: BASE (v1_20 as committed), STALE (+ arb.stale_quote_rule=entry_checks), FUND (+ arb.funding_horizon=settlements, arb.planned_holding_s=28800 = v1_20's own 8 h, required by the start check).
# Same arguments as the replay-clock run (run_clock.sh, outer 9e9ee47) plus --funding-rates. All three in parallel, nice 10, 4 GB free-disk guard. EXPLORATORY.
cd "$(dirname "$0")"; D=$PWD; PY=/home/ec2-user/cmft/venv/bin/python; REC=/home/ec2-user/cmft_okx_rec_derivs_20261203/recd4
COMMON=(--recording $REC --date 2026-12-03 --dataset none --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --recording-quality
        --funding-rates $D/funding/funding_BINANCE_SOLUSDT_20261203.jsonl --funding-rates $D/funding/funding_BYBIT_SOLUSDT_20261203.jsonl)
run() {
  name=$1; shift; O=$D/out_$name; mkdir -p $O
  (cd $D/stage/crypto_MFT_arb_platform && PYTHONPATH=src nice -n 10 /usr/bin/time -v $PY -B -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_20 $O "${COMMON[@]}" "$@" \
     --label "Switch before/after (6 Dec): v1_20 committed, recd4 3 Dec two venues, settled funding, arm $name; EXPLORATORY") > $D/$name.log 2> $D/$name.err &
  P=$!
  while kill -0 $P 2>/dev/null; do
    FREE=$(df -k ~ | awk 'NR==2{print $4}'); if [ "$FREE" -lt 4194304 ]; then echo "STOPPED: free $FREE kB < 4 GB $(date -u)" >> $D/$name.err; kill $P; fi; sleep 30
  done
  wait $P; RC=$?
  find $O -name '*.jsonl' -size +0 -exec gzip -f {} \;
  echo "rc=$RC $(date -u)" > $D/done_$name.txt
}
run base &
run stale --set arb.stale_quote_rule=entry_checks --case stale_quote_rule_entry_checks &
run fund --set arb.funding_horizon=settlements --set arb.planned_holding_s=28800 --case funding_horizon_settlements &
wait
touch $D/done.txt
