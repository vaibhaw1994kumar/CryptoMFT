#!/bin/zsh
# User 7 Dec ("Yes, build it"): fill lot floor, local after arm. v1_18 3h window (the identity window) with --set maker.fill_lot_floor=true, compared with identity_baselines_3dec/v118_off_3h (the before arm).
# Code: sor_tree20 = core 59d4ac4 / outer 24bab09 + the item 14 diff = committed core 9f96308 / outer eaaa9c7 for these files. EXPLORATORY.
cd /Users/vaibhav/Documents/Newproject
python3.12 -I /private/tmp/claude-501/s/706343286242/scratchpad/sor_tree20/out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 out/integration/sor_desk_5dec/item14_lotf_3h/v118_lotf_3h 180 --size 1 --hedge-min-notional 5 --regime-boundaries /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json --s0-audit --src /private/tmp/claude-501/s/706343286242/scratchpad/sor_tree20/crypto_MFT_arb_platform/src --set maker.fill_lot_floor=true --case item14_fill_lot_floor_on > out/integration/sor_desk_5dec/item14_lotf_3h/v118_lotf_3h.log 2>&1
echo rc=$? >> out/integration/sor_desk_5dec/item14_lotf_3h/v118_lotf_3h.log
