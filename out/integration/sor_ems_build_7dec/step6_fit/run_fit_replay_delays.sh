#!/bin/bash
# Step 6, owner change of 7 Dec ("Fit the table at the replay's measured delay distribution"): the arrival-cost table of 29 Oct from its recorded books and prints (impact_prep arrival-table),
# each decision waiting one of the 97 decision-to-arrival delays of the in-sample v1_20 replay of the same day (step6_fit/insample_29oct/session_cost_chain.jsonl), used in turn.
# The fit day only: no held-out day is read. The delays are a SIMULATOR output (latency preset tokyo_host_measured, ASSUMED, and the simulated reject-and-retry path).
# Writes a NEW table file (never over an existing one). A run wrapper, no logic. EXPLORATORY, PROXY: public prints and books; every print stands for a maker fill.
cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform || exit 2
REC=/Users/vaibhav/Documents/Newproject/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42
O=../out/integration/sor_ems_build_7dec/step6_fit
PYTHONPATH=src python3.12 -B -m new_backtest.impact_prep arrival-table $REC config/arrival_cost_table_2026-10-29_replay_delays.json --day 2026-10-29 --size 1 --size 5 --size 20 --size 100 --size 500 \
  --delays-from $O/insample_29oct/session_cost_chain.jsonl \
  --delay-basis "the 97 decision-to-arrival delays of the in-sample v1_20 replay of 29 Oct at the 100 SOL clip (median 5.2 ms; 14 at 256 to 518 ms), used in turn; SIMULATOR delays: latency preset tokyo_host_measured (ASSUMED) and the simulated reject-and-retry path" \
  > $O/fit_replay_delays.log 2>&1
echo "rc=$? $(date -u)" > $O/fit_replay_delays.done
