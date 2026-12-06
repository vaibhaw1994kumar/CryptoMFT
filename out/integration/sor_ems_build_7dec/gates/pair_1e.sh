#!/bin/zsh
# Step 1e on/off pair: v1_20 (the committed profile, not edited), 29 Oct, first 180 minutes, 1 SOL clip, the identity run's arguments.
# on = + oms.hedge_clock_venue_time=true, set for this run only. EXPLORATORY, mechanics only.
T=$1; G=$2; R=/Users/vaibhav/Documents/Newproject; cd $R
RB=$R/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
C=(180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src)
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $G/runs/pair_off $C --case step1e_off > $G/runs/pair_off.log 2>&1 &
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $G/runs/pair_on $C --set oms.hedge_clock_venue_time=true --case step1e_on > $G/runs/pair_on.log 2>&1 &
wait; tail -1 $G/runs/pair_off.log; tail -1 $G/runs/pair_on.log
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('$G/runs/pair_off', '$G/runs/pair_on')
open('$G/runs/compare_pair.json', 'w').write(json.dumps(r, indent=1, default=str)); print('pair', r.get('equal'), r.get('files_compared'), r.get('different'))
"
