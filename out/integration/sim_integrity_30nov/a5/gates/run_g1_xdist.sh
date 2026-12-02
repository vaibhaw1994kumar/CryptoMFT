#!/bin/zsh
# xdist check (1 Dec; coordinator relaying the owner's "Yes, install it"): the same full suite on the same frozen A5 copy, with -n 8.
# Compare the failure SET with the serial run (g1_pytest.log) and with the 93 baseline.
T=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treeA5/crypto_MFT_arb_platform
G=/Users/vaibhav/Documents/Newproject/out/integration/sim_integrity_30nov/a5/gates
cd $T && PYTHONPATH=src python3.12 -m pytest -n 8 -q -rfE --continue-on-collection-errors -p no:cacheprovider tests > $G/g1_xdist_pytest.log 2>&1
cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform && python3.12 scripts/compare_baselines.py tests $G/g1_xdist_pytest.log > $G/g1_xdist_compare.txt 2>&1
echo done > $G/g1_xdist.done
