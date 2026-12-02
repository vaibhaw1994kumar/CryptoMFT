"""Thin caller (Part C, 1 Dec): the logic is new_backtest.impact_prep; the 14 Nov original is discarded/v1.18/out_integration_cost/impact_prep.py.
usage: impact_prep.py march ROOT DAY OUT_NPZ [--start-s S --end-s E] [--validity]  |  impact_prep.py capture SESSION_DIR OUT_NPZ [--validity]    READ ONLY on its sources; never overwrites."""
import sys
sys.path.insert(0, "/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/src")
from new_backtest.impact_prep import main
main(sys.argv[1:])
