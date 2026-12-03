#!/bin/bash
# Client proof, Singapore (coordinator, owner 3 Dec), item (b): data sanity on the Singapore three-venue recording ~/cmft_sg_rec_20261203/rec3v_sg after ~2 h, with the build session's
# proof 2a (gaps, crossed/locked, timestamp order, checksums, silences; core reader + core OrderBook) and 2b (1,000 raw vs canonical samples per venue; plus the OKX ctVal 10 negative control).
# Read only on the recording: the scan sees only CLOSED parts that the gzip guard has fully compressed (no *.jsonl left), through symlinks in a view folder, so it never reads a part the
# recorder or the gzip job is writing. Outputs only in ~/cmft_sg_checks/data_sanity. One process at a time, nice 19. Never touches /opt/cryptomft, its service, or the recorder (pid 85619).
set -u
E=~/cmft_sg_checks/data_sanity; V=$E/view_rec3v_sg; REC=~/cmft_sg_rec_20261203/rec3v_sg
mkdir -p "$E/out" "$V"
PY=/opt/cryptomft/venv/bin/python
CODE=~/cmft_sg/crypto_MFT_arb_platform
n=0
for p in "$REC"/part-*; do
  [ -f "$p/live_part_manifest.json" ] || continue
  ls "$p"/*.jsonl >/dev/null 2>&1 && continue          # not fully gzipped yet
  ln -sfn "$p" "$V/$(basename "$p")"; n=$((n+1))
done
echo "view parts $n first $(ls $V | head -1) last $(ls $V | tail -1) start $(date -u +%FT%TZ)" | tee "$E/out/run.log"
cd "$CODE" || exit 1
env -i HOME=$HOME PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src nice -n 19 $PY -B "$E/proof_2a_scan.py" "$V" "$E/out/sg_2a_all.json" > "$E/out/sg_2a_all.log" 2>&1
echo "2a exit=$? $(date -u +%T)" | tee -a "$E/out/run.log"
nice -n 19 $PY -I -B "$E/proof_2b_normalisation.py" "$V" "$E/out/sg_2b_n1000.json" --n 1000 > "$E/out/sg_2b_n1000.log" 2>&1
echo "2b exit=$? $(date -u +%T)" | tee -a "$E/out/run.log"
nice -n 19 $PY -I -B "$E/proof_2b_normalisation.py" "$V" "$E/out/sg_2b_n1000_okxct10_control.json" --n 1000 --okx-ct-val 10 > "$E/out/sg_2b_okxct10.log" 2>&1
echo "2b control exit=$? end $(date -u +%FT%TZ)" | tee -a "$E/out/run.log"
