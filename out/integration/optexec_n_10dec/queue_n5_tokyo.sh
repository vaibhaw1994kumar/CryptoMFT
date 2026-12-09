#!/bin/bash
# N5 cut short (owner 10 Dec: "cut short N5 as well, accelerate"): the main-arm cells the Mac had not started, on Tokyo, 7 at a time. A run wrapper, no logic: speed_s3/run_speed.sh
# with the D1 margin tiers, as queue_n5_mac.sh. Usage: queue_n5_tokyo.sh RUNDIR (RUNDIR/code = the frozen tree). Same recordings as the Mac (ids e9b81728, 93e115d7).
D=$1; T=$D/code; OUT=$D
export ETA0=0.0009567 SIGMA0=0.0041384 PY=$HOME/cmft/venv/bin/python
TIERS_BY=$(cut -d= -f2- $T/crypto_MFT_arb_platform/data/margin_tiers/bybit_tiers_set_arg.txt)
TIERS_BN='[{"max_notional":50000.0,"initial_rate":0.02,"maintenance_rate":0.01},{"max_notional":500000.0,"initial_rate":0.05,"maintenance_rate":0.025},{"max_notional":1000000.0,"initial_rate":0.1,"maintenance_rate":0.05}]'
export EXTRA_SET_MORE="margin.venues.bybit.tiers=$TIERS_BY margin.venues.bybit.source=PUBLIC_TABLE_READ_20261209_NOT_ACCOUNT margin.venues.binance.tiers=$TIERS_BN margin.venues.binance.source=ASSUMED_3TIER_9DEC"
export T OUT
export REC29=$HOME/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42 F29=$T/out/integration/sor_desk_5dec/funding_29oct
export REC30=$HOME/data/live_sessions/solusdt/2026-10-30/93e115d71676480a9bd269194e7d22b9 F30=$T/out/integration/c4_30oct_fullday_funding/funding_history
one() {
  set -- $1; local day=$1 win=$2 arm=$3 rec f
  case $day in 29) rec=$REC29; f=$F29 ;; 30) rec=$REC30; f=$F30 ;; esac
  local o=$OUT/out_${day}_${win}_fixed_$arm
  [ -f $o.done ] && return
  (cd $T/crypto_MFT_arb_platform && bash $T/out/integration/sor_ems_build_7dec/speed_s3/run_speed.sh $OUT $day $rec $f $win $arm $PY)
  find $o -name "*.jsonl" -size +200k -exec gzip -f {} \;
  echo "$(date -u +%H:%M:%S) $o rc=$? $(head -c 200 $o.done 2>/dev/null)" >> $OUT/queue.log
}
export -f one
grep -v '^#' $T/out/integration/optexec_n_10dec/list_n5_tokyo.txt | grep . | xargs -P 7 -I{} bash -c 'one "{}"'
echo "n5 tokyo done $(date -u)" > $OUT/n5.done
