#!/bin/zsh
# S1 pair (optimal-execution note of 8 Dec, speed controller). A run wrapper, no logic. Called by run_gates.sh s1 with the gate tree T and the gate folder G.
# 1. v1_20, 180 minutes of 29 Oct, the switch absent: once on the committed HEAD tree (before S1) and once on T. The note's gate: "With the switch off, v1_20 must replay identically".
# 2. v1_22 (TEST), the Step 8b parent (USD 500k TWAP, 12 slices over 3600 s, 735 SOL so only parent children hedge), 29 Oct window w1 (205 minutes): adaptive absent, shadow, enforce.
#    shadow must send exactly what off sends (orders, fills, signals equal apart from the ledger row id) and write the adaptive record on PARENT_SLICE rows.
#    Settings ASSUMED (8 Dec 2026): risk_basis gap (a pair parent, amendment a); T0 1800 s; eta0 and sigma0 are PLACEHOLDERS until the fit-day medians (S2); flow_y from the 29 Oct volume fit.
# The label has no spaces: the 8b wrapper splits EXTRA_SET on spaces. Run folders go to the scratchpad (disk); only the comparisons and the summary are written to G. EXPLORATORY, simulated fills.
T=$1; G=$2; R=/Users/vaibhav/Documents/Newproject; cd $R; F=$R/out/integration/sor_desk_5dec/funding_29oct
W=/private/tmp/claude-501/s/370287075747/scratchpad/s1_pair; B=$W/base_tree; rm -rf $W; mkdir -p $B $W/runs
git archive HEAD crypto_MFT_arb_platform out/integration/day1 | tar -x -C $B
git -C crypto_MFT_arb_platform/src/crypto_stat_arb archive --prefix=crypto_MFT_arb_platform/src/crypto_stat_arb/ HEAD | tar -x -C $B
for d in . out out/integration crypto_MFT_arb_platform; do
  for e in $R/$d/*(N); do n=${e:t}; [[ $n == _backups || -e $B/$d/$n ]] || ln -s $e $B/$d/$n; done
done
RB=$R/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
python3.12 -I $B/out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $W/runs/v120_base 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $B/crypto_MFT_arb_platform/src > $W/runs/v120_base.log 2>&1 &
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $W/runs/v120_s1 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $W/runs/v120_s1.log 2>&1 &
wait
ADS='{"risk_basis":"gap","normal_horizon_s":1800,"eta0":0.0075,"sigma0":0.02,"label":"ASSUMED_8Dec2026_S1_gate:eta0_and_sigma0_placeholders_until_the_fit-day_medians;flow_y_from_the_29Oct_volume_fit","flow_y":{"BINANCE":{"y":0.1301,"delta":0.43},"BYBIT":{"y":0.01991,"delta":0.23}},"kappa_tau_max":5,"change_band":0.1,"min_notional_usd":5}'
# The parent runs go through the Step 8b wrapper (29 Oct, window w1, fixed-pair hedge): its observer keeps the PARENT_* rows in routing_events.jsonl (run_day.py does not write them).
REC=$R/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42; S8=$R/out/integration/sor_ems_build_7dec/step8b/run_step8b.sh
cd $T/crypto_MFT_arb_platform
TAG=s1_off bash $S8 $W/runs 29 $REC $F w1 fixed &
TAG=s1_shadow EXTRA_SET="sor.parent.algo.adaptive=shadow sor.parent.algo.adaptive_settings=$ADS" bash $S8 $W/runs 29 $REC $F w1 fixed &
wait
TAG=s1_enforce EXTRA_SET="sor.parent.algo.adaptive=enforce sor.parent.algo.adaptive_settings=$ADS" bash $S8 $W/runs 29 $REC $F w1 fixed
cd $R
for f in v120_base v120_s1; do echo "$f: $(tail -1 $W/runs/$f.log | cut -c1-160)"; done
for f in s1_off s1_shadow s1_enforce; do echo "$f: $(cat $W/runs/out_29_w1_fixed_$f.done) $(tail -1 $W/runs/out_29_w1_fixed_$f.err | cut -c1-160)"; done
python3.12 -I -c "
import json, sys, collections, statistics; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('$W/runs/v120_base', '$W/runs/v120_s1')
open('$G/runs/compare_v120_off.json', 'w').write(json.dumps(r, indent=1, default=str)); print('v1_20 off: HEAD vs S1', r.get('equal'), r.get('files_compared'), r.get('different'))
load = lambda arm, name: [json.loads(l) for l in open('$W/runs/out_29_w1_fixed_' + arm + '/' + name)]
bare = lambda rows: [{k: v for k, v in x.items() if k != 'ledger_event_id'} for x in rows]
same = {n: bare(load('s1_off', n)) == bare(load('s1_shadow', n)) for n in ('session_orders.jsonl', 'session_fills.jsonl', 'session_signals.jsonl')}
def q(v, p):
    v = sorted(x for x in v if isinstance(x, (int, float)))
    return v[max(0, -(-p * len(v) // 100) - 1)] if v else None
def arm(a):
    sl = [x for x in load(a, 'routing_events.jsonl') if x.get('event_type') == 'PARENT_SLICE']
    ad = [x['adaptive'] for x in sl if x.get('adaptive')]
    ok = [x for x in ad if x['status'] == 'ok']
    num = lambda key: {'n': sum(1 for x in ad if isinstance(x.get(key), (int, float))), 'p5': q([x.get(key) for x in ad], 5), 'median': q([x.get(key) for x in ad], 50), 'p95': q([x.get(key) for x in ad], 95)}
    return {'parent_slice_rows': len(sl), 'rows_with_adaptive': len(ad), 'status': dict(collections.Counter(x['status'] for x in ad)),
            'fallback_reasons': dict(collections.Counter(x.get('reason') for x in ad if x['status'] != 'ok')), 'eta_book_status': dict(collections.Counter(x['eta_book']['status'] for x in ad)),
            'eta_flow_status': dict(collections.Counter(x['eta_flow']['status'] for x in ad)), 'sigma': num('sigma'), 'eta_used': num('eta_used'), 'kappa_tau': num('kappa_tau'), 'T_star_s': num('T_star_s'),
            'child': num('child'), 'fixed_child': num('fixed_child'), 'differs_by_more_than_a_lot': sum(1 for x in ok if x.get('differs_by_more_than_a_lot')), 'ok_rows': len(ok),
            'enforced': sum(1 for x in ad if x.get('enforced')), 'sent_rows': sum(1 for x in sl if x.get('sent')), 'urgency': dict(collections.Counter(x.get('urgency') for x in sl)),
            'funding_in_horizon_rows': sum(1 for x in ad if x.get('funding_in_horizon')), 'notes': dict(collections.Counter(n.split(':')[0] for x in ok for n in x.get('notes', []))),
            'orders': len(load(a, 'session_orders.jsonl')), 'fills': len(load(a, 'session_fills.jsonl'))}
out = {'v120_off_equal': r.get('equal'), 'off_vs_shadow_equal_apart_from_the_ledger_row_id': same, 'off': arm('s1_off'), 'shadow': arm('s1_shadow'), 'enforce': arm('s1_enforce')}
open('$G/runs/s1_summary.json', 'w').write(json.dumps(out, indent=1, default=str)); print(json.dumps(out, default=str))
"
