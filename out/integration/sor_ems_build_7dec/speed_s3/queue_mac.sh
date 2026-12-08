#!/bin/bash
# Optimal-execution note of 8 Dec, S2 and S3 on the Mac: the run list, three at a time (8.6 GB RAM). A run wrapper, no logic.
# Usage: queue_mac.sh TREE OUTROOT LISTFILE   (TREE = a frozen copy of the committed code; LISTFILE lines: DAY WINDOW ARM)
# Each finished run is gzipped in place (the summarizer reads .jsonl.gz). ETA0 / SIGMA0 must be exported (S2: the 29 Oct w1 shadow medians).
T=$1; OUT=$2; L=$3
: "${ETA0:?}" "${SIGMA0:?}"
R=/Users/vaibhav/Documents/Newproject
REC29=$R/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42; F29=$R/out/integration/sor_desk_5dec/funding_29oct
REC30=/Users/vaibhav/cmft_rec_copy/solusdt_oct30/93e115d71676480a9bd269194e7d22b9; F30=$R/out/integration/c4_30oct_fullday_funding/funding_history
mkdir -p $OUT
one() {
  set -- $1
  local day=$1 win=$2 arm=$3 rec f
  case $day in 29) rec=$REC29; f=$F29 ;; 30) rec=$REC30; f=$F30 ;; *) echo "day $day not on the Mac"; return ;; esac
  local o=$OUT/out_${day}_${win}_fixed_$arm
  [ -f $o.done ] && { echo "skip $o"; return; }
  (cd $T/crypto_MFT_arb_platform && bash $T/out/integration/sor_ems_build_7dec/speed_s3/run_speed.sh $OUT $day $rec $f $win $arm)
  find $o -name "*.jsonl" -size +200k -exec gzip -f {} \;
  echo "$(date -u +%H:%M:%S) $o $(cat $o.done)"
}
export -f one; export T OUT REC29 F29 REC30 F30 ETA0 SIGMA0
grep -v '^#' $L | grep . | xargs -P 3 -I{} bash -c 'one "{}"'
echo "queue done $(date -u)" > $OUT/queue.done
