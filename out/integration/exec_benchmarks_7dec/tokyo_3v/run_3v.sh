#!/bin/bash
# Owner 7 Dec ("we can run the heavy tests or integration on Tokyo VM"): the execution benchmarks of the cost chain on the three-venue day (rec3v, 3 Dec), so the cost calculator walks
# two hedge-side books (BINANCE + OKX). A run wrapper, no logic. Frozen git-archive of the committed heads (heads.txt: outer 88deb99 / core 2b75d78), sha256 checked. Leaves ~/cmft and the
# recorder folders untouched. Copy of ems_routing_4dec/tokyo_cost/run_ems_cost.sh (arm base) with a second arm at a larger clip.
# Usage: W=<frozen folder> run_3v.sh ARM
#   s1    v1_20 + three venues by overrides, map BYBIT->BINANCE, routing shadow, 1 SOL clip (the profile's size)
#   s735  the same at 735 SOL (~USD 50k), with the lifted limits of sor_desk_5dec/tokyo_fix/run_fix.sh (ASSUMED: venue cap 8000 SOL, capital bybit 300k / binance 400k / okx 200k, OKX margin = copy of Binance's tiers)
ARM=$1; W=${W:?}; PY=~/cmft/venv/bin/python
FUND=(--funding-rates $W/funding_BINANCE_SOLUSDT_20261203.jsonl --funding-rates $W/funding_BYBIT_SOLUSDT_20261203.jsonl --funding-rates $W/okx_SOL-USDT-SWAP_funding.jsonl --funding-rates $W/okx_SOL-USDT-SWAP_funding_3dec.jsonl)
COMMON=(--recording ~/cmft_okx_rec_20261202c/rec3v --date 2026-12-03 --dataset none --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --recording-quality
        --set 'venues=["bybit","binance","okx"]' --set fee_presets.okx=okx_perp_regular --set oms.book_gate_rule=valid_pair
        --set 'execution.routing={"mode":"shadow","hedge_venue_of":{"BYBIT":"BINANCE"}}' --set equity_curve=true)
case $ARM in
  s1)   X=(--case exec_benchmarks_three_venue_1sol) ;;
  s735) X=(--case exec_benchmarks_three_venue_735sol --size 735 --set arb.max_venue_imbalance_base=8000
           --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000
           --set 'margin.venues.okx={"initial_capital":200000.0,"mode":"cross","liquidation_fee_bps":10.0,"source":"ASSUMED","tiers":[{"max_notional":50000.0,"initial_rate":0.02,"maintenance_rate":0.01},{"max_notional":500000.0,"initial_rate":0.05,"maintenance_rate":0.025}]}') ;;
  *) echo "unknown arm"; exit 2 ;;
esac
O=$W/out_$ARM
cd $W/code/crypto_MFT_arb_platform || exit 2
PYTHONPATH=src nice -n 10 $PY -B $W/run_obs.py src $O perp_perp_maker_taker_v1_20 "${COMMON[@]}" "${X[@]}" "${FUND[@]}" \
  --label "Execution benchmarks on three venues (owner 7 Dec): v1_20 three venues by overrides, map BYBIT->BINANCE, routing shadow, rec3v 3 Dec, arm $ARM; OKX fee/latency ASSUMED; EXPLORATORY" > $O.log 2> $O.err &
P=$!; echo $P > $O.pid
while kill -0 $P 2>/dev/null; do
  FREE=$(df -k ~ | awk 'NR==2{print $4}')
  if [ "$FREE" -lt 4194304 ]; then echo "STOPPED: free $FREE kB < 4 GB $(date -u)" >> $O.err; kill $P; fi
  sleep 20
done
wait $P; echo "rc=$? $(date -u)" > $O.done
