#!/bin/zsh
# PASS 2 (after pass1_schema_miss: the v1_22 smokes were refused at start, config_schema did not know sor.symbol_cap_usd or sor.self_cross_preference; both added). SOR AND DESK ORDER 5 Dec, the owner's D12 answer (symbol cap per side, USD, at parent admission; sor.symbol_cap_usd, read only with sor.parent.admission_limits). Frozen copy = committed heads core b0b4c3e / outer 95cbaac + this diff.
# Gates: the gates7 test list (live tree, tests.out), v1_18 3h identity vs identity_baselines_3dec, G0. G1/G3 not run (owner rule).
cd /Users/vaibhav/Documents/Newproject
G=out/integration/sor_desk_5dec/gates8; T=/private/tmp/claude-501/s/706343286242/scratchpad/sor_tree8
RB=/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
C=(180 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src)
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 $G/runs/v118_off_3h $C > $G/runs/v118_off_3h.log 2>&1
python3.12 -I -c "
import json, sys; sys.path.insert(0, '$T/crypto_MFT_arb_platform/src')
from new_backtest.session_replay import compare_sessions
for base, run in (('out/integration/identity_baselines_3dec/v118_off_3h', 'v118_off_3h'),):
    r = compare_sessions(base, '$G/runs/' + run)
    open('$G/runs/compare_' + run + '.json', 'w').write(json.dumps(r, indent=1, default=str)); print(run, r.get('equal'), r.get('files_compared'), r.get('different'))
" > $G/runs/compare.log 2>&1
python3.12 crypto_MFT_arb_platform/scripts/compare_baselines.py hashes > $G/g0_hashes.txt 2>&1
cat $G/runs/compare.log; tail -1 $G/g0_hashes.txt
# not gates: v1_22 30 min of 29 Oct (two venues), a USD 30k twap parent with D12 on: (a) the profile's USD 500k cap (PASS expected), (b) cap USD 25k by override (REDUCE expected), (c) no cap for SOL (start refused)
P='{"side":"buy","target_usd":30000,"purpose":"entry","duration_s":600,"lookback_s":300,"cost_band_bps":15,"hedge_ratio":-1.0,"algo":{"name":"twap","slices":4},"reserve_at_admission":true,"admission_limits":true}'
S=(30 --size 1 --hedge-min-notional 5 --regime-boundaries $RB --s0-audit --src $T/crypto_MFT_arb_platform/src)
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/runs/v122_d12_500k $S --case d12_smoke --set "sor.parent=$P" > $G/runs/v122_d12_500k.log 2>&1; echo "d12 500k rc=$?"
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/runs/v122_d12_25k $S --case d12_smoke_25k --set "sor.parent=$P" --set 'sor.symbol_cap_usd={"SOL":25000}' > $G/runs/v122_d12_25k.log 2>&1; echo "d12 25k rc=$?"
python3.12 -I out/integration/day1/run_day.py perp_perp_maker_taker_v1_22 $G/runs/v122_d12_nocap $S --case d12_smoke_nocap --set "sor.parent=$P" --set 'sor.symbol_cap_usd={}' > $G/runs/v122_d12_nocap.log 2>&1; echo "d12 nocap rc=$?"
echo GATES_DONE
