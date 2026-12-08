#!/bin/zsh
# Audit gaps of 8 Dec, batches 3 and 5, gated together. A run wrapper, no logic. Called by run_gates.sh gaps8b35 with the gate tree T and the gate folder G.
# 1. v1_20, 180 minutes of 29 Oct, every new switch absent: once on the committed HEAD tree and once on T. Must replay identically.
# 2. v1_22 (TEST), the Step 8b parent (USD 500k TWAP, 12 slices over 3600 s, 735 SOL), 29 Oct window w1, fixed-pair hedge, every new switch absent: HEAD tree vs T.
#    Orders, fills and signals must be equal apart from the ledger row id.
# 3. The same parent on T with the new switches on: sor.parent.new_risk_hold, operations.session_states, operations.order_verdict_record, execution.hedge.cost_estimate record with
#    capital_rate_bps_per_day 5. The rows must exist (SESSION_STATE, ORDER_VERDICT, the estimate contract on HEDGE_CHAIN_BOOK_COST) and the economics gate must PASS.
# 4. Fault smokes on the parent (T): (a) duplicate_report 0.5, cancel_race 1.0 (0.2 s), amend_reject 0.5 and one static Binance gateway outage of 60 s, 600 s after the parent opens;
#    (b) ack_unknown 1.0 on hedges, resolved after 10 s (the unknown-state arm whose economics gate failed on 8 Dec before LIQUIDITY_FROM_IOC). Injected counts and the economics gate are read.
# Run folders go to the scratchpad (disk); only comparisons and the summary are written to G. EXPLORATORY, simulated fills.
T=$1; G=$2; R=/Users/vaibhav/Documents/Newproject; cd $R; F=$R/out/integration/sor_desk_5dec/funding_29oct
W=/private/tmp/claude-501/s/370287075747/scratchpad/gaps8b35_pair; B=$W/base_tree; rm -rf $W; mkdir -p $B $W/runs $W/runs_base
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
KX=SESSION_STATE,ORDER_VERDICT,HEDGE_CHAIN_BOOK_COST
(cd $B/crypto_MFT_arb_platform && TAG=g35_off OBS_KEEP_EXTRA=$KX bash $S8 $W/runs_base 29 $REC $F w1 fixed) &
(cd $T/crypto_MFT_arb_platform && TAG=g35_off OBS_KEEP_EXTRA=$KX bash $S8 $W/runs 29 $REC $F w1 fixed) &
(cd $T/crypto_MFT_arb_platform && TAG=g35_on OBS_KEEP_EXTRA=$KX PARENT_EXTRA='"new_risk_hold":true' \
   EXTRA_SET="operations.session_states=true operations.order_verdict_record=true execution.hedge.cost_estimate=record execution.hedge.capital_rate_bps_per_day=5" bash $S8 $W/runs 29 $REC $F w1 fixed) &
wait
OPEN=$(python3.12 -I -c "
import json
r = [json.loads(l) for l in open('$W/runs/out_29_w1_fixed_g35_off/routing_events.jsonl') if '\"PARENT_OPENED\"' in l]
print(int(r[0]['ts_ns']) / 1e9 if r else '')")
echo "parent opened at $OPEN (host clock, s)"
OUTAGE="[{\"venue\":\"binance\",\"start_ts\":$(( OPEN + 600 )),\"end_ts\":$(( OPEN + 660 )),\"kind\":\"gateway\"}]"
(cd $T/crypto_MFT_arb_platform && TAG=g35_faults XARGS=--hedge-faults \
   EXTRA_SET="hedge_faults.duplicate_report_prob=0.5 hedge_faults.cancel_race_prob=1.0 hedge_faults.cancel_race_s=0.2 hedge_faults.amend_reject_prob=0.5 hedge_faults.outages=$OUTAGE" bash $S8 $W/runs 29 $REC $F w1 fixed) &
(cd $T/crypto_MFT_arb_platform && TAG=g35_unknown XARGS=--hedge-faults \
   EXTRA_SET="hedge_faults.ack_unknown_prob=1.0 hedge_faults.ack_unknown_scope=hedge hedge_faults.unknown_resolve_s=10" bash $S8 $W/runs 29 $REC $F w1 fixed) &
wait
for f in v120_base v120_new; do echo "$f: $(tail -1 $W/runs/$f.log | cut -c1-160)"; done
echo "base off: $(cat $W/runs_base/out_29_w1_fixed_g35_off.done) $(tail -1 $W/runs_base/out_29_w1_fixed_g35_off.err | cut -c1-200)"
for f in g35_off g35_on g35_faults g35_unknown; do echo "$f: $(cat $W/runs/out_29_w1_fixed_$f.done) $(tail -1 $W/runs/out_29_w1_fixed_$f.err | cut -c1-200)"; done
python3.12 -I -c "
import json, sys, collections, os; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('$W/runs/v120_base', '$W/runs/v120_new')
open('$G/runs/compare_v120_off.json', 'w').write(json.dumps(r, indent=1, default=str)); print('v1_20 off: HEAD vs new', r.get('equal'), r.get('files_compared'), r.get('different'))
D = lambda root, arm: root + '/out_29_w1_fixed_' + arm
load = lambda d, name: [json.loads(l) for l in open(d + '/' + name)] if os.path.exists(d + '/' + name) else []
bare = lambda rows: [{k: v for k, v in x.items() if k != 'ledger_event_id'} for x in rows]
off_b, off_n = D('$W/runs_base', 'g35_off'), D('$W/runs', 'g35_off')
same = {n: bare(load(off_b, n)) == bare(load(off_n, n)) for n in ('session_orders.jsonl', 'session_fills.jsonl', 'session_signals.jsonl', 'routing_events.jsonl')}
def gate(d):
    p = d + '/economics_gate.json'
    if not os.path.exists(p): return 'missing'
    g = json.load(open(p)); return {k: g.get(k) for k in ('status', 'verdict', 'passed', 'failures', 'reasons') if k in g}
def injected(d):
    for name in ('session_manifest.json', 'session_run_record.json'):
        p = d + '/' + name
        if os.path.exists(p):
            s = open(p).read()
            if 'hedge_fault_injection' in s:
                def find(o):
                    if isinstance(o, dict):
                        if 'hedge_fault_injection' in o and isinstance(o['hedge_fault_injection'], dict): return o['hedge_fault_injection']
                        for v in o.values():
                            x = find(v)
                            if x is not None: return x
                return find(json.load(open(p)))
    return None
def arm(d):
    ev = load(d, 'routing_events.jsonl'); ty = collections.Counter(x.get('event_type') for x in ev)
    bc = [x for x in ev if x.get('event_type') == 'HEDGE_CHAIN_BOOK_COST']
    est = [x['estimate'] for x in bc if isinstance(x.get('estimate'), dict)]
    keys = ('completion_probability', 'failure_probability', 'residual_risk_usd', 'capital_cost_usd', 'funding_usd', 'request')
    st = [x for x in ev if x.get('event_type') == 'SESSION_STATE']
    ov = [x for x in ev if x.get('event_type') == 'ORDER_VERDICT']
    hi = injected(d) or {}
    sl = [x for x in ev if x.get('event_type') == 'PARENT_SLICE']
    return {'orders': len(load(d, 'session_orders.jsonl')), 'fills': len(load(d, 'session_fills.jsonl')), 'row_types': dict(ty),
            'session_states': [(x.get('previous'), x.get('state'), x.get('why')) for x in st][:20], 'session_state_rows': len(st),
            'order_verdicts': len(ov), 'order_verdict_values': dict(collections.Counter(x.get('verdict') for x in ov)),
            'order_verdict_with_books': sum(1 for x in ov if x.get('books')), 'estimate_rows': len(est),
            'estimate_contract_keys_present': {k: sum(1 for e in est if k in e) for k in keys},
            'estimate_numbers': {k: sum(1 for e in est if isinstance(e.get(k), (int, float))) for k in keys[:5]},
            'slices_held': dict(collections.Counter(str(x.get('held') or x.get('why') or '')[:40] for x in sl if not x.get('sent'))),
            'injected_by_venue': hi.get('injected_by_venue'), 'economics_gate': gate(d)}
out = {'v120_off_equal': r.get('equal'), 'parent_off_HEAD_vs_new_equal_apart_from_the_ledger_row_id': same,
       'off_base': arm(off_b), 'off_new': arm(off_n), 'on': arm(D('$W/runs', 'g35_on')), 'faults': arm(D('$W/runs', 'g35_faults')), 'unknown': arm(D('$W/runs', 'g35_unknown'))}
open('$G/runs/gaps8b35_summary.json', 'w').write(json.dumps(out, indent=1, default=str)); print(json.dumps({k: (v if k.endswith('equal') or k.startswith('parent') else {kk: v[kk] for kk in ('orders', 'fills', 'session_state_rows', 'order_verdicts', 'estimate_rows', 'injected_by_venue', 'economics_gate')}) for k, v in out.items()}, default=str))
"
