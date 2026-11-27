#!/usr/bin/env bash
# C4 ON against OFF, 3-hour window of the 30 Oct 2026 server recording, on the Tokyo VM (27 Nov; runs ONLY after the owner's typed yes in the requesting chat).
# Purpose: measure what the stale-quote rule (arb.stale_quote_rule entry_checks) changes on a recording not used before (fills, equity, withdrawals), v1_18 as written against v1_18 + C4.
# Read-only on ~/data. No key, no order, no venue contact, nothing synced (the VM's code, outer 2f62ca0 / core 20746bf, already holds C4: core 042870a).
set -euo pipefail
cd ~/cmft2/crypto_MFT_arb_platform
PY=~/cmft/venv/bin/python
REC=~/data/live_sessions/solusdt/2026-10-30/93e115d71676480a9bd269194e7d22b9
OUT=~/cmft2/out/integration/c4_30oct
RB=~/cmft2/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
mkdir -p "$OUT"
test -d "$REC/part-000001" || { echo "recording missing: $REC"; exit 2; }
echo "start $(date -u +%FT%TZ) heads: $(cat ~/cmft2/HEADS.txt)"
# fail fast: both settings load on THIS host's code, and the first part reads as events
PYTHONPATH=src $PY -c "
import itertools
from new_backtest.profiles import load_profile, apply_overrides, apply_profile
from new_backtest.session_replay import iter_recorded_events
for ov in ([], ['arb.stale_quote_rule=entry_checks']):
    p = load_profile('perp_perp_maker_taker_v1_18')
    if ov: p = apply_overrides(p, ov, 'c4_stale_quote_rule_on_30oct')
    c = apply_profile(p, dataset='mar2024', data_root='', pair='SOLUSDT', start_date='2026-10-30', end_date='2026-10-30', output_dir='/tmp/c4_check')
    print('load ok', ov or 'v1_18 as written', c.arb.stale_quote_rule, c.arb.quote_withdraw)
ev = list(itertools.islice(iter_recorded_events('$REC'), 2000))
print('read ok', len(ev), 'events; first receive_ts_ns', ev[0].receive_ts_ns, 'venues', sorted({e.venue for e in ev}))
"
LABELS=(--label EXPLORATORY
        --label "30 Oct 2026 server recording (Tokyo VM): NO catalog.json and NO live_part_manifest.json, so the files cannot be shown unchanged since recording; parts have no wire.jsonl, so no keepalive notes"
        --label "window: the first 180 minutes of the capture (30 Oct 00:00:06 UTC on); Bybit book gap 83 s in part-000066 (in the window if the part times hold)"
        --label "no own orders on the venues: simulated fills show mechanics only"
        --label "regime boundaries fitted on 29 Oct (out of sample here)")
PYTHONPATH=src $PY -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_18 "$OUT/off" 180 --recording "$REC" --date 2026-10-30 --dataset mar2024 \
  --size 1 --hedge-min-notional 5 --regime-boundaries "$RB" --s0-audit "${LABELS[@]}" > "$OUT/off.stdout" 2>&1 &
P1=$!
PYTHONPATH=src $PY -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_18 "$OUT/on" 180 --recording "$REC" --date 2026-10-30 --dataset mar2024 \
  --size 1 --hedge-min-notional 5 --regime-boundaries "$RB" --s0-audit --set arb.stale_quote_rule=entry_checks --case c4_stale_quote_rule_on_30oct "${LABELS[@]}" > "$OUT/on.stdout" 2>&1 &
P2=$!
R1=0; wait $P1 || R1=$?; echo "OFF exit $R1 $(date -u +%FT%TZ)"
R2=0; wait $P2 || R2=$?; echo "ON exit $R2 $(date -u +%FT%TZ)"
echo done > "$OUT/all.done"
