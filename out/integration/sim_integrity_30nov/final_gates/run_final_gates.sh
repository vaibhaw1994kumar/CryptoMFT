#!/bin/zsh
# Final gates (owner 2 Dec: "run the final G1 (-n 8, timing tests rerun alone) then G3 on a frozen copy of the committed code"): core dade37b, outer 071973b.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sim_integrity_30nov/final_gates; T=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treeFinal
(cd $T/crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -n 8 -q -rfE --continue-on-collection-errors -p no:cacheprovider tests > /Users/vaibhav/Documents/Newproject/$G/g1_pytest.log 2>&1)
(cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform && python3.12 scripts/compare_baselines.py tests ../$G/g1_pytest.log > ../$G/g1_compare.txt 2>&1)
python3.12 -c "
import json; d = json.load(open('$G/g1_compare.txt'))
ids = [l.split(' ', 1)[1].split(' - ')[0] for l in d.get('new_failures', [])]
open('$G/g1_new_failures.txt', 'w').write('\n'.join(ids))
" > /dev/null 2>&1
if [ -s $G/g1_new_failures.txt ]; then
  (cd $T/crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -rfE -p no:cacheprovider $(cat /Users/vaibhav/Documents/Newproject/$G/g1_new_failures.txt) > /Users/vaibhav/Documents/Newproject/$G/g1_rerun_alone.log 2>&1)
fi
echo done > $G/g1.done
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_9 $G/runs/g3 --size 1 --gross 5 --src $T/crypto_MFT_arb_platform/src > $G/runs/g3.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_28nov/g3_v19_1sol', '$G/runs/g3')
open('$G/runs/compare_g3.json', 'w').write(json.dumps(r, indent=1, default=str)); print('G3', r.get('equal'), r.get('files_compared'), r.get('different'))
" > $G/runs/compare_g3.log 2>&1
echo done > $G/all.done
cat $G/g1_compare.txt; tail -1 $G/g1_rerun_alone.log 2>/dev/null; cat $G/runs/compare_g3.log
