#!/bin/bash
# Block G, 11 Dec, G8f: rerun the two t60 arms of the 11 Dec hedge-leg smoke (optexec_11dec/smoke/run_smoke.sh) with eta0 and sigma0 ON THE HEDGE LEG'S OWN BASIS (G8e). A run wrapper, no logic.
# Everything else is the 11 Dec smoke, unchanged: v1_22 (TEST), the 29 Oct recording, first 20 minutes, --dataset mar2024, --size 1, the 29 Oct funding files, the USD 25,000 hedged TWAP parent.
# Settings (G8e, OBSERVATIONAL, INSUFFICIENT: the existing HEDGE_ADAPTIVE shadow rows, 2 rows from one book instant, 29 Oct 2026 09:59 UTC):
#   eta0 2.5584608299623665e-06 (book_eta on the BINANCE bids, dt 0.5 s, q = the whole hedge left), sigma0 0.0018257418583488933 (BINANCE mid, 1 s changes over 30 s, outright).
#   T0 60 s, dt 0.5 s, round trip 0.1 s: ASSUMED, as the 11 Dec t60 arms. eta0_basis {dt_s 0.5, BINANCE, bid, the whole hedge left, 2026-10-29}.
# Smoke mechanics only: no verdict is read from these two runs (G7: no comparison is read before PREREGISTRATION_G.md is committed). EXPLORATORY, simulated fills.
# 12 Dec (owner): sigma0_basis outright stated; a one-sided eta0_basis is refused in enforce on a hedge leg, so enforce_t60 no longer starts (its stored run is of 11 Dec, core 085b6c6).
# Usage (from Newproject/): [OUT=another folder, relative to crypto_MFT_arb_platform/ or absolute] run_g8f.sh shadow_t60 | enforce_t60
ARM=$1; cd crypto_MFT_arb_platform || exit 2; OUT=${OUT:-../out/integration/block_g_11dec/g8f}; F=../out/integration/sor_desk_5dec/funding_29oct
HA='{"normal_horizon_s":60.0,"eta0":2.5584608299623665e-06,"sigma0":0.0018257418583488933,"dt_s":0.5,"round_trip_s":0.1,"sigma0_basis":"outright","label":"Block G 11 Dec G8f: eta0 sigma0 OBSERVATIONAL from the 11 Dec smoke HEDGE_ADAPTIVE shadow rows (n 2, 29 Oct 09:59 UTC); T0 60 s, dt 0.5 s, round trip 0.1 s ASSUMED","eta0_basis":{"dt_s":0.5,"venue":"BINANCE","side":"bid","quantity_rule":"the whole hedge left at the decision","days":["2026-10-29"]}}'
BASE='"side":"buy","target_usd":25000,"purpose":"entry","duration_s":600,"lookback_s":60,"cost_band_bps":15,"start_after_s":60,"reserve_at_admission":true,"admission_limits":true'
TWAP='"name":"twap","slices":5,"jitter_seed":7,"behind_ioc":true'
case $ARM in
  shadow_t60|enforce_t60) M=${ARM%_t60} ;;
  *) echo "unknown arm"; exit 2 ;;
esac
X=(--dataset mar2024 --size 1 --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl
   --set "sor.parent={$BASE,\"hedge_ratio\":-1.0,\"algo\":{$TWAP}}" --set execution.hedge.adaptive_schedule=$M --set "execution.hedge.adaptive_schedule_settings=$HA" --case blockg_g8f_$ARM)
O=$OUT/out_hedge_$ARM
rm -f $O/routing_events.jsonl
export OBS_KEEP_EXTRA=HEDGE_ADAPTIVE,HEDGE_CHAIN,QUOTE_PLAN,HEDGE_SCHEDULE,BREAKER,KILL_SWITCH
PYTHONPATH=src nice -n 10 python3.12 -B ../out/integration/sor_desk_5dec/tokyo_part9/run_obs_ems.py $PWD/src $O perp_perp_maker_taker_v1_22 20 --recording ../data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42 --date 2026-10-29 "${X[@]}" \
  --label EXPLORATORY --label "Block G G8f rerun, arm hedge_$ARM, v1_22, 29 Oct first 20 min, size 1; eta0/sigma0 on the hedge basis (G8e, OBSERVATIONAL n 2); smoke mechanics" > $O.log 2> $O.err
echo "rc=$? $(date -u)" > $O.done
