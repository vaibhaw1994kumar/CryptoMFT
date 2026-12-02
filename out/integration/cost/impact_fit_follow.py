"""Thin caller (Part C, 1 Dec): the logic is new_backtest.impact_fit.follow; the 14 Nov original is discarded/v1.18/out_integration_cost/impact_fit_follow.py.
usage: impact_fit_follow.py OUT_DIR    reads the pinned 14 Nov grids; writes impact_fit_follow.json and two settings files under NEW names in OUT_DIR (never over the sweep's settings)."""
import sys
sys.path.insert(0, "/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/src")
from new_backtest.impact_fit import main
main(["follow", "/Users/vaibhav/Documents/Newproject/out/integration/cost/impact", *sys.argv[1:]])
