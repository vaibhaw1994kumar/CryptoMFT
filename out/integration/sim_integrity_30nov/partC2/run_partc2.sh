#!/bin/bash
# Part C2: Instructions 3, 8, 2 of the 29 Nov brief on the touch grids (run_prep_touch.sh first). Writes partC2/fit/partc2_fit.json only: no settings file.
set -e
cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform
export PYTHONPATH=src
P=../out/integration/sim_integrity_30nov/partC2
OUT=${OUT:-fit}
mkdir -p $P/$OUT
SRCS=()
for day in 2024-03-01 2024-03-08 2024-03-11; do
  for f in ../data/bybit/book_events/pair=SOLUSDT/date=$day/*.gz ../data/bybit/book_snapshots/pair=SOLUSDT/date=$day/*.gz ../data/bybit/trades/pair=SOLUSDT/date=$day/*.gz \
           ../data/binance/book_snapshots/pair=SOLUSDT/date=$day/*.gz ../data/binance/trades/pair=SOLUSDT/date=$day/*.gz; do SRCS+=(--source "$f"); done
done
/usr/bin/time -l python3.12 -m new_backtest.impact_fit partc2 $P/prep $P/$OUT --ref-npz-dir ../out/integration/sim_integrity_30nov/partC/prep "${SRCS[@]}" "$@" > $P/$OUT/partc2.log 2>&1
echo done > $P/$OUT/partc2.done
