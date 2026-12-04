"""Acceptance (g), recorder I/O thread (owner 4 Dec: "yes, run the VM test after the I/O thread"): one INTERNAL_PAPER session on the live PUBLIC feeds (no keys, no order to any venue),
profile perp_perp_maker_taker_v1_21 (recorder close worker + I/O thread on). A run wrapper, no reusable logic: the paper config and the live-paper arguments are the parity command's own
(new_backtest.batch_backtest.parity_main steps 1-2; its replay and parity steps are NOT run). Two observation hooks only, because the CLI path records neither:
  - gc.callbacks: every collection's generation, start (s from the session start) and pause (ms) -> gc_pauses.json;
  - os.fsync timed (wall ns per call, any thread) -> fsync_timing.json; fsync per row = total fsync time / rows the recorder wrote (rows from the part manifests, summed afterwards).
usage: nice -n 19 PYTHON -I run_vm_paper.py SRC_DIR OUT_DIR MINUTES ROTATE_BYTES [PROFILE]"""
import datetime as dt
import gc
import json
import os
import sys
import threading
import time
from pathlib import Path

SRC, OUT, MINUTES, ROTATE = Path(sys.argv[1]), Path(sys.argv[2]), float(sys.argv[3]), int(sys.argv[4])
PROFILE = sys.argv[5] if len(sys.argv) > 5 else "perp_perp_maker_taker_v1_21"
sys.path.insert(0, str(SRC))
from new_backtest.batch_backtest import PARITY_DATASET, session_dataset  # noqa: E402
from new_backtest.profiles import apply_profile, load_profile  # noqa: E402
from new_backtest.session_replay import SessionReplay, dated_ticks  # noqa: E402

OUT.mkdir(parents=True, exist_ok=True)
date = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
profile = load_profile(PROFILE)
cfg = apply_profile(profile, dataset=session_dataset(profile, PARITY_DATASET), data_root="", pair="SOLUSDT", start_date=date, end_date=date, output_dir=str(OUT))
cfg.arb.max_position_base = 1.0
(OUT / "config.json").write_text(json.dumps(SessionReplay(cfg, profile, ticks=dated_ticks(date), recorded=True).raw_config, indent=1))
cmd = ["live-paper", "--config", str(OUT / "config.json"), "--output-dir", str(OUT / "live"), "--session-id", "vmg", "--binance-market", "linear", "--bybit-market", "linear",
       "--queue-sim", "--strategy-setup", "new_backtest.session_replay:live_paper_setup", "--strategy-profile", profile["name"], "--max-runtime-seconds", str(int(MINUTES * 60)), "--no-udp",
       "--rotate-bytes", str(ROTATE)]
(OUT / "paper_command.json").write_text(json.dumps({"argv": cmd, "pid": os.getpid(), "started_utc": dt.datetime.now(dt.timezone.utc).isoformat(), "profile": profile["name"], "date": date}, indent=1))

T0 = time.perf_counter_ns()
gc_rows, gc_start = [], {}


def _gc(phase, info):
    if phase == "start":
        gc_start["t"] = time.perf_counter_ns()
    elif "t" in gc_start:
        t = gc_start.pop("t")
        gc_rows.append((info["generation"], round((t - T0) / 1e9, 3), round((time.perf_counter_ns() - t) / 1e6, 3), info.get("collected", 0)))


gc.callbacks.append(_gc)
fsync_ns, fsync_lock, _real_fsync = [], threading.Lock(), os.fsync


def _timed_fsync(fd):
    t = time.perf_counter_ns()
    try:
        return _real_fsync(fd)
    finally:
        d = time.perf_counter_ns() - t
        with fsync_lock:
            fsync_ns.append(d)


os.fsync = _timed_fsync


def _write_hooks():
    def pct(xs, q):
        return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else None
    by_gen = {}
    for g, at, ms, _ in gc_rows:
        by_gen.setdefault(g, []).append(ms)
    (OUT / "gc_pauses.json").write_text(json.dumps({
        "summary": {f"gen{g}": {"n": len(v), "total_ms": round(sum(v), 1), "p50_ms": pct(sorted(v), 0.5), "p99_ms": pct(sorted(v), 0.99), "max_ms": max(v)} for g, v in sorted(by_gen.items())},
        "gen2_at_second_ms": [(at, ms) for g, at, ms, _ in gc_rows if g == 2], "rows_gen_at_s_ms_collected": gc_rows}, indent=1))
    with fsync_lock:
        xs = sorted(fsync_ns)
    (OUT / "fsync_timing.json").write_text(json.dumps({"calls": len(xs), "total_ms": round(sum(xs) / 1e6, 3), "p50_ms": None if not xs else pct(xs, 0.5) / 1e6,
                                                       "p99_ms": None if not xs else pct(xs, 0.99) / 1e6, "max_ms": None if not xs else xs[-1] / 1e6,
                                                       "note": "wall time of every os.fsync in the process (I/O thread and close worker); per row = total / rows written (summed from the part manifests afterwards)"}, indent=1))


sys.argv = ["crypto-stat-arb", *cmd]
from crypto_stat_arb.cli import main  # noqa: E402

try:
    main()
finally:
    _write_hooks()
    print("DONE", OUT)
