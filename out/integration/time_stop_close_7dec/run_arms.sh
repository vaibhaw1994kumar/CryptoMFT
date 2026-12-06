#!/bin/zsh
# Owner 7 Dec ("Yes, run it"): the time-stop close trigger on the candidate v1_20, full 29 Oct day, 1 SOL clip. A run wrapper, no logic.
# off      = v1_20 as written (close_triggers [edge])
# ts       = + arb.close_triggers ["edge","time_stop"]                       (max_pair_hold_s 3600 as in the profile, ASSUMED)
# ts_keep  = ts + arb.close_withdraw edge_closes_only                         (a time-stop quote is not withdrawn by the edge test)
cd /Users/vaibhav/Documents/Newproject
D=out/integration/time_stop_close_7dec; S=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/src
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
C=(--size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $S)
P=perp_perp_maker_taker_v1_20
python3.12 -I out/integration/day1/run_day.py $P $D/runs/off $C > $D/runs/off.log 2>&1 &
python3.12 -I out/integration/day1/run_day.py $P $D/runs/ts $C --set 'arb.close_triggers=["edge","time_stop"]' --case time_stop_close > $D/runs/ts.log 2>&1 &
python3.12 -I out/integration/day1/run_day.py $P $D/runs/ts_keep $C --set 'arb.close_triggers=["edge","time_stop"]' --set arb.close_withdraw=edge_closes_only --case time_stop_close_kept > $D/runs/ts_keep.log 2>&1 &
jobs -p > $D/runs/pids.txt
wait
for a in off ts ts_keep; do echo "$a $(tail -1 $D/runs/$a.log | cut -c1-200)"; done
