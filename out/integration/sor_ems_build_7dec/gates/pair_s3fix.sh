#!/bin/zsh
# S3 finding of 8 Dec: the OMS ahead check read the FIXED schedule and refused an enforced adaptive child (PARENT_AHEAD_OF_SCHEDULE on 75-95% of the adaptive slices). Fix: IntentObserver.adaptive_due.
# A run wrapper, no logic. Called by run_gates.sh s3fix with the gate tree T and the gate folder G.
# 1. v1_20, 180 minutes of 29 Oct, nothing on: HEAD tree vs T. Must replay identically.
# 2. The S3 parent (v1_22, USD 500k TWAP, 12 slices, 735 SOL, 29 Oct w1, own_impact refill), arm twap (no enforce): HEAD tree vs T. Orders, fills, signals and routing rows must be equal
#    apart from the ledger row id (the fix cannot reach a parent without adaptive enforce).
# 3. The same parent, arm adaptive (enforce), on T: the slice refusals by reason, sends, completion and the economics gate, against the S3 run of the same arm and window on the old tree
#    (/Users/vaibhav/cmft_mac_runs_20261208/s3/out_29_w1_fixed_adaptive, outer 49f029e / core 3952666). PARENT_AHEAD_OF_SCHEDULE must be 0 on T.
# Run folders go to the scratchpad; only the summary is written to G. EXPLORATORY, simulated fills.
T=$1; G=$2; R=/Users/vaibhav/Documents/Newproject; cd $R
W=/private/tmp/claude-501/s/370287075747/scratchpad/s3fix_pair; B=$W/base_tree; rm -rf $W; mkdir -p $B $W/runs $W/runs_base
git archive HEAD crypto_MFT_arb_platform out/integration/day1 | tar -x -C $B
git -C crypto_MFT_arb_platform/src/crypto_stat_arb archive --prefix=crypto_MFT_arb_platform/src/crypto_stat_arb/ HEAD | tar -x -C $B
for d in . out out/integration crypto_MFT_arb_platform; do
  for e in $R/$d/*(N); do n=${e:t}; [[ $n == _backups || -e $B/$d/$n ]] || ln -s $e $B/$d/$n; done
done
RB=$R/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
python3.12 -I $B/out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $W/runs/v120_base 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $B/crypto_MFT_arb_platform/src > $W/runs/v120_base.log 2>&1 &
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $W/runs/v120_new 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $W/runs/v120_new.log 2>&1 &
wait
REC=$R/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42; F=$R/out/integration/sor_desk_5dec/funding_29oct
SP=$R/out/integration/sor_ems_build_7dec/speed_s3/run_speed.sh
export ETA0=0.0009567 SIGMA0=0.0041384
(cd $B/crypto_MFT_arb_platform && bash $SP $W/runs_base 29 $REC $F w1 twap) &
(cd $T/crypto_MFT_arb_platform && bash $SP $W/runs 29 $REC $F w1 twap) &
(cd $T/crypto_MFT_arb_platform && bash $SP $W/runs 29 $REC $F w1 adaptive) &
wait
for f in v120_base v120_new; do echo "$f: $(tail -1 $W/runs/$f.log | cut -c1-160)"; done
echo "base twap: $(cat $W/runs_base/out_29_w1_fixed_twap.done)"
for f in twap adaptive; do echo "$f: $(cat $W/runs/out_29_w1_fixed_$f.done) $(tail -1 $W/runs/out_29_w1_fixed_$f.err | cut -c1-200)"; done
OLD=/Users/vaibhav/cmft_mac_runs_20261208/s3/out_29_w1_fixed_adaptive
python3.12 -I -c "
import json, sys, collections, os, gzip; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('$W/runs/v120_base', '$W/runs/v120_new')
open('$G/runs/compare_v120_off.json', 'w').write(json.dumps(r, indent=1, default=str)); print('v1_20 off: HEAD vs new', r.get('equal'), r.get('files_compared'), r.get('different'))
def load(d, name):
    for p, op in ((d + '/' + name, open), (d + '/' + name + '.gz', gzip.open)):
        if os.path.exists(p):
            with op(p, 'rt') as fh: return [json.loads(l) for l in fh if l.strip()]
    return []
bare = lambda rows: [{k: v for k, v in x.items() if k != 'ledger_event_id'} for x in rows]
names = ('session_orders.jsonl', 'session_fills.jsonl', 'session_signals.jsonl', 'routing_events.jsonl')
tb, tn, an = '$W/runs_base/out_29_w1_fixed_twap', '$W/runs/out_29_w1_fixed_twap', '$W/runs/out_29_w1_fixed_adaptive'
same = {n: bare(load(tb, n)) == bare(load(tn, n)) for n in names}
def slices(d):
    ev = [x for x in load(d, 'routing_events.jsonl') if x.get('event_type') == 'PARENT_SLICE']
    ref = collections.Counter((x.get('refused_by') or '').split(':')[0] + ':' + (x.get('refused_by') or ':').split(':')[1].strip() for x in ev if x.get('refused_by'))
    ad = [x.get('adaptive') or {} for x in ev]
    end = [x for x in load(d, 'routing_events.jsonl') if x.get('event_type') in ('PARENT_ENDED', 'PARENT_EXPIRED')]
    g = json.load(open(d + '/economics_gate.json')) if os.path.exists(d + '/economics_gate.json') else {}
    return {'slices': len(ev), 'sent': sum(1 for x in ev if x.get('sent')), 'refused_by': dict(ref), 'enforced': sum(1 for a in ad if a.get('enforced')),
            'orders': len(load(d, 'session_orders.jsonl')), 'fills': len(load(d, 'session_fills.jsonl')),
            'parent_end': [{k: e.get(k) for k in ('event_type', 'filled', 'filled_qty', 'target_qty', 'qty') if k in e} for e in end],
            'economics_gate': {k: g.get(k) for k in ('decision', 'failures') if k in g}}
out = {'v120_off_equal': r.get('equal'), 'twap_HEAD_vs_new_equal_apart_from_the_ledger_row_id': same,
       'adaptive_old_tree_s3_run': slices('$OLD'), 'adaptive_new_tree': slices(an)}
open('$G/runs/s3fix_summary.json', 'w').write(json.dumps(out, indent=1, default=str)); print(json.dumps(out, default=str))
"
