#!/bin/bash
# Step 6 refit (8 Dec audit gaps: 5b regime cells, plan Tier 2 quantiles): the replay-delays table of 29 Oct (run_fit_replay_delays.sh, same delays, sizes and day) fitted again with
# --regimes (volatility, spread and liquidity terciles of the maker book, boundaries written into the table) and --tier2 (p50, p75, p90, p95, p99; p95 only from 200 samples, p99 from 1,000).
# The fit day only. Writes a NEW table file (never over an existing one). A run wrapper, no logic. EXPLORATORY, PROXY: public prints and books; every print stands for a maker fill.
# Run it from a tree that has batch 5's impact_prep (PY_SRC overrides the source folder).
cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform || exit 2
REC=/Users/vaibhav/Documents/Newproject/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42
O=../out/integration/sor_ems_build_7dec/step6_fit
PYTHONPATH=${PY_SRC:-src} python3.12 -B -m new_backtest.impact_prep arrival-table $REC config/arrival_cost_table_2026-10-29_replay_delays_regimes_tier2.json --day 2026-10-29 \
  --size 1 --size 5 --size 20 --size 100 --size 500 --regimes --tier2 \
  --delays-from $O/insample_29oct/session_cost_chain.jsonl \
  --delay-basis "the 97 decision-to-arrival delays of the in-sample v1_20 replay of 29 Oct at the 100 SOL clip (median 5.2 ms; 14 at 256 to 518 ms), used in turn; SIMULATOR delays: latency preset tokyo_host_measured (ASSUMED) and the simulated reject-and-retry path" \
  > $O/fit_regimes_tier2.log 2>&1
echo "rc=$? $(date -u)" > $O/fit_regimes_tier2.done
