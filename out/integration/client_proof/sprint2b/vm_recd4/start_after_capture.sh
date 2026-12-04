#!/bin/bash
# owner 4 Dec (via c-calibration): "Let the three-venue day finish, then run the realism switches on 3 Dec": waits for ~/cmft_cp5a_3v_20261204/done.txt too
# sprint 2b: v1_19 before (as committed) / after (the evidence set as labelled overrides + --keepalive-notes) on recd4 (Binance+Bybit, 3 Dec 05:42-17:57, ACCEPTED); nice 10; in parallel;
# after the build session's capture (pid 679510) and 19:07 UTC
cd ~/cmft_2b_20261204
T=$(date -u -d '2026-12-03 19:07:00' +%s)
while [ ! -f ~/cmft_cp5a_3v_20261204/done.txt ] || kill -0 679510 2>/dev/null || kill -0 696681 2>/dev/null || [ "$(date -u +%s)" -lt "$T" ]; do sleep 30; done
{ date -u; df -h ~ | tail -1; } > df_before.txt
cd code/crypto_MFT_arb_platform
COMMON=(--recording ~/cmft_okx_rec_derivs_20261203/recd4 --date 2026-12-03 --dataset none --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --recording-quality)
before() {
  PYTHONPATH=src nice -n 10 ~/cmft/venv/bin/python -B -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_19 ~/cmft_2b_20261204/out_before "${COMMON[@]}" \
    --label "2b BEFORE: v1_19 as committed, recd4 (3 Dec 05:42-17:57 UTC, ACCEPTED); EXPLORATORY" > ../../run_before.log 2> ../../run_before.err
  echo "rc=$? $(date -u)" > ../../done_before.txt
}
after() {
  PYTHONPATH=src nice -n 10 ~/cmft/venv/bin/python -B -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_19 ~/cmft_2b_20261204/out_after "${COMMON[@]}" --keepalive-notes --case evidence_set_2b \
    --set recorded_truth_books=true --set session_cancel_time_basis=true --set session_equal_time_policy=true --set rpi_flag_any_case=true --set markout_resolve=exact --set markout_mid_max_age_s=2.0 \
    --label "2b AFTER: v1_19 + the evidence set (markout_mid_max_age_s 2.0 ASSUMED), recd4 (3 Dec 05:42-17:57 UTC, ACCEPTED); EXPLORATORY" > ../../run_after.log 2> ../../run_after.err
  echo "rc=$? $(date -u)" > ../../done_after.txt
}
before & after & wait
{ date -u; df -h ~ | tail -1; } > ../../df_after.txt
touch ../../done.txt
