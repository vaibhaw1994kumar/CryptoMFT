#!/bin/bash
# Sprint 2a (owner, typed 4 Dec: "Let the three-venue day finish, then run the realism switches on 3 Dec, the one accepted day").
# Frozen code outer 3b407bb / core 88a9a54 (~/client_proof/realism_2a/code_3b407bb_88a9a54, sha256 checked). v1_19 at this code has BOTH switches ON (804fe5d), so "each alone" is four runs:
#   base         both OFF  (--set both false, case-labelled)
#   cancel_only  session_cancel_time_basis ON, session_equal_time_policy OFF
#   equal_only   session_cancel_time_basis OFF, session_equal_time_policy ON
#   both         v1_19 as pinned, no override
# Recording: the Tokyo three-venue recording rec3v (2 Dec 19:32:34 to 3 Dec 17:57:24 UTC, stopped), replayed on v1_19's two venues; 3 Dec 00:00-17:57 is its ACCEPTED day.
# Same arguments as close-out stage C. Usage: run_realism.sh MINUTES OUTROOT [FUNDING_DIR]
# FUNDING_DIR (owner 4 Dec, "Yes, rerun them"): the settled funding files of 3 Dec (funding_history/, 0749c52) passed as --funding-rates; absent = no funding, as the first runs.
MIN=$1; OUT=$2; FD=$3
cd ~/client_proof/realism_2a/code_3b407bb_88a9a54/crypto_MFT_arb_platform || exit 1
REC=~/cmft_okx_rec_20261202c/rec3v
ARGS=(--recording $REC --date 2026-12-02 --dataset none --size 1 --hedge-min-notional 5 --recording-quality --s0-audit --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --recording-venues BINANCE,BYBIT --label "EXPLORATORY sprint 2a: v1_19, 1 SOL, rec3v 2-3 Dec, v1_19 fee presets, funding not included")
if [ -n "$FD" ]; then
  ARGS=("${ARGS[@]/funding not included/settled funding included (Binance + Bybit, 3 Dec)}" --funding-rates $FD/funding_BINANCE_SOLUSDT_20261203.jsonl --funding-rates $FD/funding_BYBIT_SOLUSDT_20261203.jsonl)
fi
run() { local name=$1; shift; mkdir -p $OUT; ( env -i HOME=$HOME PATH=/usr/bin:/bin PYTHONPATH=src nice -n 5 ~/cmft/venv/bin/python -B -m new_backtest.batch_backtest session perp_perp_maker_taker_v1_19 $OUT/$name $MIN "${ARGS[@]}" "$@" > $OUT/$name.log 2>&1; echo "exit $?" >> $OUT/$name.log ) & }
run base        --set session_cancel_time_basis=false --set session_equal_time_policy=false --case "sprint 2a base: both realism switches OFF"
run cancel_only --set session_equal_time_policy=false --case "sprint 2a: session_cancel_time_basis alone"
run equal_only  --set session_cancel_time_basis=false --case "sprint 2a: session_equal_time_policy alone"
run both
wait
echo DONE > $OUT/DONE
