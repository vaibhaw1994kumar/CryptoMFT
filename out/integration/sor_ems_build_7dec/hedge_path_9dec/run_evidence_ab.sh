#!/bin/bash
# 9 Dec (owner: "yes put measured processing time in v1_20"): the hedge path with and without the replay-only routing evidence, v1_20, 29 Oct full day, the 13c arguments
# (size 100, gross 500, 25,000 USDT per venue, hedge-min-notional 5, regime boundaries, settled funding, operations.hedge_path_timing). Both arms at once on the Mac (busy host:
# the absolute times are not 13c's idle Tokyo figures; the RATIO between the two arms is the measure). A run wrapper, no logic. Usage: run_evidence_ab.sh TREE OUTROOT
T=$1; OUT=$2; R=/Users/vaibhav/Documents/Newproject; H=$R/out/integration/sor_ems_build_7dec/hedge_path_9dec
REC=$R/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42; F=$R/out/integration/sor_desk_5dec/funding_29oct
ARGS=(--recording $REC --date 2026-10-29 --dataset mar2024 --size 100 --gross 500 --set margin.venues.bybit.initial_capital=25000 --set margin.venues.binance.initial_capital=25000
      --hedge-min-notional 5 --regime-boundaries $T/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
      --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl --set operations.hedge_path_timing=true --label EXPLORATORY)
mkdir -p $OUT; cd $T/crypto_MFT_arb_platform || exit 2
for ARM in ev noev; do
  ( [ $ARM = noev ] && export NOEV=1; PYTHONPATH=src python3.12 -B $H/noev_timing.py $PWD/src $OUT/$ARM perp_perp_maker_taker_v1_20 840 "${ARGS[@]}" --case evab_$ARM \
      --label "hedge path with/without replay-only routing evidence, arm $ARM; host wall-clock" > $OUT/$ARM.log 2> $OUT/$ARM.err; echo "rc=$? $(date -u)" > $OUT/$ARM.done ) &
done
wait; date -u > $OUT/all.done
