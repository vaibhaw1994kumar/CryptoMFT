"""The SDK's layout: which core module each SDK module exposes, at which layer, and how every other source file is classified.

This table is the ONE place the mapping lives. The module files (`recording.py` ... `research.py`), `docs/sdk_surface.md` and the file
classification are generated from it by `cryptomft_sdk._generate` and checked against it by `tests/test_cryptomft_sdk_surface.py`.

The SDK never re-implements: every public name of an SDK module is the core's own object (or the core module's own function), under a stable path.
"""
from __future__ import annotations

# Pipeline order (NEW SDK BUILD T1, plus U2 `features` between books and strategy and U3 `research` last).
SDK_MODULES: tuple[str, ...] = (
    "recording", "reference", "normalize", "quality", "books", "features", "strategy", "oms", "risk", "ledger", "economics", "funding",
    "accounting", "simulation", "backtest", "backtest.legacy", "forward", "ems", "sor", "costs", "reports", "ops", "config", "cli", "research",
)

STABLE = "STABLE"
RESEARCH = "RESEARCH"
LEGACY = "LEGACY"          # exposed for migration and reference runs only (backtest.legacy)

# One line per SDK module: what it covers (the surface document's heading line).
COVERS: dict[str, str] = {
    "recording": "Public streams from Bybit, Binance and OKX (depth, trades, marks, funding), both timestamps on every message, rotation, sha256 per frame and per part",
    "reference": "Instrument rules, units, fee schedules, venue capability matrix, contract master",
    "normalize": "Raw and wire records to canonical events, one unit system, pipeline runs, stream alignment",
    "quality": "Raw and wire verification, sequence gaps, clock quality, crossed or negative books, stale streams, cross-venue consistency, dataset manifests",
    "books": "L2 book building from snapshot plus deltas with resync, book walks, per-venue market state",
    "features": "Feature registration, as-of reads, the look-ahead guard",
    "strategy": "The strategy contract, the edge, sizing, the cross-venue arbitrage strategy, the strategy runtime",
    "oms": "Order state machine, plans and children, hedge lifecycle, residual and unwind, restart and reconcile",
    "risk": "Pre-trade checks, limits, reservations, breaker, kill switch, rate limits",
    "ledger": "Positions and cash, fills booked once, valuation at a common time",
    "economics": "Economic events as postings, the economics gate",
    "funding": "Funding settlement, periodic accruals, the financing journal",
    "accounting": "Margin, borrow, transfers, the accounting views",
    "simulation": "The simulated venue: queue model v2 (a calibrated L2 queue model, never an L3 reconstruction), fill engine, latency and timing, post-only rule, faults",
    "backtest": "Profiles and switches, session replay of a recording, batch and walk-forward runs, the result object",
    "backtest.legacy": "The old replay engine and its accounting modules, kept for the REFERENCE profiles only (LEGACY)",
    "forward": "Paper and testnet/demo forward runs, private streams, operator control (no mainnet adapter exists)",
    "ems": "Intents, tactics, hedge caps, schedules, the speed controller, the IOC policy",
    "sor": "Venue eligibility, ranking, slices, splits, parents, the hash-chained route record",
    "costs": "Book walk and full-book cost, the hedge-cost estimate, impact levels; impact and hedge-move fits (RESEARCH)",
    "reports": "Cost chain, shortfall, markouts, pair economics, TCA, session audit, release identity",
    "ops": "Monitoring, alerts, structured logs",
    "config": "Profiles with hash checks, schema validation, the switch table, shared data types, the capability catalogue",
    "cli": "One command, one subcommand per SDK module",
    "research": "Fill-model fits, queue sensitivity, schedule and hedge studies, simulator validation, calibration, historical download (EXPLORATORY)",
}

# (sdk module, core module, layer, names). names None = every public top-level class and function DEFINED in the core module;
# a tuple = only those names (used when a core module is shared, or to add constants). The first line that exposes a core module is its home.
EXPOSE: tuple[tuple[str, str, str, tuple[str, ...] | None], ...] = (
    # recording
    ("recording", "crypto_stat_arb.live_feed", STABLE, None),
    ("recording", "crypto_stat_arb.raw_capture", STABLE, None),
    ("recording", "crypto_stat_arb.market_data_output", STABLE, None),
    ("recording", "crypto_stat_arb.derivatives", STABLE, None),
    ("recording", "crypto_stat_arb.funding_history", STABLE, None),
    ("recording", "crypto_stat_arb.instrument_status", STABLE, None),
    # reference
    ("reference", "crypto_stat_arb.contract_master", STABLE, None),
    ("reference", "crypto_stat_arb.instruments", STABLE, None),
    ("reference", "crypto_stat_arb.fees", STABLE, None),
    ("reference", "crypto_stat_arb.capabilities", STABLE, None),
    # normalize
    ("normalize", "crypto_stat_arb.canonical", STABLE, None),
    ("normalize", "crypto_stat_arb.adapters", STABLE, None),
    ("normalize", "crypto_stat_arb.pipeline", STABLE, None),
    ("normalize", "crypto_stat_arb.orchestration", STABLE, None),
    ("normalize", "crypto_stat_arb.alignment", STABLE, None),
    ("normalize", "new_backtest.canonical_feed", STABLE, None),
    # quality
    ("quality", "crypto_stat_arb.quality", STABLE, None),
    ("quality", "crypto_stat_arb.dataset_manifest", STABLE, None),
    ("quality", "crypto_stat_arb.time_integrity", STABLE, None),
    ("quality", "crypto_stat_arb.cross_venue", STABLE, None),
    ("quality", "crypto_stat_arb.feed_health", STABLE, None),
    ("quality", "crypto_stat_arb.book_gate", STABLE, None),
    ("quality", "crypto_stat_arb.rest_reconcile", STABLE, None),
    ("quality", "new_backtest.quality_preflight", STABLE, None),
    ("quality", "new_backtest.data_manifest", STABLE, None),
    # books
    ("books", "crypto_stat_arb.orderbook", STABLE, None),
    ("books", "crypto_stat_arb.simulation.order_book", STABLE, None),
    ("books", "crypto_stat_arb.simulation.venue_state", STABLE, None),
    # features (U1, U2): the feature store with the look-ahead guard; logic that lives in sdk.py today (moved into the core at T13a)
    ("features", "crypto_stat_arb.sdk", STABLE, ("LookaheadError", "FeatureDefinition", "FeatureValue", "FeatureAPI", "CanonicalDataAPI")),
    # strategy
    ("strategy", "crypto_stat_arb.strategies.arb_strategy", STABLE, None),
    ("strategy", "crypto_stat_arb.strategies.edge", STABLE, None),
    ("strategy", "crypto_stat_arb.strategy", STABLE, None),
    ("strategy", "crypto_stat_arb.mean_reversion", STABLE, None),
    ("strategy", "crypto_stat_arb.sdk", STABLE, ("STRATEGY_SDK_VERSION", "StrategyProtocol", "StrategyContext", "StrategyRunResult", "StrategyRuntime", "CrossVenueSDKStrategy")),
    # oms
    ("oms", "crypto_stat_arb.oms", STABLE, None),
    ("oms", "crypto_stat_arb.order_state_machine", STABLE, None),
    ("oms", "crypto_stat_arb.hedge_lifecycle", STABLE, None),
    ("oms", "crypto_stat_arb.execution", STABLE, None),
    ("oms", "crypto_stat_arb.plan_store", STABLE, None),
    ("oms", "crypto_stat_arb.ems.reconcile", STABLE, None),
    ("oms", "crypto_stat_arb.resilience", RESEARCH, None),   # SDK05: built, NOT WIRED into any session (A1 report); exposed as it is
    ("oms", "crypto_stat_arb.sdk", LEGACY, ("OMSAPI",)),
    # risk
    ("risk", "crypto_stat_arb.risk", STABLE, None),
    ("risk", "crypto_stat_arb.circuit_breaker", STABLE, None),
    ("risk", "crypto_stat_arb.rate_limits", STABLE, None),
    ("risk", "crypto_stat_arb.ems.risk", STABLE, None),
    ("risk", "crypto_stat_arb.ems.risk_gate", STABLE, None),
    ("risk", "crypto_stat_arb.sdk", LEGACY, ("RiskAPI",)),
    # ledger
    ("ledger", "crypto_stat_arb.ledger", STABLE, None),
    ("ledger", "crypto_stat_arb.valuation", STABLE, None),
    ("ledger", "crypto_stat_arb.sdk", LEGACY, ("PortfolioAPI",)),
    # economics
    ("economics", "crypto_stat_arb.economics", STABLE, None),
    ("economics", "crypto_stat_arb.economics_gate", STABLE, None),
    # funding
    ("funding", "crypto_stat_arb.funding", STABLE, None),
    ("funding", "crypto_stat_arb.periodic", STABLE, None),
    ("funding", "crypto_stat_arb.financing_journal", STABLE, None),
    # accounting
    ("accounting", "crypto_stat_arb.margin", STABLE, None),
    ("accounting", "crypto_stat_arb.borrow", STABLE, None),
    ("accounting", "crypto_stat_arb.transfers", STABLE, None),
    ("accounting", "new_backtest.core_accounting", STABLE, None),
    # simulation
    ("simulation", "crypto_stat_arb.simulation.queue_adapter", STABLE, None),
    ("simulation", "crypto_stat_arb.simulation.queue_v2.cancel_models", STABLE, None),
    ("simulation", "crypto_stat_arb.simulation.queue_v2.cohort", STABLE, None),
    ("simulation", "crypto_stat_arb.simulation.queue_v2.rebuild", STABLE, None),
    ("simulation", "crypto_stat_arb.simulation.queue_v2.survival", STABLE, None),
    ("simulation", "crypto_stat_arb.simulation.queue_v2.unknown_queue", STABLE, None),
    ("simulation", "crypto_stat_arb.simulation.fill_engine", STABLE, None),
    ("simulation", "crypto_stat_arb.simulation.latency_model", STABLE, None),
    ("simulation", "crypto_stat_arb.simulation.timing", STABLE, None),
    ("simulation", "crypto_stat_arb.simulation.postonly", STABLE, None),
    ("simulation", "crypto_stat_arb.simulation.hedge_faults", STABLE, None),
    ("simulation", "crypto_stat_arb.simulation.fault_presets", STABLE, None),
    ("simulation", "crypto_stat_arb.simulation.lambda_regime", STABLE, None),
    ("simulation", "crypto_stat_arb.simulation.models", STABLE, None),
    ("simulation", "crypto_stat_arb.latency", STABLE, None),
    ("simulation", "crypto_stat_arb.sim_clock", STABLE, None),
    ("simulation", "crypto_stat_arb.maker_sim", RESEARCH, None),      # the older maker simulator (not on the arb path; retired in Phase F)
    ("simulation", "crypto_stat_arb.maker_engine", RESEARCH, None),   # loads the optional compiled engine; the Python queue model is the supported engine (U16)
    # backtest
    ("backtest", "new_backtest.session_replay", STABLE, None),
    ("backtest", "new_backtest.batch_backtest", STABLE, None),
    ("backtest", "crypto_stat_arb.session", STABLE, None),
    ("backtest", "crypto_stat_arb.runner", STABLE, None),
    ("backtest", "crypto_stat_arb.replay", STABLE, None),
    ("backtest", "new_backtest.event_loader", STABLE, None),
    ("backtest", "new_backtest.cross_venue_feed", STABLE, None),
    ("backtest", "new_backtest.virtual_clock", STABLE, None),
    ("backtest", "new_backtest.requote", STABLE, None),
    ("backtest", "new_backtest.order_events", STABLE, None),
    # backtest.legacy: the old engine and the reference profiles' accounting (labelled; REFERENCE_ONLY)
    ("backtest.legacy", "new_backtest.backtester", LEGACY, None),
    ("backtest.legacy", "new_backtest.funding_settler", LEGACY, None),
    ("backtest.legacy", "new_backtest.margin_model", LEGACY, None),
    ("backtest.legacy", "new_backtest.config", LEGACY, None),
    ("backtest.legacy", "crypto_stat_arb.sdk", LEGACY, ("RuntimeMode", "AdvancedBacktestSpec", "BacktestAPI")),
    # forward
    ("forward", "crypto_stat_arb.paper_live", STABLE, None),
    ("forward", "crypto_stat_arb.testnet", STABLE, None),
    ("forward", "crypto_stat_arb.private_stream", STABLE, None),
    ("forward", "crypto_stat_arb.venue_semantics_perp", STABLE, None),
    ("forward", "crypto_stat_arb.credentials", STABLE, None),
    # ems
    ("ems", "crypto_stat_arb.ems.layer", STABLE, None),
    ("ems", "crypto_stat_arb.ems.intent", STABLE, None),
    ("ems", "crypto_stat_arb.ems.config", STABLE, None),
    ("ems", "crypto_stat_arb.ems.tactics", STABLE, None),
    ("ems", "crypto_stat_arb.ems.tactics.base", STABLE, None),
    ("ems", "crypto_stat_arb.ems.tactics.passive", STABLE, None),
    ("ems", "crypto_stat_arb.ems.tactics.ioc", STABLE, None),
    ("ems", "crypto_stat_arb.ems.tactics.market_banded", STABLE, None),
    ("ems", "crypto_stat_arb.ems.ioc_policy", STABLE, None),
    ("ems", "crypto_stat_arb.ems.ioc_runtime", STABLE, None),
    # sor: the venue selector, plus the parent steps that live in the session
    ("sor", "crypto_stat_arb.ems.venue_selector", STABLE, None),
    ("sor", "crypto_stat_arb.session", STABLE, ("SorParentRun", "sor_parents_problem", "sor_resume_problem", "child_caps_problem", "child_caps_setting", "child_caps_window_s")),
    # costs
    ("costs", "crypto_stat_arb.simulation.impact", STABLE, None),
    ("costs", "new_backtest.impact_fit", RESEARCH, None),
    ("costs", "new_backtest.impact_prep", RESEARCH, None),
    ("costs", "new_backtest.market_hedge_move", RESEARCH, None),
    # reports
    ("reports", "crypto_stat_arb.metrics", STABLE, None),
    ("reports", "crypto_stat_arb.tca", STABLE, None),
    ("reports", "crypto_stat_arb.session_audit", STABLE, None),
    ("reports", "crypto_stat_arb.cycle_report", STABLE, None),
    ("reports", "crypto_stat_arb.cycle_reports", STABLE, None),
    ("reports", "crypto_stat_arb.release", STABLE, None),
    # ops
    ("ops", "crypto_stat_arb.monitoring", STABLE, None),
    ("ops", "crypto_stat_arb.alerting", STABLE, None),
    ("ops", "crypto_stat_arb.structured_logging", STABLE, None),
    # config
    ("config", "crypto_stat_arb.config", STABLE, None),
    ("config", "crypto_stat_arb.config_schema", STABLE, None),
    ("config", "crypto_stat_arb.models", STABLE, None),
    ("config", "new_backtest.profiles", STABLE, None),
    # cli: the core command line (the SDK's own `cryptomft_sdk.cli.main` adds one subcommand per module)
    ("cli", "crypto_stat_arb.cli", STABLE, None),
    # research (U3): EXPLORATORY fits and studies
    ("research", "new_backtest.fill_label", RESEARCH, None),
    ("research", "new_backtest.fill_model", RESEARCH, None),
    ("research", "new_backtest.fill_model_v1", RESEARCH, None),
    ("research", "new_backtest.fill_model_queue", RESEARCH, None),
    ("research", "new_backtest.fill_model_deep", RESEARCH, None),
    ("research", "new_backtest.queue_sensitivity", RESEARCH, None),
    ("research", "new_backtest.background_agent_model", RESEARCH, None),
    ("research", "new_backtest.hedge_schedule_study", RESEARCH, None),
    ("research", "new_backtest.execution.offline_hedge", RESEARCH, None),
    ("research", "new_backtest.execution.flicker_fit", RESEARCH, None),
    ("research", "new_backtest.execution.observation", RESEARCH, None),
    ("research", "new_backtest.validation.build_report", RESEARCH, None),
    ("research", "new_backtest.validation.evaluate", RESEARCH, None),
    ("research", "new_backtest.validation.fill_model_fit", RESEARCH, None),
    ("research", "new_backtest.validation.perp_taker_check", RESEARCH, None),
    ("research", "new_backtest.validation.spot_order_replay", RESEARCH, None),
    ("research", "new_backtest.fetch_tardis", RESEARCH, None),          # historical download: every download still needs the owner's yes
    ("research", "crypto_stat_arb.calibration", RESEARCH, None),
    ("research", "crypto_stat_arb.tardis_compare", RESEARCH, None),
    ("research", "crypto_stat_arb.benchmark", RESEARCH, None),
)

# Every other .py file under src/crypto_stat_arb and src/new_backtest (U4): one class each. Rules are matched in order on the path
# relative to src/ (fnmatch patterns); a file that matches no rule and is not exposed above FAILS tests/test_cryptomft_sdk_surface.py.
INTERNAL = "internal"      # shipped, not public (package inits, reached legacy helpers)
LEGACY_FILE = "legacy"     # an earlier engine kept in the tree, not on any session path, not shipped in the SDK wheel
REEXPORT = "re-export"     # a 5-line "Temporary re-export (removed in Phase F)" module in new_backtest
RETIRED = "retired"        # moves to discarded/ at T13 (after T12 and the owner's yes)
TOOL = "tool"              # a script, example or CI helper inside the core repository (not a module of the package)
RUN_OUTPUT = "run output"  # a copy of strategy code stored inside a run folder

FILE_RULES: tuple[tuple[str, str, str], ...] = (
    ("crypto_stat_arb/__init__.py", INTERNAL, "package init; exports the old SDK names until T13"),
    ("crypto_stat_arb/ems/__init__.py", INTERNAL, "package init"),
    ("crypto_stat_arb/simulation/__init__.py", INTERNAL, "package init"),
    ("crypto_stat_arb/simulation/queue_v2/__init__.py", INTERNAL, "package init (its docstring: calibrated L2 queue model, never an L3 reconstruction)"),
    ("crypto_stat_arb/strategies/__init__.py", INTERNAL, "package init"),
    ("new_backtest/__init__.py", INTERNAL, "package init"),
    ("new_backtest/execution/__init__.py", REEXPORT, "re-export of crypto_stat_arb.ems"),
    ("new_backtest/validation/__init__.py", INTERNAL, "package init"),
    ("new_backtest/queue_v2/__init__.py", INTERNAL, "package init (re-export package)"),
    ("crypto_stat_arb/sim_engine/*.py", INTERNAL, "reached only dynamically through maker_engine.load_cpp_module (sys.path) and dry_run_core; the optional C++ engine's Python side (U15b, U16)"),
    ("crypto_stat_arb/advanced_backtest/*", LEGACY_FILE, "earlier engine inside the core; imported by nothing in src/ (static graph, U15); not removed in this build"),
    ("crypto_stat_arb/altcoin_mm_v1/*", LEGACY_FILE, "earlier fill model; vendored into simulation/models.py, imported by nothing (U15); not removed in this build"),
    ("crypto_stat_arb/scripts/*", TOOL, "core repository scripts (documented tools, research module)"),
    ("crypto_stat_arb/examples/*", TOOL, "old examples; replaced by examples/sdk_end_to_end.py, retired at T13"),
    ("crypto_stat_arb/.github/*", TOOL, "CI helper"),
    ("crypto_stat_arb/runs/*", RUN_OUTPUT, "strategy code copied into a release run folder"),
    ("crypto_stat_arb/crypto_MFT_arb_platform/*", LEGACY_FILE, "stale nested copy; never edited"),
    ("crypto_stat_arb/src/*", LEGACY_FILE, "stale src snapshot inside the core repository"),
)

# The 5-line re-export modules are classified by their own text, not listed one by one (34 on 10 Dec).
REEXPORT_MARKER = "Temporary re-export"

# crypto_stat_arb/sdk.py: exposed (features, strategy, oms/risk/ledger legacy wrappers, backtest.legacy). T13a (10 Dec) moved the testnet
# adapter into crypto_stat_arb.testnet. What remains is one connected strategy runtime (StrategyRuntime needs BacktestAPI, the wrappers and
# FeatureAPI): logic (U1, never dropped) and imported by the package __init__ (T13c), so it stays until the owner decides.
RETIRE_AT_T13: tuple[str, ...] = ("crypto_stat_arb/sdk.py",)

# Constants exposed beside the public functions and classes (name -> core module). Kept short on purpose.
CONSTANTS: dict[str, tuple[str, ...]] = {
    "new_backtest.profiles": ("SWITCHES", "PROFILES_DIR", "PLATFORM_DIR", "REFERENCE_PROFILES"),
    "crypto_stat_arb.config_schema": ("SCHEMA",),
    "crypto_stat_arb.ems.venue_selector": ("ELIGIBILITY_CHECKS", "COST_TERMS", "PARENT_CHILD_CAPS"),
    "crypto_stat_arb.metrics": ("BENCHMARK_TERMS",),
}
