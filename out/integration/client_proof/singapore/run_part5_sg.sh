#!/bin/bash
# Client proof, Singapore second-host run (coordinator, owner 3 Dec): the 15 Oct requirement row tests of PART 5 (same groups as
# out/integration/acceptance_15oct/part5_tests/run_tests.sh) on the Singapore VM's frozen copy of the committed heads (~/cmft_sg, outer 93124c1 / core 3884247).
# Read-only on the code: no bytecode, no pytest cache; outputs only in ~/cmft_sg_checks/part5. One worker, nice 10. Never touches /opt/cryptomft or its service.
set -u
E=~/cmft_sg_checks/part5
mkdir -p "$E"
cd ~/cmft_sg/crypto_MFT_arb_platform
PY=/opt/cryptomft/venv/bin/python
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src
run() { local name=$1; shift; nice -n 10 $PY -B -m pytest -q -p no:cacheprovider --junitxml=$E/$name.xml "$@" > $E/$name.log 2>&1; echo "$name exit=$? $(tail -1 $E/$name.log)" | tee -a $E/summary.txt; }
: > $E/summary.txt
echo "host $(hostname) start $(date -u +%FT%TZ) python $($PY -V 2>&1)" | tee -a $E/summary.txt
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
nice -n 10 $PY -B -m crypto_stat_arb.cli version > $E/SDK03_cli_version.txt 2>&1; echo "cli version exit=$?" | tee -a $E/summary.txt
nice -n 10 $PY -B -m crypto_stat_arb.cli health > $E/SDK03_cli_health.txt 2>&1; echo "cli health exit=$?" | tee -a $E/summary.txt
echo "end $(date -u +%FT%TZ)" | tee -a $E/summary.txt
