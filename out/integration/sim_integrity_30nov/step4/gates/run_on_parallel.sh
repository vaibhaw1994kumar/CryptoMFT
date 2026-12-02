#!/bin/zsh
# Step 4 (owner 2 Dec, "accelerate fast"): the 2b-on run started BESIDE off_20k (memory ~130 MB per replay on 8 GB) instead of after it; run_gates.sh's loop process was stopped by PID so it
# cannot start on_20k a second time. Same settings as run_gates.sh. Then waits for off_20k (PID 8039) and the identity/G0 subshell (gates.done) and writes the markers.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sim_integrity_30nov/step4/gates; ST=out/integration/sim_integrity_30nov/step4/study
T=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treeS4
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_17 $ST/on_20k --size 204.1 --gross 408.2 --hedge-min-notional 5 --regime-boundaries $RB \
  --set arb.close_pairs=reduce_only_quote --set arb.close_reservation=true --set arb.close_unfilled_after_s=60 \
  --set margin.venues.bybit.initial_capital=12000 --set margin.venues.binance.initial_capital=12000 --set arb.sizing_record=true --set arb.edge_size=final --case step4-2b-on_20k \
  --src $T/crypto_MFT_arb_platform/src > $ST/on_20k.log 2>&1
echo done > $ST/on_20k.done
while kill -0 8039 2>/dev/null; do sleep 15; done
[ -f $ST/off_20k/session_manifest.json ] && echo done > $ST/off_20k.done
while [ ! -f $G/gates.done ]; do sleep 15; done
echo done > $G/all.done
