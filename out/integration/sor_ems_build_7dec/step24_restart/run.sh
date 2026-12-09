#!/bin/zsh
# Step 2.4 (owner 10 Dec "yes build 13a and 2.4 as proposed"): kill and restart inside a replay. A run wrapper, no logic. 29 Oct, first MIN minutes (default 60), v1_22 (TEST profile),
# one TWAP parent (USD 100k, 6 slices over 900 s, lookback 300 s, the 13a smoke's parent), simulated fills, EXPLORATORY: mechanics only, not a P&L figure.
# none                 no --restart-at (no plan store): the identity reference for `never`
# never                plan store, no kill (the uninterrupted arm)
# <point>_<N>          --restart-at <point>:N
# Usage: run.sh SRC [MIN] (SRC = a frozen copy of crypto_MFT_arb_platform/src). Three arms at a time.
SRC=$1; MIN=${2:-60}; cd /Users/vaibhav/Documents/Newproject
G=out/integration/sor_ems_build_7dec/step24_restart; F=$PWD/out/integration/sor_desk_5dec/funding_29oct
A='{"side":"buy","target_usd":100000,"purpose":"entry","duration_s":900,"lookback_s":300,"cost_band_bps":15,"hedge_ratio":-1.0,"algo":{"name":"twap","slices":6,"jitter_seed":7,"behind_ioc":true},"reserve_at_admission":true,"admission_limits":true}'
C=($MIN --size 735 --src $SRC --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl
   --set arb.max_venue_imbalance_base=8000 --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000 --set "sor.parent=$A")
arm() { local n=$1; shift; python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/$n $C "$@" --case s24_$n > $G/$n.log 2>&1; echo "$n rc=$?" >> $G/done.txt; }
arm none & arm never --restart-at never & arm before_send_3 --restart-at before_send:3 & wait
arm after_send_3 --restart-at after_send:3 & arm fill_before_hedge_3 --restart-at fill_before_hedge:3 & arm after_send_20 --restart-at after_send:20 & wait
arm fill_before_hedge_20 --restart-at fill_before_hedge:20 & arm before_send_20 --restart-at before_send:20 & wait
echo "all done $(date -u)" >> $G/done.txt
