#!/bin/zsh
# Step 9c and 9d on ONE frozen tree: the same replay twice (the Step 1a arguments: v1_22 TEST profile, a TWAP parent of USD 500k at 735 SOL, first 180 minutes of 29 Oct), then both run records'
# replay hashes side by side, the accounting replay and the three views. Read-only summary, aggregates only. EXPLORATORY, mechanics only. A run wrapper, no logic.
T=$1; G=$2; R=/Users/vaibhav/Documents/Newproject; cd $R; F=$R/out/integration/sor_desk_5dec/funding_29oct
P='"side":"buy","target_usd":500000,"purpose":"entry","duration_s":3600,"lookback_s":900,"cost_band_bps":15,"hedge_ratio":-1.0,"algo":{"name":"twap","slices":12,"jitter_seed":7,"behind_ioc":true},"reserve_at_admission":true,"admission_limits":true'
C=(180 --size 735 --src $T/crypto_MFT_arb_platform/src --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl
   --set arb.max_venue_imbalance_base=8000 --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000)
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/runs/run_1 $C --set "sor.parent={$P}" --case step1a_off > $G/runs/run_1.log 2>&1 &
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/runs/run_2 $C --set "sor.parent={$P}" --case step1a_off > $G/runs/run_2.log 2>&1 &
wait
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('$G/runs/run_1', '$G/runs/run_2')
open('$G/runs/compare_pair.json', 'w').write(json.dumps(r, indent=1, default=str)); print('run_1 vs run_2', r.get('equal'), r.get('files_compared'), r.get('different'))
rec = [json.load(open('$G/runs/run_%d/session_run_record.json' % i)) for i in (1, 2)]
gate = [json.load(open('$G/runs/run_%d/economics_gate.json' % i)) for i in (1, 2)]
v = rec[0]['accounting_views']
out = {'replay_hashes': [x['replay_hashes'] for x in rec], 'decision_hash_equal': rec[0]['replay_hashes']['decision_sha256'] == rec[1]['replay_hashes']['decision_sha256'],
       'accounting_hash_equal': rec[0]['replay_hashes']['accounting_sha256'] == rec[1]['replay_hashes']['accounting_sha256'],
       'accounting_replay': [{k: x['accounting_replay'].get(k) for k in ('events', 'balances_equal', 'differences', 'status')} for x in rec],
       'views': {'status': [x['accounting_views']['status'] for x in rec], 'differences': v['differences'], 'orders': v['by_order']['orders'],
                 'rows_without_an_order': v['by_order']['rows_without_an_order'], 'by_venue': v['by_venue'], 'by_pair': {k: x for k, x in v['by_pair'].items() if k != 'lines'},
                 'pair_lines': v['by_pair'].get('lines')},
       'economics_gate_json_has_no_new_key': [not ({'accounting_replay', 'accounting_views'} & set(g)) for g in gate]}
open('$G/runs/replay_hashes_summary.json', 'w').write(json.dumps(out, indent=1, default=str)); print(json.dumps(out, default=str))
"
