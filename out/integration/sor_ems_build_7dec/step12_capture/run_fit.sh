#!/bin/bash
# Step 12.2 (build instructions of 7 Dec), run on the Mac because the Singapore host cannot be reached: the impact forms on two RECORDED days.
#   Fit 29 Oct, score 30 Oct (the forward test). Then fit 30 Oct, score 29 Oct: for the stability of the fitted numbers across days only; it is not a forecast test (the order is reversed).
# Inputs (100 ms grids with validity flags, both venues with depth):
#   prep/data_capture_2026-10-29.npz   prepared today with `impact_prep capture <the 29 Oct recording> ... --validity` (existing command, committed code)
#   prep/data_capture_2026-10-30.npz   a link to discarded/v1.18/out_integration_cross_venue_6dec/ (built on the Tokyo host on 6 Dec; read only; sha256 in that folder's MANIFEST)
# Both days are in the date register as DEBUGGING ONLY: no number here is a final score. Writes partc2_fit.json into two NEW folders; no settings file, nothing a Level 3 run reads.
# A run wrapper, no logic. EXPLORATORY, PROXY (public prints and books).
set -e
cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform
export PYTHONPATH=src
O=../out/integration/sor_ems_build_7dec/step12_capture
[ -e $O/prep/data_capture_2026-10-30.npz ] || ln -s ../../../../../discarded/v1.18/out_integration_cross_venue_6dec/data_capture_2026-10-30.npz $O/prep/data_capture_2026-10-30.npz
python3.12 -m new_backtest.impact_fit partc2 $O/prep $O/fit_29_to_30 --train capture_2026-10-29 --select capture_2026-10-30 --binance-depth --imbalance-form > $O/fit_29_to_30.log 2>&1
echo "rc=$?" > $O/fit_29_to_30.done
python3.12 -m new_backtest.impact_fit partc2 $O/prep $O/fit_30_to_29 --train capture_2026-10-30 --select capture_2026-10-29 --binance-depth --imbalance-form > $O/fit_30_to_29.log 2>&1
echo "rc=$?" > $O/fit_30_to_29.done
