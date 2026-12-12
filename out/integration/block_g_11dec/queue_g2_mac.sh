#!/bin/bash
# Block G, G2 on the Mac. A run wrapper, no logic: speed_s3/queue_mac.sh (three at a time) with N5's margin tiers (Bybit public table read 9 Dec, Binance ASSUMED) and N5's ETA0 / SIGMA0.
# Usage: queue_g2_mac.sh TREE OUTROOT LIST   (TREE = a frozen copy of the committed code). Nothing is measured here: the outputs are not read before PREREGISTRATION_G.md is in force.
T=$1; OUT=$2; L=$3
export ETA0=0.0009567 SIGMA0=0.0041384
TIERS_BY=$(cut -d= -f2- $T/crypto_MFT_arb_platform/data/margin_tiers/bybit_tiers_set_arg.txt)
TIERS_BN='[{"max_notional":50000.0,"initial_rate":0.02,"maintenance_rate":0.01},{"max_notional":500000.0,"initial_rate":0.05,"maintenance_rate":0.025},{"max_notional":1000000.0,"initial_rate":0.1,"maintenance_rate":0.05}]'
export EXTRA_SET_MORE="margin.venues.bybit.tiers=$TIERS_BY margin.venues.bybit.source=PUBLIC_TABLE_READ_20261209_NOT_ACCOUNT margin.venues.binance.tiers=$TIERS_BN margin.venues.binance.source=ASSUMED_3TIER_9DEC"
bash $T/out/integration/sor_ems_build_7dec/speed_s3/queue_mac.sh $T $OUT $L
echo "g2 done $(date -u)" > $OUT/g2.done
