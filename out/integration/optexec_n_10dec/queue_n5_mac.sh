#!/bin/bash
# N5 on the Mac (N5_PREREGISTRATION.md). A run wrapper, no logic: speed_s3/queue_mac.sh (three at a time) with the D1 margin tiers added to every cell (Bybit public table read
# 9 Dec, Binance ASSUMED 3-tier, as N2), then the refill-time sensitivity (own_refill_tau_s 1.5 and 10, ASSUMED range: N3g gives no interval) into OUTROOT/refill_<tau>.
# Usage: queue_n5_mac.sh TREE OUTROOT   (TREE = a frozen copy of the committed code). ETA0 / SIGMA0 as S3 (the 29 Oct w1 shadow medians).
T=$1; OUT=$2
export ETA0=0.0009567 SIGMA0=0.0041384
H=$T/out/integration/optexec_n_10dec
TIERS_BY=$(cut -d= -f2- $T/crypto_MFT_arb_platform/data/margin_tiers/bybit_tiers_set_arg.txt)
TIERS_BN='[{"max_notional":50000.0,"initial_rate":0.02,"maintenance_rate":0.01},{"max_notional":500000.0,"initial_rate":0.05,"maintenance_rate":0.025},{"max_notional":1000000.0,"initial_rate":0.1,"maintenance_rate":0.05}]'
M="margin.venues.bybit.tiers=$TIERS_BY margin.venues.bybit.source=PUBLIC_TABLE_READ_20261209_NOT_ACCOUNT margin.venues.binance.tiers=$TIERS_BN margin.venues.binance.source=ASSUMED_3TIER_9DEC"
Q=$T/out/integration/sor_ems_build_7dec/speed_s3/queue_mac.sh
EXTRA_SET_MORE="$M" bash $Q $T $OUT $H/list_n5.txt
for tau in 1.5 10; do
  EXTRA_SET_MORE="$M impact={\"level\":0,\"own_refill_tau_s\":$tau}" bash $Q $T $OUT/refill_$tau $H/list_n5_refill.txt
done
echo "n5 done $(date -u)" > $OUT/n5.done
