#!/bin/bash
# Owner 6 Dec (EMS order, "close these" steps 2 and 4): step 10's dynamic-role runs (frozen core 10a51b7 / outer 3870e0b, same profile and overrides as s1011/run_dyn3m.sh and run_dyn3m_cap.sh)
# plus the 3 Dec settled funding files and equity_curve=true. Nothing else changes. Usage: D=<frozen folder> run_ems_funding.sh asrun|cap
ARM=$1; W=${D:?}; PY=~/cmft/venv/bin/python
FUND=(--funding-rates $W/funding_BINANCE_SOLUSDT_20261203.jsonl --funding-rates $W/funding_BYBIT_SOLUSDT_20261203.jsonl --funding-rates $W/okx_SOL-USDT-SWAP_funding.jsonl --funding-rates $W/okx_SOL-USDT-SWAP_funding_3dec.jsonl)
COMMON=(--recording ~/cmft_okx_rec_20261202c/rec3v --date 2026-12-03 --dataset none --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --set 'venues=["bybit","binance","okx"]' --set oms.book_gate_rule=valid_pair
        --set 'arb.maker_venues=["bybit","binance","okx"]' --set 'execution.routing={"mode":"dynamic_role","maker_model_label":"ASSUMED_SPOT_FIT_NOT_PERP_CALIBRATED","hedge_venue_of":{"BYBIT":"BINANCE","BINANCE":"BYBIT","OKX":"BINANCE"}}'
        --set equity_curve=true)
case $ARM in
  asrun) C=$W/code; O=$W/out_dyn3m_funding; X=(--set fee_presets.okx=okx_perp_regular --case dyn_role_three_makers_funding) ;;
  cap)   C=$W/code_cap; O=$W/out_dyn3m_cap_funding; X=(--set fee_presets.bybit=bybit_perp_supreme_vip --set fee_presets.binance=binance_perp_vip9 --set fee_presets.okx=okx_perp_vip9 --case dyn_role_three_makers_capital_plan_fees_funding) ;;
  *) echo "unknown arm"; exit 2 ;;
esac
cd $C/crypto_MFT_arb_platform || exit 2
PYTHONPATH=src nice -n 10 $PY -B $W/run_obs_ems.py src $O perp_perp_test_routing_dynamic_role "${COMMON[@]}" "${X[@]}" "${FUND[@]}" \
  --label "EMS order close step 2/4 (owner 6 Dec): step 10 rerun + 3 Dec settled funding + equity curve, arm $ARM; frozen core 10a51b7 / outer 3870e0b; mechanics only, fees ASSUMED, 1.0 SOL, EXPLORATORY" > $O.log 2> $O.err
echo "rc=$? $(date -u)" > $O.done
