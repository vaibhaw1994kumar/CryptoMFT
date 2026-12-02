#!/bin/zsh
# The owner skipped G3 (2 Dec, "save it for before push"): run_final_gates.sh was stopped by PID before G3; this finishes G1 only (compare, then new failures rerun alone).
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sim_integrity_30nov/final_gates; T=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treeFinal
while kill -0 13901 2>/dev/null; do sleep 15; done
(cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform && python3.12 scripts/compare_baselines.py tests ../$G/g1_pytest.log > ../$G/g1_compare.txt 2>&1)
python3.12 -c "
import json; d = json.load(open('$G/g1_compare.txt'))
ids = [l.split(' ', 1)[1].split(' - ')[0] for l in d.get('new_failures', [])]
open('$G/g1_new_failures.txt', 'w').write('\n'.join(ids))
"
if [ -s $G/g1_new_failures.txt ]; then
  (cd $T/crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -rfE -p no:cacheprovider $(cat /Users/vaibhav/Documents/Newproject/$G/g1_new_failures.txt) > /Users/vaibhav/Documents/Newproject/$G/g1_rerun_alone.log 2>&1)
fi
echo done > $G/g1.done
cat $G/g1_compare.txt; tail -1 $G/g1_pytest.log; cat $G/g1_new_failures.txt; tail -3 $G/g1_rerun_alone.log 2>/dev/null
