#!/bin/zsh
# Part A batch (30 Nov): G1 on the working tree (A1 fix, A4 feeder, tests for A1-A7; plus the uncommitted duplicates clean-up and OKX User-Agent it builds on), then G0.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sim_integrity_30nov/partA/gates
(cd crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -rfE --continue-on-collection-errors -p no:cacheprovider tests > ../$G/g1_pytest.log 2>&1; python3.12 scripts/compare_baselines.py tests ../$G/g1_pytest.log > ../$G/g1_compare.txt 2>&1)
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
echo done > $G/all.done
