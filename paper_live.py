"""Live paper / testnet forward test on real public order books.

``LiveOrderBookService`` captures and reconstructs the Binance and Bybit books;
every accepted canonical event is handed to the same ``TradingSession`` used
by the backtest (strategy, RMS, OMS/EMS, latency model). Timers for in-flight
orders run before each book update is applied, and an idle ticker runs them
between updates.

Outputs, under ``<output>/<session>/paper/``:

* ``paper_timestamps.jsonl``      exchange/receive/process timestamps for every
                                  book event (EVENT) and print (TRADE), each idle
                                  ticker run (TICK), and
                                  decision/route timestamps for every
                                  opportunity (calibration input);
* ``canonical_events.jsonl``      the events the session saw, replayable with
                                  ``crypto-stat-arb backtest``;
* ``testnet_order_timestamps.jsonl`` send/response timestamps (testnet only);
* the same summary, TCA, ledger, latency and quality artifacts as a backtest.
"""

from __future__ import annotations

from array import array
import asyncio
from collections import deque
from contextlib import contextmanager, suppress
import hashlib
from dataclasses import asdict, replace as _dc_replace
import gc
import json
import logging
from pathlib import Path
import shutil
import sqlite3
import threading
import time
import weakref
from typing import Any, Callable

from .config import load_config
from .execution import VenueExecutionAdapter
from .fees import verify_account_fee_rates
from .margin import apply_account_tiers, read_account_tiers
from .testnet import verify_accounts_for_start
from .time_integrity import ClockMeasurement, MonotonicSessionClock, probe_server_clock, read_chrony
from .instrument_status import InstrumentStatusPoller
from .live_feed import (
    LiveFeedSettings,
    LiveOrderBookService,
    public_http_get,
    public_websocket_connector,
)
from .models import BookState, MarketEvent, json_default
from .orderbook import OrderBook
from .runner import file_sha256, plan_total, write_session_artifacts
from .session import ExecutionMode, TradingSession


def perpetual_feed_settings(cfg, settings: LiveFeedSettings) -> LiveFeedSettings:
    """A perpetual config runs on linear books with the derivatives stream; spot configs are unchanged.

    Fails closed when a perpetual instrument would be fed spot order books.
    """
    from dataclasses import replace as _replace
    from .funding import is_perpetual

    perpetual = {
        venue for venue in cfg.venues
        if is_perpetual(cfg.instruments.get(venue, cfg.instrument_id).product_type)
    }
    if not perpetual:
        return settings
    markets = {"BINANCE": settings.binance_market, "BYBIT": settings.bybit_market}
    spot_fed = sorted(venue for venue in perpetual if markets.get(venue) != "linear")
    if spot_fed:
        raise ValueError(f"perpetual instruments on {spot_fed} need linear market feeds, not spot books")
    return _replace(settings, derivative_streams_enabled=True)


class LivePaperSession:
    def __init__(
        self,
        config_path: Path,
        output_dir: Path,
        session_id: str,
        settings: LiveFeedSettings | None = None,
        *,
        execution_mode: ExecutionMode = ExecutionMode.INTERNAL_PAPER,
        adapters: dict[str, VenueExecutionAdapter] | None = None,
        websocket_connector=public_websocket_connector,
        http_getter=public_http_get,
        clock_ns: Callable[[], int] = time.time_ns,
        publisher=None,
        status_poller: InstrumentStatusPoller | None = None,
        status_poll_seconds: float = 60.0,
        tick_seconds: float = 0.05,
        max_events_in_memory: int = 2_000_000,
        maker_simulator: Any | None = None,
        flatten_lead_seconds: float = 20.0,
        queue_simulation: dict | None = None,
        session_kwargs: dict | None = None,
        strategy_builder: Callable[["LivePaperSession"], list] | None = None,
        fee_readers: dict[str, Any] | None = None,
        require_account_fees: bool = False,
        journal_stream: bool = True,
        incident_capture: dict | None = None,
        session_limits: dict | None = None,
        clock_source: str | None = None,
        real_order_strategy: bool = False,
        real_order_problems: list | None = None,
        profile_lifecycle: dict | None = None,
        session_writer: Callable[["LivePaperSession"], dict] | None = None,
        plan_store_path: str | Path | None = None,
        private_streams: list | None = None,
        owner_lease: dict | None = None,
        cancel_on_disconnect: dict | None = None,
        order_gateway: bool = False,
        private_first: bool = False,
        hedge_lag_cap: dict | None = None,
        restart_acknowledgement: str | Path | None = None,
        events_from_recording: bool = False,
    ) -> None:
        # Owner 4 Dec (recorder-stall rethink, "fix the event retention first"): with events_from_recording (OFF; the default keeps every delivered MarketEvent in memory, unchanged) the
        # session keeps only each delivered event's row number in the recorder's canonical files (an untracked int array, never scanned by the cyclic GC) and rebuilds the list from
        # those files at the end, for canonical_events.jsonl and the session artifacts. In memory the events grew the GC's gen-2 pauses with the session (25 -> 231 ms in 64 s on the Mac
        # stress harness, up to 2,000,000 events kept): a stall on the trading loop. The recorder writes every applied book event to canonical.jsonl just before the session sees it.
        self.events_from_recording = bool(events_from_recording)
        self.events_missing_from_recording = 0
        self._end_problems: list[dict[str, Any]] = []                      # 2 Jan (F20 repairs): what the end of the session could not read or write
        self._end_large: list[Path] = []                                   # the large files it wrote that a full disk may take back
        self._delivered_rows = array("q")                                  # with the switch: the delivered events' 1-based row numbers across the recorder's canonical.jsonl parts
        # A1 / SDK05 (owner 3 Dec: "Wire the lease"). None (the default): OFF, nothing changes. {"path", "account", "owner_id"?, "lease_seconds"?}: before the first order the
        # session takes resilience.RestartCoordinator's lease on that per-ACCOUNT file (refused -> the session does not start), renews it from the ticker, trips the kill switch
        # (keep_risk_reducing: quotes cancelled, hedges in flight finish) when it is lost or fenced, and releases it at the end. The file fences processes on ONE host only.
        self.owner_lease = dict(owner_lease) if owner_lease else None
        self._lease = None
        self._lease_coordinator = None
        self._next_lease_heartbeat_ns = 0
        # 15 Oct item 1 (owner 3 Dec): cancel on disconnect. None (the default, every profile): OFF, nothing is sent. The validated config.cancel_on_disconnect_from_profile block: before the
        # first order every listed venue is armed (a refusal stops the start); the ticker re-arms every refresh_s; when no re-arm has succeeded for window_s the venue has cancelled our orders
        # by itself, so the kill switch trips once (keep_risk_reducing). A session with no venue adapters (simulated) has nothing to arm: one NOT_APPLICABLE row.
        self.cancel_on_disconnect = dict(cancel_on_disconnect) if cancel_on_disconnect else None
        self.order_gateway = bool(order_gateway) and execution_mode == ExecutionMode.VENUE_TESTNET         # 12 Dec C3 (OFF by default): real adapters only; a simulated venue already answers late
        self.order_gateway_summary: dict | None = None
        self._cod_adapters = adapters if (cancel_on_disconnect and execution_mode != ExecutionMode.INTERNAL_PAPER) else None
        self._cod_last_ok: dict[str, int] = {}
        self._cod_next_ns = 0
        self._cod_tripped: set[str] = set()
        self.cfg, _ = load_config(Path(config_path))
        # Owner 4 Dec (v1_21): the profile's operations.paper_events_from_recording turns the retention switch on too (absent: the argument stands; it never turns it off)
        self.events_from_recording = self.events_from_recording or bool((getattr(self.cfg, "operations", {}) or {}).get("paper_events_from_recording"))
        # Owner 21 Nov (single-candidate order, item 3): the profile's lifecycle, from the strategy setup ({"profile", "lifecycle", "candidate_evidence"}); written into paper_summary.json so a paper run of a
        # non-CANDIDATE profile says so and is never cited as candidate evidence. None (every caller without a profile setup): nothing is written, the summary is unchanged.
        self.profile_lifecycle = profile_lifecycle
        # Owner 21 Nov (item 6 b, guard B): the writer of the session records common to every runtime (session_orders, session_fills, session_signals, session_decision_events, session_pair_economics and
        # a paper session_manifest.json), handed in by the strategy setup like `strategy_builder`, so the core imports no backtester. None (every caller without a profile setup): nothing new is written.
        self.session_writer = session_writer
        settings = settings or LiveFeedSettings(udp_enabled=False)
        settings = perpetual_feed_settings(self.cfg, settings)
        if set(settings.venues) != set(self.cfg.venues):
            raise ValueError("live paper trading requires every configured venue")
        # Owner 13 Nov (edge calibration item 2): a session that trades an account reads that account's own SOLUSDT maker/taker rate on every venue before anything starts and refuses to start if one differs from the rate
        # the profile books (or cannot be read). Real venue adapters are the readers by default; a paper session with credentials passes `fee_readers`; `require_account_fees` (the profile's oms.account_fee_check)
        # makes a missing reader a refusal too. A purely simulated session with none of these has no account to read and starts as before.
        readers = fee_readers if fee_readers is not None else (adapters if (adapters and execution_mode != ExecutionMode.INTERNAL_PAPER) else None)
        self.account_fee_check: list[dict] | None = None
        if require_account_fees or readers is not None or execution_mode != ExecutionMode.INTERNAL_PAPER:       # any mode that sends real orders reads the account's fees: no fallback to assumed fees
            self.account_fee_check = verify_account_fee_rates(self.cfg.instruments.fee_schedule, self.cfg.instrument_id, readers or {})
        # Owner 16 Nov (Order 3): the start-up checks of the session limits. Any mode that sends real orders (or has account readers) READS the account before anything starts and refuses to start when the
        # account is not as the profile expects (A8: one-way mode, margin mode, leverage, reduce-only accepted) or its own risk tiers cannot be read (A6: they replace the ASSUMED margin tiers); a real-order
        # session with a clock-offset gate (A3) refuses to start without a clock source. A purely simulated session with no account and no readers has nothing to read and starts as before (the checks are not run, and say so).
        if session_limits is None:
            session_limits = (session_kwargs or {}).get("session_limits")     # W2b: the profile setup carries the limits in the session arguments; the paper session's own start-up steps (arrival stamps, account checks) read the same block
        self.session_limits = session_limits
        if session_limits is not None and session_limits.get("feed_arrival_stamp"):
            settings = _dc_replace(settings, arrival_stamp=True)          # owner 17 Nov (A9 fix b): book frames stamped at arrival
        if session_limits is not None and session_limits.get("trade_arrival_stamp"):
            settings = _dc_replace(settings, trade_arrival_stamp=True)    # owner 22 Nov (A1 follow-up): trade frames stamped at arrival too, observe-only
        if session_limits is not None and session_limits.get("arrival_buffer_frames"):
            settings = _dc_replace(settings, arrival_buffer_frames=session_limits["arrival_buffer_frames"])      # owner 12 Dec: the hard limit of the arrival queues
        if incident_capture is not None:
            settings = _dc_replace(settings, incident_capture=incident_capture)      # W2b: the profile's incident_capture block (None, the default: nothing is built)
        if (session_kwargs or {}).get("feed_health") and (session_kwargs or {})["feed_health"].get("recorder_health_block"):
            settings = _dc_replace(settings, feed_health_block=True)      # W1: the recorder's part manifests carry the feed-health block
        for _key in ("recorder_close_worker", "recorder_io_thread"):       # owner 4 Dec (recorder stall): the profile's feed_health switch turns the recorder's setting on (absent: the caller's setting stands)
            if ((session_kwargs or {}).get("feed_health") or {}).get(_key):
                settings = _dc_replace(settings, **{_key: True})
        self.account_checks: dict[str, Any] = {}
        co = (session_limits or {}).get("clock_offset") or {}
        self.clock_source = clock_source or co.get("source")           # Phase 2 F03 a: the profile's source ("chrony" in v1_17) unless the caller names one
        clock_source = self.clock_source
        self.chrony_every_ns = int(float(co.get("chrony_every_s", 60.0)) * 1e9)     # ASSUMED: chrony read every 60 s (a local read, no network)
        self.session_clock: MonotonicSessionClock | None = None
        if co.get("monotonic_clock") is not None and clock_ns is time.time_ns:
            # Phase 2 F03 b: intervals and deadlines on the monotonic clock (anchored once to the wall clock); an injected clock (tests) is left as it is
            self.session_clock = MonotonicSessionClock(step_threshold_ns=int(co["monotonic_clock"]["step_threshold_ms"] * 1e6))
            clock_ns = self.session_clock
        if session_limits is not None:
            real = readers is not None or execution_mode != ExecutionMode.INTERNAL_PAPER
            va = session_limits.get("verify_account")
            if va is not None and va.get("enabled") and real:
                self.account_checks["verify_account"] = verify_accounts_for_start(readers or {}, tuple(self.cfg.venues), self.cfg.instrument_id, margin_mode=va.get("margin_mode"), leverage=va.get("leverage"))
            if session_limits.get("tier_table") == "read_at_start" and real:
                tiers = read_account_tiers(readers or {}, tuple(self.cfg.venues), self.cfg.instrument_id)
                if self.cfg.margin is not None and self.cfg.margin.configured:
                    self.cfg = _dc_replace(self.cfg, margin=apply_account_tiers(self.cfg.margin, tiers, self.cfg.instrument_id))
                self.account_checks["tier_table"] = {v: {"source": t.source, "tiers": len(t.tiers), "last_max_notional": str(t.tiers[-1].max_notional)} for v, t in tiers.items()}
            if session_limits.get("account_tier_check") and real:
                # F07 (owner 20 Nov): read each account's EFFECTIVE rules (risk id, tier limit, leverage, margin mode, rates; UNKNOWN never defaulted) and refuse to start unless they match the tier table the
                # margin engine now uses at the session's hard cap. Kept apart from the fee snapshot.
                from .margin import check_account_tier, with_account_leverage
                rules, problems = {}, []
                from decimal import Decimal
                cap = Decimal(str(self.cfg.risk_limits.max_position_base))
                for venue in self.cfg.venues:
                    reader = (readers or {}).get(venue)
                    if reader is None or not hasattr(reader, "account_rules"):
                        problems.append(f"{venue}: no account rules reader")
                        continue
                    try:
                        rules[venue] = reader.account_rules(self.cfg.instrument_id)
                    except Exception as exc:
                        problems.append(f"{venue}: the account rules could not be read ({type(exc).__name__}: {exc})")
                        continue
                    schedule = self.cfg.margin.venues[venue].tiers.get(self.cfg.instrument_id) if self.cfg.margin is not None and venue in self.cfg.margin.venues else None
                    if schedule is not None and schedule.source.startswith("ACCOUNT_READ"):
                        # the account's own tiers were read (A6): the engine reserves at the ACCOUNT leverage, as the venue does
                        schedule = with_account_leverage(schedule, rules[venue])
                        venues = dict(self.cfg.margin.venues)
                        venues[venue] = _dc_replace(venues[venue], tiers={**venues[venue].tiers, self.cfg.instrument_id: schedule})
                        self.cfg = _dc_replace(self.cfg, margin=_dc_replace(self.cfg.margin, venues=venues))
                    problems += check_account_tier(rules[venue], schedule, cap)
                self.account_checks["account_rules"] = {v: {k: r[k] for k in r if k != "mark_price"} for v, r in rules.items()}
                if problems:
                    raise ValueError("the account's effective risk tier does not match the margin engine's tier table: " + "; ".join(problems))
            if session_limits.get("clock_offset") is not None and real and clock_source is None:
                raise ValueError("a session that sends real orders needs a clock source for the clock-offset gate (clock_source 'server_time' or 'chrony'); it refuses to start without one")
        self.clock_ns = clock_ns
        self.service = LiveOrderBookService(
            Path(config_path), Path(output_dir), session_id, settings,
            websocket_connector=websocket_connector, http_getter=http_getter,
            clock_ns=clock_ns, cancel_callback=self._cancel,
            venue_control_callback=self._venue_control, publisher=publisher,
            event_listener=self._on_event, pre_event_listener=self._before_event,
            trade_listener=self._on_trade,
            derivative_listener=self._on_derivative,
            **({"min_valid_books": 2} if (session_kwargs or {}).get("book_gate_rule") == "valid_pair" else {}),      # owner 6 Dec (EMS order step 1): the gate paper acts on takes the rule
        )
        books: dict[tuple[str, str], OrderBook] = {
            (venue, self.cfg.instrument_id): book
            for venue, book in self.service.books.items()
        }
        # Phase D, D7b: the simulated venue behind paper trading is the Python queue simulator (queue v2) through `QueueAwareVenueAdapter`, fed per event by the shared `SimulatedVenueFeeder`; the C++
        # `maker_simulator` stays a separate, older evidence tool until the D7c comparison is reported. `queue_simulation` = {} turns it on with the executor's defaults, or holds `MakerConfig` overrides.
        self.feeder = None
        if queue_simulation is not None:
            if adapters is not None or execution_mode != ExecutionMode.INTERNAL_PAPER:
                raise ValueError("queue_simulation replaces the simulated venue adapters: INTERNAL_PAPER only, with no adapters supplied")
            from .simulation.queue_adapter import SimulatedVenueFeeder, build_queue_simulation
            adapters, self._views, self._states, self.queue_executor = build_queue_simulation(self.cfg, queue_simulation)
        kwargs = dict(session_kwargs or {})
        # Owner 23 Nov (fix a): a session that sends real orders (venue_testnet with venue adapters) keeps its plans in a plan store OUTSIDE the session folder (the recorder refuses an existing session
        # folder, so a restart uses a new session id): <output root>/plan_store.sqlite by default, or plan_store_path. A restarted session reloads the killed one's open plans, and its restart gate stays
        # closed until reconcile_account_after_restart has put the venues' own accounts through the OMS (see _reconcile_after_restart). Every other mode builds nothing here: unchanged.
        self.restart_reconcile = execution_mode == ExecutionMode.VENUE_TESTNET and adapters is not None
        self.restart_report: dict | None = None
        # Owner 23 Nov (fix b): the graceful stop of a session that sends real orders (a signal, or the run-length bound): flatten as before, cancel every resting post-only quote, drain for at most
        # flatten_lead_seconds while the OMS keeps querying, then stop and read each venue's open orders. A second signal stops at once. Every other mode keeps the old stop (unchanged).
        self.graceful_stop = self.restart_reconcile
        self._shutdown: dict | None = None
        self.plan_store_path: str | None = None
        self._restart_venues = dict(adapters) if self.restart_reconcile else {}
        if self.restart_reconcile:
            from .plan_store import ParentPlanStore
            store_path = Path(plan_store_path) if plan_store_path is not None else self.service.recorder.session_dir.parent / "plan_store.sqlite"
            kwargs.setdefault("plan_store", ParentPlanStore(store_path))
            self.plan_store_path = str(store_path)
        if session_limits is not None:
            kwargs.setdefault("session_limits", session_limits)
        self.session = TradingSession(
            self.cfg, execution_mode=execution_mode, live_data=True,
            adapters=adapters, books=books, clock_ns=clock_ns, **kwargs,
        )
        if self.account_checks.get("verify_account"):
            self.session.account_facts = {row["venue"]: dict(row) for row in self.account_checks["verify_account"]}      # Step 1b (sor.route_checks): the verified account rows for the route checks
        if (getattr(self.cfg, "sor", None) or {}).get("parent") and readers is not None:
            self.session.account_tier_readers = readers                 # SOR part 4: the parent re-reads the leverage brackets through the accounts before it is admitted
        if self.service.recorder.io_thread:
            self.session.recorder_lag_hold = self.service.recorder.io_backlogged      # RECORDER I/O THREAD (switch recorder_io_thread): writer lag over the soft bound holds new quotes
        if self.restart_reconcile:
            self.session.oms.hold_new_risk_until_restart_reconciled()      # owner 23 Nov (fix a): closed before the feed starts; opened only by the reconciliation
        # Owner 4 Dec: the operator's acknowledgement of named testnet drill orders (OMS.acknowledge_restart_orders). None (the default): OFF. A JSON file {"reference": "who and why",
        # "orders": [{"venue": ..., "order_id": ...}, ...]}; VENUE_TESTNET sessions only (refused otherwise, so never on mainnet). The summary keeps its sha256 and counts only.
        self.restart_acknowledgement: dict | None = None
        if restart_acknowledgement is not None:
            if not self.restart_reconcile:
                raise ValueError("restart_acknowledgement is for a VENUE_TESTNET session with venue adapters only (it acknowledges testnet drill orders)")
            raw = Path(restart_acknowledgement).read_bytes()
            body = json.loads(raw)
            rows = [(str(r["venue"]), str(r["order_id"])) for r in body.get("orders", [])]
            self.session.oms.acknowledge_restart_orders(rows, str(body.get("reference", "")))
            self.restart_acknowledgement = {"path": str(restart_acknowledgement), "sha256": hashlib.sha256(raw).hexdigest(), "orders": len(set(rows)), "reference": str(body.get("reference", "")).strip()}
        # Owner 23 Nov (private streams, private_stream.py): OFF unless clients are handed in (None: nothing is built, every output unchanged). Real orders only. Messages are held until the restart
        # reconciliation has run (an order the reconciliation adopts must exist before its stream message is applied).
        self.private_streams = list(private_streams or [])
        if self.private_streams:
            if execution_mode != ExecutionMode.VENUE_TESTNET or adapters is None:
                raise ValueError("private order streams need a VENUE_TESTNET session with venue adapters")
            from .private_stream import PrivateStreamRouter
            from .testnet import private_stream_router_options
            stream_venues = tuple(c.venue for c in self.private_streams)
            forward = bool((getattr(self.cfg, "sor", None) or {}).get("private_account_events"))         # SOR part 6 (OFF when absent)
            for c in self.private_streams:
                c.forward_account = forward
            router = PrivateStreamRouter(self.session.oms, stream_venues, forward_account=forward,
                                         **private_stream_router_options(adapters, stream_venues, okx_postonly_cancel_source=getattr(self.cfg, "okx_postonly_cancel_source", False)))      # K3B phase 2 step 6 (C13): OKX's contract values
            router.hold = self.restart_reconcile
            self.session.attach_private_stream(router)
        if queue_simulation is not None:
            # exchange-time eligibility stays off (ets None) until a measured host-clock offset exists (D7d); the venue names are the feed's own, so the name map is the identity
            self.feeder = SimulatedVenueFeeder(self.session, {v: v for v in self.cfg.venues}, self._views, self._states, adapters, ets_of=lambda ns: None)
        self.real_order_views = False
        if getattr(self.cfg, "depth_quality", False) and getattr(self, "_states", None):      # Part 3 item 2 (owner 2 Dec): the feed gap hook, as the replay wires it
            self.session.attach_depth_quality(self._states)
        if strategy_builder is not None:
            # Phase D, D7d (owner 9 Nov): the strategy of the profile (ArbSessionStrategy for v1_5), built by a caller-supplied builder that reads this session's own ledger, OMS, views and states: the same
            # strategy object the replay runs, in place of the default spread strategy. The core never imports the builder's package: it is handed in by name (cli `--strategy-setup`).
            if self.feeder is None:
                # (c), owner 17 Nov (out/integration/designs/C_real_order_session_design.md): with venue adapters the strategy's views come from the LIVE feed, through the same view builder the
                # simulated venue uses, and no simulated venue exists (the queue simulator's books stay replay and simulated-paper only). Real orders stay OFF: this needs an explicit flag that
                # nothing sets yet (the CLI refuses venue_testnet), and a profile that meets every real-order requirement.
                if adapters is None or execution_mode == ExecutionMode.INTERNAL_PAPER:
                    raise ValueError("a strategy builder needs queue_simulation (simulated paper) or venue adapters (a real-order session): it reads float views and venue states")
                if not real_order_strategy:
                    raise ValueError("a real-order strategy session is not enabled (real_order_strategy=False): see out/integration/designs/C_real_order_session_design.md; it is turned on with the testnet drill")
                if real_order_problems:
                    raise ValueError("the profile does not meet the real-order requirements: " + "; ".join(real_order_problems))
                from .simulation.queue_adapter import SimulatedVenueFeeder, build_live_views
                self._views, self._states = build_live_views(self.cfg)
                if getattr(self.cfg, "depth_quality", False):
                    self.session.attach_depth_quality(self._states)
                self.feeder = SimulatedVenueFeeder(self.session, {v: v for v in self.cfg.venues}, self._views, self._states, {}, ets_of=lambda ns: None)
                self.real_order_views = True
            built = list(strategy_builder(self))
            if not built:
                raise ValueError("the strategy builder returned no strategy")
            self.session.strategies[:] = built
            self.session.strategy = built[0]
        self.output_dir = self.service.recorder.session_dir / "paper"
        # P10 fixes 1, 2, 4 (owner 3 Dec; the profile's operations block, every key OFF): outbound alerts, the operator control path, the session state in the live 1 s monitor
        ops = dict(getattr(self.cfg, "operations", {}) or {})
        from .alerting import outbound_alerts
        self.outbound_alerts = outbound_alerts(ops, self.output_dir)
        if self.outbound_alerts is not None:
            self.session.ledger.extra_event_listeners.append(self.outbound_alerts.on_ledger_event)
        self.operator_control = bool(ops.get("operator_control"))
        self.operator_results: list[dict[str, Any]] = []
        self._operator_next_poll_ns = 0
        if ops.get("disk_space"):                                            # 23 Dec F5 (OFF): here and not in the config, so a replay never decides on this machine's free space
            space = {k: float(v) for k, v in ops["disk_space"].items()}
            if set(space) != {"warn_mb", "hold_mb", "every_s"} or not (space["warn_mb"] > space["hold_mb"] >= 0 and space["every_s"] > 0):
                raise ValueError("operations.disk_space needs exactly warn_mb > hold_mb >= 0 and every_s > 0")
            self.session.oms.disk_space = space
        if ops.get("monitor_session_state"):
            self.service.monitor_state_provider = self.session.monitor_state
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.session.timestamp_sink = self._write_row
        self.session.feed_lag_provider = self.service.book_feed_lag            # C1 (12 Dec): read only by operations.hedge_contention_record, the own_lag actions on the hedge venue and oms.hedge_lag_cap
        self.service.private_first = bool(private_first)                     # 12 Dec C4a (OFF by default)
        if hedge_lag_cap is not None:                                         # 12 Dec C4b (OFF by default)
            if not self.service.settings.arrival_stamp:
                raise ValueError("oms.hedge_lag_cap needs arrival stamps (settings.arrival_stamp): without them the book's lag cannot be read")
            self.session.oms.hedge_lag_cap, self.session.oms.hedge_book_refresh = hedge_lag_cap, self.service.apply_queued_book_frames
        self.session.loop_block_hook = self.service.note_loop_block            # C2: called only with one of those switches on
        if self.session._own_lag_hedge is not None and not settings.arrival_stamp:
            raise ValueError("feed_health.actions.own_lag on the hedge venue's lag needs oms.session_limits.feed_arrival_stamp: without it the lag of the venue's book cannot be read")
        self.session.wire_request_hook()                                      # after oms.hedge_lag_cap is set
        self.settings = settings
        self._open_journals(journal_stream)
        self._guard_the_disk()
        self.events: list[MarketEvent] = []
        self.dropped_from_memory = 0
        self.max_events_in_memory = max_events_in_memory
        self.status_poller = status_poller
        self.status_poll_ns = int(status_poll_seconds * 1_000_000_000)
        self._next_status_poll_ns = 0
        self._next_clock_probe_ns = 0
        self._next_chrony_ns = 0
        self.clock_cross_check_alarm = False
        if self.session.clock_gate is not None and self.session_clock is not None:
            self.session.clock_gate.session_gap_of = self.session_clock.gap_ns
        self.tick_seconds = tick_seconds
        self.started_ts_ns: int | None = None
        self.settings = settings
        self.maker_simulator = maker_simulator
        self.flatten_lead_ns = int(flatten_lead_seconds * 1_000_000_000)
        self.flatten_started = False

    def _write_row(self, row: dict[str, Any]) -> None:
        market = row.get("record_type") in ("EVENT", "TRADE", "TICK")
        if market and self._file_down is not None and len(self._stamp_lines) >= self.STAMP_ROWS_KEPT:
            self._stamps_dropped += 1                     # 31 Dec (order F17): a long outage must not fill the memory with market rows; the count is in the alarm's end and the journal manifest
            return
        line = json.dumps(row, sort_keys=True, default=json_default) + "\n"
        with self._files_lock:
            self._stamp_lines.append(line)
        if not market:
            self._stamps_to_file()                        # a decision, a status change, a failed probe: on disk (OS) at once. EVENT rows (one per market frame) follow the recorder's bounded flush
            self._journal_sync()
        else:
            self._event_rows_unflushed += 1
            if self._event_rows_unflushed >= self.settings.recorder_flush_writes or time.monotonic_ns() - self._journal_fsync_mono_ns >= self._journal_interval_ns:
                self._stamps_to_file()
                self._event_rows_unflushed = 0
                self._journal_sync()

    # ---- W2a (owner 17 Nov; audit A2 2.1): the session's own journals on disk AS THEY HAPPEN, so a killed process leaves every decision, order and intent row up to the kill.
    # DURABILITY POLICY, stated separately for the two kinds of file:
    #   recorder files (wire, raw, canonical, trace, trades; one or more rows per market frame): the A9 bounded flush: every `recorder_flush_writes` write calls or `recorder_flush_interval_seconds`,
    #     the monitor tick for a quiet feed, always at part close and shutdown. A hard kill can lose that window of the newest FRAMES.
    #   journals (ledger_stream.jsonl = every ledger event, orders and fills included; session_intent_journal.jsonl; the non-EVENT rows of paper_timestamps.jsonl): appended and FLUSHED PER RECORD
    #     (they are few: one per decision, order update or fill), so a hard kill of the process loses none of them. The EVENT rows of paper_timestamps.jsonl (one per market frame) follow the recorder's bound.
    #   fsync (power loss, not process death): only with `durable`, and for the journals at the same bounded interval, never per record (a per-record fsync costs milliseconds on this Mac).
    # `journal_manifest.json` is written at start with sealed false and rewritten at the normal end with sealed true and the counts: a recording whose manifest says sealed false was killed.
    # 31 Dec (order F17): a write that fails (a full or broken disk) no longer comes out of whatever was being done, above all not out of the handling of a fill. The row stays in _waiting_rows and goes to
    # the file later, in order and whole (half a row is cut off first); the alarm is raised, no new risk is taken, and hedges, unwinds and cancels don't wait for these files. No switch (owner, 31 Dec).
    FILE_RETRY_NS = 100_000_000
    DISK_RESERVE_MB = 50.0                              # ASSUMED
    SAVE_BLOCKED_S = 1.0                                # ASSUMED (F17d): a save that took longer raises an alarm afterwards; one that never returns can't
    STAMP_ROWS_KEPT = 50_000                            # ASSUMED

    def _open_journals(self, enabled: bool) -> None:
        self._files_lock = threading.RLock()             # the cancel-on-disconnect heartbeat writes its rows (and a kill switch) from a worker thread; again from inside: a failure records a ledger row
        self._file_down: dict[str, Any] | None = None
        self._files_open = False                         # until then (a start) a failed write is raised, as before
        self._file_at: dict[str, int] = {}               # the length of each file up to its last whole row
        self._stamp_lines: list[str] = []
        self._stamps_dropped = 0
        self._recording_lost: dict[str, Any] | None = None
        self._blocked_saves: list[tuple[str, int]] = []
        self._gc_ns = self._gc_began_ns = 0
        self._timestamps = self._new_file("timestamps", "paper_timestamps.jsonl")
        self._event_rows_unflushed = 0
        self._journal_fsync_mono_ns = time.monotonic_ns()
        self._journal_interval_ns = int(self.settings.recorder_flush_interval_seconds * 1_000_000_000)
        self._journal_counts = {"ledger_events": 0, "intent_records": 0}
        self.journal_max_lag_ns = 0
        self._ledger_stream = self._intent_stream = None
        self._waiting_rows: deque[tuple[str, dict[str, Any]]] = deque()      # empty but for a moment, or while a report with a fill is handled (_hold_rows)
        self._rows_held = False
        self.journal_stream = enabled
        incidents = getattr(self.service, "incidents", None)
        if incidents is not None:                             # W2b: a ledger event can raise an incident, and the window's journal rows are cut with the recording
            incidents.extra_flush = self._flush_for_incident
            incidents.extra_files = lambda: {name: self.output_dir / name for name in ("paper_timestamps.jsonl", "ledger_stream.jsonl", "session_intent_journal.jsonl")}
            if incidents.policy.get("risk_state"):            # user 7 Dec (incident_capture.risk_state, OFF by default): the ring also keeps the session's risk state at each mark and trigger
                incidents.risk_state = self.session.incident_risk_state
        if not enabled:
            if incidents is not None:
                self.session.ledger.event_sink = incidents.on_ledger_event
            self._files_open = True
            return
        self._ledger_stream = self._new_file("ledger_events", "ledger_stream.jsonl")
        for row in self.session.ledger.events:                # what the session recorded while it was built (opening balances)
            self._ledger_row(row)
        self.session.ledger.event_sink = self._ledger_row
        if self.session.intent_observer is not None:
            self._intent_stream = self._new_file("intent_records", "session_intent_journal.jsonl")
            self.session.intent_observer.layer.journal.sink = self._intent_row
        if self.session.oms.residual_policy.hedge_records_after_send:
            self.session.oms.hold_rows = self._hold_rows
        self._write_journal_manifest(sealed=False)
        self._files_open = True

    def _new_file(self, kind: str, name: str) -> Any:
        self._file_at[kind] = 0
        return (self.output_dir / name).open("wb", buffering=0)           # no buffer: what a failed write left behind is known

    def _stamps_to_file(self) -> None:
        with self._files_lock:
            if self._stamp_lines and self._file_down is None:             # in an outage they stay together here, and go out with the first try that works
                self._waiting_rows.append(("timestamps", "".join(self._stamp_lines).encode("utf-8")))
                self._stamp_lines.clear()
            self._write_waiting_rows()

    def _ledger_row(self, row: dict[str, Any]) -> None:
        self._row_to_file("ledger_events", row)
        if self.service.incidents is not None:
            self.service.incidents.on_ledger_event(row)
        self._journal_sync()

    def _intent_row(self, row: dict[str, Any]) -> None:
        self._row_to_file("intent_records", row)
        self._journal_sync()

    def _row_to_file(self, kind: str, row: dict[str, Any]) -> None:
        self._waiting_rows.append((kind, row if self._file_down is None else self._row_bytes(kind, row)))
        if not self._rows_held:
            self._write_waiting_rows()

    @staticmethod
    def _row_bytes(kind: str, row: dict[str, Any] | bytes) -> bytes:
        return row if isinstance(row, bytes) else (json.dumps(row, sort_keys=True, default=json_default if kind == "ledger_events" else str) + "\n").encode("utf-8")

    def _write_waiting_rows(self, retry: bool = False) -> bool:
        """Append, row by row, in the order they were made. More than one only after a hold (31 Dec, oms.hedge_records_after_send) or an outage. False: rows are left."""
        with self._files_lock:
            return self._write_in_order(retry)

    def _write_in_order(self, retry: bool) -> bool:
        if self._file_down is not None and not retry:
            return False
        while self._waiting_rows:
            kind, row = self._waiting_rows[0]
            try:
                with self._save_timer("session files"):
                    self._append(kind, self._row_bytes(kind, row))
            except OSError as exc:
                self._file_failed(exc)
                return False
            self._waiting_rows.popleft()                          # only now
            if kind == "timestamps":
                continue
            self._journal_counts[kind] += 1
            ts = row.get("ts_ns") if kind == "ledger_events" and isinstance(row, dict) else None
            if isinstance(ts, int) and ts > 10 ** 18:             # a wall-clock stamp: how long after the event the row reached the file
                self.journal_max_lag_ns = max(self.journal_max_lag_ns, self.clock_ns() - ts)
        return True

    def _append(self, kind: str, data: bytes) -> None:
        stream, at = {"ledger_events": self._ledger_stream, "intent_records": self._intent_stream, "timestamps": self._timestamps}[kind], self._file_at[kind]

        def cut() -> None:
            stream.truncate(at)
            stream.seek(at)
        if self._file_down is not None:
            cut()
        try:
            left = memoryview(data)
            while left:
                left = left[stream.write(left):]                  # a full disk may take a part of it first
        except OSError:
            with suppress(OSError):
                cut()                                             # a process that is killed now leaves whole rows; tried again before the next write
            raise
        self._file_at[kind] = at + len(data)

    def _file_failed(self, exc: OSError) -> None:
        if not self._files_open:
            raise exc
        with self._files_lock:
            oms, now, first = self.session.oms, self.clock_ns(), self._file_down is None
            if first:
                self._file_down = {"since_ns": now, "tried_ns": now, "alarm_ns": now, "reason": f"{type(exc).__name__}: {exc}"}
                oms.file_holds["ledger_file_failed"] = False
            room = oms.disk_full(exc, now)
            if first:
                self.session.ledger.record("LEDGER_FILE_FAILED", now, reason=self._file_down["reason"], rows_waiting=len(self._waiting_rows),
                                           note="the session's own files: the rows wait in memory and a kill now loses them; hedges go on, no new risk")
            if room:
                self._retry_files(now)

    def _retry_files(self, now: int) -> None:
        with self._files_lock:
            self._file_down["tried_ns"] = now
            if not self._write_waiting_rows(retry=True) or (self.settings.durable and not self._sync_files()):      # a broken disk may take a row and fail only at the sync
                return
            down, self._file_down = self._file_down, None
            self.session.oms.file_holds.pop("ledger_file_failed", None)
        self._stamps_to_file()
        self.session.ledger.record("LEDGER_FILE_RECOVERED", now, outage_ms=(now - down["since_ns"]) / 1e6, market_rows_dropped=self._stamps_dropped)

    def _files_step(self, now: int, at_end: bool = False) -> None:
        """31 Dec (order F17), from the ticker: the rows that wait, the alarms, the stop after a lost recording."""
        ledger = self.session.ledger
        blocked, self._blocked_saves = self._blocked_saves, []
        for what, took_ns in blocked:
            ledger.record("SAVE_BLOCKED", now, what=what, blocked_ms=took_ns / 1e6, limit_ms=self.SAVE_BLOCKED_S * 1e3, note="everything waited for this save, hedges included")
        repeat = self.session.oms.JOURNAL_ALARM_REPEAT_NS
        with self._files_lock:
            if self._file_down is not None and now - self._file_down["tried_ns"] >= self.FILE_RETRY_NS:
                self._retry_files(now)
            if self._file_down is not None and now - self._file_down["alarm_ns"] >= repeat:
                self._file_down["alarm_ns"] = now
                ledger.record("LEDGER_FILE_FAILED", now, reason=self._file_down["reason"], rows_waiting=len(self._waiting_rows), outage_ms=(now - self._file_down["since_ns"]) / 1e6)
        if at_end:
            return
        if "disk_reserve_used" in self.session.oms.file_holds and self._recording_lost is None:
            self.service._recorder_thread_failed("the disk is full: the space kept for open fills is used, and the recording would fill it")
        if self._recording_lost is not None:
            if not self._recording_lost["cancelled"]:
                self._recording_lost["cancelled"] = True
                self.session.oms.cancel_quotes_for_shutdown("recording_lost", now)
            if now - self._recording_lost["alarm_ns"] >= repeat:
                self._recording_lost["alarm_ns"] = now
                ledger.record("RECORDING_FAILED", now, reason=self._recording_lost["reason"], note="something is still open: the session goes on without a recording")
            self.service.stop_when_closed()

    def _on_recording_lost(self, reason: str) -> None:
        """The recorder failed while something is open (LiveOrderBookService.something_open): no new order of any kind but what closes it; the ticker cancels the quotes and stops the session when nothing is left."""
        now = self.clock_ns()
        self._recording_lost = {"reason": reason, "alarm_ns": now, "cancelled": False}
        self.session.oms.file_holds["recording_failed"] = True
        self.session.ledger.record("RECORDING_FAILED", now, reason=reason, note="the session stops; with a fill unhedged or an order out it first goes on, without a recording, until that is closed")

    @contextmanager
    def _save_timer(self, what: str):
        began, cleaning = time.monotonic_ns(), self._gc_ns
        try:
            yield
        finally:
            took = time.monotonic_ns() - began - (self._gc_ns - cleaning)      # without Python's memory clean-ups: they are another fault (F14)
            if took > self.SAVE_BLOCKED_S * 1e9:
                self._blocked_saves.append((what, took))

    def _gc_timer(self, phase: str, info: dict[str, Any]) -> None:
        if phase == "start":
            self._gc_began_ns = time.monotonic_ns()
        elif self._gc_began_ns:
            self._gc_ns += time.monotonic_ns() - self._gc_began_ns
            self._gc_began_ns = 0

    def _guard_the_disk(self) -> None:
        """31 Dec (order F17), once the session is built: the space kept for open fills, the timers, and what the feed asks when its recording fails."""
        oms, me = self.session.oms, weakref.ref(self)

        def clean_up(phase, info):
            paper = me()
            if paper is None:
                with suppress(ValueError):
                    gc.callbacks.remove(clean_up)
            else:
                paper._gc_timer(phase, info)
        self._gc_hook = clean_up
        gc.callbacks.append(clean_up)
        if oms.plan_store is not None:
            oms.plan_store.save_timer = self._save_timer
            if not oms.plan_store.make_reserve(self.DISK_RESERVE_MB):
                oms.file_holds["disk_reserve_missing"] = False
                self.session.ledger.record("DISK_RESERVE_MISSING", self.clock_ns(), reserve_mb=self.DISK_RESERVE_MB, note="the disk has no room for the space kept for open fills: no new risk in this session")
        self.service.save_timer = self._save_timer
        self.service.something_open = lambda: oms.work_open(self.clock_ns())
        self.service.on_recording_lost = self._on_recording_lost

    def _hold_rows(self, on: bool) -> None:
        """31 Dec (oms.hedge_records_after_send, OFF): the order manager's hook. True = a report with a fill begins: its rows wait, so that the hedge leaves first; False = it is done: they are written."""
        self._rows_held = on
        if not on:
            self._write_waiting_rows()
            self._journal_sync()

    def _flush_for_incident(self) -> None:
        """What an incident's mark cuts must be in the files: also rows that wait."""
        self._stamps_to_file()

    def _journal_sync(self) -> None:
        if not self.settings.durable or self._rows_held or self._file_down is not None:
            return
        now = time.monotonic_ns()
        if now - self._journal_fsync_mono_ns < self._journal_interval_ns:
            return
        self._journal_fsync_mono_ns = now
        self._sync_files()

    def _sync_files(self) -> bool:
        import os
        for handle in (self._timestamps, self._ledger_stream, self._intent_stream):
            if handle is not None and not handle.closed:
                try:
                    with self._save_timer("session files"):
                        os.fsync(handle.fileno())
                except OSError as exc:
                    self._file_failed(exc)
                    return False
        return True

    def _write_journal_manifest(self, sealed: bool, **more: Any) -> None:
        doc = {"sealed": sealed, "label": "sealed false = the process ended without finalize (killed): the journal files hold every record up to that moment",
               "policy": {"journals": "append and flush per record", "paper_timestamps EVENT rows": "the recorder's bounded flush", "fsync": "bounded interval, only with durable",
                          "recorder_flush_writes": self.settings.recorder_flush_writes, "recorder_flush_interval_seconds": self.settings.recorder_flush_interval_seconds, "durable": self.settings.durable},
               "files": ["paper_timestamps.jsonl", "ledger_stream.jsonl"] + (["session_intent_journal.jsonl"] if self._intent_stream is not None else []),
               "counts": dict(self._journal_counts), "journal_max_lag_ns": self.journal_max_lag_ns, **more}
        (self.output_dir / "journal_manifest.json").write_text(json.dumps(doc, indent=2, sort_keys=True), encoding="utf-8")

    def _cancel(self, reason: str, now_ns: int) -> int:
        session = getattr(self, "session", None)
        return session.oms.cancel_open_orders(reason, now_ns) if session else 0

    def _venue_control(self, venue: str, valid: bool, reason: str, now_ns: int) -> int:
        session = getattr(self, "session", None)
        return session.oms.apply_feed_control(venue, valid, reason, now_ns) if session else 0

    def _before_event(self, event: MarketEvent) -> None:
        now = self.clock_ns()
        self.session.tick(now)
        if getattr(self, "operator_control", False) and now >= self._operator_next_poll_ns:       # P10 fix 2 (OFF): at most once a second
            self._operator_next_poll_ns = now + 1_000_000_000
            self.operator_results += poll_operator_requests(self.output_dir, self.session, now_ns=now)

    def _events_from_recording(self) -> list[MarketEvent]:
        """The delivered events, rebuilt from the recorder's canonical.jsonl parts by their row numbers (switch events_from_recording), in delivery order. 2 Jan (F20 repair 1): it stops at the first line,
        file or part that is missing or can't be read, since the rows after it can't be numbered; the rest is counted in `events_missing_from_recording`, and an alarm says so. It never ends the session's end."""
        rows = self._delivered_rows
        self.events_missing_from_recording = 0
        out: list[MarketEvent] = []
        if not rows:
            return out
        recorder = self.service.recorder
        recorded = {part["part"]: part["stage_counts"]["canonical"]["recorded"] for part in recorder.parts}      # the parts that were closed
        want, row = 0, 0
        try:
            for number, path in enumerate(sorted(recorder.session_dir.glob("part-*/canonical.jsonl")), start=1):
                if path.parent.name != f"part-{number:06d}":
                    raise ValueError(f"part {number} is missing")
                before = row
                with path.open("r", encoding="utf-8") as handle:
                    for line in handle:
                        if not line.strip():
                            continue
                        row += 1
                        while want < len(rows) and rows[want] == row:
                            out.append(MarketEvent.from_dict(json.loads(line)))
                            want += 1
                        if want == len(rows):
                            return out
                if row - before != recorded.get(number, row - before):
                    raise ValueError(f"part {number} holds {row - before} of {recorded[number]} rows")
            reason = "the files end before it"
        except (OSError, ValueError, KeyError, TypeError) as exc:                # a cut line is a ValueError
            reason = f"{type(exc).__name__}: {exc}"
        self.events_missing_from_recording = len(rows) - want
        self._end_problem("recorded messages", f"{reason} (read up to row {row}, wanted up to {rows[-1]})", missing=len(rows) - want)
        return out

    # ---- 2 Jan (F20 repair 2): the end of the session never loses its summary
    def _end_problem(self, what: str, reason: str, **more: Any) -> None:
        self._end_problems.append({"what": what, "reason": reason, **more})
        self.session.ledger.record("END_OF_SESSION_INCOMPLETE", self.clock_ns(), what=what, reason=reason, **more)

    END_ROOM_MB = 1.0                                   # ASSUMED, beside twice the ledger's size: in 18 sessions of 0.5 s to 23 min the small files took at most the ledger's size and 0.25 MB

    def _end_file(self, what: str, write: Callable[[], Any], *paths: Path, again: bool = False) -> Any:
        """One step of the session's end. A disk that fails costs this step, not the steps after it: None then. `paths`: the LARGE files it makes. They go when it fails, and also when it works but leaves
        too little for the ledger and the small files: the recording and the ledger stream hold the same. A step without `paths` that fails on a full disk takes the large files away, and is tried `again`."""
        need = self.END_ROOM_MB * 1e6 + 2 * self._file_at.get("ledger_events", 0)
        little = lambda: shutil.disk_usage(self.output_dir).free < need      # noqa: E731

        def remove(files) -> None:
            for path in files:
                for made in path.parent.glob(path.name + "*"):                 # with SQLite's journal and the .tmp a writer left
                    with suppress(OSError):
                        made.unlink()
        try:
            result = write()
            if not paths or not little():
                self._end_large += paths
                return result
            reason = f"removed again: less than {need / 1e6:.1f} MB would be left for the small files and the summary"
        except (OSError, sqlite3.OperationalError) as exc:
            reason = f"{type(exc).__name__}: {exc}"
        remove(paths)
        with suppress(OSError):
            if not paths and self._end_large and little():
                remove(self._end_large)
                reason += f"; removed to make room: {', '.join(path.name for path in self._end_large)}"
                self._end_large = []
        self._end_problem(what, reason)
        result = self._end_file(what, write) if again else None
        if result is not None:
            self._end_problems[-1]["second_try"] = "written"
        return result

    def _write_summary(self, summary: dict[str, Any]) -> dict[str, Any]:
        def write() -> bool:
            if self._end_problems:
                summary["end_of_session_incomplete"] = list(self._end_problems)
            (self.output_dir / "paper_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True, default=str), encoding="utf-8")
            return True
        if not self._end_file("paper_summary.json", write):
            write()                                                             # once more, with the large files gone; a disk that refuses this too ends the session with that error
        return summary

    def _on_event(
        self, event: MarketEvent, book: OrderBook, state: BookState, accepted: bool
    ) -> None:
        started = time.perf_counter_ns()
        now = self.clock_ns()
        if self.restart_reconcile and self.restart_report is None and all(b.state == BookState.VALID for b in self.service.books.values()):
            self._reconcile_after_restart(now)                        # owner 23 Nov (fix a): once, when every book is first valid (a missed maker fill's hedge needs the hedge venue's book)
        from_recording = getattr(self, "events_from_recording", False)                 # a stand-in session object (tests) without the attribute: the switch is off
        if len(self._delivered_rows if from_recording else self.events) < self.max_events_in_memory:
            if from_recording:
                row = getattr(self.service, "deferred_canonical_row", None)            # 12 Dec C4b: an event applied inside a hedge is delivered late: its own row, not the newest
                self._delivered_rows.append(self.service.recorder.canonical_count if row is None else row)      # the row record_event wrote for this event, just before the listener ran
            else:
                self.events.append(event)
        else:
            self.dropped_from_memory += 1
        if self.feeder is not None:
            self.feeder.on_book(event, apply_core=False, gate_allowed=not self.service.book_gate.suspended)
        else:
            self.session.on_event(
                event, now_ns=now, apply_book=False,
                gate_allowed=not self.service.book_gate.suspended,
            )
        if self.maker_simulator is not None:
            # Event time, not processing time: the same clock a replay uses.
            self.maker_simulator.on_book(event.venue, book, event.receive_ts_ns, event.event_id)
        self.session.stage_timer.add(
            "paper_frame_overhead_ns", time.perf_counter_ns() - started
        )
        self._write_row({
            "record_type": "EVENT", "event_id": event.event_id, "venue": event.venue,
            "exchange_ts_ns": event.exchange_ts_ns, "receive_ts_ns": event.receive_ts_ns,
            "processed_ts_ns": now, "book_state": state.value, "accepted": accepted,
            **({"record_write_ns": self.service.last_record_write_ns} if getattr(self.service, "last_record_write_ns", None) is not None else {}),   # owner 22 Nov: the recorder's write of this event, inside receive -> processed
        })

    def _stop_steps(self, now: int) -> None:
        """The ticker's stop logic, one place: the run-length flatten (as before) and, owner 23 Nov (fix b), for a session that sends real orders the explicit quote cancel and the bounded drain."""
        if (
            not self.flatten_started
            and self.settings.max_runtime_seconds
            and self.started_ts_ns is not None
            and now - self.started_ts_ns
            >= int(self.settings.max_runtime_seconds * 1_000_000_000) - self.flatten_lead_ns
        ):
            self.flatten_started = True
            sent = self.session.enter_flatten(now)
            self._write_row({
                "record_type": "FLATTEN_STARTED", "ts_ns": now, "exit_intents": sent,
            })
            if self.graceful_stop and self._shutdown is None:
                self._begin_shutdown(now, "run_length_bound", stop_service=False)     # the quotes are cancelled explicitly, not left to their lifetime
        if self._shutdown is not None and self._shutdown["stop_service"] and not self.service.stop_event.is_set():
            if (self.session.oms.live_quotes() == 0 and not self.session.oms._cancel_owed and self.session.router.gateway_idle()) or now >= self._shutdown["deadline_ns"]:
                self._shutdown["drained_ts_ns"] = now
                self._shutdown["live_quotes_at_stop"] = self.session.oms.live_quotes()
                self.service.request_stop()

    def request_graceful_stop(self) -> None:
        """Owner 23 Nov (fix b): the signal handler (SIGINT / SIGTERM). A session that sends real orders flattens, cancels its resting quotes and drains (bounded) before it stops; a second signal, or any
        other mode, stops at once as before."""
        if not self.graceful_stop or self._shutdown is not None:
            if self._shutdown is not None:
                self._shutdown["second_signal"] = True
            self.service.request_stop()
            return
        self._begin_shutdown(self.clock_ns(), "signal", stop_service=True)

    def _begin_shutdown(self, now_ns: int, why: str, *, stop_service: bool) -> None:
        if not self.flatten_started:
            self.flatten_started = True
            sent = self.session.enter_flatten(now_ns)
            self._write_row({"record_type": "FLATTEN_STARTED", "ts_ns": now_ns, "exit_intents": sent, "why": why})
        cancelled = self.session.oms.cancel_quotes_for_shutdown(f"shutdown:{why}", now_ns)
        self._shutdown = {"why": why, "started_ts_ns": now_ns, "deadline_ns": now_ns + self.flatten_lead_ns, "quotes_cancel_counted": cancelled, "stop_service": stop_service}
        self._write_row({"record_type": "SHUTDOWN_QUOTE_CANCEL", "ts_ns": now_ns, "why": why, "cancelled": cancelled, "live_quotes": self.session.oms.live_quotes()})

    def _venue_open_orders(self) -> dict:
        """Read-only, after the stop: each venue's open order count from its own account (no ids)."""
        out = {}
        for venue, adapter in self._restart_venues.items():
            try:
                snap = adapter.account_snapshot(self.clock_ns() - 3_600_000_000_000)
                out[venue] = sum(1 for o in snap.orders if o.state.value in ("SENT", "ACKNOWLEDGED", "PARTIAL", "CANCEL_PENDING", "AMEND_PENDING"))
            except Exception as exc:                                    # noqa: BLE001 - reported, never hidden
                out[venue] = f"unread:{type(exc).__name__}"
        return out

    def shutdown_summary(self) -> dict | None:
        if not self.graceful_stop:
            return None
        s = dict(self._shutdown or {"why": "none: the session ended without a graceful stop (killed, or the feed ended first)"})
        if "started_ts_ns" in s and "drained_ts_ns" in s:
            s["drain_s"] = round((s["drained_ts_ns"] - s["started_ts_ns"]) / 1e9, 3)
        s.pop("deadline_ns", None)
        s["oms_live_quotes_at_end"] = self.session.oms.live_quotes()
        s["venue_open_orders_after"] = self._venue_open_orders()
        return s

    def _reconcile_after_restart(self, now_ns: int) -> dict:
        """Owner 23 Nov (fix a): the venues' accounts through OMS.reconcile_account_after_restart, once. A recovered quote the venue still holds is adopted into its plan (the session manages it from here);
        a venue order no plan knows is flagged and holds new risk (it may not be ours: it is never cancelled here); a fetch that fails keeps the gate closed. The paper row keeps the problems (local
        file); the summary keeps counts only."""
        try:
            report = self.session.oms.reconcile_account_after_restart(self._restart_venues, now_ns, books=self.session.books)
        except Exception as exc:                                       # noqa: BLE001 - the gate stays closed (the pending marker is still there)
            report = {"error": f"{type(exc).__name__}: {str(exc)[:200]}", "gate_open": False}
        self.restart_report = report
        self._write_row({"record_type": "RESTART_RECONCILIATION", "ts_ns": now_ns, **{k: v for k, v in report.items()}})
        if self.session.private_stream is not None and self.session.private_stream.hold:
            self.session.private_stream.release(now_ns)                  # the held stream messages, in arrival order, now that the plans the venue holds are known
        return report

    def restart_summary(self) -> dict | None:
        """Counts only (no order ids): what the start-up reconciliation found."""
        if not self.restart_reconcile:
            return None
        r = self.restart_report
        if r is None:
            return {"plan_store": self.plan_store_path, "ran": False, "gate_open": False, "why": "the books never became valid together, so the reconciliation did not run and no new risk was taken"}
        problems = r.get("problems") or {}
        kinds: dict[str, int] = {}
        for rows in problems.values():
            for row in rows:
                kinds[str(row).split(":", 1)[0]] = kinds.get(str(row).split(":", 1)[0], 0) + 1
        return {"plan_store": self.plan_store_path, "ran": True, "gate_open": bool(r.get("gate_open")), "recovered_open_plans": r.get("recovered_open_plans"),
                "venues_fetched": r.get("venues_fetched"), "since_basis": r.get("since_basis"), "gap_hours": r.get("gap_hours"), "problem_counts": kinds,
                "unknown_closed_unfilled_reported": sum((r.get("unknown_closed_unfilled_reported") or {}).values()), **({"error": r["error"]} if "error" in r else {}),
                **({"acknowledgement": {k: v for k, v in self.restart_acknowledgement.items() if k != "path"},
                    "acknowledged_by_operator": sum((r.get("acknowledged_by_operator") or {}).values())} if self.restart_acknowledgement else {})}

    def _on_derivative(self, ticker) -> None:
        session = getattr(self, "session", None)
        if session is not None:
            session.on_derivative(ticker)

    def _on_trade(self, tick) -> None:
        now = self.clock_ns()                 # parity close-out (c), owner 4 Dec: when paper starts handling the print (as an EVENT row's processed_ts_ns for a book frame)
        if self.feeder is not None:
            self.feeder.on_trade(tick)
        if self.maker_simulator is not None:
            self.maker_simulator.on_trade_tick(tick)
        # A TRADE row per print (market data only, observation: nothing reads it back). Until 4 Dec only book frames had a processed time, so a print's place in paper's processing order
        # against its own order actions could not be shown (stage E, 2280.7 s). Same bounded flush as the EVENT rows.
        self._write_row({"record_type": "TRADE", "event_id": tick.event_id, "venue": tick.venue, "exchange_ts_ns": tick.exchange_ts_ns, "receive_ts_ns": tick.receive_ts_ns,
                         "processed_ts_ns": now, "arrival_ordinal": tick.arrival_ordinal})

    async def _ticker(self) -> None:
        while not self.service.stop_event.is_set():
            await asyncio.sleep(self.tick_seconds)
            now = self.clock_ns()
            self.session.tick(now)
            self._write_row({"record_type": "TICK", "ts_ns": now})     # owner 4 Dec: when the idle ticker ran the session's timers on the wall clock (a replay of this recording can run them then)
            self._files_step(now)
            self._heartbeat_owner_lease(now)                     # A1 (OFF by default)
            if self.cancel_on_disconnect is not None and now >= self._cod_next_ns:
                await asyncio.to_thread(self._heartbeat_cancel_on_disconnect, now)       # 15 Oct item 1 (OFF by default): the venue calls run off the event loop
            self._stop_steps(now)
            if self.session_clock is not None:
                self._check_wall_step()
            if self.clock_source == "chrony" and now >= self._next_chrony_ns:
                await self._read_chrony(now)
            if self.clock_source in ("server_time", "chrony") and now >= self._next_clock_probe_ns:
                await self._probe_clock(now)
            if self.status_poller is None or now < self._next_status_poll_ns:
                continue
            self._next_status_poll_ns = now + self.status_poll_ns
            admitted = self._admit_polls(now, {venue: (iid, 1) for venue, (iid, _) in self.status_poller.symbols.items()}, "INSTRUMENT_STATUS_POLL_THROTTLED")
            if admitted is not None and not admitted:
                continue
            try:
                fetched = await asyncio.to_thread(self.status_poller.fetch, admitted)
                for change in self.status_poller.apply(fetched, self.clock_ns()):
                    self._write_row({"record_type": "INSTRUMENT_STATUS", **change})
            except Exception as exc:  # a failed poll must not stop trading data
                self._write_row({
                    "record_type": "INSTRUMENT_STATUS_POLL_FAILED",
                    "ts_ns": now, "error": f"{type(exc).__name__}: {exc}"[:300],
                })

    CLOCK_PROBE_SECONDS = 300.0                         # the ollog rule: the offset is re-measured every 300 s
    CLOCK_PROBE_RETRY_SECONDS = 10.0                    # A2 (3 Dec): a probe refused by the POLLING tier is retried this soon (ASSUMED)

    def _admit_polls(self, now: int, wanted: dict[str, tuple[str, int]], throttled_record: str, *, all_or_nothing: bool = False) -> set[str] | None:
        """A2 (15 Oct gap order, EMS02, 3 Dec): with oms.rate_limits.poll_limited (OFF by default) each venue's poll asks the router's scoped limiter in the LOWEST tier first.
        Returns the admitted venues (a refused venue is skipped this round and written as `throttled_record`); None when the switch is off or there are no scoped limits
        (every poll is made, exactly as before). `wanted`: {venue: (instrument_id, number of requests)}."""
        router = self.session.router
        if not (self.cfg.rate_limits or {}).get("poll_limited") or router.scoped_limits is None:
            return None
        if all_or_nothing and not all(router.admit_poll(venue, iid, now, n, charge=False) for venue, (iid, n) in wanted.items()):
            admitted: set[str] = set()                                  # one venue has no room: none is charged, none is polled (a clock probe needs every venue)
            router.scoped_limits.polls_throttled += 1
        else:
            admitted = {venue for venue, (iid, n) in sorted(wanted.items()) if router.admit_poll(venue, iid, now, n)}
        refused = sorted(set(wanted) - admitted)
        if refused:
            self._write_row({"record_type": throttled_record, "ts_ns": now, "venues": refused})
        return admitted

    async def _probe_clock(self, now: int) -> None:
        """Owner 16 Nov (limit A3): measure the local clock against every venue's server time (five round trips each, the lowest wins) and hand the WORST venue to the gate (the conservative reading: both venues'
        stamps must be comparable). A venue whose probe fails leaves the gate with no fresh measurement, so it goes 'unknown' by age."""
        self._next_clock_probe_ns = now + int(self.CLOCK_PROBE_SECONDS * 1e9)
        admitted = self._admit_polls(now, {venue: (self.cfg.instrument_id, 5) for venue in self.cfg.venues}, "CLOCK_PROBE_THROTTLED", all_or_nothing=True)
        if admitted is not None and admitted != set(self.cfg.venues):
            self._next_clock_probe_ns = now + int(self.CLOCK_PROBE_RETRY_SECONDS * 1e9)      # throttled: try again soon, not in 300 s (the gate must not go 'unknown' for that long)
            return
        gate = self.session.clock_gate
        found = [await probe_server_clock(self.service.http_getter, venue, clock_ns=self.clock_ns) for venue in self.cfg.venues]
        if any(m is None for m in found):
            self._write_row({"record_type": "CLOCK_PROBE_FAILED", "ts_ns": now, "venues": [v for v, m in zip(self.cfg.venues, found) if m is None]})
            return
        worst = max(found, key=lambda m: m.uncertainty_ns)
        for strategy in getattr(self.session, "strategies", ()):                 # B7 (DAT07): each venue's offset, for a strategy on cross_venue_skew_clock "exchange_corrected"
            if hasattr(strategy, "set_venue_clock_offsets") and getattr(getattr(strategy, "strategy", None), "config", None) is not None \
                    and getattr(strategy.strategy.config, "cross_venue_skew_clock", "receive") == "exchange_corrected":
                strategy.set_venue_clock_offsets({venue: m.offset_ns for venue, m in zip(self.cfg.venues, found)})
        if self.clock_source == "chrony":
            self._cross_check(now, found)                             # Phase 2 F03 a: under chrony the venues' server time is the cross-check only
            return
        # W1 (audit A1 1.6): the same measurement is the host clock monitors' independent reference (session and service), which until now were fed only by their own estimate
        self.session.time_monitor.record_clock_reference(worst)
        self.service.time_monitor.record_clock_reference(worst)
        if gate is None:
            return
        gate.update(ClockMeasurement(offset_ns=worst.offset_ns, uncertainty_ns=worst.uncertainty_ns, measured_ts_ns=max(m.measured_ts_ns for m in found), source="+".join(m.source for m in found), samples=sum(m.samples for m in found)))

    def _check_wall_step(self) -> None:
        """Phase 2 F03 b: a wall-clock step under the monotonic session clock is detected and recorded (row + ledger); the gate's offset carries the gap from then on."""
        ev = self.session_clock.check_step()
        if ev is not None:
            self._write_row({"record_type": "WALL_CLOCK_STEP", "ts_ns": ev["session_ts_ns"], **ev})
            self.session.ledger.record("WALL_CLOCK_STEP", ev["session_ts_ns"], alarm=True, step_ms=ev["step_ns"] / 1e6, gap_after_ms=ev["gap_after_ns"] / 1e6, threshold_ms=ev["threshold_ns"] / 1e6)

    async def _read_chrony(self, now: int) -> None:
        """Phase 2 F03 a / c: read chrony; a synchronised reading updates the gate (and the host clock monitors' reference); an absent, failing or unsynchronised chrony INVALIDATES the gate ("unknown",
        quoting stops): no fallback. One CLOCK_MEASUREMENT row per reading, with both numbers and every chrony field."""
        self._next_chrony_ns = now + self.chrony_every_ns
        m, fields, why = await asyncio.to_thread(read_chrony)
        gate = self.session.clock_gate
        if m is None:
            self._write_row({"record_type": "CLOCK_SOURCE_UNAVAILABLE", "ts_ns": now, "source": "chrony", "reason": why, "fields": fields})
            if gate is not None:
                gate.invalidate(f"chrony: {why}")
            return
        self.session.time_monitor.record_clock_reference(m)
        self.service.time_monitor.record_clock_reference(m)
        if gate is not None:
            gate.update(m)
        state = gate.evaluate(now)[0] if gate is not None else None
        self._write_row({"record_type": "CLOCK_MEASUREMENT", "ts_ns": now, "source": m.source, "offset_ms": m.offset_ns / 1e6, "uncertainty_ms": m.uncertainty_ns / 1e6,
                         "checked_offset_ms": None if gate is None or gate.checked_offset_ns() is None else gate.checked_offset_ns() / 1e6, "gate_state": state, "fields": fields})

    def _cross_check(self, now: int, found: list) -> None:
        """Phase 2 F03 a: the venues' server time against chrony. A venue whose offset differs from chrony's by more than its own probe uncertainty (half its round trip) raises ONE
        CLOCK_CROSS_CHECK_DISAGREE alarm per episode (cleared when every venue agrees again). It does not stop quoting."""
        gate = self.session.clock_gate
        ref = None if gate is None else gate.measurement
        rows = [{"venue": v, "server_offset_ms": m.offset_ns / 1e6, "server_uncertainty_ms": m.uncertainty_ns / 1e6} for v, m in zip(self.cfg.venues, found)]
        if ref is None:
            self._write_row({"record_type": "CLOCK_CROSS_CHECK", "ts_ns": now, "chrony": None, "venues": rows})
            return
        bad = [r["venue"] for r, m in zip(rows, found) if abs(m.offset_ns - ref.offset_ns) > m.uncertainty_ns]
        for r, m in zip(rows, found):
            r["minus_chrony_ms"] = (m.offset_ns - ref.offset_ns) / 1e6
        self._write_row({"record_type": "CLOCK_CROSS_CHECK", "ts_ns": now, "chrony_offset_ms": ref.offset_ns / 1e6, "venues": rows, "disagree": bad})
        if bad and not self.clock_cross_check_alarm:
            self.clock_cross_check_alarm = True
            self.session.ledger.record("CLOCK_CROSS_CHECK_DISAGREE", now, alarm=True, venues=",".join(bad), rows=rows)
        elif not bad and self.clock_cross_check_alarm:
            self.clock_cross_check_alarm = False
            self.session.ledger.record("CLOCK_CROSS_CHECK_AGREE", now)

    def _acquire_owner_lease(self) -> None:
        """A1: take the per-account lease (OFF when owner_lease is None). OwnershipError propagates: another live owner holds it, so the session must not start."""
        if not self.owner_lease:
            return
        import os
        import socket
        from .resilience import RestartCoordinator

        cfg = self.owner_lease
        owner = str(cfg.get("owner_id") or f"{socket.gethostname()}:{os.getpid()}")
        lease_ns = int(float(cfg.get("lease_seconds", 15.0)) * 1_000_000_000)
        coordinator = RestartCoordinator(Path(cfg["path"]), str(cfg["account"]), required_venues=tuple(self.cfg.venues), lease_duration_ns=lease_ns, clock_ns=self.clock_ns)
        try:
            self._lease = coordinator.acquire(owner)
        except Exception:
            coordinator.close()
            raise
        self._lease_coordinator = coordinator
        self._next_lease_heartbeat_ns = self.clock_ns() + lease_ns // 3
        self._write_row({"record_type": "OWNER_LEASE_ACQUIRED", "ts_ns": self._lease.heartbeat_ts_ns, "account": str(cfg["account"]), "owner_id": owner,
                         "fencing_token": self._lease.fencing_token, "lease_expires_ts_ns": self._lease.lease_expires_ts_ns})

    def _heartbeat_owner_lease(self, now: int) -> None:
        """A1: renew the lease every third of its length; a lost or fenced lease trips the kill switch once (keeping risk-reducing orders) and stops renewing."""
        if self._lease is None or self._lease_coordinator is None or now < self._next_lease_heartbeat_ns:
            return
        from .resilience import OwnershipError

        try:
            self._lease = self._lease_coordinator.heartbeat(self._lease.owner_id, self._lease.fencing_token, now_ns=now)
            self._next_lease_heartbeat_ns = now + (self._lease.lease_expires_ts_ns - now) // 3
        except OwnershipError as exc:
            self._write_row({"record_type": "OWNER_LEASE_LOST", "ts_ns": now, "owner_id": self._lease.owner_id, "fencing_token": self._lease.fencing_token, "detail": str(exc)})
            if not self.session.risk.kill_switch:
                self.session.oms.activate_kill_switch(reason="owner lease lost or fenced by another process (A1)", now_ns=now, operator_id="owner-lease",
                                                      source="OWNER_LEASE", keep_risk_reducing=True)
            self._lease = None                                    # latched: no more renewals, no second kill

    def _arm_cancel_on_disconnect(self, now: int) -> None:
        """15 Oct item 1: arm every listed venue before the first order. A refusal raises: the session does not start without the protection the profile asked for."""
        cod = self.cancel_on_disconnect
        if not cod:
            return
        if not self._cod_adapters:
            self._write_row({"record_type": "CANCEL_ON_DISCONNECT_NOT_APPLICABLE", "ts_ns": now, "reason": "no venue adapters: the session sends no real orders"})
            return
        for venue in cod["venues"]:
            row = self._cod_adapters[venue].arm_cancel_on_disconnect(self.cfg.instrument_id, cod["window_s"])
            self._cod_last_ok[venue] = now
            self._write_row({"record_type": "CANCEL_ON_DISCONNECT_ARMED", "ts_ns": now, "venue": venue, "window_s": cod["window_s"], "scope": row.get("scope"),
                             "label": (cod.get("labels") or {}).get(venue) or row.get("label")})
        self._cod_next_ns = now + int(cod["refresh_s"] * 1_000_000_000)

    def _heartbeat_cancel_on_disconnect(self, now: int) -> None:
        """15 Oct item 1: re-arm every refresh_s. A failed re-arm is recorded; when a venue's last good arm is window_s old the venue has cancelled our orders on its own, so the kill switch
        trips once for it (keep_risk_reducing: our order state there is no longer known)."""
        cod = self.cancel_on_disconnect
        if not cod or not self._cod_adapters or now < self._cod_next_ns:
            return
        window_ns = int(cod["window_s"] * 1_000_000_000)
        for venue in cod["venues"]:
            try:
                self._cod_adapters[venue].arm_cancel_on_disconnect(self.cfg.instrument_id, cod["window_s"])
                self._cod_last_ok[venue] = now
            except Exception as exc:                              # a venue answer we cannot read is a failed re-arm too
                self._write_row({"record_type": "CANCEL_ON_DISCONNECT_REARM_FAILED", "ts_ns": now, "venue": venue, "detail": str(exc)[:200]})
                last = self._cod_last_ok.get(venue)
                if last is not None and now - last >= window_ns and venue not in self._cod_tripped:
                    self._cod_tripped.add(venue)
                    self._write_row({"record_type": "CANCEL_ON_DISCONNECT_WINDOW_PASSED", "ts_ns": now, "venue": venue, "last_armed_ts_ns": last})
                    if not self.session.risk.kill_switch:
                        self.session.oms.activate_kill_switch(reason=f"cancel on disconnect: no re-arm on {venue} for {cod['window_s']} s, the venue has cancelled our orders (15 Oct item 1)",
                                                              now_ns=now, operator_id="cancel-on-disconnect", source="CANCEL_ON_DISCONNECT", keep_risk_reducing=True)
        self._cod_next_ns = now + int(cod["refresh_s"] * 1_000_000_000)

    def _release_owner_lease(self) -> None:
        if self._lease_coordinator is None:
            return
        try:
            if self._lease is not None:
                self._lease_coordinator.release(self._lease.owner_id, self._lease.fencing_token)
        except Exception:
            pass                                                  # already fenced or expired: nothing of ours to release
        finally:
            self._lease_coordinator.close()
            self._lease_coordinator = None

    async def run(self) -> dict[str, Any]:
        self.started_ts_ns = self.clock_ns()
        self._acquire_owner_lease()                               # A1 (OFF by default): before any task, before any order
        try:
            self._arm_cancel_on_disconnect(self.started_ts_ns)    # 15 Oct item 1 (OFF by default): before any order; a refusal stops the start
        except Exception:
            self._release_owner_lease()                           # the session does not start: the lease it took is given back
            raise
        if self.clock_source == "chrony":
            await self._read_chrony(self.started_ts_ns)          # quoting starts only after a measurement exists (chrony absent: "unknown", no quote)
        if self.clock_source in ("server_time", "chrony"):
            await self._probe_clock(self.started_ts_ns)         # quoting starts only after a measurement exists
        if self.order_gateway:
            self.session.start_order_gateway(asyncio.get_running_loop(), self.clock_ns)
        ticker = asyncio.create_task(self._ticker())
        streams = [asyncio.create_task(c.run(self.service.stop_event, self.session)) for c in self.private_streams]
        try:
            service_summary = await self.service.run()
        finally:
            self.service.request_stop()
            if self.order_gateway:
                await self._stop_order_gateway()
            for task in (ticker, *streams):
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            self._release_owner_lease()
        return self.finalize(service_summary)

    GATEWAY_STOP_SECONDS = 10.0                         # ASSUMED: how long the end of the session waits for requests still queued or out

    async def _stop_order_gateway(self) -> None:
        """12 Dec C3: let queued and in-flight requests finish (bounded), then close the lanes. What is left is settled by a venue query, never sent again."""
        router = self.session.router
        counters = router.gateway["counters"]
        deadline = time.monotonic() + self.GATEWAY_STOP_SECONDS
        while not router.gateway_idle() and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        self.order_gateway_summary = {"requests": dict(sorted(counters.items())), "left_at_stop": router.stop_gateway()}

    def finalize(self, service_summary: dict[str, Any]) -> dict[str, Any]:
        stopped = self.clock_ns()
        self.session.oms.drain(
            max(stopped, self.session.last_event_ts_ns) + self.cfg.drain_horizon_ns
        )
        self.session.finalize_funding()
        with suppress(ValueError):
            gc.callbacks.remove(self._gc_hook)
        oms = self.session.oms
        if oms.plan_store is not None:                            # 31 Dec (order F17): the last try of every file, with the reserve's space for the end of the session
            oms.plan_store.free_reserve()
            if oms.financing_journal is not None and oms.financing_journal.waiting:
                oms._financing_tried_ns = 0
                oms._financing_step(stopped)
        self._files_step(stopped, at_end=True)
        self._stamps_to_file()
        if self._file_down is not None:
            self._retry_files(stopped)
        if self.journal_stream:
            self.session.ledger.event_sink = oms.hold_rows = None
            if self.session.intent_observer is not None:
                self.session.intent_observer.layer.journal.sink = None
        for handle in (self._timestamps, self._ledger_stream, self._intent_stream):
            if handle is not None:
                with suppress(OSError):
                    handle.close()
        stream_whole = self.journal_stream and not self._waiting_rows
        if self.journal_stream:
            left = len(self._waiting_rows) + len(self._stamp_lines)
            try:
                self._write_journal_manifest(sealed=not left, **({"rows_not_written": left} if left else {}), **({"market_rows_dropped": self._stamps_dropped} if self._stamps_dropped else {}))
            except OSError as exc:                                # the one written at the start stays: sealed false
                logging.getLogger(__name__).critical("the journal manifest could not be written: %s: %s (%d rows not written)", type(exc).__name__, exc, left)
        if self.events_from_recording:
            # Owner 5 Dec: "freeze garbage collection during the rebuild, unfreeze after. Nothing else." The rebuild runs after trading, the flatten, the cancels and the feeds' stop;
            # its full collections rescanned the whole session heap (Singapore VM: 12 pauses 53 -> 688 ms). gc.freeze moves every object alive now out of the collector's scans
            # for the rebuild only; unfreeze (also when the rebuild raises) returns them to the oldest generation. No other code freezes (unfreeze thaws everything).
            gc.freeze()
            try:
                self.events = self._events_from_recording()
            finally:
                gc.unfreeze()
        canonical = self.output_dir / "canonical_events.jsonl"

        def write_canonical() -> str:
            with canonical.open("w", encoding="utf-8") as handle:
                # processing_ordinal: the order this session applied its events, which a
                # replay reproduces (replay.replay_order); receive time alone can differ.
                for ordinal, event in enumerate(self.events, start=1):
                    row = {**asdict(event), "processing_ordinal": ordinal}
                    handle.write(json.dumps(row, default=json_default, sort_keys=True) + "\n")
            return file_sha256(canonical)
        canonical_sha256 = self._end_file("canonical_events.jsonl", write_canonical, canonical) or "NOT_WRITTEN"
        timings = [
            row for adapter in self.session.router.adapters.values()
            for row in getattr(adapter, "timings", ())
        ]
        if timings:
            self._end_file("testnet_order_timestamps.jsonl", lambda: (self.output_dir / "testnet_order_timestamps.jsonl").write_text(
                "".join(json.dumps(row, sort_keys=True) + "\n" for row in timings),
                encoding="utf-8",
            ), again=True)
        missing = self.events_missing_from_recording
        if not self.events and not missing:
            result = {
                "status": "NO_MARKET_DATA",
                "execution_mode": self.session.execution_mode.value,
                "live_feed": service_summary,
            }
            if self.profile_lifecycle is not None:
                result["profile_lifecycle"] = self.profile_lifecycle
            return self._write_summary(result)
        stats = list(self.service.stats.values())
        internal = self.session.execution_mode == ExecutionMode.INTERNAL_PAPER
        summary = self._end_file("reports", lambda: write_session_artifacts(
            self.session, events=self.events, output_dir=self.output_dir,
            correlation_id=self.service.recorder.session_id,
            source_path=str(canonical), source_sha256=canonical_sha256,
            replay_duration_ns=max(1, stopped - (self.started_ts_ns or stopped)),
            canonical_events_delivered=len(self.events),
            scope="LIVE_PAPER_SESSION", monitor_mode="LIVE",
            job_mode=self.session.execution_mode.value, clock_label="HOST_WALL_CLOCK",
            live_metrics={
                "reconnects": sum(item.reconnects for item in stats),
                "stale_disconnects": sum(item.stale_disconnects for item in stats),
                "persistence_lag_ns": self.service.recorder.max_persistence_lag_ns,
            },
            invalid_trades=sum(item.invalid_trades for item in stats),
            limitations=(
                (
                    "INTERNAL_PAPER: fills are simulated against live public books "
                    "with the configured latency model; no venue order was sent."
                ) if internal else (
                    "VENUE_TESTNET: orders were sent to venue testnets, whose "
                    "liquidity and matching differ from production."
                ),
                "Receive latency is measured on the host clock after offset correction.",
                *((f"{missing} of {missing + len(self.events)} messages could not be read back from the recording: every count and time taken from the messages is short of them.",) if missing else ()),
            ),
            large_file=lambda what, write, *paths: self._end_file(what, lambda: write() or True, again=True) if what == "ledger.jsonl" and not stream_whole else self._end_file(what, write, *paths),      # without a whole ledger_stream.jsonl it is the only copy: it stays, and is tried again
            period_ns=(self.started_ts_ns or 0, self.session.last_event_ts_ns) if missing else None,
        ))
        if summary is None:                                       # the files of this step may be cut off or absent; what the session itself knows is in the summary in any case
            plans = list(oms.plans.values())
            summary = {"status": "REPORTS_NOT_WRITTEN", "execution_mode": self.session.execution_mode.value, "opportunities": len(plans), "closed_plans": sum(x.state.value == "CLOSED" for x in plans),
                       **{name: str(plan_total(plans, name)) for name in ("net_pnl", "gross_pnl", "fees")},
                       "positions": {f"{venue}:{instrument}": str(q) for (venue, instrument), q in self.session.ledger.positions.items()},
                       "cash_by_venue": {venue: str(cash) for venue, cash in self.session.ledger.cash_deltas.items()}, "kill_switch": oms.kill_switch_snapshot()}
        summary["live_feed"] = service_summary
        if self.restart_reconcile:
            summary["restart_reconciliation"] = self.restart_summary()
        if self.graceful_stop:
            summary["shutdown"] = self.shutdown_summary()
        if self.session.oms.hedge_lag_cap is not None:
            summary["hedge_lag_cap"] = dict(self.service.lag_cap_stats)
        if self.order_gateway_summary is not None:
            summary["order_gateway"] = self.order_gateway_summary
        if self.session.private_stream is not None:
            summary["private_streams"] = self.session.private_stream.report()      # aggregates only
        # W1 (audit A1 1.8): in a live session the SERVICE's gate acts (it passes its verdict to the session, whose own gate is never evaluated), so the block above read INITIAL_SYNC with 0 transitions
        # while quoting had been suspended many times. The acting gate is reported beside it and the session's block is labelled.
        if isinstance(summary.get("book_integrity_gate"), dict):
            summary["book_integrity_gate"]["label"] = "the session's own gate: NOT evaluated in a live session (the feed service passes its verdict in); see book_integrity_gate_acting"
        summary["book_integrity_gate_acting"] = {"source": "live feed service (strategy_gate)", "suspended": self.service.book_gate.suspended, "reason": self.service.book_gate.reason,
                                                 "suspend_count": self.service.book_gate.suspend_count, "resume_count": self.service.book_gate.resume_count,
                                                 "cancel_requests": self.service.book_gate.cancel_requests, "cancelled_orders": self.service.book_gate.cancelled_orders}
        if self.session.feed_health is not None:
            summary["feed_health"] = self.session.feed_health_report(stopped)
        summary["paper_timestamps"] = "paper_timestamps.jsonl"
        if getattr(self, "outbound_alerts", None) is not None:
            summary["outbound_alerts"] = self.outbound_alerts.stats()                 # P10 fix 1: counts only, never the token
        if getattr(self, "operator_control", False):
            summary["operator_actions"] = list(self.operator_results)
        summary["events_dropped_from_memory"] = self.dropped_from_memory
        if self.events_from_recording:
            summary["events_from_recording"] = {"missing_after_persistence_failure": self.events_missing_from_recording}
        if self.service.recorder.io_thread:
            summary["recorder_io_hold"] = {"signals_blocked_by_recorder_lag": self.session.signals_blocked_by_recorder_lag}
        summary["flatten_started"] = self.flatten_started
        if not internal:
            # F04 item 5 (owner 20 Nov): every real-order session ends with the amend journal audit; a non-zero two-live-orders / booked-twice / overfill count is one REAL_ORDER_AUDIT_ALARM
            from .session_audit import real_order_audit
            summary["real_order_audit"] = real_order_audit(self.session.ledger, self.session.oms.plans, stopped, self.session.oms.alert_context(stopped))
        if getattr(self.session.oms, "dust_aggregate", False):
            # Phase 2 F06 (owner 20 Nov): the operator's end-of-session view of the carried dust: every balance left is an OPEN ITEM (venue, symbol, signed base, USDT, age); no automatic order
            ag = self.session.oms.dust_agg_stats
            summary["operator_open_items"] = {"carried_dust": self.session.oms.dust_open_items(stopped), "dust_age_alarms": ag["age_alarms"],
                                              "dust_bound_active_at_end": self.session.oms.dust_bound is not None, "max_aggregate_dust_usdt": str(ag["max_aggregate_usdt"])}
        if self.account_fee_check is not None:
            summary["account_fee_snapshot"] = self.account_fee_check            # F07 (owner 20 Nov): the fee-rate snapshot and the risk-tier snapshot are kept apart
        if self.account_checks:
            summary["account_risk_snapshot"] = self.account_checks
        if self.maker_simulator is not None:
            self.maker_simulator.finish()  # end at the last event, as a replay does
            maker = self.maker_simulator.report()
            summary["maker_dry_run"] = maker

            def write_maker() -> bool:
                maker["fills_path"] = self.maker_simulator.write_fills(
                    self.output_dir / "maker_dry_run_fills.jsonl"
                ).name
                (self.output_dir / "maker_dry_run.json").write_text(
                    json.dumps(maker, indent=2, sort_keys=True), encoding="utf-8"
                )
                return True
            self._end_file("maker_dry_run.json", write_maker, again=True)
        if self.profile_lifecycle is not None:
            summary["profile_lifecycle"] = self.profile_lifecycle
        if self.session_writer is not None:
            summary["session_common_set"] = self._end_file("the session's own files", lambda: self.session_writer(self), again=True)          # item 6 b: aggregates only (file names and counts)
        return self._write_summary(summary)


# ---- P10 fix 2 (owner 3 Dec): the operator control path --------------------------------------------------------------------------------------------------------------------------
# An operator (or `cli.py operator-reset`) drops <run_dir>/control/<stamp>_<action>.json; a session with operations.operator_control polls the folder at most once a second, applies
# each request through TradingSession.operator_action (recorded with who / why, refused while its trigger holds) and renames the file .done or .refused with the result written in.
def write_operator_request(run_dir, action: str, *, operator_id: str, reason: str, parent_id: str | None = None, now_s: float | None = None) -> Path:
    from .session import TradingSession
    if action not in TradingSession.OPERATOR_ACTIONS:
        raise ValueError(f"unknown operator action {action!r}; one of {list(TradingSession.OPERATOR_ACTIONS)}")
    if not str(operator_id or "").strip() or not str(reason or "").strip():
        raise ValueError("an operator request needs --operator and --reason")
    stamp = time.time() if now_s is None else float(now_s)
    folder = Path(run_dir) / "control"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{int(stamp * 1000):015d}_{action}.json"
    path.write_text(json.dumps({"action": action, "operator_id": operator_id, "reason": reason, **({"parent_id": parent_id} if parent_id else {}), "written_s": stamp}, sort_keys=True))
    return path


def poll_operator_requests(run_dir, session, *, now_ns: int) -> list[dict[str, Any]]:
    folder = Path(run_dir) / "control"
    if not folder.is_dir():
        return []
    out = []
    for path in sorted(folder.glob("*.json")):
        req: dict[str, Any] = {}
        try:
            req = json.loads(path.read_text())
            result = session.operator_action(str(req.get("action")), operator_id=str(req.get("operator_id") or ""), reason=str(req.get("reason") or ""), now_ns=now_ns,
                                             parent_id=req.get("parent_id"))
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            result = {"action": req.get("action") if isinstance(req, dict) else None, "result": "refused", "why": f"invalid request: {exc}"}
        done = path.with_suffix(".done" if result["result"] == "done" else ".refused")
        done.write_text(json.dumps({"request": req, "result": result, "applied_ts_ns": now_ns}, sort_keys=True, default=str))
        path.unlink()
        out.append(result)
    return out
