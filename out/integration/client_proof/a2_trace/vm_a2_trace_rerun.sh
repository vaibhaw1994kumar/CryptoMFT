#!/usr/bin/env bash
# Evidence sprint item 5 (owner typed "yes, run the A2 trace rerun on VM", 3 Dec): R2 = the 26 Nov R1 replay (processing 1.95 ms) + the reject trace, to see why the
# replay did not quote at +2748.25 s. Replay only: no key, no order, no venue contact, nothing synced. Code: ~/cmft2 as on 26 Nov (outer 2f62ca0 / core 20746bf), read only.
# Output: a NEW folder ~/cmft_a2trace_20261203 (nothing written under ~/cmft, ~/cmft2, ~/out or ~/data). Run only after the recording ended (~19:32 UTC 3 Dec). nice 10.
set -euo pipefail
OUT=~/cmft_a2trace_20261203
mkdir -p "$OUT"
cd ~/cmft2/crypto_MFT_arb_platform
PY=~/cmft/venv/bin/python
REC=../out/integration/a2_parity/vm_case_edge_m2/live/a2
test -d "$REC/paper" || { echo "recording missing: $REC/paper"; exit 2; }
echo "start $(date -u +%FT%TZ) heads: $(cat ~/cmft2/HEADS.txt)" | tee "$OUT/run.log"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src nice -n 10 $PY -B -m new_backtest.batch_backtest parity perp_perp_maker_taker_v1_18 "$OUT/r2_proc195_trace" --minutes 60 \
  --from-recording "$REC" --date 2026-11-23 --set arb.min_net_edge_bps=-2.0 --set timing.processing_ms.strategy=1.95 --set trace_rejects=true \
  --case a2_trace_r2_proc195_rejects > "$OUT/r2.stdout" 2>&1
echo "R2 done $(date -u +%FT%TZ) exit $?" | tee -a "$OUT/run.log"
