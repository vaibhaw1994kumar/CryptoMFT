#!/bin/zsh
# Audit gaps of 8 Dec, batches 3 and 5: the supplement to pair_gaps8b35.sh, written after reading its runs (a run wrapper, no logic). Usage: pair_gaps8b35_supp.sh T G (as the pair).
# What the pair could not show, and why:
#  - the switches-on run held all 12 slices: in the Step 8b setup (arb.max_venue_imbalance_base 8000 SOL, capital USD 300k / 400k) the stressed-headroom margin warning is on from the
#    first second, so sor.parent.new_risk_hold correctly holds every new-risk slice, and no order, ORDER_VERDICT or estimate row exists. Here: (a) the same switches with the capital
#    raised to USD 5M per venue (no margin warning: the hold must let the slices through) and (b) the switches without new_risk_hold at the 8b capital.
#  - the static outage (60 s, 600 s after the parent opened) met no Binance order. Here: (c) the outage placed by a rule on the pair's own off run: it starts 1 s before the first
#    Binance order that ends 600 s or more after the parent opened, and lasts 60 s.
#  - no parent child is ever amended, so amend_reject could not fire. Here: (d) v1_22's own strategy (S0 repricing amends), 180 minutes of 29 Oct at 1 SOL, amend_reject_prob 0.5.
T=$1; G=$2; R=/Users/vaibhav/Documents/Newproject; cd $R; F=$R/out/integration/sor_desk_5dec/funding_29oct
W=/private/tmp/claude-501/s/370287075747/scratchpad/gaps8b35_pair; mkdir -p $W/supp
REC=$R/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42; S8=$R/out/integration/sor_ems_build_7dec/step8b/run_step8b.sh
KX=SESSION_STATE,ORDER_VERDICT,HEDGE_CHAIN_BOOK_COST
ON="operations.session_states=true operations.order_verdict_record=true execution.hedge.cost_estimate=record execution.hedge.capital_rate_bps_per_day=5"
START=$(python3.12 -I -c "
import json
op = [json.loads(l) for l in open('$W/runs/out_29_w1_fixed_g35_off/routing_events.jsonl') if '\"PARENT_OPENED\"' in l][0]['ts_ns'] / 1e9
ends = sorted(int(x['terminal_ts_ns']) / 1e9 for x in map(json.loads, open('$W/runs/out_29_w1_fixed_g35_off/session_orders.jsonl')) if x['venue'] == 'BINANCE')
print(next(t for t in ends if t >= op + 600) - 1.0)")
echo "outage starts at $START (1 s before the first Binance order ending 600 s or more after the parent opened)"
OUTAGE="[{\"venue\":\"binance\",\"start_ts\":$START,\"end_ts\":$(( START + 60 )),\"kind\":\"gateway\"}]"
(cd $T/crypto_MFT_arb_platform && TAG=g35_on_cap OBS_KEEP_EXTRA=$KX PARENT_EXTRA='"new_risk_hold":true' \
   EXTRA_SET="$ON margin.venues.bybit.initial_capital=5000000 margin.venues.binance.initial_capital=5000000" bash $S8 $W/supp 29 $REC $F w1 fixed) &
(cd $T/crypto_MFT_arb_platform && TAG=g35_on_nohold OBS_KEEP_EXTRA=$KX EXTRA_SET="$ON" bash $S8 $W/supp 29 $REC $F w1 fixed) &
(cd $T/crypto_MFT_arb_platform && TAG=g35_outage XARGS=--hedge-faults EXTRA_SET="hedge_faults.outages=$OUTAGE" bash $S8 $W/supp 29 $REC $F w1 fixed) &
wait
RB=$R/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $W/supp/amend 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src \
  --hedge-faults --set hedge_faults.amend_reject_prob=0.5 --case g35_amend_reject --label EXPLORATORY > $W/supp/amend.log 2>&1
for f in g35_on_cap g35_on_nohold g35_outage; do echo "$f: $(cat $W/supp/out_29_w1_fixed_$f.done) $(tail -1 $W/supp/out_29_w1_fixed_$f.err | cut -c1-200)"; done
echo "amend: $(tail -1 $W/supp/amend.log | cut -c1-200)"
python3.12 -I -c "
import json, collections, os
D = lambda arm: '$W/supp/out_29_w1_fixed_' + arm
load = lambda d, n: [json.loads(l) for l in open(d + '/' + n)] if os.path.exists(d + '/' + n) else []
gate = lambda d: json.load(open(d + '/economics_gate.json')).get('decision') if os.path.exists(d + '/economics_gate.json') else 'missing'
inj = lambda d: json.load(open(d + '/session_manifest.json')).get('manifest', {}).get('hedge_fault_injection', {}).get('injected_by_venue')
keys = ('completion_probability', 'failure_probability', 'residual_risk_usd', 'capital_cost_usd', 'funding_usd', 'request')
def arm(d):
    ev = load(d, 'routing_events.jsonl'); sl = [x for x in ev if x.get('event_type') == 'PARENT_SLICE']
    ov = [x for x in ev if x.get('event_type') == 'ORDER_VERDICT']; st = [x for x in ev if x.get('event_type') == 'SESSION_STATE']
    est = [x['estimate'] for x in ev if x.get('event_type') == 'HEDGE_CHAIN_BOOK_COST' and isinstance(x.get('estimate'), dict)]
    ex = est[len(est) // 2] if est else {}
    return {'orders': len(load(d, 'session_orders.jsonl')), 'fills': len(load(d, 'session_fills.jsonl')), 'slices_sent': sum(1 for x in sl if x.get('sent')),
            'slices_not_sent_why': dict(collections.Counter(str(x.get('why') or x.get('held') or '')[:40] for x in sl if not x.get('sent'))),
            'session_states': [(x.get('previous'), x.get('state'), x.get('why')) for x in st][:12], 'order_verdicts': len(ov),
            'order_verdict_values': dict(collections.Counter(x.get('verdict') for x in ov)), 'order_verdicts_with_book_identity': sum(1 for x in ov if (x.get('books') or {})),
            'order_verdict_example': ov[len(ov) // 2] if ov else None, 'estimate_rows': len(est),
            'estimate_keys_present': {k: sum(1 for e in est if k in e) for k in keys}, 'estimate_numbers': {k: sum(1 for e in est if isinstance(e.get(k), (int, float))) for k in keys[:5]},
            'estimate_example': {k: ex.get(k) for k in keys}, 'injected_by_venue': inj(d), 'economics_gate': gate(d)}
am = '$W/supp/amend'
s0 = json.load(open(am + '/session_s0_audit.json')) if os.path.exists(am + '/session_s0_audit.json') else {}
out = {'outage_rule': 'starts 1 s before the first Binance order ending >= 600 s after the parent opened (the pair off run), 60 s', 'outage_start_ts': $START,
       'on_cap_5M': arm(D('g35_on_cap')), 'on_without_hold': arm(D('g35_on_nohold')), 'outage': arm(D('g35_outage')),
       'amend_strategy_run': {'injected_by_venue': inj(am) if os.path.exists(am + '/session_manifest.json') else None, 'economics_gate': gate(am) if os.path.isdir(am) else 'missing',
                              **{k: s0.get(k) for k in ('amend_requests', 'amends_confirmed', 'amends_rejected', 'amend_fallback_cancel', 'amend_reject_reasons', 'duplicate_fills_booked_twice', 'two_live_orders', 'hedged_equals_filled')}}}
open('$G/runs/gaps8b35_supp_summary.json', 'w').write(json.dumps(out, indent=1, default=str)); print(json.dumps(out, default=str)[:4000])
"
