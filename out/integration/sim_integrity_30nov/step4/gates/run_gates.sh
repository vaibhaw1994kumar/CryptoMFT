#!/bin/zsh
# Step 4 (owner 2 Dec): P1, P3, hedge_cap, 2b, on a frozen copy (treeS4).
# G1 and G3 DROPPED (owner 2 Dec: "no need of G1, G3 ... stop and accelerate fast"; G1 was stopped by PID at its start, G1_STOPPED.txt).
# Kept: the v1_18 3-hour switch-off identity and G0 (minutes; the only check that v1_18 is unchanged), run BESIDE the first study run.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sim_integrity_30nov/step4/gates; T=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treeS4; ST=out/integration/sim_integrity_30nov/step4/study
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
(
  python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $G/runs/v118_off_3h.log 2>&1
  python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_28nov/v118_off_3h', '$G/runs/v118_off_3h')
open('$G/runs/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str)); print('v118_off_3h', r.get('equal'), r.get('files_compared'), r.get('different'))
" > $G/runs/compare.log 2>&1
  python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
  echo done > $G/gates.done
) &
gp=$!
# Study: walk_band, 2b off against on, the F02 20k rung (i_20k's settings: v1_17, 204.1 SOL, gross 408.2, capital 12,000 per venue, pair close on), the full 29 Oct day, MECHANICS ONLY
# (the capture is REJECTED / CRITICAL). arb.sizing_record on in both (P3: the binding limit per quote). The two study runs are serial (RAM).
for name in off_20k on_20k; do
  extra=""; [ $name = on_20k ] && extra="--set arb.edge_size=final"
  python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_17 $ST/$name --size 204.1 --gross 408.2 --hedge-min-notional 5 --regime-boundaries $RB \
    --set arb.close_pairs=reduce_only_quote --set arb.close_reservation=true --set arb.close_unfilled_after_s=60 \
    --set margin.venues.bybit.initial_capital=12000 --set margin.venues.binance.initial_capital=12000 --set arb.sizing_record=true ${=extra} --case step4-2b-$name \
    --src $T/crypto_MFT_arb_platform/src > $ST/$name.log 2>&1
  echo done > $ST/$name.done
done
wait $gp
echo done > $G/all.done
