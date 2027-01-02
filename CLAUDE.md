# CryptoMFT: project guide for Claude Code

Cross-venue perpetual arbitrage: Bybit linear perp (maker, PostOnly) hedged on Binance USD-M perp (taker), SOLUSDT.
Goal of the backtester: accurate, reliable replay and simulation. A realistic loss beats a fake profit.

## Read this first: extend, don't create

Before writing any new file:
1. Search `crypto_MFT_arb_platform/src/` for the job. Use the map below, then grep.
2. If a module already does the job, change that module.
3. If nothing fits, say so and ask the owner before creating a new source file.
4. If two modules do the same job, say so. Do not add a third.

**How to show it (owner, 5 Dec 2026; every order, every session):**
1. Before writing code for any item, write a reuse note in that order's results file:
   - EXISTS: the file and function that already does this job, or the nearest one (and how you searched).
   - CHANGE: what you will change in it.
   - NEW: any new function, class or file, and why nothing existing fits.

   No note, no code.
2. A new source file or a new class needs the owner's yes before it is written. A new function inside an existing module does not, but it goes in the note.
3. Never write a second function for a job an existing function does. If two already exist, say so in the note and use one; do not add a third.
4. Every results file ends with a section "Added in this order": new files, new classes and new functions, each with a one-line reason. Write "none" where nothing was added.
5. If an order names a new file and you find an existing module that fits, stop and tell the owner. The existing module wins.

- No logic in `out/`. It holds results and short-lived run wrappers. Anything reusable goes into `src/new_backtest/`.
- No new copies of a runner. Do not make a `*_v2`, `*_new` or `*_final` file; change the original.
- Run settings belong in `crypto_MFT_arb_platform/profiles/*.yaml`, not in environment variables or hard-coded in a runner.
- Finished or abandoned files go to `discarded/<version>/` with a line in its `MANIFEST.md`. Never delete them.

## Where the code lives

Working copy: `crypto_MFT_arb_platform/`. There are TWO git repos:
- Outer repo, root `Newproject/`, branch `integration-2026-11-01`: backtester, tests, scripts, profiles.
- Core repo, root `crypto_MFT_arb_platform/src/crypto_stat_arb/`, branch `consolidate-new-backtest`: all core files. The outer repo does not track it, so core changes must be committed there.

New files in `crypto_MFT_arb_platform/profiles/`, `config/` and `docs/` are ignored by `.gitignore` and need `git add -f`.

Do not edit these:
- `Newproject/src/`, `Newproject/tests/`, `Newproject/scripts/`: an older tree, not the working copy
- `crypto_MFT_arb_platform/src/crypto_stat_arb/crypto_MFT_arb_platform/`: a stale nested copy
- `crypto_MFT_arb_platform/src/crypto_stat_arb/advanced_backtest/`: the older backtester
- `out/**/snap*/`: frozen code snapshots used by runs

## Target

One platform. Every rule lives once in `src/crypto_stat_arb`, and backtest and live both call it. `new_backtest` imports the core; the core never imports `new_backtest`. Queue v2 and the fill engine move to the core but run only behind the simulated adapter. Read `out/integration/single_platform_plan.md` and `core_backtest_integration_prompt.md` before moving any feature.

## Core map

Checked against the code on 29 Nov 2026.

**Most of the integration is done.** The working run path is `batch_backtest session`, which runs `new_backtest/session_replay.py`. That drives the core `session.py`, `oms.py`, the EMS layer, `ledger.py`, `funding.py` and the economics gate: the same objects that paper (`paper_live.py`) and testnet use.

**34 modules in `new_backtest/` are now 5-line re-exports of core modules.** Each is marked "Temporary re-export (Phase A, removed in Phase F)". Edit the core module, never the re-export.

**Before building anything, find its job in this table and extend that module.**

| Job | Core `src/crypto_stat_arb/` (edit here) | Still in `src/new_backtest/` |
|---|---|---|
| Session, orders, lifecycle | `session.py`, `oms.py`, `order_state_machine.py`, `hedge_lifecycle.py` | none |
| Execution layer (intents, tactics, risk reservation, reconciliation cross-check) | `ems/`: `layer.py`, `intent.py`, `tactics/`, `risk.py`, `reconcile.py`, `venue_selector.py` | re-exports only (`execution/`) |
| Order book | `orderbook.py` (core book), `book_gate.py`, `simulation/order_book.py` (float view book) | re-export |
| Maker fill simulation (replay and paper) | `simulation/queue_adapter.py` (`QueueAwareVenueAdapter`, `SimulatedVenueFeeder`), `simulation/fill_engine.py` (`MakerExecutor`), `simulation/queue_v2/` (including `cancel_models.py`), `simulation/postonly.py` | re-exports |
| Older maker simulator (not on the arb path) | `maker_sim.py`, `maker_engine.py`, `sim_engine/` (C++). Used only by `cli.py simulate-maker`, `session_audit.py` and two scripts. To be retired in Phase F (D7e). | none |
| Fill prediction | none | `fill_model.py` (`EmpiricalFillModel`, used by the replay), `fill_model_v1.py` (V1 and V2), `fill_model_queue.py`, `fill_model_deep.py`, `fill_label.py` |
| Price impact, own consumed liquidity | `simulation/impact.py` (levels 1–3, `OwnTakeLedger`). Own takes are also tracked in `execution.py` (`consume_liquidity`) and in the view book's `own_overlay`: three mechanisms for one job (see `out/integration/impact_audit_29nov/IMPACT_AUDIT.md`). | `impact_fit.py`, `impact_prep.py`: the impact fit (Part C, 1 Dec). The `out/integration/cost/` scripts are thin callers; the originals are in `discarded/v1.18/out_integration_cost/`. |
| Strategy and edge | `strategies/arb_strategy.py`, `strategies/edge.py` (the one place an edge is computed) | re-exports |
| Risk | `risk.py`, `rate_limits.py`, `circuit_breaker.py`, `ems/risk.py` | re-exports |
| Ledger / economics | `ledger.py`, `economics.py`, `economics_gate.py`, `valuation.py` | `core_accounting.py` (the old engine's adapter onto the core ledger) |
| Funding | `funding.py` (`FundingRateBook`, `FundingEngine`; settled-rate files through the config key `funding.rates_path`), `funding_history.py` (the `cli funding-history` download) | `funding_settler.py`: REFERENCE profiles only |
| Margin | `margin.py`, `transfers.py` | `margin_model.py`: REFERENCE profiles only |
| Fees | `fees.py` | `config.py` (`core_fee_specs`, venue setup) |
| Latency, clock, truth books | `latency.py`, `sim_clock.py`, `simulation/latency_model.py`, `simulation/timing.py` | `virtual_clock.py` |
| Simulated faults | `simulation/hedge_faults.py`, `simulation/fault_presets.py` | re-exports |
| Data quality | `quality.py`, `dataset_manifest.py` | `quality_preflight.py`, `data_manifest.py` |
| Release identity, profiles | `release.py` | `profiles.py` (profile loading) |
| Quote repricing (S0) | `ems/tactics/passive.py` (`decide_reprice`, `RepriceConfig`: the rule, pure) | `requote.py` (old-engine glue) |

Backtester only:
- **Run driver:** `session_replay.py`, the working path (`batch_backtest session`).
  - Its `_book` hands book events to the shared `SimulatedVenueFeeder.on_book` (A4, 30 Nov), the same path paper uses. `mark_from_mid` and the level-3 shift hook live in the feeder.
- **`backtester.py` is the OLD replay engine,** kept for the reference profiles. Don't add features to it.
- **Runner:** `batch_backtest.py`.
- **Data:** `event_loader.py`, `canonical_feed.py`, `cross_venue_feed.py`.
- **Hedge move:** `market_hedge_move.py`.

Out of scope: `src/trading_platform_poc/`, except `opportunity.py` and its tests, whose logic is ported into the core and not copied. `crypto_stat_arb` is the only live stack. `src/hft_platform_kit/` is the kit layer.

Key docs: `docs/strategy_contract.md` (the strategy rules), `docs/economic_ledger.md`, `docs/execution_realism.md`.

## Current state

- `profiles/perp_perp_maker_taker_v1.yaml` is FROZEN as a reference.
- `profiles/perp_perp_maker_taker_v1_2.yaml` is FROZEN (owner, 7 Nov 2026) as the simulator-correct baseline, strategy unchanged; its identity is in `profiles/perp_perp_maker_taker_v1_2.freeze.json` and a test pins its sha256. Do not edit it. New work goes on `perp_perp_maker_taker_v1_3.yaml` (S0, quote repricing), designed first and built only after the owner approves the design. `perp_perp_maker_taker_v1_1.yaml` stays as the control.
- `legacy_v0` must stay byte-identical. Do not change its defaults.
- Reference profiles (owner, 7 Nov 2026): `legacy_v0`, `v1`, `v1_1` (the CONTROL), `v1_2` (frozen), `v1_3`, `spot_perp_basis_v1`, `spot_spot_maker_taker_v1`. They keep the old accounting modules (`funding_settler`, `margin_model`, fee presets, `valuation.py`'s accounting role) so results reproduce byte for byte, and runners print them as REFERENCE_ONLY (v1.1: CONTROL). The old modules move to `discarded/` in Phase F.
- Working profile: `perp_perp_maker_taker_v1_4` and every later version use only the core accounting (`fee_source`, `funding_source`, `margin_source`, `ledger_source` all `core`). A non-reference profile that would call an old accounting module is refused at startup. S0 (repricing) is measured inside v1_4, on vs off.
- **Candidate profile (owner, 4 Dec 2026, EMS and routing order, decision 2): `perp_perp_maker_taker_v1_20` is the CANDIDATE**, the only profile a session that sends orders (paper with sends, testnet) may start from (`config.PROFILE_LIFECYCLE`). Any other profile is refused at start: on 5 Dec the testnet self-trade drill on v1_22 was refused, and the owner left it NOT RUN. v1_20 is PINNED since 7 Dec (owner: "yes pin v1_20"; GATES.md pin block, G0 FAILs on any edit; not frozen). Changing it now needs the owner's approved exception (GATES.md section 6 step 3).
  - v1_20 = v1_19 plus the five switches of the EMS and routing order: `arb.entry_size_rule hedge_cap`, `arb.edge_size final`, `arb.sizing_record`, `arb.hole_policy size_to_gap`, `arb.respect_route_map` (read only with three venues). Their prerequisites: `arb.entry_hedge_depth_check refuse_short` and `venue_state.depth_quality`. Since 6 Dec (owner) v1_20 also sets the recorder close worker and I/O thread, `oms.unwind_maker_venue_first`, and `operations.persist_stops` with `operations.operator_control` (a kill switch latched before a restart comes back latched; only a named operator reset clears it). Results: `out/integration/v1_20_promote_6dec/`. Since 7 Dec (owner: "Turn it on", then "in v1_21 and v1_22 too") v1_20, v1_21 and v1_22 also set `session_monotonic_clock` (replay only; paper lists it as not applied). v1_20 results before 7 Dec had it off. Evidence: `out/integration/replay_clock_6dec/REPLAY_CLOCK_MEASURE.md`. Since 7 Dec (owner: "Yes, all four", then "Yes, both" for v1_21 and v1_22) v1_20, v1_21 and v1_22 also set `incident_capture.risk_state`, `incident_capture.rules.unwind_no_venue`, `operations.monitor_session_state` (the three act in paper and live sessions only) and `operations.economics_open_basis` (the end-of-run plan-against-equity check only). Results: `out/integration/v1_20_observe_switches_7dec/`. Since 7 Dec (owner: "Yes, with a re-measure") v1_20 alone also sets `maker.fill_lot_floor` (each simulated maker fill floored to the venue's lot; replay and paper only; can change fills). Results: `out/integration/v1_20_lot_floor_7dec/`. Since 7 Dec (owner's fee tiers: Bybit Supreme, perpetual 0.00 / 3.00 bps) v1_20, v1_21 and v1_22 book `fee_presets.bybit bybit_perp_supreme_vip` (was `bybit_perp_vip5`, 1.0 / 3.2); Binance stays `binance_perp_vip9` (the owner's Binance and OKX VIP 9 figures were spot rates). Results: `out/integration/v1_20_fee_supreme_7dec/`. Since 9 Dec (owner: "yes turn both switches on in v1_20", an exception to the pin) v1_20 alone also sets `oms.unwind_leave_closable` (an unwind never leaves a remainder no venue can close) and `oms.residual_events_on_change` (residual and unwind-venue rows only on a state change). Re-pinned at 53d9761c. Results: `out/integration/v1_20_closable_dedupe_9dec/`. Since 10 Dec (owner 9 Dec: "yes put measured processing time in v1_20", an exception to the pin) v1_20 alone also sets `timing.processing_ms` {strategy 0.90, ioc 2.04} (the host's processing time added to every order's send delay; taker IOCs get the ioc value; Tokyo 13c stage timer, the IOC value net of the replay-only routing evidence; replay only, paper lists it as not applied; can change decisions). Re-pinned at bcf3e970. Results: `out/integration/v1_20_processing_time_9dec/`. Since 10 Dec (owner: "switch on all of the functionalities which are required", then "Everything built" and "v1_20, re-pin") v1_20 also sets 20 built switches (record, alarm and safety: `arb.cross_venue_skew_clock`, `oms.unwind_no_venue_alarm`, `oms.order_identity`, the two `margin_warning` flags, `operations.lot_residual_alarm_blocks`, `venue_state.dq_scan_cache` and `ofi_window_s`, `execution.hedge` `depth_short_flag` / `full_book_cost` / `cost_estimate` record, and the operations record switches); v1_21 and v1_22 mirror them. Re-pinned at 5545f5b0. Results: `out/integration/v1_20_switch_on_10dec/`. Since 16 Dec (owner: "Yes, turn it on", an exception to the pin) v1_20 alone also sets `oms.unsent_orders_final` (a plan refused before anything was sent ends its never-sent orders, also after a restart; before, one refused opening quote stopped all further openings; can change decisions after a refusal). Re-pinned at ea702255. Results: `out/integration/refused_quote_16dec/`. Since 17 Dec (owner: "Turn it on", an exception to the pin) v1_20 alone also sets `oms.fill_one_save` (one save to the disk before a hedge leaves instead of seven; speed only, no decision reads it; acts in paper and order sessions, a replay keeps no plan store unless `--restart-at`). Re-pinned at 1e91465e. Results: `out/integration/one_save_16dec/`. Since 2 Jan 2027 (owner: "Yes, turn it on", an exception to the pin) v1_20 also sets `operations.paper_events_from_recording` (the session keeps each message's row number in its recording and reads the messages back at the end: less memory, shorter pauses; no decision reads it; acts in paper and order sessions, never in a replay; v1_21 and v1_22 had it). Re-pinned at 4312eb20. Results: `out/integration/ledger_file_31dec/`. Later on 2 Jan (owner: "Yes, turn it on", an exception to the pin) v1_20 alone also sets `operations.paper_markouts` (the session writes the price move after each of its fills at its end; records only; acts in paper and order sessions, a replay writes its own and lists the switch as not applied). Re-pinned at 1f55410c. Results: same folder.
  - TEST profiles, which may never send orders:
    - v1_21 = v1_20 without `persist_stops`, `operator_control` and the switches set in "v1_20 alone" above (owner, 4 Dec; its own switches moved into v1_20 on 6 Dec and 2 Jan), plus two record-only blocks (`impact`, `split`; owner, 6 Dec).
    - v1_22 = v1_21 plus the `sor` block (owner, 5 Dec, SOR and desk order).
    - The two `perp_perp_test_routing_*` profiles.
- **v1_19 (owner, 3 Dec) is ARCHIVED** (replaced by v1_20 on 4 Dec). It is v1_18 plus the Phase 4 observation switches (quote record, markout views, opportunity report, pair ledger, cost chain, funding counterfactual), `oms.persistent_http`, Binance-only `oms.cancel_on_disconnect`, and (owner 3 Dec: "yes, turn it on in v1_19") `breaker.count_per_maker_order` (one maker order adds at most one consecutive hedge failure). The observation and live-only switches change no decision. The breaker switch can: on 29 Oct with recorded truth books it removes the false trip at 20:54:13. In the 3-hour identity window nothing differs from v1_18 (outer b1da8b1). v1_18 is ARCHIVED but stays PINNED in `out/integration/GATES.md`, and its 3-hour identity (`out/integration/identity_baselines_3dec/v118_off_3h`) is still the regression gate. Details: `out/integration/req_gaps_15oct/item6_v1_19/ITEM6_V1_19_RESULTS.md`.
- Current run path (checked 29 Nov 2026): `python -m new_backtest.batch_backtest session <profile> <out> ...`. Add `--recording` for a recorded live session, and `--funding-rates` for settled funding files. `out/queue_v2/qv2_march_run.py` and its pool scripts are the older path, through `backtester.py`.
- There is no working walk-forward yet. `run_sol_wf.py` is retired, in `discarded/v1.0/`.
- Latest status: the newest `execution_layer_progress_report.html` and `v1_1_fix_ladder_report.html`.

## Data facts

- Oct 2024: Binance "book" is a copy of the trades. Never use it as a book.
- March 2024: Bybit full book, Binance best bid/ask only. TRAIN 03-01..07, SELECT 03-08..12, HOLDOUT 03-13..15. No funding file, so funding is not in March P&L.
- Jan 2022: two partial days, 01-05 and 01-13, used as reference days.
- Never create synthetic depth for anything that produces a profit figure.

## Working rules

- One session edits the code at a time. Check for running jobs first, and stop only your own PIDs; never `pkill` by pattern.
- No branch switch without the owner's go-ahead. **Push and sync (owner, 6 Dec 2026, PUSH AND SYNC ORDER; replaces the 2 Dec "don't push to github" rule; the repositories stay public):**
  - Every batch ends with: commit, push core, push outer, check 0 ahead.
  - Only the Mac pushes. The VMs are updated from a pushed tag.
  - Never force-push. If a push is refused, stop and report.
  - Plain push on the existing remotes and branches: no history rewrite, no squash.
- **Standing go-ahead for local commits (owner, 2 Dec 2026: "make that yes as default in each session, decide automatically").** Each session may commit its own finished batch locally, in both repos, by file, as soon as that batch's gates pass: the targeted tests, the v1_18 3-hour identity (26/26) and G0, plus G1/G3 when the owner's current gate rule asks for them. State the commit hashes and what was and wasn't run in the report. Do not commit another session's files, uncommitted work that failed a gate, frozen profiles, or snap folders.
  - **Still needs the owner's yes each time:** any PR; a branch switch; a VM sync or VM run (the coordinator syncs the VM after commits); creating a new source file or a new class (extend, don't create); deleting or overwriting results (move to `discarded/`); anything that uses keys, testnet or demo accounts, or real orders; changing a pinned or frozen profile; design choices the owner has not decided.
  - A failing gate means no commit: report it.
- Back up before editing, to `crypto_MFT_arb_platform/_backups/<task>_<timestamp>/`.
- No writes to `data/`, no downloads, and nothing applied to the VM without asking.
- Latency preset is `singapore`. `colocated_both` is only for a labelled latency sensitivity run.
- A fill needs a real trade. Depth changes may move the queue but never fill an order.
- Change one thing at a time and measure it. Label all current P&L EXPLORATORY, with profile, size, days and fees.
- Never train a model on the simulator's own fills.
- Run tests from `crypto_MFT_arb_platform/` with `PYTHONPATH=src python3.12 -m pytest`. Report the real count and any failures.

## Never open or print

- `FAST_MM/hft_scaffold/check_link_orders_history.py`
- `src/crypto_stat_arb/Documents` and `Documents.pub`

Keys come only from environment variables. Account order data stays local: aggregates only in reports, with no order IDs or raw API responses.
