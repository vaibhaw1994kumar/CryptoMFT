#!/bin/zsh
# Rerun on the heads that landed after the first gate (outer 6f93ff8, core a5fa925: another session's residual_policy switch, no file overlap), so the committed combination is gated.
# Recorder I/O thread (owner 4 Dec: "fix the event retention first, then the I/O thread"): switch recorder_io_thread (OFF). Acceptance (f): targeted tests, v1_18 3h identity, G0 with the switch off,
# on committed heads (outer 6f93ff8, core a5fa925, git archive) + this batch's files. G1/G3 not run.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/client_proof/recorder_stall/io_thread/gates/rebased; mkdir -p $G/runs; T=/private/tmp/claude-501/s/635364759725/scratchpad/io_gate_tree_rebased
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
rm -rf $T && mkdir -p $T
git archive 6f93ff8 crypto_MFT_arb_platform | tar -x -C $T
mkdir -p $T/crypto_MFT_arb_platform/src/crypto_stat_arb && (cd crypto_MFT_arb_platform/src/crypto_stat_arb && git archive a5fa925 | tar -x -C $T/crypto_MFT_arb_platform/src/crypto_stat_arb)
for f in live_feed.py raw_capture.py session.py paper_live.py; do cp crypto_MFT_arb_platform/src/crypto_stat_arb/$f $T/crypto_MFT_arb_platform/src/crypto_stat_arb/; done
for f in tests/test_live_feed_a9.py tests/test_incident_capture.py tests/test_recorded_replay_order.py scripts/stress_feed.py; do cp crypto_MFT_arb_platform/$f $T/crypto_MFT_arb_platform/$f; done
echo "$(date -u) committed heads outer 6f93ff8 + core a5fa925 (git archive), overlaid with: core live_feed.py raw_capture.py session.py paper_live.py; outer tests/test_live_feed_a9.py tests/test_incident_capture.py tests/test_recorded_replay_order.py scripts/stress_feed.py" > $G/tree_frozen_at.txt
(cd $T && shasum -a 256 crypto_MFT_arb_platform/src/crypto_stat_arb/{live_feed,raw_capture,session,paper_live}.py crypto_MFT_arb_platform/tests/{test_live_feed_a9,test_incident_capture,test_recorded_replay_order}.py crypto_MFT_arb_platform/scripts/stress_feed.py) >> $G/tree_frozen_at.txt
TESTS=(tests/test_account_fee_check.py tests/test_canonical_envelope.py tests/test_cross_venue.py tests/test_execution_realism.py tests/test_feed_failures.py tests/test_failure_injection.py tests/test_forward_testnet_calibration.py tests/test_feed_health.py tests/test_incident_capture.py tests/test_maker_execution_path.py tests/test_live_feed.py tests/test_load_degradation.py tests/test_live_feed_a9.py tests/test_market_data_p2.py tests/test_okx_demo_k3.py tests/test_paper_queue_sim.py tests/test_perpetual_path.py tests/test_session_limits_startup.py tests/test_single_candidate.py tests/test_raw_capture.py tests/test_recovery_paths.py tests/test_recorded_replay_order.py tests/test_reconnect_alarm.py tests/test_rest_reconcile.py tests/test_replay_order.py tests/test_session_breaker.py tests/test_session_audit_inputs.py tests/test_stage_counts.py tests/test_time_integrity.py tests/test_watch_pipeline.py tests/test_perp_status_poll.py tests/test_private_stream.py tests/test_rate_limits.py tests/test_restart_resilience.py tests/test_session_replay.py)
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
