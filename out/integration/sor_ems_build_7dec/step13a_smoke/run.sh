#!/bin/zsh
# Step 13a smoke (owner 10 Dec "yes build 13a and 2.4 as proposed"): a run wrapper, no logic. 29 Oct, first 30 minutes, v1_22 (TEST profile), the day29_parent settings, simulated fills, EXPLORATORY.
# one     = sor.parent  (one TWAP parent, USD 100k, 6 slices over 900 s, lookback 300 s)
# one_as_list = sor.parents with that same parent named "a" (must equal `one`)
# two     = sor.parents: a (as above, priority 1) and b (USD 50k, 4 slices, priority 0, child_max_age_s 150 = a's default; without it the start refuses: two_refused_lifetime.log)
# ARM=two runs only that arm
# Usage: run.sh SRC (a frozen copy of crypto_MFT_arb_platform/src)
SRC=$1; cd /Users/vaibhav/Documents/Newproject
G=out/integration/sor_ems_build_7dec/step13a_smoke; F=$PWD/out/integration/sor_desk_5dec/funding_29oct
A='{"side":"buy","target_usd":100000,"purpose":"entry","duration_s":900,"lookback_s":300,"cost_band_bps":15,"hedge_ratio":-1.0,"algo":{"name":"twap","slices":6,"jitter_seed":7,"behind_ioc":true},"reserve_at_admission":true,"admission_limits":true}'
B='{"name":"b","priority":0,"side":"buy","target_usd":50000,"purpose":"entry","duration_s":900,"lookback_s":300,"cost_band_bps":15,"hedge_ratio":-1.0,"algo":{"name":"twap","slices":4,"jitter_seed":3,"behind_ioc":true,"child_max_age_s":150},"reserve_at_admission":true,"admission_limits":true}'
AN=${A/\{/\{\"name\":\"a\",}; AP=${A/\{/\{\"name\":\"a\",\"priority\":1,}
C=(30 --size 735 --src $SRC --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl
   --set arb.max_venue_imbalance_base=8000 --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000)
[ "$ARM" = two ] || python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/one $C --set "sor.parent=$A" --case s13a_one > $G/one.log 2>&1; echo "one rc=$?" >> $G/done.txt
[ "$ARM" = two ] || python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/one_as_list $C --set "sor.parents=[$AN]" --case s13a_one_as_list > $G/one_as_list.log 2>&1; echo "one_as_list rc=$?" >> $G/done.txt
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/two $C --set "sor.parents=[$AP,$B]" --case s13a_two > $G/two.log 2>&1; echo "two rc=$?" >> $G/done.txt
echo "all done $(date -u)" >> $G/done.txt
