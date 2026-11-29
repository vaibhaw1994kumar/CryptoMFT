#!/usr/bin/env bash
# B-2 switch, OFF (default, today's rule) against ON (own_take_snapshot_release=false), 3-hour window of the 30 Oct 2026 server recording, on the Tokyo VM (29 Nov; owner chose "30 Oct on the VM" in this chat).
# Purpose: what keeping our withheld takes through a historical snapshot or resync changes (orders, fills, hedge prices and quantities; release counters; economics EXPLORATORY), v1_18 as written against v1_18 + the switch.
# Code: VM tree (2f62ca0 / 20746bf + the 29 Nov funding patch) + ONLY the B-2 patch (b2_vm.patch; hashes vm_before_b2.sha256 / vm_after_b2.sha256). Read-only on ~/data. No key, no order, no venue contact.
# Expected wall time: about 20 min side by side (the 27 Nov 3-hour runs took 1,092 s each). Memory guard: below 3 GB MemAvailable this script stops ITS OWN two run PIDs (never by pattern).
set -euo pipefail
cd ~/cmft2/crypto_MFT_arb_platform
PY=~/cmft/venv/bin/python
REC=~/data/live_sessions/solusdt/2026-10-30/93e115d71676480a9bd269194e7d22b9
OUT=~/cmft2/out/integration/b2_vm_30oct_3h
RB=~/cmft2/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
test -d "$REC/part-000001" || { echo "recording missing: $REC"; exit 2; }
echo "start $(date -u +%FT%TZ) heads: $(cat ~/cmft2/HEADS.txt)"
LABELS=(--label EXPLORATORY
        --label "30 Oct 2026 server recording (Tokyo VM): NO catalog.json and NO live_part_manifest.json, so the files cannot be shown unchanged since recording; parts have no wire.jsonl, so no keepalive notes"
        --label "window: the first 180 minutes of the capture (30 Oct 00:00:06 UTC on)"
        --label "no own orders on the venues: simulated fills show mechanics only"
        --label "regime boundaries fitted on 29 Oct (out of sample here)")
PYTHONPATH=src $PY "$OUT/vm_release_counters.py" "$OUT/off_release_stats.json" session perp_perp_maker_taker_v1_18 "$OUT/off" 180 --recording "$REC" --date 2026-10-30 --dataset mar2024 \
  --size 1 --hedge-min-notional 5 --regime-boundaries "$RB" --s0-audit "${LABELS[@]}" > "$OUT/off.stdout" 2>&1 &
P1=$!
PYTHONPATH=src $PY "$OUT/vm_release_counters.py" "$OUT/on_release_stats.json" session perp_perp_maker_taker_v1_18 "$OUT/on" 180 --recording "$REC" --date 2026-10-30 --dataset mar2024 \
  --size 1 --hedge-min-notional 5 --regime-boundaries "$RB" --s0-audit --set own_take_snapshot_release=false --case b2_keep_takes_through_snapshots "${LABELS[@]}" > "$OUT/on.stdout" 2>&1 &
P2=$!
echo "pids off=$P1 on=$P2"
( while kill -0 $P1 2>/dev/null || kill -0 $P2 2>/dev/null; do
    avail=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)
    if [ "$avail" -lt 3072 ]; then echo "MEMORY GUARD $(date -u +%FT%TZ): MemAvailable ${avail} MB < 3072: stopping own pids $P1 $P2"; kill $P1 $P2 2>/dev/null || true; break; fi
    sleep 30
  done ) > "$OUT/mem_guard.log" 2>&1 &
R1=0; wait $P1 || R1=$?; echo "OFF exit $R1 $(date -u +%FT%TZ)"
R2=0; wait $P2 || R2=$?; echo "ON exit $R2 $(date -u +%FT%TZ)"
echo done > "$OUT/all.done"
