#!/bin/bash
# Build instructions of 7 Dec, Step 13c: throughput and burst test on the PINNED v1_20, with each new record switch alone and all on, one replay at a time on an IDLE host.
# A run wrapper, no logic. Each arm replays the whole 29 Oct recording (14 h) back to back through run_burst_timing.py, which keeps the host's wall-clock stage times
# (feed_to_strategy, strategy_eval, route_decision: count, p50, p99, p99.9, max) and the multiple of the busiest recorded second this host keeps up with.
# Arms: base (v1_20 as pinned) | fbc (execution.hedge.full_book_cost record, Step 3) | est (execution.hedge.cost_estimate record with the 29 Oct 5 ms table, Step 5) |
#       plan (execution.hedge.plan_choice shadow with the Step 8a plan, Step 7) | all (the three together). The added cost of a switch = its arm minus base.
# 8 Dec (audit gap, batch 6): every arm sets operations.hedge_path_timing (record only), so the hedge path is a timed stage: hedge_fill_to_submit_ns, the host time from a maker
# fill's hedge chain opening to its first hedge send in the same event (the plan's "added delay from fill to hedge, under 1 ms median and 5 ms p99"). A switch's cost on the
# hedge path = its arm's stage minus base's. (Before batch 6 the StageTimer had no hedge-path stage; the 7 Dec base run is therefore throughput only.) Size = the Step 6 clip (100 SOL, 500 gross, 25,000 USDT per venue): at 1 SOL there are too few
# hedges for the three hedge switches to cost anything measurable.
# Refuses to start a replay while the host's 1-minute load is above IDLE_LOAD (default 1.5): a busy host's times are not valid.
# Usage: run_step13c.sh <code dir holding crypto_MFT_arb_platform and out> <out root> <recording> [PYTHON]   (all arms; a sequential queue)
C=$1; OUT=$2; REC=$3; PY=${4:-python3.12}; IDLE=${IDLE_LOAD:-1.5}; MIN=${MIN:-840}      # MIN: a dry run of a few minutes
RB=$C/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
TSHA=4e3baf5f579d626fb8d0f40555463234f7f8f9a5abb0b2cb7b5d0fec997ba84d
TABLE="{\"path\":\"config/arrival_cost_table_2026-10-29_5ms.json\",\"sha256\":\"$TSHA\"}"
PLAN='{"caps_bps":[2,5,15],"chunks":[1,2],"chunk_interval_s":0.5,"deadline_s":2.0,"weights":{"tail":1.0,"residual":1.0,"deadline":1.0,"label":"ASSUMED 7 Dec 2026, owner: not fitted"}}'
F=$C/out/integration/sor_desk_5dec/funding_29oct
BASE=(--recording $REC --date 2026-10-29 --dataset mar2024 --size 100 --gross 500 --set margin.venues.bybit.initial_capital=25000 --set margin.venues.binance.initial_capital=25000 --hedge-min-notional 5 --regime-boundaries $RB
      --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl --set operations.hedge_path_timing=true)
FBC=(--set execution.hedge.full_book_cost=record)
EST=(--set execution.hedge.cost_estimate=record --set venue_state.ofi_window_s=1 --set "execution.hedge.cost_table=$TABLE")
PLN=(--set execution.hedge.plan_choice=shadow --set "execution.hedge.plan=$PLAN")
mkdir -p $OUT; cd $C/crypto_MFT_arb_platform || exit 2
for ARM in base fbc est plan all; do
  case $ARM in base) X=(--case step13c_base) ;; fbc) X=("${FBC[@]}" --case step13c_fbc) ;; est) X=("${EST[@]}" --case step13c_est) ;; plan) X=("${PLN[@]}" --case step13c_plan) ;;
               all) X=("${FBC[@]}" "${EST[@]}" "${PLN[@]}" --case step13c_all) ;; esac
  while [ "$(awk '{print ($1 > '"$IDLE"')}' /proc/loadavg 2>/dev/null || sysctl -n vm.loadavg | awk '{print ($2 > '"$IDLE"')}')" = 1 ]; do sleep 60; done
  echo "$ARM start $(date -u) load $(cat /proc/loadavg 2>/dev/null || sysctl -n vm.loadavg)" >> $OUT/queue.log
  PYTHONPATH=src $PY -B $C/out/integration/sor_ems_build_7dec/step13c/run_burst_timing.py $PWD/src $OUT/$ARM perp_perp_maker_taker_v1_20 $MIN "${BASE[@]}" "${X[@]}" \
    --label EXPLORATORY --label "Step 13c burst timing, arm $ARM; 100 SOL clip; host wall-clock times; throughput only" > $OUT/$ARM.log 2> $OUT/$ARM.err
  echo "rc=$? $(date -u)" > $OUT/$ARM.done
done
date -u > $OUT/all.done
