#!/bin/zsh
# User 7 Dec ("Yes, add them"): v1_20, full 29 Oct day, 1 SOL clip, on the code with the execution benchmarks. A run wrapper, no logic.
# maker.fill_lot_floor=false: another session turned that switch on in the working copy of v1_20 at 21:05 UTC (uncommitted then), 12 s before the first start of this run, which
# was stopped. The override keeps this run on the profile the before run read (a6f85f70), so the only difference is the code.
# Before = out/integration/time_stop_close_7dec/runs/off: the same profile and arguments, started before the change (its modules were loaded from the old code).
cd /Users/vaibhav/Documents/Newproject
D=out/integration/exec_benchmarks_7dec; S=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/src
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $D/runs/after --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $S --set maker.fill_lot_floor=false --case exec_benchmarks_after > $D/runs/after.log 2>&1
echo "rc=$? $(tail -1 $D/runs/after.log | cut -c1-200)"
