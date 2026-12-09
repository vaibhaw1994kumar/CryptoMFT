#!/bin/bash
# D2 step b, ON THE MAC: copy one Tokyo archive, check its sha256 equals Tokyo's, and check every file inside against the list made on Tokyo from the original files.
set -eu
F=$1; SHA=$2; DST=$HOME/cmft_mac_runs_20261208/tokyo_d2_archives; mkdir -p $DST
IP=$(grep -oE 'ec2-user@([0-9]{1,3}\.){3}[0-9]{1,3}' /Users/vaibhav/.claude/projects/-Users-vaibhav-Documents-Newproject-FAST-MM/9fa278c5-4c41-4529-9543-aae9f7bf14d4.jsonl | sort | uniq -c | sort -rn | head -1 | awk -F@ '{print $2}')
scp -q -o BatchMode=yes -i ~/Downloads/SRT2-main.pem ec2-user@${IP}:d2_archives/$F.tar.gz $DST/ 2>&1 | sed -E 's/([0-9]{1,3}\.){3}[0-9]{1,3}/<IP>/g'
[ "$(shasum -a 256 $DST/$F.tar.gz | cut -d' ' -f1)" = "$SHA" ] || { echo "MAC_SHA_DIFFERS $F"; exit 5; }
python3.12 -I "$(dirname $0)/d2_verify.py" $DST/$F.tar.gz $F
echo "MAC_VERIFIED $F $SHA $(du -k $DST/$F.tar.gz | cut -f1) kB"
