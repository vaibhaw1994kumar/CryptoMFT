#!/bin/bash
# waits for pid 679510 (2c capture) AND pid 696681 (build session testnet, coordinator 3 Dec) to exit, and 19:07 UTC, then starts the dynamic_role replay (nice 10)
cd ~/cmft_cp5a_dyn_20261203
T=$(date -u -d '2026-12-03 19:07:00' +%s)
while kill -0 679510 2>/dev/null || kill -0 696681 2>/dev/null || [ "$(date -u +%s)" -lt "$T" ]; do sleep 30; done
{ date -u; df -h ~ | tail -1; } > df_before.txt
cd code/crypto_MFT_arb_platform
date -u +%s > ../../started_epoch.txt
PYTHONPATH=src nice -n 10 ~/cmft/venv/bin/python -B ../../run_dyn.py src ~/cmft_cp5a_dyn_20261203/out perp_perp_test_routing_dynamic_role \
  --recording ~/cmft_okx_rec_20261202c/rec3v --recording-venues BYBIT,BINANCE --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP \
  --date 2026-12-03 --dataset none --label "5a iii: dynamic_role TEST profile, full rec3v, BYBIT+BINANCE; mechanics only, inputs ASSUMED" \
  > ../../run.log 2> ../../run.err
echo "rc=$?" > ../../done.txt; date -u >> ../../done.txt
{ date -u; df -h ~ | tail -1; } > ../../df_after.txt
