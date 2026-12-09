#!/bin/zsh
# Owner 9 Dec ("yes put measured processing time in v1_20"): the re-measure, one change. A run wrapper, no logic. EXPLORATORY: simulated fills.
# BEFORE = v1_20 53d9761c: the d30_after / d29_after arms of ../v1_20_closable_dedupe_9dec (same arguments, so not rerun).
# AFTER  = v1_20 with timing.processing_ms, from a git archive of the commit that pins it (TREE, given). Waits for the closable re-measure to end (the Mac runs these one at a time, 8 GB).
# Usage: run.sh TREE
TREE=$1
R=/Users/vaibhav/Documents/Newproject; G=$R/out/integration/v1_20_processing_time_9dec; C=$R/out/integration/v1_20_closable_dedupe_9dec
until grep -q "all done" $C/done.txt 2>/dev/null; do sleep 60; done
REC29=$R/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42; REC30=/Users/vaibhav/cmft_rec_copy/solusdt_oct30/93e115d71676480a9bd269194e7d22b9
F30=$TREE/out/integration/c4_30oct_fullday_funding/funding_history; F29=$TREE/out/integration/sor_desk_5dec/funding_29oct
RB=$TREE/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
S100=(--size 100 --gross 500 --set margin.venues.bybit.initial_capital=25000 --set margin.venues.binance.initial_capital=25000 --hedge-min-notional 5 --dataset mar2024)
for d in 30 29; do
  [ $d = 30 ] && { REC=$REC30; DATE=2026-10-30; F=$F30; SFX=20261030; } || { REC=$REC29; DATE=2026-10-29; F=$F29; SFX=20261029; }
  O=$G/d${d}_proc
  (cd $TREE/crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -B -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_20 $O 1440 --recording $REC --date $DATE $S100 --regime-boundaries $RB \
    --funding-rates $F/funding_BINANCE_SOLUSDT_$SFX.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_$SFX.jsonl --case v120pt_d${d} --label EXPLORATORY \
    --label "v1_20 processing-time re-measure (owner 9 Dec), $DATE full day, size 100; simulated fills" > $O.log 2> $O.err)
  echo "d${d}_proc rc=$? $(date -u +%H:%M:%S)" >> $G/done.txt
done
echo "all done $(date -u)" >> $G/done.txt
