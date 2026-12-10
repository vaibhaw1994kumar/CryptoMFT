"""CryptoMFT SDK, end to end, offline (NEW SDK BUILD T11). Every step calls an SDK name; nothing here is trading logic and nothing is sent.

    PYTHONPATH=src python3.12 examples/sdk_end_to_end.py
    PYTHONPATH=src python3.12 examples/sdk_end_to_end.py --recording data/live_sessions/solusdt/2026-10-29/SOLUSDT/<SESSION_ID> --date 2026-10-29 --minutes 10

Part 1 (always, the repository's own fixtures, no network): raw venue frames -> canonical events (normalize) -> L2 books (books).
Part 2 (with --recording, a local recording): recording identity and the U10 check (quality) -> a session replay of one profile through the
same path as `python -m new_backtest.batch_backtest session` (backtest) -> the run's hashes, economics gate and the 18 Nov section-18 evidence
(reports). Replay fills come from queue model v2, a calibrated L2 queue model: every figure is SIMULATED and EXPLORATORY.
"""
from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

import cryptomft_sdk
from cryptomft_sdk import backtest, books, config, normalize, quality, recording, reports

PLATFORM = Path(__file__).resolve().parents[1]


def part1(work: Path) -> None:
    raw = PLATFORM / "tests" / "fixtures" / "raw_depth.jsonl"            # two raw depth frames, Binance and Bybit (tracked fixture)
    canonical = work / "canonical.jsonl"
    manifest = normalize.normalize_raw_file(PLATFORM / "config" / "research.json", raw, canonical)
    print(f"normalize: {manifest['normalized_records']} canonical records, {manifest['rejected_records']} rejected -> {canonical.name}")
    venue_books: dict[str, books.OrderBook] = {}
    for line in canonical.read_text().splitlines():
        event = config.MarketEvent.from_dict(json.loads(line))     # the canonical envelope (DAT03); the books consume it as is
        book = venue_books.setdefault(event.venue, books.OrderBook(event.venue, event.instrument_id))
        book.apply(event)
    for venue, book in sorted(venue_books.items()):
        print(f"books: {venue} {book.instrument_id} state={book.state.value} bid={book.best_bid} ask={book.best_ask}")


def part2(args: argparse.Namespace, work: Path) -> None:
    ident = recording.recording_identity(args.recording)
    print(f"recording: {ident['parts']} parts, parts_manifest_sha256={ident['parts_manifest_sha256'][:16]}...")
    check = quality.verify_recording(args.recording)
    print(f"quality: refused={check['refused']} reasons={check['reasons']}")
    out = work / "replay"
    res = backtest.run_session(args.profile, out, str(args.minutes), "--recording", args.recording, "--date", args.date,
                               "--dataset", args.dataset, "--label", "EXPLORATORY", "--label", "SDK example")
    print(f"backtest: exit={res.exit_code} decision_sha256={res.decision_sha256} accounting_sha256={res.accounting_sha256}")
    print(f"backtest: gates={res.gate_verdicts}")
    for item in reports.release_evidence(out)["items"]:
        print(f"reports: {item['item']}: {item['state']}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--recording", help="a local recording session folder (part-NNNNNN/ inside)")
    ap.add_argument("--date", default="2026-10-29")
    ap.add_argument("--minutes", type=int, default=10)
    ap.add_argument("--profile", default="perp_perp_maker_taker_v1_21")   # a TEST profile: it can never send an order
    ap.add_argument("--dataset", default="mar2024")
    args = ap.parse_args()
    print(f"cryptomft_sdk {cryptomft_sdk.__version__}")
    with tempfile.TemporaryDirectory() as d:
        part1(Path(d))
        if args.recording:
            part2(args, Path(d))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
