#!/bin/bash
# STALE rerun with the stale_quote_rule summary fix (user 6 Dec: "rerun the STALE arms on the VM with the fix"). Frozen pushed tags vm-stale-rerun-2026-12-06-outer (305a8bc) / -core (2645af8),
# git archive, sha256 checked (MANIFEST.sha256). Never ~/cmft, the recorders or other sessions' folders. Funding files copied from ~/cmft_switch_20261206T071326/funding (sha256 in funding/SHA256.txt).
# Two arms in parallel, nice 10, 4 GB free-disk guard: recd4 STALE (arguments = run_switches.sh) and 29 Oct STALE (arguments = run_29oct.sh). No BASE: the heads differ from the first run (31295eb / 68a0ed1),
# so the rerun is first compared with the first STALE run; if any decision differs, a BASE on these heads is needed before the arms can be compared. EXPLORATORY.
cd "$(dirname "$0")"; D=$PWD; PY=/home/ec2-user/cmft/venv/bin/python
REC3=/home/ec2-user/cmft_okx_rec_derivs_20261203/recd4
REC29=/home/ec2-user/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42
ARGS3=(--recording $REC3 --date 2026-12-03 --dataset none --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --recording-quality
       --funding-rates $D/funding/funding_BINANCE_SOLUSDT_20261203.jsonl --funding-rates $D/funding/funding_BYBIT_SOLUSDT_20261203.jsonl
       --label "STALE rerun (6 Dec) with the summary fix: v1_20, recd4 3 Dec two venues, settled funding; EXPLORATORY")
ARGS29=(--recording $REC29 --date 2026-10-29 --dataset mar2024 --label EXPLORATORY --label "recorder quality REJECTED; host clock UNKNOWN" --label "settled funding from venue history (downloaded 6 Dec)"
        --label "S1 table out-of-period (SOL, fitted March 2024)" --label "no own orders on the venues: simulated fills show mechanics only"
        --funding-rates $D/funding/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $D/funding/funding_BYBIT_SOLUSDT_20261029.jsonl
        --label "STALE rerun (6 Dec) with the summary fix: v1_20, 29 Oct two venues; EXPLORATORY")
STALE=(--set arb.stale_quote_rule=entry_checks --case stale_quote_rule_entry_checks)
run() {
  name=$1; shift; O=$D/out_$name; mkdir -p $O
  (cd $D/stage/crypto_MFT_arb_platform && PYTHONPATH=src nice -n 10 /usr/bin/time -v $PY -B -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_20 $O "$@") > $D/$name.log 2> $D/$name.err &
  P=$!
  while kill -0 $P 2>/dev/null; do
    FREE=$(df -k ~ | awk 'NR==2{print $4}'); if [ "$FREE" -lt 4194304 ]; then echo "STOPPED: free $FREE kB < 4 GB $(date -u)" >> $D/$name.err; kill $P; fi; sleep 30
  done
  wait $P; RC=$?
  find $O -name '*.jsonl' -size +0 -exec gzip -f {} \;
  echo "rc=$RC $(date -u)" > $D/done_$name.txt
}
run stale3dec "${ARGS3[@]}" "${STALE[@]}" &
run stale29oct "${ARGS29[@]}" "${STALE[@]}" &
wait
touch $D/done.txt
