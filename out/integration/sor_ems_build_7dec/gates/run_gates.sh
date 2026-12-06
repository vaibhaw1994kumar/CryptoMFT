#!/bin/zsh
# Build instructions of 7 Dec (owner: "Implement all the entire set of instructions"), rule 5: the gates of one commit. A run wrapper, no logic.
# Gate tree = git archive of the committed heads (outer + core) plus this item's files, in the scratchpad, so other sessions' uncommitted edits are not in it.
# An item's files are a snapshot taken when its code was finished: $S/<item>/core/... (relative to src/crypto_stat_arb) and $S/<item>/outer/... (relative to crypto_MFT_arb_platform).
# Usage: run_gates.sh ITEM ["<earlier items not yet committed, in commit order>"]   (their snapshots are laid down first, so the tree is the tree the commit will have)
# Tests: the 99 files of test_files.txt (-n 4), v1_18 3-hour identity against identity_baselines_3dec, G0, then the recorder timing file alone, then pair_<item>.sh. G1/G3 not run (owner's gate rule of 1 Dec).
ITEM=$1; PRIOR=(${=2})
R=/Users/vaibhav/Documents/Newproject; cd $R
S=/private/tmp/claude-501/s/370287075747/scratchpad/sorems_items
G=out/integration/sor_ems_build_7dec/gates/$ITEM; T=/private/tmp/claude-501/s/370287075747/scratchpad/sorems_tree_$ITEM
RB=$R/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
rm -rf $T; mkdir -p $T $G/runs
git archive HEAD crypto_MFT_arb_platform out/integration/day1 | tar -x -C $T
git -C crypto_MFT_arb_platform/src/crypto_stat_arb archive --prefix=crypto_MFT_arb_platform/src/crypto_stat_arb/ HEAD | tar -x -C $T
{ echo "outer $(git rev-parse --short HEAD)"; echo "core $(git -C crypto_MFT_arb_platform/src/crypto_stat_arb rev-parse --short HEAD)"; } > $G/tree.txt
for it in $PRIOR $ITEM; do
  [ -d $S/$it/core ] && cp -R $S/$it/core/. $T/crypto_MFT_arb_platform/src/crypto_stat_arb/
  [ -d $S/$it/outer ] && cp -R $S/$it/outer/. $T/crypto_MFT_arb_platform/
  echo "plus $it: $(cd $S/$it && find . -type f | sort | tr '\n' ' ')" >> $G/tree.txt
done
# Everything the tests read that the archive does not carry (data, recorded sessions, older results) is linked in, never copied: the tree's own code stays the archive plus the items' files.
for d in . out out/integration crypto_MFT_arb_platform; do
  for e in $R/$d/*(N); do n=${e:t}; [[ $n == _backups || -e $T/$d/$n ]] || ln -s $e $T/$d/$n; done
done
(cd $T/crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -p no:cacheprovider -n 4 $(cat $R/out/integration/sor_ems_build_7dec/gates/test_files.txt) > $R/$G/tests.out 2>&1; echo "tests rc=$?" >> $R/$G/tests.out)
C=(180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src)
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h $C > $G/runs/v118_off_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('out/integration/identity_baselines_3dec/v118_off_3h', '$G/runs/v118_off_3h')
open('$G/runs/compare_v118_off_3h.json', 'w').write(json.dumps(r, indent=1, default=str)); print('v118_off_3h', r.get('equal'), r.get('files_compared'), r.get('different'))
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
(cd $T/crypto_MFT_arb_platform && PYTHONPATH=src python3.12 -m pytest -q -p no:cacheprovider tests/test_live_feed_a9.py > $R/$G/tests_a9_alone.out 2>&1)
[ -x $R/out/integration/sor_ems_build_7dec/gates/pair_$ITEM.sh ] && $R/out/integration/sor_ems_build_7dec/gates/pair_$ITEM.sh $T $G > $G/pair.log 2>&1
echo "== $ITEM"; tail -2 $G/tests.out; cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt; tail -1 $G/tests_a9_alone.out; tail -3 $G/pair.log 2>/dev/null
