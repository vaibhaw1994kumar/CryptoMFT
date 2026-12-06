#!/bin/zsh
# Step 5 on/off pair on ONE frozen tree (HEAD + Steps 1, 3 and 5). The first 180 minutes of 29 Oct hold no v1_20 hedge, so the pair uses the Step 1a arguments (v1_22 TEST profile, a TWAP parent of
# USD 500k at 735 SOL: it hedges in this window). off = exactly the 1a arguments (also compared with gates/1a/runs/pair_off, made before Steps 3 and 5 existed: the switches off must change nothing).
# on = + execution.hedge.cost_estimate=record (NO table: none is fitted before Step 6, so every arrival cost is "insufficient" and only the static walk has a number), venue_state.ofi_window_s=1 and
# the regime boundaries (the lifecycle report, which carries the calibration block). Then a read-only summary (aggregates). EXPLORATORY, mechanics only. A run wrapper, no logic.
T=$1; G=$2; R=/Users/vaibhav/Documents/Newproject; cd $R; F=$R/out/integration/sor_desk_5dec/funding_29oct
RB=$R/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
P='"side":"buy","target_usd":500000,"purpose":"entry","duration_s":3600,"lookback_s":900,"cost_band_bps":15,"hedge_ratio":-1.0,"algo":{"name":"twap","slices":12,"jitter_seed":7,"behind_ioc":true},"reserve_at_admission":true,"admission_limits":true'
C=(180 --size 735 --src $T/crypto_MFT_arb_platform/src --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl
   --set arb.max_venue_imbalance_base=8000 --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000)
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/runs/pair_off $C --set "sor.parent={$P}" --case step1a_off > $G/runs/pair_off.log 2>&1 &
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/runs/pair_on $C --regime-boundaries $RB --set "sor.parent={$P}" --set execution.hedge.cost_estimate=record --set venue_state.ofi_window_s=1 --case step5_record > $G/runs/pair_on.log 2>&1 &
wait
for f in pair_off pair_on; do echo "$f: $(tail -1 $G/runs/$f.log | cut -c1-160)"; done
python3.12 -I -c "
import json, sys, collections, statistics, os; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('$R/out/integration/sor_ems_build_7dec/gates/1a/runs/pair_off', '$G/runs/pair_off')
open('$G/runs/compare_off_vs_before.json', 'w').write(json.dumps(r, indent=1, default=str)); print('off vs the 1a tree', r.get('equal'), r.get('files_compared'), r.get('different'))
r = compare_sessions('$G/runs/pair_off', '$G/runs/pair_on')
open('$G/runs/compare_pair.json', 'w').write(json.dumps(r, indent=1, default=str)); print('pair', r.get('equal'), r.get('files_compared'), r.get('different'))
load = lambda arm, name: [json.loads(l) for l in open('$G/runs/' + arm + '/' + name)]
bare = lambda rows: [{k: v for k, v in x.items() if k != 'ledger_event_id'} for x in rows]
same = {name: bare(load('pair_off', name)) == bare(load('pair_on', name)) for name in ('session_orders.jsonl', 'session_fills.jsonl', 'session_signals.jsonl')}
rows = load('pair_on', 'session_safety_events.jsonl')
cost = [x for x in rows if x.get('event_type') == 'HEDGE_CHAIN_BOOK_COST']
est = [x['estimate'] for x in cost if x.get('estimate')]
walk = sorted(e['static_walk_bps'] for e in est if isinstance(e['static_walk_bps'], (int, float)))
m = json.load(open('$G/runs/pair_on/session_manifest.json'))
cal = None
for name in sorted(os.listdir('$G/runs/pair_on')):
    if name.endswith('.json'):
        d = json.load(open('$G/runs/pair_on/' + name))
        if isinstance(d, dict) and 'hedge_cost_calibration' in d:
            c = d['hedge_cost_calibration']
            cal = {'file': name, 'samples': c['samples'], 'without_prediction': c['without_prediction'], 'cells': len(c['cells']), 'acceptance': dict(collections.Counter(x['acceptance'] for x in c['cells']))}
chain = [json.loads(l) for l in open('$G/runs/pair_on/session_cost_chain.jsonl')] if os.path.exists('$G/runs/pair_on/session_cost_chain.jsonl') else []
out = {'decisions_equal_apart_from_the_ledger_row_id': same, 'rows': len(cost), 'rows_with_estimate': len(est), 'chains_opened': sum(1 for x in rows if x.get('event_type') == 'HEDGE_CHAIN_OPENED'),
       'confidence_overall': dict(collections.Counter(e['confidence']['overall'] for e in est)),
       'static_walk_bps': {'n': len(walk), 'median': statistics.median(walk) if walk else None, 'p95': walk[max(0, -(-95 * len(walk) // 100) - 1)] if walk else None, 'max': walk[-1] if walk else None},
       'chain_rows': len(chain), 'chain_rows_with_predicted_columns': sum(1 for x in chain if 'predicted_confidence' in x),
       'manifest_cost_chain_predicted': (m.get('cost_chain') or {}).get('predicted'), 'calibration': cal}
open('$G/runs/hedge_cost_estimate_summary.json', 'w').write(json.dumps(out, indent=1)); print(json.dumps(out))
"
