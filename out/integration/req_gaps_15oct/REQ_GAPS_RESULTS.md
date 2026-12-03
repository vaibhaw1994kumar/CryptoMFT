# 15 Oct requirement gaps (owner's order, 3 Dec): results

Built on 3 Dec 2026 by the Part C session, in this order: A1 report, A2, A3, B1 to B4, B5 alone, B6, B7, C1, C4, C5. C2 and C3 wait for the push and the VM.

**Committed 3 Dec on the owner's "Yes, commit them" (typed in this chat), one commit per item. Not pushed; nothing done on the VM.**

Each item's commit was made from only that item's hunks. Its exact staged trees (core index + outer index, exported) passed that item's tests before it was committed.

| Item | Core | Outer |
|---|---|---|
| A2 | 5d689b6 | 8f40273 |
| A3 | 3486d0b | 118f9a2 |
| B1 | 81f489a | 832dfe8 |
| B2 | e104a5a | 0ef4a6f |
| B3 | fb35066 | ed331c6 |
| B4 | (none) | d13efe0 |
| B5 | becd56a | 529c321 |
| B6 | 2442c2a | 670bd5c |
| B7 | 7714a6e | 418a263 |
| C1 | bf5e91d | 40afddf |
| C4 | (none) | 2298d59 |
| C5 | e42c280 | 61627ca |
| A1 report, results, gate records | (none) | this folder's commit |

Notes on the per-item checks:
- **C1 needed a rerun.** Its staged-tree run first showed 8 failures, and the helper's `| tail` hid the exit code, so the commit went ahead. All 8 were "no such file: uv.lock", because the export had left out `pyproject.toml` and `uv.lock`. With them, the same C1 tree passes 16 of 16. The helper now includes both files and stops on any failure. Every other item passed on its first run.
- **Session-replay tests in the staged trees:** 101 are skipped there because the export has no data folders. They ran and passed in the batch gates (`gates_final`).
- **A different HEAD:** the build session committed `534d68f` (`cli.py`, `cycle_report.py`) after the final gate. The per-item trees were built on that HEAD.

Every behaviour change sits behind a switch that is OFF by default. v1_18 is pinned, and its YAML is unchanged.

## Gates (per batch, each on a frozen copy)

Each frozen copy is outer HEAD + core HEAD + only this session's changed files. The build session's uncommitted work is excluded.

| Batch | Targeted tests | v1_18 3-hour identity (26 files) | G0 |
|---|---|---|---|
| A (A2, A3) | 35 passed (rate limits and capabilities) | 25 equal; `session_limits_and_stops.json`: label only (see below) | PASS 31/31 |
| A + B1–B4 | 251 passed | as A | PASS 31/31 |
| + B5 alone | 111 passed (envelope, live feed, adapters) | **B5 changes nothing**: still only the A3 label | PASS 31/31 |
| + B6, B7 | 517 passed | as A | PASS 31/31 |
| + C1, C4, C5 | 546 passed (`gates_C/`) | 24 equal; two files differ, labels only (below) | PASS 31/31 |
| **FINAL, after the review fixes** (A2, B1, B5, B7 below) | **553 passed**, 0 failed (`gates_final/targeted_tests.log`) | 24 equal; the same two label-only files (`gates_final/identity_diff.txt`) | PASS 31/31 |

**The v1_18 identity differences: labels only, both intended.**
1. `session_limits_and_stops.json`: `limits_that_bound.rate_limiter.buckets[0..2].status` changes from ASSUMED to DOCUMENTED for the three Binance buckets (A3: the values are now cited). No limit value changed.
2. `session_manifest.json`: the new key `manifest.requirement_scope` (C4: the ECO03, ECO04 and ECO05 labels). It is the only differing leaf, with `run` and `release_identity` excluded as usual.

No order, fill, ledger, economics, decision or signal file changed. **Owner decision:** accept the two and re-pin `identity_baselines_28nov/v118_off_3h`, or keep the old labels.

Records: `gates_A/`, `gates_B1_B4/`, `gates_B5/`, `gates_B6_B7/`, `gates_C/`, `gates_final/`. Each holds the run script, `identity_diff.txt`, `g0_hashes.txt` and the logs.

## Items

| Item | Status | Files changed | Tests added | Not checked |
|---|---|---|---|---|
| **A1** SDK05 | **Report** (`A1_SDK05_resilience_report.md`). `resilience.py` is used nowhere on the live path. Without it: no guard against two sessions on one account, and no warm-up gate after a restart. **Recommendation:** wire the owner lease behind a switch, plus a client-order-id owner prefix (a local SQLite lease cannot fence a Mac session from a VM session), plus a warm-up gate; retire the rest. **Needs the owner's choice.** | none | none | No restart drill; `test_restart_resilience.py` not re-run |
| **A2** EMS02 | **Done.** A new lowest tier, POLLING: 0.5 of each window, and it always leaves 4 requests free. The instrument-status poller and the server-clock probes ask the router's scoped limiter first; a refused venue is skipped that round and recorded. Switch `oms.rate_limits.poll_limited` (OFF). | core `rate_limits.py`, `execution.py` (`admit_poll`), `paper_live.py` (`_admit_polls`), `instrument_status.py` (`fetch(venues)`), `session.py` (2 lines), `config_schema.py`, `capabilities.py` | `test_rate_limits.py` `PollingTierTests` (6) | The feed service's own REST calls (snapshots, `rest_reconcile`) are not under it. No burst stress (ordered 2 Dec). Written before its tests, against the order's tests-first rule. |
| **A3** REF05 | **Done.** `authentication` and `recovery_api` per venue; Binance spot and futures budgets now DOCUMENTED from the venues' own `exchangeInfo` `rateLimits` (read 3 Dec), plus the spot RAW_REQUESTS limit. | core `capabilities.py` | `test_capabilities.py` `RequirementGapsA3Tests` (3) | Bybit authentication and UID limits stay ASSUMED (not re-read). OKX authentication comes from the K3 transport, not re-read. Binance's trade docs pages did not render. |
| **B1** REF03 | **Done.** `learned_ts_ns` beside each revision's effective time (poller: the poll time; recorded log: the row's; config: `learned_at`). Switch `instrument_revisions.use_learned_time` (OFF): a lookup at a decision time skips revisions learned later. | core `instruments.py`, `config.py`, `config_schema.py`, `runner.py`, `instrument_status.py` | `test_perp_status_poll.py` `LearnedTimeTests` (5) | No replay with the switch on |
| **B2** REF02 | **Done.** `mark_price_definition` and `index_price_definition` per perpetual, with the source URL (Binance FAQ; Bybit help centre; read 3 Dec). OKX: **NOT RECORDED** (the help article is unreadable from this host). | core `capabilities.py` | `test_capabilities.py` (1) | OKX definitions |
| **B3** OMS04 | **Partial** (the switch is not yet settable from config: see Review fixes 6). A per-venue `replace_queue_priority` field: no venue's API docs state it (Bybit and OKX amend pages read; Binance's did not render), so it records NOT_STATED, assumed LOSES; Binance spot keep-priority on a quantity decrease is ASSUMED. OKX cancelSource 31 ("The post-only order will take liquidity in taker orders", v5 docs) is a post-only REJECT behind the router switch `okx_postonly_cancel_source` (OFF). **The crossing amend** (drill 2 Dec, S5): OKX accepted the amend of a resting post-only to a crossing price; the order stayed live, unfilled, and ended only on our own cancel (cancelSource 1). Its price after the amend was not recorded. | core `capabilities.py`, `venue_semantics_perp.py`, `private_stream.py` | `test_perp_venue_semantics.py` `OkxPostOnlyCancelSourceTests` (4) | The switch is a router argument and is not yet in the session config. Whether OKX applied the crossing price is unknown. |
| **B4** DAT04 | **Done.** One test per venue, quoting the docs. Binance `m` "Is the buyer the market maker?" (true means the aggressor SELLs, an inference). Bybit `S` "Side of taker". OKX `side` "Trade side of taker". The code already mapped all three correctly. | none (tests only) | `test_adapters_pipeline.py` `AggressorSideFlagTests` (3) | none |
| **B5** DAT03 | **Done.** `connection_epoch` and `reference_data_version` ("instruments@<effective_from_ns>") on `MarketEvent` and `TradeEvent`, ADDITIVE; envelope schema 1.3.0 (book) / 1.2.0 (trade). Both JSON schema copies widened (1.2.0 or 1.3.0; the fields are optional). Old recordings load (0 / ""). The live service stamps both. **Every trading, ledger and economics file of the v1_18 identity is unchanged by B5** (gates_B5). | core `models.py`, `canonical.py`, `live_feed.py` (`_stamp_envelope`), `docs/schemas/canonical_event_envelope.schema.json`; outer `docs/schemas/canonical_event_envelope.schema.json` | `test_canonical_envelope.py` (5; one existing assertion updated to the new enum) | No recording made with it yet; the schema's venue enum still lacks OKX (a pre-existing gap) |
| **B6** GAP02 | **Done.** `captured_fp_bps`, `adverse_fp_bps`, `m_fp_bps`, `net_fp_bps` on the fill-price denominator, beside the m0 figures, with a `denominators` label in the summary. Switch `markout_fill_price_denominator` (OFF), registered as a profile switch. | core `simulation/latency_model.py`; outer `new_backtest/session_replay.py`, `backtester.py` (config field), `profiles.py` (Switch) | `test_markout_by_venue_role.py` `MarkoutFillPriceDenominatorTests` (3) | No run with it on |
| **B7** DAT07 | **Done.** The core book keeps `last_exchange_ts_ns`. `arb.cross_venue_skew_clock` "exchange_corrected" (default "receive") compares the venues' own stamps, each moved onto the host clock by the server-time probe's offset; a missing stamp falls back to receive time, and an unmeasured offset counts as 0; both are counted. | core `orderbook.py`, `strategies/arb_strategy.py`, `paper_live.py` | `test_time_integrity.py` `CrossVenueExchangeTimeTests` (5) | Replay has no offsets; no run with it on |
| **C1** SDK03 | **Done.** `crypto-stat-arb version [--profile]` gives package name and version from the build, both repos' commits and dirty counts, a core source-tree sha256, profile hashes (v1_18 = `f2f2f096…`, its pin), Python ABI (`cpython-312-darwin`), OS and architecture, and dependency versions. `crypto-stat-arb health` runs local checks only: PASS here. The SBOM now lists each runtime component's licence from its installed metadata, and names those without one. | core `release.py`, `cli.py`; outer `scripts/sbom.py` | `test_release.py` `HealthAndVersionTests` (4); `test_sbom.py` (1 new, 1 updated) | `crypto_stat_arb.__version__` is still "0.1.0" while the build is 0.3.0 (both are reported); licences depend on the build environment |
| **C2** SDK04 | **Not done:** after the push (needs the owner's yes), on the VM | none | none | everything |
| **C3** DAT06 | **Not done:** on the VM, after the push | none | none | everything |
| **C4** | **Done.** ECO03 NOT_APPLICABLE, ECO04 NOT_MODELLED, ECO05 NOT_EXERCISED, held once in `profiles.REQUIREMENT_SCOPE` and written into every session manifest. One transfer scenario: a delayed transfer that fails at its confirmation. The pinned v1_18 profile is **not** edited. | outer `new_backtest/profiles.py`, `session_replay.py` | `test_transfers.py` `RequirementGapsC4Tests` (2) | v1_19 (the next candidate) is ordered elsewhere; it should carry the same labels |
| **C5** | **Done.** `docs/requirements_traceability.md` (both copies, identical): one row per 15 Oct ID (status, file and function, test or drill, not verified), GAP04 stated open, and the MR table kept as a dated appendix. | outer `docs/requirements_traceability.md`; core `docs/requirements_traceability.md` | none | Rows marked "existing tests" were not re-run beyond the gates above |

## Not checked across the order

- G1 and G3 were not run (the current gate rule).
- No mainnet key or order was used. No VM action. The live calls were Binance `exchangeInfo` (2 public GETs, for A3) and the OKX and Bybit docs pages (for B2, B3, B4).
- The build session committed during this work. Its `d922b88` picked up my two A2 lines in `session.py`, and its `d3b4343` removed them again. All gates ran against core `d3b4343` plus only this session's files.


## Review fixes (made before the final gate)

A second read of the work found four faults and two labelling issues. All are fixed or labelled, and the final gate ran after them.

1. **B7 was inert on the real run paths.** The exchange stamps were fed only inside `float_books`. A runtime that passes `view_books` (the replay's feeder views) never calls it, so every decision fell back to receive time. **Fix:** one helper, `ArbSessionStrategy._floats`, feeds the stamps from the CORE books on every decision path (`evaluate`, `quote_targets`, `quotes_to_withdraw`) before it reads the float books. A book with no stamp now drops the older stamp instead of reusing it. **Test:** `test_the_decision_path_feeds_the_stamps_even_with_persistent_view_books`.
2. **A2: a clock probe charged its admitted venues even when another venue was refused,** and then waited 300 s, which could age the clock gate. **Fix:** the clock probe is admitted all or nothing across venues (a room check first, nothing charged on a refusal), and a refused probe is retried after 10 s (ASSUMED). **Tests:** `test_a_clock_probe_is_all_or_nothing_across_venues`, `test_a_throttled_clock_probe_retries_soon`.
3. **B1: with the switch on, `apply_status` could build a new revision on a stale base** when revisions were learned out of order, dropping a change. **Fix:** the new revision is built on the revision in force at its effective time, with the learned-time filter off. **Test:** `test_revisions_learned_out_of_order_build_on_the_one_in_force`.
4. **B5, three checks:**
   - REST snapshot events were recorded without the new fields. **Fix:** stamping moved to the single recording point, `_apply_and_record`, so websocket and REST events alike get them.
   - `runner.py` counted every non-1.2.0 event as a `schema_mismatch`. **Fix:** it now accepts 1.2.0 and 1.3.0; old data gives the same count.
   - The live feed's version report now says 1.3.0.
   - **End-to-end test:** a recorded part, written by the live service on fake websockets, is read back by the replay's own `iter_recorded_events` with both fields intact (`test_a_recorded_part_keeps_the_epoch_and_reference_version_through_the_replay_reader`).
   - **Not changed:** `orchestration.py` still writes a hard-coded "canonical_schema_observed: 1.2.0" in its report. That is now inaccurate for new recordings: a report string, listed here, not fixed.
5. **C4's labels were checked against every WORKING profile:** 17 profiles, all perpetual on both venues, none with a transfer route, a spot leg or borrowing. The static labels are true for all of them.
6. **B3 is PARTIAL, not done.** Its switch (`okx_postonly_cancel_source`) is a `PrivateStreamRouter` constructor argument, and no config or profile can set it yet. Wiring it into the paper and testnet session config is open.

## Commits: how each per-item commit will be checked

Only the batch tips were gated. Several files carry more than one item, and the build session is committing in the same repos. So, for each item, after the owner's yes:
- stage only that item's hunks and its tests, through a patch on the index;
- export that index (`git write-tree`, then `git archive` of that tree) and run the item's targeted tests on it;
- check that each file's HEAD still equals this session's base, and that nothing else is staged.

An item whose own tree fails is not committed; that is reported.

## Commits waiting for the owner's yes (one per item)

Core files per item:
- A2: `rate_limits.py`, `execution.py`, `paper_live.py` (A2 hunk), `instrument_status.py` (fetch), `session.py`, `config_schema.py` (rate_limits keys), `capabilities.py` (scoped_rate_limiter signature);
- A3: `capabilities.py`;
- B1: `instruments.py`, `config.py`, `config_schema.py`, `runner.py`, `instrument_status.py`;
- B2 and B3: `capabilities.py`, `venue_semantics_perp.py`, `private_stream.py`;
- B5: `models.py`, `canonical.py`, `live_feed.py`, the core schema;
- B6: `simulation/latency_model.py`;
- B7: `orderbook.py`, `strategies/arb_strategy.py`, `paper_live.py` (B7 hunk);
- C1: `release.py`, `cli.py`;
- C5: `docs/requirements_traceability.md`.

Outer files: the tests above, `scripts/sbom.py`, `new_backtest/session_replay.py`, `backtester.py`, `profiles.py`, the outer schema and traceability copies, and this folder.

Several files hold more than one item: `capabilities.py` (A2, A3, B2, B3), `paper_live.py` (A2, B7), `config_schema.py` (A2, B1) and `instrument_status.py` (A2, B1). Each per-item commit would stage only that item's hunks, through patches on the index.

## After the commits, 3 Dec

- **A1, the owner lease** (owner: "Wire the lease"): core 8cc2595, outer 5233e13.
  - `--owner-lease PATH --owner-lease-account NAME`, OFF by default.
  - Before any order, the live session takes `RestartCoordinator`'s per-account lease. While another owner holds it, the session does not start.
  - It renews the lease every third of its length.
  - A lost or fenced lease trips the kill switch with keep_risk_reducing, latched.
  - The lease is released at the end, with the new `RestartCoordinator.release`.
  - The lease fences processes on one host only. The cross-host order-id owner prefix is NOT built.
  - The existing `tests/test_restart_resilience.py` passes (25, plus 4 new).
- **The full suite was run once (8 workers) on the staged tree.** It caught two misses of mine, both fixed:
  - **B5 follow-up**, core aae29e1: since B5, the recorder wrote `connection_epoch 0` and `reference_data_version ""` on every event, which broke the pinned recorder bytes in `tests/test_live_feed_a9.py`. The fields are now written only when stamped. Unstamped bytes are identical to before B5, and the A9 pins pass unchanged.
  - **B7 follow-up**, core f0d1787 / outer 3a3fcfd: a config without the field now reads as "receive" (`tests/test_session_breaker.py`), and `arb.cross_venue_skew_clock` is registered in `profiles.SWITCHES` (`tests/test_single_candidate.py` guard).
- **Full-suite result:** 100 failed and 1 error, against 95 failed and 1 error for the same tests on the tree before the gap commits. The difference:
  - the 2 B7 failures, fixed;
  - 3 `platform_kit` performance-limit tests, which fail under 8 workers and pass when run alone (timing).
  - No other new failure.
