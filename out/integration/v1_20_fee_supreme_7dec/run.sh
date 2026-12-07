#!/bin/zsh
# Owner 7 Dec (Bybit Supreme fee tier): v1_20 before (committed, bybit_perp_vip5) vs after (--set fee_presets.bybit=bybit_perp_supreme_vip). 29 Oct full day, size 1, run_day.py on a frozen
# tree (git archive outer 7b3cc14 / core f5c69f7, scratchpad). EXPLORATORY. Usage: run.sh ARM   (ARM = before_1 | after_1)
cd /Users/vaibhav/Documents/Newproject
G=out/integration/v1_20_fee_supreme_7dec; T=/private/tmp/claude-501/s/591954114838/scratchpad/v120_fee; F=$PWD/out/integration/sor_desk_5dec/funding_29oct
COMMON=(--size 1 --hedge-min-notional 5 --regime-boundaries crypto_MFT_arb_platform/config/regime_boundaries_day1_2026-10-29_insample.json
        --funding-rates $F/funding_BINANCE_SOLUSDT_20261029.jsonl --funding-rates $F/funding_BYBIT_SOLUSDT_20261029.jsonl)
case $1 in
  before_1) X=(--case v120_fee_before) ;;
  after_1)  X=(--set fee_presets.bybit=bybit_perp_supreme_vip --case v120_fee_supreme) ;;
  *) echo "unknown arm"; exit 2 ;;
esac
python3.12 -I $T/out/integration/day1/run_day.py perp_perp_maker_taker_v1_20 $G/$1 $COMMON $X --src $T/crypto_MFT_arb_platform/src > $G/$1.log 2>&1
echo "$1 rc=$? $(date -u +%H:%M:%S)" >> $G/done.txt
