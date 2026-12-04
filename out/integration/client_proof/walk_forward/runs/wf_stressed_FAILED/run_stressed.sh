#!/bin/bash
# sprint item 3, FULL stressed walk-forward (design session, 4 Dec). Code outer 45420ab / core e09a612 (HEADS.txt).
# fast_move_bps = the TEST day own Binance 1 s mid-move p99 (coordinator rule: one value per day, never borrowed).
T=~/cmft_st_20261204; W=~/cmft_wf_20261203/recviews; O=$T/runs/wf_stressed
[ -e $O ] && { echo "output exists, not started"; exit 1; }
cd $T/crypto_MFT_arb_platform; export PYTHONPATH=src; PY=~/cmft/venv/bin/python
nice -n 10 $PY -B $T/fast_move_rec.py $W/rec3v_d1203 binance $T/runs/fast_move_2026-12-03_test.json > $T/runs/fast_move_test.log 2>&1 &
nice -n 10 $PY -B $T/fast_move_rec.py $W/rec3v_d1202 binance $T/runs/fast_move_2026-12-02_train_record_only.json > $T/runs/fast_move_train.log 2>&1 &
wait
X=$($PY -c "import json,sys; print(json.load(open(sys.argv[1]))['p99'])" $T/runs/fast_move_2026-12-03_test.json) || { echo "no p99"; exit 2; }
echo "fast_move_bps=$X (2026-12-03 TEST piece, Binance, p99 of 1 s mid move)" > $T/runs/fast_move_used.txt
nice -n 10 $PY -m new_backtest.batch_backtest session-wf perp_perp_maker_taker_v1_19 $O \
  --recording $W/rec3v_d1202:2026-12-02 --recording $W/rec3v_d1203:2026-12-03 --train 1 --window expanding \
  --dataset none --size 1 --hedge-min-notional 5 --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --recording-venues BYBIT,BINANCE \
  --hedge-faults stressed --set hedge_faults.fast_move_bps=$X \
  --label "TRAIN = rec3v 2 Dec 19:32-24:00 UTC (4.46 h): TOO_SHORT under the ASSUMED 6 h rule; no accepted TRAIN day exists (build session table 3 Dec); TEST 3 Dec 00:00-17:57 ACCEPTED" \
  --label "fast_move_bps=$X MEASURED: p99 of the Binance 1 s mid move on the TEST day itself (coordinator rule)" > $T/runs/wf_stressed.log 2>&1
echo $? > $T/runs/wf_stressed.done
