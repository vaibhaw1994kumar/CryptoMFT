#!/bin/zsh
# OWN-1 measurement (owner 5 Dec: "wire OWN-1 for paper and run the measurement"): v1_20 (the CANDIDATE), the full 29 Oct day, the F02 20k rung (204.1 SOL, gross 408.2,
# capital 12,000 per venue, pair close on), OWN-1 off then on, SERIAL (8 GB Mac). MECHANICS ONLY, EXPLORATORY. Frozen tree = committed core 1188c67 / outer 8f081f6.
cd /Users/vaibhav/Documents/Newproject
M=out/integration/sim_integrity_30nov/own1_paper/measure; T=/private/tmp/claude-501/s/591954114838/scratchpad/treeOWN1P
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
run() {
  name=$1; shift
  python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $M/$name --size 204.1 --gross 408.2 --hedge-min-notional 5 --regime-boundaries $RB \
    --set arb.close_pairs=reduce_only_quote --set arb.close_reservation=true --set arb.close_unfilled_after_s=60 \
    --set margin.venues.bybit.initial_capital=12000 --set margin.venues.binance.initial_capital=12000 "$@" --case $name --src $T/crypto_MFT_arb_platform/src > $M/$name.log 2>&1
  echo "exit $?" > $M/$name.done
}
run own1-off
run own1-on --set own_take_decisions=true
