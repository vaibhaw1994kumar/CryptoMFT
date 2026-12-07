#!/bin/bash
# Build instructions of 7 Dec, Step 8a (Tokyo): stress replays with the hedge plan chooser in ENFORCE on a TEST profile, beside the fixed pair on the same stress.
# A run wrapper, no logic. Runs the frozen archive of the PUSHED commits in $W/code (heads in $W/heads.txt, sha256 checked by launch8a.sh). Leaves ~/cmft and the recorder folders untouched.
# Usage: W=<frozen folder> F3=<folder with the 3 Dec funding files> run_step8a.sh DAY STRESS MODE
#   DAY     29 | 30 (two venues, v1_22 TEST profile, a TWAP parent of USD 500k at 735 SOL so that hedges happen) | 3v (the three-venue 3 Dec recording, v1_21 TEST profile, 1 SOL clip)
#   STRESS  thin_book (the hedge book thinned on the first attempt) | stressed (the stressed fault preset: slow acks, rejects, the fast-move reject window, disconnects, unknown acks)
#           | rotation (3v only: no injected fault; the 3 Dec recording carries the recorder's rotation stalls)
#           The realistic preset is not an arm: the session path refuses it ("it is the base run: run the fold without --hedge-faults"), so the run without faults IS the realistic case.
#   MODE    fixed (plan chooser off) | enforce | enforce_r2 (the same run again: the decision hashes must be equal)
# Also: run_step8a.sh DAY measure   (29 | 30) measures that day's own fast-move threshold from the recording (scripts/fast_move_threshold.py: p99 of the Binance 1 s mid move) into
#   $W/fast_move_<day>.json. The fault presets are refused without it (no threshold is filed for these days), and a threshold is never borrowed from another day. The frozen code is not changed:
#   the value is passed as the run setting hedge_faults.fast_move_bps.
# And: STRESS s2_stressed with MODE fixed = the stressed fault arm of Step 2 (v1_20, 1 SOL clip, the four Step 1 switches on), which the Step 2 queue could not run for the same reason.
# Window: the parent arms of days 29 and 30 replay the first 180 minutes (the one-hour TWAP parent and all its hedges end inside it; at 735 SOL the strategy itself sends no order afterwards;
#   a full day takes 5 hours or more on this host). The three-venue day and the s2 arm replay the whole recording.
# Caps, chunk interval, deadline and weights are ASSUMED (7 Dec 2026, owner: not fitted, no tuning). All results EXPLORATORY: simulated fills, mechanics only.
DAY=$1; STRESS=$2; MODE=$3; MIN=1440; W=${W:?}; PY=${PY:-~/cmft/venv/bin/python}; C=$W/code      # PY, REC29 and REC30 may be set by the caller (the Mac runs, 7 Dec)
PLAN='{"caps_bps":[2,5,15],"chunks":[1,2],"chunk_interval_s":0.5,"deadline_s":2.0,"weights":{"tail":1.0,"residual":1.0,"deadline":1.0,"label":"ASSUMED 7 Dec 2026, owner: not fitted"}}'
PARENT='"side":"buy","target_usd":500000,"purpose":"entry","duration_s":3600,"lookback_s":900,"cost_band_bps":15,"hedge_ratio":-1.0,"reserve_at_admission":true,"admission_limits":true,"algo":{"name":"twap","slices":12,"jitter_seed":7,"behind_ioc":true}'
case $DAY in
  29) REC=${REC29:-~/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42}; DATE=2026-10-29; F=$C/out/integration/sor_desk_5dec/funding_29oct; SFX=20261029 ;;
  30) REC=${REC30:-~/data/live_sessions/solusdt/2026-10-30/93e115d71676480a9bd269194e7d22b9}; DATE=2026-10-30; F=$C/out/integration/c4_30oct_fullday_funding/funding_history; SFX=20261030 ;;
  3v) REC=~/cmft_okx_rec_20261202c/rec3v; DATE=2026-12-03; F=${F3:?} ;;
  *) echo "unknown day"; exit 2 ;;
esac
test -d "$REC" || { echo "recording missing: $REC"; exit 2; }
if [ "$STRESS" = measure ]; then
  cd $C/crypto_MFT_arb_platform || exit 2
  PYTHONPATH=src nice -n 10 $PY -B scripts/fast_move_threshold.py --recording $REC --venue binance --pair SOLUSDT --days $DATE --out $W/fast_move_$DAY.json > $W/fast_move_$DAY.log 2>&1
  echo "rc=$? $(date -u)" >> $W/fast_move_$DAY.log; exit 0
fi
bps() { $PY -c "import json;print(json.load(open('$W/fast_move_$DAY.json'))['days']['$DATE']['p99'])"; }
if [ $DAY = 3v ]; then
  P=perp_perp_maker_taker_v1_21
  X=(--dataset none --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --recording-quality --set 'venues=["bybit","binance","okx"]' --set fee_presets.okx=okx_perp_regular --set oms.book_gate_rule=valid_pair
     --set 'execution.routing={"mode":"shadow","hedge_venue_of":{"BYBIT":"BINANCE"}}'
     --funding-rates $F/funding_BINANCE_SOLUSDT_20261203.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261203.jsonl --funding-rates $F/okx_SOL-USDT-SWAP_funding.jsonl --funding-rates $F/okx_SOL-USDT-SWAP_funding_3dec.jsonl)
else
  P=perp_perp_maker_taker_v1_22; MIN=180
  X=(--dataset mar2024 --size 735 --set arb.max_venue_imbalance_base=8000 --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000 --set "sor.parent={$PARENT}"
     --funding-rates $F/funding_BINANCE_SOLUSDT_$SFX.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_$SFX.jsonl)
fi
case $STRESS in
  thin_book) X+=(--hedge-thin-book 1:0.5,0:0) ;;
  stressed)  B=$(bps) || { echo "no fast-move threshold measured for day $DAY"; exit 2; }; X+=(--hedge-faults stressed --set hedge_faults.fast_move_bps=$B) ;;
  s2_stressed)
    [ $DAY != 3v ] && [ $MODE = fixed ] || { echo "s2 arms: day 29 or 30, mode fixed"; exit 2; }
    B=$(bps) || { echo "no fast-move threshold measured for day $DAY"; exit 2; }
    P=perp_perp_maker_taker_v1_20; MIN=1440
    X=(--dataset mar2024 --size 1 --hedge-min-notional 5 --regime-boundaries $C/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json --s0-audit
       --set oms.order_purpose=true --set oms.hedge_clock_venue_time=true --set 'oms.session_limits.loss_stop_abs_usdt={"session":-50,"per_venue":{"BYBIT":-50,"BINANCE":-50}}' --set sor.route_checks=true
       --funding-rates $F/funding_BINANCE_SOLUSDT_$SFX.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_$SFX.jsonl --hedge-faults stressed --set hedge_faults.fast_move_bps=$B) ;;      # loss stop ASSUMED
  rotation)  [ $DAY = 3v ] || { echo "rotation is the 3v day only"; exit 2; } ;;
  *) echo "unknown stress"; exit 2 ;;
esac
case $MODE in
  fixed) ;;
  enforce|enforce_r2) X+=(--set execution.hedge.plan_choice=enforce --set "execution.hedge.plan=$PLAN") ;;
  *) echo "unknown mode"; exit 2 ;;
esac
O=$W/out_${DAY}_${STRESS}_$MODE
cd $C/crypto_MFT_arb_platform || exit 2
PYTHONPATH=src nice -n 10 $PY -B -m new_backtest.batch_backtest session $P $O $MIN --recording $REC --date $DATE "${X[@]}" --case step8a_${STRESS}_${MODE%_r2} \
  --label EXPLORATORY --label "Step 8a stress (build instructions of 7 Dec), day $DATE, first $MIN minutes, stress $STRESS, plan chooser $MODE; caps and weights ASSUMED; simulated fills: mechanics only" > $O.log 2> $O.err &
PID=$!; echo $PID > $O.pid
while kill -0 $PID 2>/dev/null; do
  FREE=$(df -k ~ | awk 'NR==2{print $4}'); AVAIL=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)
  if [ "$FREE" -lt 4194304 ]; then echo "STOPPED: free disk $FREE kB < 4 GB $(date -u)" >> $O.err; kill $PID; fi
  if [ "$AVAIL" -lt 3072 ]; then echo "STOPPED: MemAvailable $AVAIL MB < 3072 $(date -u)" >> $O.err; kill $PID; fi
  sleep 20
done
wait $PID; echo "rc=$? $(date -u)" > $O.done
