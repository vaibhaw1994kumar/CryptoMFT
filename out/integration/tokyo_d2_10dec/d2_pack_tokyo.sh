#!/bin/bash
# D2 (owner 9 Dec, "never delete"), runs ON TOKYO, one folder per call. Run wrapper, no logic beyond the checks.
# 1. refuses if any process has its cwd, an argument or an open file under the folder, or if free disk is under 3.5 GB;
# 2. writes the sha256 of every file into <folder>/D2_SHA256SUMS.txt (inside the archive);
# 3. builds ~/d2_archives/<folder>.tar.gz (gzip, lossless) and checks every member against the list (d2_verify.py);
# 4. prints the archive's sha256. The folder is NOT removed here (d2_finish_tokyo.sh does that after the Mac copy is verified).
set -eu
F=$1; cd ~; [ -d "$F" ] || { echo "NO_FOLDER $F"; exit 2; }
free=$(df -k ~ | awk 'NR==2{print $4}'); [ $free -lt 3670016 ] && { echo "LOW_DISK free_kb=$free"; exit 3; }
for p in /proc/[0-9]*; do
  c=$(readlink $p/cwd 2>/dev/null || true); case "$c" in "$HOME/$F"*) echo "IN_USE cwd pid=${p#/proc/}"; exit 4;; esac
  tr '\0' ' ' < $p/cmdline 2>/dev/null | grep -q "$HOME/$F" && { echo "IN_USE args pid=${p#/proc/}"; exit 4; }
  ls -l $p/fd 2>/dev/null | grep -q "$HOME/$F/" && { echo "IN_USE fd pid=${p#/proc/}"; exit 4; }
done
mkdir -p ~/d2_archives
( cd ~ && find "$F" -type f ! -name D2_SHA256SUMS.txt -print0 | sort -z | xargs -0 sha256sum ) > "$F/D2_SHA256SUMS.txt"
n=$(wc -l < "$F/D2_SHA256SUMS.txt")
tar -czf ~/d2_archives/$F.tar.gz -C ~ "$F"
python3 ~/d2_archives/d2_verify.py ~/d2_archives/$F.tar.gz "$F"
echo "PACKED $F files=$n src_kb=$(du -sk $F | cut -f1) archive_kb=$(du -k ~/d2_archives/$F.tar.gz | cut -f1) archive_sha256=$(sha256sum ~/d2_archives/$F.tar.gz | cut -d' ' -f1)"
