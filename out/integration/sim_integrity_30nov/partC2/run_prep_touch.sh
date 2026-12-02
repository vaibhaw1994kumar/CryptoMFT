#!/bin/bash
# Part C2: the three Part C windows prepared again WITH the touch (best bid / ask), for the spread at a run's start. Reads data/ (never writes it); one window at a time.
set -e
cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform
export PYTHONPATH=src
P=../out/integration/sim_integrity_30nov/partC2
mkdir -p $P/prep
for day in 2024-03-01 2024-03-08 2024-03-11; do
  python3.12 -m new_backtest.impact_prep march ../data $day $P/prep/data_$day.npz --start-s 0 --end-s 7200 --validity --touch > $P/prep/prep_$day.log 2>&1
done
echo done > $P/prep/prep.done
