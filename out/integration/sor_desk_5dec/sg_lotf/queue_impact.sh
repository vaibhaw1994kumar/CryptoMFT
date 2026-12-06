#!/bin/bash
# User 7 Dec (item 8a): r_fix and fixed_ctl with the first impact fit (level 3, PROXY; impact_overlay_settings_first_fit.json without its label), after the fill-lot-floor arms (waits for all.done).
# Same folder, code, inputs and recording cut as the lotf arms; maker.fill_lot_floor NOT set here (off, as the before arms). EXPLORATORY.
export RDIR=$HOME/cmft_sor_lotf_sg_20261206T193604 PY=/opt/cryptomft/venv/bin/python REC=$HOME/cmft_sor_lotf_sg_20261206T193604/rec3v_first400 MINMEM_KB=700000
while [ ! -f $RDIR/all.done ]; do sleep 30; done
export EXTRA_IMPACT=$RDIR/impact_first_fit_settings.json     # 7 Dec fix: --impact (a --set of level 3 is refused)
bash $RDIR/run_fix.sh r_fix 90 _impact & bash $RDIR/run_fix.sh fixed_ctl 90 _impact & wait
date -u > $RDIR/impact.done
