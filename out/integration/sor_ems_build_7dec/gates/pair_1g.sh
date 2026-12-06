#!/bin/zsh
# On/off pairs of Step 1c, 1f, 1b and 1g on ONE frozen tree (HEAD + 1a 1e 1d 1c 1f 1b 1g), 29 Oct, first 180 minutes. 1d has no pair (an operator command: no replay can reach it).
# v1_20 (the committed profile, not edited) with one switch set per run: one shared off arm, three on arms. Every figure set here is ASSUMED (build session, 7 Dec). EXPLORATORY, mechanics only.
T=$1; G=$2; R=/Users/vaibhav/Documents/Newproject; cd $R; F=$R/out/integration/sor_desk_5dec/funding_29oct
RB=$R/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
S29=$R/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42
RUN=(python3.12 -I $T/out/integration/day1/run_day.py)
C=(180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src)
$RUN perp_perp_maker_taker_v1_20 $G/runs/base_off $C --case step1_off > $G/runs/base_off.log 2>&1 &
$RUN perp_perp_maker_taker_v1_20 $G/runs/on_1c $C --set oms.order_purpose=true --case step1c_on > $G/runs/on_1c.log 2>&1 &
$RUN perp_perp_maker_taker_v1_20 $G/runs/on_1f $C --set 'oms.session_limits.loss_stop_abs_usdt={"session":-50,"per_venue":{"BYBIT":-50,"BINANCE":-50}}' --case step1f_on > $G/runs/on_1f.log 2>&1 &
$RUN perp_perp_maker_taker_v1_20 $G/runs/on_1b $C --set sor.route_checks=true --case step1b_on > $G/runs/on_1b.log 2>&1 &
wait
# 1g: the TWAP parent of the 1a pair (v1_22, TEST: the sor block a parent needs); on = the target cut from USD 500k to 300k twenty minutes after the open.
P='"side":"buy","target_usd":500000,"purpose":"entry","duration_s":3600,"lookback_s":900,"cost_band_bps":15,"hedge_ratio":-1.0,"algo":{"name":"twap","slices":12,"jitter_seed":7,"behind_ioc":true},"reserve_at_admission":true,"admission_limits":true'
V='"side":"buy","target_usd":500000,"purpose":"entry","duration_s":3600,"lookback_s":900,"cost_band_bps":15,"hedge_ratio":-1.0,"reserve_at_admission":true,"admission_limits":true'
PC=(180 --size 735 --src $T/crypto_MFT_arb_platform/src --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl
    --set arb.max_venue_imbalance_base=8000 --set margin.venues.bybit.initial_capital=300000 --set margin.venues.binance.initial_capital=400000)
$RUN perp_perp_maker_taker_v1_22 $G/runs/amend_off $PC --set "sor.parent={$P}" --case step1g_amend_off > $G/runs/amend_off.log 2>&1 &
$RUN perp_perp_maker_taker_v1_22 $G/runs/amend_on $PC --set "sor.parent={$P,\"amend\":{\"at_s\":1200,\"target_usd\":300000}}" --case step1g_amend_on > $G/runs/amend_on.log 2>&1 &
# 1g: a VWAP parent whose profile is loaded from the SAME day's recording must be declined as look-ahead (the only recorded day on this machine is 29 Oct; the identity of loaded
# against pasted shares needs an earlier day and runs on the Tokyo host, 30 Oct with the 29 Oct profile).
$RUN perp_perp_maker_taker_v1_22 $G/runs/vwap_lookahead $PC --set "sor.parent={$V,\"algo\":{\"name\":\"vwap\",\"bucket_s\":300,\"behind_ioc\":true,\"profile_sessions\":[\"$S29\"]}}" --case step1g_vwap_lookahead > $G/runs/vwap_lookahead.log 2>&1 &
wait
for f in base_off on_1c on_1f on_1b amend_off amend_on vwap_lookahead; do echo "$f: $(tail -1 $G/runs/$f.log | cut -c1-160)"; done
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
for a, b in (('base_off', 'on_1c'), ('base_off', 'on_1f'), ('base_off', 'on_1b'), ('amend_off', 'amend_on')):
    r = compare_sessions('$G/runs/' + a, '$G/runs/' + b)
    open('$G/runs/compare_' + b + '.json', 'w').write(json.dumps(r, indent=1, default=str)); print(b, r.get('equal'), r.get('files_compared'), r.get('different'))
"
