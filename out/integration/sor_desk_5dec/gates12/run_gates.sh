#!/bin/zsh
# Owner 6 Dec ("yes", the rethink's four small fixes): the slice clip reads the parent's hedge ratio; the start check refuses sor.parent.hedge_ratio other than -1.0; vwap pieces on the UTC buckets
# (hedge_schedule bucket_s / phase_s); the label PASSIVE_BEHIND_IOC_OFF. Gate tree = git archive of the committed heads core b2a7990 / outer ab9d900 + only this session's diff (core session.py,
# ems/venue_selector.py; outer tests/test_phase3.py), scratchpad sor_tree12, untracked data linked read-only. Gates: tests (the gates10 list of 99 files), v1_18 3h identity vs identity_baselines_3dec,
# G0. G1/G3 not run. Smokes (not gates; 29 Oct, 30 min, size 1, v1_22 parent through the observation wrapper): twap behind_ioc off, vwap with a FLAT profile (mechanics only: the flat profile is
# ASSUMED, not from earlier days), and hedge_ratio 0 (must be refused at start).
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sor_desk_5dec/gates12; T=/private/tmp/claude-501/s/706343286242/scratchpad/sor_tree12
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
python3.12 -B $W $T/crypto_MFT_arb_platform/src $G/runs/v122_twap_off_30m perp_perp_maker_taker_v1_22 $COMMON --case twap_ioc_off_smoke --set "sor.parent=$TW" > $G/runs/v122_twap_off_30m.log 2>&1; echo "twap smoke rc=$?"
python3.12 -B $W $T/crypto_MFT_arb_platform/src $G/runs/v122_vwap_flat_30m perp_perp_maker_taker_v1_22 $COMMON --case vwap_flat_profile_smoke --set "sor.parent=$VW" > $G/runs/v122_vwap_flat_30m.log 2>&1; echo "vwap smoke rc=$?"
python3.12 -B $W $T/crypto_MFT_arb_platform/src $G/runs/v122_hr0_30m perp_perp_maker_taker_v1_22 $COMMON --case hedge_ratio_0_smoke --set "sor.parent=$H0" > $G/runs/v122_hr0_30m.log 2>&1; echo "hedge_ratio 0 smoke rc=$? (non-zero expected: refused at start)"; grep -h "hedge_ratio must be" $G/runs/v122_hr0_30m.log | tail -1 | cut -c1-200
echo GATES_DONE
