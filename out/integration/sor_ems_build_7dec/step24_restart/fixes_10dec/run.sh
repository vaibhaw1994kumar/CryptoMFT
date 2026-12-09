#!/bin/zsh
# Restart fixes (owner 10 Dec "fix the three restart defects"; findings 2 and 3, each behind its own switch): the Step 2.4 arms again, with BOTH switches set by --set
# (oms.restart_adopt_resting_orders=true, oms.restart_never_placed_after_s=2, the report timeout). A run wrapper, no logic. Same arguments as ../run.sh (29 Oct, first MIN minutes,
# v1_22 TEST profile, one TWAP parent USD 100k, 6 slices over 900 s, lookback 300 s; simulated fills; EXPLORATORY: mechanics only, not a P&L figure), but ONE arm at a time (Mac, 8 GB)
# and into this folder. Finding 1 (the parent restarts from zero) is NOT fixed here (handed to another session by the owner's choice): SOL bought above 997.4 is still expected.
# Usage: run.sh SRC [MIN]   (SRC = a frozen copy of crypto_MFT_arb_platform/src)
SRC=$1; MIN=${2:-60}; cd /Users/vaibhav/Documents/Newproject
G=out/integration/sor_ems_build_7dec/step24_restart/fixes_10dec; F=$PWD/out/integration/sor_desk_5dec/funding_29oct
A='{"side":"buy","target_usd":100000,"purpose":"entry","duration_s":900,"lookback_s":300,"cost_band_bps":15,"hedge_ratio":-1.0,"algo":{"name":"twap","slices":6,"jitter_seed":7,"behind_ioc":true},"reserve_at_admission":true,"admission_limits":true}'
C=($MIN --size 735 --src $SRC --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl
   --set arb.max_venue_imbalance_base=8000 --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000 --set "sor.parent=$A"
   --set oms.restart_adopt_resting_orders=true --set oms.restart_never_placed_after_s=2)
arm() { local n=$1; shift; grep -q "^$n rc=0" $G/done.txt 2>/dev/null && return; python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/$n $C "$@" --case s24fix_$n > $G/$n.log 2>&1; echo "$n rc=$? $(date -u +%H:%M:%S)" >> $G/done.txt; }
arm before_send_3 --restart-at before_send:3
arm after_send_3 --restart-at after_send:3
arm fill_before_hedge_3 --restart-at fill_before_hedge:3
arm fill_before_hedge_20 --restart-at fill_before_hedge:20
arm never --restart-at never
echo "all done $(date -u)" >> $G/done.txt
