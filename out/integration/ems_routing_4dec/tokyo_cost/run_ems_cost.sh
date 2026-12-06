#!/bin/bash
# Owner 6 Dec (EMS order "close these" step 3 + 4b): step 8/9's three-venue shadow (v1_20 + overrides) on frozen outer 61b1b1e / core f795d18, with the 3 Dec funding files and equity_curve;
# arm fin adds sor.route_financing (funding term in the route cost, holding 3600 s ASSUMED). Usage: D=<frozen folder> run_ems_cost.sh base|fin
ARM=$1; W=${D:?}; PY=~/cmft/venv/bin/python
FUND=(--funding-rates $W/funding_BINANCE_SOLUSDT_20261203.jsonl --funding-rates $W/funding_BYBIT_SOLUSDT_20261203.jsonl --funding-rates $W/okx_SOL-USDT-SWAP_funding.jsonl --funding-rates $W/okx_SOL-USDT-SWAP_funding_3dec.jsonl)
COMMON=(--recording ~/cmft_okx_rec_20261202c/rec3v --date 2026-12-03 --dataset none --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --recording-quality
        --set 'venues=["bybit","binance","okx"]' --set fee_presets.okx=okx_perp_regular --set oms.book_gate_rule=valid_pair
        --set 'execution.routing={"mode":"shadow","hedge_venue_of":{"BYBIT":"BINANCE"}}' --set equity_curve=true)
case $ARM in
  base) X=(--case three_venue_shadow_funding_curve) ;;
  fin)  X=(--case three_venue_shadow_route_financing --set 'sor.route_financing={"holding_s":3600}') ;;
  *) echo "unknown arm"; exit 2 ;;
esac
O=$W/out_shadow_$ARM
cd $W/code/crypto_MFT_arb_platform || exit 2
PYTHONPATH=src nice -n 10 $PY -B $W/run_obs.py src $O perp_perp_maker_taker_v1_20 "${COMMON[@]}" "${X[@]}" "${FUND[@]}" \
  --label "EMS order close step 3/4b (owner 6 Dec): v1_20 three venues by overrides, map BYBIT->BINANCE, routing shadow, rec3v, arm $ARM; OKX fee/latency ASSUMED; funding files 3 Dec; EXPLORATORY" > $O.log 2> $O.err
echo "rc=$? $(date -u)" > $O.done
