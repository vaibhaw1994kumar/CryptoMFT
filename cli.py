from __future__ import annotations

import argparse
import asyncio
import json
import logging
from pathlib import Path
import signal
import sys
import time

from .runner import enforce_data_quality, run_backtest
from .benchmark import run_benchmark
from .calibration import calibrate_latency, compare_runs
from .economics_gate import economics_gate
from .config import load_config
from .instrument_status import InstrumentStatusPoller
from .paper_live import LivePaperSession, perpetual_feed_settings
from .maker_sim import maker_simulator_from_config, simulate_recorded_session
from .session_audit import audit_session
from .cycle_report import build_cycle_report
from .cycle_reports import build_cycle_reports
from .session import ExecutionMode
from .pipeline import normalize_raw_file
from .contract_master import PublicHttpClient, dump_contract_master
from .raw_capture import capture_envelopes, verify_raw_file
from .orchestration import PartitionSpec, PipelineOrchestrator
from .alignment import align_canonical_files
from .live_feed import (
    LiveFeedSettings,
    LiveOrderBookService,
    default_live_session_id,
    verify_wire_file,
)
from .structured_logging import StructuredLogStore
from .sdk import AdvancedBacktestSpec, BacktestAPI, RuntimeMode
from .release import (
    ArtifactInput, ArtifactKind, PaperReleaseRegistry, PaperReleaseSpec,
)


def _live_settings(args: argparse.Namespace) -> LiveFeedSettings:
    return LiveFeedSettings(
        venues=tuple(args.venue or ("BINANCE", "BYBIT")),
        binance_market=args.binance_market,
        bybit_market=args.bybit_market,
        binance_ws_base=args.binance_ws_base,
        binance_rest_base=args.binance_rest_base,
        bybit_ws_url=args.bybit_ws_url,
        bybit_depth=args.bybit_depth,
        http_timeout_seconds=args.http_timeout_seconds,
        initial_sync_timeout_seconds=args.initial_sync_timeout_seconds,
        reconnect_min_seconds=args.reconnect_min_seconds,
        reconnect_max_seconds=args.reconnect_max_seconds,
        rotate_seconds=args.rotate_seconds,
        rotate_bytes=args.rotate_bytes,
        durable=not args.no_fsync,
        max_runtime_seconds=args.max_runtime_seconds,
        max_events=args.max_events,
        ohlc_interval_seconds=60,
        trade_streams_enabled=not args.no_trades,
        trade_stale_seconds=args.trade_stale_seconds,
        udp_enabled=not args.no_udp,
        udp_group=args.udp_group,
        udp_port=args.udp_port,
        udp_interface=args.udp_interface,
        udp_ttl=args.udp_ttl,
        udp_depth=args.udp_depth,
        udp_max_datagram_bytes=args.udp_max_datagram_bytes,
        monitor_interval_seconds=args.monitor_interval_seconds,
        rest_reconcile_seconds=args.rest_reconcile_seconds,
        book_heartbeat_seconds=args.book_heartbeat_seconds,
    )


async def _run_with_signals(service, runner, on_signal=None) -> dict:
    loop = asyncio.get_running_loop()
    registered = []
    for name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            loop.add_signal_handler(sig, on_signal or service.request_stop)       # owner 23 Nov (fix b): a live testnet session stops gracefully (cancel, drain); the rest as before
            registered.append(sig)
        except (NotImplementedError, RuntimeError):
            pass
    try:
        return await runner()
    finally:
        for sig in registered:
            loop.remove_signal_handler(sig)


def _persistence_failure(result: dict) -> str:
    """The recording failure a live run stopped on ("" if none): it must not exit 0."""
    feed = result.get("live_feed", result)
    return (feed.get("persistence_failure")
            or (feed.get("service") or {}).get("persistence_failure") or "")


def _print_live_result(result: dict) -> None:
    print(json.dumps(result, indent=2, default=str))
    failure = _persistence_failure(result)
    if failure:
        print(f"recording failed; the session stopped fail-closed: {failure}", file=sys.stderr)
    for problem in result.get("end_of_session_incomplete", ()):
        print(f"the end of the session is not complete: {problem['what']}: {problem['reason']}", file=sys.stderr)
    if failure or result.get("end_of_session_incomplete"):
        raise SystemExit(2)


VENUE_TESTNET_NOT_ARMED = (
    "VENUE_TESTNET needs a CredentialBroker backed by your secret manager and the explicit arming flag --real-orders-testnet "
    "(owner 21 Nov, item 6 a). Credentials are never accepted on the command line."
)

def environment_adapter_factory(cfg, args: argparse.Namespace, setup: dict) -> dict:
    """Owner 21 Nov (item 6 a): the testnet keys come from ENVIRONMENT VARIABLES (testnet.TESTNET_KEY_ENV: BYBIT_TESTNET_KEY / _SECRET, BINANCE_FUT_TESTNET_KEY / _SECRET). The broker's metadata and its
    access audit (no secret in either) go to OUTPUT_DIR/testnet_credentials; Bybit's margin mode is the profile's verify_account margin_mode."""
    from .testnet import PersistentHttp, environment_testnet_adapters
    va = ((setup.get("session_kwargs") or {}).get("session_limits") or {}).get("verify_account") or {}
    extra = {"http": PersistentHttp()} if setup.get("persistent_http") else {}          # 15 Oct item 2 (oms.persistent_http, OFF): one kept-alive connection per venue host
    return environment_testnet_adapters(cfg, Path(args.output_dir) / "testnet_credentials", margin_mode=va.get("margin_mode"), **extra)


# Owner 21 Nov (item 6 a): where the testnet command gets its venue adapters. A callable (cfg, args, setup) -> {venue: adapter}, called ONCE, after every refusal that needs no account has passed, so a
# refused command never reads a secret. The owner chose environment variables (21 Nov). Tests set fake adapters here (no network, no key).
TESTNET_ADAPTER_FACTORY = environment_adapter_factory


def _load_strategy_setup(args: argparse.Namespace) -> dict:
    # D7d (owner 9 Nov): the profile's own strategy and simulator settings, from a setup function named on the command line (`package.module:function`, called with `--strategy-profile`);
    # it returns {"session_kwargs", "queue_simulation", "strategy_builder", ...}. Imported by name so the core imports no backtester package.
    import importlib
    module_name, _, function = args.strategy_setup.partition(":")
    fn = getattr(importlib.import_module(module_name), function)
    overrides = list(getattr(args, "strategy_set", None) or [])
    if overrides or getattr(args, "strategy_case", None):
        return fn(args.strategy_profile, overrides=overrides, case_label=getattr(args, "strategy_case", None))      # A2 (owner 21 Nov): a labelled case of the profile, recorded in its identity
    return fn(args.strategy_profile)


def testnet_override_problems(overrides, case_label) -> list[str]:
    """Owner 22 Nov (A3 T1): the one override the testnet command accepts is the fee tier of a venue set to that venue's TESTNET tier (fees.TESTNET_FEE_TIERS: the testnet accounts' own rates), so the
    start-up fee check compares the testnet account with its own rates; it needs a case label (recorded in the profile identity). Anything else is refused, as before. Empty = accepted (or no override)."""
    from .fees import FEE_TIERS, TESTNET_FEE_TIERS
    problems = []
    for item in overrides:
        key, sep, value = str(item).partition("=")
        venue = key[len("fee_presets."):] if key.startswith("fee_presets.") else None
        tier = FEE_TIERS.get(value.strip())
        if not sep or venue not in ("bybit", "binance") or value.strip() not in TESTNET_FEE_TIERS or tier is None or tier["venue"].lower() != venue:
            problems.append(f"{item!r} is not fee_presets.<bybit|binance>=<that venue's testnet tier {sorted(TESTNET_FEE_TIERS)}>")
    if overrides and not (isinstance(case_label, str) and case_label.strip()):
        problems.append("a fee override needs --strategy-case (the case label is recorded in the profile identity)")
    return problems


def testnet_command_problems(args: argparse.Namespace, setup: dict, cfg) -> list[str]:
    """Owner 21 Nov (item 6 a): every refusal of the testnet command that needs no account and no secret, in order. Empty = the command may build its adapters (the account checks A3, A6, A8 and the
    fee check then run in LivePaperSession on the venues' own answers, before any order)."""
    from .config import AMEND_GUARD_FLAGS, order_sending_lifecycle_problem
    problems = []
    origin = str(getattr(cfg, "origin", ""))
    if origin != f"profile:{args.strategy_profile}":
        problems.append(f"the config was built from {origin!r}, not from profile:{args.strategy_profile}: the lifecycle check reads the config's origin, so the two must be the same profile")
    lifecycle = order_sending_lifecycle_problem(args.strategy_profile)
    if lifecycle:
        problems.append(lifecycle)
    problems += [f"real-order requirement: {p}" for p in (setup.get("real_order_problems") or [])]
    if "real_order_problems" not in setup:
        problems.append("the strategy setup does not report real_order_problems: a real-order session cannot check the profile")
    guard = (setup.get("session_kwargs") or {}).get("amend_guard")
    if guard is not None:
        missing = sorted(k for k in AMEND_GUARD_FLAGS if not guard["recorded"].get(k))
        if missing:
            problems.append(f"amend guard: decision_status does not record {missing} as true")
    limits = (setup.get("session_kwargs") or {}).get("session_limits")
    if not limits:
        problems.append("the profile has no oms.session_limits: no daily loss stop, order rate or account start-up checks")
    elif limits.get("clock_offset") is not None and not (limits["clock_offset"] or {}).get("source"):
        problems.append("the profile's clock-offset gate names no clock source (A3)")
    if not (getattr(args, "max_runtime_seconds", None) or 0) > 0:
        problems.append("--max-runtime-seconds is required and must be > 0: the session length bound (flatten and cancel-all start --flatten-lead-seconds before it)")
    return problems


def build_live_paper(args: argparse.Namespace) -> LivePaperSession:
    """Build the live-paper (or testnet) session and run every start-up refusal; nothing connects to a feed or a venue here except the testnet adapter factory and the account start-up reads."""
    if args.queue_sim and args.maker_dry_run:
        raise SystemExit("--queue-sim and --maker-dry-run are two different simulated venues: choose one")
    testnet = args.execution_mode == "venue_testnet"
    if testnet and not getattr(args, "real_orders_testnet", False):
        raise SystemExit(VENUE_TESTNET_NOT_ARMED)
    if getattr(args, "real_orders_testnet", False) and not testnet:
        raise SystemExit("--real-orders-testnet arms --execution-mode venue_testnet only")
    if testnet:
        if args.queue_sim or args.maker_dry_run:
            raise SystemExit("venue_testnet sends orders to the venue testnets: --queue-sim and --maker-dry-run are simulated venues and cannot be combined with it")
        if not args.strategy_setup or not args.strategy_profile:
            raise SystemExit("venue_testnet needs --strategy-setup and --strategy-profile (the CANDIDATE profile's own strategy)")
        bad = testnet_override_problems(getattr(args, "strategy_set", None) or [], getattr(args, "strategy_case", None))
        if bad:
            raise SystemExit("venue_testnet refuses profile overrides (--strategy-set): real orders run the CANDIDATE as written; " + "; ".join(bad))
    settings = _live_settings(args)
    queue_simulation = {} if args.queue_sim else None
    session_kwargs, strategy_builder, incident_capture, profile_lifecycle, session_writer = None, None, None, None, None
    adapters, real_order = None, {}
    concurrency: dict = {}                                        # 12 Dec C4: session.private_first, oms.hedge_lag_cap (OFF when absent)
    order_gateway = False                                         # 12 Dec C3: from the profile's oms.order_gateway (OFF when absent or with no profile)
    cancel_on_disconnect = None                                   # 15 Oct item 1: from the profile's oms.cancel_on_disconnect (OFF when absent or with no profile)
    if args.strategy_setup:
        if not args.queue_sim and not testnet:
            raise SystemExit("--strategy-setup needs --queue-sim (the strategy reads the queue simulator's views and states)")
        if not args.strategy_profile:
            raise SystemExit("--strategy-setup needs --strategy-profile")
        setup = _load_strategy_setup(args)
        session_kwargs, strategy_builder = setup["session_kwargs"], setup["strategy_builder"]
        incident_capture = setup.get("incident_capture")          # W2b: the profile's incident_capture block (None for every profile without it)
        cancel_on_disconnect = setup.get("cancel_on_disconnect")
        order_gateway = bool(setup.get("order_gateway"))
        concurrency = {k: setup[k] for k in ("private_first", "hedge_lag_cap") if setup.get(k)}
        profile_lifecycle = setup.get("profile_lifecycle")        # owner 21 Nov (item 3): written into paper_summary.json
        session_writer = setup.get("session_writer")              # owner 21 Nov (item 6 b): guard B's common set through the shared writer
        if testnet:
            problems = testnet_command_problems(args, setup, load_config(args.config)[0])
            if problems:
                raise SystemExit("venue_testnet refused before any account read or order: " + "; ".join(problems))
            if TESTNET_ADAPTER_FACTORY is None:
                raise SystemExit("venue_testnet refused: no testnet secret source is configured (cli.TESTNET_ADAPTER_FACTORY is None)")
            try:
                adapters = TESTNET_ADAPTER_FACTORY(load_config(args.config)[0], args, setup)
            except ValueError as exc:
                raise SystemExit(f"venue_testnet refused: {exc}") from None
            real_order = {"real_order_strategy": True, "real_order_problems": list(setup["real_order_problems"])}
        else:
            queue_simulation = dict(setup["queue_simulation"])
    if getattr(args, "owner_lease", None) and not getattr(args, "owner_lease_account", None):
        raise SystemExit("--owner-lease needs --owner-lease-account (the lease is per exchange account)")
    paper = LivePaperSession(
        args.config, args.output_dir,
        args.session_id or default_live_session_id(), settings,
        execution_mode=ExecutionMode.VENUE_TESTNET if testnet else ExecutionMode.INTERNAL_PAPER,
        adapters=adapters,
        status_poll_seconds=max(args.status_poll_seconds, 1.0),
        flatten_lead_seconds=args.flatten_lead_seconds,
        queue_simulation=queue_simulation, session_kwargs=session_kwargs, strategy_builder=strategy_builder,
        incident_capture=incident_capture, profile_lifecycle=profile_lifecycle, session_writer=session_writer, **real_order,
        **({"plan_store_path": args.plan_store} if getattr(args, "plan_store", None) else {}),
        **({"owner_lease": {"path": args.owner_lease, "account": args.owner_lease_account}} if getattr(args, "owner_lease", None) else {}),
        **concurrency,
        **({"order_gateway": True} if order_gateway else {}),                                      # 12 Dec C3
        **({"cancel_on_disconnect": cancel_on_disconnect} if cancel_on_disconnect else {}),        # 15 Oct item 1: from the profile (OFF when absent)
        **({"restart_acknowledgement": args.restart_ack} if getattr(args, "restart_ack", None) else {}),     # owner 4 Dec: venue_testnet only (OFF when absent)
    )
    if args.maker_dry_run:
        paper.cfg.strategies.setdefault("maker_simulation", {})["enabled"] = True
        paper.maker_simulator = maker_simulator_from_config(paper.cfg)
    # Each instrument is polled on its own product's endpoint (spot or linear perpetual).
    if args.status_poll_seconds > 0:
        paper.status_poller = InstrumentStatusPoller(
            paper.cfg.instruments,
            {
                venue: (
                    paper.cfg.instrument_id,
                    paper.cfg.instruments.get(venue, paper.cfg.instrument_id).symbol,
                )
                for venue in settings.venues
            },
            apply_rule_changes=not args.status_only,
        )
    return paper


async def _run_live_paper(args: argparse.Namespace) -> dict:
    paper = build_live_paper(args)
    result = await _run_with_signals(paper.service, paper.run, **({"on_signal": paper.request_graceful_stop} if paper.graceful_stop else {}))   # owner 23 Nov (fix b): testnet only; the rest as before
    if paper.session.execution_mode == ExecutionMode.VENUE_TESTNET:
        result = testnet_printed_summary(result, paper.output_dir)
    return result


TESTNET_PRINTED_KEYS = ("status", "end_of_session_incomplete", "execution_mode", "profile_lifecycle", "flatten_started", "real_order_audit", "operator_open_items", "events_dropped_from_memory", "session_common_set", "restart_reconciliation", "shutdown")


def testnet_printed_summary(result: dict, output_dir: Path) -> dict:
    """Owner 21 Nov (item 6 a): what the testnet command PRINTS: aggregates only (account order data stays local: no order ids, no raw venue answers on the terminal). The full summary stays in the run's own
    paper_summary.json on this host."""
    out = {k: result[k] for k in TESTNET_PRINTED_KEYS if k in result}
    failure = _persistence_failure(result)
    out["live_feed"] = {"persistence_failure": failure} if failure else {}
    out["paper_summary"] = str(Path(output_dir) / "paper_summary.json")
    out["label"] = "VENUE_TESTNET: aggregates only; order-level files stay in the run directory on this host"
    return out


async def _run_live_orderbook(args: argparse.Namespace) -> dict:
    # A perpetual config also records mark/index/funding (derivatives.jsonl).
    settings = perpetual_feed_settings(load_config(args.config)[0], _live_settings(args))
    service = LiveOrderBookService(
        args.config,
        args.output_dir,
        args.session_id or default_live_session_id(),
        settings,
    )
    return await _run_with_signals(service, service.run)


def _add_live_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=Path("data/live"))
    parser.add_argument("--session-id")
    parser.add_argument(
        "--venue", action="append", choices=("BINANCE", "BYBIT"),
        help="repeat to select venues; defaults to both",
    )
    parser.add_argument("--binance-market", choices=("spot", "linear"), default="spot")
    parser.add_argument("--bybit-market", choices=("spot", "linear"), default="spot")
    parser.add_argument("--binance-ws-base")
    parser.add_argument("--binance-rest-base")
    parser.add_argument("--bybit-ws-url")
    parser.add_argument("--bybit-depth", type=int, default=50)
    parser.add_argument(
        "--rest-reconcile-seconds", type=float,
        help="cross-check each valid book against a REST snapshot this often (off by default); "
             "a best bid/ask disagreement forces a resync",
    )
    parser.add_argument("--http-timeout-seconds", type=float, default=10.0)
    parser.add_argument("--initial-sync-timeout-seconds", type=float, default=15.0)
    parser.add_argument("--reconnect-min-seconds", type=float, default=1.0)
    parser.add_argument("--reconnect-max-seconds", type=float, default=30.0)
    parser.add_argument("--rotate-seconds", type=float, default=3600.0)
    parser.add_argument("--rotate-bytes", type=int, default=256 * 1024 * 1024)
    parser.add_argument("--max-runtime-seconds", type=float)
    parser.add_argument("--max-events", type=int)
    parser.add_argument("--trade-stale-seconds", type=float, default=30.0)
    parser.add_argument(
        "--no-trades", action="store_true",
        help="disable public trade/LTP capture and LTP OHLC generation",
    )
    parser.add_argument("--udp-group", default="239.255.77.77")
    parser.add_argument("--udp-port", type=int, default=19001)
    parser.add_argument("--udp-interface", default="0.0.0.0")
    parser.add_argument("--udp-ttl", type=int, default=1)
    parser.add_argument("--udp-depth", type=int, default=20)
    parser.add_argument("--udp-max-datagram-bytes", type=int, default=60000)
    parser.add_argument("--monitor-interval-seconds", type=float, default=1.0)
    parser.add_argument("--no-udp", action="store_true")
    parser.add_argument("--no-fsync", action="store_true")
    parser.add_argument(
        "--book-heartbeat-seconds", type=float, default=0.0,
        help="Bybit book connection: send an application ping this often so a quiet book still shows a live stream "
             "(0 = off); the pong counts as a book-stream frame",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Crypto stat-arb platform")
    sub = parser.add_subparsers(dest="command", required=True)
    backtest = sub.add_parser("backtest")
    backtest.add_argument("--config", type=Path, required=True)
    backtest.add_argument("--events", type=Path, required=True)
    backtest.add_argument("--output", type=Path, default=Path("runs/latest"))
    backtest.add_argument(
        "--comparison-report", type=Path, action="append", default=[],
        help="a compare-tardis report for this data; summarised in dataset_manifest.json",
    )
    backtest.add_argument(
        "--allow-rejected-data", metavar="JUSTIFICATION",
        help="exit 0 even when the data-quality gate REJECTS the dataset; the written "
             "justification is recorded in the run (data_quality_override.json)",
    )
    backtest.add_argument(
        "--instrument-status-log", type=Path,
        help="a live-paper session's paper_timestamps.jsonl: replay its recorded "
             "effective-dated instrument/rule changes",
    )
    backtest.add_argument(
        "--derivatives", type=Path,
        help="a recorded derivatives.jsonl (mark/index/funding) replayed with the events",
    )
    backtest.add_argument(
        "--event-timing-log", type=Path,
        help="a live-paper session's paper_timestamps.jsonl: replay each event at its "
             "recorded live processing time instead of an idealized zero-latency clock",
    )
    sdk_backtest = sub.add_parser(
        "sdk-backtest",
        help="run latency-, queue-, and depth-aware cross-venue historical replay",
    )
    sdk_backtest.add_argument("--pair", required=True)
    sdk_backtest.add_argument("--data-root", type=Path, required=True)
    sdk_backtest.add_argument("--start", required=True)
    sdk_backtest.add_argument("--end", required=True)
    sdk_backtest.add_argument(
        "--mode", choices=("taker_taker", "maker_taker"), default="taker_taker"
    )
    sdk_backtest.add_argument(
        "--latency-preset",
        choices=("singapore", "tokyo", "neutral", "colocated_both"),
        default="singapore",
    )
    sdk_backtest.add_argument("--min-edge-bps", type=float, default=1.0)
    sdk_backtest.add_argument("--max-book-age-ms", type=float, default=500.0)
    sdk_backtest.add_argument("--max-touch-age-ms", type=float, default=300.0)
    sdk_backtest.add_argument("--max-walk-bps", type=float, default=2.0)
    sdk_backtest.add_argument("--max-clip-notional", type=float, default=25_000.0)
    sdk_backtest.add_argument("--max-position-base", type=float, default=0.0)
    sdk_backtest.add_argument("--max-events", type=int)
    sdk_backtest.add_argument("--seed", type=int, default=7)
    sdk_backtest.add_argument("--output", type=Path, required=True)
    sdk_backtest.add_argument("--no-deltas", action="store_true")
    sdk_backtest.add_argument("--no-toxic-gate", action="store_true")
    operator_reset = sub.add_parser("operator-reset", help="P10 (owner 3 Dec): ask a running paper/live session (operations.operator_control on) for a reset; writes <run_dir>/control/<stamp>_<action>.json")
    operator_reset.add_argument("action", choices=("reset_kill_switch", "reset_breaker", "reset_unwind_exhausted_alarm", "clear_liquidation_alarm", "activate_kill_switch", "flatten"))
    operator_reset.add_argument("run_dir", type=Path, help="the session's paper output folder (<session_dir>/paper)")
    operator_reset.add_argument("--operator", required=True)
    operator_reset.add_argument("--reason", required=True)
    operator_reset.add_argument("--parent-id", default=None)
    normalize = sub.add_parser("normalize")
    normalize.add_argument("--config", type=Path, required=True)
    normalize.add_argument("--raw", type=Path, required=True)
    normalize.add_argument("--output", type=Path, required=True)
    contract_master = sub.add_parser("contract-master")
    contract_master.add_argument(
        "--output-dir", type=Path, default=Path("data/contract_master")
    )
    contract_master.add_argument("--include-spot", action="store_true")
    contract_master.add_argument("--allow-partial", action="store_true")
    contract_master.add_argument("--timeout-seconds", type=float, default=30)
    contract_master.add_argument("--retries", type=int, default=3)
    raw_capture = sub.add_parser("raw-capture")
    raw_capture.add_argument("--input", type=Path, required=True)
    raw_capture.add_argument("--output-dir", type=Path, default=Path("data/raw"))
    raw_capture.add_argument("--session-id", required=True)
    verify_raw = sub.add_parser("verify-raw")
    verify_raw.add_argument("--raw", type=Path, required=True)
    verify_wire = sub.add_parser("verify-wire")
    verify_wire.add_argument("--wire", type=Path, required=True)
    verify_wire.add_argument("--window", action="store_true", help="the file is an incident window (a cut of a session's wire file): the chain starts at its first record")
    # W2b (owner 17 Nov): an incident window from a recording that already exists (read-only on it), and the diagnostics of one window. No network, no orders.
    incident_cut = sub.add_parser("incident-cut", help="cut a window of an existing recording into an incident directory (part-000001 + incident_manifest.json)")
    incident_cut.add_argument("--session-dir", type=Path, required=True)
    incident_cut.add_argument("--output-dir", type=Path, required=True)
    incident_cut.add_argument("--trigger-ns", type=int, required=True, help="the trigger's receive time in nanoseconds")
    incident_cut.add_argument("--pre-seconds", type=float, default=90.0)
    incident_cut.add_argument("--post-seconds", type=float, default=5.0)
    incident_cut.add_argument("--rule", default="manual")
    incident_cut.add_argument("--detail", default="")
    incident_audit = sub.add_parser("incident-audit", help="the diagnostics of one incident window (manifest, hashes, wire records, trace, books from the seed)")
    incident_audit.add_argument("--incident-dir", type=Path, required=True)
    incident_audit.add_argument("--source-session-dir", type=Path, default=None, help="the recording the window was cut from: the window's book states are compared with it event for event")
    incident_audit.add_argument("--output-dir", type=Path, default=None)
    pipeline_run = sub.add_parser("pipeline-run")
    pipeline_run.add_argument("--config", type=Path, required=True)
    pipeline_run.add_argument("--state-db", type=Path, default=Path("data/pipeline/state.sqlite"))
    pipeline_run.add_argument("--job-id", required=True)
    pipeline_run.add_argument("--partition-id", required=True)
    pipeline_run.add_argument("--raw", type=Path, required=True)
    pipeline_run.add_argument("--output", type=Path, required=True)
    pipeline_run.add_argument("--retries", type=int, default=3)
    pipeline_run.add_argument("--continuous", action="store_true")
    pipeline_run.add_argument("--max-records", type=int)
    pipeline_run.add_argument("--poll-seconds", type=float, default=1.0)
    pipeline_run.add_argument("--max-polls", type=int)
    align_streams = sub.add_parser("align-streams")
    align_streams.add_argument("--config", type=Path, required=True)
    align_streams.add_argument(
        "--input", action="append", required=True, metavar="VENUE=PATH"
    )
    align_streams.add_argument("--output", type=Path, required=True)
    live = sub.add_parser(
        "live-orderbook",
        help="continuously capture and reconstruct public Binance/Bybit order books",
    )
    _add_live_arguments(live)
    live.add_argument(
        "--log-level", choices=("DEBUG", "INFO", "WARNING", "ERROR"), default="INFO"
    )
    paper = sub.add_parser(
        "live-paper",
        help="forward-test the strategy on live public books with simulated or testnet execution",
    )
    _add_live_arguments(paper)
    paper.add_argument(
        "--execution-mode", choices=("internal_paper", "venue_testnet"),
        default="internal_paper",
    )
    paper.add_argument(
        "--status-poll-seconds", type=float, default=60.0,
        help="poll public instrument status/rules; 0 disables",
    )
    paper.add_argument(
        "--maker-dry-run", action="store_true",
        help="run the sim_engine queue-aware maker model on live books and trades",
    )
    paper.add_argument(
        "--queue-sim", action="store_true",
        help="simulated venue = the Python queue simulator (queue v2) behind QueueAwareVenueAdapter, the same rules as the replay (Phase D, D7); "
             "orders stay internal, no venue is contacted for trading",
    )
    paper.add_argument(
        "--strategy-setup", help="`package.module:function`: build the profile's own strategy and queue-simulator settings (needs --queue-sim and --strategy-profile); "
                                 "e.g. new_backtest.session_replay:live_paper_setup",
    )
    paper.add_argument("--strategy-profile", help="the profile name handed to --strategy-setup, e.g. perp_perp_maker_taker_v1_5")
    paper.add_argument("--strategy-set", action="append", default=[], metavar="A.B=VALUE",
                       help="a profile override for a labelled paper case (repeatable; needs --strategy-case; refused with venue_testnet)")
    paper.add_argument("--strategy-case", default=None, help="the case label of a paper run with overrides (recorded in the profile identity)")
    paper.add_argument("--owner-lease", default=None, help="A1 / SDK05 (OFF unless given): a per-ACCOUNT lease file; the session takes the lease before its first order, refuses to start while another live owner holds it, and trips the kill switch if it is lost (one host only)")
    paper.add_argument("--owner-lease-account", default=None, help="with --owner-lease: the account the lease is for (one name per exchange account)")
    paper.add_argument("--restart-ack", default=None, help="venue_testnet only (owner 4 Dec; OFF unless given): a JSON file {\"reference\": who and why, \"orders\": [{\"venue\", \"order_id\"}]} naming testnet drill orders the operator acknowledges; a listed order passes the start-up reconciliation only while the venue shows it closed, and the position check still applies")
    paper.add_argument("--plan-store", default=None, help="venue_testnet only (owner 23 Nov, fix a): the plan store a restarted session reloads; default <output-dir>/plan_store.sqlite (outside the session folder, so a restart with a new --session-id finds it)")
    paper.add_argument(
        "--real-orders-testnet", action="store_true",
        help="owner 21 Nov (item 6 a): arm --execution-mode venue_testnet: the CANDIDATE profile's strategy sends real orders to the venue TESTNETS (no --queue-sim); "
             "needs --strategy-setup, --strategy-profile and --max-runtime-seconds; refused without it. Credentials never come from the command line",
    )
    paper.add_argument("--flatten-lead-seconds", type=float, default=20.0)
    paper.add_argument(
        "--status-only", action="store_true",
        help="apply status changes only, not tick/lot/minimum rule changes",
    )
    paper.add_argument(
        "--log-level", choices=("DEBUG", "INFO", "WARNING", "ERROR"), default="INFO"
    )
    calibrate = sub.add_parser(
        "calibrate-latency", help="fit latency distributions from a live paper/testnet run"
    )
    calibrate.add_argument("--run-dir", type=Path, required=True, nargs="+",
                           help="one or more paper/testnet run dirs (samples are pooled)")
    calibrate.add_argument("--output", type=Path, required=True)
    calibrate.add_argument("--seed", type=int, default=0)
    calibrate.add_argument("--min-samples", type=int, default=30)
    calibrate.add_argument("--preset")
    compare = sub.add_parser(
        "compare-runs", help="compare a replay of the same period against a forward run"
    )
    compare.add_argument("--replay", type=Path, required=True)
    compare.add_argument("--paper", type=Path, required=True)
    compare.add_argument("--output", type=Path, required=True)
    compare.add_argument("--min-opportunities", type=int, default=30)
    history = sub.add_parser(
        "funding-history",
        help="download realised funding (public endpoints) into a rate-records JSONL",
    )
    history.add_argument("--venue", choices=("BINANCE", "BYBIT", "OKX"), required=True)
    history.add_argument("--symbol", required=True, help="venue symbol, e.g. BTCUSDT (OKX: the SWAP instId, e.g. SOL-USDT-SWAP)")
    history.add_argument("--instrument-id", required=True, help="platform instrument id, e.g. BTC-USDT-PERP")
    history.add_argument("--start", required=True, help="ISO time or epoch ms")
    history.add_argument("--end", required=True, help="ISO time or epoch ms")
    history.add_argument("--output", type=Path, required=True)
    history.add_argument("--no-marks", action="store_true", help="Bybit / OKX: skip the mark-price candle lookups")
    history.add_argument("--okx-host", choices=("www.okx.com", "my.okx.com"), default="www.okx.com", help="OKX: the public REST host")
    gate = sub.add_parser(
        "economics-gate",
        help="fail unless a run's economics reconcile (exit 1 on FAIL)",
    )
    gate.add_argument("--run-dir", type=Path, required=True)
    gate.add_argument(
        "--allow-incomplete", action="append", default=[], metavar="REASON=JUSTIFICATION",
        help="accept an INCOMPLETE reason (MISSING_PRICE, FEE_ASSET_UNPRICED, FEE_RULE_FALLBACK, FUNDING_DATA, "
             "BORROW_DATA, TRANSFER_DATA, DATA_QUALITY) with a written justification; listed in the result",
    )
    version_cmd = sub.add_parser("version", help="what is running: code and profile hashes, package version, Python ABI, OS and architecture, dependency versions (SDK03)")
    version_cmd.add_argument("--profile", help="also hash this profile (name or file name under profiles/)")
    sub.add_parser("health", help="local self-checks, no network: Python target, imports, dependencies, config, writable directory (SDK03); exit 1 on FAIL")
    caps = sub.add_parser("capabilities", help="venue/product/adapter capability matrix (REF05)")
    caps.add_argument("--venue", action="append", choices=("BINANCE", "BYBIT"))
    tardis = sub.add_parser(
        "compare-tardis",
        help="offline: compare a recorded capture's books against a Tardis incremental_book_L2 CSV",
    )
    tardis.add_argument("--capture", type=Path, required=True, help="live session directory (part-*/)")
    tardis.add_argument("--venue", choices=("BINANCE", "BYBIT"), required=True)
    tardis.add_argument("--tardis", type=Path, required=True, help="incremental_book_L2 .csv or .csv.gz")
    tardis.add_argument("--symbol", help="Tardis symbol filter, e.g. BTCUSDT")
    tardis.add_argument("--interval-ms", type=int, default=1000)
    tardis.add_argument("--depth", type=int, default=20)
    tardis.add_argument("--output", type=Path, required=True)
    benchmark = sub.add_parser("benchmark", help="MR-14 replay and paper performance baseline")
    benchmark.add_argument("--config", type=Path, required=True)
    benchmark.add_argument("--output", type=Path, required=True)
    benchmark.add_argument("--events", type=Path)
    benchmark.add_argument("--synthetic-count", type=int, default=20_000)
    analyze = sub.add_parser(
        "analyze-session",
        help="audit a live paper session: storage, books, replay, backtest, simulation, dry run",
    )
    analyze.add_argument("--config", type=Path, required=True)
    analyze.add_argument("--session-dir", type=Path, required=True)
    analyze.add_argument("--output", type=Path, required=True)
    analyze.add_argument("--stderr-log", type=Path)
    analyze.add_argument("--no-simulation", action="store_true")
    analyze.add_argument("--min-opportunities", type=int, default=30)
    cycle_report = sub.add_parser(
        "cycle-report", help="consolidated audit report across every watcher cycle"
    )
    cycle_report.add_argument("--root", type=Path, default=Path("runs/paper_watch"))
    book_health = sub.add_parser(
        "book-health", help="daily one-page book-health summary per venue from the recorder's session manifests (report only)"
    )
    book_health.add_argument("--root", type=Path, required=True, help="a recording root; every live_manifest.json (or catalog.json) below it is read")
    book_health.add_argument("--date", default=None, help="UTC date YYYY-MM-DD of the sessions' start (default: every session)")
    book_health.add_argument("--output", type=Path, required=True, help="the folder for BOOK_HEALTH_<date>.md and book_health_<date>.json")
    cycle_reports = sub.add_parser(
        "cycle-reports",
        help="downloadable per-cycle HTML/PDF/CSV reports with the MR-01..MR-14 assessment",
    )
    cycle_reports.add_argument("--root", type=Path, default=Path("runs/paper_watch"))
    cycle_reports.add_argument("--no-pdf", action="store_true")
    simulate = sub.add_parser(
        "simulate-maker", help="replay stored books and trades through sim_engine"
    )
    simulate.add_argument("--config", type=Path, required=True)
    simulate.add_argument("--session-dir", type=Path, required=True)
    simulate.add_argument("--output", type=Path, required=True)
    status = sub.add_parser(
        "instrument-status", help="poll public instrument status/rules once"
    )
    status.add_argument("--config", type=Path, required=True)
    status.add_argument("--venue", action="append", choices=("BINANCE", "BYBIT"))
    log_query = sub.add_parser(
        "log-query", help="query indexed connector and paper-host structured logs"
    )
    log_query.add_argument("--db", type=Path, required=True)
    log_query.add_argument("--correlation-id")
    log_query.add_argument("--source-event-id")
    log_query.add_argument("--feature-state-id")
    log_query.add_argument("--opportunity-id")
    log_query.add_argument("--risk-decision-id")
    log_query.add_argument("--parent-plan-id")
    log_query.add_argument("--child-order-id")
    log_query.add_argument("--request-id")
    log_query.add_argument("--component")
    log_query.add_argument("--level", choices=("DEBUG", "INFO", "WARNING", "ERROR"))
    log_query.add_argument("--event-type")
    log_query.add_argument("--venue")
    log_query.add_argument("--text")
    log_query.add_argument("--limit", type=int, default=1000)
    release = sub.add_parser(
        "paper-release", help="create, approve, deploy, verify or roll back a paper release"
    )
    release_sub = release.add_subparsers(dest="release_command", required=True)
    release_create = release_sub.add_parser("create")
    release_create.add_argument("--registry", type=Path, required=True)
    release_create.add_argument("--strategy-id", required=True)
    release_create.add_argument("--build-version", required=True)
    release_create.add_argument("--environment", required=True)
    release_create.add_argument(
        "--artifact", action="append", required=True,
        metavar="KIND:NAME:VERSION=PATH",
    )
    for command in ("approve", "deploy", "verify"):
        item = release_sub.add_parser(command)
        item.add_argument("--registry", type=Path, required=True)
        item.add_argument("--release-id", required=True)
        if command in {"approve", "deploy"}:
            item.add_argument("--owner", required=True)
    release_rollback = release_sub.add_parser("rollback")
    release_rollback.add_argument("--registry", type=Path, required=True)
    release_rollback.add_argument("--release-id", required=True)
    release_rollback.add_argument("--owner", required=True)
    release_rollback.add_argument("--reason", required=True)
    release_reproduce = release_sub.add_parser("reproduce")
    release_reproduce.add_argument("--registry", type=Path, required=True)
    release_reproduce.add_argument("--release-id", required=True)
    release_reproduce.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "backtest":
        summary = run_backtest(
            args.config, args.events, args.output,
            instrument_status_log=args.instrument_status_log,
            event_timing_log=args.event_timing_log,
            derivatives_log=args.derivatives,
            comparison_reports=args.comparison_report,
        )
        rejected = enforce_data_quality(summary, args.output, args.allow_rejected_data)
        print(json.dumps(summary, indent=2))
        if rejected:
            print(rejected, file=sys.stderr)
            raise SystemExit(1)
    elif args.command == "sdk-backtest":
        result = BacktestAPI(RuntimeMode.BACKTEST).run(AdvancedBacktestSpec(
            pair=args.pair,
            data_root=args.data_root,
            start_date=args.start,
            end_date=args.end,
            execution_mode=args.mode,
            latency_preset=args.latency_preset,
            min_net_edge_bps=args.min_edge_bps,
            max_book_age_ms=args.max_book_age_ms,
            max_touch_age_ms=args.max_touch_age_ms,
            max_walk_bps=args.max_walk_bps,
            max_clip_notional=args.max_clip_notional,
            max_position_base=args.max_position_base,
            max_events=args.max_events,
            seed=args.seed,
            output_dir=args.output,
            include_deltas=not args.no_deltas,
            block_on_toxic=not args.no_toxic_gate,
        ))
        print(json.dumps(result, indent=2, sort_keys=True, default=str))
    elif args.command == "operator-reset":
        from .paper_live import write_operator_request
        path = write_operator_request(args.run_dir, args.action, operator_id=args.operator, reason=args.reason, parent_id=args.parent_id)
        print(json.dumps({"written": str(path), "note": "the session applies it within about a second and renames it .done or .refused with the result"}))
    elif args.command == "normalize":
        print(json.dumps(normalize_raw_file(args.config, args.raw, args.output), indent=2))
    elif args.command == "contract-master":
        print(json.dumps(dump_contract_master(
            args.output_dir,
            include_spot=args.include_spot,
            allow_partial=args.allow_partial,
            client=PublicHttpClient(args.timeout_seconds, args.retries),
        ), indent=2))
    elif args.command == "raw-capture":
        with args.input.open(encoding="utf-8") as handle:
            envelopes = [json.loads(line) for line in handle if line.strip()]
        print(json.dumps(capture_envelopes(
            envelopes, args.output_dir, args.session_id
        ), indent=2))
    elif args.command == "verify-raw":
        print(json.dumps(verify_raw_file(args.raw), indent=2))
    elif args.command == "verify-wire":
        print(json.dumps(verify_wire_file(args.wire, window=args.window), indent=2))
    elif args.command == "incident-cut":
        from .live_feed import cut_recording_window
        manifest = cut_recording_window(args.session_dir, args.output_dir, args.trigger_ns, pre_seconds=args.pre_seconds, post_seconds=args.post_seconds, rule=args.rule, detail=args.detail)
        print(json.dumps({k: manifest[k] for k in ("incident_id", "rule", "completeness", "incomplete_reasons", "window", "frame_counts", "seeds")}, indent=2, default=str))
    elif args.command == "incident-audit":
        from .session_audit import audit_incident
        result = audit_incident(args.incident_dir, args.output_dir, source_session_dir=args.source_session_dir)
        print(json.dumps(result, indent=2, default=str))
        if not result["ok"]:
            raise SystemExit(1)
    elif args.command == "pipeline-run":
        spec = PartitionSpec(args.partition_id, args.raw, args.output)
        with PipelineOrchestrator.for_canonical_pipeline(args.state_db, args.config) as pipeline:
            if args.max_records is not None:
                result = pipeline.run_partition(
                    args.job_id, spec, max_records=args.max_records,
                    complete_on_eof=not args.continuous,
                    job_mode="CONTINUOUS" if args.continuous else "BATCH",
                )
            elif args.continuous:
                result = pipeline.run_continuous(
                    args.job_id,
                    spec,
                    poll_interval_seconds=args.poll_seconds,
                    max_polls=args.max_polls,
                )
            else:
                result = pipeline.run_with_retry(args.job_id, spec, max_retries=args.retries)
        print(json.dumps(result, indent=2))
    elif args.command == "align-streams":
        venue_files = {}
        for value in args.input:
            try:
                venue, path = value.split("=", 1)
            except ValueError as exc:
                raise SystemExit("--input must use VENUE=PATH") from exc
            venue = venue.upper()
            if venue in venue_files:
                raise SystemExit(f"duplicate --input venue: {venue}")
            venue_files[venue] = Path(path)
        print(json.dumps(align_canonical_files(
            args.config, venue_files, args.output
        ), indent=2))
    elif args.command == "live-orderbook":
        logging.basicConfig(
            level=getattr(logging, args.log_level),
            format="%(asctime)s %(levelname)s %(name)s %(message)s",
        )
        _print_live_result(asyncio.run(_run_live_orderbook(args)))
    elif args.command == "live-paper":
        logging.basicConfig(
            level=getattr(logging, args.log_level),
            format="%(asctime)s %(levelname)s %(name)s %(message)s",
        )
        _print_live_result(asyncio.run(_run_live_paper(args)))
    elif args.command == "calibrate-latency":
        print(json.dumps(calibrate_latency(
            args.run_dir, args.output, seed=args.seed,
            min_samples=args.min_samples, preset=args.preset,
        ), indent=2))
    elif args.command == "compare-runs":
        print(json.dumps(compare_runs(
            args.replay, args.paper, args.output,
            min_opportunities=args.min_opportunities,
        ), indent=2))
    elif args.command == "funding-history":
        from .funding_history import fetch_binance, fetch_bybit, fetch_okx, to_ms, urllib_get, write_jsonl

        start, end = to_ms(args.start), to_ms(args.end)
        okx_stats: dict = {}
        if args.venue == "BINANCE":
            records = fetch_binance(args.symbol, args.instrument_id, start, end, http=urllib_get)
        elif args.venue == "OKX":
            records = fetch_okx(args.symbol, args.instrument_id, start, end, http=urllib_get, with_marks=not args.no_marks, stats=okx_stats, api=f"https://{args.okx_host}")
        else:
            records = fetch_bybit(args.symbol, args.instrument_id, start, end, http=urllib_get,
                                  with_marks=not args.no_marks)
        write_jsonl(records, args.output)
        print(json.dumps({"venue": args.venue, "records": len(records),
                          "without_mark": sum(1 for r in records if not r["mark_price"]),
                          **okx_stats, "output": str(args.output)}, indent=2))
    elif args.command == "version":
        from .release import version_info

        print(json.dumps(version_info(args.profile), indent=2))
    elif args.command == "health":
        from .release import health_check

        result = health_check()
        print(json.dumps(result, indent=2))
        if result["status"] != "PASS":
            raise SystemExit(1)
    elif args.command == "capabilities":
        from .capabilities import report as capability_report

        print(json.dumps(capability_report(tuple(args.venue) if args.venue else None), indent=2))
    elif args.command == "compare-tardis":
        from .tardis_compare import compare_with_tardis

        report = compare_with_tardis(args.capture, args.venue, args.tardis, symbol=args.symbol,
                                     interval_ns=args.interval_ms * 1_000_000, depth=args.depth)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
        print(json.dumps({k: report[k] for k in ("venue", "samples", "compared_samples", "mismatch_share",
                                                 "event_counts")}, indent=2))
    elif args.command == "economics-gate":
        allow = {}
        for item in args.allow_incomplete:
            reason, _, why = item.partition("=")
            allow[reason.strip().upper()] = why.strip()
        result = economics_gate(args.run_dir, allow_incomplete=allow)
        print(json.dumps(result, indent=2))
        if result["decision"] != "PASS":
            raise SystemExit(1)
    elif args.command == "benchmark":
        print(json.dumps(run_benchmark(
            args.config, args.output, events_path=args.events,
            synthetic_count=args.synthetic_count,
        ), indent=2))
    elif args.command == "analyze-session":
        audit = audit_session(
            args.config, args.session_dir, args.output, stderr_log=args.stderr_log,
            run_simulation=not args.no_simulation,
            min_opportunities=args.min_opportunities,
        )
        print(json.dumps({
            "overall_status": audit["overall_status"],
            "components": {
                name: row["status"] for name, row in audit["components"].items()
            },
            "issues": len(audit["issues"]),
            "report": str(args.output / "session_audit.json"),
        }, indent=2))
        if args.output.resolve().parent.name == "audits":
            # Watcher layout: refresh the consolidated report for every cycle.
            build_cycle_report(args.output.resolve().parent.parent)
            build_cycle_reports(args.output.resolve().parent.parent)
    elif args.command == "cycle-reports":
        build_cycle_report(args.root)
        result = build_cycle_reports(args.root, pdf=not args.no_pdf)
        print(json.dumps({key: result[key] for key in (
            "cycles", "audited", "output", "bundle", "requirements_rollup",
        )}, indent=2))
    elif args.command == "book-health":
        from .cycle_report import write_book_health
        report = write_book_health(args.root, args.date, args.output)
        print(json.dumps({"date": args.date, "sessions": len(report["sessions"]),
                          "venues": {v: r["status"] for v, r in report["venues"].items()}, "output": str(args.output)}, indent=2))
    elif args.command == "cycle-report":
        report = build_cycle_report(args.root)
        print(json.dumps({
            "totals": report["totals"],
            "report": str(args.root / "AUDIT_REPORT.md"),
        }, indent=2, default=str))
    elif args.command == "simulate-maker":
        parts = sorted(args.session_dir.glob("part-*"))
        print(json.dumps(simulate_recorded_session(
            args.config, [part / "canonical.jsonl" for part in parts],
            [part / "trades.jsonl" for part in parts], args.output,
        ), indent=2))
    elif args.command == "instrument-status":
        cfg, _ = load_config(args.config)
        poller = InstrumentStatusPoller(cfg.instruments, {
            venue: (cfg.instrument_id, cfg.instruments.get(venue, cfg.instrument_id).symbol)
            for venue in (args.venue or cfg.venues)
        })
        fetched = poller.fetch()
        changes = poller.apply(fetched, time.time_ns())
        print(json.dumps({"fetched": fetched, "changes": changes}, indent=2, default=str))
    elif args.command == "log-query":
        if not args.db.exists():
            raise SystemExit(f"structured log database does not exist: {args.db}")
        store = StructuredLogStore(
            args.db.with_suffix(".jsonl"), args.db
        )
        if args.limit < 1 or args.limit > 10_000:
            raise SystemExit("--limit must be between 1 and 10000")
        opportunity_trace_only = args.opportunity_id and not any((
            args.correlation_id, args.source_event_id, args.feature_state_id,
            args.risk_decision_id, args.parent_plan_id, args.child_order_id,
            args.request_id, args.component, args.level, args.event_type,
            args.venue, args.text,
        ))
        if opportunity_trace_only:
            records = store.trace_opportunity(args.opportunity_id)[:args.limit]
        else:
            records = store.query(
                correlation_id=args.correlation_id,
                source_event_id=args.source_event_id,
                feature_state_id=args.feature_state_id,
                opportunity_id=args.opportunity_id,
                risk_decision_id=args.risk_decision_id,
                parent_plan_id=args.parent_plan_id,
                child_order_id=args.child_order_id,
                request_id=args.request_id,
                component=args.component, level=args.level,
                event_type=args.event_type, venue=args.venue,
                text=args.text, limit=args.limit,
            )
        print(json.dumps({"count": len(records), "records": records}, indent=2))
    elif args.command == "paper-release":
        registry = PaperReleaseRegistry(args.registry)
        if args.release_command == "create":
            artifacts = []
            for value in args.artifact:
                try:
                    descriptor, raw_path = value.split("=", 1)
                    raw_kind, name, version = descriptor.split(":", 2)
                    artifacts.append(ArtifactInput(
                        ArtifactKind(raw_kind.upper()), name, version, Path(raw_path)
                    ))
                except (ValueError, TypeError) as exc:
                    raise SystemExit(
                        "--artifact must use KIND:NAME:VERSION=PATH"
                    ) from exc
            result = registry.create(PaperReleaseSpec(
                strategy_id=args.strategy_id,
                build_version=args.build_version,
                environment=args.environment,
                artifacts=tuple(artifacts),
            ))
        elif args.release_command == "approve":
            result = registry.approve(args.release_id, args.owner)
        elif args.release_command == "deploy":
            result = registry.deploy(args.release_id, args.owner)
        elif args.release_command == "rollback":
            result = registry.rollback(args.release_id, args.owner, args.reason)
        elif args.release_command == "verify":
            result = registry.verify(args.release_id)
        else:
            result = registry.reproduce(args.release_id, args.output_dir)
        print(json.dumps(result, indent=2))



if __name__ == "__main__":
    main()
