"""HOLE RULE COST (owner 5 Dec): the runner measure_hotpath.py hands to runpy for a `batch_backtest session` run (the wrapper has already put SRC on sys.path). A short-lived run wrapper."""
import sys
from new_backtest.batch_backtest import main
raise SystemExit(main(sys.argv[1:]))
