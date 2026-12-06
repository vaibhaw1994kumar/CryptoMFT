#!/bin/zsh
# Batch 2 (owner 6 Dec, venue docs check): Bybit self-match values (EC_BySelfMatch / EC_StopBySelfMatch / cancelType CancelBySmp) and createType ADL / takeover names.
# Gate tree = git archive of the pushed heads core e26fce7 / outer c1f6348 + only this diff (core venue_semantics_perp.py, private_stream.py, testnet.py, order_state_machine.py;
# outer tests/test_private_stream.py), scratchpad sor_tree17. Gates: tests (the 26 files that import testnet / venue_semantics_perp / private_stream), v1_18 3h identity, G0. G1/G3 not run.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sor_desk_5dec/gates16; T=/private/tmp/claude-501/s/706343286242/scratchpad/sor_tree17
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
