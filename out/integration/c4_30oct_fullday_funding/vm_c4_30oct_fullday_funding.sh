#!/usr/bin/env bash
# C4 ON against OFF, FULL DAY of the 30 Oct 2026 server recording, WITH the venues' settled funding rates, on the Tokyo VM (29 Nov; owner: "Yes, build and rerun"; VM part waits for the yes typed in this chat).
# Purpose: the same two runs as c4_30oct_fullday, with funding booked by the session from the settled-rate files (--funding-rates), so the economics gate can be read and any decision change seen.
# Code: VM heads 2f62ca0 / 20746bf plus ONLY the funding-option patch (funding_option_vm.patch; hashes in vm_before.sha256 / vm_after.sha256).
# Expected wall time: about 2 h 10 min side by side (the run without funding took 2 h 9 min 48 s). Read-only on ~/data. No key, no order, no venue contact, nothing synced.
# Memory guard: if MemAvailable drops under 3 GB, this script stops ITS OWN two run PIDs (never by pattern) and says so.
set -euo pipefail
cd ~/cmft2/crypto_MFT_arb_platform
PY=~/cmft/venv/bin/python
REC=~/data/live_sessions/solusdt/2026-10-30/93e115d71676480a9bd269194e7d22b9
OUT=~/cmft2/out/integration/c4_30oct_fullday_funding
FH=$OUT/funding_history
FUND=(--funding-rates "$FH/funding_BINANCE_SOLUSDT_20261030.jsonl" --funding-rates "$FH/funding_BYBIT_SOLUSDT_20261030.jsonl")
RB=~/cmft2/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
MIN=1440
mkdir -p "$OUT"
test -d "$REC/part-000001" || { echo "recording missing: $REC"; exit 2; }
test -s "$FH/funding_BINANCE_SOLUSDT_20261030.jsonl" && test -s "$FH/funding_BYBIT_SOLUSDT_20261030.jsonl" || { echo "funding files missing in $FH"; exit 2; }
sha256sum "$FH"/*.jsonl
echo "start $(date -u +%FT%TZ) heads: $(cat ~/cmft2/HEADS.txt)"
free -m
LABELS=(--label EXPLORATORY
        --label "30 Oct 2026 server recording (Tokyo VM): NO catalog.json and NO live_part_manifest.json, so the files cannot be shown unchanged since recording; parts have no wire.jsonl, so no keepalive notes"
        --label "window: the whole capture (30 Oct 00:00:06 UTC to 31 Oct 00:00:01 UTC); it contains the 83 s Bybit book gap in part-000066"
        --label "no own orders on the venues: simulated fills show mechanics only"
        --label "regime boundaries fitted on 29 Oct (out of sample here)"
        --label "funding: the venues' settled 30 Oct rates and settlement marks (Bybit /v5/market/funding/history, Binance /fapi/v1/fundingRate), booked by the session (--funding-rates)")
PYTHONPATH=src $PY -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_18 "$OUT/off" $MIN --recording "$REC" --date 2026-10-30 --dataset mar2024 \
  --size 1 --hedge-min-notional 5 --regime-boundaries "$RB" --s0-audit "${FUND[@]}" "${LABELS[@]}" > "$OUT/off.stdout" 2>&1 &
P1=$!
PYTHONPATH=src $PY -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_18 "$OUT/on" $MIN --recording "$REC" --date 2026-10-30 --dataset mar2024 \
  --size 1 --hedge-min-notional 5 --regime-boundaries "$RB" --s0-audit --set arb.stale_quote_rule=entry_checks --case c4_stale_quote_rule_on_30oct "${FUND[@]}" "${LABELS[@]}" > "$OUT/on.stdout" 2>&1 &
P2=$!
echo "pids off=$P1 on=$P2"
( n=0
  while kill -0 $P1 2>/dev/null || kill -0 $P2 2>/dev/null; do
    avail=$(awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo)
    if [ "$avail" -lt 3072 ]; then echo "MEMORY GUARD $(date -u +%FT%TZ): MemAvailable ${avail} MB < 3072: stopping own pids $P1 $P2"; kill $P1 $P2 2>/dev/null || true; break; fi
    if [ $((n % 10)) -eq 0 ]; then echo "mem $(date -u +%FT%TZ) avail_mb=$avail rss_kb_off=$(ps -o rss= -p $P1 2>/dev/null || echo -) rss_kb_on=$(ps -o rss= -p $P2 2>/dev/null || echo -)"; fi
    n=$((n+1)); sleep 30
  done ) > "$OUT/mem_guard.log" 2>&1 &
R1=0; wait $P1 || R1=$?; echo "OFF exit $R1 $(date -u +%FT%TZ)"
R2=0; wait $P2 || R2=$?; echo "ON exit $R2 $(date -u +%FT%TZ)"
echo done > "$OUT/all.done"
