"""Run wrapper (9 Dec, owner "yes put measured processing time in v1_20"; short-lived, no logic): runs step13c/run_burst_timing.py unchanged, and with NOEV=1 first makes the
execution layer's set_evidence_provider store None, so the replay-only routing evidence (session_replay._routing_evidence: VenueState.depth_quality, journalled with each layer
intent and child, OBSERVATION ONLY; a paper session never attaches it) is not computed. The hedge-path stage with and without it says how much of the 13c 5.12 ms is replay-only.
Usage: python -B noev_timing.py <src_dir> <out_dir> <profile> <batch_backtest session args...>"""
import os
import runpy
import sys

sys.path.insert(0, sys.argv[1])
if os.environ.get("NOEV") == "1":
    from crypto_stat_arb.ems import layer as L
    orig = L.ExecutionLayer.set_evidence_provider
    L.ExecutionLayer.set_evidence_provider = lambda self, fn: orig(self, None)
sys.argv = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "step13c", "run_burst_timing.py"), *sys.argv[1:]]
runpy.run_path(sys.argv[0], run_name="__main__")
