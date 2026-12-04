#!/bin/bash
# client proof 5a (iii) on three venues: the split TEST profile, and the dynamic_role TEST profile with the three-venue keys as run-time overrides; full rec3v; nice 10; in parallel;
# after the build session's capture (pid 679510) and 19:07 UTC
cd ~/cmft_cp5a_3v_20261204
T=$(date -u -d '2026-12-03 19:07:00' +%s)
while kill -0 679510 2>/dev/null || kill -0 696681 2>/dev/null || [ "$(date -u +%s)" -lt "$T" ]; do sleep 30; done
{ date -u; df -h ~ | tail -1; } > df_before.txt
cd code/crypto_MFT_arb_platform
COMMON=(--recording ~/cmft_okx_rec_20261202c/rec3v --date 2026-12-03 --dataset none --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP)
split() {
  PYTHONPATH=src nice -n 10 ~/cmft/venv/bin/python -B ../../run_obs.py src ~/cmft_cp5a_3v_20261204/out_split perp_perp_test_routing_split "${COMMON[@]}" \
    --label "5a iii: split TEST profile, three venues, full rec3v; mechanics only, inputs ASSUMED" > ../../run_split.log 2> ../../run_split.err
  echo "rc=$? $(date -u)" > ../../done_split.txt
}
dyn() {
  PYTHONPATH=src nice -n 10 ~/cmft/venv/bin/python -B ../../run_obs.py src ~/cmft_cp5a_3v_20261204/out_dyn3v perp_perp_test_routing_dynamic_role "${COMMON[@]}" --case dyn_role_three_venues \
    --set 'venues=["bybit","binance","okx"]' --set fee_presets.okx=okx_perp_regular --set oms.book_gate_rule=valid_pair \
    --set 'execution.routing={"mode":"dynamic_role","maker_model_label":"ASSUMED_SPOT_FIT_NOT_PERP_CALIBRATED","hedge_venue_of":{"BYBIT":"BINANCE"}}' \
    --label "5a iii: dynamic_role TEST profile, three venues by overrides, full rec3v; mechanics only, inputs ASSUMED" > ../../run_dyn3v.log 2> ../../run_dyn3v.err
  echo "rc=$? $(date -u)" > ../../done_dyn3v.txt
}
split & dyn & wait
{ date -u; df -h ~ | tail -1; } > ../../df_after.txt
touch ../../done.txt
