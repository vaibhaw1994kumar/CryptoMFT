#!/bin/zsh
# Step 3 on/off pair. The first 180 minutes of 29 Oct hold no v1_20 hedge, so the pair uses the Step 1a arguments (v1_22 TEST profile, a TWAP parent of USD 500k at 735 SOL: it hedges in this window).
# off = gates/1a/runs/pair_off (the same arguments, no Step 3 switch; made from the 1a tree, where every later switch is absent). on = this tree + execution.hedge.full_book_cost=record.
# Then a read-only summary of the HEDGE_CHAIN_BOOK_COST rows (aggregates). EXPLORATORY, mechanics only. A run wrapper, no logic.
T=$1; G=$2; R=/Users/vaibhav/Documents/Newproject; cd $R; F=$R/out/integration/sor_desk_5dec/funding_29oct
P='"side":"buy","target_usd":500000,"purpose":"entry","duration_s":3600,"lookback_s":900,"cost_band_bps":15,"hedge_ratio":-1.0,"algo":{"name":"twap","slices":12,"jitter_seed":7,"behind_ioc":true},"reserve_at_admission":true,"admission_limits":true'
C=(180 --size 735 --src $T/crypto_MFT_arb_platform/src --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl
   --set arb.max_venue_imbalance_base=8000 --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000)
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/runs/pair_on $C --set "sor.parent={$P}" --set execution.hedge.full_book_cost=record --case step3_record > $G/runs/pair_on.log 2>&1; echo "on rc=$?"
python3.12 -I -c "
import json, sys, collections, statistics; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('$R/out/integration/sor_ems_build_7dec/gates/1a/runs/pair_off', '$G/runs/pair_on')
open('$G/runs/compare_pair.json', 'w').write(json.dumps(r, indent=1, default=str)); print('pair', r.get('equal'), r.get('files_compared'), r.get('different'))
rows = [json.loads(l) for l in open('$G/runs/pair_on/session_safety_events.jsonl')]
cost = [x for x in rows if x.get('event_type') == 'HEDGE_CHAIN_BOOK_COST']
over = sum(1 for x in cost for v, got in x['per_venue'].items() if got['quantity'] > x['displayed_inside_cap'][v] + 1e-9)
out = {'rows': len(cost), 'chains_opened': sum(1 for x in rows if x.get('event_type') == 'HEDGE_CHAIN_OPENED'), 'refusal': dict(collections.Counter(x['refusal'] or 'filled_in_full' for x in cost)),
       'refused_venues': dict(collections.Counter(w for x in cost for w in x['refused_venues'].values())), 'gap_class': dict(collections.Counter(w for x in cost for w in x['gap_class'].values())),
       'consumed_more_than_displayed': over, 'own_take_net': dict(collections.Counter(x['own_take_net'] for x in cost)),
       'quantity': {'n': len(cost), 'median': statistics.median([float(x['quantity']) for x in cost]) if cost else None, 'max': max([float(x['quantity']) for x in cost], default=None)}}
open('$G/runs/full_book_cost_summary.json', 'w').write(json.dumps(out, indent=1)); print(json.dumps(out))
"
