#!/bin/zsh
# Coordinator 4 Dec (owner "Yes, fix and rerun"): OKX rows 51006/51169 (core venue_semantics_perp.py) + proof 5b drill fixes (case 8 hedge book held, case 7b ioc_retry). Targeted tests, v1_18 3h identity vs identity_baselines_3dec, G0; committed heads + this batch. G1/G3 not run (owner rule).
cd /Users/vaibhav/Documents/Newproject
G=out/integration/client_proof/proof_5b/gates; T=/private/tmp/claude-501/s/370287075747/scratchpad/p5b_fix_tree
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
(cd $T/crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -p no:cacheprovider tests/test_okx_demo_k3.py tests/test_perp_venue_semantics.py tests/test_perpetual_path.py tests/test_restart_resilience.py tests/test_paper_queue_sim.py tests/test_session_breaker.py tests/test_session_limits_startup.py tests/test_audit_decision_a.py) > $G/targeted_tests.txt 2>&1
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $G/runs/v118_off_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_3dec/v118_off_3h', '$G/runs/v118_off_3h')
open('$G/runs/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str))
print('v118_off_3h', 'equal', r.get('equal'), r.get('files_compared'), 'different', r.get('different'))
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
tail -1 $G/targeted_tests.txt; cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt; grep -E 'FAIL' $G/g0_hashes.txt | head -5
