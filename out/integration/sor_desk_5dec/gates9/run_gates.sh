#!/bin/zsh
# SOR open items (owner 5 Dec "fix all these one by one"): item 8 pair economics with taker (IOC) primaries; items 5/6 margin_warning.resting_live_only / beyond_tiers_reason (OFF; on in v1_22);
# item 4 = v1_22 operations.economics_open_basis (existing P8 switch); D9 OKX cancelSource 32 = self-trade expiry. Gate tree = git archive of committed heads core f3f29f2 / outer 522851f + only this
# session's diff (other sessions' uncommitted work excluded), scratchpad sor_tree9. Gates: tests (99 files, in the gate tree), v1_18 3h identity vs identity_baselines_3dec, G0. G1/G3 not run.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sor_desk_5dec/gates9; T=/private/tmp/claude-501/s/706343286242/scratchpad/sor_tree9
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
# not gates: v1_22 30 min of 29 Oct with items 4-6 on (profile), D9 switch on by override (the schema fix), and a USD 30k twap parent with D12 + D4 IOC (taker primaries for item 8)
P='{"side":"buy","target_usd":30000,"purpose":"entry","duration_s":600,"lookback_s":300,"cost_band_bps":15,"hedge_ratio":-1.0,"algo":{"name":"twap","slices":4,"behind_ioc":true},"reserve_at_admission":true,"admission_limits":true}'
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/runs/v122_items_30m 30 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src \
  --case open_items_smoke --set "sor.parent=$P" --set sor.self_cross_preference=true > $G/runs/v122_items_30m.log 2>&1; echo "v122 items smoke rc=$?"
echo GATES_DONE
