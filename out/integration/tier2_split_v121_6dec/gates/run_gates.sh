#!/bin/zsh
# Tier 2 curve + split evidence (record only) in v1_21, owner 6 Dec. Run wrapper, no logic. Frozen copies (scratchpad, not committed): git archive of outer 4fb4e64 + core 8379c5e;
#   tier2_frozen = as committed (OFF); tier2_on = + the profile with impact:; split_on = + the profile with impact: and split:, the edited session_replay.py and config/outflow_ratios_binance_2s_capture_v1.json.
# Stage 1 (the three v1_21 runs, started by hand in this order, in the background): OFF, TIER2_ON, SPLIT_ON. Stage 2 (below): compare, then the v1_18 3h identity and G0 on split_on's code (the code committed).
cd /Users/vaibhav/Documents/Newproject
R=out/integration/tier2_split_v121_6dec; S=/private/tmp/claude-501/s/345198069233/scratchpad
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
if [[ "$1" == "runs" ]]; then
  python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_21 $R/runs/v121_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $S/tier2_frozen/crypto_MFT_arb_platform/src > $R/runs/v121_off_3h.log 2>&1
  python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_21 $R/runs/v121_tier2_on_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $S/tier2_on/crypto_MFT_arb_platform/src > $R/runs/v121_tier2_on_3h.log 2>&1
  python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_21 $R/runs/v121_tier2_split_on_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $S/split_on/crypto_MFT_arb_platform/src > $R/runs/v121_tier2_split_on_3h.log 2>&1
  exit 0
fi
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$S/split_on/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
for a, b, name in (('v121_off_3h', 'v121_tier2_on_3h', 'off_vs_tier2'), ('v121_tier2_on_3h', 'v121_tier2_split_on_3h', 'tier2_vs_tier2_split')):
    r = compare_sessions('$R/runs/' + a, '$R/runs/' + b)
    open('$R/runs/compare_' + name + '.json', 'w').write(json.dumps(r, indent=1, default=str))
    print(name, 'equal', r.get('equal'), r.get('files_compared'), 'different', r.get('different'))
" > $R/runs/compare_v121.log 2>&1
if [[ "$1" == "identity" ]]; then
  python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $R/gates/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $S/split_on/crypto_MFT_arb_platform/src > $R/gates/v118_off_3h.log 2>&1
  python3.12 -I -c "
import json, sys; sys.path.insert(0, '$S/split_on/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_3dec/v118_off_3h', '$R/gates/v118_off_3h')
open('$R/gates/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str))
print('v118_off_3h equal', r.get('equal'), r.get('files_compared'), 'different', r.get('different'))
" > $R/gates/compare.log 2>&1
  python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $R/gates/g0_hashes.txt 2>&1
  cat $R/gates/compare.log; tail -1 $R/gates/g0_hashes.txt
fi
cat $R/runs/compare_v121.log
