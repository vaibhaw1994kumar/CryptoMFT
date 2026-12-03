#!/bin/zsh
# Coordinator decision 1 (owner 3 Dec: "yes, use your recommendations for all decisions"): the 29 Oct breaker trip at 20:54:13 with recorded_truth_books ON, breaker.count_per_maker_order
# OFF vs ON. v1_18 (81a7e92d) + recorded_truth_books, the design session's command shape (--dataset none), cut at 674 min from the recording start (09:56:52 -> about 21:10:52 UTC). Two in parallel.
set -u
S=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treeBreaker
SRC=$S/crypto_MFT_arb_platform/src
M=/Users/vaibhav/Documents/Newproject
OUT=$M/out/integration/owner_items_3dec/breaker_per_maker/runs
SES=$M/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42
RB=$M/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
mkdir -p $OUT
cd $S
run() {
  local name=$1; shift
  echo "$(date +%T) start $name"
  python3.12 -I -B -c "
import sys; sys.path.insert(0, '$SRC')
from new_backtest.batch_backtest import main
raise SystemExit(main(['session', 'perp_perp_maker_taker_v1_18', '$OUT/$name', '674', '--size', '1', '--hedge-min-notional', '5', '--regime-boundaries', '$RB', '--s0-audit',
  '--recording', '$SES', '--date', '2026-10-29', '--dataset', 'none', '--case', 'breaker_' + '$name', '--set', 'recorded_truth_books=true'] + sys.argv[1:]))
" "$@" > $OUT/$name.log 2>&1
  echo "$(date +%T) rc $? $name"
}
run truth_off &
run truth_on --set breaker.count_per_maker_order=true &
wait
echo "$(date +%T) ALL DONE"
