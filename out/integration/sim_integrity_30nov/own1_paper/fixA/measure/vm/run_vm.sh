#!/bin/bash
# OWN-1 fix A measurement on Tokyo (owner 6 Dec: "Yes, rerun it"; user 6 Dec: "can we run some of them on VM to accelerate?"). Same frozen tree as the Mac run (treeFIXA = outer 773b34b / core 7c65475 + fix A diff),
# same 29 Oct recording (sha256 over files identical to the Mac). Two arms IN PARALLEL: own1-off (cross-host check against the Mac's own1-off) and own1-on-samebook. MECHANICS ONLY, EXPLORATORY.
cd "$(dirname "$0")"; D=$PWD; PY=/home/ec2-user/cmft/venv/bin/python; RB=$D/stage/tools/regime_boundaries_day1_2026-10-29_insample.json
mkdir -p out; uname -a > out/host.txt; nproc >> out/host.txt
run() {
  name=$1; shift
  /usr/bin/time -v $PY -I $D/stage/tools/run_day.py perp_perp_maker_taker_v1_20 $D/out/runs/$name --size 204.1 --gross 408.2 --hedge-min-notional 5 --regime-boundaries $RB \
    --set arb.close_pairs=reduce_only_quote --set arb.close_reservation=true --set arb.close_unfilled_after_s=60 \
    --set margin.venues.bybit.initial_capital=12000 --set margin.venues.binance.initial_capital=12000 "$@" --case $name --src $D/stage/crypto_MFT_arb_platform/src > $D/out/$name.log 2>&1
  echo "exit $?" > $D/out/$name.done
}
run own1-off & run own1-on-samebook --set own_take_decisions=true --set own_take_query_marker=same_book & wait
echo done > out/all.done
