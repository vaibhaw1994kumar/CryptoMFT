#!/bin/bash
# Build instructions of 7 Dec, Step 6 (held-out days; run on the Tokyo host because the Singapore host cannot be reached): replay a HELD-OUT day with the hedge-cost estimate in record mode
# and the arrival-cost table fitted on 29 Oct from that day's recorded books (config/arrival_cost_table_2026-10-29_5ms.json, in the frozen archive; its sha256 is checked at load).
# The lifecycle report of the run then carries the calibration block: coverage of p50, p75 and p95 by venue, size band and regime, and pass / fail / insufficient per cell.
# A run wrapper, no logic. Runs the frozen archive of the PUSHED commits in $W/code (heads in $W/heads.txt, sha256 checked by launch6.sh). Leaves ~/cmft and the recorder folders untouched.
# Usage: W=<frozen folder> F3=<folder with the 3 Dec funding files> [TAB=<table tag> TSHA=<its sha256>] run_step6.sh DAY RUN [MINUTES]
#   TAB names config/arrival_cost_table_2026-10-29_<TAB>.json (default 5ms, the first table); another table writes out_<DAY>_<RUN>_<TAB>. TSHA pins it (checked by the loader).
#   DAY  30 (two venues, v1_20) | 3v (the three-venue 3 Dec recording, v1_21 TEST profile, three venues by overrides, hedge map BYBIT->BINANCE)
#   RUN  r1 | r2 (the same run again: the decision hashes must be equal)
# Size: the 6 Dec size sweep's 100 SOL clip (500 SOL gross, 25,000 USDT per venue), because at 1 SOL a day has too few hedges to say anything. Record only: the estimate changes no decision.
# The 3 Dec day is 35 days after the fit day: its predictions carry the confidence "stale" (limit 30 days, ASSUMED 7 Dec). Nothing is adjusted. EXPLORATORY: simulated fills.
DAY=$1; RUN=$2; MIN=${3:-1440}; W=${W:?}; PY=~/cmft/venv/bin/python; C=$W/code
TAB=${TAB:-5ms}; TSHA=${TSHA:-4e3baf5f579d626fb8d0f40555463234f7f8f9a5abb0b2cb7b5d0fec997ba84d}; SUF=; [ "$TAB" = 5ms ] || SUF=_$TAB
TABLE="{\"path\":\"config/arrival_cost_table_2026-10-29_$TAB.json\",\"sha256\":\"$TSHA\"}"
SIZE=(--size 100 --gross 500 --set margin.venues.bybit.initial_capital=25000 --set margin.venues.binance.initial_capital=25000 --hedge-min-notional 5)
EST=(--regime-boundaries $C/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json --set execution.hedge.cost_estimate=record --set venue_state.ofi_window_s=1
     --set "execution.hedge.cost_table=$TABLE")
case $DAY in
  30) REC=~/data/live_sessions/solusdt/2026-10-30/93e115d71676480a9bd269194e7d22b9; DATE=2026-10-30; F=$C/out/integration/c4_30oct_fullday_funding/funding_history; P=perp_perp_maker_taker_v1_20
      X=(--dataset mar2024 --funding-rates $F/funding_BINANCE_SOLUSDT_20261030.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261030.jsonl) ;;
  3v) REC=~/cmft_okx_rec_20261202c/rec3v; DATE=2026-12-03; F=${F3:?}; P=perp_perp_maker_taker_v1_21
      X=(--dataset none --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --recording-quality --set 'venues=["bybit","binance","okx"]' --set fee_presets.okx=okx_perp_regular --set oms.book_gate_rule=valid_pair
         --set 'execution.routing={"mode":"shadow","hedge_venue_of":{"BYBIT":"BINANCE"}}'
         --funding-rates $F/funding_BINANCE_SOLUSDT_20261203.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261203.jsonl --funding-rates $F/okx_SOL-USDT-SWAP_funding.jsonl --funding-rates $F/okx_SOL-USDT-SWAP_funding_3dec.jsonl) ;;
  *) echo "unknown day"; exit 2 ;;
esac
case $RUN in r1|r2) ;; *) echo "unknown run"; exit 2 ;; esac
test -d "$REC" || { echo "recording missing: $REC"; exit 2; }
O=$W/out_${DAY}_$RUN$SUF; [ "$MIN" = 1440 ] || O=$W/dry_${DAY}_$RUN$SUF
cd $C/crypto_MFT_arb_platform || exit 2
PYTHONPATH=src nice -n 10 $PY -B -m new_backtest.batch_backtest session $P $O $MIN --recording $REC --date $DATE "${X[@]}" "${SIZE[@]}" "${EST[@]}" --case step6_heldout_$DAY \
  --label EXPLORATORY --label "Step 6 held-out day (build instructions of 7 Dec), day $DATE, 100 SOL clip, arrival-cost table of 29 Oct ($TAB), run $RUN; simulated fills" > $O.log 2> $O.err &
PID=$!; echo $PID > $O.pid
while kill -0 $PID 2>/dev/null; do
  FREE=$(df -k ~ | awk 'NR==2{print $4}'); AVAIL=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)
  if [ "$FREE" -lt 4194304 ]; then echo "STOPPED: free disk $FREE kB < 4 GB $(date -u)" >> $O.err; kill $PID; fi
  if [ "$AVAIL" -lt 3072 ]; then echo "STOPPED: MemAvailable $AVAIL MB < 3072 $(date -u)" >> $O.err; kill $PID; fi
  sleep 20
done
wait $PID; echo "rc=$? $(date -u)" > $O.done
