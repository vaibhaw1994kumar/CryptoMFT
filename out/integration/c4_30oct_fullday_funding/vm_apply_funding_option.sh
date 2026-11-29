#!/usr/bin/env bash
# Apply ONLY the C4 funding-option patch to the VM tree (~/cmft2, heads 2f62ca0 / 20746bf). Refuses unless every touched file is exactly the committed VM version first.
# Backs up the touched files, applies, checks the result hashes, then runs the replay test file there. Touches nothing else.
set -euo pipefail
cd ~/cmft2
D=~/cmft2/out/integration/c4_30oct_fullday_funding
sha256sum -c "$D/vm_before.sha256" || { echo "VM files differ from 2f62ca0/20746bf: NOT applied"; exit 3; }
B=crypto_MFT_arb_platform/_backups/c4_funding_option_$(date -u +%Y%m%d_%H%M%S)
mkdir -p "$B"
awk '{print $2}' "$D/vm_before.sha256" | while read -r f; do mkdir -p "$B/$(dirname "$f")"; cp -p "$f" "$B/$f"; done
echo "backup: $B"
(cd crypto_MFT_arb_platform && patch -p1 --dry-run < "$D/funding_option_vm.patch" && patch -p1 < "$D/funding_option_vm.patch")
sha256sum -c "$D/vm_after.sha256" || { echo "patched files do not match the local check: restore from $B"; exit 4; }
H=$(cat HEADS.txt); echo "$H + c4 funding option patch (29 Nov)" > HEADS.txt
(cd crypto_MFT_arb_platform && PYTHONPATH=src ~/cmft/venv/bin/python -m pytest tests/test_session_replay.py -q -p no:cacheprovider 2>&1 | tail -3)
