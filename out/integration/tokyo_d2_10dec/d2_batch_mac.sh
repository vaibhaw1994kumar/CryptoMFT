#!/bin/bash
# D2 batch, ON THE MAC: for each folder, pack on Tokyo -> copy and verify on the Mac -> replace the folder by its archive on Tokyo. Stops at the first failure.
H=$(cd $(dirname $0) && pwd); TK=$HOME/cmft_mac_runs_20261208/tk.sh; LOG=$HOME/cmft_mac_runs_20261208/tokyo_d2_archives/d2_batch.log
mkdir -p $(dirname $LOG)
for F in "$@"; do
  P=$($TK "bash ~/d2_archives/d2_pack_tokyo.sh $F"); echo "$(date -u +%FT%TZ) $P" | tr '\n' ' ' >> $LOG; echo >> $LOG
  S=$(echo "$P" | grep -oE 'archive_sha256=[0-9a-f]{64}' | cut -d= -f2); [ -n "$S" ] || { echo "STOP pack $F" >> $LOG; exit 1; }
  C=$(bash $H/d2_copy_mac.sh $F $S 2>&1); echo "$(date -u +%FT%TZ) $C" | tr '\n' ' ' >> $LOG; echo >> $LOG
  echo "$C" | grep -q "MAC_VERIFIED $F $S" || { echo "STOP copy $F" >> $LOG; exit 1; }
  R=$($TK "bash ~/d2_archives/d2_finish_tokyo.sh $F $S"); echo "$(date -u +%FT%TZ) $R" | tr '\n' ' ' >> $LOG; echo >> $LOG
  echo "$R" | grep -q "COMPRESSED $F" || { echo "STOP finish $F" >> $LOG; exit 1; }
done
echo "$(date -u +%FT%TZ) BATCH DONE" >> $LOG
