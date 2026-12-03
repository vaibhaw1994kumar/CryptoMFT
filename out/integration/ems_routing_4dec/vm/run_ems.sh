#!/bin/bash
# EMS and routing order 4 Dec, VM part (owner: "yes and yes"; the order names the VM runs). Frozen code in ~/cmft_ems_20261204/code (the new heads; never ~/cmft or the recorders). nice 10.
# Step 7: v1_20 full day on recd4 (two venues); v1_19 beside it = the 2b AFTER run (the re-pinned v1_19), not rerun.
# Steps 8+9: v1_20 on rec3v 3 Dec, three venues by overrides, map {BYBIT: BINANCE}, routing shadow (v1_19/v1_20's own mode: fixed trades, best is counterfactual).
# Step 13: the 3 Dec Binance 1 s mid-move p99 measured from recd4 and filed in this copy's config/fast_move_thresholds.json; v1_20 --hedge-faults stressed on recd4 with it; feed load test (>= 10,000 frames/s).
set -u
cd ~/cmft_ems_20261204
PY=~/cmft/venv/bin/python
C=code/crypto_MFT_arb_platform
REC2=~/cmft_okx_rec_derivs_20261203/recd4
REC3=~/cmft_okx_rec_20261202c/rec3v
COMMON=(--date 2026-12-03 --dataset none --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --recording-quality)
{ date -u; df -h ~ | tail -1; } > df_before.txt
v120_2v() {
  (cd $C && PYTHONPATH=src nice -n 10 $PY -B -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_20 ~/cmft_ems_20261204/out_v120_recd4 --recording $REC2 "${COMMON[@]}" \
    --label "EMS 4 Dec step 7: v1_20 (CANDIDATE), recd4 (3 Dec 05:42-17:57 UTC, ACCEPTED), two venues; EXPLORATORY") > run_v120_recd4.log 2> run_v120_recd4.err
  echo "rc=$? $(date -u)" > done_v120_recd4.txt
}
v120_3v() {
  (cd $C && PYTHONPATH=src nice -n 10 $PY -B ../../run_obs.py src ~/cmft_ems_20261204/out_v120_rec3v perp_perp_maker_taker_v1_20 --recording $REC3 "${COMMON[@]}" --case three_venues_route_map \
    --set 'venues=["bybit","binance","okx"]' --set fee_presets.okx=okx_perp_regular --set oms.book_gate_rule=valid_pair \
    --set 'execution.routing={"mode":"shadow","hedge_venue_of":{"BYBIT":"BINANCE"}}' \
    --label "EMS 4 Dec steps 8-9: v1_20, three venues by overrides, map BYBIT->BINANCE, routing shadow, rec3v 3 Dec; OKX fee/latency ASSUMED; shadow = fees and depth only (3 of 10 cost terms); EXPLORATORY") > run_v120_rec3v.log 2> run_v120_rec3v.err
  echo "rc=$? $(date -u)" > done_v120_rec3v.txt
}
stressed() {
  (cd $C && PYTHONPATH=src nice -n 10 $PY -B scripts/fast_move_threshold.py --recording $REC2 --venue binance --pair SOLUSDT --days 2026-12-03 --out config/fast_move_thresholds.json) > threshold.log 2>&1
  BPS=$($PY -c "import json;print(json.load(open('$C/config/fast_move_thresholds.json'))['days']['2026-12-03']['p99'])")
  echo "fast_move_bps p99 2026-12-03 = $BPS" >> threshold.log
  (cd $C && PYTHONPATH=src nice -n 10 $PY -B -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_20 ~/cmft_ems_20261204/out_v120_recd4_stressed --recording $REC2 "${COMMON[@]}" \
    --hedge-faults stressed --case stressed_fast_move_filed_3dec --set hedge_faults.fast_move_bps=$BPS \
    --label "EMS 4 Dec step 13: v1_20 --hedge-faults stressed, recd4, fast_move_bps = MEASURED p99 of the 3 Dec Binance 1 s mid move from recd4 ($BPS bps); EXPLORATORY") > run_v120_stressed.log 2> run_v120_stressed.err
  echo "rc=$? $(date -u)" > done_v120_stressed.txt
}
load() {
  CAP=$(ls -d ~/data/live_sessions/solusdt/2026-10-29/SOLUSDT/*/ | head -1)
  for V in BYBIT BINANCE; do
    (cd $C && PYTHONPATH=src nice -n 10 $PY -B scripts/load_test.py --capture "$CAP" --config config/perp_research.json --venue $V --passes 2 --output ~/cmft_ems_20261204/load_$V.json) > load_$V.log 2>&1
  done
  echo "rc=$? $(date -u)" > done_load.txt
}
if [ "${1:-all}" = rerun ]; then stressed & load & wait; touch done_rerun.txt; exit 0; fi   # 4 Dec: the first launch's threshold (python -I ignored PYTHONPATH) and load capture path were wrong; only these two rerun
v120_2v & v120_3v & stressed & load & wait
{ date -u; df -h ~ | tail -1; } > df_after.txt
touch done.txt
