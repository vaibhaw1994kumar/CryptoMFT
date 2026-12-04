#!/bin/bash
# sprint item 3 rerun after the OMS fix (design session, 4 Dec; owner "Yes, fix and rerun"). Code: HEADS.txt (frozen; oms.py CANCEL_PENDING lineage fix).
# clean AND FULL stressed on the SAME frozen core, so stressed-minus-clean has no code drift. Same recipe as run_all.sh / run_stressed.sh.
# fast_move_bps = 9.16, MEASURED earlier on the TEST day (runs/fast_move_2026-12-03_test.json, copied from ~/cmft_st_20261204; the measurement reads only the recording, no platform code).
T=~/cmft_fx_20261204; W=~/cmft_wf_20261203/recviews
cd $T/crypto_MFT_arb_platform; export PYTHONPATH=src; PY=~/cmft/venv/bin/python
for o in wf_clean wf_stressed; do [ -e $T/runs/$o ] && { echo "$o exists, not started"; exit 1; }; done
X=$($PY -c "import json,sys; print(json.load(open(sys.argv[1]))['p99'])" $T/runs/fast_move_2026-12-03_test.json) || exit 2
echo "fast_move_bps=$X (2026-12-03 TEST piece, Binance, p99 of 1 s mid move)" > $T/runs/fast_move_used.txt
COMMON="--recording $W/rec3v_d1202:2026-12-02 --recording $W/rec3v_d1203:2026-12-03 --train 1 --window expanding --dataset none --size 1 --hedge-min-notional 5 --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --recording-venues BYBIT,BINANCE"
L1="TRAIN = rec3v 2 Dec 19:32-24:00 UTC (4.46 h): TOO_SHORT under the ASSUMED 6 h rule; no accepted TRAIN day exists (build session table 3 Dec); TEST 3 Dec 00:00-17:57 ACCEPTED"
( nice -n 10 $PY -m new_backtest.batch_backtest session-wf perp_perp_maker_taker_v1_19 $T/runs/wf_clean $COMMON --label "$L1" > $T/runs/wf_clean.log 2>&1; echo $? > $T/runs/wf_clean.done ) &
echo "wf_clean $!" >> $T/runs/pids.txt
( nice -n 10 $PY -m new_backtest.batch_backtest session-wf perp_perp_maker_taker_v1_19 $T/runs/wf_stressed $COMMON --hedge-faults stressed --set hedge_faults.fast_move_bps=$X \
   --label "$L1" --label "fast_move_bps=$X MEASURED: p99 of the Binance 1 s mid move on the TEST day itself (coordinator rule)" > $T/runs/wf_stressed.log 2>&1; echo $? > $T/runs/wf_stressed.done ) &
echo "wf_stressed $!" >> $T/runs/pids.txt
wait
