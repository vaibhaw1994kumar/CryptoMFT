#!/bin/zsh
# Coordinator relay (owner 3 Dec: "yes, send both to the build session"): which of the four extra switches makes the design session's all_on run trip the breaker at 20:54:13?
# Each run = the design session's repin_set (tokyo_host_measured + arb_ticks_from_dataset) + ONE switch, their exact command (out/integration/measure29_3dec/run_short.sh), their code
# (git archive 3c71d13 / 212940f, v1_18 f2f2f096), cut at 659 minutes from the recording start (09:56:52 -> about 20:55:52 UTC). Two at a time. EXPLORATORY, 1 SOL.
set -u
S=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treeM29
SRC=$S/crypto_MFT_arb_platform/src
M=/Users/vaibhav/Documents/Newproject
OUT=$M/out/integration/owner_items_3dec/breaker_trip_switches/runs
SES=$M/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42
RB=$M/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
FH=$M/out/integration/c4_30oct_fullday_funding/funding_history
mkdir -p $OUT
cd $S
run() {   # run NAME [extra args...]
  local name=$1; shift
  [ -f $OUT/$name.done ] && return 0
  echo "$(date +%T) start $name"
  python3.12 -I -B -c "
import sys; sys.path.insert(0, '$SRC')
from new_backtest.batch_backtest import main
args = sys.argv[1:]
raise SystemExit(main(['session', 'perp_perp_maker_taker_v1_18', '$OUT/$name', '659', '--size', '1', '--hedge-min-notional', '5', '--regime-boundaries', '$RB', '--s0-audit',
  '--recording', '$SES', '--date', '2026-10-29', '--dataset', 'none', '--funding-rates', '$FH/funding_BINANCE_SOLUSDT_20261030.jsonl', '--funding-rates', '$FH/funding_BYBIT_SOLUSDT_20261030.jsonl',
  '--recording-quality', '--case', 'trip_' + '$name',
  '--set', 'equity_curve=true', '--set', 'markout_resolve=exact', '--set', 'markout_mid_max_age_s=2.0',
  '--set', 'latency_preset=tokyo_host_measured', '--set', 'timing.from_latency_preset=tokyo_host_measured', '--set', 'arb_ticks_from_dataset=true'] + args))
" "$@" > $OUT/$name.log 2>&1
  echo $? > $OUT/$name.done
  echo "$(date +%T) rc $(cat $OUT/$name.done) $name"
}
{ run truth_books --set recorded_truth_books=true; run equal_time --set session_equal_time_policy=true; } &
{ run cancel_basis --set session_cancel_time_basis=true; run keepalive --keepalive-notes; } &
wait
echo "$(date +%T) ALL DONE"
