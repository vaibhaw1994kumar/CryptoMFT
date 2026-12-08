#!/bin/bash
# Build instructions of 7 Dec, Step 2 (Tokyo): the on/off matrix of the Step 1 switches on two recorded days, the all-on arm, the Step 3 record arm and the fault replays.
# A run wrapper, no logic. Runs the frozen archive of the PUSHED commits in $W/code (heads in $W/heads.txt, sha256 checked by launch.sh). Leaves ~/cmft and the recorder folders untouched.
# Usage: W=<frozen folder> run_step2.sh DAY ARM        DAY = 29 | 30      (full day, 1 SOL clip unless the arm says)
# Values marked ASSUMED are run settings of 7 Dec with no data behind them. All results EXPLORATORY: simulated fills, mechanics only.
DAY=$1; ARM=$2; W=${W:?}; PY=${PY:-~/cmft/venv/bin/python}; C=$W/code      # PY, REC29 and REC30 may be set by the caller (the Mac runs of the fault arms)
case $DAY in
  29) REC=${REC29:-~/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42}; DATE=2026-10-29; F=$C/out/integration/sor_desk_5dec/funding_29oct; SFX=20261029 ;;
  30) REC=${REC30:-~/data/live_sessions/solusdt/2026-10-30/93e115d71676480a9bd269194e7d22b9}; DATE=2026-10-30; F=$C/out/integration/c4_30oct_fullday_funding/funding_history; SFX=20261030 ;;
  *) echo "unknown day"; exit 2 ;;
esac
test -d "$REC" || { echo "recording missing: $REC"; exit 2; }
RB=$C/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
FUND=(--funding-rates $F/funding_BINANCE_SOLUSDT_$SFX.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_$SFX.jsonl)
BASE=(--size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit)
S1C=(--set oms.order_purpose=true)
S1E=(--set oms.hedge_clock_venue_time=true)
S1F=(--set 'oms.session_limits.loss_stop_abs_usdt={"session":-50,"per_venue":{"BYBIT":-50,"BINANCE":-50}}')      # ASSUMED
S1B=(--set sor.route_checks=true)
S3=(--set execution.hedge.full_book_cost=record)
ALL=("${S1C[@]}" "${S1E[@]}" "${S1F[@]}" "${S1B[@]}")
# the parent arms: the TEST profile v1_22 (v1_20 has no sor block), a TWAP parent of USD 500k at 735 SOL with the lifted limits of the 7 Dec parent runs (ASSUMED)
PARENT='"side":"buy","target_usd":500000,"purpose":"entry","duration_s":3600,"lookback_s":900,"cost_band_bps":15,"hedge_ratio":-1.0,"reserve_at_admission":true,"admission_limits":true'
TWAP='"algo":{"name":"twap","slices":12,"jitter_seed":7,"behind_ioc":true}'
PB=(--size 735 --set arb.max_venue_imbalance_base=8000 --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000)
P=perp_perp_maker_taker_v1_20
case $ARM in
  off|off_r2)        X=("${BASE[@]}") ;;
  on_1c)             X=("${BASE[@]}" "${S1C[@]}" --case step2_1c) ;;
  on_1e)             X=("${BASE[@]}" "${S1E[@]}" --case step2_1e) ;;
  on_1f)             X=("${BASE[@]}" "${S1F[@]}" --case step2_1f) ;;
  on_1b)             X=("${BASE[@]}" "${S1B[@]}" --case step2_1b) ;;
  all_on|all_on_r2)  X=("${BASE[@]}" "${ALL[@]}" --case step2_all_on) ;;
  on_3)              X=("${BASE[@]}" "${S3[@]}" --case step2_full_book_cost) ;;
  faults_stressed)   X=("${BASE[@]}" "${ALL[@]}" --hedge-faults stressed --case step2_all_on_faults_stressed) ;;
  faults_realistic)  X=("${BASE[@]}" "${ALL[@]}" --hedge-faults realistic --case step2_all_on_faults_realistic) ;;
  thin_book)         X=("${BASE[@]}" "${ALL[@]}" --hedge-thin-book 1:0.5,0:0 --case step2_all_on_thin_book) ;;
  # Step 2 item 3, the fault kinds the session path simulates (7 Dec; parameters ASSUMED, the conditional scenarios of core fault_presets): all Step 1 switches on, one fault each.
  f_hedge_down_30s)  X=("${BASE[@]}" "${ALL[@]}" --hedge-faults --set hedge_faults.outage_on_fill_s=30 --case step2_fault_hedge_down_30s) ;;
  f_hedge_down_5min) X=("${BASE[@]}" "${ALL[@]}" --hedge-faults --set hedge_faults.outage_on_fill_s=300 --case step2_fault_hedge_down_5min) ;;
  f_ghost_hedge)     X=("${BASE[@]}" "${ALL[@]}" --hedge-faults --set hedge_faults.outage_on_fill_s=30 --set hedge_faults.outage_policy=ghost --case step2_fault_ghost_hedge) ;;
  f_unknown_state)   X=("${BASE[@]}" "${ALL[@]}" --hedge-faults --set hedge_faults.ack_unknown_prob=1.0 --set hedge_faults.ack_unknown_scope=hedge --set hedge_faults.unknown_resolve_s=10 --case step2_fault_unknown_state) ;;
  f_maker_stream_gap) X=("${BASE[@]}" "${ALL[@]}" --hedge-faults --set 'hedge_faults.disconnects=[{"venue":"bybit","guaranteed_per_day":4,"median_s":60.0,"sigma":0.5}]' --case step2_fault_maker_stream_gap) ;;
  f_hedge_disconnect) X=("${BASE[@]}" "${ALL[@]}" --hedge-faults --set 'hedge_faults.disconnects=[{"venue":"binance","guaranteed_per_day":4,"median_s":60.0,"sigma":0.5}]' --case step2_fault_hedge_disconnect) ;;
  # 8 Dec (audit 2.3 and finding 2): the disconnect arms again, with static outages placed by the rule in disconnect_windows_rule_8dec.json (fixed before any run), and the three new fault kinds
  # (core hedge_faults: duplicate_report_prob, cancel_race_prob, amend_reject_prob; probabilities ASSUMED 8 Dec, chosen so each fires on a 1 SOL day). An arm with injected 0 is not evidence.
  f_hedge_disconnect_r|f_maker_stream_gap_r)
                     V=binance; [ $ARM = f_maker_stream_gap_r ] && V=bybit
                     OUT=$(python3 -c "import json,sys; w=json.load(open('$C/out/integration/sor_ems_build_7dec/step2_tokyo/disconnect_windows_rule_8dec.json'))['windows']['$DAY']; print(json.dumps([{'venue':'$V','start_ts':a,'end_ts':b} for a,b in w]).replace(' ',''))")
                     X=("${BASE[@]}" "${ALL[@]}" --hedge-faults --set "hedge_faults.outages=$OUT" --case step2_fault_${ARM}) ;;
  f_duplicate_report) X=("${BASE[@]}" "${ALL[@]}" --hedge-faults --set hedge_faults.duplicate_report_prob=0.5 --case step2_fault_duplicate_report) ;;
  f_cancel_race)     X=("${BASE[@]}" "${ALL[@]}" --hedge-faults --set hedge_faults.cancel_race_prob=1.0 --set hedge_faults.cancel_race_s=0.5 --case step2_fault_cancel_race) ;;
  f_amend_reject)    X=("${BASE[@]}" "${ALL[@]}" --hedge-faults --set hedge_faults.amend_reject_prob=0.5 --case step2_fault_amend_reject) ;;
  p_off)             P=perp_perp_maker_taker_v1_22; X=("${PB[@]}" --set "sor.parent={$PARENT,$TWAP}" --case step2_parent_off) ;;
  p_1a)              P=perp_perp_maker_taker_v1_22; X=("${PB[@]}" --set "sor.parent={$PARENT,$TWAP,\"child_caps\":{\"band_usd\":50000,\"printed_window_s\":60}}" --case step2_parent_child_caps) ;;      # ASSUMED caps
  p_1g_amend)        P=perp_perp_maker_taker_v1_22; X=("${PB[@]}" --set "sor.parent={$PARENT,$TWAP,\"amend\":{\"at_s\":1200,\"target_usd\":300000}}" --case step2_parent_amend) ;;
  p_vwap_sessions)   P=perp_perp_maker_taker_v1_22; X=("${PB[@]}" --set "sor.parent={$PARENT,\"algo\":{\"name\":\"vwap\",\"bucket_s\":300,\"behind_ioc\":true,\"profile_sessions\":[\"$HOME/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42\"]}}" --case step2_parent_vwap_profile_sessions) ;;
  p_vwap_shares)     P=perp_perp_maker_taker_v1_22; SH=$(cat $W/vwap_shares_29oct.json); X=("${PB[@]}" --set "sor.parent={$PARENT,\"algo\":{\"name\":\"vwap\",\"bucket_s\":300,\"behind_ioc\":true,\"profile_shares\":$SH}}" --case step2_parent_vwap_profile_shares) ;;
  *) echo "unknown arm"; exit 2 ;;
esac
O=$W/out_${DAY}_$ARM
cd $C/crypto_MFT_arb_platform || exit 2
PYTHONPATH=src nice -n 10 $PY -B -m new_backtest.batch_backtest session $P $O 1440 --recording $REC --date $DATE --dataset mar2024 "${X[@]}" "${FUND[@]}" \
  --label EXPLORATORY --label "Step 2 on/off matrix (build instructions of 7 Dec), day $DATE, arm $ARM; simulated fills: mechanics only" > $O.log 2> $O.err &
PID=$!; echo $PID > $O.pid
while kill -0 $PID 2>/dev/null; do
  FREE=$(df -k ~ | awk 'NR==2{print $4}')
  if [ -r /proc/meminfo ]; then AVAIL=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)
  else AVAIL=$(vm_stat | awk '/page size of/ {ps=$8} /Pages free|Pages inactive|Pages speculative/ {gsub("\\.","",$NF); n+=$NF} END {print int(n*ps/1048576)}'); fi    # 8 Dec: macOS has no /proc/meminfo (the guard read empty and never acted on the Mac)
  if [ "$FREE" -lt 4194304 ]; then echo "STOPPED: free disk $FREE kB < 4 GB $(date -u)" >> $O.err; kill $PID; fi
  if [ "$AVAIL" -lt 3072 ]; then echo "STOPPED: MemAvailable $AVAIL MB < 3072 $(date -u)" >> $O.err; kill $PID; fi
  sleep 20
done
wait $PID; echo "rc=$? $(date -u)" > $O.done
