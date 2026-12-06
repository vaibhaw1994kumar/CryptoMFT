#!/bin/bash
# User 7 Dec ("Yes, build it"): the fill-lot-floor after arms. The same 8 arms, inputs, recording cut and code as cmft_sor_round_sg_20261206T173614 (the before arms), plus maker.fill_lot_floor=true (EXTRA_SET). EXPLORATORY.
export RDIR=$HOME/cmft_sor_lotf_sg_20261206T193604 PY=/opt/cryptomft/venv/bin/python REC=$HOME/cmft_sor_lotf_sg_20261206T193604/rec3v_first400 MINMEM_KB=700000 EXTRA_SET=maker.fill_lot_floor=true
bash $RDIR/run_fix.sh r_fix 90 _lotf & bash $RDIR/run_fix.sh fixed_ctl 90 _lotf & wait
bash $RDIR/run_fix.sh r_fix_cap 90 _lotf & bash $RDIR/run_fix.sh okx_hedge_cap 90 _lotf & wait
bash $RDIR/run_fix.sh okx_hedge 90 _lotf & bash $RDIR/run_fix.sh fixed_cap 90 _lotf & wait
bash $RDIR/run_fix.sh vwap 90 _lotf & bash $RDIR/run_fix.sh r_capctl 90 _lotf & wait
date -u > $RDIR/all.done
