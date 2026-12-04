#!/bin/bash
# REMAINING ORDER 4 Dec, Part 1.4 (owner 4 Dec "Yes, use the keys"): proof 5b cases 7 (hedge_ioc_retry) and 8 (residual_unwind) with residual_policy.unwind_maker_venue_first ON (--unwind-maker-first, drill override). Keys only inside this process's environment.
D=~/cmft_p5b_mf_20261204
cd $D/code/crypto_MFT_arb_platform || exit 2
set -a; . ~/.cmft_testnet.env; . ~/.cmft_okx_demo.env; set +a
mkdir -p $D/run_1
PYTHONPATH=src timeout 5400 ~/cmft/venv/bin/python -B scripts/testnet_amend_drill.py $D/run_1 --profile perp_perp_maker_taker_v1_20 --keys env --steps P5B --fill-wait-s 600 --p5b-pairs BYBIT-BINANCE,BINANCE-OKX,OKX-BYBIT --p5b-cases hedge_ioc_retry,residual_unwind --unwind-maker-first > $D/run_1/p5b.log 2>&1
echo $? > $D/run_1/done.txt
echo DONE > $D/FINISHED
