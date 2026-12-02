#!/bin/bash
# Part C (order 30 Nov; 1 Dec): a run wrapper only, the logic is in src/new_backtest/impact_prep.py and impact_fit.py. READ ONLY on data/ (no write, no download).
# 1. re-prepare the three 14 Nov March windows (00:00-02:00 UTC) from data/ with the C2 validity flags; 2. the Part C fit. Outputs: out/integration/sim_integrity_30nov/partC/.
set -e
cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform
export PYTHONPATH=src
P=../out/integration/sim_integrity_30nov/partC
FIT=${FIT:-fit_2dec}   # 1 Dec run: fit/ (cross 0.78/0.22 in the settings, superseded); 2 Dec: fit_2dec/ (cross 0, owner item 2)
mkdir -p $P/prep $P/$FIT
for day in 2024-03-01 2024-03-08 2024-03-11; do
  python3.12 -m new_backtest.impact_prep march ../data $day $P/prep/data_$day.npz --start-s 0 --end-s 7200 --validity > $P/prep/prep_$day.log 2>&1
done
SRCS=""
for day in 2024-03-01 2024-03-08 2024-03-11; do
  for f in ../data/bybit/book_events/pair=SOLUSDT/date=$day/*.gz ../data/bybit/book_snapshots/pair=SOLUSDT/date=$day/*.gz ../data/bybit/trades/pair=SOLUSDT/date=$day/*.gz \
           ../data/binance/book_snapshots/pair=SOLUSDT/date=$day/*.gz ../data/binance/trades/pair=SOLUSDT/date=$day/*.gz; do SRCS="$SRCS --source $f"; done
done
python3.12 -m new_backtest.impact_fit partc $P/prep $P/$FIT --orig-npz-dir ../out/integration/cost/impact $SRCS > $P/$FIT/partc.log 2>&1
echo done > $P/partc.done
