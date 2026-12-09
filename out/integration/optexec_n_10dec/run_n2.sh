#!/bin/bash
# N2 size ladder (N2_PREREGISTRATION.md): one cell. A run wrapper, no logic: it calls the Step 8b wrapper (sor_ems_build_7dec/step8b/run_step8b.sh, ARM fixed) with the cell's parent
# overrides (PARENT_EXTRA, later keys win) and settings (EXTRA_SET). Run from crypto_MFT_arb_platform/ of the frozen tree.
# Usage: run_n2.sh OUTROOT DAY RECORDING FUNDING_DIR WINDOW KIND SIDE X HARM [PYTHON]
#   KIND = S (single, P = X) | R (repeated, USD 500k over 3600 s) | B (burst, USD 500k over 120 s); SIDE = buy | sell; X = hedge size in SOL; HARM = fast | chunks | slices
OUT=$1; DAY=$2; REC=$3; F=$4; WIN=$5; KIND=$6; SIDE=$7; X=$8; HARM=$9; PY=${10:-python3.12}
H=$(cd "$(dirname "$0")" && pwd); S8=$H/../sor_ems_build_7dec/step8b/run_step8b.sh
TIERS_BY=$(cut -d= -f2- $H/../../../crypto_MFT_arb_platform/data/margin_tiers/bybit_tiers_set_arg.txt 2>/dev/null || cut -d= -f2- data/margin_tiers/bybit_tiers_set_arg.txt)
TIERS_BN='[{"max_notional":50000.0,"initial_rate":0.02,"maintenance_rate":0.01},{"max_notional":500000.0,"initial_rate":0.05,"maintenance_rate":0.025},{"max_notional":1000000.0,"initial_rate":0.1,"maintenance_rate":0.05}]'
case $KIND in
  S) TUSD=$(( 95 * X )); N=1; DUR=3600 ;;
  R) TUSD=500000; N=$(( (5300 + X - 1) / X )); DUR=3600 ;;
  B) TUSD=500000; N=$(( (5300 + X - 1) / X )); DUR=120 ;;
  *) echo "unknown kind"; exit 2 ;;
esac
CH=$(python3 -c "print(max(0.1, round($X/5.0, 1)))")
case $HARM in
  fast)   HS="" ;;
  chunks) HS="execution.hedge.schedule=capped_chunks execution.hedge.schedule_chunk_qty=$CH execution.hedge.schedule_chunk_interval_s=0.5 execution.hedge.schedule_round_trip_s=0.1" ;;
  slices) HS="execution.hedge.schedule=slices execution.hedge.schedule_slices=5 execution.hedge.schedule_horizon_s=2.0 execution.hedge.schedule_kappa_h=1.0 execution.hedge.schedule_round_trip_s=0.1" ;;
  *) echo "unknown hedge arm"; exit 2 ;;
esac
# dust carry off in EVERY arm: the 9B schedule refuses to start with next_hedge (oms.py), and the dust keys need it (config.hedge_dust_fields), so v1_22's hedge_faults block is given whole
# without its dust_* keys; no chunk here is below the venue minimum
HF='hedge_faults={"seed":11,"response":"retry_unwind","query_before_replace":true,"max_retries":2,"retry_backoff_s":0.25,"entry_guard":true,"unwind_band_bps":15.0,"silent_carry_bound":"below_one_lot","late_fill_after_close":"reopen","unwind_max_attempts":3,"unknown_query_max_attempts":3,"dust_carry":"off"}'
R="own_impact=refill impact={\"level\":0,\"own_refill_tau_s\":3.5} $HF"
M="margin.venues.bybit.tiers=$TIERS_BY margin.venues.bybit.source=PUBLIC_TABLE_READ_20261209_NOT_ACCOUNT margin.venues.binance.tiers=$TIERS_BN margin.venues.binance.source=ASSUMED_3TIER_9DEC"
PARENT_EXTRA="\"side\":\"$SIDE\",\"target_usd\":$TUSD,\"duration_s\":$DUR,\"algo\":{\"name\":\"twap\",\"slices\":$N,\"jitter_seed\":7,\"behind_ioc\":true,\"child_tactic\":\"ioc\"}" \
TAG=n2_${KIND}_${SIDE}_x${X}_$HARM EXTRA_SET="$R $M sor.symbol_cap_usd={\"SOL\":1000000.0} $HS ${EXTRA_SET_MORE:-}" bash $S8 "$OUT" "$DAY" "$REC" "$F" "$WIN" fixed "$PY"
