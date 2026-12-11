#!/bin/bash
# Optimal-execution order of 11 Dec: smoke runs of the two new switches. A run wrapper, no logic.
# v1_22 (TEST profile), the 29 Oct recording, the first 20 minutes, --dataset mar2024, --size 1, the 29 Oct funding files. All values ASSUMED (11 Dec, not fitted). EXPLORATORY, simulated fills.
# The strategy alone sends almost nothing on this recording (the v1_18 3 h baseline has one order), so every arm works a small TWAP parent (USD 25000, above the 20,000 business minimum of an entry parent; buy, 5 slices, opens 2 min in, works 10 min):
#   hedge_* arms: a hedged parent (hedge_ratio -1, Bybit maker, Binance hedge), whose children's hedges go through the OMS hedge path; one_leg* arms: a one-leg parent on Bybit.
# The run goes through the committed observer wrapper out/integration/sor_desk_5dec/tokyo_part9/run_obs_ems.py (batch_backtest session unchanged; it appends the PARENT_*, PLAN_CLOSED and
#   OBS_KEEP_EXTRA ledger rows to routing_events.jsonl).
# Usage: run_smoke.sh ARM   ARM = hedge_off | hedge_shadow | hedge_enforce | hedge_shadow_t60 | hedge_enforce_t60 | one_leg | one_leg_breaker_wide (diagnostic) | one_leg_room (diagnostic) | one_leg_complete (diagnostic) | one_leg_adaptive
# Run from Newproject/ (the script runs from crypto_MFT_arb_platform/: Newproject/new_backtest/ is an older copy that would shadow the module).
ARM=$1; cd crypto_MFT_arb_platform || exit 2; OUT=../out/integration/optexec_11dec/smoke; F=../out/integration/sor_desk_5dec/funding_29oct
HA='{"normal_horizon_s":2.0,"eta0":0.0009567,"sigma0":0.0041384,"dt_s":0.5,"round_trip_s":0.1,"label":"ASSUMED 11 Dec 2026 (eta0 / sigma0: 29 Oct w1 S1 shadow medians; T0 2 s, dt 0.5 s, round trip 0.1 s not fitted)"}'
BASE='"side":"buy","target_usd":25000,"purpose":"entry","duration_s":600,"lookback_s":60,"cost_band_bps":15,"start_after_s":60,"reserve_at_admission":true,"admission_limits":true'
TWAP='"name":"twap","slices":5,"jitter_seed":7,"behind_ioc":true'
PARENT="$BASE,\"hedge_ratio\":0.0,\"one_leg\":true"
HEDGED="--set sor.parent={$BASE,\"hedge_ratio\":-1.0,\"algo\":{$TWAP}}"
X=(--dataset mar2024 --size 1 --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl)
case $ARM in
  hedge_off) X+=($HEDGED --case optexec11_$ARM) ;;
  hedge_shadow_t60|hedge_enforce_t60) M=${ARM#hedge_}; X+=($HEDGED --set execution.hedge.adaptive_schedule=${M%_t60} --set "execution.hedge.adaptive_schedule_settings=${HA/\"normal_horizon_s\":2.0/\"normal_horizon_s\":60.0}" --case optexec11_$ARM) ;;   # T0 60 s: T* above one interval (pieces)
  hedge_shadow|hedge_enforce) X+=($HEDGED --set execution.hedge.adaptive_schedule=${ARM#hedge_} --set "execution.hedge.adaptive_schedule_settings=$HA" --case optexec11_$ARM) ;;
  one_leg) X+=(--set "sor.parent={$PARENT,\"algo\":{$TWAP}}" --case optexec11_$ARM) ;;
  one_leg_breaker_wide) X+=(--set "sor.parent={$PARENT,\"algo\":{$TWAP}}" --set breaker.net_exposure_s=100000 --case optexec11_$ARM) ;;     # DIAGNOSTIC: the breaker's net-exposure clock out of the way
  one_leg_room) X+=(--set "sor.parent={$PARENT,\"algo\":{$TWAP}}" --set breaker.net_exposure_s=100000 --set arb.max_venue_imbalance_base=8000 --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000 --case optexec11_$ARM) ;;     # DIAGNOSTIC: + Step 8b's room (imbalance, capital)
  one_leg_complete) X+=(--set "sor.parent={$PARENT,\"algo\":{$TWAP}}" --set breaker.net_exposure_s=100000 --set arb.max_venue_imbalance_base=8000 --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000 --set oms.session_limits.daily_loss_stop_usdt_per_sol_of_clip=-100000 --case optexec11_$ARM) ;;     # DIAGNOSTIC: one_leg_room + the daily loss stop out of the way
  one_leg_adaptive) X+=(--set "sor.parent={$PARENT,\"algo\":{$TWAP,\"adaptive\":\"shadow\",\"adaptive_settings\":{\"risk_basis\":\"outright\",\"normal_horizon_s\":600,\"eta0\":0.0009567,\"sigma0\":0.0041384,\"label\":\"ASSUMED 11 Dec 2026\"}}}" --case optexec11_$ARM) ;;
  *) echo "unknown arm"; exit 2 ;;
esac
O=$OUT/out_$ARM
rm -f $O/routing_events.jsonl        # the observer wrapper appends: one run per file
export OBS_KEEP_EXTRA=HEDGE_ADAPTIVE,HEDGE_CHAIN,QUOTE_PLAN,HEDGE_SCHEDULE,BREAKER,KILL_SWITCH
PYTHONPATH=src nice -n 10 python3.12 -B ../out/integration/sor_desk_5dec/tokyo_part9/run_obs_ems.py $PWD/src $O perp_perp_maker_taker_v1_22 20 --recording ../data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42 --date 2026-10-29 "${X[@]}" \
  --label EXPLORATORY --label "optexec 11 Dec smoke, arm $ARM, v1_22, 29 Oct first 20 min, size 1; ASSUMED settings; simulated fills" > $O.log 2> $O.err
echo "rc=$? $(date -u)" > $O.done
