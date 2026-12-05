#!/bin/zsh
# Owner 5 Dec "Fix only, no rerun" (cut (i) slice clip) + the owner's B ("cap the hold at each venue's room"), through the coordinator: hold legs capped at the venue room (same helper); slice clip to the smaller leg room under the venue cap (ExecutionLayer.leg_venue_room, the loop 71cd0c1 removed),
# VENUE_CAP_NOTHING_LEFT once, refused_by on PARENT_SLICE, dynamic_role decision rows via write_route_records. Gate tree = git archive of committed heads core ef880d3 / outer 67d7b00 + only this
# session's diff (the other session's uncommitted dq_scan_cache work excluded), scratchpad sor_tree10. Gates: tests (99 files, in the gate tree), v1_18 3h identity vs identity_baselines_3dec, G0. G1/G3 not run.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sor_desk_5dec/gates10; T=/private/tmp/claude-501/s/706343286242/scratchpad/sor_tree10
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
(cd $T/crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -p no:cacheprovider -n 6 $(cat /Users/vaibhav/Documents/Newproject/$G/test_files.txt) > /Users/vaibhav/Documents/Newproject/$G/tests.out 2>&1; echo "tests rc=$?" >> /Users/vaibhav/Documents/Newproject/$G/tests.out)
C=(180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src)
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h $C > $G/runs/v118_off_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_3dec/v118_off_3h', '$G/runs/v118_off_3h')
open('$G/runs/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str)); print('v118_off_3h', r.get('equal'), r.get('files_compared'), r.get('different'))
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt
# not gates: v1_22 30 min of 29 Oct, a USD 30k twap parent with D12 + D4 IOC at size 1 (venue cap 2 SOL ASSUMED by the profile): the slice clip binds on a real run
P='{"side":"buy","target_usd":30000,"purpose":"entry","duration_s":600,"lookback_s":300,"cost_band_bps":15,"hedge_ratio":-1.0,"algo":{"name":"twap","slices":4,"behind_ioc":true},"reserve_at_admission":true,"admission_limits":true}'
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/runs/v122_clip_30m 30 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src \
  --case slice_clip_smoke --set "sor.parent=$P" > $G/runs/v122_clip_30m.log 2>&1; echo "v122 clip smoke rc=$?"
# not gates: the same with dynamic_role on the two 29 Oct venues (the route record file)
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/runs/v122_clip_dyn_30m 30 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src \
  --case slice_clip_dyn_smoke --set "sor.parent=$P" --set 'arb.maker_venues=["bybit","binance"]' \
  --set 'execution.routing={"mode":"dynamic_role","maker_model_label":"ASSUMED_SPOT_FIT_NOT_PERP_CALIBRATED","hedge_venue_of":{"BYBIT":"BINANCE","BINANCE":"BYBIT"}}' > $G/runs/v122_clip_dyn_30m.log 2>&1; echo "v122 dyn smoke rc=$?"
echo GATES_DONE
