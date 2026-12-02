#!/bin/bash
# Part C2 default-path check: the existing fit outputs must reproduce byte for byte. TAG = before | after (the build).
# Reads the pinned 14 Nov grids and the Part C prep; writes only under partC2/repro_$TAG/. One fit at a time (8 GB shared).
set -e
TAG=${1:?before or after}
cd /Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform
export PYTHONPATH=src
O=../out/integration/sim_integrity_30nov/partC2/repro_$TAG
C=../out/integration/sim_integrity_30nov/partC
mkdir -p $O
python3.12 -m new_backtest.impact_fit first-fit ../out/integration/cost/impact $O/impact_fit.json > $O/first_fit.log 2>&1
python3.12 -m new_backtest.impact_fit follow ../out/integration/cost/impact $O > $O/follow.log 2>&1
python3.12 -m new_backtest.impact_fit partc $C/prep $O/partc --orig-npz-dir ../out/integration/cost/impact > $O/partc.log 2>&1
python3.12 - "$O" <<'PY' > $O/compare.txt
import filecmp, json, sys
from pathlib import Path
from new_backtest.impact_fit import json_diff
O = Path(sys.argv[1]); R = Path("../out/integration")
pairs = [(R/"cost/impact/impact_fit.json", O/"impact_fit.json"), (R/"cost/impact/impact_fit_follow.json", O/"impact_fit_follow.json"),
         (R/"cost/impact_overlay_settings.json", O/"follow_settings_default_isolated.json"), (R/"cost/impact_overlay_settings_upper.json", O/"follow_settings_upper_all_runs.json"),
         (R/"sim_integrity_30nov/partC/fit/impact_overlay_settings_partC.json", O/"partc/impact_overlay_settings_partC.json"),
         (R/"sim_integrity_30nov/partC/fit/impact_overlay_settings_partC_unfiltered.json", O/"partc/impact_overlay_settings_partC_unfiltered.json")]
for a, b in pairs:
    d = json_diff(json.loads(a.read_text()), json.loads(b.read_text()))
    print(f"{a.relative_to(R)} vs {b.name} | differing leaves: {len(d)} | byte-identical: {filecmp.cmp(a, b, shallow=False)}")
# partc_fit.json pins its inputs and records no time, so it must equal Part C's except for nothing
a, b = R/"sim_integrity_30nov/partC/fit/partc_fit.json", O/"partc/partc_fit.json"
d = json_diff(json.loads(a.read_text()), json.loads(b.read_text()))
print(f"{a.relative_to(R)} vs partc/partc_fit.json | differing leaves: {len(d)} | byte-identical: {filecmp.cmp(a, b, shallow=False)}")
for x in d[:10]: print("   ", x)
PY
cat $O/compare.txt
echo done > $O/repro.done
