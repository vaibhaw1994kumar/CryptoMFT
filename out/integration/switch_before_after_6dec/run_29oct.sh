#!/bin/bash
# Switch before/after on v1_20, 29 Oct recording, arms BASE and STALE only (user 6 Dec: "start the 29 Oct BASE and STALE arms when the load on Tokyo is less"). FUND is not run: Binance's mark-price
# stream has no funding interval on 29 Oct either, so it would repeat the recd4 fallback. Same frozen stage as run_switches.sh (tags vm-switches-2026-12-06-outer 31295eb / -core 68a0ed1).
# Recording arguments = out/integration/day1/run_day.py (the 29 Oct capture e9b81728..., --date 2026-10-29, --dataset mar2024, its labels), the profile's own size. Settled funding: user 6 Dec "yes, download
# the 29 Oct funding files on the VM": funding/funding_{BINANCE,BYBIT}_SOLUSDT_20261029.jsonl (crypto_stat_arb.cli funding-history from the frozen stage, public endpoints, sha256 in funding/SHA256.txt).
# LOAD GATE: waits on the VM until the 5-min load average is <= 10.0 (8 cores; user 6 Dec "raise the gate threshold to 10", was 6.0) at two checks 5 min apart, with >= 8 GB RAM available and >= 8 GB disk free. Then both arms in parallel, nice 10, 4 GB disk guard. EXPLORATORY.
cd "$(dirname "$0")"; D=$PWD; PY=/home/ec2-user/cmft/venv/bin/python
REC=/home/ec2-user/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42
LABELS=(--label EXPLORATORY --label "recorder quality REJECTED; host clock UNKNOWN" --label "settled funding from venue history (downloaded 6 Dec)" --label "S1 table out-of-period (SOL, fitted March 2024)"
        --label "no own orders on the venues: simulated fills show mechanics only")
COMMON=(--recording $REC --date 2026-10-29 --dataset mar2024 "${LABELS[@]}"
        --funding-rates $D/funding/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $D/funding/funding_BYBIT_SOLUSDT_20261029.jsonl)
ok=0
# "./run_29oct.sh now" skips the gate (user 6 Dec, "Start them now", at load ~13).
if [ "$1" = now ]; then ok=2; echo "$(date -u +%FT%TZ) gate skipped (user: Start them now) load5=$(awk '{print $2}' /proc/loadavg)" >> $D/gate_29oct.log; fi
while [ $ok -lt 2 ]; do
  L=$(awk '{print $2}' /proc/loadavg); MEM=$(awk '/MemAvailable/{print int($2/1048576)}' /proc/meminfo); FREE=$(df -k ~ | awk 'NR==2{print int($4/1048576)}')
  if awk -v l=$L 'BEGIN{exit !(l<=10.0)}' && [ $MEM -ge 8 ] && [ $FREE -ge 8 ]; then ok=$((ok+1)); else ok=0; fi
  echo "$(date -u +%FT%TZ) load5=$L mem_avail_gb=$MEM disk_free_gb=$FREE ok=$ok" >> $D/gate_29oct.log
  [ $ok -lt 2 ] && sleep 300
done
echo "START $(date -u +%FT%TZ)" >> $D/gate_29oct.log
run() {
  name=$1; shift; O=$D/out_$name; mkdir -p $O
  (cd $D/stage/crypto_MFT_arb_platform && PYTHONPATH=src nice -n 10 /usr/bin/time -v $PY -B -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_20 $O "${COMMON[@]}" "$@" \
     --label "Switch before/after (6 Dec): v1_20 committed, 29 Oct two venues, arm $name; EXPLORATORY") > $D/$name.log 2> $D/$name.err &
  P=$!
  while kill -0 $P 2>/dev/null; do
    FREE=$(df -k ~ | awk 'NR==2{print $4}'); if [ "$FREE" -lt 4194304 ]; then echo "STOPPED: free $FREE kB < 4 GB $(date -u)" >> $D/$name.err; kill $P; fi; sleep 30
  done
  wait $P; RC=$?
  find $O -name '*.jsonl' -size +0 -exec gzip -f {} \;
  echo "rc=$RC $(date -u)" > $D/done_$name.txt
}
run 29oct_base &
run 29oct_stale --set arb.stale_quote_rule=entry_checks --case stale_quote_rule_entry_checks &
wait
touch $D/done_29oct.txt
