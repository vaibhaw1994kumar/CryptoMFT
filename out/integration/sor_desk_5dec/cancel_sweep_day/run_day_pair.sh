#!/bin/bash
# Owner 6 Dec (cancel sweep): v1_20 (the CANDIDATE), the full 29 Oct day, the F02 20k rung as the OWN-1 measurement (204.1 SOL, gross 408.2, capital 12,000 per venue, pair close on),
# OFF (--set oms.session_limits.cancel_sweep_live_only=false) vs ON (v1_20 as committed), in PARALLEL on the Tokyo VM, in a frozen copy of the synced tree (outer 773b34b / core 7c65475, sha256 checked).
# MECHANICS ONLY, EXPLORATORY.
D=~/cmft_sweep_20261206; PY=~/cmft/venv/bin/python; REC=~/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42
cd $D/code/crypto_MFT_arb_platform || exit 2
RB=$D/code/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
run() {
  name=$1; shift
  mkdir -p $D/$name
  PYTHONPATH=src nice -n 10 $PY -B $D/count_sweep.py $D/$name/sweep_counts.json src $REC -- perp_perp_maker_taker_v1_20 $D/$name/out --size 204.1 --gross 408.2 --hedge-min-notional 5 --regime-boundaries $RB \
    --set arb.close_pairs=reduce_only_quote --set arb.close_reservation=true --set arb.close_unfilled_after_s=60 \
    --set margin.venues.bybit.initial_capital=12000 --set margin.venues.binance.initial_capital=12000 "$@" --case $name > $D/$name/run.log 2> $D/$name/run.err
  echo "exit $?" > $D/$name/done
}
run sweep-off --set oms.session_limits.cancel_sweep_live_only=false &
run sweep-on &
wait
touch $D/all.done
