#!/bin/zsh
# A5 group G1 (1 Dec; owner's gate plan: one full G1 per group before its commit; also covers A2): the full suite in the frozen A5 copy, against the 93 baseline.
cd /private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treeA5/crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -rfE --continue-on-collection-errors -p no:cacheprovider tests > /Users/vaibhav/Documents/Newproject/out/integration/sim_integrity_30nov/a5/gates/g1_pytest.log 2>&1
cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform && python3.12 scripts/compare_baselines.py tests ../out/integration/sim_integrity_30nov/a5/gates/g1_pytest.log > ../out/integration/sim_integrity_30nov/a5/gates/g1_compare.txt 2>&1
echo done > /Users/vaibhav/Documents/Newproject/out/integration/sim_integrity_30nov/a5/gates/g1.done
