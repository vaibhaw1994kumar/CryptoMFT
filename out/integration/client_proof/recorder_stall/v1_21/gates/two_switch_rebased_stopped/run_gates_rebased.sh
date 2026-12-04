#!/bin/zsh
# Rerun on the heads that landed during the first gate (outer bb58749, core 544df9a: another session's unwind_maker_venue_first follow-up, no file in common) with this batch's core already committed (0971579).
# v1_21 (owner 4 Dec: close worker "Yes, turn it on" + the I/O thread for the VM paper test): profile v1_21, feed_health keys recorder_close_worker / recorder_io_thread, paper mapping, TEST lifecycle; wrapper close worker on. Gates:
# on committed heads (outer bb58749, core 0971579, git archive) + this batch's files. G1/G3 not run.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/client_proof/recorder_stall/v1_21/gates/rebased; mkdir -p $G/runs; T=/private/tmp/claude-501/s/635364759725/scratchpad/v121_gate_tree_rebased
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
rm -rf $T && mkdir -p $T
git archive bb58749 crypto_MFT_arb_platform | tar -x -C $T
mkdir -p $T/crypto_MFT_arb_platform/src/crypto_stat_arb && (cd crypto_MFT_arb_platform/src/crypto_stat_arb && git archive 0971579 | tar -x -C $T/crypto_MFT_arb_platform/src/crypto_stat_arb)
for f in config.py paper_live.py; do cp crypto_MFT_arb_platform/src/crypto_stat_arb/$f $T/crypto_MFT_arb_platform/src/crypto_stat_arb/; done
for f in profiles/perp_perp_maker_taker_v1_21.yaml tests/test_feed_health.py tests/test_core_accounting.py tests/test_session_replay.py; do cp crypto_MFT_arb_platform/$f $T/crypto_MFT_arb_platform/$f; done
echo "$(date -u) committed heads outer bb58749 + core 0971579 (git archive), overlaid with: core config.py paper_live.py; outer profiles/perp_perp_maker_taker_v1_21.yaml tests/test_feed_health.py tests/test_core_accounting.py tests/test_session_replay.py" > $G/tree_frozen_at.txt
(cd $T && shasum -a 256 crypto_MFT_arb_platform/src/crypto_stat_arb/{config,paper_live}.py crypto_MFT_arb_platform/profiles/perp_perp_maker_taker_v1_21.yaml crypto_MFT_arb_platform/tests/{test_feed_health,test_core_accounting,test_session_replay}.py) >> $G/tree_frozen_at.txt
TESTS=(tests/test_account_fee_check.py tests/test_canonical_envelope.py tests/test_cross_venue.py tests/test_execution_realism.py tests/test_feed_failures.py tests/test_failure_injection.py tests/test_forward_testnet_calibration.py tests/test_feed_health.py tests/test_incident_capture.py tests/test_maker_execution_path.py tests/test_live_feed.py tests/test_load_degradation.py tests/test_live_feed_a9.py tests/test_market_data_p2.py tests/test_okx_demo_k3.py tests/test_paper_queue_sim.py tests/test_perpetual_path.py tests/test_session_limits_startup.py tests/test_single_candidate.py tests/test_raw_capture.py tests/test_recovery_paths.py tests/test_recorded_replay_order.py tests/test_reconnect_alarm.py tests/test_rest_reconcile.py tests/test_replay_order.py tests/test_session_breaker.py tests/test_session_audit_inputs.py tests/test_stage_counts.py tests/test_time_integrity.py tests/test_watch_pipeline.py tests/test_perp_status_poll.py tests/test_private_stream.py tests/test_rate_limits.py tests/test_restart_resilience.py tests/test_session_replay.py tests/test_single_candidate.py tests/test_core_accounting.py tests/test_execution_layer.py tests/test_oms_amend.py tests/test_phase3.py tests/test_requote.py tests/test_safe_config.py tests/test_wp7_profiles.py tests/test_audit_decision_a.py tests/test_monitoring.py tests/test_core_hedge_scenarios.py)
(cd $T/crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -p no:cacheprovider $TESTS) > $G/targeted_tests.txt 2>&1
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $G/runs/v118_off_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_3dec/v118_off_3h', '$G/runs/v118_off_3h')
open('$G/runs/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str))
print('v118_off_3h', 'equal', r.get('equal'), r.get('files_compared'), 'different', r.get('different'))
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
tail -1 $G/targeted_tests.txt; grep -E "^FAILED|^ERROR" $G/targeted_tests.txt | head; cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt; grep -E 'FAIL' $G/g0_hashes.txt | head -5
