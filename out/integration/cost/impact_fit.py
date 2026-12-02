"""Thin caller (Part C, 1 Dec): the logic is new_backtest.impact_fit.first_fit; the 14 Nov original is discarded/v1.18/out_integration_cost/impact_fit.py.
usage: impact_fit.py OUT_JSON [--no-holdout]    reads the pinned 14 Nov grids in out/integration/cost/impact; never overwrites a file."""
import sys
sys.path.insert(0, "/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/src")
from new_backtest.impact_fit import main
main(["first-fit", "/Users/vaibhav/Documents/Newproject/out/integration/cost/impact", *sys.argv[1:]])
