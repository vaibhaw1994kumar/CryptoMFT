#!/bin/zsh
# A4 measurement only (30 Nov): the snapSeed copy (the feeder's not-ready seeding on) run separately after a syntax slip in its debug line; the same runs and comparisons as run_identity.sh.
cd /Users/vaibhav/Documents/Newproject
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
n=snapSeed
SEED_LOG=/Users/vaibhav/Documents/Newproject/out/integration/sim_integrity_30nov/partA/a4_identity/runs/${n}_seeds.txt python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 /Users/vaibhav/Documents/Newproject/out/integration/sim_integrity_30nov/partA/a4_identity/runs/${n}_v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src /private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/partA/$n/src > /Users/vaibhav/Documents/Newproject/out/integration/sim_integrity_30nov/partA/a4_identity/runs/${n}_v118.log 2>&1 &
SEED_LOG=/Users/vaibhav/Documents/Newproject/out/integration/sim_integrity_30nov/partA/a4_identity/runs/${n}_seeds_g3.txt python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_9 /Users/vaibhav/Documents/Newproject/out/integration/sim_integrity_30nov/partA/a4_identity/runs/${n}_g3 --size 1 --gross 5 --src /private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/partA/$n/src > /Users/vaibhav/Documents/Newproject/out/integration/sim_integrity_30nov/partA/a4_identity/runs/${n}_g3.log 2>&1 &
wait
until [ -f /Users/vaibhav/Documents/Newproject/out/integration/sim_integrity_30nov/partA/a4_identity/all.done ]; do sleep 10; done
python3.12 -I -c "
import json, sys; sys.path.insert(0, '/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/partA/$n/src')
from new_backtest.session_replay import compare_sessions
for name, a, b in (('G3', 'out/integration/identity_baselines_28nov/g3_v19_1sol', '/Users/vaibhav/Documents/Newproject/out/integration/sim_integrity_30nov/partA/a4_identity/runs/${n}_g3'), ('v118_off_3h', 'out/integration/identity_baselines_28nov/v118_off_3h', '/Users/vaibhav/Documents/Newproject/out/integration/sim_integrity_30nov/partA/a4_identity/runs/${n}_v118_off_3h')):
    try: r = compare_sessions(a, b)
    except Exception as e: r = {'error': repr(e)}
    open('/Users/vaibhav/Documents/Newproject/out/integration/sim_integrity_30nov/partA/a4_identity/runs/compare_${n}_' + name + '.json', 'w').write(json.dumps(r, indent=1, default=str)); print('$n', name, r.get('equal'), r.get('files_compared'), r.get('different'), r.get('error', ''))
" > /Users/vaibhav/Documents/Newproject/out/integration/sim_integrity_30nov/partA/a4_identity/runs/compare_seed.log 2>&1
echo done > /Users/vaibhav/Documents/Newproject/out/integration/sim_integrity_30nov/partA/a4_identity/seed.done
