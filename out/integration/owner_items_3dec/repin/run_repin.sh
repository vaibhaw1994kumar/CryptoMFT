#!/bin/zsh
# v1_18 re-pin (owner 3 Dec, items 1, 2, 3, 7): before (committed heads, v1_18 f2f2f096) and after (the same + the edited v1_18 + the paper tick wiring) on the 3-hour window and the full 29 Oct day.
cd /Users/vaibhav/Documents/Newproject
R=out/integration/owner_items_3dec/repin; mkdir -p $R/runs_ok; S=/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
run() {  # name tree minutes
  echo "$(date +%T) start $1"
  python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $R/runs_ok/$1 $3 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $S/$2/crypto_MFT_arb_platform/src > $R/runs_ok/$1.log 2>&1
  echo "$(date +%T) rc $? $1"
}
run before_3h treeRepinBefore 180
run after_3h treeRepinAfter 180
run after_day treeRepinAfter
run before_day treeRepinBefore
echo "$(date +%T) ALL DONE"
