#!/bin/bash
# Step 6, owner change of 7 Dec ("Also fit a table conditioned on rejections"): the arrival-cost table of 29 Oct from its recorded books and prints, each decision and size following v1_20's
# hedge rule on the recorded book (cap size_aware 5 bps floor / 15 bps limit, IOC at arrival, up to 2 retries 0.25 s apart; read from the profile by --reject-rule-from).
# Every send waits one of the in-sample replay's decision-to-arrival delays of children that were NOT retried (up to 20 ms; 83 of 97), used in turn. The fit day only.
# The rows the replay reads (regime all) are the mixture; the two conditions are written apart in arrival_cost_by_hedge_send (read by no run).
# Writes a NEW table file. A run wrapper, no logic. EXPLORATORY, PROXY: public prints and books; every print stands for a maker fill.
cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform || exit 2
REC=/Users/vaibhav/Documents/Newproject/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42
O=../out/integration/sor_ems_build_7dec/step6_fit
PYTHONPATH=src python3.12 -B -m new_backtest.impact_prep arrival-table $REC config/arrival_cost_table_2026-10-29_reject_rule.json --day 2026-10-29 --size 1 --size 5 --size 20 --size 100 --size 500 \
  --delays-from $O/insample_29oct/session_cost_chain.jsonl --delays-max-s 0.02 --reject-rule-from perp_perp_maker_taker_v1_20 \
  --delay-basis "each send: one of the 83 decision-to-arrival delays up to 20 ms of the in-sample v1_20 replay of 29 Oct (children not retried; median about 5 ms), used in turn; a rejected send is retried 0.25 s after its arrival (v1_20); SIMULATOR delays: latency preset tokyo_host_measured (ASSUMED)" \
  > $O/fit_reject_rule.log 2>&1
echo "rc=$? $(date -u)" > $O/fit_reject_rule.done
