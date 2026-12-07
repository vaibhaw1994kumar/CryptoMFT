#!/bin/zsh
# Step 7 pair on ONE frozen tree (HEAD + Step 7). Same arguments as the Step 1a/5 pairs (v1_22 TEST profile, a TWAP parent of USD 500k at 735 SOL: it hedges in the first 180 minutes of 29 Oct).
# off = exactly the 1a arguments (compared with gates/5/runs/pair_off, made before Step 7 existed: the switch off must change nothing).
# shadow = + execution.hedge.plan_choice=shadow with a plan block; enforce = the same block with plan_choice=enforce (v1_22 is a TEST profile). Caps, deadline and weights are ASSUMED (7 Dec 2026, owner:
# not fitted, no tuning). execution.hedge.ioc_policy is NOT run: no fitted flicker law file exists. Then a read-only summary (aggregates). EXPLORATORY, mechanics only. A run wrapper, no logic.
T=$1; G=$2; R=/Users/vaibhav/Documents/Newproject; cd $R; F=$R/out/integration/sor_desk_5dec/funding_29oct
P='"side":"buy","target_usd":500000,"purpose":"entry","duration_s":3600,"lookback_s":900,"cost_band_bps":15,"hedge_ratio":-1.0,"algo":{"name":"twap","slices":12,"jitter_seed":7,"behind_ioc":true},"reserve_at_admission":true,"admission_limits":true'
PLAN='{"caps_bps":[2,5,15],"chunks":[1,2],"chunk_interval_s":0.5,"deadline_s":2.0,"weights":{"tail":1.0,"residual":1.0,"deadline":1.0,"label":"ASSUMED 7 Dec 2026, owner: not fitted"}}'
C=(180 --size 735 --src $T/crypto_MFT_arb_platform/src --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl
   --set arb.max_venue_imbalance_base=8000 --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000)
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/runs/pair_off $C --set "sor.parent={$P}" --case step1a_off > $G/runs/pair_off.log 2>&1 &
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/runs/pair_shadow $C --set "sor.parent={$P}" --set execution.hedge.plan_choice=shadow --set "execution.hedge.plan=$PLAN" --case step7_shadow > $G/runs/pair_shadow.log 2>&1 &
wait
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/runs/pair_enforce $C --set "sor.parent={$P}" --set execution.hedge.plan_choice=enforce --set "execution.hedge.plan=$PLAN" --case step7_enforce > $G/runs/pair_enforce.log 2>&1
for f in pair_off pair_shadow pair_enforce; do echo "$f: $(tail -1 $G/runs/$f.log | cut -c1-160)"; done
python3.12 -I -c "
import json, sys, collections, statistics, os; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
from crypto_stat_arb.ems.venue_selector import verify_route_chain, reproduce_route_decision
r = compare_sessions('$R/out/integration/sor_ems_build_7dec/gates/5/runs/pair_off', '$G/runs/pair_off')
open('$G/runs/compare_off_vs_before.json', 'w').write(json.dumps(r, indent=1, default=str)); print('off vs the Step 5 tree', r.get('equal'), r.get('files_compared'), r.get('different'))
r = compare_sessions('$G/runs/pair_off', '$G/runs/pair_shadow')
open('$G/runs/compare_pair.json', 'w').write(json.dumps(r, indent=1, default=str)); print('off vs shadow', r.get('equal'), r.get('files_compared'), r.get('different'))
load = lambda arm, name: [json.loads(l) for l in open('$G/runs/' + arm + '/' + name)]
bare = lambda rows: [{k: v for k, v in x.items() if k != 'ledger_event_id'} for x in rows]
same = {name: bare(load('pair_off', name)) == bare(load('pair_shadow', name)) for name in ('session_orders.jsonl', 'session_fills.jsonl', 'session_signals.jsonl')}
def arm(a):
    rows = load(a, 'session_safety_events.jsonl')
    cost = [x for x in rows if x.get('event_type') == 'HEDGE_CHAIN_BOOK_COST' and x.get('plan_choice')]
    pc = [x['plan_choice'] for x in cost]
    margin = sorted(p['margin_bps'] for p in pc if isinstance(p.get('margin_bps'), (int, float)))
    j = sorted(c['j_bps'] for p in pc for c in p['candidates'] if c['name'] == p['chosen'])
    enf = [x['plan_enforced'] for x in cost if x.get('plan_enforced')]
    routes = load(a, 'session_route_decisions.jsonl')
    withplan = [x for x in routes if (x.get('decision') or {}).get('plan_choice')]
    repro = sum(1 for x in withplan if reproduce_route_decision(x).get('plan_choice') == x['decision']['plan_choice'])
    m = json.load(open('$G/runs/' + a + '/session_manifest.json'))
    q = lambda v, p: v[max(0, -(-p * len(v) // 100) - 1)] if v else None
    return {'orders': len(load(a, 'session_orders.jsonl')), 'fills': len(load(a, 'session_fills.jsonl')), 'chains_opened': sum(1 for x in rows if x.get('event_type') == 'HEDGE_CHAIN_OPENED'),
            'rows_with_plan_choice': len(cost), 'candidates_per_row': dict(collections.Counter(len(p['candidates']) for p in pc)),
            'eligible_candidates_per_row': dict(collections.Counter(sum(1 for c in p['candidates'] if c['eligible']) for p in pc)),
            'chosen': dict(collections.Counter(str(p['chosen']) for p in pc)), 'on_fixed_pair_reason': dict(collections.Counter(p['on_fixed_pair']['reason'] for p in pc)),
            'tail_basis_of_winner': dict(collections.Counter(c['tail_basis'] for p in pc for c in p['candidates'] if c['name'] == p['chosen'])),
            'winner_j_bps': {'n': len(j), 'median': statistics.median(j) if j else None, 'p95': q(j, 95), 'max': j[-1] if j else None},
            'margin_bps_over_second': {'n': len(margin), 'median': statistics.median(margin) if margin else None, 'min': margin[0] if margin else None},
            'plan_enforced_rows': len(enf), 'plan_tighter_than_rule': sum(1 for e in enf if e['limit'] != e['rule_cap']),
            'route_chain': verify_route_chain(routes), 'route_records_with_plan': len(withplan), 'route_records_plan_reproduced': repro,
            'hedge_events': dict(collections.Counter(x['event_type'] for x in rows if str(x.get('event_type', '')).startswith('HEDGE_') and x['event_type'] != 'HEDGE_CHAIN_BOOK_COST')),
            'equity_at_book_mids_EXPLORATORY': m.get('equity_at_book_mids')}
out = {'off_vs_shadow_equal_apart_from_the_ledger_row_id': same, 'off': arm('pair_off'), 'shadow': arm('pair_shadow'), 'enforce': arm('pair_enforce')}
open('$G/runs/plan_choice_summary.json', 'w').write(json.dumps(out, indent=1, default=str)); print(json.dumps(out, default=str))
"
