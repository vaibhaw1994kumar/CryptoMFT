#!/bin/zsh
# Owner 6 Dec (EMS and routing order, "close these" step 1): oms.book_gate_rule valid_pair through the normal paper / testnet factory (live_paper_setup refusal dropped; LiveOrderBookService
# min_valid_books keyword; LivePaperSession passes 2 under valid_pair). Gate tree = git archive of the committed heads current heads + only this diff (outer scripts/load_test.py, tests/test_load_degradation.py; tree refreshed from HEAD;
# outer src/new_backtest/session_replay.py, tests/test_paper_queue_sim.py), scratchpad sor_tree14. Gates: tests (the gates10 list of 99 files), v1_18 3h identity vs identity_baselines_3dec, G0.
# G1/G3 not run. No smoke (no profile sets the rule in paper; the testnet start needs keys and the owner's yes).
cd /Users/vaibhav/Documents/Newproject
G=out/integration/ems_routing_4dec/gates_burst_count; T=/private/tmp/claude-501/s/706343286242/scratchpad/sor_tree14
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
(cd $T/crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -p no:cacheprovider -n 6 $(cat /Users/vaibhav/Documents/Newproject/$G/test_files.txt) > /Users/vaibhav/Documents/Newproject/$G/tests.out 2>&1; echo "tests rc=$?" >> /Users/vaibhav/Documents/Newproject/$G/tests.out)
C=(180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src)
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h $C > $G/runs/v118_off_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_3dec/v118_off_3h', '$G/runs/v118_off_3h')
open('$G/runs/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str)); print('v118_off_3h', r.get('equal'), r.get('files_compared'), r.get('different'))
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt
