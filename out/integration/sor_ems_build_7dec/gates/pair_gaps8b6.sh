#!/bin/zsh
# Audit gaps of 8 Dec, batch 6 (Step 13c hedge-path stage, EMS #1 venue health inputs) and the S4 learnt table (impact_prep, offline). A run wrapper, no logic.
# Called by run_gates.sh gaps8b6 with the gate tree T and the gate folder G.
# 1. v1_20, 180 minutes of 29 Oct, every new switch absent: once on the committed HEAD tree and once on T. Must replay identically.
# 2. v1_22 (TEST), the Step 8b parent (USD 500k TWAP, 12 slices over 3600 s, 735 SOL), 29 Oct window w1, fixed-pair hedge, every new switch absent: HEAD tree vs T.
#    Orders, fills, signals and routing rows must be equal apart from the ledger row id.
# 3. The same parent on T with operations.hedge_path_timing true, latency_report true and sor.route_health with bounds no venue can fail (ack 100 s, reject share 1.0):
#    the latency report must carry hedge_path and the stage count, the route records must carry the health fields, and orders and fills must equal the off run (record only).
# Run folders go to the scratchpad (disk); only comparisons and the summary are written to G. EXPLORATORY, simulated fills.
T=$1; G=$2; R=/Users/vaibhav/Documents/Newproject; cd $R; F=$R/out/integration/sor_desk_5dec/funding_29oct
W=/private/tmp/claude-501/s/370287075747/scratchpad/gaps8b6_pair; B=$W/base_tree; rm -rf $W; mkdir -p $B $W/runs $W/runs_base
git archive HEAD crypto_MFT_arb_platform out/integration/day1 | tar -x -C $B
git -C crypto_MFT_arb_platform/src/crypto_stat_arb archive --prefix=crypto_MFT_arb_platform/src/crypto_stat_arb/ HEAD | tar -x -C $B
for d in . out out/integration crypto_MFT_arb_platform; do
  for e in $R/$d/*(N); do n=${e:t}; [[ $n == _backups || -e $B/$d/$n ]] || ln -s $e $B/$d/$n; done
done
RB=$R/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
python3.12 -I $B/out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $W/runs/v120_base 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $B/crypto_MFT_arb_platform/src > $W/runs/v120_base.log 2>&1 &
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $W/runs/v120_new 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $W/runs/v120_new.log 2>&1 &
wait
REC=$R/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42; S8=$R/out/integration/sor_ems_build_7dec/step8b/run_step8b.sh
(cd $B/crypto_MFT_arb_platform && TAG=g6_off bash $S8 $W/runs_base 29 $REC $F w1 fixed) &
(cd $T/crypto_MFT_arb_platform && TAG=g6_off bash $S8 $W/runs 29 $REC $F w1 fixed) &
(cd $T/crypto_MFT_arb_platform && TAG=g6_on \
   EXTRA_SET='operations.hedge_path_timing=true latency_report=true sor.route_health={"ack_ms_max":100000,"reject_rate_max":1.0,"min_answers":20,"label":"gate_8dec_loose_bounds"}' bash $S8 $W/runs 29 $REC $F w1 fixed) &
wait
for f in v120_base v120_new; do echo "$f: $(tail -1 $W/runs/$f.log | cut -c1-160)"; done
echo "base off: $(cat $W/runs_base/out_29_w1_fixed_g6_off.done) $(tail -1 $W/runs_base/out_29_w1_fixed_g6_off.err | cut -c1-200)"
for f in g6_off g6_on; do echo "$f: $(cat $W/runs/out_29_w1_fixed_$f.done) $(tail -1 $W/runs/out_29_w1_fixed_$f.err | cut -c1-200)"; done
python3.12 -I -c "
import json, sys, collections, os; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('$W/runs/v120_base', '$W/runs/v120_new')
open('$G/runs/compare_v120_off.json', 'w').write(json.dumps(r, indent=1, default=str)); print('v1_20 off: HEAD vs new', r.get('equal'), r.get('files_compared'), r.get('different'))
D = lambda root, arm: root + '/out_29_w1_fixed_' + arm
load = lambda d, name: [json.loads(l) for l in open(d + '/' + name)] if os.path.exists(d + '/' + name) else []
bare = lambda rows: [{k: v for k, v in x.items() if k != 'ledger_event_id'} for x in rows]
names = ('session_orders.jsonl', 'session_fills.jsonl', 'session_signals.jsonl', 'routing_events.jsonl')
off_b, off_n, on = D('$W/runs_base', 'g6_off'), D('$W/runs', 'g6_off'), D('$W/runs', 'g6_on')
same = {n: bare(load(off_b, n)) == bare(load(off_n, n)) for n in names}
same_on = {n: bare(load(off_n, n)) == bare(load(on, n)) for n in names[:3]}
def gate(d):
    p = d + '/economics_gate.json'
    if not os.path.exists(p): return 'missing'
    g = json.load(open(p)); return {k: g.get(k) for k in ('status', 'verdict', 'passed', 'failures', 'reasons') if k in g}
lr = json.load(open(on + '/latency_report.json')) if os.path.exists(on + '/latency_report.json') else {}
states = [s for x in load(on, 'session_route_decisions.jsonl') for s in ((x.get('route_inputs') or x.get('inputs') or {}).get('states') or [])]
ev = load(on, 'routing_events.jsonl')
out = {'v120_off_equal': r.get('equal'), 'parent_off_HEAD_vs_new_equal_apart_from_the_ledger_row_id': same,
       'parent_on_vs_off_equal_apart_from_the_ledger_row_id': same_on,
       'on_latency_report_hedge_path': lr.get('hedge_path'), 'on_stage_counts': (lr.get('wall_clock_stages') or {}).get('counts'),
       'on_hedge_chains': sum(1 for x in ev if x.get('event_type') == 'HEDGE_CHAIN_OPENED'),
       'on_route_states': len(states), 'on_route_states_health_evaluated': sum(1 for s in states if s.get('health_evaluated')),
       'on_route_states_health_failed': sum(1 for s in states if s.get('health_evaluated') and (s.get('ack_delay_ok') is False or s.get('reject_rate_ok') is False)),
       'orders_fills': {k: (len(load(d, 'session_orders.jsonl')), len(load(d, 'session_fills.jsonl'))) for k, d in (('off_base', off_b), ('off_new', off_n), ('on', on))},
       'economics_gate': {k: gate(d) for k, d in (('off_new', off_n), ('on', on))}}
open('$G/runs/gaps8b6_summary.json', 'w').write(json.dumps(out, indent=1, default=str)); print(json.dumps(out, default=str))
"
