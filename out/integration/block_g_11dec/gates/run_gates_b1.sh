#!/bin/bash
# Block G gate wrapper (no logic): the targeted tests, then the v1_18 3-hour identity run, then the two G8f smoke arms. Run from Newproject/.
G=$PWD/out/integration/block_g_11dec/gates
TAG=${1:-b1}
(cd crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -p no:cacheprovider tests/test_config_schema.py tests/test_core_hedge_scenarios.py tests/test_fill_triggered.py tests/test_oms.py tests/test_oms_amend.py \
 tests/test_oms_order_tracking.py tests/test_oms_unwind_alarm.py tests/test_phase3.py tests/test_profile_config.py tests/test_session_*.py tests/test_venue_selector.py tests/test_audit_decision_a.py \
 tests/test_cryptomft_sdk_surface.py tests/test_d5c_rules.py tests/test_depth_quality.py tests/test_execution_contract.py tests/test_execution_layer.py tests/test_hedge_fixed_cap.py tests/test_integration_scenarios.py \
 tests/test_ioc_engine.py tests/test_ioc_policy.py tests/test_monitoring.py tests/test_requote.py tests/test_restart_resilience.py tests/test_single_candidate.py tests/test_wp7_profiles.py tests/test_impact_fit.py \
 > $G/tests_$TAG.txt 2>&1; echo "rc=$? $(date -u)" > $G/tests_$TAG.done) &
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/v118_3h_$TAG 180 --size 1 --hedge-min-notional 5 --regime-boundaries $PWD/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json --s0-audit > $G/v118_3h_$TAG.log 2> $G/v118_3h_$TAG.err
echo "rc=$? $(date -u)" > $G/v118_3h_$TAG.done
wait
