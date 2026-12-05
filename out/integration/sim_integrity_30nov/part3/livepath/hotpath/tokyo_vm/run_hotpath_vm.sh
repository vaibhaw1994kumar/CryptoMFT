#!/bin/bash
# Part 3 live-path gap (owner 5 Dec: "yes, run the hot-path timing on the Tokyo VM"): the depth-quality tracker's hot-path cost on the production host (Tokyo VM, owner-named 25 Nov).
# Frozen copy of committed outer 522851f / core f3f29f2 in this folder. First 3 h of the 29 Oct recording, the 20k rung. ON = v1_20 (depth_quality + hole_policy); OFF = v1_18 (no tracker).
# SERIAL, nothing else running. Timings only, not P&L. Never touches ~/cmft (venv only), the recorders or ~/data.
cd "$(dirname "$0")"
H=$PWD/out/integration/sim_integrity_30nov/part3/livepath/hotpath; T=$PWD/crypto_MFT_arb_platform/src; PY=~/cmft/venv/bin/python
RB=$PWD/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
mkdir -p vm_out/runs
{ date -u; uname -a; lscpu | grep -E "Model name|^CPU\(s\)|MHz"; $PY -V; uptime; } > vm_out/host.txt 2>&1
COMMON=(180 --size 204.1 --gross 408.2 --hedge-min-notional 5 --regime-boundaries $RB --set arb.close_pairs=reduce_only_quote --set arb.close_reservation=true --set arb.close_unfilled_after_s=60
        --set margin.venues.bybit.initial_capital=12000 --set margin.venues.binance.initial_capital=12000)
$PY -I $H/measure_hotpath.py vm_out/dq_on_v120.json $T -- perp_perp_maker_taker_v1_20 vm_out/runs/dq_on_v120 "${COMMON[@]}" --case hotpath-dq-on-vm > vm_out/dq_on_v120.log 2>&1
echo "exit $?" > vm_out/dq_on_v120.done
$PY -I $H/measure_hotpath.py vm_out/dq_off_v118.json $T -- perp_perp_maker_taker_v1_18 vm_out/runs/dq_off_v118 "${COMMON[@]}" --case hotpath-dq-off-vm > vm_out/dq_off_v118.log 2>&1
echo "exit $?" > vm_out/dq_off_v118.done
uptime >> vm_out/host.txt
echo done > vm_out/all.done
