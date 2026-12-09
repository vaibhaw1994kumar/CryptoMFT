#!/bin/zsh
# 2.4 fix 1 (owner 10 Dec: "Resume the parent"): the step24_restart arms again with sor.resume_after_restart true. A run wrapper, no logic. 29 Oct, first MIN minutes (default 60),
# v1_22 (TEST profile), the same TWAP parent (USD 100k, 6 slices over 900 s, lookback 300 s), simulated fills, EXPLORATORY: mechanics only, not a P&L figure.
# never_off   plan store, no kill, switch off (the identity reference against step24_restart/never)
# never_on    plan store, no kill, switch on (must equal never_off)
# <point>_<N> --restart-at <point>:N, switch on (the parent must end at its target, not above)
# Usage: run.sh SRC [MIN] [all_on] (SRC = a frozen copy of crypto_MFT_arb_platform/src with profiles/ and config/ beside it). Three arms at a time.
# all_on (after the rebase onto core 25015f2): the switch-on arms also set restart fixes 2 and 3 (oms.restart_adopt_resting_orders, oms.restart_never_placed_after_s 2), output in all_on/;
# never_off there has all three off.
SRC=$1; MIN=${2:-60}; MODE=${3:-}; cd /Users/vaibhav/Documents/Newproject
G=out/integration/sor_ems_build_7dec/step24_resume${MODE:+/$MODE}; mkdir -p $G; F=$PWD/out/integration/sor_desk_5dec/funding_29oct
A='{"side":"buy","target_usd":100000,"purpose":"entry","duration_s":900,"lookback_s":300,"cost_band_bps":15,"hedge_ratio":-1.0,"algo":{"name":"twap","slices":6,"jitter_seed":7,"behind_ioc":true},"reserve_at_admission":true,"admission_limits":true}'
C=($MIN --size 735 --src $SRC --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl
   --set arb.max_venue_imbalance_base=8000 --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000 --set "sor.parent=$A")
arm() { local n=$1; shift; python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/$n $C "$@" --case s24r_$n > $G/$n.log 2>&1; echo "$n rc=$? $(date -u +%H:%M:%S)" >> $G/done.txt; }
ON=(--set sor.resume_after_restart=true)
[ "$MODE" = all_on ] && ON+=(--set oms.restart_adopt_resting_orders=true --set oms.restart_never_placed_after_s=2)
arm never_off --restart-at never & arm never_on --restart-at never $ON & arm after_send_3 --restart-at after_send:3 $ON & wait
arm fill_before_hedge_3 --restart-at fill_before_hedge:3 $ON & arm fill_before_hedge_20 --restart-at fill_before_hedge:20 $ON & arm before_send_3 --restart-at before_send:3 $ON & wait
echo "all done $(date -u)" >> $G/done.txt
