#!/bin/zsh
# B-2 switch measurement (29 Nov, impact audit item 5): v1_18 3-hour window of the 29 Oct recording (the identity window), the switch at its default (OFF = today's rule: a snapshot releases our
# withheld takes) against own_take_snapshot_release=false (ON: takes kept through a snapshot). Local, read only on data/. The 30 Oct window needs the VM (owner's call). ~20 min side by side.
# Code: the batch snapshot out/integration/impact_audit_29nov/gates_items_1_3_4_5/snap (taken after the last edit). Counters via run_with_release_counters.py (in-memory, outputs unchanged). MECHANICS ONLY: no economics on 29 Oct (owner run rule 24 Nov).
cd /Users/vaibhav/Documents/Newproject
M=out/integration/impact_audit_29nov/b2_measure_29oct_3h
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
python3.12 -I $M/run_with_release_counters.py $M/off_release_stats.json perp_perp_maker_taker_v1_18 $M/off 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src out/integration/impact_audit_29nov/gates_items_1_3_4_5/snap/src > $M/off.log 2>&1 &
p1=$!
python3.12 -I $M/run_with_release_counters.py $M/on_release_stats.json perp_perp_maker_taker_v1_18 $M/on 180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --set own_take_snapshot_release=false --case b2_keep_takes_through_snapshots --src out/integration/impact_audit_29nov/gates_items_1_3_4_5/snap/src > $M/on.log 2>&1 &
p2=$!
wait $p1; echo "off exit $?"; wait $p2; echo "on exit $?"
python3.12 -I -c "
import json, sys; sys.path.insert(0, 'out/integration/impact_audit_29nov/gates_items_1_3_4_5/snap/src')
from new_backtest.session_replay import compare_sessions
for name, a, b in (('off_vs_baseline', 'out/integration/identity_baselines_28nov/v118_off_3h', '$M/off'), ('on_vs_off', '$M/off', '$M/on')):
    r = compare_sessions(a, b); open('$M/compare_' + name + '.json', 'w').write(json.dumps(r, indent=1, default=str)); print(name, r.get('equal'), r.get('files_compared'), r.get('different'))
" > $M/compare.log 2>&1
echo done > $M/all.done
