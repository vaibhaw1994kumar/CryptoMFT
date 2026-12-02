#!/bin/zsh
# W12 items 2-7 smoke (NOT a measurement): 30 minutes of the 29 Oct recording with every new switch ON, to show none of them crashes on a real recording.
cd /Users/vaibhav/Documents/Newproject
SES=/Users/vaibhav/Documents/Newproject/data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728a3054812a48035a1b3e02d42
python3.12 -I -c "
import sys; sys.path.insert(0, '/private/tmp/claude-501/-Users-vaibhav-Documents-Newproject-FAST-MM/cf487264-c6cb-4f5c-b08a-e107e0a110a2/scratchpad/commit3/treeW2/crypto_MFT_arb_platform/src')
from new_backtest.batch_backtest import main
raise SystemExit(main(['session', 'perp_perp_maker_taker_v1_18', 'out/integration/w12_batch/gates_items_2_4_5_6_7/runs/smoke_all_on', '30', '--size', '1', '--recording', '$SES', '--date', '2026-10-29', '--dataset', 'mar2024', '--case', 'w12_all_switches_on_smoke',
  '--set', 'recorded_truth_books=true', '--set', 'session_cancel_time_basis=true', '--set', 'session_equal_time_policy=true', '--set', 'markout_resolve=exact', '--set', 'markout_mid_max_age_s=2.0',
  '--set', 'rpi_flag_any_case=true', '--keepalive-notes', '--recording-quality', '--label', 'SMOKE: all W12 switches on, 30 min']))
" > out/integration/w12_batch/gates_items_2_4_5_6_7/runs/smoke_all_on.log 2>&1; echo "smoke exit $?" >> out/integration/w12_batch/gates_items_2_4_5_6_7/runs/smoke_all_on.log
