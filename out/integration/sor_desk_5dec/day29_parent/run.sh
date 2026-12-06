#!/bin/zsh
# User 7 Dec (item 8b): a second day for the USD 500k parent. 29 Oct (two venues: BYBIT rests, BINANCE hedges, the fixed pair), first 90 minutes, v1_22 + the same TWAP parent as the rec3v
# fixed_ctl arm (12 slices, 3600 s, D11/D12, behind IOC), size 735 SOL, venue cap 8000, capital bybit 300k / binance 400k: ASSUMED. Arms: off (no impact) and impact (first fit, PROXY).
# Code: the gate tree of this batch (sor_tree21 = committed heads after gates20). run_day.py adds the 29 Oct labels (quality REJECTED, clock UNKNOWN). EXPLORATORY. Sequential (RAM).
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sor_desk_5dec/day29_parent; T=/private/tmp/claude-501/s/706343286242/scratchpad/sor_tree21; F=$PWD/out/integration/sor_desk_5dec/funding_29oct
PARQ='sor.parent={"side":"buy","target_usd":500000,"purpose":"entry","duration_s":3600,"lookback_s":900,"cost_band_bps":15,"hedge_ratio":-1.0,"algo":{"name":"twap","slices":12,"jitter_seed":7,"behind_ioc":true},"reserve_at_admission":true,"admission_limits":true}'
C=(90 --size 735 --src $T/crypto_MFT_arb_platform/src --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl
   --set arb.max_venue_imbalance_base=8000 --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000 --set "$PARQ")
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/off $C --case day29_parent_off > $G/off.log 2>&1; echo "off rc=$?" >> $G/done.txt
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/impact $C --set 'impact={"level":3,"form":"volume","y":0.1132,"sigma_daily_bps":546.8,"daily_volume":37353992.0,"delta_volume":0.44,"permanent_fraction":0.25,"kernel":"exp","tau_s":30.0,"cross_bybit_to_binance":0.247,"cross_binance_to_bybit":0.16}' --case day29_parent_impact > $G/impact.log 2>&1; echo "impact rc=$?" >> $G/done.txt
