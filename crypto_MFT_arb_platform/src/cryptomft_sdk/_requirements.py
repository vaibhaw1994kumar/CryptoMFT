"""Requirement coverage matrix (NEW SDK BUILD U12, U17): every requirement ID of the client's documents against the capability that implements it,
the SDK name that exposes it, its state and its evidence. Data, not logic; rendered into docs/sdk_surface.md by `_generate`.

Sources, as read on 10 Dec 2026 (the client's texts are not edited):
- 15 Oct platform requirements: `docs/requirements_traceability.md` (rewritten 3 Dec, acceptance columns of the 3 Dec close-out). The project copy
  (`out/integration/Platform_Requirements_v1_15_Oct_2026.pdf`) ends at section 7; the STR, CLK and SIM ranges named by the 29 Oct review are NOT in it,
  and the 29 Oct review names SDK01-07 where the copy has SDK01-05: those rows say "text not available" (U12d, U17c: ask the owner for the full text).
- 18 Nov EMS comprehensive review: sections 1-15 from `out/integration/ems_sor_review_6dec/REVIEW_SECTIONS_1_15_7DEC.md` (counts per section, 7 Dec),
  F01-F17 from `STATUS_AGAINST_DOCS_6DEC.md` (6 Dec), sections 16-18 and the five evidence items of section 18 from the same file and the SDK plan.
- 17 Aug Minimal Requirements v2.1 (MR-01..MR-14, AT-01..AT-14) and the 29 Oct review's demonstrations: `out/integration/requirements_checklist.md`.
- 2 Nov L3 queue reconstruction guide: its acceptance invariants, same checklist (section 3).
States are as the source states them; "PROVEN" only where a run or test result file exists (3 Dec acceptance). Nothing here was re-run by this build
unless the Evidence column says so.
"""
from __future__ import annotations

# (id, source, requirement in short, where it is built, SDK module(s), state, evidence)
Row = tuple[str, str, str, str, str, str, str]

OCT15 = "15 Oct"
ROWS: tuple[Row, ...] = (
    # ---- 15 Oct platform requirements (traceability 3 Dec)
    ("GAP01", OCT15, "Engine and build identity on the target", "CI target job; release.py", "reports, cli", "Closed on the 29 Oct build; not re-run on current code", "CI job needs pushed code (now allowed, 6 Dec); not re-run in this build"),
    ("GAP02", OCT15, "Metric denominators", "simulation/latency_model.MarkoutTracker; session_replay", "reports", "Done 3 Dec, switch off (markout_fill_price_denominator)", "tests/test_markout_by_venue_role.py; acceptance_15oct/part5_tests/GAP02.xml"),
    ("GAP03", OCT15, "Target platform validated", "CI target job", "reports", "Closed on the 29 Oct build; not re-run", "U16: the compiled engine is macOS arm64 only; the Python queue model is the SDK's supported engine"),
    ("GAP04", OCT15, "Several regimes and real-order calibration", "none", "research", "NOT BUILT (needs recordings across regimes and own fills; mainnet probes)", "none"),
    ("REF01", OCT15, "Instrument master, units, rounding, minimums", "contract_master, instruments, risk PRICE_BAND", "reference, risk", "Partial: the venue's own band and max size are not held", "acceptance_15oct/part5_tests/REF01_REF04.xml"),
    ("REF02", OCT15, "Status history, funding schedule, mark and index definitions, tiers", "capabilities, instrument_status, margin", "reference", "Done 3 Dec", "tests/test_capabilities.py; part5_tests/REF02.xml"),
    ("REF03", OCT15, "Effective time and learned time per revision", "instruments (instrument_revisions.use_learned_time)", "reference", "Built, NOT IN FORCE (switch off)", "tests/test_perp_status_poll.py LearnedTimeTests; part5_tests/REF03.xml"),
    ("REF04", OCT15, "Price bands and limits per instrument", "risk, contract_master", "risk, reference", "Partial (as REF01)", "part5_tests/REF01_REF04.xml"),
    ("REF05", OCT15, "Capability matrix per venue and product", "capabilities", "reference", "Partial: Bybit authentication and UID limits ASSUMED", "tests/test_capabilities.py RequirementGapsA3Tests"),
    ("DAT01", OCT15, "Automated download and recording, resumable, quarantine", "orchestration, pipeline, live_feed", "recording, normalize", "No gap found", "part5_tests/DAT01.xml"),
    ("DAT02", OCT15, "Books, trades, marks, index, funding, status", "live_feed, derivatives (okx_derivatives switch off)", "recording", "Partial", "tests/test_perpetual_path.py; out/integration/okx_derivs/"),
    ("DAT03", OCT15, "Versioned typed envelope with epochs and sequences", "models.MarketEvent, canonical, live_feed", "normalize, config", "Done 3 Dec", "tests/test_canonical_envelope.py; part5_tests/DAT03.xml"),
    ("DAT04", OCT15, "Schema, side, unit and duplicate validation", "market_data_output, quality", "recording, quality", "Done 3 Dec", "tests/test_adapters_pipeline.py AggressorSideFlagTests; part5_tests/DAT04.xml"),
    ("DAT05", OCT15, "Venue-specific book rebuild with explicit states", "orderbook, live_feed, feed_health", "books, quality", "No gap found", "part5_tests/DAT05.xml"),
    ("DAT06", OCT15, "Immutable raw and canonical partitions, hashes, lineage, restore proof", "raw_capture, live_feed, dataset_manifest; SDK quality.verify_recording / recording_identity (U10)", "recording, quality", "Partial: hashes and identity exposed and enforced by the SDK; no backup-and-restore proof; a killed session has no session-level hash", "tests/test_cryptomft_sdk_recording.py (this build)"),
    ("DAT07", OCT15, "Venue books kept separate; freshness per component", "orderbook, strategies/arb_strategy (cross_venue_skew_clock)", "books, strategy", "Done 3 Dec, switch off in the committed v1_20", "tests/test_time_integrity.py CrossVenueExchangeTimeTests"),
    ("ECO01", OCT15, "Versioned fees and rebates on every leg", "fees, oms (fee normaliser off)", "reference, economics", "Partial: the venue's reported fee is not the source of truth", "part5_tests/ECO01.xml"),
    ("ECO02", OCT15, "Funding at settlement times; predicted against realised", "funding, funding_history, strategies/edge", "funding", "Depends on DAT02 (the funding stream)", "none proven"),
    ("ECO03", OCT15, "Borrow for spot shorts", "borrow", "accounting", "Not applicable to perpetuals: labelled", "part5_tests/ECO03_ECO05.xml"),
    ("ECO04", OCT15, "Equity, margin, tiers, liquidation, auto-deleveraging", "margin", "accounting", "Tiers ASSUMED in replay; auto-deleveraging NOT BUILT (labelled)", "part5_tests/ECO03_ECO05.xml (label only)"),
    ("ECO05", OCT15, "Balances per venue, transfers with delay and failure", "transfers", "accounting", "Built, NOT IN FORCE (no profile configures a route)", "tests/test_transfers.py"),
    ("ECO06", OCT15, "Cash and position ledgers, equity reconciliation", "ledger, economics, economics_gate", "ledger, economics", "No gap found", "part5_tests/ECO06.xml; G0"),
    ("SDK01", OCT15, "One strategy in every mode; no path around risk; simulated vs real marked", "session, config_schema; SDK run records label SIMULATED", "strategy, backtest, forward", "No gap found; this build: the SDK exposes no order-sending name outside the session (test)", "tests/test_cryptomft_sdk_safety.py (this build)"),
    ("SDK02", OCT15, "Schemas, typed examples, migration notes, config validation exits nonzero", "config_schema; docs/sdk_guide.md migration notes", "config", "Built; migration notes in docs/sdk_guide.md (this build)", "part5_tests/SDK01_SDK02.xml"),
    ("SDK03", OCT15, "Health, version, help, hashes, platforms, licences", "release.version_info, health_check; cli; scripts/sbom.py", "reports, cli", "Done 3 Dec; the SDK version is one source (cryptomft_sdk/_version.py)", "part5_tests/SDK03.xml"),
    ("SDK04", OCT15, "Lockfile, reproducible build, SBOM, checksums, rollback, CI", "pyproject, uv.lock, scripts/sbom.py, CI workflows", "packaging", "Open: CI not run on current code in this build", "T10 of this build (wheel listing, SBOM)"),
    ("SDK05", OCT15, "Versioned checkpoints and restart", "plan_store, persist_stops, restart reconcile; resilience.py NOT WIRED", "oms, forward", "Partly: resilience.py is not wired (A1 report); exposed as it is", "out/integration/req_gaps_15oct/A1_SDK05_resilience_report.md"),
    ("SDK06", "29 Oct review (SDK01-07)", "named by the 29 Oct review, not in the project copy of 15 Oct", "-", "-", "text not available", "ask the owner for the full 15 Oct text"),
    ("SDK07", "29 Oct review (SDK01-07)", "named by the 29 Oct review, not in the project copy of 15 Oct", "-", "-", "text not available", "ask the owner for the full 15 Oct text"),
    ("OMS01", OCT15, "Identities", "oms, order_state_machine, plan_store", "oms", "No gap found (mainnet not exercised)", "part5_tests/OMS01_OMS03.xml"),
    ("OMS02", OCT15, "Lifecycle states", "oms, order_state_machine", "oms", "No gap found", "part5_tests/OMS01_OMS03.xml"),
    ("OMS03", OCT15, "Journal before send, reconcile on timeout", "oms, plan_store", "oms", "No gap found", "part5_tests/OMS01_OMS03.xml"),
    ("OMS04", OCT15, "Order types, post-only, reduce-only, amend, cancel semantics", "capabilities, venue_semantics_perp, private_stream", "oms, forward", "Partial", "tests/test_perp_venue_semantics.py"),
    ("EMS01", OCT15, "Size and route on executable depth, costs, eligibility; revalidate at dispatch", "ems/layer, ems/venue_selector, strategies/arb_strategy", "ems, sor", "Partial: dynamic routing built, off in v1_20", "ems_routing_4dec/EMS_ROUTING_RESULTS.md"),
    ("EMS02", OCT15, "Rate limits by true scope, reserve for cancels", "rate_limits, execution", "risk", "Done 3 Dec, polling tier off", "part5_tests/EMS02.xml"),
    ("EMS03", OCT15, "Atomic local reservations", "ems/risk", "risk", "No gap found", "part5_tests/EMS03.xml"),
    ("MD-1 net P&L", "15 Oct metric dictionary", "Net P&L", "metrics", "reports", "Built", "docs/metric_dictionary.md"),
    ("MD-2 fill rate", "15 Oct metric dictionary", "Fill rate", "metrics", "reports", "Built", "docs/metric_dictionary.md"),
    ("MD-3 signed markout", "15 Oct metric dictionary", "Signed markout", "metrics, simulation/latency_model", "reports", "Built", "docs/metric_dictionary.md"),
    ("MD-4 shortfall", "15 Oct metric dictionary", "Implementation shortfall", "metrics.shortfall_split", "reports", "Built", "docs/metric_dictionary.md"),
    ("MD-5 exposure", "15 Oct metric dictionary", "Exposure", "metrics, risk", "reports", "Built", "docs/metric_dictionary.md"),
) + tuple(
    (f"{rng}{i:02d}", "29 Oct review", f"named by the 29 Oct review ({rng}01-{last:02d}); not in the project copy of the 15 Oct text", "-", "-", "text not available", "ask the owner for the full 15 Oct text")
    for rng, last in (("STR", 6), ("CLK", 7), ("SIM", 7)) for i in range(1, last + 1)
) + (
    # ---- 18 Nov EMS comprehensive review: sections (7 Dec counts: MET / PARTLY / OFF / NOT MET / NOT CHECKED)
    ("N18-S01", "18 Nov review", "1 Decision and scope", "-", "-", "0/0/0/1/0: NOT MET (frozen, reconciled calibration pilot)", "REVIEW_SECTIONS_1_15_7DEC.md"),
    ("N18-S02", "18 Nov review", "2 Economic benchmark and complete pair lifecycle", "metrics pair ledger, funding, strategies/edge", "reports, funding", "2/4/0/1/0", "REVIEW_SECTIONS_1_15_7DEC.md"),
    ("N18-S03", "18 Nov review", "3 Cost attribution that reconciles", "metrics cost chain, shortfall_split", "reports, costs", "6/1/0/0/1", "REVIEW_SECTIONS_1_15_7DEC.md"),
    ("N18-S04", "18 Nov review", "4 Markouts, adverse selection, opportunity cost", "simulation/latency_model, metrics", "reports", "3/2/0/1/0", "REVIEW_SECTIONS_1_15_7DEC.md"),
    ("N18-S05", "18 Nov review", "5 Tier 1: book walk, liquidity survival, holes", "simulation/impact, orderbook, venue_state, hole policy", "costs, books, strategy", "3/0/0/3/0", "REVIEW_SECTIONS_1_15_7DEC.md"),
    ("N18-S06", "18 Nov review", "6 Tier 2 and Tier 3", "simulation/impact, new_backtest/impact_fit", "costs, research", "1/2/1/0/0", "REVIEW_SECTIONS_1_15_7DEC.md"),
    ("N18-S07", "18 Nov review", "7 Calibration programme", "research fits, probe plan", "research", "0/3/0/3/0", "REVIEW_SECTIONS_1_15_7DEC.md"),
    ("N18-S08", "18 Nov review", "8 Quote policy, hedge timing, IOC caps", "ems/layer caps, oms hedge clock, ems/ioc_policy", "ems, oms", "1/3/0/1/1", "REVIEW_SECTIONS_1_15_7DEC.md"),
    ("N18-S09", "18 Nov review", "9 OMS and amend semantics", "oms, venue_semantics_perp", "oms, forward", "2/0/0/2/0", "REVIEW_SECTIONS_1_15_7DEC.md"),
    ("N18-S10", "18 Nov review", "10 Pair closing and inventory ownership", "strategy close triggers, oms close reservation", "strategy, oms", "4/1/0/1/0", "REVIEW_SECTIONS_1_15_7DEC.md"),
    ("N18-S11", "18 Nov review", "11 Residuals, dust, kill, emergency routing", "oms residual policy, risk", "oms, risk", "2/3/2/0/0", "REVIEW_SECTIONS_1_15_7DEC.md"),
    ("N18-S12", "18 Nov review", "12 Time integrity, feed protection, new regime", "time_integrity, feed_health, book_gate, rate_limits", "quality, risk, ops", "2/2/0/2/0", "REVIEW_SECTIONS_1_15_7DEC.md"),
    ("N18-S13", "18 Nov review", "13 Risk limits, fees, margin, rate capacity", "oms session limits, margin, fees", "risk, accounting", "0/5/0/1/0", "REVIEW_SECTIONS_1_15_7DEC.md"),
    ("N18-S14", "18 Nov review", "14 What the SOR should optimise", "ems/venue_selector, plan chooser", "sor, ems", "3/2/0/1/0", "REVIEW_SECTIONS_1_15_7DEC.md"),
    ("N18-S15", "18 Nov review", "15 Router modes, capital placement, capacity", "ems/venue_selector, session parents", "sor", "2/2/0/3/0", "REVIEW_SECTIONS_1_15_7DEC.md"),
    ("N18-S16", "18 Nov review", "16 Validation in three lanes", "gates, calibration block, economics gate", "backtest, reports", "Partly: calibration data-limited", "STATUS_AGAINST_DOCS_6DEC.md"),
    ("N18-S17", "18 Nov review", "17 Reproducibility, incident state, restart, delivered alerts", "release, incident_capture, persist_stops, alerting", "reports, ops, forward", "Built; no alert delivered yet", "STATUS_AGAINST_DOCS_6DEC.md"),
    ("N18-S18", "18 Nov review", "18 Release gates and five evidence items", "gates, lifecycle report, manifest; SDK reports.release_evidence (U14)", "reports", "Joins exposed by the SDK from existing files; missing joins listed", "tests/test_cryptomft_sdk_entry.py (this build)"),
    ("N18-E1", "18 Nov review s18", "Per-parent lifecycle table", "session_lifecycle_report.json, intent journal, pair economics", "reports", "Partly: the one-row-per-parent join across quotes, fills, hedge children and reservations is NOT BUILT", "reports.release_evidence item 1"),
    ("N18-E2", "18 Nov review s18", "Latency intervals at receipt, processing, send, ack, execution", "TradingSession.causal_intervals, latency_report", "reports", "Built (replay figures are the latency model, not measured)", "reports.release_evidence item 2"),
    ("N18-E3", "18 Nov review s18", "Pre-trade against realised cost, bps and USDT, missing terms, error tails", "metrics cost chain, route decisions", "reports, costs", "Partly: predicted columns are record-only", "reports.release_evidence item 3"),
    ("N18-E4", "18 Nov review s18", "Active flags, metadata, thresholds with assumed/fitted labels", "session_manifest release_identity, run record resolved switches", "reports, config", "Built", "reports.release_evidence item 4"),
    ("N18-E5", "18 Nov review s18", "Pass or fail per deployment stage with untested claims named", "economics_gate, gates (GATES.md)", "reports", "Partly: deployment-stage verdicts live in GATES.md, repository-only", "reports.release_evidence item 5"),
) + tuple(
    (f"F{n:02d}", "18 Nov review", what, where, sdk, state, "STATUS_AGAINST_DOCS_6DEC.md")
    for n, what, where, sdk, state in (
        (1, "Evidence lanes", "labels and lanes", "reports", "PARTLY"),
        (2, "Size envelope and ladder", "margin_warning stressed move; replay ladder", "risk", "PARTLY"),
        (3, "Clock and fresh data", "time_integrity, chrony", "quality", "ON"),
        (4, "Crossing post-only amend", "oms, venue_semantics_perp", "oms", "ON"),
        (5, "Paired exits and ownership", "strategy close triggers, oms reservation", "strategy, oms", "PARTLY (only the edge trigger on, 7 Dec correction)"),
        (6, "Dust bounds", "oms dust rules", "oms, risk", "ON"),
        (7, "Account risk and fees", "account checks, tiers", "accounting, risk", "PARTLY"),
        (8, "Dynamic SOR fallback and split", "ems/venue_selector", "sor", "OFF (test profiles only)"),
        (9, "Attribution", "metrics cost chain", "reports", "PARTLY"),
        (10, "Causal impact claims", "simulation/impact", "costs", "PARTLY"),
        (11, "Tier 3 consistency", "simulation/impact level 3", "costs", "OFF (level 3 refused)"),
        (12, "Perp probes", "probe plan (outside the SDK, U18a)", "research", "NOT DONE (needs mainnet)"),
        (13, "Caps and budgets", "ems/layer caps", "ems", "PARTLY (all ASSUMED)"),
        (14, "Throughput", "rate_limits", "risk", "PARTLY"),
        (15, "Exit fees, funding, marks", "metrics pair ledger, funding", "reports, funding", "PARTLY"),
        (16, "Durability and alerts", "plan_store, alerting", "oms, ops", "PARTLY (alert never delivered)"),
        (17, "Release", "gates, pins", "reports", "PARTLY (v1_20 pinned 7 Dec; no ruling on the known failures)"),
    )
) + tuple(
    (f"MR-{n:02d}", "17 Aug MR v2.1", what, where, sdk, "Implemented (MR audit; not re-run in this build)", "docs/requirements_traceability.md appendix")
    for n, what, where, sdk in (
        (1, "Venue and channel coverage", "live_feed", "recording"), (2, "Canonical market-data model", "canonical, models", "normalize"),
        (3, "Instrument / security master", "instruments, contract_master", "reference"), (4, "Historical data pipeline", "pipeline, orchestration", "normalize"),
        (5, "Deterministic multi-venue replay", "session_replay, replay", "backtest"), (6, "Signal and feature timing", "alignment, sdk FeatureAPI", "features"),
        (7, "Common OMS/EMS and routing", "session, oms, ems", "oms, ems"), (8, "Parent plan / multi-leg state", "oms, plan_store", "oms"),
        (9, "Fees, slippage and PnL", "fees, ledger", "reference, ledger"), (10, "Minimum risk", "risk, ems/risk", "risk"),
        (11, "Ledger / reconciliation", "ledger, economics", "ledger"), (12, "Monitoring, TCA, logs, alerts, SDK, versioning, credentials, restart", "monitoring, tca, structured_logging, alerting, release, credentials", "ops, reports, forward"),
        (13, "Reproducibility", "release, run records", "reports"), (14, "Performance baseline", "benchmark", "research"),
    )
) + (
    ("MR-SDK", "17 Aug MR v2.1", "Strategy SDK: stable Python SDK exposing canonical data, replay, features, portfolio, risk and OMS/EMS; minimal strategy port and API acceptance test",
     "cryptomft_sdk (this build)", "all", "Built in this build; the minimal strategy port is examples/sdk_end_to_end.py and the API acceptance test is tests/test_cryptomft_sdk_entry.py", "T11, T12 of this build"),
) + tuple(
    (f"AT-{n:02d}", "17 Aug MR v2.1", what, "-", sdk, state, ev)
    for n, what, sdk, state, ev in (
        (1, "Venue and dataset coverage", "quality", "Exists as acceptance proof", "out/integration/acceptance_15oct, acceptance_proof"),
        (2, "Raw-to-canonical normalization", "normalize", "Exists as acceptance proof", "acceptance_15oct part5_tests DAT03/DAT04"),
        (3, "Deterministic books", "books", "Exists (GAP-01: sync-gap scenario not injected)", "MR audit"),
        (4, "Instrument mapping and sizing", "reference", "Exists", "part5_tests REF01_REF04"),
        (5, "Pipeline restart and backfill", "normalize", "Exists", "part5_tests DAT01"),
        (6, "Replay reproducibility", "backtest", "Exists: two runs give one decision hash; v1_18 identity 26/26", "this build's gates"),
        (7, "Cost consistency", "costs, reports", "Exists", "part5_tests ECO01"),
        (8, "Normal routed opportunity", "oms, ems", "Exists", "acceptance_15oct part2"),
        (9, "Partial fill / reject / unwind", "oms", "Exists", "acceptance_15oct F_testnet"),
        (10, "Timeout / idempotency / restart", "oms", "Exists", "acceptance_15oct F_testnet, restart drills"),
        (11, "Rate limit / stale feed / kill", "risk", "Exists", "part5_tests EMS02"),
        (12, "Paper reconciliation", "forward", "Exists on testnet", "acceptance_15oct F_testnet"),
        (13, "Monitoring and TCA", "ops, reports", "Exists", "MR audit"),
        (14, "Performance baseline", "research", "Exists (host-calibrated, LIM-02)", "benchmark"),
    )
) + (
    # ---- 29 Oct review demonstrations
    ("D29-1", "29 Oct review", "Hedge recovery under ambiguity (partial maker fill, lost ack, late private fill)", "oms UNKNOWN chain, hedge_lifecycle", "oms", "Covered by tests and testnet drills (scripted)", "tests/test_core_hedge_scenarios.py; acceptance_15oct F_testnet"),
    ("D29-2", "29 Oct review", "Fencing: a standby must not send until egress is fenced", "resilience.py (lease, fencing token)", "oms", "NOT IN FORCE: resilience.py is not wired (SDK05)", "A1_SDK05_resilience_report.md"),
    ("D29-3", "29 Oct review", "Trade/depth order independence with two own orders", "simulation/queue_v2 invariants", "simulation", "Covered by tests", "tests/test_queue_v2_invariants.py"),
    ("D29-4", "29 Oct review", "Stale books and timers", "feed_health, book_gate, session timers", "quality, risk", "Covered by tests", "tests/test_time_integrity.py, feed-health tests"),
    ("D29-5", "29 Oct review", "Fresh-period perp validation of the final profile", "-", "research", "NOT BUILT (needs own perp fills)", "none"),
) + tuple(
    (f"L3-A{i:02d}", "2 Nov L3 guide", what, where, "simulation", state, ev)
    for i, (what, where, state, ev) in enumerate((
        ("Manifest and sample acceptance before bulk acquisition", "data_manifest, dataset_manifest", "Built", "tests/test_queue_v2_manifest.py"),
        ("Reconstructed depth agrees with reference snapshots", "queue_v2.rebuild", "Built", "tests/test_queue_v2_rebuild.py"),
        ("A trade before venue arrival never fills the order", "queue_v2, fill_engine", "Covered by tests", "tests/test_queue_v2_invariants.py"),
        ("Future observations never change earlier actions", "session replay, replay order", "Covered by the replay contract", "replay determinism tests"),
        ("Sparse timers and equal-time events follow the declared policy", "timing.equal_time_policy", "Built", "timing tests"),
        ("One print cannot fill repeated own orders beyond its quantity", "queue_v2 ledger", "Covered by tests", "tests/test_queue_v2_ledger.py"),
        ("Queue quantities nonnegative; filled + remaining = original", "queue_v2", "Covered by tests", "tests/test_queue_v2_invariants.py"),
        ("Trade-first / book-first converge without double depletion", "queue_v2", "Covered by tests", "tests/test_queue_v2_invariants.py"),
        ("A vanished level alone never produces a trade-confirmed fill", "queue_v2 (depth never fills)", "Covered by tests", "tests/test_queue_v2_invariants.py"),
        ("Snapshot/reconnect invalidates old association credit", "queue_v2", "Covered by tests", "tests/test_queue_v2_invariants.py"),
        ("Dedup keeps identical prints with different IDs", "fill_engine trade dedup", "Built", "fill-engine tests"),
        ("Own fills never mutate the historical public book", "simulation order_book own_overlay", "Built", "impact tests"),
        ("Synthetic IDs never exported as native", "queue_v2", "Not checked in this build", "-"),
        ("A reset never silently cancels a live commitment", "oms", "Built", "oms tests"),
        ("Restart recovers own orders and reconciles before new risk", "oms restart, plan_store", "Built, drilled on testnet", "restart drills"),
        ("Every fill carries order/model IDs, times, causal trade ID, budget, queue estimate, uncertainty", "fill_engine records", "Partly", "not checked field by field in this build"),
        ("Results paired with a model/settings hash and sensitivity range", "run record, release identity", "Partly (no sensitivity range by default)", "session_run_record.json"),
        ("Native L3: reaggregate order map to L2 and match snapshots", "-", "NOT BUILT (queue model v2 is a calibrated L2 queue model; L3 needs native order-ID data, a separate proposal)", "-"),
        ("End to end: predicted vs held-out actual outcomes", "-", "NOT BUILT (needs own fills)", "-"),
        ("Reliability, early/late/unfilled rates, Brier/log loss by venue, size, regime", "research validation", "Partly (spot validation only)", "new_backtest/validation"),
    ), start=1)
)


CLASSES = ("BUILT", "BUILT, NOT IN FORCE", "NOT BUILT", "NOT CHECKED", "TEXT NOT AVAILABLE")


def state_class(state: str) -> str:
    """U12: the row's class from its State text (a fixed keyword rule, applied in order). PARTLY / Partial rows are BUILT (the State says what is missing)."""
    t = state.upper()
    if "TEXT NOT AVAILABLE" in t:
        return "TEXT NOT AVAILABLE"
    if t.startswith("NOT BUILT") or t.startswith("NOT DONE") or "0/0/0/1/0" in t:
        return "NOT BUILT"
    if t.startswith("NOT CHECKED"):
        return "NOT CHECKED"
    if any(k in t for k in ("NOT IN FORCE", "SWITCH OFF", "OFF IN V1_20", "OFF (", "SWITCH OFF)", "NOT WIRED")) or t.startswith("OFF"):
        return "BUILT, NOT IN FORCE"
    return "BUILT"


def markdown() -> list[str]:
    ids = [r[0] for r in ROWS]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    out = ["## Requirement coverage matrix (U12, U17)", "",
           "Sources and their limits are in `cryptomft_sdk/_requirements.py`. A requirement with no capability is NOT BUILT; one met only with a switch off is",
           "BUILT, NOT IN FORCE. The 15 Oct STR, CLK and SIM ranges (and SDK06-07) are named by the 29 Oct review but are not in the project's copy of the",
           "15 Oct text: their rows say \"text not available\" until the owner supplies the full document.", "",
           "| ID | Source | Requirement | Where it is built | SDK module | Class | State | Evidence |", "|---|---|---|---|---|---|---|---|"]
    for r in ROWS:
        cells = list(r[:5]) + [state_class(r[5])] + list(r[5:])
        out.append("| " + " | ".join(str(x).replace("|", "\\|") for x in cells) + " |")
    counts = {c: sum(state_class(r[5]) == c for r in ROWS) for c in CLASSES}
    out += ["", f"Rows: {len(ROWS)}: " + ", ".join(f"{c} {n}" for c, n in counts.items()) + "." + (f" DUPLICATE IDS: {dup}" if dup else ""), "",
            "## Refactor list (T1; DECIDED UNDER GO-AHEAD, 10 Dec)", "",
            "- R1: APPLIED in this build (behaviour-neutral, identity-gated): `crypto_stat_arb.release.platform_dir()` is the one resolver for profiles/ and config/; config.py, ems/layer.py (3 sites), new_backtest/profiles.py (PLATFORM_DIR, PROFILES_DIR, the stressed-preset tables) and session_replay.py (instrument rules) use it. In a checkout it returns crypto_MFT_arb_platform/ as before; from an installed wheel, the package data in cryptomft_sdk/_platform/ (CMake install rule). Left as they are: backtester.py (old engine), and batch_backtest.py / market_hedge_move.py, which compute the src/ folder for a child PYTHONPATH (correct in both layouts).",
            "- R2: PARTLY APPLIED at T13a (owner 10 Dec, \"Both\"): `TestnetTransport`, `_native_liquidity`, `TestnetVenueAdapter` and `immediate_fill_testnet_transport` moved unchanged into `crypto_stat_arb.testnet`; `crypto_stat_arb.TestnetVenueAdapter` resolves lazily. The rest of crypto_stat_arb/sdk.py stays: `StrategyRuntime` depends on `BacktestAPI`, the four wrappers and `FeatureAPI`, it is logic (U1) and the package __init__ imports it (T13c). OWNER TO DECIDE: keep it as `crypto_stat_arb.sdk`, rename it (a new file name), or decouple the runtime from the old-engine wrappers (a code change).",
            "- R3: `crypto_stat_arb.cli.main(argv=None)` (it reads sys.argv today). The SDK calls it through `forward.core_cli`, which sets sys.argv for the call. Not applied (core file; one writer).",
            "- No stage was found whose logic exists only in a command-line handler: every handler calls a core function the SDK exposes; the handlers' glue (venue dispatch for funding history, argument parsing for live paper) is reached through `core_cli`.", ""]
    return out
