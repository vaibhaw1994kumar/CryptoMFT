#!/bin/bash
# Owner 6 Dec ("Fix all the open items ... follow Ariel's doc and SOR answers doc"): the reruns after the fixes (core e26fce7 + the Bybit doc fix), rec3v (3 Dec three-venue day), Tokyo VM.
# Copy of tokyo_r/run_r.sh. Frozen git-archive of the committed heads (heads.txt) in $RDIR/code (sha256 checked). Leaves ~/cmft and recorder folders untouched.
# Usage: RDIR=<frozen folder> run_fix.sh ARM MINUTES [TAG]
#   r_fix          R (router per_slice), parent child rules (default), behind_ioc on, jitter seed 7 (fixed for comparability), venue cap 8000 SOL
#   fixed_ctl      the control: the same parent on the fixed pair (BYBIT rests, BINANCE hedges), no router (mode 1 benchmark)
#   r_fix_sweepoff r_fix with oms.session_limits.cancel_sweep_live_only false (the cancel-sweep OFF/ON pair: r_fix is ON, as v1_22)
#   r_capctl       r_fix with sor.parent.algo.child_rules strategy (children keep the arb's quote rules and the 15 s maker lifetime, as before the fix): separates the fix from the cap
#   r_fix_cap      (a) r_fix with the capital-plan fee tiers (CAP): OKX taker 1.5 < Binance 1.7; OKX's maker rebate is not credited
#   okx_hedge      (b) r_fix with rests BYBIT + BINANCE and OKX the only hedge venue (route map BYBIT/BINANCE -> OKX), as-run fees
#   fixed_cap      fixed_ctl at the capital-plan tiers: splits (a)'s gain into fee and route
#   okx_hedge_cap  okx_hedge at the capital-plan tiers
#   vwap           R with algo vwap: profile_shares from EARLIER days (29 + 30 Oct, BYBIT + BINANCE prints; OKX missing), bucket 300 s
# Parent: USD 500k buy, entry, hedge -1, 3600 s, lookback 900 s, D11 hold and D12 caps ON. 90-minute cut.
# Venue cap (arb.max_venue_imbalance_base) 8000 SOL: ASSUMED, a stand-in for the desk's USD 500k symbol cap (D12) plus margin headroom; it was 1500 (ASSUMED) in the R rerun, which stopped there.
# Lifted limits (ASSUMED): size 735 SOL (~USD 50k), margin capital bybit 300k / binance 400k / okx 200k. Results EXPLORATORY.
ARM=$1; MIN=$2; TAG=${3:-}
D=${RDIR:?}; PY=${PY:-~/cmft/venv/bin/python}; REC=${REC:-~/cmft_okx_rec_20261202c/rec3v}; O=$D/out_${ARM}${TAG}
# 6 Dec (user: "run them on the Singapore VM instead"): PY / REC can be set by the host's launcher; MINMEM_KB (0 = off) stops the run when MemAvailable falls below it
cd $D/code/crypto_MFT_arb_platform || exit 2
mkdir -p $O
BASE=(--set 'venues=["bybit","binance","okx"]' --set oms.book_gate_rule=valid_pair --set arb.max_venue_imbalance_base=8000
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
OKXH=(--set 'arb.maker_venues=["bybit","binance"]' --set 'execution.routing={"mode":"fixed","hedge_venue_of":{"BYBIT":"OKX","BINANCE":"OKX"}}')   # OKX as the hedge venue (user 6 Dec (b))
RMAP=(--set 'arb.maker_venues=["bybit","okx"]' --set 'execution.routing={"mode":"fixed","hedge_venue_of":{"BYBIT":"BINANCE","OKX":"BINANCE"}}')
PARQ() { echo "sor.parent={\"side\":\"buy\",\"target_usd\":500000,\"purpose\":\"entry\",\"duration_s\":3600,\"lookback_s\":900,\"cost_band_bps\":15,\"hedge_ratio\":-1.0,\"algo\":$1,\"reserve_at_admission\":true,\"admission_limits\":true}"; }
TWAP_R='{"name":"twap","slices":12,"jitter_seed":7,"behind_ioc":true,"router":"per_slice"}'
TWAP_F='{"name":"twap","slices":12,"jitter_seed":7,"behind_ioc":true}'
TWAP_RS='{"name":"twap","slices":12,"jitter_seed":7,"behind_ioc":true,"router":"per_slice","child_rules":"strategy"}'
case $ARM in
  r_fix)          X=("${RMAP[@]}" "${ASRUN[@]}" --set "$(PARQ "$TWAP_R")") ;;
  fixed_ctl)      X=("${RMAP[@]}" "${ASRUN[@]}" --set "$(PARQ "$TWAP_F")") ;;
  r_capctl)       X=("${RMAP[@]}" "${ASRUN[@]}" --set "$(PARQ "$TWAP_RS")") ;;    # cap-only control (user 6 Dec): r_fix with child_rules strategy = the code before the fix, cap 8000
  r_fix_cap)      X=("${RMAP[@]}" "${CAP[@]}" --set "$(PARQ "$TWAP_R")") ;;     # (a) user 6 Dec: r_fix at the capital-plan tiers (Bybit Supreme VIP, Binance VIP 9, OKX VIP 9; public schedules, not read)
  okx_hedge)      X=("${OKXH[@]}" "${ASRUN[@]}" --set "$(PARQ "$TWAP_R")") ;;   # (b) user 6 Dec: r_fix with BYBIT + BINANCE resting and OKX the only hedge venue (as-run fees)
  fixed_cap)      X=("${RMAP[@]}" "${CAP[@]}" --set "$(PARQ "$TWAP_F")") ;;     # user 6 Dec "Yes, run both": fixed pair BYBIT->BINANCE at the capital-plan tiers (route effect = r_fix_cap - fixed_cap; fee effect = fixed_cap - fixed_ctl)
  okx_hedge_cap)  X=("${OKXH[@]}" "${CAP[@]}" --set "$(PARQ "$TWAP_R")") ;;     # user 6 Dec "Yes, run both": okx_hedge at the capital-plan tiers (OKX taker 1.5)
  r_fix_sweepoff) X=("${RMAP[@]}" "${ASRUN[@]}" --set "$(PARQ "$TWAP_R")" --set oms.session_limits.cancel_sweep_live_only=false) ;;
  vwap)           SH=$($PY -c "import json; p=json.load(open('$D/vwap_profile_29_30oct.json')); print(json.dumps(p['shares']))")
                  X=("${RMAP[@]}" "${ASRUN[@]}" --set "$(PARQ "{\"name\":\"vwap\",\"bucket_s\":300,\"profile_shares\":$SH,\"behind_ioc\":true,\"router\":\"per_slice\"}")") ;;
  *) echo "unknown arm $ARM"; exit 2 ;;
esac
# 7 Dec (user "Yes, build it"): EXTRA_SET adds one --set to any arm, e.g. the fill-lot-floor after arm: EXTRA_SET=maker.fill_lot_floor=true, TAG=_lotf
[ -n "${EXTRA_SET:-}" ] && X+=(--set "$EXTRA_SET")
# 7 Dec (item 8): EXTRA_IMPACT = a JSON file of ImpactConfig fields, passed as --impact (level 3 is refused through --set: owner 1 Dec, an explicit --impact only, labelled by --case)
[ -n "${EXTRA_IMPACT:-}" ] && X+=(--impact "$EXTRA_IMPACT")
PYTHONPATH=src nice -n 10 $PY -B $D/run_obs_ems.py src $O perp_perp_maker_taker_v1_22 $MIN --recording $REC --date 2026-12-03 --dataset none \
  --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --size 735 \
  --funding-rates $D/funding_BINANCE_SOLUSDT_20261203.jsonl --funding-rates $D/funding_BYBIT_SOLUSDT_20261203.jsonl --funding-rates $D/okx_SOL-USDT-SWAP_funding.jsonl \
  --case sor_fix_$ARM "${BASE[@]}" "${X[@]}" \
  --label "SOR open items rerun (owner 6 Dec): v1_22, arm $ARM, routing fixed + map BYBIT/OKX->BINANCE, size 735 SOL (~USD 50k) ASSUMED, venue cap 8000 SOL ASSUMED, capital bybit 300k / binance 400k / okx 200k ASSUMED, OKX margin = copy of Binance tiers ASSUMED, 3 Dec three-venue day${EXTRA_SET:+, $EXTRA_SET}${EXTRA_IMPACT:+, impact level 3 first fit PROXY}; EXPLORATORY" \
  > $O/run.log 2> $O/run.err &
P=$!
echo $P > $O/pid
while kill -0 $P 2>/dev/null; do
  FREE=$(df -k ~ | awk 'NR==2{print $4}')
  if [ "$FREE" -lt 4194304 ]; then echo "STOPPED: free $FREE kB < 4 GB $(date -u)" >> $O/run.err; kill $P; fi
  MEM=$(awk '/MemAvailable/{print $2}' /proc/meminfo)
  if [ "${MINMEM_KB:-0}" -gt 0 ] && [ "$MEM" -lt "$MINMEM_KB" ]; then echo "STOPPED: MemAvailable $MEM kB < $MINMEM_KB kB $(date -u)" >> $O/run.err; kill $P; fi
  sleep 10
done
wait $P; RC=$?
find $O -name '*.jsonl' -size +0 -exec gzip -f {} \;
echo "rc=$RC $(date -u)" > $O/done.txt
