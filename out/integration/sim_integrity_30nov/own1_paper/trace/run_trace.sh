#!/bin/zsh
# OWN-1 trace (owner 6 Dec "Yes, trace it"): the measurement's OWN-1-on run (v1_20, full 29 Oct day, 20k rung, pair close on) under trace_own1.py. Frozen tree treeOWN1P = core 1188c67 / outer 8f081f6
# (the OWN-1 code is unchanged since). MECHANICS ONLY, EXPLORATORY.
cd /Users/vaibhav/Documents/Newproject
Q=out/integration/sim_integrity_30nov/own1_paper/trace; T=/private/tmp/claude-501/s/591954114838/scratchpad/treeOWN1P
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
python3.12 -I $Q/trace_own1.py $Q/trace.json $T/crypto_MFT_arb_platform/src -- perp_perp_maker_taker_v1_20 $Q/run --size 204.1 --gross 408.2 --hedge-min-notional 5 --regime-boundaries $RB \
  --set arb.close_pairs=reduce_only_quote --set arb.close_reservation=true --set arb.close_unfilled_after_s=60 \
  --set margin.venues.bybit.initial_capital=12000 --set margin.venues.binance.initial_capital=12000 --set own_take_decisions=true --case own1-on > $Q/trace.log 2>&1
echo "exit $?" > $Q/trace.done
