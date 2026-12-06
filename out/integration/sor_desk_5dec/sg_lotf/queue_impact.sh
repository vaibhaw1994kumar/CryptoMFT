#!/bin/bash
# User 7 Dec (item 8a): r_fix and fixed_ctl with the first impact fit (level 3, PROXY; impact_overlay_settings_first_fit.json without its label), after the fill-lot-floor arms (waits for all.done).
# Same folder, code, inputs and recording cut as the lotf arms; maker.fill_lot_floor NOT set here (off, as the before arms). EXPLORATORY.
export RDIR=$HOME/cmft_sor_lotf_sg_20261206T193604 PY=/opt/cryptomft/venv/bin/python REC=$HOME/cmft_sor_lotf_sg_20261206T193604/rec3v_first400 MINMEM_KB=700000
while [ ! -f $RDIR/all.done ]; do sleep 30; done
export EXTRA_SET='impact={"level":3,"form":"volume","y":0.1132,"sigma_daily_bps":546.8,"daily_volume":37353992.0,"delta_volume":0.44,"permanent_fraction":0.25,"kernel":"exp","tau_s":30.0,"cross_bybit_to_binance":0.247,"cross_binance_to_bybit":0.16}'
bash $RDIR/run_fix.sh r_fix 90 _impact & bash $RDIR/run_fix.sh fixed_ctl 90 _impact & wait
date -u > $RDIR/impact.done
