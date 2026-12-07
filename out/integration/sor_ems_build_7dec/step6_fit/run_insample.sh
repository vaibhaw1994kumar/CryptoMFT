#!/bin/bash
# Step 6, the IN-SAMPLE check on the Mac: the fit day itself (29 Oct, whole recording) replayed with execution.hedge.cost_estimate=record and the table fitted from that day's books.
# It shows that the table, the estimate and the calibration block work end to end on real hedges. It is NOT the acceptance test: the acceptance test is the held-out days (step6_tokyo).
# v1_20 at the size of the 6 Dec size sweep (100 SOL clip, 500 SOL gross, 25,000 USDT per venue: at 1 SOL this day has too few hedges). EXPLORATORY: simulated fills.
# Usage: [TAB=<table tag> TSHA=<its sha256>] run_insample.sh <frozen tree: git archive of the commit, with the table in its config/> . A run wrapper, no logic.
# TAB names config/arrival_cost_table_2026-10-29_<TAB>.json (default 5ms, the first table); another table writes insample_29oct_<TAB>. TSHA pins it (checked by the loader).
T=$1; R=/Users/vaibhav/Documents/Newproject; F=$R/out/integration/sor_desk_5dec/funding_29oct; O=$R/out/integration/sor_ems_build_7dec/step6_fit/insample_29oct
TAB=${TAB:-5ms}; TSHA=${TSHA:-4e3baf5f579d626fb8d0f40555463234f7f8f9a5abb0b2cb7b5d0fec997ba84d}; [ "$TAB" = 5ms ] || O=${O}_$TAB
REC=$R/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42
cd $T/crypto_MFT_arb_platform || exit 2
PYTHONPATH=src python3.12 -B -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_20 $O 1440 --recording $REC --date 2026-10-29 --dataset mar2024 \
  --size 100 --gross 500 --set margin.venues.bybit.initial_capital=25000 --set margin.venues.binance.initial_capital=25000 --hedge-min-notional 5 \
  --regime-boundaries config/regime_boundaries_day1_2026-10-29_insample.json --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl \
  --set execution.hedge.cost_estimate=record --set venue_state.ofi_window_s=1 \
  --set "execution.hedge.cost_table={\"path\":\"config/arrival_cost_table_2026-10-29_$TAB.json\",\"sha256\":\"$TSHA\"}" \
  --case step6_insample_29oct --label EXPLORATORY --label "Step 6 in-sample check (build instructions of 7 Dec): 29 Oct, v1_20 at 100 SOL, arrival-cost table $TAB of the same day; simulated fills" > $O.log 2> $O.err
echo "rc=$? $(date -u)" > $O.done
