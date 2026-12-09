#!/bin/zsh
# Tokyo finding of 9 Dec: split_hedge's fixed-pair entry for route_fallback had no reasons (KeyError when the checks refused the fixed hedge venue; Step 8a 30 Oct stressed enforce, rc=1 twice).
# A run wrapper, no logic. Called by run_gates.sh routefix with the gate tree T and the gate folder G.
# 1. v1_20, 180 minutes of 29 Oct, nothing on: HEAD tree vs T. Must replay identically.
# 2. The Step 8b parent with the plan chooser on (arm enforce, 29 Oct w1): HEAD tree vs T. Orders, fills, routing and safety rows must be equal apart from the ledger row id
#    (the fixed hedge venue is never refused in that window, so only the record's new field could differ, and it is written only on NO_ROUTE).
# Run folders go to the scratchpad; only the summary is written to G. EXPLORATORY, simulated fills.
T=$1; G=$2; R=/Users/vaibhav/Documents/Newproject; cd $R
W=/private/tmp/claude-501/s/370287075747/scratchpad/routefix_pair; B=$W/base_tree; rm -rf $W; mkdir -p $B $W/runs $W/runs_base $W/runs_new
git archive HEAD crypto_MFT_arb_platform out/integration/day1 out/integration/sor_desk_5dec | tar -x -C $B
git -C crypto_MFT_arb_platform/src/crypto_stat_arb archive --prefix=crypto_MFT_arb_platform/src/crypto_stat_arb/ HEAD | tar -x -C $B
for d in . out out/integration crypto_MFT_arb_platform; do
  for e in $R/$d/*(N); do n=${e:t}; [[ $n == _backups || -e $B/$d/$n ]] || ln -s $e $B/$d/$n; done
done
RB=$R/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
python3.12 -I $B/out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $W/runs/v120_base 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $B/crypto_MFT_arb_platform/src > $W/runs/v120_base.log 2>&1 &
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $W/runs/v120_new 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src > $W/runs/v120_new.log 2>&1 &
wait
REC=$R/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42; F=$R/out/integration/sor_desk_5dec/funding_29oct
S8=$R/out/integration/sor_ems_build_7dec/step8b/run_step8b.sh
(cd $B/crypto_MFT_arb_platform && RUNOBS=$B/out/integration/sor_desk_5dec/tokyo_part9/run_obs_ems.py bash $S8 $W/runs_base 29 $REC $F w1 enforce) &
(cd $T/crypto_MFT_arb_platform && RUNOBS=$B/out/integration/sor_desk_5dec/tokyo_part9/run_obs_ems.py bash $S8 $W/runs_new 29 $REC $F w1 enforce) &
wait
for f in v120_base v120_new; do echo "$f: $(tail -1 $W/runs/$f.log | cut -c1-160)"; done
for d in runs_base runs_new; do echo "$d: $(cat $W/$d/out_29_w1_enforce.done) $(tail -1 $W/$d/out_29_w1_enforce.err | cut -c1-200)"; done
python3.12 -I -c "
import json, sys, os, gzip; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
r = compare_sessions('$W/runs/v120_base', '$W/runs/v120_new')
open('$G/runs/compare_v120_off.json', 'w').write(json.dumps(r, indent=1, default=str)); print('v1_20 off: HEAD vs new', r.get('equal'), r.get('files_compared'), r.get('different'))
def load(d, name):
    for p, op in ((d + '/' + name, open), (d + '/' + name + '.gz', gzip.open)):
        if os.path.exists(p):
            with op(p, 'rt') as fh: return [json.loads(l) for l in fh if l.strip()]
    return []
bare = lambda rows: [{k: v for k, v in x.items() if k != 'ledger_event_id'} for x in rows]
names = ('session_orders.jsonl', 'session_fills.jsonl', 'routing_events.jsonl', 'session_safety_events.jsonl', 'session_decision_events.jsonl')
a, b = '$W/runs_base/out_29_w1_enforce', '$W/runs_new/out_29_w1_enforce'
same = {n: [len(load(a, n)), bare(load(a, n)) == bare(load(b, n))] for n in names}
out = {'v120_off_equal': r.get('equal'), 'step8b_enforce_29w1_HEAD_vs_new_rows_and_equal': same}
open('$G/runs/routefix_summary.json', 'w').write(json.dumps(out, indent=1, default=str)); print(json.dumps(out, default=str))
"
