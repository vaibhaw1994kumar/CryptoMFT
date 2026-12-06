"""Load test of the live market-data path with recorded websocket frames (audit Step 13).

Replays a capture's recorded order-book frames through ``LiveOrderBookService`` as
fast as the process can take them: raw capture, parse, normalise, validate, book
apply, timing monitor, gate and recording, exactly as live. Reports throughput,
per-frame processing time and (with --memory) traced memory after each pass.

    PYTHONPATH=src python scripts/load_test.py --capture data/live/<session> \\
        --config config/perp_research.json --venue BYBIT --passes 6 [--durable] [--memory]

Each pass replays the whole capture once with its timestamps shifted forward, so a
long run behaves like one continuous session. Numbers are for this host only.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import platform
import sys
import tempfile
import time
import tracemalloc

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from crypto_stat_arb.live_feed import LiveFeedSettings, LiveOrderBookService  # noqa: E402


def load_frames(capture: Path, venue: str, max_parts: int | None = None) -> list[dict]:
    """4 Dec: a part's wire.jsonl or wire.jsonl.gz (the VM recorder compresses parts); max_parts bounds memory on a shared host (None = every part)."""
    import gzip
    prefix = "orderbook." if venue == "BYBIT" else "depth"
    frames = []
    for part in sorted(capture.glob("part-*"))[:max_parts]:
        path = part / "wire.jsonl"
        with (path.open(encoding="utf-8") if path.exists() else gzip.open(part / "wire.jsonl.gz", "rt", encoding="utf-8")) as handle:
            for line in handle:
                row = json.loads(line)
                if row["venue"] == venue and (row["channel"].startswith(prefix) or row["channel"] == "rest-depth-snapshot"):     # 4 Dec: Binance's book starts from its recorded REST snapshot
                    frames.append(row)
    if not frames:
        raise SystemExit(f"no {venue} order-book frames in {capture}")
    return frames


def frame_levels(frame: dict) -> int:
    """Owner 6 Dec (EMS order step 5): the level updates (bid + ask entries) in one book frame, the 'events' of an events-per-second figure: Bybit data.b / data.a, Binance depth b / a,
    a REST snapshot bids / asks. Counted once per frame, outside the timed loop."""
    import base64
    data = frame["frame_data"]
    if str(frame.get("frame_encoding", "")).upper().startswith("BASE64"):
        data = base64.b64decode(data)
    try:
        msg = json.loads(data)
    except (TypeError, ValueError):
        return 0
    if isinstance(msg, dict) and isinstance(msg.get("data"), dict):
        msg = msg["data"]
    return sum(len(msg[k]) for k in ("b", "a", "bids", "asks") if isinstance(msg, dict) and isinstance(msg.get(k), list))


def config_for_rules(config: Path, rules_path: Path, out: Path) -> Path:
    """4 Dec (EMS step 13): the feed config for the RECORDED symbol. The research config is BTCUSDT; a SOLUSDT capture fed to it fails normalisation on every frame (the book applies nothing).
    Every instrument of `config` is moved to the rules file's symbol (instrument id, symbol, base) with that venue's tick, step, minimum quantity and notional from the rules file (fetched venue data)."""
    cfg = json.loads(config.read_text())
    rules = {k.upper(): v for k, v in json.loads(rules_path.read_text())["venues"].items()}
    old = cfg["instruments"][0]
    symbol = next(iter(rules.values()))["symbol"]
    base = symbol[: -len(old["quote"])]
    text = json.dumps(cfg).replace(old["instrument_id"], f"{base}-{old['quote']}-PERP").replace(old["symbol"], symbol)
    cfg = json.loads(text)
    for inst in cfg["instruments"]:
        r = rules[inst["venue"]]
        inst.update(base=base, tick_size=r["tick_size"], quantity_step=r["quantity_step"], min_quantity=r["min_quantity"], min_notional=r["min_notional"])
    out.write_text(json.dumps(cfg), encoding="utf-8")
    return out


def run(capture: Path, config: Path, venue: str, passes: int, durable: bool, memory: bool, max_parts: int | None = None) -> dict:
    frames = load_frames(capture, venue, max_parts)
    levels = sum(frame_levels(f) for f in frames)          # owner 6 Dec: counted before the timed loop
    linear = "linear" in config.read_text()
    timings: list[int] = []
    traced_mb: list[float] = []
    with tempfile.TemporaryDirectory() as directory:
        clock = {"ns": frames[0]["receive_ts_ns"]}
        service = LiveOrderBookService(
            config, Path(directory), "load-test",
            LiveFeedSettings(venues=(venue,), binance_market="linear" if linear else "spot",
                             bybit_market="linear" if linear else "spot", durable=durable),
            clock_ns=lambda: clock["ns"],
        )
        if memory:
            tracemalloc.start()
        span = frames[-1]["receive_ts_ns"] - frames[0]["receive_ts_ns"] + 1_000_000_000
        started = time.perf_counter()
        for index in range(passes):
            shift = index * span
            for frame in frames:
                clock["ns"] = frame["receive_ts_ns"] + shift
                before = time.perf_counter_ns()
                if frame["channel"] == "rest-depth-snapshot":
                    data = frame["frame_data"]
                    body = __import__("base64").b64decode(data) if str(frame.get("frame_encoding", "")).upper().startswith("BASE64") else data
                    service._process_binance_snapshot("https://load-test", body, clock["ns"])
                else:
                    service._process_websocket_frame(venue, "wss://load-test", frame["frame_data"],
                                                     channel=frame["channel"])
                if not memory:                  # the timings list would itself grow the traced memory
                    timings.append(time.perf_counter_ns() - before)
            if memory:
                traced_mb.append(round(tracemalloc.get_traced_memory()[0] / 1e6, 2))
            service.books[venue].start_resync("load-test pass boundary")   # each pass starts at its snapshot
        elapsed = time.perf_counter() - started
        book = service.books[venue]
        stats = book.stats
        result_book = {"gaps": stats.gaps, "deltas_applied": stats.deltas_applied, "snapshots": stats.snapshots}
        service.recorder.close({})
        service.ohlc_writer.close()
        service.ltp_writer.close()
    timings.sort()
    frames_done = len(frames) * passes

    def pct(q: float) -> float | None:
        if not timings:
            return None
        return round(timings[min(len(timings) - 1, int(len(timings) * q))] / 1e3, 1)

    return {
        "capture": str(capture), "venue": venue, "frames_per_pass": len(frames), "passes": passes,
        "durable": durable, "traced_memory": memory,
        "frames": frames_done, "frames_per_second": round(frames_done / elapsed),
        "level_updates_per_pass": levels, "level_updates_per_second": round(levels * passes / elapsed), "level_updates_per_frame": round(levels / len(frames), 2),
        "per_frame_us": {"p50": pct(0.5), "p99": pct(0.99), "p99_9": pct(0.999),
                         "max": round(timings[-1] / 1e3, 1) if timings else None},
        "recorded_live_rate_per_second": round(len(frames) / ((frames[-1]["receive_ts_ns"] - frames[0]["receive_ts_ns"]) / 1e9), 1),
        "traced_mb_after_each_pass": traced_mb,
        "book": result_book,
        "book_fed": result_book["snapshots"] > 0 and result_book["deltas_applied"] > 0,      # 4 Dec: a run whose book applied nothing measured the parser's refusals, not the feed path
        "config": str(config),
        "host": platform.platform(), "python": platform.python_version(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--venue", choices=("BINANCE", "BYBIT"), required=True)
    parser.add_argument("--passes", type=int, default=3)
    parser.add_argument("--durable", action="store_true", help="fsync every record, as live captures do")
    parser.add_argument("--memory", action="store_true", help="trace memory (slows processing several-fold)")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--max-parts", type=int, help="read only the first N parts (memory bound on a shared host)")
    parser.add_argument("--instrument-rules", type=Path, help="move the config's instruments to this rules file's symbol (the recorded one), e.g. config/instrument_rules_solusdt_perp.json")
    args = parser.parse_args()
    config = args.config
    if args.instrument_rules is not None:
        config = config_for_rules(args.config, args.instrument_rules, Path(tempfile.mkdtemp()) / f"load_test_{args.instrument_rules.stem}.json")
    report = run(args.capture, config, args.venue, args.passes, args.durable, args.memory, args.max_parts)
    text = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
