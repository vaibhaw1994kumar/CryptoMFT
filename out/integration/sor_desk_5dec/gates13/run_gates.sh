#!/bin/zsh
# Owner 6 Dec ("build R, the router step per slice"): venue_selector.route_slice (pure) + _sor_slice router path behind sor.parent.algo.router per_slice (absent = the fixed pair, unchanged),
# _dispatch rest_venue keyword, _sor_self_cross_cap (D9 moved, unchanged). Gate tree = git archive of the committed heads core 21e19ad / outer 408d13f + only this session's diff (core session.py,
# ems/venue_selector.py; outer tests/test_phase3.py), scratchpad sor_tree13, untracked data linked read-only. Gates: tests (the gates10 list of 99 files), v1_18 3h identity vs identity_baselines_3dec,
# G0. G1/G3 not run. Smokes (not gates): per_slice on v1_22 with two venues (29 Oct) must be refused at start (no route map); router "bogus" must be refused at start.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sor_desk_5dec/gates13; T=/private/tmp/claude-501/s/706343286242/scratchpad/sor_tree13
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
W=out/integration/sor_desk_5dec/tokyo_part9/run_obs_ems.py
REC=/Users/vaibhav/Documents/Newproject/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42
COMMON=(30 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --recording $REC --date 2026-10-29 --dataset mar2024 --label EXPLORATORY --label "smoke: mechanics only")
BASE='"side":"buy","target_usd":30000,"purpose":"entry","duration_s":900,"lookback_s":300,"cost_band_bps":15,"reserve_at_admission":true,"admission_limits":true'
TW="{$BASE,\"hedge_ratio\":-1.0,\"algo\":{\"name\":\"twap\",\"slices\":4,\"behind_ioc\":false}}"
FLAT=$(python3 -c "print(','.join(['1.0']*288))")
VW="{$BASE,\"hedge_ratio\":-1.0,\"algo\":{\"name\":\"vwap\",\"bucket_s\":300,\"profile_shares\":[$FLAT],\"behind_ioc\":false}}"
H0="{$BASE,\"hedge_ratio\":0.0,\"algo\":{\"name\":\"twap\",\"slices\":4}}"
PS="{$BASE,\"hedge_ratio\":-1.0,\"algo\":{\"name\":\"twap\",\"slices\":4,\"behind_ioc\":true,\"router\":\"per_slice\"}}"
BAD="{$BASE,\"hedge_ratio\":-1.0,\"algo\":{\"name\":\"twap\",\"slices\":4,\"router\":\"bogus\"}}"
python3.12 -B $W $T/crypto_MFT_arb_platform/src $G/runs/v122_per_slice_2v perp_perp_maker_taker_v1_22 $COMMON --case per_slice_two_venues_smoke --set "sor.parent=$PS" > $G/runs/v122_per_slice_2v.log 2>&1; echo "per_slice two venues rc=$? (non-zero expected)"; grep -h "router per_slice needs" $G/runs/v122_per_slice_2v.log | tail -1 | cut -c1-220
python3.12 -B $W $T/crypto_MFT_arb_platform/src $G/runs/v122_router_bogus perp_perp_maker_taker_v1_22 $COMMON --case router_bogus_smoke --set "sor.parent=$BAD" > $G/runs/v122_router_bogus.log 2>&1; echo "router bogus rc=$? (non-zero expected)"; grep -h "router must be" $G/runs/v122_router_bogus.log | tail -1 | cut -c1-200
