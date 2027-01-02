from __future__ import annotations

from dataclasses import asdict
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import time
from typing import Callable

from .funding import is_perpetual
from .config import load_config
from .economics import Valuation, reconcile
from .canonical import CallbackEventSink, CanonicalEventDispatcher, CanonicalEventRecorder
from .metrics import metrics_report, plan_total
from .models import MarketEvent, canonical_json, utc_now_iso
from .replay import RECORDED_ORDER, replay_order
from .quality import QualityGate, QualitySnapshot
from .session import ExecutionMode, TradingSession
from .monitoring import PipelineMonitor
from .tca import BasicTCA
from .structured_logging import BacktestLogBuilder, StructuredLogStore


def file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_events(path: Path) -> list[MarketEvent]:
    return load_events_with_order(path)[0]


def load_events_with_order(path: Path) -> tuple[list[MarketEvent], list[int | None]]:
    """Events plus each row's recorded ``processing_ordinal`` (None where absent)."""
    events, ordinals = [], []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                row = json.loads(line)
                events.append(MarketEvent.from_dict(row))
                ordinal = row.get("processing_ordinal")
                ordinals.append(int(ordinal) if ordinal is not None else None)
    return events, ordinals


def enforce_data_quality(summary: dict, run_dir: Path, justification: str | None) -> str:
    """The data-quality decision for a finished replay; "" when its results may be used.

    A REJECTED dataset still writes every artifact (evidence for the defects), but
    its results are not usable unless someone records a written justification,
    which is written to ``data_quality_override.json`` and added to ``summary``.
    """
    approval = summary.get("data_quality_approval", {})
    if approval.get("decision") != "REJECTED":
        return ""
    flags = approval.get("active_flag_codes", [])
    if justification is None or not justification.strip():
        return (f"data-quality gate REJECTED the dataset ({', '.join(flags) or 'see report'}); "
                f"results in {run_dir} are evidence only. Re-run with "
                f"--allow-rejected-data JUSTIFICATION to use them anyway.")
    override = {"decision": "REJECTED", "active_flag_codes": flags,
                "justification": justification.strip(), "recorded_at": utc_now_iso()}
    (Path(run_dir) / "data_quality_override.json").write_text(
        json.dumps(override, indent=2, sort_keys=True), encoding="utf-8")
    summary["data_quality_override"] = override
    from .dataset_manifest import record_override

    record_override(Path(run_dir), override)
    return ""


def load_derivatives(path: Path) -> list:
    """A recorded ``derivatives.jsonl`` (or several, concatenated), in receive/arrival order."""
    from .derivatives import DerivativeTicker

    with path.open(encoding="utf-8") as handle:
        rows = [DerivativeTicker.from_dict(json.loads(line)) for line in handle if line.strip()]
    return sorted(rows, key=lambda t: (t.receive_ts_ns, t.arrival_ordinal))


def _valuation(session: TradingSession, marks: dict, reporting: str) -> Valuation:
    valuation = Valuation(reporting_currency=reporting)
    for (venue, instrument_id), mark in marks.items():
        spec = session.cfg.instruments.get(venue, instrument_id)
        if spec.quote == reporting and is_perpetual(spec.product_type):
            # A linear contract is worth mark x multiplier of the quote.
            valuation.prices[(venue, spec.instrument_id)] = mark * spec.contract_multiplier
            valuation.sources[(venue, spec.instrument_id)] = (
                f"mid {instrument_id} x multiplier (approximation of the mark price)"
            )
        elif spec.quote == reporting:
            valuation.prices[(venue, spec.base)] = mark
            valuation.sources[(venue, spec.base)] = f"mid {instrument_id}"
    for (venue, asset), price in session.oms.asset_prices.items():
        for target in (session.cfg.venues if venue == "*" else (venue,)):
            valuation.prices.setdefault((target, asset), price)
            valuation.sources.setdefault((target, asset), "configured asset price")
    return valuation


def _fee_profile(session: TradingSession) -> dict:
    """The fee rule in force at the end of the run, per venue (tier, source, rates)."""
    schedule = session.cfg.instruments.fee_schedule
    out = {}
    for venue in session.cfg.venues:
        rule = session.cfg.instruments.fee_rule(venue, session.cfg.instrument_id)
        out[venue] = {
            "tier": rule.tier or "(none)", "source": rule.source.value,
            "maker_bps": str(rule.maker_bps), "taker_bps": str(rule.taker_bps),
            "fee_asset": rule.fee_asset, "conservative_unverified": rule.conservative_unverified,
            "from_schedule": schedule.rule(venue, session.cfg.instrument_id) is not None,
        }
    return out


def _economic_warnings(report: dict, funding: dict, borrow: dict) -> list[str]:
    """Plain-language warnings: what the numbers rest on that is assumed or missing."""
    warnings = []
    for venue, profile in sorted(report.get("fee_profile", {}).items()):
        if profile["source"] != "VERIFIED":
            booked = sum(report["venues"].get(venue, {}).get("fee_sources", {}).values())
            warnings.append(
                f"{venue}: fees use an ASSUMED tier ({profile['tier']}, maker {profile['maker_bps']} / "
                f"taker {profile['taker_bps']} bps) for {booked} fee event(s); verify the account tier"
            )
        if not profile["from_schedule"]:
            warnings.append(f"{venue}: no dated fee schedule rule; fees come from the instrument default")
    for venue, row in sorted(report.get("venues", {}).items()):
        if row.get("fee_fallbacks"):
            warnings.append(f"{venue}: fee fallbacks {row['fee_fallbacks']} (see fee_fallbacks)")
    if funding.get("status") != "NOT_CONFIGURED":
        for item in funding.get("unscheduled_instruments", []):
            warnings.append(f"funding: {item} has no funding schedule; missing settlements cannot be detected")
        if funding.get("data_gaps_while_flat"):
            warnings.append(f"funding: {funding['data_gaps_while_flat']} settlement(s) without rate data "
                            "while flat (missing history; no P&L effect)")
        if funding.get("rejected_records"):
            warnings.append(f"funding: {funding['rejected_records']} rate record(s) rejected "
                            f"{funding.get('rejected_by_reason', {})}")
        if funding.get("records_off_schedule"):
            warnings.append(f"funding: {len(funding['records_off_schedule'])} rate record(s) off the "
                            "configured schedule; check the funding interval")
        if funding.get("mark_basis") == "ESTIMATED":
            warnings.append(f"funding: {funding.get('settlements_on_book_mid', 0)} settlement(s) used the "
                            "book mid as the mark price; funding P&L is estimated")
    for key, line in sorted(borrow.get("lines", {}).items()):
        if line.get("terms_source") == "ASSUMED":
            warnings.append(f"borrow: {key} terms (rate, interval, limit) are ASSUMED; verify against the account")
    return warnings


def write_economic_artifacts(
    session: TradingSession, closing_marks: dict, account_state: dict, output_dir: Path,
    reporting_currency: str = "USDT",
) -> dict:
    """Economic event log + closing-equity reconciliation (ECO06 gate)."""
    ledger = session.ledger.economics
    ledger.write_jsonl(output_dir / "economic_events.jsonl")
    funding = session.funding.report(closing_marks)
    (output_dir / "funding_report.json").write_text(
        json.dumps(funding, indent=2, sort_keys=True), encoding="utf-8"
    )
    borrow = session.borrow.report()
    (output_dir / "borrow_report.json").write_text(
        json.dumps(borrow, indent=2, sort_keys=True), encoding="utf-8"
    )
    transfers = session.transfers.report()
    (output_dir / "transfers_report.json").write_text(
        json.dumps(transfers, indent=2, sort_keys=True), encoding="utf-8"
    )
    venues = account_state.get("venues", {})
    basis: dict = {}
    if (getattr(session.cfg, "operations", {}) or {}).get("economics_open_basis"):       # P8 (owner 3 Dec, OFF): the open-basis term, from the closing marks equity uses
        from .economics import open_basis_term
        inst = session.cfg.instrument_id
        mids = {v: Decimal(str(m)) for (v, i), m in closing_marks.items() if i == inst}
        pos = {v: Decimal(str(q)) * session.cfg.instruments.get(v, inst).contract_multiplier for (v, i), q in session.ledger.positions.items() if i == inst and q}
        basis = {"open_basis": open_basis_term(pos, mids), "open_basis_detail": {"mids": {v: str(m) for v, m in mids.items()}, "positions": {v: str(q) for v, q in pos.items()}}}
    if (getattr(session.cfg, "operations", {}) or {}).get("economics_plan_tolerance"):          # close-out item 2 (owner 3 Dec, OFF): 1e-6 + one tick x sum |q|
        from .economics import plan_tolerance_ticks
        inst = session.cfg.instrument_id
        pos = {v: Decimal(str(q)) * session.cfg.instruments.get(v, inst).contract_multiplier for (v, i), q in session.ledger.positions.items() if i == inst and q}
        basis["plan_tolerance"] = plan_tolerance_ticks(pos, {v: session.cfg.instruments.get(v, inst).tick_size for v in session.cfg.venues})
    report = reconcile(
        ledger,
        opening=_valuation(session, session.opening_marks, reporting_currency),
        closing=_valuation(session, closing_marks, reporting_currency),
        trade_pnl_by_venue={
            venue: Decimal(row["realized_pnl"]) + Decimal(row["unrealized_pnl"])
            for venue, row in venues.items()
        },
        legacy_fees_by_venue={venue: Decimal(row["fees"]) for venue, row in venues.items()},
        plan_net_pnl=(getattr(session.oms, "mark_one_leg_plans", lambda: 0)(), plan_total(session.oms.plans.values(), "net_pnl"))[1],     # 11 Dec: a one-leg parent's held position marked at the closing books (no-op without one)
        product_types={
            venue: session.cfg.instruments.get(venue, session.cfg.instrument_id).product_type
            for venue in session.cfg.venues
        },
        funding_modelled_venues=[venue for venue, _ in session.funding.specs],
        funding_flags_by_venue=session.funding.blocking_flags_by_venue(),
        legacy_funding_by_venue={venue: Decimal(row.get("funding", "0")) for venue, row in venues.items()},
        borrow_status_by_venue=session.borrow.status_by_venue(
            session.cfg.venues, [venue for venue, _ in session.funding.specs],
        ),
        borrow_flags_by_venue=session.borrow.blocking_flags_by_venue(),
        borrow_notes_by_venue=session.borrow.notes_by_venue(),
        legacy_borrow_cost_by_venue={venue: Decimal(row.get("borrow_cost", "0")) for venue, row in venues.items()},
        estimated_by_venue=session.funding.estimated_by_venue(),
        transfer_mode="MODELLED" if session.transfers.configured else "NO_REBALANCING",
        legacy_transfer_fees_by_venue={
            venue: Decimal(row.get("transfer_fees", "0")) for venue, row in venues.items()
        },
        **basis,
    )
    report["transfers"] = {"status": transfers["status"], "report": "transfers_report.json"}
    report["borrow"] = {"status": borrow["status"], "report": "borrow_report.json"}
    report["fee_profile"] = _fee_profile(session)
    report["warnings"] = _economic_warnings(report, funding, borrow)
    report["funding"] = {
        "status": funding["status"],
        "settlements_booked": funding.get("settlements_booked", 0),
        "report": "funding_report.json",
    }
    report["limitations"] = [
        (
            "Funding is settled from rate records for configured perpetuals (funding_report.json)."
            if session.funding.configured else
            "Funding does not apply: no perpetual instruments are configured."
        ),
        (
            "Spot borrowing is booked for configured borrow lines (borrow_report.json); quote borrowing for margin buys is not modelled."
            if session.borrow.configured else
            "No borrow lines are configured: spot shorts beyond held base are refused (borrow N/A)."
            if session.borrow.unfinanced_short_policy == "FAIL" else
            "Unconstrained inventory: spot shorts are admitted without financing (borrow NOT_MODELLED)."
        ),
        (
            "Transfers follow a delayed lifecycle (transfers_report.json); delays, fees and outcomes are assumptions."
            if session.transfers.configured else
            "No-rebalancing mode: each venue trades only its own pre-funded balances (no transfers)."
        ),
        *(
            ["Perpetual margin is not modelled: contract positions are valued at mid x multiplier (ECO04)."]
            if session.funding.configured else []
        ),
        "The maker dry-run simulator's fills are a separate harness and are not booked in this ledger.",
        "Venue-reported equity is not available in simulation or internal paper mode.",
    ]
    (output_dir / "economic_reconciliation.json").write_text(
        json.dumps(report, indent=2, sort_keys=True), encoding="utf-8"
    )
    return {
        "status": report["status"],
        "report": "economic_reconciliation.json",
        "events": "economic_events.jsonl",
        "identity_residual": report["consolidated"]["identity_residual"],
        "strategy_equity_pnl": report["consolidated"]["strategy_equity_pnl"],
        "failed_checks": [c["check"] for c in report["checks"] if not c["passed"]],
        "funding": funding["status"],
        "borrow": borrow["status"],
        "estimated": report["estimated"],
        "warnings": report["warnings"],
    }


def write_session_artifacts(
    session: TradingSession,
    *,
    events: list[MarketEvent],
    output_dir: Path,
    correlation_id: str,
    source_path: str,
    source_sha256: str,
    replay_duration_ns: int,
    canonical_events_delivered: int,
    scope: str = "BACKTEST_DATASET",
    monitor_mode: str = "REPLAY",
    job_mode: str = "BACKTEST",
    clock_label: str = "RECORDED_RECEIVE_TIME",
    live_metrics: dict | None = None,
    invalid_trades: int = 0,
    instrument_status_changes_applied: int = 0,
    recorded_event_timing_used: int = 0,
    limitations: tuple[str, ...] = (
        "Host clock state is not sampled during recorded-time replay.",
        "Approval covers the supplied canonical event file and configured instruments only.",
    ),
    large_file: Callable | None = None,
    period_ns: tuple[int, int] | None = None,
) -> dict:
    """Write every run artifact for a completed (already drained) session.

    Shared by backtest replay and live paper so both produce identical,
    comparable reports. 2 Jan (F20 repair 2), live paper only: `large_file(what,
    write, *paths)` writes the large files and may return None (not written);
    `period_ns` is the session's start and end when `events` is not complete.
    """
    large_file = large_file or (lambda what, write, *paths: write())
    start_ns, end_ns = period_ns or ((events[0].receive_ts_ns, events[-1].receive_ts_ns) if events else (0, 0))
    output_dir.mkdir(parents=True, exist_ok=True)
    cfg = session.cfg
    ledger = session.ledger
    risk = session.risk
    alignment_policy = session.alignment_policy
    oms = session.oms
    books = session.books
    book_gate = session.book_gate
    time_monitor = session.time_monitor
    quality_gate = QualityGate(cfg.quality_thresholds)
    data_quality = {"events": len(events), "gaps": 0, "invalid_books": 0}
    live_metrics = live_metrics or {
        "reconnects": 0, "stale_disconnects": 0, "persistence_lag_ns": 0,
    }
    execution_realism = oms.execution_realism_snapshot()
    latency_report = session.latency_report()
    (output_dir / "latency_report.json").write_text(
        json.dumps(latency_report, indent=2, sort_keys=True), encoding="utf-8"
    )
    (output_dir / "order_timestamps.jsonl").write_text(
        "".join(
            json.dumps(row, sort_keys=True) + "\n" for row in session.order_timestamps()
        ),
        encoding="utf-8",
    )

    time_report = time_monitor.write_report(output_dir / "time_integrity_report.json")
    mark_prices = {}
    for key, book in books.items():
        if book.bids and book.asks:
            mark_prices[key] = (book.best_bid + book.best_ask) / Decimal("2")
    account_state = oms.write_account_state(
        output_dir / "account_state.json",
        mark_prices=mark_prices,
        initial_capital_by_venue=cfg.initial_capital_by_venue,
    )
    economics = write_economic_artifacts(session, mark_prices, account_state, output_dir)
    exposure_utilization = risk.update_exposure_state(
        plans=oms.plans, ledger=ledger,
        now_ns=end_ns,
        mark_prices=mark_prices,
    )
    (output_dir / "exposure_utilization.json").write_text(
        json.dumps(exposure_utilization, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    margin_status = oms.write_margin_status(
        output_dir / "margin_status.json",
        now_ns=end_ns,
        mark_prices=mark_prices,
        initial_capital_by_venue=cfg.initial_capital_by_venue,
    )
    if session.margin_venues:
        margin_status["evaluated_during_session"] = True
        margin_status["liquidations"] = session.liquidation.events
        margin_status["unsupported"] = {
            "adl": "UNSUPPORTED", "insurance_fund": "UNSUPPORTED",
            "spot_margin_liquidation": "UNSUPPORTED (borrow-recall buy-in only)",
        }
        (output_dir / "margin_status.json").write_text(
            json.dumps(margin_status, indent=2, sort_keys=True, default=str), encoding="utf-8"
        )
    if risk.last_pretrade_validation is not None:
        risk.last_pretrade_validation.write(
            output_dir / "pretrade_validation.json"
        )
    reconciliation_report = oms.reconcile_risk_state(
        now_ns=end_ns,
        require_venue_orders=False,
        require_complete_opportunities=True,
        report_path=output_dir / "rms_reconciliation_report.json",
    )
    kill_switch_status = oms.kill_switch_snapshot()
    (output_dir / "kill_switch_status.json").write_text(
        json.dumps(kill_switch_status, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    large_file("ledger.jsonl", lambda: ledger.write_jsonl(output_dir / "ledger.jsonl"), output_dir / "ledger.jsonl")
    execution_trace = oms.write_execution_trace(output_dir / "order_trace.jsonl")
    data_quality.update({
        "gaps": sum(book.stats.gaps for book in books.values()),
        "invalid_books": sum(
            book.stats.checksum_failures + book.stats.crossed_or_locked
            for book in books.values()
        ),
        "duplicates": sum(book.stats.duplicates for book in books.values()),
        "out_of_order": sum(book.stats.out_of_order for book in books.values()),
        "checksum_failures": sum(book.stats.checksum_failures for book in books.values()),
        "crossed_or_locked": sum(book.stats.crossed_or_locked for book in books.values()),
        "stale_transitions": sum(book.stats.stale_transitions for book in books.values()),
        "resyncs": sum(book.stats.resyncs for book in books.values()),
        "price_jumps": sum(book.stats.price_jumps for book in books.values()),
        "confirmed_price_moves": sum(
            book.stats.confirmed_price_moves for book in books.values()
        ),
        "wide_spreads": sum(book.stats.wide_spreads for book in books.values()),
        "invalid_levels": sum(book.stats.invalid_levels for book in books.values()),
        "silent_feeds": session.silent_feeds(),
    })
    venue_time = time_report["venues"]
    quality_snapshot = QualitySnapshot(
        events=len(events),
        gaps=data_quality["gaps"],
        stale_intervals=data_quality["stale_transitions"],
        crossed_books=data_quality["crossed_or_locked"],
        duplicates=data_quality["duplicates"],
        out_of_order=data_quality["out_of_order"],
        negative_latency=sum(row["negative_latency_events"] for row in venue_time.values()),
        impossible_latency=sum(row["impossible_latency_events"] for row in venue_time.values()),
        price_jumps=data_quality["price_jumps"],
        wide_spreads=data_quality["wide_spreads"],
        invalid_levels=data_quality["invalid_levels"],
        silent_feeds=len(data_quality["silent_feeds"]),
        invalid_trades=invalid_trades,
        corrected_negative_latency=sum(
            row["corrected_negative_latency_events"] for row in venue_time.values()
        ),
    )
    quality_report = quality_gate.write_artifacts(
        output_dir / "data_quality_report.json",
        output_dir / "data_quality_defects.jsonl",
        quality_snapshot,
        scope=scope,
        correlation_id=correlation_id,
        limitations=limitations,
    )
    tca_report, tca_daily_paths = BasicTCA.write_run_and_daily(
        oms=oms, events=events, output_dir=output_dir,
        correlation_id=correlation_id, source_path=source_path,
        source_sha256=source_sha256,
    )
    log_files = [output_dir / name for name in ("structured_logs.jsonl", "structured_logs.sqlite", "failed_opportunity_traces.jsonl")]

    def write_structured_logs() -> dict:
        store = StructuredLogStore(*log_files[:2])
        stats = store.replace(BacktestLogBuilder.build(
            correlation_id=correlation_id, events=events, ledger=ledger,
            router=oms.router, plans=oms.plans.values(),
        ))
        stats["failed_trace_count"] = store.write_failed_opportunity_traces(oms.plans.values(), log_files[2])
        stats["failed_traces"] = log_files[2].name
        return stats
    structured_log_stats = large_file("structured logs", write_structured_logs, *log_files) or {"not_written": True}
    monitor_now_ns = end_ns
    monitor = PipelineMonitor(cfg.monitoring_thresholds)
    strategy_execution = monitor.strategy_execution_snapshot(
        oms, account_state=account_state, margin_status=margin_status,
        kill_switch_status=kill_switch_status,
    )
    monitoring_report = monitor.build(
        mode=monitor_mode, generated_ts_ns=monitor_now_ns,
        correlation_id=correlation_id,
        job={"state": "COMPLETE", "mode": job_mode},
        data={
            "event_count": len(events),
            "latest_receive_ts_ns": monitor_now_ns if events else None,
            "clock": clock_label,
        },
        partitions={
            "total": 1, "complete": 1, "completeness": 1.0,
            "rejected": int(quality_report["decision"] == "REJECTED"),
        },
        books={
            venue: {
                "instrument_id": book.instrument_id,
                "state": book.state.value,
                "age_ns": max(0, monitor_now_ns - (book.last_receive_ts_ns or monitor_now_ns)),
                "sequence": book.sequence,
                "gaps": book.stats.gaps,
                "duplicates": book.stats.duplicates,
                "out_of_order": book.stats.out_of_order,
                "checksum_failures": book.stats.checksum_failures,
            }
            for (venue, _), book in books.items()
        },
        versions={
            "canonical_schema_expected": "1.2.0",
            "canonical_schema_observed": sorted({event.schema_version for event in events}),
            "adapter_versions": sorted({event.adapter_version for event in events}),
            "schema_mismatches": sum(event.schema_version not in ("1.2.0", "1.3.0") for event in events),      # B5: 1.3.0 is the additive envelope (old data: unchanged count)
            "instrument_master": cfg.instruments.version_snapshot(),
        },
        performance={
            "replay_duration_ns": replay_duration_ns,
            "replay_events_per_second": len(events) * 1_000_000_000 / replay_duration_ns,
        },
        live=live_metrics,
        strategy_execution=strategy_execution,
        tca=tca_report,
        structured_logs=structured_log_stats,
    )
    monitor.write(
        monitoring_report,
        output_dir / "pipeline_monitoring.json",
        output_dir / "pipeline_metrics.prom",
    )
    plans = list(oms.plans.values())
    # Outside summary.json, so deterministic_result_sha256 is unchanged.
    (output_dir / "metrics_report.json").write_text(json.dumps(metrics_report(
        plans=plans, ledger_events=ledger.events,
        start_ns=start_ns, end_ns=monitor_now_ns,
        initial_capital=sum((Decimal(str(value)) for value in (cfg.initial_capital_by_venue or {}).values()),
                            Decimal("0")),
    ), indent=2, sort_keys=True), encoding="utf-8")
    summary = {
        "opportunities": len(plans),
        "closed_plans": sum(x.state.value == "CLOSED" for x in plans),
        "net_pnl": str(plan_total(plans, "net_pnl")),
        "gross_pnl": str(plan_total(plans, "gross_pnl")),
        "fees": str(plan_total(plans, "fees")),
        "economics": economics,
        # Which inventory assumption produced these results (pre-funded spot
        # balances, or unconstrained selling that implies shorting).
        "inventory": oms.risk.inventory_snapshot(),
        "execution_api": {
            "schema_version": "1.0.0",
            **oms.router.stats_snapshot(),
            "trace": {
                "path": "order_trace.jsonl",
                "records": execution_trace["records"],
            },
            "dispatch": oms.dispatch_stats_snapshot(),
            "state_machine": oms.state_machine_stats_snapshot(),
        },
        "risk_reservation": risk.stats_snapshot(),
        "kill_switch": {
            "state": kill_switch_status["state"],
            "reason": kill_switch_status["reason"],
            "risk_reducing_orders_allowed": (
                kill_switch_status["risk_reducing_orders_allowed"]
            ),
            "reconciliation_required_before_resume": (
                kill_switch_status["reconciliation_required_before_resume"]
            ),
            "report": "kill_switch_status.json",
        },
        "exposure_limits": {
            "state": exposure_utilization["state"],
            "binding_event_count": len(exposure_utilization["binding_events"]),
            "transition_count": len(exposure_utilization["transitions"]),
            "report": "exposure_utilization.json",
        },
        "margin_collateral": {
            "state": margin_status["state"],
            "alert_count": len(margin_status["alerts"]),
            "report": "margin_status.json",
        },
        "pretrade_validation": {
            "decision": (
                risk.last_pretrade_validation.decision.value
                if risk.last_pretrade_validation is not None else "NOT_RUN"
            ),
            "failure_codes": (
                [
                    check.code
                    for check in risk.last_pretrade_validation.failures
                ]
                if risk.last_pretrade_validation is not None else []
            ),
            "report": (
                "pretrade_validation.json"
                if risk.last_pretrade_validation is not None else None
            ),
        },
        "account_state": {
            "positions": len(account_state["positions"]),
            "venues": len(account_state["venues"]),
            "report": "account_state.json",
        },
        "residual_risk": oms.residual_risk_snapshot(),
        "execution_mode": session.execution_mode.value,
        "strategies": session.strategy_report(),
        "instrument_status_changes_applied": instrument_status_changes_applied,
        "recorded_event_timing_used": recorded_event_timing_used,
        "execution_realism": execution_realism,
        "latency": {
            "report": "latency_report.json",
            "order_timestamps": "order_timestamps.jsonl",
            "model_source": (
                session.latency_model.source if session.latency_model else None
            ),
            "seed": session.latency_model.seed if session.latency_model else None,
        },
        "rms_reconciliation": {
            "decision": reconciliation_report.decision.value,
            "issue_count": len(reconciliation_report.issues),
            "reconciliation_id": reconciliation_report.reconciliation_id,
            "report": "rms_reconciliation_report.json",
        },
        "data_quality": data_quality,
        "canonical_events_delivered": canonical_events_delivered,
        "cross_venue_alignment": {
            "policy": "cross-venue-eligibility-v1",
            "evaluations": alignment_policy.evaluations,
            "eligible_evaluations": alignment_policy.eligible_evaluations,
            "blocked_evaluations": alignment_policy.blocked_evaluations,
            "routing_rejections": oms.alignment_rejections,
        },
        "time_integrity": {
            "events": time_report["events"],
            "blocked_events": time_report["blocked_events"],
            "cross_venue_skew_breaches": time_report["cross_venue_alignment"]["breaches"],
            "host_clock_state": time_report["host_clock"]["state"],
        },
        "data_quality_approval": {
            "decision": quality_report["decision"],
            "health": quality_report["health"],
            "active_flag_codes": [flag["code"] for flag in quality_report["active_flags"]],
            "defect_count": quality_report["defect_count"],
        },
        "pipeline_monitoring": {
            "health": monitoring_report["health"],
            "alert_count": len(monitoring_report["alerts"]),
            "strategy_execution": {
                "opportunities": strategy_execution["opportunities"]["count"],
                "orders": strategy_execution["orders"]["total"],
                "net_pnl": strategy_execution["pnl"]["net"],
            },
            "report": "pipeline_monitoring.json",
            "prometheus_metrics": "pipeline_metrics.prom",
        },
        "tca": {
            "report": "tca_report.json",
            "daily_reports": [path.relative_to(output_dir).as_posix() for path in tca_daily_paths],
            "fills": tca_report["summary"]["fills"],
            "weighted_slippage_bps": tca_report["summary"]["weighted_slippage_bps"],
            "fees": tca_report["summary"]["fees"],
            "missed_opportunities": tca_report["summary"]["missed_opportunities"],
        },
        "structured_logs": structured_log_stats,
        "book_integrity_gate": {
            "suspended": book_gate.suspended,
            "reason": book_gate.reason,
            "suspend_count": book_gate.suspend_count,
            "resume_count": book_gate.resume_count,
            "cancel_requests": book_gate.cancel_requests,
            "cancelled_orders": book_gate.cancelled_orders,
            "venue_transitions": book_gate.venue_transitions,
            "venues": {
                venue: book_gate.venue_state(venue) for venue in cfg.venues
            },
        },
        "book_hashes": {
            f"{venue}:{cfg.instrument_id}": book.snapshot_hash()
            for (venue, _), book in sorted(books.items())
        },
    }
    (output_dir / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    return summary


def apply_recorded_instrument_status(cfg, instrument_status_log: Path) -> int:
    """Replay effective-dated instrument/rule changes discovered live.

    A live-paper session's public instrument-status poller may append new
    instrument versions mid-session (a tick, lot, minimum or status change
    the exchange published after the static config was written). Those
    versions live only in that session's in-memory ``InstrumentMaster``
    unless replayed back in: without this, a backtest replay of the same
    period validates orders against the *stale* config-file rules and can
    reject (or, worse, silently accept at the wrong tick) orders the live
    session correctly accepted under the rules actually in force at the time.
    """
    if not instrument_status_log.exists():
        return 0
    applied = 0
    with instrument_status_log.open(encoding="utf-8") as handle:
        for line in handle:
            if '"INSTRUMENT_STATUS"' not in line:
                continue
            row = json.loads(line)
            if row.get("record_type") != "INSTRUMENT_STATUS":
                continue
            changes = row.get("changes", {})
            cfg.instruments.apply_status(
                row["venue"], row["instrument_id"],
                effective_from_ns=int(row["effective_from_ns"]),
                source=str(row.get("source", "recorded")),
                status=changes.get("status"),
                learned_ts_ns=int(row["learned_ts_ns"]) if row.get("learned_ts_ns") is not None else None,      # B1 (REF03): the poll's time, when the row carries it
                **{
                    key: Decimal(value) for key, value in changes.items()
                    if key in ("tick_size", "quantity_step", "min_quantity", "min_notional")
                },
            )
            applied += 1
    return applied


def load_recorded_event_timing(event_timing_log: Path, record_types: tuple[str, ...] = ("EVENT",)) -> dict[str, int]:
    """Load each event's *actual* live processing wall-clock time.

    A replay that times every decision at the event's own ``receive_ts_ns``
    implicitly assumes zero processing latency -- every event is decided on
    the instant it arrives. Live paper does not have that luxury: real
    processing (OMS dispatch, ledger writes, occasional reconnect-storm
    backlog) can put a decision seconds after the event that triggered it,
    and time-sensitive strategy logic (a cooldown window, a report-timeout
    timer) is measured against *that* real elapsed time, not the idealized
    event clock. Replaying with the live-recorded ``processed_ts_ns`` per
    event reproduces the same "now" the strategy actually saw, which is what
    a like-for-like replay-vs-paper comparison needs.

    `record_types` (parity close-out option (b), owner 4 Dec): the row types read; the default is the
    book frames (EVENT) as before. ("EVENT", "TRADE") adds the prints' rows that paper writes since
    core c1f7741.
    """
    if not event_timing_log.exists():
        return {}
    timing: dict[str, int] = {}
    with event_timing_log.open(encoding="utf-8") as handle:
        markers = tuple(f'"{kind}"' for kind in record_types)
        for line in handle:
            if not any(marker in line for marker in markers):
                continue
            row = json.loads(line)
            if row.get("record_type") not in record_types:
                continue
            timing[row["event_id"]] = int(row["processed_ts_ns"])
    return timing


def load_recorded_tick_times(event_timing_log: Path) -> list[int]:
    """The times paper's idle ticker ran the session's timers (TICK rows of paper_timestamps.jsonl, written since 4 Dec), in order. A missing file gives none."""
    if not event_timing_log.exists():
        return []
    ticks: list[int] = []
    with event_timing_log.open(encoding="utf-8") as handle:
        for line in handle:
            if '"TICK"' not in line:
                continue
            row = json.loads(line)
            if row.get("record_type") == "TICK":
                ticks.append(int(row["ts_ns"]))
    return sorted(ticks)


def run_backtest(
    config_path: Path, events_path: Path, output_dir: Path, *,
    instrument_status_log: Path | None = None,
    event_timing_log: Path | None = None,
    derivatives_log: Path | None = None,
    comparison_reports: list[Path] | None = None,
) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    cfg, raw_config = load_config(config_path)
    applied_instrument_status = (
        apply_recorded_instrument_status(cfg, instrument_status_log)
        if instrument_status_log is not None else 0
    )
    event_timing = (
        load_recorded_event_timing(event_timing_log)
        if event_timing_log is not None else {}
    )
    timed_events = 0
    session = TradingSession(
        cfg, execution_mode=ExecutionMode(cfg.execution_mode), live_data=False
    )
    events, replay_ordering = replay_order(*load_events_with_order(events_path))
    # Recorded mark/index/funding tickers replay in receive order, each before
    # the first market event received at or after it (causal; never past the data).
    tickers = load_derivatives(derivatives_log) if derivatives_log is not None else []
    ticker_index = 0
    # In the recorded processing order an event can be applied after one received
    # later (a REST snapshot), so its own receive time would step the clock back.
    # The recording session decided on a processing clock that never runs backwards.
    monotonic_now = replay_ordering == RECORDED_ORDER
    replay_now = 0

    def process_strategy_event(event: MarketEvent) -> None:
        nonlocal timed_events, ticker_index, replay_now
        while ticker_index < len(tickers) and tickers[ticker_index].receive_ts_ns <= event.receive_ts_ns:
            session.on_derivative(tickers[ticker_index])
            ticker_index += 1
        recorded_now = event_timing.get(event.event_id)
        if recorded_now is not None:
            timed_events += 1
        elif monotonic_now:
            replay_now = max(replay_now, event.receive_ts_ns)
            recorded_now = replay_now
        session.on_event(event, now_ns=recorded_now)

    replay_started_ns = time.perf_counter_ns()
    with CanonicalEventRecorder(output_dir / "canonical_events.jsonl") as recorder:
        dispatcher = CanonicalEventDispatcher(
            (CallbackEventSink(process_strategy_event), recorder),
            require_raw_ref=False,
        )
        for event in events:
            dispatcher.dispatch(event)
    replay_duration_ns = max(1, time.perf_counter_ns() - replay_started_ns)
    session.drain()
    summary = write_session_artifacts(
        session, events=events, output_dir=output_dir,
        correlation_id=events_path.name, source_path=str(events_path),
        source_sha256=file_sha256(events_path),
        replay_duration_ns=replay_duration_ns,
        canonical_events_delivered=dispatcher.delivered,
        instrument_status_changes_applied=applied_instrument_status,
        recorded_event_timing_used=timed_events,
    )
    manifest = {
        "created_at": utc_now_iso(),
        "platform_version": "0.1.0",
        "mode": "BACKTEST",
        "config_sha256": file_sha256(config_path),
        "events_sha256": file_sha256(events_path),
        "config": raw_config,
        "replay_ordering": replay_ordering,
        "deterministic_result_sha256": sha256(canonical_json(summary).encode()).hexdigest(),
    }
    (output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    from .dataset_manifest import build_dataset_manifest, write_dataset_manifest

    write_dataset_manifest(output_dir, build_dataset_manifest(
        cfg=cfg, raw_config=raw_config, config_path=config_path, events_path=events_path,
        events=events, output_dir=output_dir, derivatives_log=derivatives_log,
        comparison_reports=comparison_reports, replay_ordering=replay_ordering,
    ))
    return summary
