#!/bin/bash
# Owner 10 Dec ("rerun the v1_20 re-measure on the Tokyo VM"): the full-day re-measure of timing.processing_ms on the Tokyo VM, after the Mac run was cut short. A run wrapper, no logic.
# Code: a frozen copy of the VM tree synced from pushed tags sync-2026-12-10-outer b89a286 / sync-2026-12-10-core 7327a6e (v1_20 pinned bcf3e970, unchanged since).
# after  = v1_20 as pinned (timing.processing_ms {strategy 0.90, ioc 2.04})
# before = the same code and profile with timing.processing_ms emptied (--set timing.processing_ms={}): the one change. Both days, four arms at once, nice 10. EXPLORATORY: simulated fills.
# Usage (on the VM): run_tokyo.sh W [MIN]   (W = the run folder holding code/crypto_MFT_arb_platform and code/out/integration/<funding folders>; MIN = replay minutes, default 1440 = the full day)
# 10 Dec: the full-day arms were stopped on the owner's "cut short the Tokyo re-measure and accelerate" and rerun with MIN 180 (the first 3 hours of each day).
W=$1; MIN=${2:-1440}; C=$W/code; PY=~/cmft/venv/bin/python3.12; RB=$C/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
S100=(--size 100 --gross 500 --set margin.venues.bybit.initial_capital=25000 --set margin.venues.binance.initial_capital=25000 --hedge-min-notional 5 --dataset mar2024)
arm() {  # day mode
  local d=$1 m=$2 REC DATE F SFX X=()
  case $d in
    29) REC=~/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42; DATE=2026-10-29; F=$C/out/integration/sor_desk_5dec/funding_29oct; SFX=20261029 ;;
    30) REC=~/data/live_sessions/solusdt/2026-10-30/93e115d71676480a9bd269194e7d22b9; DATE=2026-10-30; F=$C/out/integration/c4_30oct_fullday_funding/funding_history; SFX=20261030 ;;
  esac
  [ $m = before ] && X=(--set 'timing.processing_ms={}')
  local O=$W/d${d}_$m
  (cd $C/crypto_MFT_arb_platform && PYTHONPATH=src nice -n 10 $PY -B -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_20 $O $MIN --recording $REC --date $DATE "${S100[@]}" "${X[@]}" \
     --regime-boundaries $RB --funding-rates $F/funding_BINANCE_SOLUSDT_$SFX.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_$SFX.jsonl --case v120pt_tokyo_d${d}_$m --label EXPLORATORY \
     --label "v1_20 processing-time re-measure on Tokyo (owner 10 Dec), $DATE, first $MIN min, size 100, $m; simulated fills" > $O.log 2> $O.err)
  echo "d${d}_$m rc=$? $(date -u +%H:%M:%S)" >> $W/done.txt
}
arm 30 after & arm 29 after & arm 30 before & arm 29 before & wait
echo "all done $(date -u)" >> $W/done.txt
