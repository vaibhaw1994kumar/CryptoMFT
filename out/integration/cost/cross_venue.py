"""Thin caller (Part C, 1 Dec): the logic is new_backtest.impact_fit.cross_venue; the 14 Nov original is discarded/v1.18/out_integration_cost/cross_venue.py.
usage: cross_venue.py OUT_JSON    reads the pinned 14 Nov grids and, for the arb delay-drift join, shortfall/shortfall_rows.jsonl and out/integration/e3_sweep; never overwrites a file."""
import sys
sys.path.insert(0, "/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/src")
from new_backtest.impact_fit import main
main(["cross-venue", "/Users/vaibhav/Documents/Newproject/out/integration/cost/impact", *sys.argv[1:],
      "--shortfall-rows", "/Users/vaibhav/Documents/Newproject/out/integration/cost/shortfall/shortfall_rows.jsonl", "--e3-dir", "/Users/vaibhav/Documents/Newproject/out/integration/e3_sweep"])
