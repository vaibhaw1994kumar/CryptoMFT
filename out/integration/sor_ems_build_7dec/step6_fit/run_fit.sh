#!/bin/bash
# Step 6 (build instructions of 7 Dec), the fit day: the arrival-cost table of 29 Oct from its recorded books and prints (impact_prep arrival-table). A run wrapper, no logic.
# Delay 5 ms: the tokyo_host_measured latency preset's entry latency to Binance (ASSUMED 5 ms, jitter 3 ms), the preset v1_20 runs with. In a v1_20 replay of 29 Oct (first 100 minutes,
# out/integration/v1_20_lot_floor_7dec/before_100) the median delay from hedge intent to arrival was 5.2 ms; 14 of 97 hedge children took longer than 20 ms (up to 518 ms).
# Writes a NEW table file (never over an existing one). EXPLORATORY, PROXY: public prints and books; every print stands for a maker fill.
set -e
cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform
REC=/Users/vaibhav/Documents/Newproject/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42
O=../out/integration/sor_ems_build_7dec/step6_fit
PYTHONPATH=src python3.12 -B -m new_backtest.impact_prep arrival-table $REC config/arrival_cost_table_2026-10-29_5ms.json --day 2026-10-29 --size 1 --size 5 --size 20 --size 100 --size 500 \
  --delay-s 0.005 --delay-basis "5 ms: the tokyo_host_measured preset's entry latency to Binance (ASSUMED 5 ms, jitter 3 ms; not measured on mainnet). One fixed delay; the replay draws one per order and retries are slower" \
  > $O/fit.log 2>&1
echo "rc=$?" > $O/fit.done
