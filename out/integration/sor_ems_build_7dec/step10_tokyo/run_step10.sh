#!/bin/bash
# Build instructions of 7 Dec, Step 10 (owner 7 Dec, DECISIONS.md row 1 "Yes, u can go for testnet"; this session "complete all steps"): the testnet drills, one after another, on the
# PINNED v1_20 plus per-run overrides (a TEST profile may not send orders, and that rule stays). A run wrapper, no logic. Bybit testnet, Binance USD-M futures testnet and OKX demo only.
# Keys: the VM's own mode-600 key files are read into THIS process's environment only (never printed, never written); the drill reads them with --keys env.
# Usage (from <frozen folder>/code/crypto_MFT_arb_platform): run_step10.sh OUTROOT [PYTHON]
OUT=$1; PY=${2:-python3.12}; P=perp_perp_maker_taker_v1_20; D=scripts/testnet_amend_drill.py
set -a; . ~/.cmft_testnet.env; . ~/.cmft_okx_demo.env; set +a
mkdir -p $OUT
run() { name=$1; shift; PYTHONPATH=src $PY -B $D $OUT/$name --keys env --profile $P "$@" > $OUT/$name.log 2> $OUT/$name.err; echo "rc=$? $(date -u)" > $OUT/$name.done; }
# 1. self-trade prevention per venue with sor.stp and purpose on every order (Step 1c), the three-venue start; up to 5 attempts, waiting up to 60 s for a two-tick spread
run stp --steps STP --stp-override --stp-set oms.order_purpose=true --stp-attempts 5 --stp-wait-s 60
# 2. amend drill on Bybit and Binance: A amend moves the same order, B amend to a crossing price (post-only reject), B2 out of band, T1 rest and cancel
run amend --steps A,B,B2,T1 --venues BYBIT,BINANCE
# 3. the forced cases on the three pairs: basic (a maker fill and its hedge), ioc_retry (an IOC unfilled), hedge_ioc_retry, restart_reconcile
run p5b --steps P5B --p5b-cases basic,ioc_retry,hedge_ioc_retry,restart_reconcile
# 4. the three-venue drill (quote and cancel, hedge) on the three pairs, flat first
run v3 --steps V3 --v3-flatten-first
date -u > $OUT/all.done
