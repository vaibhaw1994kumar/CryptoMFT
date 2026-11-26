#!/usr/bin/env bash
# A2 replay-only rerun on the Tokyo VM (26 Nov plan; runs ONLY after the owner's typed yes).
# Purpose: test whether the host processing time (paper ~1.95 ms after the replay) explains the 23 Nov A2 CASE difference.
# Replays the existing 23 Nov recording twice. No key, no order, no venue contact, nothing synced. About 6 minutes.
set -euo pipefail
cd ~/cmft2/crypto_MFT_arb_platform
PY=~/cmft/venv/bin/python
REC=../out/integration/a2_parity/vm_case_edge_m2/live/a2
OUT=../out/integration/a2_parity
test -d "$REC/paper" || { echo "recording missing: $REC/paper"; exit 2; }
echo "start $(date -u +%FT%TZ) heads: $(cat ~/cmft2/HEADS.txt)"
# fail fast: both override sets must load on THIS host's code before anything runs
PYTHONPATH=src $PY -c "
from new_backtest.profiles import load_profile, apply_overrides, apply_profile
for ov in (['arb.min_net_edge_bps=-2.0'], ['arb.min_net_edge_bps=-2.0', 'timing.processing_ms.strategy=1.95']):
    c = apply_profile(apply_overrides(load_profile('perp_perp_maker_taker_v1_18'), ov, 'check'), dataset='mar2024', data_root='', pair='SOLUSDT', start_date='2026-11-23', end_date='2026-11-23', output_dir='/tmp/a2_check')
    print('load ok', ov, c.timing.processing_ms, c.arb.min_net_edge_bps)
"
PYTHONPATH=src $PY -m new_backtest.batch_backtest parity perp_perp_maker_taker_v1_18 "$OUT/vm_case_edge_m2_r0" --minutes 60 \
  --from-recording "$REC" --date 2026-11-23 --set arb.min_net_edge_bps=-2.0 --case a2_parity_vm_edge_m2_r0 > "$OUT/vm_case_edge_m2_r0.stdout" 2>&1
echo "R0 done $(date -u +%FT%TZ)"
PYTHONPATH=src $PY -m new_backtest.batch_backtest parity perp_perp_maker_taker_v1_18 "$OUT/vm_case_edge_m2_proc195" --minutes 60 \
  --from-recording "$REC" --date 2026-11-23 --set arb.min_net_edge_bps=-2.0 --set timing.processing_ms.strategy=1.95 \
  --case a2_parity_vm_edge_m2_proc195 > "$OUT/vm_case_edge_m2_proc195.stdout" 2>&1
echo "R1 done $(date -u +%FT%TZ)"
