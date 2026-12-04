#!/bin/zsh
# RECORDER STALL step 3 (owner 4 Dec), run wrapper: scripts/stress_feed.py with the feed health block on and three latency windows prefilled to 200k (a recorder that has run for hours),
# switch recorder_close_worker OFF and ON. Owner's rates 3,000 and 10,000 events/s per venue (above this Mac's capacity with recording: A9, dbf0c56) and the sustainable 1,000 and 2,000,
# parts of 8 MB and 256 MB. Uncommitted code (no commit without the owner's yes). EXPLORATORY, this Mac.
cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform
O=../out/integration/client_proof/recorder_stall/step3
for spec in "1000 8 30" "1000 256 75" "2000 8 20" "3000 8 20" "3000 256 60" "10000 8 10" "10000 256 40"; do
  set -- ${=spec}
  for cw in off on; do
    PYTHONPATH=src nice -n 5 python3.12 scripts/stress_feed.py --rate $1 --seconds $3 --rotate-mb $2 --health-block on --prefill-windows 200000 --close-worker $cw --out $O/rate$1_part$2mb_$cw.json > /dev/null 2>&1
    echo "$1 $2 $cw exit $?" >> $O/run_step3.log
  done
done
# Step 5 (same wrapper, after the matrix, so nothing else loads the Mac): books plus a trade stream through the real trade path (trade arrival stamps on, as the rec3v
# recorder), 8 MB parts. Unprofiled runs give the lag figures; --profile runs give the own time per stage (their lag figures are not comparable).
P=../out/integration/client_proof/recorder_stall/step5
for spec in "1000 500" "1000 1500"; do
  set -- ${=spec}
  for cw in off on; do
    PYTHONPATH=src nice -n 5 python3.12 scripts/stress_feed.py --rate $1 --trade-rate $2 --seconds 30 --rotate-mb 8 --health-block on --prefill-windows 200000 --close-worker $cw --out $P/books$1_trades$2_$cw.json > /dev/null 2>&1
    echo "step5 $1 $2 $cw exit $?" >> $O/run_step3.log
    PYTHONPATH=src nice -n 5 python3.12 scripts/stress_feed.py --rate $1 --trade-rate $2 --seconds 15 --rotate-mb 8 --health-block on --prefill-windows 200000 --close-worker $cw --profile --out $P/books$1_trades$2_${cw}_profiled.json > /dev/null 2>&1
    echo "step5 profiled $1 $2 $cw exit $?" >> $O/run_step3.log
  done
done
echo DONE >> $O/run_step3.log
