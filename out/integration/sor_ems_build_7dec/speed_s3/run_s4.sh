#!/bin/bash
# Optimal-execution note of 8 Dec, Step S4: the learnt table as a comparison arm (research only; nothing in the core; read by nothing). A run wrapper, no logic: impact_prep learnt-table.
# Fit day 29 Oct (the recording the S3 settings came from), held-out day 30 Oct. The parent of S3: buy 735 SOL on Bybit over 3600 s. Decision points 4 and 8, quantity levels 4 and 8.
# Actions: -1, 0, 1, 2, 5 ticks from our own touch (0 = join the bid; with the usual one-tick spread 1 = at the ask, a take). Fees: v1_22's presets (bybit_perp_supreme_vip: maker 0.00,
# taker 3.00 bps). Delay 5 ms: the tokyo_host_measured preset's Bybit entry latency, ASSUMED (not measured on mainnet; not the replay's simulator delays). Episodes every 600 s.
# Writes a NEW file. EXPLORATORY: simulated resting fills from recorded public prints, fill model unvalidated.
cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform || exit 2
O=../out/integration/sor_ems_build_7dec/speed_s3
PYTHONPATH=${PY_SRC:-src} python3.12 -B -m new_backtest.impact_prep learnt-table \
  /Users/vaibhav/Documents/Newproject/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42 /Users/vaibhav/cmft_rec_copy/solusdt_oct30/93e115d71676480a9bd269194e7d22b9 \
  $O/s4_learnt_table_29oct_fit_30oct_heldout.json --fit-day 2026-10-29 --eval-day 2026-10-30 --qty 735 --horizon-s 3600 --steps 4 --steps 8 --inv-levels 4 --inv-levels 8 \
  --action -1 --action 0 --action 1 --action 2 --action 5 --maker-bps 0.0 --taker-bps 3.0 --fees-basis "v1_22 fee_presets: bybit_perp_supreme_vip (maker 0.00, taker 3.00 bps)" \
  --delay-s 0.005 --delay-basis "5 ms: tokyo_host_measured preset Bybit entry latency, ASSUMED (not measured on mainnet)" > $O/s4.log 2>&1
echo "rc=$? $(date -u)" > $O/s4.done
