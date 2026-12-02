# OKX Phase 2 (the N-venue session): plan check, before any build (2 Dec)

**What this is.** The plan check that `out/integration/phase3_gaps_27nov/K3B_OKX_THIRD_VENUE_PLAN.md`, Phase 2, asks for before any build.
- **Read against the committed code:** core `27570ac` and outer `3927202`, through `git show` / `git grep` at those commits. Later commits and the working tree were not read.
- **Read-only:** nothing under `src/`, `tests/`, profiles or config was changed; nothing was run; no network, no keys, no VM.
- **Not read:** the stale nested copy `src/crypto_stat_arb/crypto_MFT_arb_platform/`, `advanced_backtest/`, `runs/` and `tests/`.
- **Line numbers** are at those commits. "Silent" means a third venue would be skipped or mis-picked with no error; "loud" means it raises.

## Summary

1. **The plan overstates part of the two-venue code and misses the most dangerous part.**
   - **Already N-venue** (loops `cfg.venues` or ranks every ordered pair):
     - the breaker's flatten (`plan_flatten_on_trip`);
     - `_flatten_surviving_leg`;
     - `dynamic_role` and the shadow route inputs;
     - `_check_split_venues`;
     - `verify_accounts_for_start`, the tier read, the account-rules check and the clock probe;
     - `markets_for`;
     - the books, latency model, time monitor and book gate in `session.py`.
   - **The plan missed several silent places in the strategy:** the S0 reprice target, the C4 quote validity, the requote driver and the do-not-quote filter all pick the hedge venue as "the first venue that is not the maker" (`arb_strategy.py:543, 600, 646, 1778`). Their callers pass every venue's view (`arb_strategy.py:1764`, `floats = self.view_books()`). With three venues, a quote priced against one hedge venue would be repriced and validated against another.
2. **Nothing refuses a three-venue `strategy.venues` in general.**
   - `_validate_strategy_venues` requires at least two venues, not exactly two (`config.py:1065`). `AppConfig.venues` is typed as a 2-tuple, but the load ignores the type (`config.py:222`, `# type: ignore`).
   - **The only refusals are narrow:**
     - the breaker (`session.py:479-480`, only when a breaker block is set);
     - the testnet command (`testnet.py:1710-1711`);
     - `hedge_venues` (`session.py:212-213`);
     - the replay (no OKX venue spec, `KeyError`).
   - **The entry points stop it today, but not by a venue check:**
     - The paper CLI's `--venue` accepts only BINANCE and BYBIT (`cli.py:298`). `paper_live.py:115-116` then refuses with "live paper trading requires every configured venue".
     - The profile setup (`--strategy-setup`, `session_replay.py:1548` `live_paper_setup`) fails with a `KeyError` at `:1569` (`make_venues` has no OKX).
     - **Only a direct `LivePaperSession(...)` call** with `LiveFeedSettings` listing OKX (accepted, `live_feed.py:295-296`), no strategy setup and no breaker block meets no venue-count check. It would run the default strategies (S1) with the silent gaps below. By code reading; not run.
3. **Recommended first step:** a start-up refusal for more than two venues, until Phase 2 is done. It never fires with two venues, so v1_18 is unchanged.

## 1. Every place that assumes two venues

Legend: **SILENT** = a third venue is skipped or mis-picked; **LOUD** = raises; **N-OK** = already covers N venues (listed because the plan names it).

### 1a. Config and start-up

| # | Place | Code (quote) | 3 venues | Plan |
|---|---|---|---|---|
| C1 | `config.py:26` | `venues: tuple[str, str]` | Type hint only. The loader takes any length: `config.py:222` `venues=tuple(raw["strategy"]["venues"]),  # type: ignore[arg-type]` | Confirmed; **correction:** not enforced |
| C2 | `config.py:1057-1069` `_validate_strategy_venues` | `if len(set(venues)) < 2: raise ValueError(...)` | **Accepts three.** Its docstring says the strategy "reads `venues[0]` and `venues[1]`". | **Correction:** it does not refuse a third |
| C3 | `config.py:60-70, 1035-1053` | `hedge_venues: tuple[str, ...] = ()`; `trading_venues` = venues + hedge_venues | K3's hedge-only list. K3B removes it. | Confirmed (to remove) |
| C4 | `config.py:1002` (profile → raw builder) | `"hedge_venue_priority": [names[-1], names[0]]` | **SILENT:** drops every middle venue from the residual unwind order | **Missed** (the plan names the residual priority only in general) |
| C5 | `config.py:964` | `residual_cap = str(quantity_steps[venues[-1]]) if carry == "below_one_lot" else size` | **SILENT:** assumes the LAST venue is the hedge venue | **Missed** |
| C6 | `config.py:330-331` | `hedge_venue_priority=tuple(residual_config.get("hedge_venue_priority", raw["strategy"]["venues"]))` | N-OK. The default is every venue, in config order. | — |
| C7 | `config.py:1077-1079` `_margin_section` | `if venue not in raw["strategy"]["venues"]: raise` | N-OK | Plan: "margin sections"; **correction:** N-OK |
| C8 | `paper_live.py:115-116` | `if set(settings.venues) != set(self.cfg.venues): raise ValueError("live paper trading requires every configured venue")` | N-OK. A set equality. `LiveFeedSettings` accepts OKX as market data (`live_feed.py:295-296`). | **Correction:** not two-venue |
| C9 | `paper_live.py:152`; `testnet.py:1637` | `verify_accounts_for_start(readers or {}, tuple(self.cfg.venues), ...)` | N-OK. The OKX transport has `verify_account` (`testnet.py:1483`). | **Correction:** N-OK |
| C10 | `paper_live.py:154` | `read_account_tiers(readers or {}, tuple(self.cfg.venues), ...)` | N-OK loop. Whether the OKX reader has a tier read was not checked. | Correction |
| C11 | `paper_live.py:165-185` | `for venue in self.cfg.venues: ... reader.account_rules(...)` | N-OK. OKX has `account_rules` (`testnet.py:1505`). | — |
| C12 | `paper_live.py:562-608` (clock probe) | `found = [await probe_server_clock(...) for venue in self.cfg.venues]` | N-OK loop. OKX server time is parsed (`time_integrity.py:614`). | Correction |
| C13 | `paper_live.py:242` (private-stream router) | `PrivateStreamRouter(self.session.oms, tuple(c.venue for c in self.private_streams))`, with no `okx_contract_values` | **SILENT:** every OKX order message is dropped as `("ignored", "okx_instrument_without_contract_value")` (`private_stream.py:160-164`) | Plan names the router; **missed** the cause |
| C14 | `testnet.py:1623-1630` `markets_for` | `for venue in cfg.venues` | N-OK | **Correction** |
| C15 | `testnet.py:1709-1711` `environment_testnet_adapters` | `if "OKX" in venues: raise ValueError(...)` | LOUD (section 2) | Confirmed |
| C16 | `testnet.py:1725` | `margin_modes={"BYBIT": margin_mode.upper()} if margin_mode else None` | **SILENT for OKX:** the OKX transport reads `margin_modes.get(venue)` (`testnet.py:1610-1612`), which is never set here | **Missed** |
| C19 | `paper_live.py:120-123`; `fees.py:225-233` `verify_account_fee_rates` | `venues = sorted({venue for (venue, _inst) in schedule._rules})`; `for venue in venues:` | N-OK. OKX reads its rates (`testnet.py:1454`, `GET /api/v5/account/trade-fee`). | Plan: "the fee check"; **correction:** N-OK |
| C17 | `session.py:212-213` | `if getattr(cfg, "hedge_venues", ()): raise ValueError(HEDGE_VENUES_NOT_WIRED ...)` | LOUD, `hedge_venues` only | Confirmed |
| C18 | `oms.py:5425` `reconcile_account_after_restart(self, venues: Mapping[str, Any], ...)` | Takes a venue mapping | N-OK by signature; the body was not traced | Plan: "restart reconciliation"; not checked in depth |

### 1b. Market data

| # | Place | Code | 3 venues | Plan |
|---|---|---|---|---|
| M1 | `session.py:257, 273, 277, 293, 305, 457` | books, eligibility policy, `latency_model_from_config(cfg.latency, cfg.venues)`, `TimeIntegrityMonitor(cfg.time_policy, cfg.venues)`: all built per `cfg.venues` | N-OK | **Correction:** the plan lists them as two-venue |
| M2 | `session.py:528`; `book_gate.py` `allow`; `alignment.py:38-60` (`CrossVenueEligibilityPolicy(required_venues)`) | `self.book_gate.allow(tuple(self.books[(venue, ...)] for venue in self.cfg.venues), now)`; in `allow`: `blocked = [book for book in books if book.state != BookState.VALID]` → suspended; the policy loops `for venue in self.required_venues` | **Every** venue's book must be valid. A stale OKX book would suspend every Bybit/Binance trade: loud by count, not by error. | **Missed** (a behaviour decision) |
| M3 | `live_feed.py:1462-1467` | `CrossVenueMonitor(...) if len(venues) == 2 else None` | **SILENT:** the feed's cross-venue divergence and stall monitor is off | **Missed** |
| M4 | `live_feed.py:315, 317` | `"rest_reconcile_seconds: there is no OKX REST book cross-check yet"`; `"derivative streams: there is no OKX mark/funding stream yet"` | LOUD. With OKX there is no exchange mark and no funding stream; the core's margin falls back to OKX's VALID book mid (`session.py:2064-2070`). | **Missed** |
| M5 | `session.py:1316-1324` (equity at book mids, read by the loss stop) | `if len(mids) < len(self.cfg.venues): return None` | N-OK, but an invalid OKX book makes the equity None | **Missed** (loss stop behaviour) |

### 1c. Risk and safety

| # | Place | Code | 3 venues | Plan |
|---|---|---|---|---|
| R1 | `session.py:479-481`; `circuit_breaker.py:184-211` | `if breaker_config is not None and len(cfg.venues) != 2: raise ValueError("the circuit breaker watches one venue pair")`; `CircuitBreaker(breaker_config, cfg.venues[0], cfg.venues[1])`: two `ConnectivityMonitor`s | LOUD | Confirmed; **correction:** it refuses, it does not skip |
| R2 | `session.py:1115-1155` `_breaker_on_trip`; `ems/risk.py:178` `plan_flatten_on_trip` | `for venue in self.cfg.venues:` (`:1142`); flatten over `sorted(base.items())` | N-OK | **Correction:** the breaker flatten is N-venue |
| R3 | `session.py:2129-2150` `_flatten_surviving_leg` | `for other in self.cfg.venues: if other == venue ...: continue` | N-OK. With three venues it closes in config order. | **Correction** |
| R4 | `session.py:1437-1445` `_init_dislocation` | `if cfg is None or len(self.cfg.venues) != 2: return` | **SILENT:** the monitor is not built. It is observe-only (no decision reads it). | Confirmed |
| R5 | `oms.py:1481-1490` `_unwind_venues` | the configured priority, else `(plan.opportunity.buy_venue, plan.opportunity.sell_venue)` | **SILENT with three venues:** the configured list applies to every plan whatever its pair, so an unwind could open a position on a venue the plan never traded (section 5). With two venues the list is always the pair. | **Missed** |
| R6 | `session.py:1107-1111` `_hedge_venue_lot` | `venues = [v for v in self.cfg.venues if v not in self.maker_venues] or ...; ... venues[0]` | **SILENT:** the dust bound uses the first non-maker venue's lot | **Missed** |
| R7 | `session.py:1493` (withdraw-quotes scope) | `hedge_venues = {v for v in self.cfg.venues if v not in self.maker_venues}` | N-OK | — |
| R8 | Per-venue limits, loss stop | — | Not traced beyond M5 | Not checked |

### 1d. Routing

| # | Place | Code | 3 venues | Plan |
|---|---|---|---|---|
| T1 | `session.py:377-378` | `if len(self.maker_venues) >= 1 and len(cfg.venues) == 2 and ...: self.intent_observer.layer.set_routing(...)` | **SILENT:** no fixed assignment (`layer._routing` stays None). Its effect on the dynamic fallback (`session.py:1849`, `fixed = layer._routing`) was not traced. | Confirmed |
| T2 | `ems/layer.py:333-338` → `ems/venue_selector.py:56-62` `assign_rest_hedge` | `if len(venues) != 2 ...: raise ValueError("two distinct venues are needed")` | LOUD, but always called with one (rest, hedge) pair | Confirmed |
| T3 | `session.py:1830-1848` `_dynamic_route` | `venues = (opportunity.buy_venue, opportunity.sell_venue)`; `other = venues[1] if chosen == venues[0] else venues[0]` | N-OK: it is the opportunity's own pair | **Correction** |
| T4 | `session.py:1629-1690` `route_inputs`; `ems/venue_selector.py:440-470` `rank_routes` | "every ordered (rest, hedge) pair"; `for rest in venues: for hedge in venues:` | N-OK: the six pairs of three venues are already ranked | **Correction:** the plan says this ranking is still to come |
| T5 | `ems/config.py:27, 139-141` | `dynamic_role` refused without `maker_model_label` | LOUD (independent of N) | — |
| T6 | `session.py:1801-1822` `_check_split_venues` | `session_venues = tuple(cfg.venues) + tuple(getattr(cfg, "hedge_venues", ()) ...)` | N-OK | **Correction** |
| T7 | `ems/layer.py:675-676` | `if self.reservations.candidates_of(intent.intent_id): chosen = intent.venues[0]` | On the first fill, the first candidate is taken as the chosen venue. Not traced whether the filled venue is always first. | **Missed** (check) |

### 1e. The strategy interface

| # | Place | Code | 3 venues | Plan |
|---|---|---|---|---|
| S1 | `strategy.py:83-84` `CrossVenueSpreadStrategy.evaluate` | `first = books[(self.venues[0], ...)]`; `second = books[(self.venues[1], ...)]` | **SILENT:** the third venue is ignored | Confirmed |
| S2 | `session.py:428-442` | the default strategies get `cfg.venues` (`CrossVenueSpreadStrategy`, `CrossVenueMeanReversionStrategy`); `mean_reversion.py:93` `venues: tuple[str, str]` | **SILENT,** through S1 | **Missed** (the mean-reversion one) |
| S3 | `strategies/arb_strategy.py:1012-1028` `evaluate` | `for buy_venue in tradeable: for sell_venue in tradeable: ... self._evaluate_direction(buy_venue, sell_venue, ...)` | N-OK: every ordered pair | — |
| S4 | `arb_strategy.py:543` `_dnq_skip` | `taker_venue = next(v for v in books if v != maker_venue)` | **SILENT mis-pick** | **Missed** |
| S5 | `arb_strategy.py:593-600` `requote_target` (the S0 reprice) | same line at `:600` | **SILENT mis-pick:** a reprice against the wrong hedge book | **Missed** |
| S6 | `arb_strategy.py:637-646` `quote_validity` (C4) | same line at `:646` | **SILENT mis-pick** | **Missed** |
| S8 | `arb_strategy.py:1764, 1777-1778` (`quote_targets`, the requote driver) | `floats = self.view_books() ...`; `taker = next(v for v in floats if v != feed)` | **SILENT mis-pick;** it also shows that S5 and S6 are given every venue's view | **Missed** |
| S7 | `arb_strategy.py:291-292` | `maker_venues: tuple = ()` # "The hedge goes to the other venue." | The rule as written is two-venue | Missed |

### 1f. The replay driver (outer, Phase 3 territory; listed because the brief names it)

| # | Place | Code | 3 venues |
|---|---|---|---|
| P1 | `session_replay.py:192-193`; `new_backtest/config.py:80-106` `make_venues` | `specs = make_venues(config.latency_preset, config.bybit_fee_preset, config.binance_fee_preset, ...)`: BYBIT and BINANCE only | LOUD (`KeyError` at `self.venue_specs = {v: specs[v] ...}`, not a refusal message) |
| P2 | `session_replay.py:58-59, 64-70` | `DATED_TICKS` and the published rules for bybit and binance only | LOUD (`KeyError`) |
| P3 | `session_replay.py:147-148` | `"execution.routing.mode split: refused in a replay (live sessions only; the recordings have two venues)"` | LOUD |
| P4 | `session_replay.py:519` | `book = self.views[self.config.arb.maker_venues[0]]` | **SILENT:** the first maker venue only |
| P5 | `session_replay.py:724-725` (common window) | `if len(self.venue_span) < len(self.venues):` | N-OK |

**Count.**
- 52 rows: 19 config and start-up, 5 market data, 8 risk and safety, 7 routing, 8 strategy, 5 replay.
- 16 are **SILENT** with a third venue: C4, C5, C13, C16, M3, R4, R5, R6, T1, S1, S2, S4, S5, S6, S8, P4. T7 is unverified. Section 5 adds the loss stop's skip (M5) and the breaker heartbeats.
- 14 of the places the plan treats as two-venue are already N-venue: C7-C12, C14, C19, M1, R2, R3, T3, T4, T6.

## 2. What exists for OKX today

**Transport, stream and market data** (K3, K3B phase 1; committed core `07a2836`/`11dddb0`):

| Piece | Where |
|---|---|
| Demo REST host and signing | `testnet.py:62` `OKX_DEMO_REST_HOSTS = frozenset({"www.okx.com"})`; `testnet.py:110-121` (`split_secret_okx`, `OkxSecret`) |
| Client order id map | `testnet.py:1154` `okx_client_order_id`, `:1164` `okx_order_id_of` |
| The OKX transport | `testnet.py:1176` `class OkxV5SwapDemoTransport(VenueTestnetTransport)`: post-only rest (`:1335-1341`, `ordType post_only`); a crossing post-only that OKX cancels is reported REJECTED and UNCLASSIFIED (`:1376-1377`); amend in place (`:1387-1403`, `POST /api/v5/trade/amend-order`); `verify_account` (`:1483`); `account_rules` (`:1505`); the demo header and host refusals (`:1238`, `:1241`) |
| Adapter factory | `testnet.py:1610-1612`: the OKX transport gets its instrument rules (missing raises) |
| Keys | `testnet.py:1662`: `"OKX": ("OKX_DEMO_API_KEY", "OKX_DEMO_API_SECRET", "OKX_DEMO_PASSPHRASE")` |
| Rate limits | `rate_limits.py:56-59`: order, amend, cancel and query rows |
| Private stream | `private_stream.py:57` `OKX_DEMO_PRIVATE_WS`; `:140` `parse_okx` (contracts → base); `:525` `class OkxPrivateStream`; router `okx_contract_values` (`:188-191`) |
| Reject classification | `oms.py:30, 3078` (OKX rows of `venue_semantics_perp`) |
| Public market data (K1) | `live_feed.py:197` (endpoint guard), `:295-317` (settings checks); `adapters.py` (OKX book pushes); `contract_master.py:556` |
| Server-time probe | `time_integrity.py:614-619` |

**What refuses OKX today, and where:**

| Refusal | Where | Message (quoted) |
|---|---|---|
| `strategy.hedge_venues` set | `session.py:212-213` (message at `:172-173`) | "strategy.hedge_venues refused at start: a hedge-only third venue is not wired into the session yet (books and book gate, latency, margin and risk, the start-up account, fee, tier and clock checks, restart reconciliation, breaker and flatten, private streams, the adapter factory) and owner decision 7 (who closes the OKX position) is open" |
| OKX in `strategy.venues`, testnet command | `testnet.py:1710-1711` | "OKX is not wired as a session venue yet (K3B phase 2: the start checks, books, breaker and flatten cover two venues): the testnet command refuses it" |
| Any third venue with a breaker block | `session.py:479-480` | "the circuit breaker watches one venue pair" |
| OKX REST book cross-check | `live_feed.py:315` | "rest_reconcile_seconds: there is no OKX REST book cross-check yet" |
| OKX mark or funding stream | `live_feed.py:317` | "derivative streams: there is no OKX mark/funding stream yet" |
| A replay with OKX | `session_replay.py:193` | none: a `KeyError` (no OKX `VenueSpec` in `make_venues`) |

**Indirect stops:**
- The paper CLI: `--venue` choices are BINANCE and BYBIT (`cli.py:298`), so `paper_live.py:115-116` refuses with "live paper trading requires every configured venue".
- The profile setup: a `KeyError` at `session_replay.py:1569` (`live_paper_setup`, `make_venues`).

**Not refused (by code reading, not run):** a direct `LivePaperSession(...)` call with OKX in both `strategy.venues` and `LiveFeedSettings.venues`, no strategy setup and no breaker block.
- `_validate_strategy_venues` accepts it.
- No start check counts the venues.

## 3. Build order (each step gated separately: targeted tests, v1_18 3-hour identity 26/26, G0)

| Step | What | Kind | Depends on | Can share a commit with |
|---|---|---|---|---|
| **0** | Refuse at start a session whose `strategy.venues` has more than two venues: "K3B phase 2 not complete". Put it where `hedge_venues` is refused (`session.py:212`) and in the testnet factory. | Refusal; never fires with two venues | — | — (first, on its own) |
| **1** | The strategy passes the hedge venue explicitly to `_dnq_skip`, `requote_target`, `quote_validity` and `quote_targets` (S4-S6, S8), instead of `next(v != maker)`. | **Pure refactor** (two venues: the same venue) | — | 2 |
| **2** | Residual priority (C4), residual cap (C5) and `_hedge_venue_lot` (R6):<br>- **keep the literal two-venue expressions when there are two venues;**<br>- apply a new rule (the non-maker venues, then the maker venues; the hedge venue's lot by name) only for three or more.<br>A general rule would change two-venue profiles: `arb.maker_venues` is empty in v1_1 (and is allowed empty, `arb_strategy.py:291`), where "non-maker first" gives `[BYBIT, BINANCE]`, not `[names[-1], names[0]]` = `[BINANCE, BYBIT]`. | **Pure refactor for two venues** only in this form | — | 1 |
| **3** | `AppConfig.venues` → `tuple[str, ...]` (C1). `CircuitBreaker` takes a venue tuple, one monitor per venue (R1), and `session.py:479` refuses fewer than two. | **Pure refactor** for two venues | 0 (keeps three refused) | — |
| **4** | The dislocation monitor (R4) and the feed's `CrossVenueMonitor` (M3) over every venue pair. | **New behaviour** behind a switch, OFF; observe-only | 3 | 4 alone |
| **5** | Fixed routing with N venues: a profile key naming the hedge venue of each maker venue, replacing `len(cfg.venues) == 2` (T1). Check T7. | **New behaviour** behind a switch, OFF (absent = today) | 1, 3 | — |
| **6** | OKX start-up wiring (C13, C16):<br>- the router gets `okx_contract_values` from the instrument rows;<br>- `margin_modes` names every venue;<br>- check the OKX tier and fee readers (C10, not checked here). | New wiring, used only when OKX is configured (refused until step 8) | 0 | — |
| **7** | The book-gate rule (M2): every venue valid (today), or only the opportunity's two venues. The loss-stop equity with one venue invalid (M5). | **New behaviour** behind a switch, OFF; an owner decision | 3 | — |
| **8** | Remove `hedge_venues` and its refusal (C3, C17). Lift step 0's refusal and the testnet factory's (C15), for a profile that sets the new switches. | Owner's yes | 1-7 | — |

- **The built-in `CrossVenueSpreadStrategy`** (S1, S2) stays two-venue. Step 0's refusal covers it until step 8. After that, a session would have to refuse the default strategies with more than two venues, as the plan proposes.
- **Replay** (P1-P4) is Phase 3.

## 4. Silent two-venue assumptions (a third venue would not fail loudly)

| Where | What happens with a third venue |
|---|---|
| `arb_strategy.py:543` `_dnq_skip` | `next(v for v in books if v != maker_venue)`: the filter reads the wrong hedge book |
| `arb_strategy.py:600` `requote_target` | S0 reprices against the wrong hedge book |
| `arb_strategy.py:646` `quote_validity` | C4 validates against the wrong hedge book |
| `arb_strategy.py:1778` `quote_targets` | The requote driver names the wrong hedge venue |
| `config.py:1002` | `[names[-1], names[0]]`: the middle venue is never an unwind venue |
| `config.py:964` | `quantity_steps[venues[-1]]`: the residual cap is the last venue's lot |
| `session.py:1109-1111` `_hedge_venue_lot` | The first non-maker venue's lot (dust bound) |
| `session.py:377` | No fixed routing; no error |
| `session.py:1440` | No dislocation monitor; no error |
| `live_feed.py:1466` | No cross-venue feed monitor; no error |
| `strategy.py:83-84`; `session.py:431-441`; `mean_reversion.py:93` | The default strategies use the first two venues only |
| `paper_live.py:242` + `private_stream.py:160-164` | OKX order messages ignored (no contract values) |
| `testnet.py:1725` | OKX margin mode never passed |
| `session_replay.py:519` | The first maker venue only |
| `ems/layer.py:676` | `intent.venues[0]` taken as the chosen candidate (not traced) |
| `oms.py:1485-1487` `_unwind_venues` | The global priority list applies to every plan: a third venue can receive another pair's unwind |
| `session.py:1348-1349` (loss stop) | Skipped while any venue's book is invalid (equity None) |
| `session.py:534-535, 703-704` | Heartbeats only for venues in the breaker's two-venue dict |
| `session.py:2143` (N-OK, but order-dependent) | The surviving-leg flatten closes venues in config order |

## 5. What the code has to change under the owner's answers (coordinator, 2 Dec: "Yes, approve all three")

### Answer 1: safety exits cover every venue, OKX included; a session that cannot check a venue refuses to start

| Exit | Today, with a third venue | What has to change |
|---|---|---|
| **Breaker: connectivity** | `CircuitBreaker(config, venue_a, venue_b)` builds two `ConnectivityMonitor`s (`circuit_breaker.py:184-216`). The session feeds a heartbeat only `if ... venue in self.breaker.connectivity` (`session.py:534-535, 703-704`): a third venue's gateway would never be watched. The start refuses anything but two venues (`session.py:479-480`). | Take a venue tuple, one monitor per venue; the "down" check already iterates the dict (`circuit_breaker.py:273`). Refuse below two. |
| **Breaker: trip inputs** | `on_hedge_result`, `on_failed_unwind`, `on_net_update` and `on_gateway_status` take aggregate numbers (`net_abs`, `pending_hedges`) (`circuit_breaker.py:218-268`). | Nothing per venue; N-OK. |
| **Breaker: trip flatten** | `_breaker_on_trip` loops `self.cfg.venues` for books and mids (`session.py:1142`). `plan_flatten_on_trip` works on `base` per venue (`ems/risk.py:178`). | N-OK once OKX's book is in `self.books`, which it is when OKX is in `strategy.venues` (`session.py:257`). |
| **Kill switch** | `OMS.activate_kill_switch` cancels across venues (`_cancel_orders(..., venue=None, ...)`, `oms.py:1089`; `cancel_open_orders`, `:1097`). Session limits trip it through `_limit_trip` (`session.py:1327-1335`). | N-OK. |
| **Residual unwinds: the venue list** | `_unwind_venues` returns the configured `hedge_venue_priority` **for every plan, whatever its pair** (`oms.py:1485-1487`). The profile builder writes `[names[-1], names[0]]` (`config.py:1002`), which drops the middle venue. With two venues the list is always the plan's own pair. **With three, a residual of a Bybit-OKX plan could be unwound on Binance first, opening a position on a venue the plan never traded.** | (a) The builder lists every venue (step 2's three-venue rule).<br>(b) A rule for which venues a plan may unwind on: the plan's own two venues in priority order (proposed: no new position elsewhere), or any venue. **A new owner decision**, not covered by the three answers.<br>(c) A test with three venues. |
| **Residual unwinds: lot, cap, alarm** | The residual cap uses the last venue's lot (`config.py:964`). The dust bound uses the first non-maker venue's lot (`session.py:1109-1111`). The R1 alarm fires when every listed venue is untradable. | The cap and the dust bound read the plan's hedge venue (step 2). The alarm is N-OK once the list is right. |
| **Flatten after a liquidation** | `_flatten_surviving_leg` loops `self.cfg.venues` (`session.py:2143`). | N-OK. It needs an OKX margin section to produce a liquidation at all (`config.py:1077-1079`). |
| **Loss stop** | `_equity_at_mids` returns None when any venue lacks a VALID book (`session.py:1321-1322`). The stop then **skips the evaluation silently** (`session.py:1348-1349`, `if equity is not None:`). With OKX, an invalid OKX book suspends the daily loss stop for the whole session. | A rule for a missing mid (for example the last good mid within an age, or treat it as missing and hold new risk). **An owner decision.** Plus a test with an invalid third-venue book. |
| **Missing-marks kill** | Margin marks per venue: the exchange mark if fresh, else the VALID book's mid (`session.py:2064-2070`). There is no OKX mark stream (`live_feed.py:317`), so OKX uses its book mid. An invalid OKX book → `MARGIN_PRICE_PAUSE` → the kill after `missing_marks_kill_s` (`session.py:1359-1361`, `2077-2085`). | N-OK by the rule. An OKX mark stream (a new `live_feed` stream) is needed only if book mids are not accepted as OKX's mark. |

**"Refuses to start when it cannot check a venue": the start checks that must cover OKX**

| Check | Covers OKX today? | Change |
|---|---|---|
| Account verify (`testnet.py:1637`) | The loop is N-OK; OKX has `verify_account` (`testnet.py:1483`) | none |
| Fee rates (`fees.py:225-233`) | N-OK; OKX has `account_fee_rate` (`testnet.py:1454`) | none |
| Account rules (`paper_live.py:165-185`) | N-OK; OKX has `account_rules` (`testnet.py:1505`) | none |
| Tier read (`paper_live.py:154`) | N-OK loop; the OKX reader was **not checked** | check, then add if missing |
| Clock probe (`paper_live.py:562-608`) | N-OK; OKX server time is parsed (`time_integrity.py:614-619`) | none |
| Private order stream | **No:** the router is built without `okx_contract_values` (`paper_live.py:242`), so OKX messages are dropped (`private_stream.py:160-164`) | pass the contract values from the instrument row; refuse at start if missing |
| Margin mode | **No:** only BYBIT's is passed (`testnet.py:1725`) | pass it for every venue |
| Breaker connectivity | **No** (above) | one monitor per venue |
| Margin section | Required only when margin is configured (`config.py:1077-1079`) | require it for every venue when margin is on |
| Dislocation and feed cross-venue monitors | **No** (off with three: `session.py:1440`, `live_feed.py:1466`) | N-venue (step 4); they are observe-only, so not a start condition unless the owner says so |

### Answer 2: REST order entry on all three venues; websockets for data and the private stream; no OKX websocket order entry in Phase 2
- **No new transport.**
  - `OkxV5SwapDemoTransport` (`testnet.py:1176`) already places, amends and cancels over REST.
  - It is built by `build_testnet_adapters` (`testnet.py:1610-1612`).
  - It has rate-limit rows (`rate_limits.py:56-59`).
- **Changes:**
  - remove the testnet command's OKX refusal (`testnet.py:1710-1711`) at step 8;
  - the router's contract values (C13) and the margin mode (C16);
  - OKX in the paper CLI's `--venue` choices (`cli.py:298`), if the paper command is to run three venues.
- **Not needed:** an OKX websocket order transport, and its rate limits and ack handling.

### Answer 3: the order of work: the demo drill, Phase 2, Phase 3 in parallel, then Phase 4
- **The demo drill:**
  - The 29 Nov run 2 stopped at S1: the OKX demo account is in Spot mode (`acctLv` 1), and no order was sent.
  - Before a rerun, the owner switches the account to Futures (or multi-currency) margin mode in OKX. The rerun needs a typed yes.
  - Nothing in Phase 2 depends on the drill's result, except that its REST and stream rows turn "spec" into "observed".
- **Phase 2:** section 3, steps 0-8. Answer 1 adds two owner decisions:
  - which venues a plan may unwind on (the unwind row above);
  - the loss stop with a missing mid (the loss-stop row above).

  Step 3 (breaker) and step 2 (unwind list) become required, not optional.
- **Phase 3, in parallel:** the replay needs OKX in `make_venues`, `DATED_TICKS` and the published rules (P1, P2), an OKX maker queue, and the recorder. This touches outer `new_backtest` and the VM recorder, not the files of Phase 2 steps 0-7, so the two do not overlap.
- **Phase 4:** a new profile version with three venues; its parent must be identical with OKX off (G4).

## Not checked
- **The bodies of the restart reconciliation (C18), the loss stop and the per-venue limits (R8),** beyond the lines quoted.
- **Whether the OKX transport has a tier read** (C10). It has a fee reader (C19).
- **`ems/layer.py:676`:** whether the filled venue is always the first candidate (T7).
- **The effect of `layer._routing` being None** on the dynamic fallback (T1).
- **Scripts, the CLI paths and `benchmark.py`** (`benchmark.py:38`, `cli.py:44` default to BINANCE and BYBIT).
- **Anything at later commits** or in the working tree.
