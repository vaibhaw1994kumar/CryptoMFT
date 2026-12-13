#!/bin/bash
# Five-day test of 12 Dec (PREREGISTRATION.md). A run wrapper, no logic: Block G's G2 settings (N5 margin tiers: Bybit public table read 9 Dec, Binance ASSUMED; ETA0 / SIGMA0 of 29 Oct w1), then the host's queue.
# Nothing is measured here. Mac: queue_5day.sh mac TREE OUTROOT LIST            (LIST lines: DAY WINDOW ARM)
#                           VM:  DAY=04 SLOTS=2 queue_5day.sh vm FOLDER LIST RECORDING FUNDING_DIR PYTHON      (LIST lines: WINDOW ARM; the frozen tree is FOLDER/code)
# EXTRA_5DAY = more settings, space-separated (13 Dec, owner "Yes, start them": Singapore runs with oms.residual_events_on_change=true, log rows only). Absent = unchanged.
H=$1; shift
if [ "$H" = mac ]; then T=$1; else T=$1/code; fi
export ETA0=0.0009567 SIGMA0=0.0041384
TIERS_BY=$(cut -d= -f2- $T/crypto_MFT_arb_platform/data/margin_tiers/bybit_tiers_set_arg.txt)
TIERS_BN='[{"max_notional":50000.0,"initial_rate":0.02,"maintenance_rate":0.01},{"max_notional":500000.0,"initial_rate":0.05,"maintenance_rate":0.025},{"max_notional":1000000.0,"initial_rate":0.1,"maintenance_rate":0.05}]'
export EXTRA_SET_MORE="margin.venues.bybit.tiers=$TIERS_BY margin.venues.bybit.source=PUBLIC_TABLE_READ_20261209_NOT_ACCOUNT margin.venues.binance.tiers=$TIERS_BN margin.venues.binance.source=ASSUMED_3TIER_9DEC ${EXTRA_5DAY:-}"
Q=$T/out/integration/sor_ems_build_7dec/speed_s3
case $H in mac) bash $Q/queue_mac.sh "$@" ;; vm) bash $Q/queue_speed_tokyo.sh "$@" ;; *) echo "mac or vm"; exit 2 ;; esac
