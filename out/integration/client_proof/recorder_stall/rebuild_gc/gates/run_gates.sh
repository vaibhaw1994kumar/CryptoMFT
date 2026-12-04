#!/bin/zsh
# Owner 5 Dec: "freeze garbage collection during the rebuild, unfreeze after. Nothing else." Gates on committed heads outer a3d2b5f + core bef5200 (git archive) + this batch; parallel (owner: "accelerate gates"). G1/G3 not run.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/client_proof/recorder_stall/rebuild_gc/gates; T=/private/tmp/claude-501/s/635364759725/scratchpad/rebuild_gc_gate_tree
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
rm -rf $T && mkdir -p $T
git archive a3d2b5f crypto_MFT_arb_platform | tar -x -C $T
mkdir -p $T/crypto_MFT_arb_platform/src/crypto_stat_arb && (cd crypto_MFT_arb_platform/src/crypto_stat_arb && git archive bef5200 | tar -x -C $T/crypto_MFT_arb_platform/src/crypto_stat_arb)
cp crypto_MFT_arb_platform/src/crypto_stat_arb/paper_live.py $T/crypto_MFT_arb_platform/src/crypto_stat_arb/
for f in tests/test_recorded_replay_order.py scripts/stress_feed.py; do cp crypto_MFT_arb_platform/$f $T/crypto_MFT_arb_platform/$f; done
echo "$(date -u) committed heads outer a3d2b5f + core bef5200 (git archive), overlaid with: core paper_live.py; outer tests/test_recorded_replay_order.py scripts/stress_feed.py" > $G/tree_frozen_at.txt
(cd $T && shasum -a 256 crypto_MFT_arb_platform/src/crypto_stat_arb/paper_live.py crypto_MFT_arb_platform/tests/test_recorded_replay_order.py crypto_MFT_arb_platform/scripts/stress_feed.py) >> $G/tree_frozen_at.txt
TESTS=(tests/test_recorded_replay_order.py tests/test_paper_queue_sim.py tests/test_single_candidate.py tests/test_feed_health.py tests/test_live_feed.py tests/test_live_feed_a9.py tests/test_incident_capture.py tests/test_forward_testnet_calibration.py tests/test_restart_resilience.py tests/test_recovery_paths.py tests/test_session_replay.py tests/test_core_accounting.py tests/test_feed_failures.py tests/test_raw_capture.py tests/test_stage_counts.py tests/test_replay_order.py tests/test_private_stream.py tests/test_okx_demo_k3.py)
(cd $T/crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -p no:cacheprovider $TESTS) > $G/targeted_tests.txt 2>&1 &
TP=$!
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $G/runs/v118_off_3h.log 2>&1 &
IP=$!
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
wait $IP
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_3dec/v118_off_3h', '$G/runs/v118_off_3h')
open('$G/runs/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str))
print('v118_off_3h', 'equal', r.get('equal'), r.get('files_compared'), 'different', r.get('different'))
" > $G/runs/compare.log 2>&1
wait $TP
tail -1 $G/targeted_tests.txt; grep -E "^FAILED|^ERROR" $G/targeted_tests.txt | head; cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt; grep -E 'FAIL' $G/g0_hashes.txt | head -5
