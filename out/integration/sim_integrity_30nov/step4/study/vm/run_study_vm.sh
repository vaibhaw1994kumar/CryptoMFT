#!/bin/bash
# Step 4 2b study (owner 2 Dec): walk_band, 2b off and on SIDE BY SIDE, the F02 20k rung (i_20k's settings: v1_17, 204.1 SOL, gross 408.2, capital 12,000 per venue, pair close on),
# the full 29 Oct day, MECHANICS ONLY, arb.sizing_record on in both. VM venv. Outputs in ~/cmft_step4_20261202_1522/study.
cd ~/cmft_step4_20261202_1522
PY=~/cmft/venv/bin/python
RB=~/cmft_step4_20261202_1522/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
mkdir -p study
run() {
  name=$1; shift
  $PY -I run_day_vm.py perp_perp_maker_taker_v1_17 study/$name --size 204.1 --gross 408.2 --hedge-min-notional 5 --regime-boundaries $RB \
    --set arb.close_pairs=reduce_only_quote --set arb.close_reservation=true --set arb.close_unfilled_after_s=60 \
    --set margin.venues.bybit.initial_capital=12000 --set margin.venues.binance.initial_capital=12000 --set arb.sizing_record=true "$@" --case step4-2b-$name > study/$name.log 2>&1
  echo done > study/$name.done
}
run off_20k &
run on_20k --set arb.edge_size=final &
wait
echo done > study/all.done
