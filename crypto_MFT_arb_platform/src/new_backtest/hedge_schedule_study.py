"""C5 hedge schedule study: a HARNESS only (owner decision 6, 21 Nov; scope option (1)-(3), owner 21 Nov). No logic of the strategy or the venue lives here.

What it does, and nothing more:
  1. ONE fast replay of a profile on a recorded day, through the session command (`python -m new_backtest.batch_backtest session`): never a loop of its own. `--from-run DIR` reuses a run the
     command already wrote (the same outputs), so no replay is repeated.
  2. Reads the hedge decision moments of that run from its own outputs (the hedge intents of `session_intent_journal.jsonl`: time, venue, side, size) and rebuilds the hedge venue's RECORDED book
     at each piece's send time from the recording (read only).
  3. Evaluates each schedule arm (fast, capped_chunks, slices) OFFLINE with the pure `crypto_stat_arb.ems.venue_selector.hedge_schedule` and `schedule_refusal`: each piece walks the recorded book
     at its own send time. COUNTERFACTUAL: nothing is sent, nothing is fed back into the run.

Limits, stated in every output:
  - The decisions are the candidate's OWN hedges (1 SOL clip on 29 Oct 2026). This does NOT reproduce the earlier study's 100 / 500 / 1000 SOL M-vs-P numbers (its decision sampler and its
    own-consumption refill model are not ported, by the owner's choice).
  - A piece walks the recorded book as it was; earlier pieces' own consumption is not remembered (ASSUMED: no own-consumption memory between pieces).
  - The book is the recorder's view at arrival (receive time), not the session's delayed view.
  - The arm parameters are harness arguments (ASSUMED), not profile keys; the session runtime runs `fast` only (non-fast schedules are NOT APPROVED in the OMS).

usage: python -m new_backtest.hedge_schedule_study OUT_DIR --recording DIR [--from-run DIR | --profile NAME --date YYYY-MM-DD [session options...]]
       [--chunk-qty Q --chunk-interval-s S --slices N --horizon-s T --kappa-h K --round-trip-s R]
"""
from __future__ import annotations

import argparse
import bisect
import json
import statistics
import sys
from decimal import Decimal
from pathlib import Path

LABEL = ("COUNTERFACTUAL, EXPLORATORY: schedules evaluated OFFLINE on the candidate's own hedge decisions and the recorded hedge-venue books; nothing was sent or fed back. Covers the candidate's "
         "own hedges (1 SOL clip); does NOT reproduce the earlier study's 100/500/1000 SOL M-vs-P numbers.")
ASSUMED = ["no own-consumption memory between pieces (each piece walks the recorded book at its send time)", "the book is the recorder's view at arrival, not the session's delayed view",
           "arm parameters are harness arguments", "round trip for the refusal check: the run's hedge send-to-fill p50 when given, else the --round-trip-s argument"]


def hedge_decisions(run_dir: Path) -> list[dict]:
    """The hedge intents of a session run (its own journal): time (s), venue, side, qty."""
    out = []
    with (Path(run_dir) / "session_intent_journal.jsonl").open() as fh:
        for line in fh:
            r = json.loads(line)
            if r.get("event") == "intent" and r.get("role") == "hedge":
                out.append({"intent_id": r["intent_id"], "ts": float(r["created_ts"]), "venue": r["venues"][0], "side": r["side"], "qty": float(r["qty"])})
    return sorted(out, key=lambda d: d["ts"])


def book_snapshots(recording: Path, venue: str, times_ns: list[int], depth: int = 50) -> dict[int, dict]:
    """The recorded book of `venue` as of each requested time (the last book event received at or before it): {t: {"bids": [(px, qty)], "asks": [...], "receive_ts_ns", "valid"}}. Read only."""
    from crypto_stat_arb.models import EventType
    from crypto_stat_arb.orderbook import OrderBook
    from .session_replay import iter_recorded_events
    want = sorted(set(times_ns))
    out: dict[int, dict] = {}
    book, i, last_ts = None, 0, None

    def snap():
        if book is None or not book.bids or not book.asks:
            return {"bids": [], "asks": [], "receive_ts_ns": last_ts, "valid": False}
        return {"bids": sorted(book.bids.items(), reverse=True)[:depth], "asks": sorted(book.asks.items())[:depth], "receive_ts_ns": last_ts, "valid": book.is_tradable}
    for ev in iter_recorded_events(recording):
        if getattr(ev, "venue", None) != venue or getattr(ev, "event_type", None) not in (EventType.BOOK_SNAPSHOT, EventType.BOOK_DELTA):
            continue
        while i < len(want) and ev.receive_ts_ns > want[i]:
            out[want[i]] = snap()
            i += 1
        if i >= len(want):
            break
        if book is None:
            book = OrderBook(ev.venue, ev.instrument_id)
        book.apply(ev)
        last_ts = ev.receive_ts_ns
    while i < len(want):
        out[want[i]] = snap()
        i += 1
    return out


def walk_bps(snapshot: dict, side: str, qty: float) -> tuple[float | None, float | None]:
    """(VWAP cost in bps against the touch, >= 0 = worse; filled share) of taking `qty` on the recorded book (a sell takes the bids). None when the book is not usable."""
    levels = snapshot["bids"] if side == "sell" else snapshot["asks"]
    if not snapshot.get("valid") or not levels:
        return None, None
    touch = float(levels[0][0])
    left, notional = Decimal(str(qty)), Decimal(0)
    for px, q in levels:
        take = min(left, q)
        notional += take * px
        left -= take
        if left <= 0:
            break
    filled = Decimal(str(qty)) - left
    if filled <= 0:
        return None, 0.0
    vwap = float(notional / filled)
    return ((vwap - touch) / touch * 1e4) * (1 if side == "buy" else -1) + 0.0, float(filled) / qty


def evaluate(decisions: list[dict], books: dict[int, dict], arms: dict[str, dict], *, lot: float, min_qty: float, round_trip_s: float, residual_clock_s: float,
             breaker_net_exposure_s: float | None) -> dict:
    """Per arm: pieces, refusals (schedule_refusal before the first send), VWAP cost against the decision-time touch (bps, weighted by quantity), unhedged base-seconds and the share filled."""
    from crypto_stat_arb.ems.venue_selector import hedge_schedule, schedule_refusal
    result = {}
    for name, spec in arms.items():
        rows = []
        for d in decisions:
            sched = hedge_schedule(d["qty"], spec["mode"], lot=lot, min_qty=min_qty, **spec.get("params", {}))
            refusal = schedule_refusal(sched, round_trip_s=round_trip_s, residual_clock_s=residual_clock_s, breaker_net_exposure_s=breaker_net_exposure_s)
            t0 = int(round(d["ts"] * 1e9))
            decision_book = books.get(t0)
            touch_levels = (decision_book or {}).get("bids" if d["side"] == "sell" else "asks") or []
            if refusal or not touch_levels:
                rows.append({"intent_id": d["intent_id"], "pieces": len(sched), "refused": refusal or "NO_BOOK_AT_DECISION"})
                continue
            touch0 = float(touch_levels[0][0])
            notional, filled, base_s = 0.0, 0.0, 0.0
            remaining, prev_off = d["qty"], 0.0
            for off, q in sched:
                base_s += remaining * (off - prev_off)                          # exposure still open, times the wait until this piece is sent
                prev_off = off
                snap = books.get(t0 + int(round(off * 1e9)))
                cost, share = walk_bps(snap, d["side"], q) if snap else (None, None)
                levels = (snap or {}).get("bids" if d["side"] == "sell" else "asks") or []
                if cost is None or not levels:
                    continue
                px = float(levels[0][0]) * (1 + (cost / 1e4) * (1 if d["side"] == "buy" else -1))
                notional += px * q * share
                filled += q * share
                remaining -= q * share
            vwap = notional / filled if filled else None
            rows.append({"intent_id": d["intent_id"], "pieces": len(sched), "refused": None, "filled_share": filled / d["qty"] if d["qty"] else None,
                         "cost_vs_decision_touch_bps": None if vwap is None else ((vwap - touch0) / touch0 * 1e4) * (1 if d["side"] == "buy" else -1) + 0.0,
                         "unhedged_base_seconds": base_s})
        done = [r for r in rows if not r["refused"] and r.get("cost_vs_decision_touch_bps") is not None]
        result[name] = {"spec": spec, "decisions": len(rows), "refused": sum(1 for r in rows if r["refused"]),
                        "refusal_reasons": sorted({r["refused"].split(":")[0] for r in rows if r["refused"]}),
                        "cost_bps_mean": statistics.fmean(r["cost_vs_decision_touch_bps"] for r in done) if done else None,
                        "cost_bps_p50": statistics.median(r["cost_vs_decision_touch_bps"] for r in done) if done else None,
                        "unhedged_base_seconds_mean": statistics.fmean(r["unhedged_base_seconds"] for r in done) if done else None,
                        "filled_share_mean": statistics.fmean(r["filled_share"] for r in done) if done else None, "rows": rows}
    return result


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="hedge_schedule_study", description=__doc__.split("\n")[0])
    p.add_argument("out_dir")
    p.add_argument("--recording", required=True, help="the recorder's session directory (read only)")
    p.add_argument("--from-run", default=None, help="reuse a run the session command already wrote (no replay)")
    p.add_argument("--profile", default="perp_perp_maker_taker_v1_18")
    p.add_argument("--date", default=None, help="the recording's UTC date (needed when the harness runs the replay)")
    p.add_argument("--dataset", default=None, help="the profile's dataset_settings entry for the replay, or none; needed when the harness runs the replay (W12 item 1: the session command no longer defaults to mar2024)")
    p.add_argument("--session-arg", action="append", default=[], help="an extra option passed to `batch_backtest session` (repeatable)")
    p.add_argument("--chunk-qty", type=float, default=0.5, help="capped_chunks: piece size (ASSUMED harness argument)")
    p.add_argument("--chunk-interval-s", type=float, default=0.5, help="capped_chunks: time between pieces (ASSUMED)")
    p.add_argument("--slices", type=int, default=4, help="slices: number of pieces (ASSUMED)")
    p.add_argument("--horizon-s", type=float, default=2.0, help="slices: horizon (ASSUMED)")
    p.add_argument("--kappa-h", type=float, default=0.0, help="slices: kappa*H of the AC-shaped trajectory, 0 = linear (ASSUMED)")
    p.add_argument("--round-trip-s", type=float, default=None, help="round trip for the refusal check; default: the run's hedge send-to-fill p50 (causal_intervals.json)")
    p.add_argument("--lot", type=float, default=0.01)
    p.add_argument("--min-qty", type=float, default=0.0)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if args.from_run:
        run_dir = Path(args.from_run)
    else:
        if not args.date or not args.dataset:
            raise SystemExit("--date and --dataset are needed when the harness runs the replay (or give --from-run)")
        from .batch_backtest import main as batch_main
        run_dir = out / "fast_run"
        code = batch_main(["session", args.profile, str(run_dir), "--recording", args.recording, "--date", args.date, "--dataset", args.dataset, *args.session_arg])
        if code:
            raise SystemExit(f"the session command failed ({code})")
    manifest = json.loads((run_dir / "session_manifest.json").read_text())
    if manifest.get("profile") != args.profile:
        raise SystemExit(f"the run is of profile {manifest.get('profile')}, not {args.profile}")
    hedge = (((manifest.get("execution_layer") or {}).get("layer") or {}).get("config") or {}).get("hedge") or {}
    if hedge.get("schedule", "fast") != "fast":
        raise SystemExit("the reference run must be a fast run")
    decisions = hedge_decisions(run_dir)
    from new_backtest.profiles import load_profile
    from crypto_stat_arb.config import residual_clock_ms
    profile = load_profile(args.profile)
    clock_ms, _ = residual_clock_ms(profile)
    net_s = (profile.get("breaker") or {}).get("net_exposure_s")
    round_trip = args.round_trip_s
    rt_source = "--round-trip-s"
    ci = run_dir / "causal_intervals.json"
    if round_trip is None and ci.exists():
        iv = json.loads(ci.read_text())["intervals"].get("hedge_send_to_hedge_fill") or {}
        if iv.get("p50_ms") is not None:
            round_trip, rt_source = iv["p50_ms"] / 1000.0, "causal_intervals.json hedge_send_to_hedge_fill p50 (MODEL_DERIVED)"
    if round_trip is None:
        raise SystemExit("no round trip: give --round-trip-s (the run has no causal_intervals.json)")
    arms = {"fast": {"mode": "fast"},
            "capped_chunks": {"mode": "capped_chunks", "params": {"chunk_qty": args.chunk_qty, "chunk_interval_s": args.chunk_interval_s}},
            "slices": {"mode": "slices", "params": {"slices": args.slices, "horizon_s": args.horizon_s, "kappa_h": args.kappa_h}}}
    from crypto_stat_arb.ems.venue_selector import hedge_schedule
    times = set()
    for d in decisions:
        t0 = int(round(d["ts"] * 1e9))
        for spec in arms.values():
            for off, _ in hedge_schedule(d["qty"], spec["mode"], lot=args.lot, min_qty=args.min_qty, **spec.get("params", {})):
                times.add(t0 + int(round(off * 1e9)))
    venues = sorted({d["venue"] for d in decisions})
    books: dict[int, dict] = {}
    for v in venues:
        vt = [int(round(d["ts"] * 1e9)) for d in decisions if d["venue"] == v]
        lo, hi = (min(vt), max(vt) + int(10e9)) if vt else (0, 0)
        books.update(book_snapshots(Path(args.recording), v, sorted(t for t in times if lo <= t <= hi)))
    result = evaluate(decisions, books, arms, lot=args.lot, min_qty=args.min_qty, round_trip_s=round_trip, residual_clock_s=clock_ms / 1000.0, breaker_net_exposure_s=net_s)
    doc = {"label": LABEL, "assumed": ASSUMED, "profile": args.profile, "reference_run": str(run_dir), "recording": args.recording, "hedge_decisions": len(decisions),
           "limits": {"residual_clock_s": clock_ms / 1000.0, "breaker_net_exposure_s": net_s, "round_trip_s": round_trip, "round_trip_source": rt_source}, "arms": result}
    (out / "hedge_schedule_study.json").write_text(json.dumps(doc, indent=1, default=str))
    print(json.dumps({k: v for k, v in doc.items() if k != "arms"} | {"arms": {k: {x: y for x, y in a.items() if x != "rows"} for k, a in result.items()}}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
