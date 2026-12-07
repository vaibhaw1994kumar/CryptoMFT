#!/bin/bash
# Build instructions of 7 Dec, Step 11c: the passive-seeking SHADOW on the Step 8b TWAP parent (fixed pair), held-out windows; the signal against simulated passive fill quality (read by signal_vs_fills.py).
# A run wrapper, no logic. Same parent and settings as the Step 8a parent arms (step8_tokyo/run_step8a.sh): v1_22 TEST profile, a TWAP parent of USD 500k at 735 SOL (the strategy's own
# entries at 735 SOL send nothing, so every hedge is a parent child's), dataset mar2024 (maker de-dup windows only), two venues (Bybit maker, Binance hedge).
# WINDOWS, fixed by rule before any result was seen (7 Dec 2026): w1 = the parent's lookback starts 2 h after the recording's first print, w2 = 8 h after
#   (sor.parent.start_after_s, core session.py, Step 8b). The parent opens 900 s later, works 3600 s, and the run replays 600 s past its deadline.
#   Days: 29 Oct (14 h recorded), 30 Oct (24 h), 3 Dec (the three-venue recording with only Bybit and Binance kept: --recording-venues BINANCE,BYBIT). 3 days x 2 windows = 6 windows.
# ARMS: fixed (plan_choice off), shadow, enforce. Caps, chunks, deadline and weights as Step 8a, ASSUMED (7 Dec 2026, owner: not fitted, no tuning). All results EXPLORATORY: simulated fills.
# The run goes through the committed observer wrapper out/integration/sor_desk_5dec/tokyo_part9/run_obs_ems.py (batch_backtest session unchanged; it only appends the PARENT_* and
#   routing ledger rows to routing_events.jsonl, which summarize.py reads for completion). RUNOBS overrides its path.
# Usage: run_step11c.sh OUTROOT DAY RECORDING FUNDING_DIR WINDOW fixed [PYTHON]   DAY = 29 | 30 | 03; WINDOW = w1 | w2
# Run from crypto_MFT_arb_platform/ of a tree with Step 8b's core change.
OUT=$1; DAY=$2; REC=$3; F=$4; WIN=$5; ARM=$6; PY=${7:-python3.12}
case $DAY in
  29) DATE=2026-10-29; SFX=20261029; XV=() ;;
  30) DATE=2026-10-30; SFX=20261030; XV=() ;;
  03) DATE=2026-12-03; SFX=20261203; XV=(--recording-venues BINANCE,BYBIT --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP) ;;      # the 3 Dec recording names the swap SOL-USDT-SWAP (as Step 8a's 3v arms)
  *) echo "unknown day"; exit 2 ;;
esac
case $WIN in w1) START=7200 ;; w2) START=28800 ;; *) echo "unknown window"; exit 2 ;; esac
MIN=$(( (START + 900 + 3600 + 600) / 60 ))
test -d "$REC" || { echo "recording missing: $REC"; exit 2; }
PLAN='{"caps_bps":[2,5,15],"chunks":[1,2],"chunk_interval_s":0.5,"deadline_s":2.0,"weights":{"tail":1.0,"residual":1.0,"deadline":1.0,"label":"ASSUMED 7 Dec 2026, owner: not fitted"}}'
PARENT='"side":"buy","target_usd":500000,"purpose":"entry","duration_s":3600,"lookback_s":900,"cost_band_bps":15,"hedge_ratio":-1.0,"reserve_at_admission":true,"admission_limits":true,"algo":{"name":"twap","slices":12,"jitter_seed":7,"behind_ioc":true,"passive_seek":{"mode":"shadow","fill_prob":0.5,"wait_cost_bps":0.0,"favour_bps":0.0,"deadline_s":60}}'
X=(--dataset mar2024 --size 735 --set arb.max_venue_imbalance_base=8000 --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000
   --set "sor.parent={$PARENT,\"start_after_s\":$START}" --funding-rates $F/funding_BINANCE_SOLUSDT_$SFX.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_$SFX.jsonl "${XV[@]}")
# ARM is fixed only (the plan chooser off); the parent's algo carries passive_seek in shadow, p ASSUMED 0.5 and UNVALIDATED, wait cost 0, favour threshold 0 bps, take within 60 s of the deadline
case $ARM in fixed) ;; *) echo "only the fixed arm"; exit 2 ;; esac
O=$OUT/s11c_${DAY}_${WIN}; RUNOBS=${RUNOBS:-../out/integration/sor_desk_5dec/tokyo_part9/run_obs_ems.py}
test -f $RUNOBS || { echo "observer wrapper missing: $RUNOBS"; exit 2; }
mkdir -p $OUT
PYTHONPATH=src nice -n 10 $PY -B $RUNOBS $PWD/src $O perp_perp_maker_taker_v1_22 $MIN --recording $REC --date $DATE "${X[@]}" --case step11c_${WIN} \
  --label EXPLORATORY --label "Step 11c (build instructions of 7 Dec), day $DATE, window $WIN (parent lookback from ${START} s), passive-seeking SHADOW, p ASSUMED and UNVALIDATED; simulated fills" > $O.log 2> $O.err
echo "rc=$? $(date -u)" > $O.done
