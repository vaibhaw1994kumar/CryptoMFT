#!/bin/bash
# User 6 Dec: "rerun the USD 500k parent on the Singapore VM" after core 3b190c1 (shortfall rows once) and 59d4ac4 (parent on the schedule step). Same arms, inputs and recording as cmft_sor_fix_sg_20261206T104452.
export RDIR=$HOME/cmft_sor_round_sg_20261206T173614 PY=/opt/cryptomft/venv/bin/python REC=$HOME/cmft_sor_round_sg_20261206T173614/rec3v_first400 MINMEM_KB=700000
bash $RDIR/run_fix.sh r_fix 90 & bash $RDIR/run_fix.sh fixed_ctl 90 & wait
bash $RDIR/run_fix.sh r_fix_cap 90 & bash $RDIR/run_fix.sh okx_hedge_cap 90 & wait
bash $RDIR/run_fix.sh okx_hedge 90 & bash $RDIR/run_fix.sh fixed_cap 90 & wait
bash $RDIR/run_fix.sh vwap 90 & bash $RDIR/run_fix.sh r_capctl 90 & wait
date -u > $RDIR/all.done
