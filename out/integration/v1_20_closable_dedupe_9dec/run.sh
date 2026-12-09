#!/bin/zsh
# Owner 9 Dec ("yes turn both switches on in v1_20"): the re-measure. A run wrapper, no logic. Sequential on the Mac (8 GB). EXPLORATORY: simulated fills.
# Trees (scratchpad): v120cd_before = git archive of outer f9e39a1 / core e27b510 (v1_20 ce1f11d9, both switches absent); v120cd_after = the same + this order's three files (v1_20 53d9761c).
# Arms:
#   flood_on   the Step 8a arm whose safety log reached 4.36 GB on Tokyo (8 Dec): v1_22 TEST, 30 Oct, first 180 min, TWAP parent USD 500k, stressed faults (fast move 5.28 bps, the day's own p99),
#              plan chooser off (fixed), WITH --set oms.unwind_leave_closable=true and oms.residual_events_on_change=true. No "off" arm on the Mac: it would fill the disk (the Tokyo run is the reference).
#              Guard: stopped if its safety log passes 800 MB or free disk falls below 3 GB.
#   d30_before / d30_after, d29_before / d29_after   v1_20 full day, size 100 (gross 500, capital 25,000 USDT per venue, as v1_20_lot_floor_7dec), hedge-min-notional 5, in-sample regime boundaries, settled funding.
R=/Users/vaibhav/Documents/Newproject; G=$R/out/integration/v1_20_closable_dedupe_9dec; SP=/Users/vaibhav/cmft_mac_runs_20261208/v120cd_trees      # 9 Dec: rebuilt here (outer f9e39a1 / f23dffa, core e27b510) after the scratchpad copies were cleared
REC29=$R/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42; REC30=/Users/vaibhav/cmft_rec_copy/solusdt_oct30/93e115d71676480a9bd269194e7d22b9
PARENT='"side":"buy","target_usd":500000,"purpose":"entry","duration_s":3600,"lookback_s":900,"cost_band_bps":15,"hedge_ratio":-1.0,"reserve_at_admission":true,"admission_limits":true,"algo":{"name":"twap","slices":12,"jitter_seed":7,"behind_ioc":true}'
run() { local name=$1 tree=$2; shift 2; local O=$G/$name
  grep -q "^$name rc=0" $G/done.txt 2>/dev/null && { echo "skip $name (done)"; return; }      # 9 Dec: restart after the session exit killed the queue at 10:34 UTC; a finished arm is not rerun
  grep -q "^$name rc=0" $G/done.txt 2>/dev/null && { echo "skip $name (done)"; return; }      # 9 Dec: restart after the session exit killed the queue at 10:34 UTC; a finished arm is not rerun
  (cd $SP/$tree/crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -B -m new_backtest.batch_backtest session "$@" > $O.log 2> $O.err) &
  local PID=$!
  while kill -0 $PID 2>/dev/null; do
    sz=$(stat -f %z $O/session_safety_events.jsonl 2>/dev/null || echo 0); free=$(df -k ~ | awk 'NR==2{print $4}')
    if [ "$sz" -gt 838860800 ] || [ "$free" -lt 3145728 ]; then echo "STOPPED: safety log $sz bytes, free $free kB $(date -u)" >> $O.err; pkill -P $PID; kill $PID; fi
    sleep 15
  done
  wait $PID; echo "$name rc=$? $(date -u +%H:%M:%S)" >> $G/done.txt
  [ -f $O/session_safety_events.jsonl ] && ls -l $O/session_safety_events.jsonl | awk '{print "'$name' safety log bytes", $5}' >> $G/done.txt; }
F30=$SP/v120cd_after/out/integration/c4_30oct_fullday_funding/funding_history; F29=$SP/v120cd_after/out/integration/sor_desk_5dec/funding_29oct
RB=crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
run flood_on v120cd_after perp_perp_maker_taker_v1_22 $G/flood_on 180 --recording $REC30 --date 2026-10-30 --dataset mar2024 --size 735 --set arb.max_venue_imbalance_base=8000 \
  --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000 --set "sor.parent={$PARENT}" \
  --funding-rates $F30/funding_BINANCE_SOLUSDT_20261030.jsonl --funding-rates $F30/funding_BYBIT_SOLUSDT_20261030.jsonl --hedge-faults stressed --set hedge_faults.fast_move_bps=5.28 \
  --set oms.unwind_leave_closable=true --set oms.residual_events_on_change=true --case v120cd_flood_on --label EXPLORATORY \
  --label "v1_20 closable+dedupe re-measure (owner 9 Dec): the Step 8a 30 Oct stressed fixed arm with both switches set; simulated fills"
S100=(--size 100 --gross 500 --set margin.venues.bybit.initial_capital=25000 --set margin.venues.binance.initial_capital=25000 --hedge-min-notional 5 --dataset mar2024)
for d in 30 29; do
  [ $d = 30 ] && { REC=$REC30; DATE=2026-10-30; F=$F30; SFX=20261030; } || { REC=$REC29; DATE=2026-10-29; F=$F29; SFX=20261029; }
  for arm in before after; do
    run d${d}_$arm v120cd_$arm perp_perp_maker_taker_v1_20 $G/d${d}_$arm 1440 --recording $REC --date $DATE $S100 --regime-boundaries $SP/v120cd_$arm/$RB \
      --funding-rates $F/funding_BINANCE_SOLUSDT_$SFX.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_$SFX.jsonl --case v120cd_d${d}_$arm --label EXPLORATORY \
      --label "v1_20 closable+dedupe re-measure (owner 9 Dec), $DATE full day, size 100, v1_20 $arm; simulated fills"
  done
done
echo "all done $(date -u)" >> $G/done.txt
