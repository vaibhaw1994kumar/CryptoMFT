#!/bin/zsh
# RECORDER STALL steps 3+5, final code (4 Dec): close worker with 64 KB line-count blocks, substring pre-filter and a 0.2 ms yield per block. Sustainable rates on this Mac (1k, 2k books/s
# per venue), 8 and 256 MB parts, close worker OFF/ON; step 5 books 1k + trades 500/s OFF/ON (and 1,500/s, above capacity), one profiled run. Uncommitted code. EXPLORATORY, this Mac.
cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform
O=../out/integration/client_proof/recorder_stall/final
run() { PYTHONPATH=src nice -n 5 python3.12 scripts/stress_feed.py --health-block on --prefill-windows 200000 "$@" > /dev/null 2>&1; echo "$* exit $?" >> $O/run_final.log; }
for spec in "1000 8 30" "1000 256 75" "2000 8 20"; do
  set -- ${=spec}
  for cw in off on; do run --rate $1 --rotate-mb $2 --seconds $3 --close-worker $cw --out $O/books$1_part$2mb_$cw.json; done
done
for tr in 500 1500; do
  for cw in off on; do run --rate 1000 --trade-rate $tr --rotate-mb 8 --seconds 30 --close-worker $cw --out $O/books1000_trades${tr}_part8mb_$cw.json; done
done
run --rate 1000 --trade-rate 500 --rotate-mb 8 --seconds 15 --close-worker on --profile --out $O/books1000_trades500_part8mb_on_profiled.json
echo DONE >> $O/run_final.log
