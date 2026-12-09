#!/bin/bash
# N3 FITS (10 Dec 2026). A run wrapper, no logic: impact_fit n3 walks | tables (new_backtest/impact_fit.py n3_walks / n3_tables).
# FIT = 29 Oct, SELECTION = 30 Oct, HOLDOUT = NOT RUN. Grids: grids/ (links to the 7 Dec 29 Oct grid and the 6 Dec 30 Oct grid, read only). Recordings read only. Writes NEW files here only.
# Usage: run_n3.sh walks|tables
set -u
STAGE=$1
R=/Users/vaibhav/Documents/Newproject; N3=$R/out/integration/optexec_n_10dec/n3
CC=$R/out/integration/sor_ems_build_7dec/step6_fit/insample_29oct/session_cost_chain.jsonl
REC29=$R/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42
REC30=/Users/vaibhav/cmft_rec_copy/solusdt_oct30/93e115d71676480a9bd269194e7d22b9
cd $R/crypto_MFT_arb_platform || exit 2
PYTHONPATH=src python3.12 -B -m new_backtest.impact_fit n3 $STAGE $N3 $N3/grids --cost-chain $CC --recording 2026-10-29=$REC29 --recording 2026-10-30=$REC30 > $N3/$STAGE.log 2>&1
echo "rc=$? $(date -u)" > $N3/$STAGE.done
