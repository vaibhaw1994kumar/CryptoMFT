"""User 9 Dec (fill-to-hedge pipeline): run a replay wrapper under cProfile. A run wrapper, no logic: python3.12 profwrap.py [-B] SCRIPT ARGS...; the stats go to $PROF_OUT.
cProfile adds its own cost to every call, so absolute times are inflated; the shares inside the hedge path are what this is for."""
import cProfile, os, runpy, sys
args = [a for a in sys.argv[1:] if a != "-B"]
sys.dont_write_bytecode = True
sys.argv = args
prof = cProfile.Profile()
try:
    prof.runcall(runpy.run_path, args[0], run_name="__main__")
except SystemExit:
    pass
finally:
    prof.dump_stats(os.environ["PROF_OUT"])
