#!/bin/zsh
# Part 3 live-path gap (owner 5 Dec): hot-path cost of the depth-quality tracker, the first 3 hours of 29 Oct, the 20k rung. ON = v1_20 (the CANDIDATE: depth_quality + hole_policy on);
# OFF = v1_18 (no tracker) for the plain VenueState.on_book cost. Starts after the OWN-1 measurement so nothing else shares the CPU. Frozen tree treePART3LP (the fix). Timings, not P&L.
cd /Users/vaibhav/Documents/Newproject
H=out/integration/sim_integrity_30nov/part3/livepath/hotpath; T=/private/tmp/claude-501/s/591954114838/scratchpad/treePART3LP/crypto_MFT_arb_platform/src
M=out/integration/sim_integrity_30nov/own1_paper/measure
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
while [ ! -f $M/own1-on.done ]; do sleep 60; done
COMMON=(180 --size 204.1 --gross 408.2 --hedge-min-notional 5 --regime-boundaries $RB --set arb.close_pairs=reduce_only_quote --set arb.close_reservation=true --set arb.close_unfilled_after_s=60
        --set margin.venues.bybit.initial_capital=12000 --set margin.venues.binance.initial_capital=12000)
python3.12 -I $H/measure_hotpath.py $H/dq_on_v120.json $T -- perp_perp_maker_taker_v1_20 $H/runs/dq_on_v120 $COMMON --case hotpath-dq-on > $H/dq_on_v120.log 2>&1
python3.12 -I $H/measure_hotpath.py $H/dq_off_v118.json $T -- perp_perp_maker_taker_v1_18 $H/runs/dq_off_v118 $COMMON --case hotpath-dq-off > $H/dq_off_v118.log 2>&1
echo done > $H/all.done
