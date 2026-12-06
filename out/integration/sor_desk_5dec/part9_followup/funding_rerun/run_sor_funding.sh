#!/bin/bash
# FUNDING RERUN (user 6 Dec: "Yes, rerun on Tokyo"): the same frozen code and inputs as ~/cmft_sor_20261205c (manifest checked, code diff empty), plus the OKX 3 Dec settled funding file (5 rows, sha256 d67ed98b..., outer 3c417d7). Cap arms only.
# SOR AND DESK ORDER (owner 5 Dec) part 9: desk-size runs on rec3v (3 Dec three-venue day), Tokyo VM.
# Frozen git-archive of the committed heads of the owner-answers batch (part 7 fix, D11, D12, E2, feeder fix, then the parent-hold fix core 05bcfb2 / outer 01de532) in ~/cmft_sor_20261205c/code (sha256 checked; heads in heads.txt). Leaves ~/cmft and recorder folders untouched.
# Usage: run_sor.sh ARM MINUTES [TAG]. ARM = dyn_asrun | dyn_cap | split_asrun | split_cap | parent_dyn | parent_dyn_lifted
# Parent: USD 500k buy, entry, hedge -1, TWAP 12 slices over 3600 s (Ariel 7.1), jitter seed 7, lookback 900 s, D11 hold and D12 caps ON (owner 5 Dec answers). 90-minute cut.
# Routing modes are exclusive in config (a split block is refused unless mode=split), so dynamic role and split are separate arms.
# Lifted limits (ASSUMED): size 735 SOL (~USD 50k), arb.max_venue_imbalance_base 1500, margin capital bybit 300k / binance 400k. Results EXPLORATORY.
ARM=$1; MIN=$2; TAG=${3:-}
D=~/cmft_sor_funding_20261206T062102; PY=~/cmft/venv/bin/python; O=$D/out_${ARM}${TAG}
cd $D/code/crypto_MFT_arb_platform || exit 2
mkdir -p $O
BASE=(--set 'venues=["bybit","binance","okx"]' --set oms.book_gate_rule=valid_pair --set arb.max_venue_imbalance_base=1500
      --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000
      --set 'margin.venues.okx={"initial_capital":200000.0,"mode":"cross","liquidation_fee_bps":10.0,"source":"ASSUMED","tiers":[{"max_notional":50000.0,"initial_rate":0.02,"maintenance_rate":0.01},{"max_notional":500000.0,"initial_rate":0.05,"maintenance_rate":0.025}]}')
# OKX margin: a copy of binance's section (as perp_perp_test_routing_split), capital 200k: ASSUMED. Capital 400/300/200k = the profile's sor.venue_budgets 40/30/20 renormalised without the 10% reserve
DYN=(--set 'arb.maker_venues=["bybit","binance","okx"]'
     --set 'execution.routing={"mode":"dynamic_role","maker_model_label":"ASSUMED_SPOT_FIT_NOT_PERP_CALIBRATED","hedge_venue_of":{"BYBIT":"BINANCE","BINANCE":"BYBIT","OKX":"BINANCE"}}')
SPL=(--set 'execution.routing={"mode":"split","hedge_venue_of":{"BYBIT":"BINANCE"},"split":{"hedge_venues":[{"venue":"BINANCE","instrument":"SOL-USDT-PERP"},{"venue":"OKX","instrument":"SOL-USDT-PERP"}],"walk_cost":true}}'
     --set arb.close_reservation=false
     --set 'hedge_faults={"seed":11,"response":"retry_unwind","query_before_replace":true,"max_retries":2,"retry_backoff_s":0.25,"entry_guard":true,"unwind_band_bps":15.0,"silent_carry_bound":"below_one_lot","dust_carry":"off","dust_alarm_after_s":60.0,"late_fill_after_close":"reopen","unwind_max_attempts":3,"unknown_query_max_attempts":3}')
# split arms: close_reservation false, dust_carry off, the three dust-bound keys removed: exactly what perp_perp_test_routing_split does (split refuses both, D4)
ASRUN=(--set fee_presets.okx=okx_perp_regular)
CAP=(--set fee_presets.bybit=bybit_perp_supreme_vip --set fee_presets.binance=binance_perp_vip9 --set fee_presets.okx=okx_perp_vip9)
PAR=(--set "sor.parent={\"side\":\"buy\",\"target_usd\":500000,\"purpose\":\"entry\",\"duration_s\":3600,\"lookback_s\":900,\"cost_band_bps\":15,\"hedge_ratio\":-1.0,\"algo\":{\"name\":\"twap\",\"slices\":12,\"jitter_seed\":7},\"reserve_at_admission\":true,\"admission_limits\":true}")
case $ARM in
  dyn_asrun)   X=("${DYN[@]}" "${ASRUN[@]}") ;;
  dyn_cap)     X=("${DYN[@]}" "${CAP[@]}") ;;
  split_asrun) X=("${SPL[@]}" "${ASRUN[@]}") ;;
  split_cap)   X=("${SPL[@]}" "${CAP[@]}") ;;
  parent_dyn)  X=("${DYN[@]}" "${ASRUN[@]}" "${PAR[@]}") ;;                      # cut (i): the desk base, gross per venue 1500 SOL (ASSUMED)
  parent_dyn_lifted) X=("${DYN[@]}" "${ASRUN[@]}" "${PAR[@]}" --gross 8000) ;;      # cut (ii): gross per venue lifted to 8000 SOL for the parent run only (ASSUMED)
  *) echo "unknown arm $ARM"; exit 2 ;;
esac
PYTHONPATH=src nice -n 10 $PY -B $D/run_obs_ems.py src $O perp_perp_maker_taker_v1_22 $MIN --recording ~/cmft_okx_rec_20261202c/rec3v --date 2026-12-03 --dataset none \
  --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --size 735 \
  --funding-rates $D/funding_BINANCE_SOLUSDT_20261203.jsonl --funding-rates $D/funding_BYBIT_SOLUSDT_20261203.jsonl --funding-rates $D/okx_SOL-USDT-SWAP_funding.jsonl --funding-rates $D/okx_SOL-USDT-SWAP_funding_3dec.jsonl \
  --case sor_desk_$ARM "${BASE[@]}" "${X[@]}" \
  --label "SOR desk order part 9 (owner 5 Dec): v1_22, arm $ARM, size 735 SOL (~USD 50k) ASSUMED, imbalance 1500 ASSUMED, capital bybit 300k / binance 400k / okx 200k ASSUMED, OKX margin = copy of Binance tiers ASSUMED, 3 Dec three-venue day; FUNDING RERUN 6 Dec (user: Yes, rerun on Tokyo): + OKX 3 Dec settled funding file; EXPLORATORY" \
  > $O/run.log 2> $O/run.err &
P=$!
echo $P > $O/pid
while kill -0 $P 2>/dev/null; do
  FREE=$(df -k ~ | awk 'NR==2{print $4}')
  if [ "$FREE" -lt 4194304 ]; then echo "STOPPED: free $FREE kB < 4 GB $(date -u)" >> $O/run.err; kill $P; fi
  sleep 30
done
wait $P; RC=$?
find $O -name '*.jsonl' -size +0 -exec gzip -f {} \;
echo "rc=$RC $(date -u)" > $O/done.txt
