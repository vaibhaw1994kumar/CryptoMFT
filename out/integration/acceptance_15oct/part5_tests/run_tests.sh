#!/bin/zsh
# PART 5 (owner close-out order, 3 Dec): run each requirement row's own tests on the committed working copy; one junit + log per row group.
cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform
E=../out/integration/acceptance_15oct/part5_tests
run() { local name=$1; shift; PYTHONPATH=src python3.12 -m pytest -q -p no:cacheprovider --junitxml=$E/$name.xml "$@" > $E/$name.log 2>&1; echo "$name exit=$? $(tail -1 $E/$name.log)"; }
run REF02 tests/test_capabilities.py
run REF03 tests/test_perp_status_poll.py
run REF01_REF04 tests/test_execution_realism.py
run DAT01 tests/test_orchestration.py tests/test_watch_pipeline.py tests/test_dataset_manifest.py
run DAT03 tests/test_canonical_envelope.py tests/test_live_feed_a9.py
run DAT04 tests/test_adapters_pipeline.py
run DAT05 tests/test_orderbook.py tests/test_live_feed.py
run DAT07 tests/test_time_integrity.py
run ECO01 tests/test_fee_paths.py
run ECO03_ECO05 tests/test_transfers.py
run ECO06 tests/test_economic_ledger.py tests/test_economics_gate.py
run SDK01_SDK02 tests/test_config_schema.py tests/test_strategy_sdk.py tests/test_session_parity_synthetic.py
run SDK03 tests/test_release.py tests/test_sbom.py
run SDK05 tests/test_restart_resilience.py
run OMS01_OMS03 tests/test_oms.py tests/test_oms_amend.py tests/test_oms_order_tracking.py tests/test_order_states.py tests/test_order_state_parity.py
run EMS02 tests/test_rate_limits.py
run EMS03 tests/test_execution_layer.py tests/test_venue_selector.py
run GAP02 tests/test_markout_by_venue_role.py
PYTHONPATH=src python3.12 -m crypto_stat_arb.cli version > $E/SDK03_cli_version.txt 2>&1; echo "cli version exit=$?"
PYTHONPATH=src python3.12 -m crypto_stat_arb.cli health > $E/SDK03_cli_health.txt 2>&1; echo "cli health exit=$?"
git -C /Users/vaibhav/Documents/Newproject rev-parse --short HEAD > $E/heads.txt; git -C src/crypto_stat_arb rev-parse --short HEAD >> $E/heads.txt; git -C /Users/vaibhav/Documents/Newproject status --short -- crypto_MFT_arb_platform/src crypto_MFT_arb_platform/tests >> $E/heads.txt; git -C src/crypto_stat_arb status --short -uno >> $E/heads.txt
