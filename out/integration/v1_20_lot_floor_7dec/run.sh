#!/bin/zsh
# User 7 Dec ("Yes, with a re-measure"): v1_20 before (committed, a6f85f70: maker.fill_lot_floor off) vs after (9ee95a23: on). 29 Oct full day (run_day.py; quality REJECTED, clock UNKNOWN),
# as tier3_onoff_6dec ran v1_20: size 100 (gross 500, capital 25000 per venue, the 6 Dec size sweep) and size 1 (the control: 0 off-grid fills on 6 Dec), hedge-min-notional 5, the in-sample
# regime boundaries, settled funding from sor_desk_5dec/funding_29oct. Trees: v120_before = git archive outer 1577bb9 / core 879bb95; v120_after = the same + this order's diff. Sequential (8 GB Mac). EXPLORATORY.
cd /Users/vaibhav/Documents/Newproject
G=out/integration/v1_20_lot_floor_7dec; SP=/private/tmp/claude-501/s/706343286242/scratchpad; F=$PWD/out/integration/sor_desk_5dec/funding_29oct
COMMON=(--hedge-min-notional 5 --regime-boundaries crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
        --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl)
S100=(--size 100 --gross 500 --set margin.venues.bybit.initial_capital=25000 --set margin.venues.binance.initial_capital=25000)
S1=(--size 1)
for arm in before_100 after_100 before_1 after_1; do
  T=$SP/v120_${arm%_*}; [[ $arm == *_100 ]] && SZ=($S100) || SZ=($S1)
  python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $G/$arm $SZ $COMMON --src $T/crypto_MFT_arb_platform/src --case v120_lotf_$arm > $G/$arm.log 2>&1
  echo "$arm rc=$? $(date -u +%H:%M:%S)" >> $G/done.txt
done
