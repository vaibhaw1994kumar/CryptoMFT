#!/bin/zsh
# User 7 Dec ("Yes, fix it here"): the maker.fill_lot_floor reported-cumulative fix on real fills. 29 Oct, the same arm as `off` (run.sh: v1_22 + the USD 500k TWAP parent, fixed pair,
# size 735, cap 8000, capital 300k/400k ASSUMED, first 90 min) plus --set maker.fill_lot_floor=true: lotf_old on sor_tree21 (committed code before the fix), lotf_fix on sor_tree22 (the fix).
# No impact. EXPLORATORY. Sequential (RAM).
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sor_desk_5dec/day29_parent; SP=/private/tmp/claude-501/s/706343286242/scratchpad; F=$PWD/out/integration/sor_desk_5dec/funding_29oct
PARQ='sor.parent={"side":"buy","target_usd":500000,"purpose":"entry","duration_s":3600,"lookback_s":900,"cost_band_bps":15,"hedge_ratio":-1.0,"algo":{"name":"twap","slices":12,"jitter_seed":7,"behind_ioc":true},"reserve_at_admission":true,"admission_limits":true}'
for arm tree in lotf_old sor_tree21 lotf_fix sor_tree22; do
  T=$SP/$tree
  C=(90 --size 735 --src $T/crypto_MFT_arb_platform/src --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl
     --set arb.max_venue_imbalance_base=8000 --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000 --set "$PARQ" --set maker.fill_lot_floor=true)
  python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/$arm $C --case day29_parent_$arm > $G/$arm.log 2>&1; echo "$arm ($tree) rc=$?" >> $G/done_lotf.txt
done
