#!/bin/zsh
# Step 1a on/off pair: the switch is read only by a parent order, so both arms carry the same TWAP parent (the day29_parent arguments of 7 Dec: USD 500k buy, 12 slices, 3600 s, behind IOC;
# size 735 SOL, venue cap 8000 SOL, capital bybit 300k / binance 400k: ASSUMED). Profile v1_22 (TEST: v1_20 plus the sor block a parent needs; v1_20 itself has no sor block). 29 Oct, first 180 minutes.
# on = + sor.parent.child_caps {band_usd 50000, printed_window_s 60} (ASSUMED: the desk's largest child; a one-minute print window). EXPLORATORY, mechanics only.
T=$1; G=$2; R=/Users/vaibhav/Documents/Newproject; cd $R; F=$R/out/integration/sor_desk_5dec/funding_29oct
P='"side":"buy","target_usd":500000,"purpose":"entry","duration_s":3600,"lookback_s":900,"cost_band_bps":15,"hedge_ratio":-1.0,"algo":{"name":"twap","slices":12,"jitter_seed":7,"behind_ioc":true},"reserve_at_admission":true,"admission_limits":true'
C=(180 --size 735 --src $T/crypto_MFT_arb_platform/src --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl
   --set arb.max_venue_imbalance_base=8000 --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000)
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/runs/pair_off $C --set "sor.parent={$P}" --case step1a_off > $G/runs/pair_off.log 2>&1; echo "off rc=$?"
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/runs/pair_on $C --set "sor.parent={$P,\"child_caps\":{\"band_usd\":50000,\"printed_window_s\":60}}" --case step1a_on > $G/runs/pair_on.log 2>&1; echo "on rc=$?"
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('$G/runs/pair_off', '$G/runs/pair_on')
open('$G/runs/compare_pair.json', 'w').write(json.dumps(r, indent=1, default=str)); print('pair', r.get('equal'), r.get('files_compared'), r.get('different'))
"
