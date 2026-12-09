#!/bin/bash
# D2 step c, ON TOKYO, only after the Mac copy of the archive is verified (d2_copy_mac.sh printed MAC_VERIFIED with the same archive sha256).
# Re-checks the archive against the list once more, then replaces the folder by its archive (the lossless compression the owner ordered).
set -eu
F=$1; SHA=$2; cd ~
[ "$(sha256sum ~/d2_archives/$F.tar.gz | cut -d' ' -f1)" = "$SHA" ] || { echo "SHA_DIFFERS $F"; exit 5; }
python3 ~/d2_archives/d2_verify.py ~/d2_archives/$F.tar.gz "$F"
( cd ~ && sha256sum -c --quiet "$F/D2_SHA256SUMS.txt" ) || { echo "SOURCE_CHANGED $F"; exit 6; }
rm -rf -- "$HOME/$F"
echo "COMPRESSED $F -> ~/d2_archives/$F.tar.gz free_kb=$(df -k ~ | awk 'NR==2{print $4}')"
