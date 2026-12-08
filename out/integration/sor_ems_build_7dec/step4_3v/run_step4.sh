#!/bin/bash
# Build instructions of 7 Dec, Step 4: the three-venue day (rec3v, 3 Dec) on v1_21 with execution.hedge.full_book_cost=record, run twice (r1, r2) for identical decision hashes.
# Run on the Tokyo host because the Singapore host could not be reached from the build machine (its key is not loaded); the instructions let one VM take the other's job.
# A run wrapper, no logic. Uses the frozen archive of the PUSHED commits in $W/code (heads in $W/heads.txt). Reads the recording and the funding files in place; writes only to $W.
# Three venues by overrides, as the 7 Dec benchmark run: map BYBIT->BINANCE, routing shadow; OKX fee and latency ASSUMED. EXPLORATORY: simulated fills, mechanics only.
# Usage: W=<frozen folder> F=<folder with the 3 Dec funding files> run_step4.sh r1|r2
# 8 Dec (audit gap 4: "1 SOL only"): optional SIZE = the clip in SOL; the gross per venue is set to 5 x SIZE (as run_day.py's default) and the folder gets _s<SIZE>. Absent = the 7 Dec run.
ARM=$1; W=${W:?}; F=${F:?}; PY=~/cmft/venv/bin/python
FUND=(--funding-rates $F/funding_BINANCE_SOLUSDT_20261203.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261203.jsonl --funding-rates $F/okx_SOL-USDT-SWAP_funding.jsonl --funding-rates $F/okx_SOL-USDT-SWAP_funding_3dec.jsonl)
O=$W/out_step4_$ARM${SIZE:+_s$SIZE}
SZ=(); [ -n "$SIZE" ] && SZ=(--size $SIZE --set arb.max_venue_imbalance_base=$(( SIZE * 5 )))
cd $W/code/crypto_MFT_arb_platform || exit 2
PYTHONPATH=src nice -n 10 $PY -B -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_21 $O 1440 --recording ~/cmft_okx_rec_20261202c/rec3v --date 2026-12-03 --dataset none \
  --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --recording-quality --set 'venues=["bybit","binance","okx"]' --set fee_presets.okx=okx_perp_regular --set oms.book_gate_rule=valid_pair \
  --set 'execution.routing={"mode":"shadow","hedge_venue_of":{"BYBIT":"BINANCE"}}' --set execution.hedge.full_book_cost=record --case step4_full_book_cost_three_venues${SIZE:+_s$SIZE} "${SZ[@]}" "${FUND[@]}" \
  --label EXPLORATORY --label "Step 4 (build instructions of 7 Dec): v1_21, three venues by overrides, full_book_cost record, rec3v 3 Dec, run $ARM; OKX fee and latency ASSUMED" > $O.log 2> $O.err &
P=$!; echo $P > $O.pid
while kill -0 $P 2>/dev/null; do
  FREE=$(df -k ~ | awk 'NR==2{print $4}')
  if [ "$FREE" -lt 4194304 ]; then echo "STOPPED: free $FREE kB < 4 GB $(date -u)" >> $O.err; kill $P; fi
  sleep 20
done
wait $P; echo "rc=$? $(date -u)" > $O.done
