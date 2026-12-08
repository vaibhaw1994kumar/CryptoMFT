#!/bin/zsh
# Entry-delay sensitivity of 8 Dec (user: "run the entry delay sensitivity at 1, 5 and 10 ms"): the run setting timing.overrides_ms (profiles.py), absent in every profile.
# A run wrapper, no logic. Called by run_gates.sh entrydelay with the gate tree T and the gate folder G.
# 1. v1_20, 180 minutes of 29 Oct, nothing on: HEAD tree vs T. Must replay identically (the key is absent, so nothing can change).
# 2. The S3 parent (v1_22, USD 500k TWAP, 12 slices, 735 SOL, 29 Oct w1), arm twap, on T: no override vs the override set to the preset's own Binance entry (5.0 / 3.72 ms).
#    Orders, fills, signals and routing rows must be equal apart from the ledger row id (same draws; only the source label differs).
# Run folders go to the scratchpad; only the summary is written to G. EXPLORATORY, simulated fills.
T=$1; G=$2; R=/Users/vaibhav/Documents/Newproject; cd $R
W=/private/tmp/claude-501/s/370287075747/scratchpad/entrydelay_pair; B=$W/base_tree; rm -rf $W; mkdir -p $B $W/runs $W/runs_none $W/runs_5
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
(cd $T/crypto_MFT_arb_platform && bash $SP $W/runs_none 29 $REC $F w1 twap) &
(cd $T/crypto_MFT_arb_platform && EXTRA_SET_MORE='timing.overrides_ms={"binance":{"entry":{"mean_ms":5.0,"jitter_ms":3.72}}}' bash $SP $W/runs_5 29 $REC $F w1 twap) &
wait
for f in v120_base v120_new; do echo "$f: $(tail -1 $W/runs/$f.log | cut -c1-160)"; done
for d in runs_none runs_5; do echo "$d: $(cat $W/$d/out_29_w1_fixed_twap.done) $(tail -1 $W/$d/out_29_w1_fixed_twap.err | cut -c1-200)"; done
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
names = ('session_orders.jsonl', 'session_fills.jsonl', 'session_signals.jsonl', 'routing_events.jsonl', 'session_safety_events.jsonl')
a, b = '$W/runs_none/out_29_w1_fixed_twap', '$W/runs_5/out_29_w1_fixed_twap'
same = {n: [len(load(a, n)), bare(load(a, n)) == bare(load(b, n))] for n in names}
ri = json.load(open(b + '/release_identity.json')) if os.path.exists(b + '/release_identity.json') else {}
out = {'v120_off_equal': r.get('equal'), 'twap_no_override_vs_override_5_3.72_rows_and_equal': same,
       'override_recorded': [o for o in (ri.get('overrides') or ri.get('_overrides') or []) if 'overrides_ms' in str(o)]}
open('$G/runs/entrydelay_summary.json', 'w').write(json.dumps(out, indent=1, default=str)); print(json.dumps(out, default=str))
"
