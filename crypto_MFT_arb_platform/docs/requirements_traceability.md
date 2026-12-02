# Requirements traceability: 15 October requirement IDs

Rewritten 3 Dec 2026 (15 Oct gap order, item C5). One row per 15 Oct requirement ID. Source of the gaps: the 15 Oct gap-check doc (claude.ai, 2 Dec 2026).
The earlier MR-01 to MR-17 table follows, unchanged, as a dated appendix.

How to read a row:
- **Status:** the state of the mechanism.
- **Where:** the file and function.
- **Evidence:** the test or drill.
- **Not verified:** what is still open.

"Ordered 2 Dec" means another order already covers the item: this table does not restate its work.

| ID | Status | Where (file, function) | Evidence (test or drill) | Not verified |
| --- | --- | --- | --- | --- |
| REF01, REF04 | Partial: platform price band and max notional checked; the venue's own band and max size are not held | `risk.py` (PRICE_BAND pre-trade check); `contract_master.py` reads the venue max size | risk tests | Ordered 2 Dec (venue max size and price band) |
| REF02 | Done 3 Dec: mark and index definitions stored as reference data, with the source | `capabilities.py` `VenueCapabilities.mark_price_definition` / `index_price_definition` | `tests/test_capabilities.py` (perpetuals record both, with a source) | OKX: not recorded (its help article could not be read from this host) |
| REF03 | Done 3 Dec: each instrument revision records when it was learned; `instrument_revisions.use_learned_time` (OFF) uses only revisions learned by decision time | `instruments.py` `InstrumentMaster.apply_status(learned_ts_ns)`, `learned_at`, `get`; `config.py`; `runner.apply_recorded_instrument_status`; `instrument_status.py` | `tests/test_perp_status_poll.py` `LearnedTimeTests` | No replay has run with the switch on |
| REF05 | Partial: authentication and recovery-API fields per venue; Binance budgets cited from `exchangeInfo` (3 Dec) | `capabilities.py` `authentication`, `recovery_api`, `rate_limits` | `tests/test_capabilities.py` `RequirementGapsA3Tests` | Bybit authentication and UID limits still ASSUMED. Cancel-on-disconnect ordered 2 Dec |
| DAT01 | No gap found: orchestration with checkpoints, retries and quarantine | `orchestration.py`, `pipeline.py` | existing tests | Not re-run 3 Dec |
| DAT02 | Partial: Binance and Bybit derivatives streams; OKX mark, index and funding built 3 Dec (`okx_derivatives`, OFF) and live-checked | `derivatives.py` `OkxDerivativeMerger`; `live_feed.py` | `tests/test_perpetual_path.py`, `tests/test_live_feed.py`; live check `out/integration/okx_derivs/` | The start refusal without the stream is ordered 2 Dec; 29 Oct has no stream |
| DAT03 | Done 3 Dec: `connection_epoch` and `reference_data_version` on the envelope (additive; book 1.3.0, trade 1.2.0); old recordings load | `models.py` `MarketEvent`, `TradeEvent`; `live_feed.py` `_stamp_envelope`; `canonical.py` | `tests/test_canonical_envelope.py` `EnvelopeEpochAndReferenceVersionTests`; v1_18 identity unchanged by B5 | No recording made with it yet |
| DAT04 | Done 3 Dec: the raw trade flag to aggressor side, one test per venue, citing the docs | `market_data_output.py` `normalize_binance_trade`, `normalize_bybit_trades`, `normalize_okx_trades` | `tests/test_adapters_pipeline.py` `AggressorSideFlagTests` | Binance "m" means buyer-is-maker, so the aggressor sells: that reading is inferred, not quoted |
| DAT05 | No gap found: venue-specific book rebuild with explicit states | `orderbook.py`, `live_feed.py` | existing tests | Not re-run 3 Dec |
| DAT06 | Open: no backup-and-restore proof | manifests, hashes and lineage exist (`dataset_manifest.py`) | none | C3, on the VM, after the push |
| DAT07 | Done 3 Dec: `arb.cross_venue_skew_clock` "exchange_corrected" (OFF): the core book keeps the exchange stamp, and the venue offset comes from the server-time probe | `orderbook.py` `last_exchange_ts_ns`; `strategies/arb_strategy.py` `_cross_venue_skew_exceeded`, `ArbSessionStrategy.set_venue_clock_offsets`; `paper_live.py` | `tests/test_time_integrity.py` `CrossVenueExchangeTimeTests` | Replay has no offsets (0, counted); no run with it on |
| ECO01 | Partial: the venue's reported fee is not yet the source of truth | `oms.py` (interim rule) | existing tests | Ordered 2 Dec (venue fees) |
| ECO02 | Depends on DAT02: without the stream the predicted-funding term falls back to zero | `funding.py`; `strategies/edge.py` | existing tests | OKX settled history downloaded 3 Dec (274 settlements) |
| ECO03 | Not applicable to perpetuals: labelled | `profiles.py` `REQUIREMENT_SCOPE`, in every session manifest (`manifest.requirement_scope`) | `tests/test_transfers.py` `RequirementGapsC4Tests` | none |
| ECO04 | Not modelled (auto-deleveraging, insurance fund): labelled; tiers ASSUMED in replay | `margin.py`; `profiles.py` `REQUIREMENT_SCOPE` | as ECO03 | none |
| ECO05 | Engine done; not exercised by the candidate profile: labelled, with one scenario test (a delayed transfer that fails) | `transfers.py` `TransferEngine` | `tests/test_transfers.py` (lifecycle, and `test_a_delayed_transfer_that_fails`) | No profile configures a route |
| ECO06 | No gap found: ledger, equity bridge, funding reconciliation | `ledger.py`, `economics.py` | existing tests, G0 | Not re-run 3 Dec beyond the v1_18 identity |
| SDK01, SDK02 | No gap found: one strategy and runtime in every mode; unknown config keys refused | `session.py`; `config_schema.py` | existing tests | none |
| SDK03 | Done 3 Dec: `version` and `health` commands, and licences in the SBOM | `release.py` `version_info`, `health_check`; `cli.py`; `scripts/sbom.py` `_licence` | `tests/test_release.py` `HealthAndVersionTests`; `tests/test_sbom.py` | `crypto_stat_arb.__version__` is still "0.1.0" while the build is 0.3.0 (the `version` command reports both) |
| SDK04 | Open: CI has not run on the current code; the VM is deployed by syncing, not from a built release | CI workflow; `scripts/sbom.py`; `release.py` | none on current code | C2, after the push (needs the owner's yes) |
| SDK05 | Report only (A1): `resilience.py` is not wired; the owner decides wire or retire | `resilience.py` | `out/integration/req_gaps_15oct/A1_SDK05_resilience_report.md` | Two sessions on one account are not prevented |
| OMS01 to OMS03 | No gap found | `oms.py`, `order_state_machine.py` | existing tests and drills | Mainnet not exercised |
| OMS04 | Partial 3 Dec: a per-venue `replace_queue_priority` field (no venue's docs state it: assumed LOSES); OKX cancelSource 31 classified as a post-only reject (`okx_postonly_cancel_source`, OFF) | `capabilities.py`; `venue_semantics_perp.py` `map_stream_update`; `private_stream.py` | `tests/test_perp_venue_semantics.py` `OkxPostOnlyCancelSourceTests` | The switch is a router argument and is not yet in the session config. The crossing amend (drill 2 Dec, S5): accepted, stayed live, unfilled; its post-amend price was not recorded |
| EMS01 | Partial: size-to-cap and dynamic routing built but off or unwired | `ems/` | existing tests | Ordered 2 Dec (routing, stress harness) |
| EMS02 | Done 3 Dec: polling in the lowest scoped-limiter tier (`oms.rate_limits.poll_limited`, OFF) | `rate_limits.py` POLLING, `admit_batch`; `execution.py` `admit_poll`; `paper_live.py` `_admit_polls` | `tests/test_rate_limits.py` `PollingTierTests` | The feed service's REST snapshots and reconcile polls are not under it. Stress under burst is ordered 2 Dec |
| EMS03 | No gap found | `ems/` | existing tests | none |
| GAP01, GAP03 | Closed on the 29 Oct build; not re-run on current code | CI target job | 29 Oct | Re-run with C2 |
| GAP02 | Done 3 Dec: decomposed markouts also on the fill-price denominator (`markout_fill_price_denominator`, OFF); the old mid figures kept beside them, both labelled | `simulation/latency_model.py` `MarkoutTracker`; `new_backtest/session_replay.py` | `tests/test_markout_by_venue_role.py` `MarkoutFillPriceDenominatorTests` | No run with it on |
| GAP04 | **Open**: needs recordings across several market regimes and the first mainnet probes | none | none | Everything |

---

## Appendix (dated): the MR-01 to MR-17 table, as of 1 Nov 2026

Kept unchanged for reference. Several statements in it are out of date: for example, testnet has since been exercised.

| Requirement | Phase 1 status | Evidence |
| --- | --- | --- |
| MR-01 Venue/channel coverage | Implemented core | Concurrent Binance and Bybit public L2 WebSockets, Binance REST snapshot, configurable spot/linear endpoints and bounded reconnect |
| MR-02 Canonical market data | Implemented | Frozen v1.2 envelope, published JSON Schema, Binance/Bybit samples, same-object strategy/recorder fan-out and raw references |
| MR-02B Book integrity | Implemented | Snapshot/delta buffering, duplicate/out-of-order counters, gap recovery, checksum validation, price-jump (with confirmation) and wide-spread `PRICE_ANOMALY`, malformed-level `INVALID_DATA` with resync, trade-print validation, explicit states and strategy cancel/suspend gate (`tests/test_execution_realism.py`) |
| MR-02C Time handling | Implemented | Timestamp dictionary, recorded-time ordering, cross-venue skew, impossible latency, feed age, host-offset estimate (low quantile + `HostClockAligner` plausibility filter) that tolerates clock skew but blocks residual negative latency |
| MR-03 Security master | Implemented | Effective-dated instrument versions, append-only status/rule events, public Binance/Bybit status poller (`instrument-status`, live paper), timestamped lookups on the order path |
| MR-04 Historical pipeline | Implemented core | Pre-parse wire WAL, raw immutable sessions, rotating canonical partitions, checksums, manifests, quarantine, lineage trace and durable partition orchestration |
| MR-04B Pipeline orchestration | Implemented | Idempotent commit log, atomic checkpoints, retries, deterministic backfill, late-data reopening, partition states, continuous restart and persistence lag |
| MR-04C Data-quality gate | Implemented | Consolidated counts, configurable health flags, fail-closed approval report, limitations and hash-chained defect log |
| MR-05B Cross-venue alignment | Implemented | Immutable k-way merge, per-input eligibility trace, shared strategy/route policy, source-state fingerprint and reproducible replay |
| MR-05 Deterministic replay | Implemented | Stable sort, book hashes, seeded latency draws, in-flight arrival matching, drain horizon, replay test |
| MR-06 Signal timing | Implemented | Receive-time evaluation, age gate, drawn strategy/risk latency before dispatch, versioned point-in-time features with `LookaheadError` guard |
| MR-07 Common OMS/EMS | Implemented | Versioned submit/cancel/replace API, one `TradingSession` for backtest/live paper/testnet with fail-closed execution-mode labels, per-venue per-stage latency model (entry, ack, fill, cancel), liquidity consumption, explicit IOC remainder cancel, `order_trace.jsonl` and `order_timestamps.jsonl` |
| MR-07B Routing control | Implemented core | Strategy eligible venues/priority/maker-taker intent, safe route overrides, account/venue health, rate-limit headroom, order/instrument/book support checks and two-venue override test |
| MR-08 Parent plan persistence | Implemented core | SQLite WAL parent/child snapshots and lifecycle events, pre-contact dispatch intent, nonterminal restart recovery, duplicate suppression, venue-state reconciliation, and normal/partial/restart tests |
| MR-08B Coordinated dispatch | Implemented | Documented deterministic two-leg sequencing, independent child dispatch/callback measurements, monotonic timestamps and parent state-transition ledger |
| MR-08C OMS/EMS state machine | Implemented | Lifecycle through ack/partial/fill/reject/timeout, report deadlines with venue query (never resend), no hedge or close while a child is in flight, unknown or unconfirmed, working-order cancel before close, one reducer for callback/private/REST/timer inputs, `CLOSED` sole terminal state |
| MR-08D Rate limits and throttles | Implemented | Explicit reject/queue/delay simulation, bounded deterministic FIFO release, per-venue usage/headroom/action telemetry, idempotent pending requests, OMS risk retention, burst and disabled-control-state tests |
| MR-08E Residual and unwind | Implemented | Size/time bounds, hedge priority, passive/normal/aggressive unwinds that travel with latency, new-risk hold during breach, kill-switch escalation after `kill_after_ms`, flat/bounded completion tests |
| MR-08F Legging controls | Implemented | Per-child one-sided marked notional, residual size/duration checks, explicit remaining-hedge or unwind action, risk-reducing global/venue/rate-limit override ledger, and controlled binding multi-leg test ending flat |
| MR-09 Fees/slippage/PnL | Implemented | Effective-dated maker/taker/rebate fee schedule, maker fees for post-only children, depth fills at arrival, gross/net PnL, fees never regress on reconciliation |
| MR-10 Minimum risk | Implemented core | Atomic package reservation for notional, cash, margin, position, residual and message capacity; shared simulation/paper account snapshots; reconciliation-triggered kill switch; zero-partial-admission and fail-closed account/control tests |
| MR-10B Pre-trade validation | Implemented | Immutable package matrix for instrument/status, price-band, tick/lot/minimums, platform/venue/strategy limits, live-data validity/age, venue/account/strategy controls and paper cash/margin; zero-dispatch rejection and one explicit test per limit |
| MR-10C Gross/net/venue limits | Implemented | Ledger-derived marked exposure for strategy gross/net, canonical instrument gross and venue gross; global and key-specific limits; projected all-or-none admission, utilization/binding telemetry, durable breach/recovery transitions and kill-switch activation |
| MR-10D Stale/invalid feed control | Implemented | No opportunities or ordinary routes from non-valid/over-age books; venue `RISK_REDUCING_ONLY` mode, venue-scoped cancellation without storms, preserved hedge/unwind work, valid-book routing requirement, automatic snapshot recovery and feed-stall/recovery tests |
| MR-10E Kill switches | Implemented | PM/source/reason activation audit, immediate strategy admission stop, adapter-resting and EMS-queued cancel-all, explicit risk-reducing continuation policy, PM-facing status artifact, latest-approved-reconciliation/exposure/venue recovery lock and demonstrated kill/reset test |
| MR-10F Margin / collateral | Implemented | Derivative/leveraged applicability, marked initial and maintenance margin, configurable liquidation buffer, local and venue-reported balance monitoring, warning/breach transitions, fail-closed control, margin-state reconciliation, schema/sample and focused tests |
| MR-11 Ledger/reconciliation | Implemented | Correlated submit/ack/partial/fill/cancel/reject/timeout/control ledger, cumulative-fill idempotency, average-cost position/PnL/capital reconstruction, restart reservation rehydration, REST/private convergence, missing/extra/late-fill and conflicting-state detection, venue-scoped suspension/resolution, incomplete-opportunity gating, mandatory pre-close and end-of-run reports |
| MR-12 Pipeline monitoring | Implemented core | Unified replay/batch/live job state, data freshness, partition completeness, gap/book validity, canonical/instrument version, replay speed, reconnect/stale and persistence-lag metrics; configurable thresholds, atomic JSON dashboard payload and Prometheus exposition |
| MR-12B Strategy/execution monitoring | Implemented | Correlated opportunity count/expected edge, routes, order states and fill/reject/cancel outcomes, residual, child latency, gross/fee/net PnL, rate-limit utilization, connector health, ledger positions/balances, margin and kill state in the shared JSON/Prometheus envelope; end-to-end two-venue paper-simulation test |
| MR-12C Basic TCA | Implemented | Deterministic per-run and UTC-daily paper reports grouped by venue/instrument/order type for fills, signed decision-price slippage, fees, rejects, residual/unwind and missed packages; canonical SHA/source-event/raw-reference lineage, schema/sample, repeated-calculation test and shared pipeline/Prometheus publication |
| MR-12D Structured logs | Implemented | Versioned connector/paper-host envelope with source event/raw, feature, opportunity, risk/reservation, parent, child, request and route IDs; synchronized JSONL plus indexed SQLite, exact/text query CLI, pipeline/Prometheus severity metrics, automatic expanded failed traces and controlled rejection sample/test |
| MR-12E Alert ownership | Implemented | Named owner, severity, response target/expectation and research-hours coverage for failed ingestion, invalid book, replay failure, risk breach and all fallback paper alerts; explicit failed-job detection, Prometheus owner/type counts, published matrix and forced-alert control test |
| MR-12F Strategy SDK | Implemented | SDK 1.2: canonical data, replay, versioned point-in-time features with lookahead guard, portfolio, RMS, OMS/EMS, opt-in latency, testnet adapter with order query/timings/unknown-state handling, advanced backtesting |
| MR-12G Versioning / configuration | Implemented | Content-addressed immutable snapshots and explicit versions for strategy code, feature definitions, models, parameters, data manifest and simulator config; build/runtime environment, named approval/deployment owners, manifest/artifact verification, hash-chained activation audit, atomic active pointer and tested known-release reproduction/rollback |
| MR-12H Minimal credential security | Implemented | Zero-credential offline backtest enforcement, recursive plaintext-secret config rejection, production external secret-manager boundary, explicit venue/environment least privilege, permanent withdrawal prohibition, ephemeral testnet adapter injection with best-effort zeroization, versioned rotation/revocation, hash-chained secret-free access/change audit, schemas/sample and lifecycle acceptance tests |
| MR-12I Restart resilience | Implemented | SQLite WAL heartbeat lease, monotonic fencing token and single order owner; bounded connector auto-reconnect; exact stream checkpoint replay; durable nonterminal parent/order restoration; reconnect plus OMS/RMS approval before new-risk resume; open-order process-restart test with zero duplicate dispatch |
| MR-13 Reproducibility | Implemented | Input hashes, config snapshot, deterministic hash |
| MR-14 Performance baseline | Implemented | `benchmark` CLI: replay and end-to-end throughput, feed-to-strategy / strategy / route-decision p50/p99, paper per-frame overhead, peak RSS, config thresholds with PASS/FAIL |

| MR-15 Live paper forward test | Implemented | `live-paper`: live public books drive the shared session (`INTERNAL_PAPER`), timers before each book update, paper timestamps, replayable canonical events, full artifact set |
| MR-16 Replay-vs-paper calibration | Implemented | `compare-runs` metric/latency tolerance report (`CONSISTENT`/`DIVERGED`/`INSUFFICIENT_SAMPLE`); `calibrate-latency` log-space lognormal+tail fit with goodness of fit |
| MR-17 Venue testnet | Implemented, mock-verified | Binance Spot Testnet and Bybit v5 transports with credential-broker injection, testnet-host allowlist, order query and cancel; not yet exercised against live testnets |

This is a research foundation, not a live-capital release.
