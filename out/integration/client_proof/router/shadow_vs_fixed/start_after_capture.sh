#!/bin/bash
# client proof 5a (ii): v1_19 on the full rec3v with three venues, fixed and shadow in parallel (nice 10), after the build session's capture (pid 679510) and 19:07 UTC
cd ~/cmft_cp5a_shadow_20261203
T=$(date -u -d '2026-12-03 19:07:00' +%s)
while kill -0 679510 2>/dev/null || kill -0 696681 2>/dev/null || [ "$(date -u +%s)" -lt "$T" ]; do sleep 30; done
{ date -u; df -h ~ | tail -1; } > df_before.txt
cd code/crypto_MFT_arb_platform
run() {  # $1 = mode
  PYTHONPATH=src nice -n 10 ~/cmft/venv/bin/python -B -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_19 ~/cmft_cp5a_shadow_20261203/out_$1 \
    --recording ~/cmft_okx_rec_20261202c/rec3v --date 2026-12-03 --dataset none --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --case three_venue_rec3v_$1 \
    --set 'venues=["bybit","binance","okx"]' --set fee_presets.okx=okx_perp_regular --set oms.book_gate_rule=valid_pair \
    --set "execution.routing={\"mode\":\"$1\",\"hedge_venue_of\":{\"BYBIT\":\"BINANCE\"}}" \
    --label "5a ii: three venues, routing $1, BYBIT->BINANCE map; mechanics only, inputs ASSUMED (OKX fee, latency, queue)" \
    > ../../run_$1.log 2> ../../run_$1.err
  echo "rc=$? $(date -u)" > ../../done_$1.txt
}
run fixed & run shadow & wait
{ date -u; df -h ~ | tail -1; } > ../../df_after.txt
touch ../../done.txt
