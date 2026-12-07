#!/bin/bash
# Step 12.1 on data (build instructions of 7 Dec): Part C2 again on the same pinned March grids (TRAIN 2024-03-01, SELECT 2024-03-08 and 2024-03-11, as on 2 Dec) with --imbalance-form.
# Writes partc2_fit.json into THIS folder only (a new file; no settings file, nothing a Level 3 run reads). A run wrapper, no logic. EXPLORATORY, PROXY.
set -e
cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform
export PYTHONPATH=src
P=../out/integration/sim_integrity_30nov/partC2; O=../out/integration/sor_ems_build_7dec/step12_fit/fit
mkdir -p $O
SRCS=()
for day in 2024-03-01 2024-03-08 2024-03-11; do
  for f in ../data/bybit/book_events/pair=SOLUSDT/date=$day/*.gz ../data/bybit/book_snapshots/pair=SOLUSDT/date=$day/*.gz ../data/bybit/trades/pair=SOLUSDT/date=$day/*.gz \
           ../data/binance/book_snapshots/pair=SOLUSDT/date=$day/*.gz ../data/binance/trades/pair=SOLUSDT/date=$day/*.gz; do SRCS+=(--source "$f"); done
done
python3.12 -m new_backtest.impact_fit partc2 $P/prep $O --ref-npz-dir ../out/integration/sim_integrity_30nov/partC/prep "${SRCS[@]}" --imbalance-form > $O/partc2.log 2>&1
echo done > $O/partc2.done
