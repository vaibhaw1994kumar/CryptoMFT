#!/bin/zsh
# not gates: the two v1_22 parent smokes again through the observation wrapper (PARENT_ / DYNAMIC_ROUTE / RISK_GATE rows to routing_events.jsonl), on the gate tree. 29 Oct, 30 min, size 1 (venue cap 2 SOL).
# The dyn arm: dynamic_role on the two 29 Oct venues; with two venues hedge_venue_of must equal the fixed pair (the first dyn try with both directions was refused at start, run log kept).
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sor_desk_5dec/gates10; T=/private/tmp/claude-501/s/706343286242/scratchpad/sor_tree10
W=out/integration/sor_desk_5dec/tokyo_part9/run_obs_ems.py
REC=/Users/vaibhav/Documents/Newproject/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
P='{"side":"buy","target_usd":30000,"purpose":"entry","duration_s":600,"lookback_s":300,"cost_band_bps":15,"hedge_ratio":-1.0,"algo":{"name":"twap","slices":4,"behind_ioc":true},"reserve_at_admission":true,"admission_limits":true}'
COMMON=(30 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --recording $REC --date 2026-10-29 --dataset mar2024 --label EXPLORATORY --label "smoke: mechanics only")
python3.12 -B $W $T/crypto_MFT_arb_platform/src $G/runs/v122_clip_obs_30m perp_perp_maker_taker_v1_22 $COMMON --case slice_clip_obs_smoke --set "sor.parent=$P" > $G/runs/v122_clip_obs_30m.log 2>&1; echo "clip obs rc=$?"
python3.12 -B $W $T/crypto_MFT_arb_platform/src $G/runs/v122_clip_dyn_obs_30m perp_perp_maker_taker_v1_22 $COMMON --case slice_clip_dyn_obs_smoke --set "sor.parent=$P" --set 'arb.maker_venues=["bybit","binance"]' \
  --set 'execution.routing={"mode":"dynamic_role","maker_model_label":"ASSUMED_SPOT_FIT_NOT_PERP_CALIBRATED","hedge_venue_of":{"BYBIT":"BINANCE"}}' > $G/runs/v122_clip_dyn_obs_30m.log 2>&1; echo "dyn obs rc=$?"
echo SMOKES_DONE
