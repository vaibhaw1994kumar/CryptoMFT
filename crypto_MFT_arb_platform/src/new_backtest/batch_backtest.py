"""Batch runner: every pair, two passes, aggregated.

Two-pass structure mirrors altcoin_mm_v1/batch_backtest.py:

    pass 1   EmpiricalFillModel starts cold, learns from the run's own maker
             order outcomes, writes fill_events.jsonl
    pass 2   same replay warm-started from pass 1's log, so the posterior enters
             the run already conditioned on this pair's fill behaviour

Pass 2 is the number to quote. Pass 1 spends its early history quoting off
priors rather than observed behaviour, which biases maker-mode results.

In TAKER_TAKER mode the fill model is not consulted (no passive orders), so the
second pass is redundant and is skipped unless --force-two-pass is given.

Pairs are skipped, loudly, when both venues are not present for the window:
a one-venue "run" silently produces zero signals and would otherwise look like a
strategy result rather than missing data.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import itertools
import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

from .arb_strategy import MAKER_TAKER, TAKER_TAKER, ArbConfig
from .backtester import ArbBacktestConfig, ArbBacktestResult, CrossVenueArbBacktester
from .config import (
    ALL_PAIRS, BINANCE, BYBIT, DEFAULT_END_DATE, DEFAULT_LATENCY_PRESET,
    DEFAULT_START_DATE, LATENCY_PRESETS, max_position_for,
)
from .cross_venue_feed import check_coverage


@dataclass
class PairOutcome:
    pair: str
    status: str                      # ok | skipped_no_data | error
    detail: str = ""
    pass1: dict | None = None
    pass2: dict | None = None

    @property
    def final(self) -> dict | None:
        return self.pass2 or self.pass1


@dataclass
class BatchSummary:
    mode: str
    latency_preset: str
    start_date: str
    end_date: str
    pairs_requested: int
    pairs_run: int
    pairs_skipped: int

    total_realized_pnl: float        # attribution calc (may diverge from ledger; see realized_pnl deprecation)
    total_gross_pnl: float
    total_fees: float
    total_unhedged_loss: float
    total_traded_notional: float
    total_signals: int
    total_orders_sent: int
    total_orders_filled: int
    total_orders_missed: int

    fill_ratio: float
    mean_edge_capture: float
    mean_realized_net_edge_bps: float
    pnl_per_million_notional: float
    profitable_pairs: int

    per_pair: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    total_ending_equity: float = 0.0  # authoritative: sum of (total_cash + open_pos_value) per run
    total_cash_pnl: float = 0.0       # sum of total_cash per run (fees already deducted)
    total_funding_paid: float = 0.0   # sum of funding settlements charged (opt-in, zero when funding_rate_dir unset)


def _run_once(cfg: ArbBacktestConfig) -> ArbBacktestResult:
    return CrossVenueArbBacktester(cfg).run()


def _date_to_epoch(date_str: str) -> float:
    """Return UTC midnight epoch seconds for a YYYY-MM-DD string."""
    return _dt.datetime.strptime(date_str, "%Y-%m-%d").replace(
        tzinfo=_dt.timezone.utc
    ).timestamp()


def _days_in_window(common_days: list[str], start_ts: float, end_ts: float) -> list[str]:
    """Days from common_days whose UTC midnight epoch falls in [start_ts, end_ts)."""
    return [d for d in common_days if start_ts <= _date_to_epoch(d) < end_ts]


def _aggregate_fold_results(fold_dicts: list[dict]) -> dict:
    """Combine per-fold ArbBacktestResult dicts.

    Additive scalars are summed; ratio metrics are weighted by signals_completed.
    """
    if not fold_dicts:
        return {}

    _ADD = (
        "realized_pnl", "gross_pnl", "fees_paid", "unhedged_loss",
        "ending_equity", "cash_pnl", "funding_paid",
        "traded_notional", "signals_generated", "orders_sent",
        "orders_filled", "orders_missed", "orders_cancelled",
        "signals_completed", "signals_unhedged",
    )
    combined: dict = {k: sum(d.get(k, 0) for d in fold_dicts) for k in _ADD}

    tot_sig = combined.get("signals_completed", 0)
    for metric in ("edge_capture_ratio", "mean_realized_net_edge_bps"):
        combined[metric] = (
            sum(d.get(metric, 0.0) * d.get("signals_completed", 0) for d in fold_dicts)
            / tot_sig
        ) if tot_sig > 0 else 0.0

    last = fold_dicts[-1]
    combined["fill_log_path"] = last.get("fill_log_path")
    combined["start_date"] = fold_dicts[0].get("start_date", "")
    combined["end_date"] = last.get("end_date", "")

    merged_report: dict = {}
    for d in fold_dicts:
        for k, v in d.get("strategy_report", {}).items():
            if isinstance(v, (int, float)):
                merged_report[k] = merged_report.get(k, 0) + v
    combined["strategy_report"] = merged_report
    combined["wf_fold_count"] = len(fold_dicts)

    # Aggregate markout_summary: count-weighted across folds so qty_weighted_markout_bps
    # and adverse_rate are correctly averaged (fills are same-clip so count ≈ qty weight).
    all_markouts = [d.get("markout_summary") or {} for d in fold_dicts]
    horizons: set[str] = set()
    for m in all_markouts:
        horizons.update(m.keys())
    if horizons:
        merged_markout: dict = {}
        for h in sorted(horizons):
            counts = [m.get(h, {}).get("count", 0.0) for m in all_markouts]
            total_count = sum(counts)
            merged_markout[h] = {
                "count": total_count,
                "qty_weighted_markout_bps": (
                    sum(m.get(h, {}).get("qty_weighted_markout_bps", 0.0) * c
                        for m, c in zip(all_markouts, counts)) / total_count
                    if total_count > 0 else 0.0
                ),
                "adverse_rate": (
                    sum(m.get(h, {}).get("adverse_rate", 0.0) * c
                        for m, c in zip(all_markouts, counts)) / total_count
                    if total_count > 0 else 0.0
                ),
            }
        combined["markout_summary"] = merged_markout

    return combined


def run_pair(
    pair: str,
    base: ArbBacktestConfig,
    output_root: Path,
    two_pass: bool,
    calibration_days: int = 0,
    wf_window_days: int = 0,
    wf_step_days: int = 7,
) -> PairOutcome:
    coverage = check_coverage(
        base.data_root, pair, base.venues, base.start_date, base.end_date,
    )
    common = coverage.get("_intersection", [])
    if not common:
        have = {v: len(coverage.get(v, [])) for v in base.venues}
        return PairOutcome(
            pair, "skipped_no_data",
            detail=f"no day with both venues present (days per venue: {have})",
        )

    pair_dir = output_root / pair
    try:
        # Walk-forward: rolling day-aligned cal/eval folds.
        # 1. Cold pass (agent disabled) → fill_events.jsonl for all common days.
        # 2. Load all label records once; slice per fold using calendar indices.
        # 3. Per fold: FillModelV2.fit(cal_records) → eval backtester run.
        # 4. Aggregate eval fold metrics.
        # Fold boundaries are calendar-day-aligned (common[i:i+w] / common[i+w:i+w+s])
        # so every eval day is exactly what it says on the tin, regardless of when
        # the first fill event in the cold log happens to fall.
        if wf_window_days > 0 and len(common) > wf_step_days:
            from .background_agent_model import AgentFlowConfig  # noqa: PLC0415
            from .fill_label import extract_labels               # noqa: PLC0415
            from .fill_model_v1 import FillModelV2               # noqa: PLC0415

            cfg_cold = _clone(base, pair=pair, start=common[0], end=common[-1],
                              output_dir=str(pair_dir / "wf_cold"),
                              warm_start=None,
                              agent_flow_override=AgentFlowConfig(enabled=False))
            r_cold = _run_once(cfg_cold)

            if not r_cold.fill_log_path:
                return PairOutcome(pair, "error",
                                   detail="wf cold pass produced no fill_log_path")

            # Load all records once; filter per fold in memory
            all_records = extract_labels(r_cold.fill_log_path)
            horizon_s = base.arb.fill_gate_horizon_s
            fold_results: list[dict] = []
            fold_idx = 0
            for i in range(0, len(common) - wf_window_days, wf_step_days):
                cal_days = common[i:i + wf_window_days]
                eval_days = common[i + wf_window_days:i + wf_window_days + wf_step_days]
                if not cal_days or not eval_days:
                    break

                cal_start_ts = _date_to_epoch(cal_days[0])
                until_ts = _date_to_epoch(eval_days[0])

                cal_records = [r for r in all_records
                               if cal_start_ts <= r.timestamp < until_ts
                               and r.timestamp + r.horizon_s <= until_ts]
                if len(cal_records) < 50:
                    fold_idx += 1
                    continue

                model = FillModelV2.fit(
                    cal_records, gate_horizon_s=horizon_s,
                    trained_until_ts=until_ts,
                )
                if model is None:
                    fold_idx += 1
                    continue

                fold_dir = pair_dir / f"wf_fold_{fold_idx:03d}"
                model_path = str(fold_dir / "fill_model_v1.json")
                model.save_json(model_path)

                cfg_eval = _clone(
                    base, pair=pair, start=eval_days[0], end=eval_days[-1],
                    output_dir=str(fold_dir),
                    warm_start=r_cold.fill_log_path,
                    warm_start_until_ts=until_ts,
                    fill_model_v1_path=model_path,
                )
                fold_results.append(asdict(_run_once(cfg_eval)))
                fold_idx += 1

            if not fold_results:
                return PairOutcome(
                    pair, "error",
                    detail=(f"wf: no folds fitted "
                            f"(window={wf_window_days}d step={wf_step_days}d "
                            f"days={len(common)})"),
                )
            combined = _aggregate_fold_results(fold_results)
            n = combined["wf_fold_count"]
            return PairOutcome(
                pair, "ok",
                detail=(f"wf {n} folds window={wf_window_days}d "
                        f"step={wf_step_days}d {common[0]}..{common[-1]}"),
                pass1=asdict(r_cold), pass2=combined,
            )

        # Static single cal/eval split: run a cold calibration pass on the first
        # calibration_days, then evaluate on the remaining days warm-started
        # from those labels.  until_ts prevents label leakage: events whose
        # horizon crosses into the eval window are dropped from the warm-start.
        if calibration_days > 0 and len(common) > calibration_days:
            cal_days = common[:calibration_days]
            eval_days = common[calibration_days:]
            until_ts = _date_to_epoch(eval_days[0])

            cfg_cal = _clone(base, pair=pair, start=cal_days[0], end=cal_days[-1],
                             output_dir=str(pair_dir / "calibration"),
                             warm_start=None, warm_start_until_ts=None)
            r_cal = _run_once(cfg_cal)

            # Fit Phase-1 FillModelV1 from the calibration log, leakage-guarded
            # by until_ts.  One model per decision horizon; the eval run uses
            # whichever horizon matches ArbConfig.fill_gate_horizon_s.
            fill_model_v1_path: str | None = None
            if (base.arb.mode == "maker_taker"
                    and base.arb.min_fill_prob > 0.0
                    and r_cal.fill_log_path):
                from .fill_label import extract_labels   # noqa: PLC0415
                from .fill_model_v1 import FillModelV2   # noqa: PLC0415
                records = extract_labels(r_cal.fill_log_path, until_ts=until_ts)
                if records:
                    horizon_s = base.arb.fill_gate_horizon_s
                    model = FillModelV2.fit(records, gate_horizon_s=horizon_s,
                                           trained_until_ts=until_ts)
                    if model is not None:
                        model_path = str(pair_dir / "calibration" / "fill_model_v1.json")
                        model.save_json(model_path)
                        fill_model_v1_path = model_path

            cfg_eval = _clone(base, pair=pair, start=eval_days[0], end=eval_days[-1],
                              output_dir=str(pair_dir / "eval"),
                              warm_start=r_cal.fill_log_path,
                              warm_start_until_ts=until_ts,
                              fill_model_v1_path=fill_model_v1_path)
            r_eval = _run_once(cfg_eval)
            return PairOutcome(
                pair, "ok",
                detail=(f"cal={cal_days[0]}..{cal_days[-1]} "
                        f"eval={eval_days[0]}..{eval_days[-1]}"),
                pass1=asdict(r_cal), pass2=asdict(r_eval),
            )

        # Clamp to the days both venues actually cover, so the window reported
        # is the window tested.
        cfg1 = _clone(base, pair=pair, start=common[0], end=common[-1],
                      output_dir=str(pair_dir / "pass1"), warm_start=None)
        r1 = _run_once(cfg1)

        if not two_pass:
            return PairOutcome(pair, "ok", detail=f"{common[0]}..{common[-1]}",
                               pass1=asdict(r1))

        # Two-pass fallback: insufficient data for a held-out calibration window.
        # The fill-probability gate is explicitly disabled (min_fill_prob=0.0) because
        # no temporally-guarded model exists — any model fitted here would train and
        # evaluate on the same dates.  Results are in-sample / exploratory only.
        cfg2 = _clone(base, pair=pair, start=common[0], end=common[-1],
                      output_dir=str(pair_dir / "pass2"),
                      warm_start=r1.fill_log_path,
                      arb_overrides={"min_fill_prob": 0.0})
        r2 = _run_once(cfg2)
        return PairOutcome(
            pair, "ok",
            detail=(
                f"{common[0]}..{common[-1]} "
                "[exploratory: two-pass fallback, fill gate disabled — "
                f"need ≥{wf_window_days + 1} days for a valid walk-forward run]"
            ),
            pass1=asdict(r1), pass2=asdict(r2),
        )
    except Exception as exc:  # one bad pair must not abort a 30-pair batch
        return PairOutcome(pair, "error", detail=f"{type(exc).__name__}: {exc}")


def _clone(
    base: ArbBacktestConfig, pair: str, start: str, end: str,
    output_dir: str, warm_start: str | None,
    warm_start_until_ts: float | None = None,
    fill_model_v1_path: str | None = None,
    agent_flow_override=None,
    arb_overrides: dict | None = None,
) -> ArbBacktestConfig:
    arb_fields = {**vars(base.arb), "max_position_base": max_position_for(pair)}
    if arb_overrides:
        arb_fields.update(arb_overrides)
    arb = ArbConfig(**arb_fields)
    return ArbBacktestConfig(
        pair=pair, data_root=base.data_root, venues=base.venues,
        start_date=start, end_date=end, max_events=base.max_events,
        latency_preset=base.latency_preset,
        bybit_fee_preset=base.bybit_fee_preset,
        binance_fee_preset=base.binance_fee_preset,
        arb=arb, maker=base.maker, venue_state=base.venue_state,
        consume_liquidity=base.consume_liquidity,
        include_deltas=base.include_deltas, seed=base.seed,
        allow_rejected_data=base.allow_rejected_data,
        allow_manifest_gap=base.allow_manifest_gap,
        trust_local_ts=base.trust_local_ts,
        output_dir=output_dir, warm_start_fill_events=warm_start,
        warm_start_until_ts=warm_start_until_ts,
        fill_model_v1_path=fill_model_v1_path,
        markout_horizons_s=base.markout_horizons_s,
        progress_every=base.progress_every,
        agent_flow=agent_flow_override if agent_flow_override is not None else base.agent_flow,
        funding_rate_dir=base.funding_rate_dir,
    )


def run_batch(
    pairs: Iterable[str],
    base: ArbBacktestConfig,
    output_dir: str,
    two_pass: bool = True,
    verbose: bool = True,
    calibration_days: int = 0,
    wf_window_days: int = 0,
    wf_step_days: int = 7,
) -> BatchSummary:
    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    pairs = list(pairs)

    outcomes: list[PairOutcome] = []
    for i, pair in enumerate(pairs, 1):
        if verbose:
            print(f"\n[{i}/{len(pairs)}] {pair}", flush=True)
        outcome = run_pair(pair, base, out_root, two_pass,
                           calibration_days=calibration_days,
                           wf_window_days=wf_window_days,
                           wf_step_days=wf_step_days)
        outcomes.append(outcome)
        if verbose:
            if outcome.status != "ok":
                print(f"  {outcome.status}: {outcome.detail}", flush=True)
            else:
                r = outcome.final or {}
                print(
                    f"  {outcome.detail}  pnl={r.get('realized_pnl', 0.0):,.2f}  "
                    f"signals={r.get('signals_generated', 0):,}  "
                    f"filled={r.get('orders_filled', 0):,}/"
                    f"{r.get('orders_sent', 0):,}  "
                    f"capture={r.get('edge_capture_ratio', 0.0):.2f}",
                    flush=True,
                )

    summary = _aggregate(outcomes, base)
    (out_root / "batch_summary.json").write_text(
        json.dumps(asdict(summary), indent=2, sort_keys=True, default=str), encoding="utf-8",
    )
    if verbose:
        _print_summary(summary)
    return summary


def _aggregate(outcomes: list[PairOutcome], base: ArbBacktestConfig) -> BatchSummary:
    ok = [o for o in outcomes if o.status == "ok" and o.final]
    skipped = [o for o in outcomes if o.status != "ok"]

    tot_pnl = tot_gross = tot_fees = tot_unhedged = tot_notional = 0.0
    tot_ending_equity = tot_cash_pnl = tot_funding = 0.0
    tot_signals = tot_sent = tot_filled = tot_missed = 0
    captures: list[float] = []
    edges: list[float] = []
    per_pair: list[dict] = []

    for o in ok:
        r = o.final or {}
        tot_pnl += r.get("realized_pnl", 0.0)
        tot_ending_equity += r.get("ending_equity", 0.0)
        tot_cash_pnl += r.get("cash_pnl", 0.0)
        tot_gross += r.get("gross_pnl", 0.0)
        tot_fees += r.get("fees_paid", 0.0)
        tot_unhedged += r.get("unhedged_loss", 0.0)
        tot_funding += r.get("funding_paid", 0.0)
        tot_notional += r.get("traded_notional", 0.0)
        tot_signals += int(r.get("signals_generated", 0))
        tot_sent += int(r.get("orders_sent", 0))
        tot_filled += int(r.get("orders_filled", 0))
        tot_missed += int(r.get("orders_missed", 0))
        if r.get("signals_completed", 0):
            captures.append(r.get("edge_capture_ratio", 0.0))
            edges.append(r.get("mean_realized_net_edge_bps", 0.0))
        per_pair.append({
            "pair": o.pair,
            "window": o.detail,
            "ending_equity": r.get("ending_equity", 0.0),   # authoritative
            "cash_pnl": r.get("cash_pnl", 0.0),
            "realized_pnl": r.get("realized_pnl", 0.0),     # kept for back-compat
            "gross_pnl": r.get("gross_pnl", 0.0),
            "fees": r.get("fees_paid", 0.0),
            "funding_paid": r.get("funding_paid", 0.0),
            "unhedged_loss": r.get("unhedged_loss", 0.0),
            "traded_notional": r.get("traded_notional", 0.0),
            "signals": r.get("signals_generated", 0),
            "orders_sent": r.get("orders_sent", 0),
            "orders_filled": r.get("orders_filled", 0),
            "orders_missed": r.get("orders_missed", 0),
            "edge_capture_ratio": r.get("edge_capture_ratio", 0.0),
            "mean_realized_net_edge_bps": r.get("mean_realized_net_edge_bps", 0.0),
            "signals_unhedged": r.get("signals_unhedged", 0),
            "top_reject": _top_reject(r.get("strategy_report", {})),
        })

    per_pair.sort(key=lambda d: d["ending_equity"], reverse=True)

    return BatchSummary(
        mode=base.arb.mode, latency_preset=base.latency_preset,
        start_date=base.start_date, end_date=base.end_date,
        pairs_requested=len(outcomes), pairs_run=len(ok), pairs_skipped=len(skipped),
        total_realized_pnl=tot_pnl, total_ending_equity=tot_ending_equity,
        total_cash_pnl=tot_cash_pnl, total_gross_pnl=tot_gross,
        total_fees=tot_fees, total_unhedged_loss=tot_unhedged,
        total_funding_paid=tot_funding,
        total_traded_notional=tot_notional,
        total_signals=tot_signals, total_orders_sent=tot_sent,
        total_orders_filled=tot_filled, total_orders_missed=tot_missed,
        fill_ratio=tot_filled / max(1, tot_sent),
        mean_edge_capture=sum(captures) / len(captures) if captures else 0.0,
        mean_realized_net_edge_bps=sum(edges) / len(edges) if edges else 0.0,
        pnl_per_million_notional=tot_ending_equity / (tot_notional / 1e6) if tot_notional > 0 else 0.0,
        profitable_pairs=sum(1 for d in per_pair if d["ending_equity"] > 0),
        per_pair=per_pair,
        skipped=[{"pair": o.pair, "status": o.status, "detail": o.detail} for o in skipped],
    )


def _top_reject(report: dict) -> str:
    rejects = {k[7:]: v for k, v in report.items() if k.startswith("reject_")}
    if not rejects:
        return ""
    name, count = max(rejects.items(), key=lambda kv: kv[1])
    return f"{name}={int(count):,}"


def _print_summary(s: BatchSummary) -> None:
    print("\n" + "=" * 78)
    print(f"BATCH SUMMARY  mode={s.mode}  latency={s.latency_preset}  "
          f"{s.start_date}..{s.end_date}")
    print("=" * 78)
    print(f"  pairs run {s.pairs_run}/{s.pairs_requested}   skipped {s.pairs_skipped}")
    print(f"  ending equity (auth) {s.total_ending_equity:>17,.2f}")
    print(f"  cash PnL (ledger)    {s.total_cash_pnl:>17,.2f}")
    print(f"  realized PnL (attr)  {s.total_realized_pnl:>17,.2f}  [attribution; may diverge from ledger]")
    print(f"    gross edge         {s.total_gross_pnl:>17,.2f}")
    print(f"    fees               {-s.total_fees:>17,.2f}")
    print(f"    leg risk           {-s.total_unhedged_loss:>17,.2f}")
    if s.total_funding_paid != 0.0:
        print(f"    funding cost       {-s.total_funding_paid:>17,.2f}")
    print(f"  traded notional     {s.total_traded_notional:>18,.2f}")
    print(f"  PnL per $1M traded  {s.pnl_per_million_notional:>18,.2f}")
    print(f"  signals {s.total_signals:,}   orders {s.total_orders_filled:,}"
          f"/{s.total_orders_sent:,} filled ({s.fill_ratio:.1%})")
    print(f"  mean edge capture   {s.mean_edge_capture:>18.2f}")
    print(f"  profitable pairs    {s.profitable_pairs}/{s.pairs_run}")
    if s.per_pair:
        print("\n  top pairs by ending equity:")
        for d in s.per_pair[:10]:
            print(f"    {d['pair']:<10} eq={d['ending_equity']:>12,.2f}  "
                  f"cash={d['cash_pnl']:>10,.2f}  "
                  f"sig={d['signals']:<8,} cap={d['edge_capture_ratio']:>5.2f}  "
                  f"{d['top_reject']}")
    if s.skipped:
        print(f"\n  skipped ({len(s.skipped)}):")
        for d in s.skipped[:12]:
            print(f"    {d['pair']:<10} {d['status']}: {d['detail']}")
    print()


# ── CLI ───────────────────────────────────────────────────────────────────────

def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Batch cross-venue arb backtest over many pairs")
    p.add_argument("--pairs", nargs="+", default=list(ALL_PAIRS))
    p.add_argument("--data-root", default="data")
    p.add_argument("--venues", nargs="+", default=[BYBIT, BINANCE])
    p.add_argument("--start", dest="start_date", default=DEFAULT_START_DATE)
    p.add_argument("--end", dest="end_date", default=DEFAULT_END_DATE)
    p.add_argument("--output-dir", default="out/arb_batch")
    p.add_argument("--mode", choices=[TAKER_TAKER, MAKER_TAKER], default=TAKER_TAKER)
    p.add_argument("--latency-preset", choices=sorted(LATENCY_PRESETS),
                   default=DEFAULT_LATENCY_PRESET)
    p.add_argument("--bybit-fees", default="bybit_perp_mm")
    p.add_argument("--binance-fees", default="binance_perp_vip0")
    p.add_argument("--min-edge-bps", type=float, default=1.0)
    p.add_argument("--max-book-age-ms", type=float, default=500.0)
    p.add_argument("--max-touch-age-ms", type=float, default=300.0)
    p.add_argument("--max-clip-notional", type=float, default=25_000.0)
    p.add_argument("--max-events", type=int)
    p.add_argument("--no-deltas", action="store_true")
    p.add_argument("--no-toxic-gate", action="store_true")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--progress-every", type=int, default=0)
    p.add_argument("--allow-rejected-data", metavar="JUSTIFICATION",
                   help="run pairs whose data the quality preflight rejects; recorded per result")
    p.add_argument("--allow-manifest-gap", metavar="JUSTIFICATION",
                   help="run past a data-manifest block with this written reason; the preflight still blocks")
    p.add_argument(
        "--funding-rate-dir", default=None,
        help=(
            "directory of *.jsonl funding-rate files (FundingSettler). "
            "Each file must contain one record per line with fields: "
            "venue, funding_ts_ms or funding_ts_ns, rate, mark_price (optional). "
            "Use a pair-specific subdirectory to avoid cross-pair contamination."
        ),
    )
    g = p.add_mutually_exclusive_group()
    g.add_argument("--two-pass", dest="two_pass", action="store_true", default=None)
    g.add_argument("--single-pass", dest="two_pass", action="store_false")
    p.add_argument("--force-two-pass", action="store_true",
                   help="run pass 2 even in taker_taker mode, where it is a no-op")
    p.add_argument(
        "--calibration-days", type=int, default=0, metavar="N",
        help=(
            "static cal/eval split: run a cold N-day calibration pass first, then "
            "evaluate on the remaining days warm-started from those labels. "
            "Superseded by --wf-window-days when both are set."
        ),
    )
    p.add_argument(
        "--wf-window-days", type=int, default=0, metavar="N",
        help=(
            "walk-forward window size in days (0 = disabled). When >0, runs a cold "
            "pass over all days then iterates rolling cal/eval folds of this width."
        ),
    )
    p.add_argument(
        "--wf-step-days", type=int, default=7, metavar="N",
        help="eval window size per walk-forward fold (days); also the fold step size",
    )
    p.add_argument(
        "--min-fill-prob", type=float, default=0.0,
        help="minimum P(fill) gate threshold; 0 disables (maker_taker mode only)",
    )
    p.add_argument(
        "--fill-gate-horizon-s", type=int, default=15,
        help="horizon in seconds used by the fill probability gate",
    )
    p.add_argument(
        "--max-adverse-prob", type=float, default=1.0,
        help=(
            "Stage 4 adverse-selection gate: reject maker leg when "
            "P(price_moved_through) exceeds this threshold (1.0 = disabled). "
            "Requires a FillModelV2 model and maker_taker mode."
        ),
    )
    return p


def session_dataset(profile: dict, name: str) -> str | None:
    """W12 item 1: the dataset_settings entry the session command applies. "none" = no entry (the profile's own values); any other name must be an entry of the profile (apply_profile would
    otherwise ignore an unknown name silently)."""
    if name == "none":
        return None
    known = sorted((profile.get("dataset_settings") or {}))
    if name not in known:
        raise ValueError(f"--dataset {name!r} is not an entry of the profile's dataset_settings {known} (or none)")
    return name


def session_fault_options(args) -> dict:
    """W12 item 4 (owner 2 Dec): the replay's fault options from the command, opt-in and only with a --case label (a fault run is a labelled case, never the base result). None asked: {} (the
    replay is called exactly as before). --hedge-thin-book "LEVELS:QTY,..." = attempt i of each hedge plan sees the hedge book thinned to that (levels, quantity per level); 0:0 = no fill."""
    out: dict = {}
    hf = getattr(args, "hedge_faults", False)
    if hf:
        out["hedge_fault_injection"] = True
        if hf in ("realistic", "clean"):                                     # coordinator 4 Dec: the perp preset injects nothing for these (reject 0, no disconnects: MEASURED_TESTNET_MAC)
            raise ValueError(f"--hedge-faults {hf}: the perp preset injects no fault for {hf} (reject_prob 0, no disconnects, both MEASURED_TESTNET_MAC), so on the session path it is the base run: "
                             "run the fold without --hedge-faults and label it")
        if hf == "stressed":
            out["fault_preset"] = "stressed"
    spec = getattr(args, "hedge_thin_book", None)
    if spec:
        try:
            out["hedge_thin_book"] = tuple((int(n), float(q)) for n, q in (part.split(":") for part in spec.split(",")))
        except ValueError as exc:
            raise ValueError(f"--hedge-thin-book must be levels:quantity pairs separated by commas (e.g. 1:0.5,0:0), got {spec!r}") from exc
    if out and not getattr(args, "case_label", None):
        raise ValueError("--hedge-faults and --hedge-thin-book make a fault case: they need --case (the label recorded in release_identity and the run record)")
    return out


def build_session_arg_parser() -> argparse.ArgumentParser:
    """`batch_backtest session`: the session-runtime replay of one recorded live session (owner 21 Nov, single-candidate PART 2 item 4). The options are run_day.py's, moved here as they were."""
    p = argparse.ArgumentParser(prog="batch_backtest session", description="Session-runtime replay of a recorded live session with one profile (runtime: session)")
    p.add_argument("profile", help="profile name under profiles/ or a path")
    p.add_argument("output_dir")
    p.add_argument("minutes", nargs="?", type=float, default=None, help="limit the run to the first MINUTES of the recording (a trial)")
    p.add_argument("--recording", required=True, help="the recorder's session directory (read only)")
    p.add_argument("--date", required=True, help="the recording's UTC date (YYYY-MM-DD): the dated tick grid and the run dates")
    p.add_argument("--dataset", required=True, help="the profile's dataset_settings entry to apply (run_day: mar2024), or none for the profile's own values. W12 item 1 (owner 2 Dec): required; "
                                                 "it defaulted to mar2024, which put March-2024 matching windows on 2026 recordings unasked")
    p.add_argument("--set", dest="overrides", action="append", default=[], metavar="A.B=VALUE", help="a profile override for this run (repeatable); needs --case")
    p.add_argument("--case", dest="case_label", default=None, help="the case label of a run with overrides (recorded in release_identity and the run record)")
    p.add_argument("--label", dest="labels", action="append", default=[], help="a result label of the data (repeatable), written into the manifest's run section")
    p.add_argument("--size", type=float, default=1.0)
    p.add_argument("--gross", type=float, default=None)
    p.add_argument("--cap", action="store_true")
    p.add_argument("--processing-strategy-ms", type=float, default=0.0)
    p.add_argument("--processing-risk-ms", type=float, default=0.0)
    p.add_argument("--processing-ioc-ms", type=float, default=0.0)        # owner 9 Dec: the taker-order (IOC) processing time; any of the three flags REPLACES the profile's timing.processing_ms
    p.add_argument("--regime-boundaries", default=None)
    p.add_argument("--maker-venue", default=None)
    p.add_argument("--split", default=None)
    p.add_argument("--impact", default=None)
    p.add_argument("--participation-max", type=float, default=None)
    p.add_argument("--depth-quality", action="store_true")
    p.add_argument("--samples", action="store_true")
    p.add_argument("--hedge-min-notional", type=float, default=None)
    p.add_argument("--keepalive-notes", action="store_true", help="W12 item 7: feed the book connections' control frames (pongs, acks) to the session as the live service does (load_keepalive_notes); can change book-age blocks")
    p.add_argument("--recording-quality", action="store_true", help="W12 item 6: write session_recording_quality.json (the recording's real sequence gaps and the preflight book checks; report only)")
    p.add_argument("--hedge-faults", nargs="?", const=True, default=False, choices=(True, "stressed", "realistic", "clean"), metavar="PRESET",
                   help="W12 item 4: inject the profile's hedge_faults block (outages, reject_prob, the ghost policy); needs --case; unsupported fault kinds are refused. "
                        "Coordinator 4 Dec: --hedge-faults stressed merges the perp stressed preset's faults over the profile's block (realistic and clean inject nothing: the base run)")
    p.add_argument("--hedge-thin-book", default=None, metavar="LEVELS:QTY,...", help="W12 item 4: attempt i of each hedge plan sees the hedge book thinned to (levels, quantity per level); needs --case")
    p.add_argument("--recording-instrument", default=None, metavar="FROM:TO",
                   help="close-out stage C (owner 3 Dec): rename the recorded instrument id (the VM recordings since 2 Dec carry SOL-USDT-SWAP on every venue); absent = as recorded")
    p.add_argument("--recording-venues", default=None, metavar="A,B", help="close-out stage C: keep only these venues' recorded events (e.g. BINANCE,BYBIT); absent = every venue")
    p.add_argument("--funding-rates", dest="funding_rates", action="append", default=[], metavar="JSONL",
                   help="a settled funding-rate file (funding-history JSONL) for the session's funding engine (repeatable, e.g. one per venue); none = no rates, as before")
    p.add_argument("--restart-at", default=None, metavar="POINT:N",
                   help="Step 2.4 (owner 10 Dec): kill the session at the N-th maker order reaching POINT (before_send, after_send, fill_before_hedge) and restart it from the plan store "
                        "(<out>/restart_plans.sqlite); never = the plan store and no kill (the uninterrupted arm). Absent = no plan store, as before")
    p.add_argument("--s0-audit", action="store_true")
    p.add_argument("--profile-safety", choices=("default", "on", "off"), default="default",
                   help="run with the profile's own safety values: default = session_replay.profile_safety_default (v1_9 and later)")
    return p


def recorded_event_filter(events, *, rename: tuple[str, str] | None = None, venues: tuple[str, ...] | None = None):
    """Close-out stage C (owner 3 Dec): a recorded event stream with the instrument id renamed (FROM, TO) and only the named venues kept. Both None: the stream unchanged."""
    import dataclasses
    for e in events:
        if venues is not None and getattr(e, "venue", None) not in venues:
            continue
        if rename is not None and getattr(e, "instrument_id", None) == rename[0]:
            e = dataclasses.replace(e, instrument_id=rename[1])
        yield e


def session_main(argv: Iterable[str]) -> int:
    """The session replay command (owner 21 Nov, single-candidate PART 2 item 4: the replay command under src/, as CLAUDE.md plans the runner merge). What run_day.py did, moved as it was, plus:
    the profile overrides go through profiles.apply_overrides (a case label is required with any --set; the overrides, the label and the effective-settings hash land in release_identity and
    the run record), and the profile must select the engine this command runs (profiles.require_runtime(engine="session")). EXPLORATORY like every replay."""
    import collections
    import dataclasses
    import itertools
    import sys
    import time
    from .profiles import apply_overrides, load_profile, require_runtime
    from .profiles import apply_profile as _apply_profile
    from .session_replay import SessionReplay, dated_ticks, iter_recorded_events, profile_safety_default, s0_audit, write_evidence, write_result, write_run_record

    args = build_session_arg_parser().parse_args(list(argv))
    out = Path(args.output_dir)
    fault_opts = session_fault_options(args)
    fault_preset = fault_opts.pop("fault_preset", None)
    base_profile = load_profile(args.profile)
    if fault_preset:                                                           # coordinator 4 Dec (STRESSED): before --set, so a --set hedge_faults.X still wins
        from .profiles import apply_session_fault_preset
        base_profile, preset_sources = apply_session_fault_preset(base_profile, fault_preset, day=args.date)
    profile = apply_overrides(base_profile, args.overrides, args.case_label)
    name = profile["name"]
    cfg = _apply_profile(profile, dataset=session_dataset(profile, args.dataset), data_root="", pair="SOLUSDT", start_date=args.date, end_date=args.date, output_dir=str(out))
    require_runtime(cfg, name, engine="session")
    if args.participation_max is not None:
        cfg.arb.participation_max = args.participation_max
    if args.maker_venue:
        cfg.arb.maker_venues = (args.maker_venue,)
    if args.split:
        from crypto_stat_arb.ems.venue_selector import SplitConfig
        cfg.split = SplitConfig(**json.loads(Path(args.split).read_text()))
    if args.impact:
        import hashlib
        from crypto_stat_arb.simulation.impact import ImpactConfig
        if not (isinstance(args.case_label, str) and args.case_label.strip()):                  # owner 2 Dec, step 1a: an --impact run is always a labelled case
            raise ValueError(f"an --impact run needs a case label (--case LABEL); settings {args.impact}")
        impact_path = Path(args.impact).resolve()
        impact_bytes = impact_path.read_bytes()
        cfg.impact = ImpactConfig(**json.loads(impact_bytes))
        cfg.release_identity["impact_settings"] = {"path": str(impact_path), "sha256": hashlib.sha256(impact_bytes).hexdigest(), "case_label": args.case_label.strip()}
        from crypto_stat_arb.simulation.impact import refuse_unsafe_impact
        refuse_unsafe_impact(cfg.impact, runtime="session")         # Part D (owner 1 Dec): an explicit --impact level 3 runs (output labelled EXPLORATORY); the check keeps only the rules that still apply
    if args.depth_quality:
        cfg.venue_state.depth_quality = True
    cfg.arb.max_position_base = args.size
    gross = args.gross if args.gross is not None else (cfg.arb.max_venue_imbalance_base or 5.0)
    cfg.arb.max_venue_imbalance_base = gross
    cfg.maker.participation_cap = args.cap or bool(cfg.maker.participation_cap)
    if args.processing_strategy_ms or args.processing_risk_ms or args.processing_ioc_ms:     # a labelled sensitivity: the flags REPLACE the whole setting (owner 9 Dec: a profile may set it, v1_20 does)
        cfg.timing = dataclasses.replace(cfg.timing, processing_ms={k: v for k, v in (("strategy", args.processing_strategy_ms), ("risk", args.processing_risk_ms), ("ioc", args.processing_ioc_ms)) if v},
                                         processing_source="ASSUMED sensitivity value (--processing-*-ms flags)")
    safety = profile_safety_default(profile) if args.profile_safety == "default" else args.profile_safety == "on"
    replay = SessionReplay(cfg, profile, ticks=dated_ticks(args.date), recorded=True, decompose_markouts=True, mark_from_mid=True, lifecycle_report=args.regime_boundaries is not None,
                           regime_boundaries=args.regime_boundaries, profile_safety=safety, hedge_min_notional=args.hedge_min_notional,
                           funding_rate_files=tuple(args.funding_rates), **fault_opts,
                           **({"restart_at": args.restart_at, "restart_store": out / "restart_plans.sqlite"} if args.restart_at else {}))
    if fault_preset:
        replay.fault_preset = {"name": fault_preset, "sources": preset_sources, "applied": "before --set; the profile's response policy kept"}
    if args.samples:
        replay.strategy.participation_sample_cap = 400_000
    if args.keepalive_notes:                                                   # W12 item 7 (OFF)
        from .session_replay import load_keepalive_notes
        replay.keepalive_notes = load_keepalive_notes(args.recording)
        replay.config_notes["keepalive_notes"] = f"ON: {len(replay.keepalive_notes)} control frames of the book connections fed as feed-alive messages"
    if getattr(cfg, "session_paper_processing_clock", False):                 # parity close-out option (b) (OFF): the paper's own processed times
        from .session_replay import load_paper_processing_times, load_paper_tick_times
        replay.attach_paper_processing_times(load_paper_processing_times(args.recording), source=str(Path(args.recording) / "paper" / "paper_timestamps.jsonl"),
                                             ticks=load_paper_tick_times(args.recording))
    if args.recording_quality:                                                 # W12 item 6: report only
        from .session_replay import RecordingQuality
        replay.recording_quality = RecordingQuality()
    recording = Path(args.recording)
    events = iter_recorded_events(recording)
    rename = tuple(args.recording_instrument.split(":", 1)) if getattr(args, "recording_instrument", None) else None
    keep = tuple(v.strip().upper() for v in args.recording_venues.split(",")) if getattr(args, "recording_venues", None) else None
    if rename is not None or keep is not None:                                 # close-out stage C (owner 3 Dec): absent = the events as recorded
        events = recorded_event_filter(events, rename=rename, venues=keep)
        replay.config_notes["recording_filter"] = f"instrument renamed {rename} ; venues kept {keep} (the recording as written has more)"
    if args.minutes is not None:
        first = next(events)
        t0 = first.receive_ts_ns
        events = itertools.chain([first], itertools.takewhile(lambda e: e.receive_ts_ns - t0 <= args.minutes * 60e9, events))
    started = time.time()
    traded = collections.defaultdict(float)          # E3: the public volume printed at each (venue, price), summed from the recording itself (read only)

    def _tally(it):
        for e in it:
            if hasattr(e, "trade_id") and hasattr(e, "aggressor_side"):
                traded[(e.venue, str(e.price))] += float(e.quantity)
            yield e
    result = replay.run_recorded(_tally(events))
    ps, pr = args.processing_strategy_ms, args.processing_risk_ms
    result["run"] = {**({"recording_filter": {"instrument": args.recording_instrument, "venues": args.recording_venues}} if (args.recording_instrument or args.recording_venues) else {}),
                     "profile_overrides": list(args.overrides), "case_label": profile.get("_case_label"), "hedge_min_notional": args.hedge_min_notional, "profile": name, "minutes_limit": args.minutes,
                     "wall_s": round(time.time() - started, 1), "session": recording.name, "profile_safety": safety,
                     "labels": [*args.labels, f"size {args.size} SOL clip, net ceiling {args.size} SOL + headroom, {gross} SOL gross per venue (owner 11 Nov; sweep settings), participation cap {'ON' if args.cap else 'off'}",
                                f"processing time strategy {ps} ms + risk {pr} ms" + (" (ASSUMED sensitivity)" if ps or pr else " (ASSUMED_ZERO)"),
                                "marks: the recorded derivatives stream when present, else MARK_FROM_MID (replay only)"]}
    if args.funding_rates:                       # owner 29 Nov: only when given, so a run without the option writes the same run record
        result["run"]["funding_rate_files"] = [str(Path(f).resolve()) for f in args.funding_rates]
    write_result(result, out)
    if replay.equity_curve is not None:                                          # owner 3 Dec (OFF): the equity curve and its risk summary
        rows, report = replay.equity_outputs()
        with (out / "session_equity_curve.jsonl").open("w") as fh:
            for r in rows:
                fh.write(json.dumps(r, default=str) + "\n")
        (out / "session_equity_risk.json").write_text(json.dumps(report, indent=1, default=str))
    if replay.recording_quality is not None:
        (out / "session_recording_quality.json").write_text(json.dumps(replay.recording_quality.report(), indent=1, default=str))
    write_evidence(replay, result, out, traded)
    if replay.dead_sessions:                                                    # Step 2.4: each killed process's own ledger and economics
        from .session_replay import write_restart_processes
        write_restart_processes(replay, out)
    if args.s0_audit:
        (out / "session_s0_audit.json").write_text(json.dumps(s0_audit(replay.session.ledger.events, replay.session.oms.plans, replay.session.reprice_counters), indent=1, default=str))
    write_run_record(out, replay)
    print(json.dumps({"profile": name, "wall_s": result["run"]["wall_s"], "events": result["events"], "signals": len(result["signals"]), "orders": len(result["orders"]), "fills": len(result["fills"]),
                      "positions": result["positions"], "ledger_events": sum(result["ledger_event_counts"].values())}, indent=1))
    return 0


PARITY_FILES = ("session_orders.jsonl", "session_fills.jsonl", "session_signals.jsonl", "session_decision_events.jsonl")
PARITY_KEYS = {"session_orders.jsonl": ("venue", "side", "quantity", "limit_price", "post_only", "state", "filled_quantity"),
               "session_fills.jsonl": ("venue", "side", "fill_quantity", "fill_price"),
               "session_signals.jsonl": ("buy_venue", "sell_venue", "qty", "buy_price", "sell_price"),
               "session_decision_events.jsonl": ("event_type", "reason")}


PARITY_TS = {"session_orders.jsonl": lambda r: (r.get("terminal_ts_ns") or 0) / 1e9, "session_fills.jsonl": lambda r: (r.get("ts_ns") or 0) / 1e9,
             "session_signals.jsonl": lambda r: float(r.get("ts") or 0.0), "session_decision_events.jsonl": lambda r: (r.get("ts_ns") or 0) / 1e9}


def parity_align(paper: list[dict], replay: list[dict], keys: tuple, ts_of, *, window_s: float = 1.0, max_rows: int = 50) -> dict:
    """W12 batch 2 item E (owner 2 Dec): pair paper and replay rows by their decision content (`keys`) within `window_s` of each other (greedy, in time order, each row used once), instead of by
    position. Returns the matched count, the paper-only and replay-only rows (time ordered, at most `max_rows` each) and the first real difference: the earliest unpaired row on either side."""
    used = [False] * len(replay)
    by_key: dict = {}
    for j, r in enumerate(replay):
        by_key.setdefault(tuple(str(r.get(k)) for k in keys), []).append(j)
    paper_only, matched = [], 0
    for row in sorted(paper, key=ts_of):
        t = ts_of(row)
        cand = [j for j in by_key.get(tuple(str(row.get(k)) for k in keys), ()) if not used[j] and abs(ts_of(replay[j]) - t) <= window_s]
        if cand:
            j = min(cand, key=lambda j: abs(ts_of(replay[j]) - t))
            used[j] = True
            matched += 1
        else:
            paper_only.append(row)
    replay_only = sorted((replay[j] for j in range(len(replay)) if not used[j]), key=ts_of)
    firsts = [("paper_only", paper_only[0]) if paper_only else None, ("replay_only", replay_only[0]) if replay_only else None]
    first = min((f for f in firsts if f is not None), key=lambda f: ts_of(f[1]), default=None)
    return {"matched": matched, "window_s": window_s, "paper_only_count": len(paper_only), "replay_only_count": len(replay_only),
            "paper_only": paper_only[:max_rows], "replay_only": replay_only[:max_rows],
            "first_real_difference": None if first is None else {"side": first[0], "ts": ts_of(first[1]), "row": first[1]}}


def parity_report(paper_dir: Path, replay_dir: Path, *, max_rows: int = 50) -> dict:
    """A2 (owner 21 Nov): paper against replay of the SAME recording, file by file over the common rows (orders, fills, signals, decision events): the row counts, the first rows that differ on
    the compared fields (ids and times are not compared: they are minted at run time), and the paper session's and the replay's manifest counters side by side. Every difference is listed; the
    explanation is written in the results file after reading them (none is assumed here)."""
    def rows(d: Path, name: str) -> list[dict]:
        f = d / name
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []         # session_decision_events.jsonl: absent means none
    out = {"label": "A2 PARITY: paper session (live public books, queue simulator) against the session replay of its own recording; EXPLORATORY", "files": {}}
    for name in PARITY_FILES:
        a, b = rows(paper_dir, name), rows(replay_dir, name)
        keys = PARITY_KEYS[name]
        ka, kb = [tuple(str(r.get(k)) for k in keys) for r in a], [tuple(str(r.get(k)) for k in keys) for r in b]
        diffs = [{"row": i, "paper": dict(zip(keys, x)) if x else None, "replay": dict(zip(keys, y)) if y else None}
                 for i, (x, y) in enumerate(itertools.zip_longest(ka, kb)) if x != y][:max_rows]
        out["files"][name] = {"paper_rows": len(a), "replay_rows": len(b), "equal_on_compared_fields": ka == kb, "compared_fields": list(keys), "first_differences": diffs,
                              "aligned": parity_align(a, b, keys, PARITY_TS[name], max_rows=max_rows)}       # W12 item E: keyed pairs; the positional list above is kept as before
    pm = json.loads((paper_dir / "session_manifest.json").read_text()) if (paper_dir / "session_manifest.json").exists() else {}
    rm = json.loads((replay_dir / "session_manifest.json").read_text()) if (replay_dir / "session_manifest.json").exists() else {}
    out["counters"] = {"ledger_event_counts": {"paper": pm.get("ledger_event_counts"), "replay": rm.get("ledger_event_counts")},
                       "strategy_counters": {"paper": pm.get("strategy_counters"), "replay": rm.get("strategy_counters")},
                       "positions": {"paper": pm.get("positions"), "replay": rm.get("positions")}}
    # Owner 23 Nov batch (VM_RESULTS_22NOV: four EMPTY row files were reported "equal"): the strategy counters and the closed-gate windows are compared too, and a run where neither side had a
    # signal, an order or a fill is NOT_EVALUABLE (never "equal": empty files prove nothing).
    out["strategy_counters"] = parity_strategy_counters(pm.get("strategy_counters") or {}, rm.get("strategy_counters") or {})
    out["gate_windows"] = parity_gate_windows(_parity_gate_events(paper_dir, paper=True), _parity_gate_events(replay_dir, paper=False), max_rows=max_rows)
    rows_equal = all(f["equal_on_compared_fields"] for f in out["files"].values())
    activity = {side: sum(out["files"][n][f"{side}_rows"] for n in ("session_signals.jsonl", "session_orders.jsonl", "session_fills.jsonl")) for side in ("paper", "replay")}
    if not any(activity.values()):
        out["verdict"], out["equal"] = "NOT_EVALUABLE", None
        out["not_evaluable_reason"] = "neither side had a signal, an order or a fill: equal row files are empty files and prove nothing"
    else:
        same = rows_equal and out["strategy_counters"]["equal"] and out["gate_windows"]["equal"]
        out["verdict"], out["equal"] = ("EQUAL" if same else "DIFFERENT"), same
    out["equal_by_part"] = {"row_files": rows_equal, "strategy_counters": out["strategy_counters"]["equal"], "gate_windows": out["gate_windows"]["equal"]}
    return out


def parity_strategy_counters(paper: dict, replay: dict) -> dict:
    """A2 parity: the strategy counters side by side (evaluations, signals, every reject reason), with the difference replay minus paper. Equal only if every counter is."""
    def flat(c: dict) -> dict:
        out = {k: v for k, v in c.items() if k != "rejects" and isinstance(v, (int, float)) and not isinstance(v, bool)}
        out.update({f"rejects.{k}": v for k, v in (c.get("rejects") or {}).items()})
        return out
    a, b = flat(paper), flat(replay)
    rows = {k: {"paper": a.get(k), "replay": b.get(k), "replay_minus_paper": (b.get(k) or 0) - (a.get(k) or 0)} for k in sorted(set(a) | set(b))}
    return {"equal": all(r["paper"] == r["replay"] for r in rows.values()), "counters": rows,
            "differing": sorted(k for k, r in rows.items() if r["paper"] != r["replay"])}


# A2 parity: what closes a gate on new risk, per ledger event type: (key fields, closed?). A window opens when the key goes closed and ends when it opens again (None = still closed at the end).
PARITY_GATE_RULES = {
    "FEED_HEALTH_STATE": (("venue", "instrument_id", "stream"), lambda e: e.get("state") != "HEALTHY"),
    "BREAKER_STATE_TRANSITION": ((), lambda e: e.get("state") != "OK"),
    "LIMIT_STATE": (("limit",), lambda e: e.get("state") == "ACTIVE"),
    "FEED_CONTROL_STATE_TRANSITION": (("venue",), lambda e: e.get("new_risk_allowed") is False),
}
PARITY_GATE_LIVE_ONLY = ("FEED_CONTROL_STATE_TRANSITION",)        # the live book-integrity gate: a replay has none, so it is listed and never counted against equality
PARITY_POINT_EVENTS = ("TIME_INTEGRITY_BLOCK",)


def _parity_gate_events(d: Path, *, paper: bool) -> list[dict]:
    """The gate events of one side, in ledger order: the paper session's full ledger (ledger.jsonl, else ledger_stream.jsonl), the replay's session_safety_events.jsonl."""
    names = ("ledger.jsonl", "ledger_stream.jsonl", "session_safety_events.jsonl") if paper else ("session_safety_events.jsonl",)
    f = next((d / n for n in names if (d / n).exists()), None)
    if f is None:
        return []
    wanted = (*PARITY_GATE_RULES, *PARITY_POINT_EVENTS)
    out = []
    with f.open() as fh:
        for line in fh:
            if not line.strip() or not any(w in line for w in wanted):
                continue
            e = json.loads(line)
            if e.get("event_type") in wanted:
                out.append(e)
    return out


def parity_gate_windows(paper_events: list[dict], replay_events: list[dict], *, max_rows: int = 50) -> dict:
    """A2 parity: the closed-gate windows of each side per gate (event type and key), and the point blocks counted. Equal when every gate that both sides can have shows the same windows (start and
    end ts_ns) and the point counts match. Live-only gates (the book-integrity gate) are listed with the paper's windows and left out of the verdict."""
    def windows(events: list[dict]) -> dict:
        open_at: dict = {}
        out: dict = {}
        for e in events:
            rule = PARITY_GATE_RULES.get(e.get("event_type"))
            if rule is None:
                continue
            fields, closed = rule
            key = "|".join([e["event_type"], *(str(e.get(k)) for k in fields)])
            if closed(e):
                open_at.setdefault(key, int(e["ts_ns"]))
            elif key in open_at:
                out.setdefault(key, []).append([open_at.pop(key), int(e["ts_ns"])])
        for key, start in open_at.items():
            out.setdefault(key, []).append([start, None])
        return out
    pw, rw = windows(paper_events), windows(replay_events)
    gates = {}
    for key in sorted(set(pw) | set(rw)):
        a, b = pw.get(key, []), rw.get(key, [])
        closed_s = lambda ws: round(sum((e - s) for s, e in ws if e is not None) / 1e9, 3)
        live_only = key.split("|")[0] in PARITY_GATE_LIVE_ONLY
        gates[key] = {"paper_windows": len(a), "replay_windows": len(b), "paper_closed_s": closed_s(a), "replay_closed_s": closed_s(b), "equal": a == b,
                      "live_only": live_only, "first_paper": a[:max_rows], "first_replay": b[:max_rows]}
        if a and len(a) == len(b):
            # batch 4: the same number of windows: each pair's start and end offset, paper minus replay (ms), so a clock skew (wall-clock against recorded event time) can be told apart from a
            # structural difference. Equality stays strict; the offsets only describe it.
            off = lambda x, y: None if x is None or y is None else round((x - y) / 1e6, 6)
            pairs = [[off(pa[0], ra[0]), off(pa[1], ra[1])] for pa, ra in zip(a, b)]
            gates[key]["offsets_ms_paper_minus_replay"] = pairs[:max_rows]
            gates[key]["max_abs_offset_ms"] = max((abs(v) for pr in pairs for v in pr if v is not None), default=None)
    points = {k: {"paper": sum(1 for e in paper_events if e.get("event_type") == k), "replay": sum(1 for e in replay_events if e.get("event_type") == k)} for k in PARITY_POINT_EVENTS}
    for v in points.values():
        v["equal"] = v["paper"] == v["replay"]
    equal = all(g["equal"] for g in gates.values() if not g["live_only"]) and all(v["equal"] for v in points.values())
    return {"equal": equal, "gates": gates, "point_blocks": points,
            "rule": "a window opens when the gate's key goes closed and ends when it opens again (end null = still closed at the end); live-only gates are listed and left out of the verdict"}


def build_parity_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="batch_backtest parity", description="A2: one paper session on the live public feeds (queue simulator, no venue contacted for trading), then the session replay of "
                                                                          "its own recording with the same profile and overrides, then the parity report")
    p.add_argument("profile")
    p.add_argument("output_dir")
    p.add_argument("--minutes", type=float, required=True, help="the paper session's length")
    p.add_argument("--set", dest="overrides", action="append", default=[], metavar="A.B=VALUE", help="a profile override for BOTH runs (repeatable); needs --case")
    p.add_argument("--case", dest="case_label", default=None)
    p.add_argument("--date", default=None, help="the UTC date of the run (the dated tick grid); default: today")
    p.add_argument("--from-recording", default=None, help="skip the paper run: compare an existing paper session directory (OUTPUT_DIR/live/SESSION) with its replay")
    return p


# Owner 3 Dec ("go ahead with your recommendations"): the dataset the parity command builds its paper config with, and therefore the --dataset of its replay of that paper session
# (W12 item 1 made the session command's --dataset required; the replay call lacked it, so every parity run stopped after its paper hour).
# Parity diagnosis (4 Dec, step 1): "none", not "mar2024". Paper's live_paper_setup applies no dataset entry (it runs on the profile's own maker windows), so a replay with the March entry
# (evidence_window_ms 50, dedupe_window_s 0.15) did not run paper's settings. A March entry describes March's recorded feeds, not a live recording.
PARITY_DATASET = "none"


def parity_main(argv: Iterable[str]) -> int:
    """A2 (owner 21 Nov): the one command. (1) The core config of the profile (with the overrides) as the paper command reads it; (2) `crypto-stat-arb live-paper --queue-sim` for --minutes on the
    live PUBLIC feeds (no key, no order to any venue); (3) `batch_backtest session` on the recording that run wrote, with the same profile and overrides; (4) parity_report.json."""
    import datetime as _dt
    import subprocess
    import sys
    from .profiles import apply_overrides, apply_profile as _apply_profile, load_profile
    from .session_replay import SessionReplay, dated_ticks
    args = build_parity_arg_parser().parse_args(list(argv))
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    date = args.date or _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d")
    profile = apply_overrides(load_profile(args.profile), args.overrides, args.case_label)
    name = profile["name"]
    if args.from_recording:
        session_dir = Path(args.from_recording)
    else:
        cfg = _apply_profile(profile, dataset=session_dataset(profile, PARITY_DATASET), data_root="", pair="SOLUSDT", start_date=date, end_date=date, output_dir=str(out))
        cfg.arb.max_position_base = 1.0
        (out / "config.json").write_text(json.dumps(SessionReplay(cfg, profile, ticks=dated_ticks(date), recorded=True).raw_config, indent=1))
        src = str(Path(__file__).resolve().parents[1])
        cmd = ["live-paper", "--config", str(out / "config.json"), "--output-dir", str(out / "live"), "--session-id", "a2", "--binance-market", "linear", "--bybit-market", "linear",
               "--queue-sim", "--strategy-setup", "new_backtest.session_replay:live_paper_setup", "--strategy-profile", name, "--max-runtime-seconds", str(int(args.minutes * 60)), "--no-udp",
               *[x for o in args.overrides for x in ("--strategy-set", o)], *(["--strategy-case", args.case_label] if args.case_label else [])]
        (out / "paper_command.json").write_text(json.dumps(cmd, indent=1))
        with (out / "paper.log").open("w") as log:
            code = subprocess.call([sys.executable, "-c", f"import sys; sys.path.insert(0, {src!r}); sys.argv = ['crypto-stat-arb', *{cmd!r}]; from crypto_stat_arb.cli import main; main()"],
                                   stdout=log, stderr=subprocess.STDOUT)
        if code:
            raise SystemExit(f"the paper session failed ({code}); see {out / 'paper.log'}")
        session_dir = out / "live" / "a2"
    replay_args = [name, str(out / "replay"), "--recording", str(session_dir), "--date", date, "--dataset", PARITY_DATASET, *[x for o in args.overrides for x in ("--set", o)],
                   *(["--case", args.case_label] if args.case_label else []), "--label", "A2 parity: the replay of the paper session's own recording"]
    session_main(replay_args)
    report = parity_report(session_dir / "paper", out / "replay")
    report.update({"profile": name, "overrides": list(args.overrides), "case_label": args.case_label, "date": date, "paper_session": str(session_dir)})
    (out / "parity_report.json").write_text(json.dumps(report, indent=1, default=str))
    print(json.dumps({"verdict": report["verdict"], "equal": report["equal"], "equal_by_part": report["equal_by_part"], "files": {k: {x: v[x] for x in ("paper_rows", "replay_rows", "equal_on_compared_fields")} for k, v in report["files"].items()}}, indent=1))
    return 0


# ---- walk-forward on the session path (owner 3 Dec, item 4; plan out/integration/w12_batch2/D_WALK_FORWARD_PLAN.md) ------------------------------------------------------------------------
# `batch_backtest session-wf`: chronological folds of recorded sessions; per fold ONLY the S1 adverse table is refitted, from the TRAIN recordings' MARKET-DATA labels
# (market_hedge_move.day_labels(recording=...)), in the pinned table's own scheme; each fold's TEST recording runs through `session_main` with that table (--set adverse_table.*, --case
# wf_fold<k>), so the profile's own loader checks the sha256 pin and the fitted-before-start rule. Nothing is fitted on a simulated (or real) fill. EXPLORATORY.
WF_WINDOWS = ("expanding", "rolling")          # ASSUMED default expanding (plan open decision 1: the owner picks the window and N)
WF_FILL_KEYS = ("fill_id", "order_id", "client_order_id", "parent_id", "fill_price", "fill_quantity")
WF_NOT_FITTED = {"unknown_queue": "ASSUMED out of scope in this first version (plan open decision 4): the profile's own maker queue settings are used unchanged",
                 "everything else": "the profile's pinned values"}
WF_REPLAY_OUTPUT_FILES = ("session_fills.jsonl", "session_orders.jsonl", "session_manifest.json")


def wf_folds(recordings, *, train: int, window: str = "expanding", allow_rejected: str | None = None) -> list[dict]:
    """Chronological folds. `recordings`: dicts with path, date (UTC, YYYY-MM-DD), span_ns (first, last) and quality (the recorder catalog's decision or None). Sorted by span; refused: two
    recordings that overlap, a TEST recording on or before a TRAIN recording's date (the profile's adverse_table rule is by date: fitted days strictly before the run start), fewer than
    train + 1 recordings, and a REJECTED recording unless `allow_rejected` gives the reason (it is recorded in every fold)."""
    if window not in WF_WINDOWS:
        raise ValueError(f"--window must be one of {WF_WINDOWS}, got {window!r}")
    if train < 1:
        raise ValueError("--train must be at least 1 recording")
    recs = sorted(recordings, key=lambda r: (int(r["span_ns"][0]), int(r["span_ns"][1])))
    if len(recs) < train + 1:
        raise ValueError(f"{len(recs)} recordings leave no TEST recording after {train} TRAIN recordings")
    for a, b in zip(recs, recs[1:]):
        if int(b["span_ns"][0]) <= int(a["span_ns"][1]):
            raise ValueError(f"recordings overlap: {b['path']} starts at {b['span_ns'][0]} before {a['path']} ends at {a['span_ns'][1]} (ns)")
    rejected = [r["path"] for r in recs if str(r.get("quality") or "").upper() == "REJECTED"]
    reason = allow_rejected.strip() if isinstance(allow_rejected, str) and allow_rejected.strip() else None
    if rejected and reason is None:
        raise ValueError(f"recording quality REJECTED: {rejected}; refused unless --allow-rejected-recording REASON is given")
    folds = []
    for i in range(train, len(recs)):
        tr, test = (recs[i - train:i] if window == "rolling" else recs[:i]), recs[i]
        late = [t["path"] for t in tr if str(t["date"]) >= str(test["date"])]
        if late:
            raise ValueError(f"TEST recording {test['path']} ({test['date']}) is on or before the date of TRAIN recordings {late}: the adverse table's fitted days must all be before the run date")
        used = {r["path"] for r in (*tr, test)}
        folds.append({"fold": i - train + 1, "window": window, "train": tr, "test": test, "rejected_allowed": reason if rejected else None,
                      "rejected_recordings": [p for p in rejected if p in used]})
    return folds


def _wf_quantiles(values, qs) -> tuple:
    v = sorted(x for x in values if x is not None)
    return tuple(round(v[min(len(v) - 1, int(len(v) * q))], 6) for q in qs) if v else ()


def wf_fit_table(label_sets, *, pinned, train_dates, out_path) -> dict:
    """The fold's S1 table: `crypto_stat_arb.strategies.edge.fit_adverse_table` on the TRAIN recordings' label rows, with the PINNED table's dims, depth edges, shrinkage and horizons (no
    model choice per fold: a fold has no SELECT split) and the flow / vol / spread edges from TRAIN terciles (as the S1 selection made them). Refused: labels not read from a recording and any
    row carrying an order or fill field. Writes the table to `out_path`; returns its path, sha256 and fitted_on."""
    import hashlib
    from crypto_stat_arb.strategies.edge import fit_adverse_table
    rows, ticks, sources = [], set(), []
    for ls in label_sets:
        src = ls.get("source") or {}
        if src.get("kind") != "recording":
            raise ValueError(f"walk-forward labels must be read from a recording (market data), got source {src}")
        for r in ls["rows"]:
            bad = [k for k in WF_FILL_KEYS if k in r]
            if bad:
                raise ValueError(f"a label row carries order/fill fields {bad}: the S1 table is never fitted on a fill")
        rows += ls["rows"]
        ticks.add(ls.get("tick"))
        sources.append({"path": src.get("path"), "exchange_span_ns": src.get("exchange_span_ns"), "rows": len(ls["rows"])})
    if not rows:
        raise ValueError("no label rows in the TRAIN recordings")
    terciles = (1 / 3, 2 / 3)
    fitted_on = {"days": sorted(str(d) for d in train_dates), "source": "MARKET_DATA_LABELS", "events": len(rows), "scheme": list(pinned.dims), "depth_edges": list(pinned.edges["depth"]),
                 "label_tick": next(iter(ticks)) if len(ticks) == 1 else sorted(ticks, key=str), "recordings": sources,
                 "label": "EXPLORATORY: walk-forward fold, fitted on the TRAIN recordings' market-data labels only; the pinned table's scheme, depth edges and k; flow/vol/spread edges from TRAIN "
                          "terciles; no strategy fill used"}
    table = fit_adverse_table(rows, dims=tuple(pinned.dims), depth_edges=tuple(pinned.edges["depth"]), vol_edges=_wf_quantiles([r.get("vol_bps") for r in rows], terciles),
                              flow_edges=_wf_quantiles([r.get("flow") for r in rows], terciles), spread_edges=_wf_quantiles([r.get("spread_bps") for r in rows], terciles),
                              shrink_k=pinned.shrink_k, horizons_s=tuple(pinned.horizons_s), fitted_on=fitted_on)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    table.save(out_path)
    return {"path": str(out_path), "sha256": hashlib.sha256(out_path.read_bytes()).hexdigest(), "fitted_on": fitted_on}


def wf_refuse_replay_output(path) -> None:
    """A replay's output folder (its fills, orders, manifest) is never read as a TRAIN recording."""
    found = [n for n in WF_REPLAY_OUTPUT_FILES if (Path(path) / n).exists()]
    if found:
        raise ValueError(f"{path} is a replay output ({found}), not a recording: the walk-forward fits on recorded market data only")


def wf_recording_info(path, date: str) -> dict:
    """A recording's span and quality for the fold rule: RECEIVE time of its first and last part (raw_manifest first/last_receive_ts_ns of the part manifests; the TRAIN labels' exchange
    span is checked against the TEST start again after labelling) and the recorder catalog's quality decision (catalog.json next to the parts, or one level up; None when absent)."""
    p = Path(path)
    parts = sorted(p.glob("part-*"))
    if not parts:
        raise ValueError(f"{p} has no part-* folders: not a recorded session")
    wf_refuse_replay_output(p)

    def raw(part, key):
        m = json.loads((part / "live_part_manifest.json").read_text())
        return int((m.get("raw_manifest") or {}).get(key) or m.get("started_ts_ns" if key.startswith("first") else "closed_ts_ns"))
    quality = None
    for cat in (p / "catalog.json", p.parent / "catalog.json"):
        if cat.exists():
            quality = (json.loads(cat.read_text()).get("quality") or {}).get("decision")
            break
    return {"path": str(p), "date": date, "span_ns": (raw(parts[0], "first_receive_ts_ns"), raw(parts[-1], "last_receive_ts_ns")), "span_basis": "receive time (part manifests)",
            "quality": quality}


def wf_day_result(out_dir, date: str) -> dict:
    """One TEST day's figures from its session outputs: fills, the pair economics USDT totals and the markouts (quantity-weighted by horizon; decomposed net by venue and role)."""
    d = Path(out_dir)
    fills = sum(1 for line in (d / "session_fills.jsonl").read_text().splitlines() if line.strip()) if (d / "session_fills.jsonl").exists() else 0
    pe = json.loads((d / "session_pair_economics.json").read_text()) if (d / "session_pair_economics.json").exists() else {}
    usdt = (pe.get("summary") or {}).get("pair_usdt") or {}
    man = json.loads((d / "session_manifest.json").read_text()) if (d / "session_manifest.json").exists() else {}
    m = man.get("manifest", man)
    marks = {h: v.get("qty_weighted_markout_bps") for h, v in (m.get("markout_summary") or {}).items() if isinstance(v, dict)}
    for vr, hs in ((m.get("markout_decomposed") or {}).get("by_venue_role") or {}).items():
        for h, v in (hs or {}).items():
            if isinstance(v, dict) and "net_bps" in v:
                marks[f"net_{vr.replace('|', '_')}_{h}"] = v["net_bps"]
    return {"date": date, "fills": fills, "gross_usdt": usdt.get("gross_usdt_total"), "net_usdt": usdt.get("net_usdt_total"), "markout_bps": marks}


def wf_pool(day_results) -> dict:
    """Pooled over TEST days: per metric the number of days with a value, the sum, the mean per day and the standard error OVER DAYS (sample standard deviation / sqrt(days)), so one busy day
    cannot dominate; none, with the reason, below 2 days. A day without the value is left out, not counted as zero."""
    series: dict[str, list] = {"fills": [], "gross_usdt": [], "net_usdt": []}
    for r in day_results:
        for k in ("fills", "gross_usdt", "net_usdt"):
            series[k].append(r.get(k))
        for h, v in (r.get("markout_bps") or {}).items():
            series.setdefault(f"markout_bps_{h}", [])
    for r in day_results:
        for k in [k for k in series if k.startswith("markout_bps_")]:
            series[k].append((r.get("markout_bps") or {}).get(k[len("markout_bps_"):]))
    pooled = {}
    for k, vals in series.items():
        v = [float(x) for x in vals if x is not None]
        n = len(v)
        out = {"days": n, "sum": sum(v) if n else None, "mean_per_day": sum(v) / n if n else None, "se_over_days": None, "se_reason": None}
        if n >= 2:
            mean = sum(v) / n
            out["se_over_days"] = math.sqrt(sum((x - mean) ** 2 for x in v) / (n - 1)) / math.sqrt(n)
        else:
            out["se_reason"] = "fewer than 2 TEST days with this value"
        pooled[k] = out
    return {"label": "EXPLORATORY: walk-forward pooled over TEST days (standard error over days, not over fills)", "per_day": list(day_results), "pooled": pooled}


def build_session_wf_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="batch_backtest session-wf", description="Walk-forward of recorded sessions on the session path: S1 table refitted per fold from TRAIN market-data labels. "
                                                                          "Any other option is passed to each fold's `batch_backtest session` (e.g. --dataset, --size, --hedge-min-notional).")
    p.add_argument("profile")
    p.add_argument("output_dir")
    p.add_argument("--recording", dest="recordings", action="append", required=True, metavar="DIR:DATE", help="a recorded session and its UTC date (repeatable; any order)")
    p.add_argument("--train", type=int, required=True, help="TRAIN recordings per fold (rolling) or the first fold's (expanding)")
    p.add_argument("--window", choices=WF_WINDOWS, default="expanding", help="ASSUMED default expanding (owner decision open)")
    p.add_argument("--allow-rejected-recording", dest="allow_rejected", default=None, metavar="REASON", help="run REJECTED recordings, labelled with this reason")
    return p


def session_wf_main(argv: Iterable[str], *, recordings_info=None, label_fn=None, run_fold=None) -> int:
    """`batch_backtest session-wf` (owner 3 Dec, item 4). `recordings_info(path, date)`, `label_fn(recording, tick)` and `run_fold(argv)` are injectable for tests; by default the part manifests,
    `market_hedge_move.day_labels(recording=...)` at the dated maker-venue tick, and `session_main`."""
    from crypto_stat_arb.strategies.edge import AdverseTable
    from .profiles import PLATFORM_DIR, load_profile
    from .session_replay import dated_ticks
    args, passthrough = build_session_wf_arg_parser().parse_known_args(list(argv))
    for flag in ("--recording", "--date", "--case"):
        if flag in passthrough:
            raise ValueError(f"{flag} is set per fold by session-wf; do not pass it")
    if any(str(x).startswith("adverse_table.") for x in passthrough):
        raise ValueError("adverse_table.* is the fold's own fit; do not override it")
    out = Path(args.output_dir)
    doc = load_profile(args.profile)
    at = doc.get("adverse_table")
    if not at:
        raise ValueError(f"profile {doc.get('name')} has no adverse_table block: nothing to refit per fold")
    pinned_path = Path(at["file"]) if Path(at["file"]).is_absolute() else PLATFORM_DIR / at["file"]
    pinned = AdverseTable.load(pinned_path)
    info = recordings_info or wf_recording_info
    recs = []
    for spec in args.recordings:
        path, sep, date = str(spec).rpartition(":")
        if not sep or len(date) != 10:
            raise ValueError(f"--recording is DIR:YYYY-MM-DD, got {spec!r}")
        recs.append(info(path, date))
    folds = wf_folds(recs, train=args.train, window=args.window, allow_rejected=args.allow_rejected)
    if label_fn is None:
        from .market_hedge_move import day_labels

        def label_fn(rec, tick):
            wf_refuse_replay_output(rec["path"])
            return day_labels(None, "SOLUSDT", rec["date"], horizons=tuple(pinned.horizons_s), tick=tick, recording=rec["path"])
    labels: dict[str, dict] = {}
    run_fold = run_fold or session_main
    summaries, days = [], []
    for f in folds:
        k, test = f["fold"], f["test"]
        for r in f["train"]:
            if r["path"] not in labels:
                labels[r["path"]] = label_fn(r, float(dated_ticks(r["date"])["bybit"]))
        late = [r["path"] for r in f["train"] if ((labels[r["path"]].get("source") or {}).get("exchange_span_ns") or [None, None])[1] is not None
                and int(labels[r["path"]]["source"]["exchange_span_ns"][1]) >= int(test["span_ns"][0])]
        if late:
            raise ValueError(f"fold {k}: TRAIN labels of {late} end (exchange time) after the TEST recording starts")
        fit = wf_fit_table([labels[r["path"]] for r in f["train"]], pinned=pinned, train_dates=[r["date"] for r in f["train"]], out_path=out / "tables" / f"adverse_table_fold{k}.json")
        fold_out = out / f"fold{k}"
        fold_argv = [args.profile, str(fold_out), "--recording", str(test["path"]), "--date", str(test["date"]), "--set", f"adverse_table.file={fit['path']}",
                     "--set", f"adverse_table.sha256={fit['sha256']}", "--case", f"wf_fold{k}",
                     "--label", f"walk-forward fold {k} ({args.window}; TRAIN {', '.join(r['date'] for r in f['train'])}; S1 table refitted from TRAIN market-data labels); EXPLORATORY"]
        if f["rejected_recordings"]:
            fold_argv += ["--label", f"recording quality REJECTED used ({', '.join(f['rejected_recordings'])}): {f['rejected_allowed']}"]
        rc = run_fold(fold_argv + list(passthrough))
        day = wf_day_result(fold_out, test["date"]) if rc == 0 else None
        record = {"fold": k, "window": args.window, "profile": args.profile, "train": f["train"], "test": test, "rejected_allowed": f["rejected_allowed"],
                  "rejected_recordings": f["rejected_recordings"],
                  "fit": {"path": fit["path"], "sha256": fit["sha256"], "source": fit["fitted_on"]["source"], "days": fit["fitted_on"]["days"], "events": fit["fitted_on"]["events"],
                          "label_tick": fit["fitted_on"]["label_tick"], "scheme": fit["fitted_on"]["scheme"], "depth_edges": fit["fitted_on"]["depth_edges"], "shrink_k": pinned.shrink_k,
                          "pinned_table": {"file": str(pinned_path), "sha256": at.get("sha256")}},
                  "not_fitted": WF_NOT_FITTED, "session_argv": fold_argv + list(passthrough), "rc": rc, "day_result": day}
        fold_out.mkdir(parents=True, exist_ok=True)
        (fold_out / "fold.json").write_text(json.dumps(record, indent=1, default=str))
        summaries.append({"fold": k, "test": test["date"], "train": [r["date"] for r in f["train"]], "rc": rc, "table_sha256": fit["sha256"]})
        if day is not None:
            days.append(day)
    result = {"profile": args.profile, "window": args.window, "train": args.train, "folds": summaries, "not_fitted": WF_NOT_FITTED, **wf_pool(days)}
    out.mkdir(parents=True, exist_ok=True)
    (out / "walk_forward.json").write_text(json.dumps(result, indent=1, default=str))
    print(json.dumps({"folds": summaries, "pooled_net_usdt": result["pooled"]["net_usdt"]}, indent=1, default=str))
    return 0 if all(s["rc"] == 0 for s in summaries) else 1


def main(argv: Iterable[str] | None = None) -> int:
    import sys
    argv = list(argv) if argv is not None else sys.argv[1:]
    if argv[:1] == ["parity"]:           # A2 (owner 21 Nov): paper on the live public feeds, the replay of its recording, the parity report
        return parity_main(argv[1:])
    if argv[:1] == ["session"]:          # owner 21 Nov (single-candidate item 4): the session replay command; every other invocation is the two-pass batch runner, unchanged
        return session_main(argv[1:])
    if argv[:1] == ["session-wf"]:       # owner 3 Dec (item 4): the walk-forward on the session path
        return session_wf_main(argv[1:])
    args = build_arg_parser().parse_args(argv)

    # The fill model only matters when there are passive orders to learn from.
    if args.two_pass is None:
        two_pass = args.mode == MAKER_TAKER or args.force_two_pass
    else:
        two_pass = args.two_pass or args.force_two_pass

    base = ArbBacktestConfig(
        data_root=args.data_root, venues=tuple(args.venues),
        start_date=args.start_date, end_date=args.end_date,
        max_events=args.max_events, latency_preset=args.latency_preset,
        bybit_fee_preset=args.bybit_fees, binance_fee_preset=args.binance_fees,
        funding_rate_dir=args.funding_rate_dir,
        arb=ArbConfig(
            mode=args.mode,
            min_net_edge_bps=args.min_edge_bps,
            max_book_age_s=args.max_book_age_ms / 1000.0,
            max_touch_age_s=args.max_touch_age_ms / 1000.0,
            max_clip_notional=args.max_clip_notional,
            block_on_toxic=not args.no_toxic_gate,
            min_fill_prob=args.min_fill_prob,
            fill_gate_horizon_s=args.fill_gate_horizon_s,
            max_adverse_prob=args.max_adverse_prob,
        ),
        include_deltas=not args.no_deltas, seed=args.seed,
        progress_every=args.progress_every,
        allow_rejected_data=args.allow_rejected_data,
        allow_manifest_gap=args.allow_manifest_gap,
    )
    run_batch(args.pairs, base, args.output_dir, two_pass=two_pass,
              calibration_days=args.calibration_days,
              wf_window_days=args.wf_window_days,
              wf_step_days=args.wf_step_days)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
