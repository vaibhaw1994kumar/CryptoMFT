#!/bin/bash
# N6 (pre-registered settings, N6_PREREGISTRATION.md section 2). A run wrapper, no logic: impact_prep n6. Usage: run_n6.sh <code tree> <folder with tape_<day>.npz> <out json>
# Fit 29 Oct, 30 Oct, 2-3 Dec; held out 3-4 Dec (first hour dropped) and 7-8 Dec. The first --steps with the first --inv-levels (8 x 4) is the primary configuration. Writes a NEW file.
[ -e "$3" ] && { echo "refused: $3 exists"; exit 2; }
cd "$1/crypto_MFT_arb_platform" || exit 2
PYTHONPATH=src ${PY:-python3.12} -B -m new_backtest.impact_prep n6 "$3" --fit 2026-10-29=$2/tape_2026-10-29.npz --fit 2026-10-30=$2/tape_2026-10-30.npz --fit 2026-12-02=$2/tape_2026-12-02.npz \
  --held-out 2026-12-03=$2/tape_2026-12-03.npz --held-out 2026-12-07=$2/tape_2026-12-07.npz --embargo 2026-12-03=3600 --venue bybit --side buy --qty 735 --horizon-s 3600 \
  --steps 8 --steps 4 --inv-levels 4 --action -1 --action 0 --action 1 --action 2 --action 5 --maker-bps 0.0 --taker-bps 3.0 --fees-basis "v1_20 fee_presets: bybit_perp_supreme_vip (maker 0.00, taker 3.00 bps)" \
  --delay-s 0.0059 --delay-basis "0.90 ms host processing (MEASURED, timing.processing_ms strategy, Tokyo 13c) + 5.0 ms order entry (ASSUMED, tokyo_host_measured)" --episode-step-s 600 \
  --shrink-k 20 --censor-gap-s 5 --cost-unit ticks --block-s 7200 --t0-s 3600 --t0-basis "ASSUMED: at normal inputs the formula spreads over the whole hour" --reps 10000
