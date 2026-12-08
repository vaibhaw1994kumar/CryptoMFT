#!/bin/bash
# Optimal-execution note of 8 Dec, Steps S2 (shadow measurement) and S3 (arms). A run wrapper, no logic: it calls the Step 8b wrapper (step8b/run_step8b.sh, ARM fixed = the plan chooser
# off) with the arm's settings in EXTRA_SET and the arm's name as TAG. Same parent, windows and settings as Step 8b; see speed_s3/S3_PREREGISTRATION.md (committed before any S3 run).
# Usage: run_speed.sh OUTROOT DAY RECORDING FUNDING_DIR WINDOW ARM [PYTHON]   (run from crypto_MFT_arb_platform/ of a tree with S1 and batch 3)
# ARM: shadow | twap | adaptive | fixed_kappa | sweep | chunks | adaptive_d05 | adaptive_d08 | adaptive_lam05 | adaptive_lam2 ; a suffix _r2 runs the same arm again (determinism check);
#      twap_thin | adaptive_thin | twap_down | adaptive_down = the stress arms (below)
# Every arm: own takes refill (own_impact refill, impact level 0, own_refill_tau_s 3.5, ASSUMED: the isolated-run fit, not identified well). No price shift (level 0; review F11).
# Settings (ASSUMED 8 Dec 2026): ETA0 and SIGMA0 from the environment (S2: the 29 Oct w1 shadow medians), T0 1800 s, risk_basis gap, delta 1, kappa_tau_max 5, change_band 0.1,
# min_notional_usd 5, flow_y from the 29 Oct volume fit (record only). The label has no spaces (the 8b wrapper splits EXTRA_SET on spaces). EXPLORATORY, simulated fills.
OUT=$1; DAY=$2; REC=$3; F=$4; WIN=$5; ARM=$6; PY=${7:-python3.12}
: "${ETA0:?set ETA0}" "${SIGMA0:?set SIGMA0}"
S8=$(cd "$(dirname "$0")/../step8b" && pwd)/run_step8b.sh
BASE=${ARM%_r2}
# Stress arms (pre-registration dated note of 8 Dec): <arm>_thin = the hedge book thinned (--hedge-thin-book 1:0.5,0:0); <arm>_down = four 60 s Binance gateway outages placed by
# outages_s3.py from this day and window's twap run in OUTROOT (written once to OUTROOT/outages_s3_<day>_<window>.json; the twap run must have finished).
STRESS=""; XA=""
case $BASE in
  *_thin) STRESS=thin; BASE=${BASE%_thin}; XA="--hedge-thin-book 1:0.5,0:0" ;;
  *_down) STRESS=down; BASE=${BASE%_down}
          OJ=$OUT/outages_s3_${DAY}_${WIN}.json
          [ -f $OJ ] || python3 "$(dirname "$0")/outages_s3.py" "$OUT/out_${DAY}_${WIN}_fixed_twap" $OJ || { echo "no twap run to place the outages"; exit 2; }
          XA="--hedge-faults"; EXTRA_SET_MORE="${EXTRA_SET_MORE:-} hedge_faults.outages=$(python3 -c "import json; print(json.load(open('$OJ'))['set_value'])")" ;;
esac
ads() {   # $1 = eta0, $2 = extra settings fragment (with a leading comma) or empty
  echo "{\"risk_basis\":\"gap\",\"normal_horizon_s\":1800,\"eta0\":$1,\"sigma0\":$SIGMA0,\"label\":\"ASSUMED_8Dec2026_S3:eta0_sigma0_from_the_29Oct_w1_shadow_medians;T0_1800s\",\"flow_y\":{\"BINANCE\":{\"y\":0.1301,\"delta\":0.43},\"BYBIT\":{\"y\":0.01991,\"delta\":0.23}},\"kappa_tau_max\":5,\"change_band\":0.1,\"min_notional_usd\":5$2}"
}
HALF=$(python3 -c "print($ETA0*0.5)"); DBL=$(python3 -c "print($ETA0*2.0)")
case $BASE in
  shadow)         A="sor.parent.algo.adaptive=shadow sor.parent.algo.adaptive_settings=$(ads $ETA0)" ;;
  twap)           A="" ;;
  adaptive)       A="sor.parent.algo.adaptive=enforce sor.parent.algo.adaptive_settings=$(ads $ETA0)" ;;
  fixed_kappa)    A="sor.parent.algo.adaptive=enforce sor.parent.algo.adaptive_settings=$(ads $ETA0 ',"fixed_inputs":true')" ;;
  sweep)          A="sor.parent.algo.adaptive=enforce sor.parent.algo.adaptive_settings=$(ads $ETA0 ',"dt_s":3600')" ;;      # dt at least the duration: the first decision is the last, it takes everything
  chunks)         A="sor.parent.algo.child_tactic=ioc" ;;
  adaptive_d05)   A="sor.parent.algo.adaptive=enforce sor.parent.algo.adaptive_settings=$(ads $ETA0 ',"delta":0.5')" ;;
  adaptive_d08)   A="sor.parent.algo.adaptive=enforce sor.parent.algo.adaptive_settings=$(ads $ETA0 ',"delta":0.8')" ;;
  adaptive_lam05) A="sor.parent.algo.adaptive=enforce sor.parent.algo.adaptive_settings=$(ads $HALF)" ;;
  adaptive_lam2)  A="sor.parent.algo.adaptive=enforce sor.parent.algo.adaptive_settings=$(ads $DBL)" ;;
  *) echo "unknown arm $ARM"; exit 2 ;;
esac
R='own_impact=refill impact={"level":0,"own_refill_tau_s":3.5}'
TAG=$ARM XARGS="${XARGS:-} $XA" EXTRA_SET="$R $A ${EXTRA_SET_MORE:-}" bash $S8 "$OUT" "$DAY" "$REC" "$F" "$WIN" fixed "$PY"
