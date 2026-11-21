# Owner go-ahead of 21 Nov, item 6 (a, b, c): results

EXPLORATORY. Profile v1_18, 1 SOL clip, singapore latency (ASSUMED), hedge minimum 5 USDT, fees Bybit VIP 5 + Binance VIP 9 (ASSUMED tiers). No network, no testnet or mainnet order, no key read. Backups: `crypto_MFT_arb_platform/_backups/item6_20261121_190502/`.

## (a) The testnet command, fake adapters only

```
crypto-stat-arb live-paper --execution-mode venue_testnet --real-orders-testnet \
  --strategy-setup new_backtest.session_replay:live_paper_setup --strategy-profile perp_perp_maker_taker_v1_18 \
  --config CFG --max-runtime-seconds N --binance-market linear --bybit-market linear
```

What it does, in order (core `cli.py`: `build_live_paper`, `testnet_command_problems`):
1. **No `--real-orders-testnet`:** refused with the old text (credentials never on the command line). `--real-orders-testnet` without venue_testnet is refused too.
2. **Refusals before any secret is read** (one message listing every problem):
   - `--queue-sim` / `--maker-dry-run` (simulated venues) or no `--strategy-setup` / `--strategy-profile`;
   - the config's origin is not the `--strategy-profile`. This closes a gap: the CANDIDATE check reads the config's origin, so a v1_18 config with a v1_17 strategy would otherwise have passed;
   - the profile is not CANDIDATE;
   - `real_order_problems` not empty;
   - an amend proof not recorded (`case2i_passed`, `testnet_amend_drill_passed`);
   - no `oms.session_limits`, or a clock gate with no source (A3);
   - `--max-runtime-seconds` missing or 0: the session length bound. Flatten and cancel-all start `--flatten-lead-seconds` (20 s) before it.
3. **Adapters:** `cli.TESTNET_ADAPTER_FACTORY(cfg, args, setup)`, called once, only after step 2 passes. **Keys from environment variables (your choice, 21 Nov):**
   - `BYBIT_TESTNET_KEY`, `BYBIT_TESTNET_SECRET`, `BINANCE_FUT_TESTNET_KEY`, `BINANCE_FUT_TESTNET_SECRET`: the drill's Keychain account names, so one key pair serves both.
   - A missing variable refuses before any request; the message names the variables, never a value.
   - `testnet.EnvironmentTestnetSecretManager` reads a variable at each request and stores nothing. Rotate and revoke are refused. It is labelled `process-environment-testnet-only`, `production_ready = False`, under a broker with `production=False`; the core's guard against an "environment" production backend is not bypassed.
   - `testnet.environment_testnet_adapters` builds the adapters with `build_testnet_adapters` (testnet hosts only, accounts verified, Bybit margin mode from the profile's `verify_account`). The broker's metadata and audit, with no secret in them, go to `OUTPUT_DIR/testnet_credentials`.
4. **Account start-up checks** run in `LivePaperSession` on the venues' own answers before any order: A8 (one-way, cross, leverage 10), A6 (tiers read), F07 (effective rules), the fee check. The Binance testnet leverage, which must be 10, is still open on the real account.
5. **Session bounds from the profile:** order rate 2/s, burst 5 (A1); daily loss stop -5 USDT per SOL of clip, latched kill switch (A2); clock gate on chrony (A3).
6. **Printed result:** aggregates only (status, mode, lifecycle, `real_order_audit`, `operator_open_items`, the common-set counts, the summary path). Order-level files stay in the run directory on this host.

**Secret source: decided (environment variables, 21 Nov).** No key was read: every test uses fake values and fake HTTP.

**For the drill plan, not built:** the live feed reads the **mainnet** public books by default (`--binance-ws-base`, `--bybit-ws-url` unset), while orders would go to the testnet books, whose prices differ. Either point the feed at the testnet hosts for the drill, or state why mainnet prices are acceptable.

Tests (`tests/test_paper_queue_sim.py::TestnetCommand`, 6): the flag exists and is off by default; without it nothing is built or read; every refusal fires with the factory never called (9 cases); the default source is environment variables, and missing keys refuse naming the variables; the environment manager reads at request time and is read-only; the factory builds testnet-host adapters and writes no secret (`EnvironmentTestnetKeys`, 2); a wrong leverage (20) refuses through the command with nothing sent; the armed command builds the CANDIDATE session on the fake venue adapters with its limits, the account checks and nothing sent at start; the printed summary drops order rows.

## (b) Paper writes the common set; the replay writes latency_report.json; guard B

- **One function for the rows, one writer:**
  - `session_replay.session_records(session, strategy)` builds orders, fills, signals and decision events. `SessionReplay.result()` now calls it; the code moved, it did not change.
  - `write_session_common` writes `session_signals/orders/fills`, `session_decision_events` (only when any), the intent journal and `session_pair_economics`. `write_result` calls it.
- **Paper:**
  - `live_paper_setup` returns `session_writer` (`paper_session_writer`). The core's `LivePaperSession` takes `session_writer=` and calls it at the end, so the core imports no backtester. The CLI passes it.
  - Paper writes `session_orders`, `session_fills`, `session_signals`, `session_decision_events` (only when any), `session_pair_economics` and a paper `session_manifest.json` with no replay-only sections.
  - Its intent journal is the one streamed per record (W2a); it is not written twice.
  - `paper_summary.json` gains `session_common_set`: file names and counts.
- **Replay `latency_report.json`:**
  - The core's `TradingSession.latency_report()`, behind the switch `latency_report` (observe-only, **ON in v1_18** by your rule, off elsewhere).
  - One change: `wall_clock_stages` keeps counts and drops the host's processing timings, which differ from run to run, so a replay repeats byte for byte. Labelled MODEL_DERIVED.
- **Guard B:** `session_replay.COMMON_SESSION_SET` (10 files) and `common_set_problems(run_dir)`. `session_decision_events.jsonl` absent means none; when present it must be JSON lines.
- **Tests:** `tests/test_single_candidate.py::GuardB`, 4:
  - the rule;
  - the replay with the candidate's switches writes the set; latency_report is observe-only (only that file differs) and repeats byte for byte;
  - a paper session writes the set through the shared writer;
  - both runtimes call the same two functions.
  - `test_core_accounting` profile-difference set: + `latency_report`.

## (c) Non-edge close withdrawal, off by default

- `arb.close_withdraw`, in the core `ArbConfig`, registered under guard A:
  - `all`: the default, every profile, today's rule.
  - `edge_closes_only`: a resting closing quote whose signal's `close_trigger` is not `edge` is skipped by both the validity withdrawal and the funding-window blanket withdrawal (`ArbSessionStrategy._withdraw_exempt`). Opening quotes and edge closes are withdrawn as before.
- Refused unless `close_pairs: reduce_only_quote` and `close_reservation: true`, because the trigger is recorded only with the reservation.
- Counted in `breaker_report.close_withdraw` (exempt checks, distinct orders), only when it is on.
- **OFF in v1_18 and in the CASE profile** (absent = `all`). time_stop stays off.
- Tests (`tests/test_funding_term.py::CloseWithdrawExemption`, 3): both withdrawal paths, on and off; validation; off in v1_18 and the CASE profile.

## v1_18 after item 6

`latency_report: true` added (observe-only). File hash `ec2cd611` -> **`7adcbeef72181ae98259082534588c0aa0d07efb2aa5cdd21bca9df2ef7d21cf`**, re-pinned in `out/integration/GATES.md`. NOT FROZEN, READY TO PIN; you pin it.

## Gates

Runs in `item6/runs/`, compares `item6/runs/compare_*.json`.

| Gate | Result |
|---|---|
| G1, full suite against 93 | **UNCHANGED** (93: 92 failed + 1 error; 4,090 passed, +13 new tests); `item6/g1_serial.log`, `item6/g1_compare.txt` |
| G0 pinned hashes | **30/30 PASS** after the v1_18 re-pin (`item6/g0.txt`) |
| G3, v1_9 identity (full 29 Oct day) | **14/14 equal** to `w1d/identity_1sol_v19`: the moved replay writer changed no byte |
| v1_18 (`7adcbeef`) full day against the A1-on reference (`phase3_build/runs/a1_on`, `ec2cd611`) | differs only in `latency_report.json` (new) and the effective-settings hash; every other file equal (27 compared). Guard B on this run: complete |
| 6 c ON against OFF, CASE profile | first 3 hours: identical (1 signal, 0 fills: no pair opened, so no closing quote to exempt). Not evidence either way; the full-day pair is below |


## 6 c: ON against OFF, full 29 Oct day (CASE profile v1_18_case_exit_triggers: time_stop and funding triggers on)

EXPLORATORY, 1 SOL clip, singapore latency (ASSUMED), fees Bybit VIP 5 + Binance VIP 9 (ASSUMED). Same day, same profile; ON adds `--set arb.close_withdraw=edge_closes_only --case close_withdraw_edge_closes_only`. Runs `item6/runs/caseday_off`, `caseday_on`; compare `item6/runs/compare_caseday_on_vs_off.json`. Both ran with other jobs at the same time (the wall times are not comparable; the outputs are deterministic).

| | OFF (today's rule) | ON (edge_closes_only) |
|---|---|---|
| signals | 2,642 (2,510 time_stop, 18 edge, 114 opening) | 497 (268 time_stop, 18 edge, 211 opening) |
| orders | 2,689 | 715 |
| fills | 87 | 256 |
| quotes withdrawn | 2,576 | 226 |
| non-edge closing orders kept from withdrawal | n/a | 338 distinct orders (89,129 checks) |
| position at the end | Bybit +1.90 / Binance -1.90 SOL | Bybit +0.917 / Binance -0.91 SOL |
| equity at book mids (USDT, from 2,000) | -0.342 | -1.664 |

What it shows:
- OFF, a time_stop closing quote is withdrawn at once (it rests at the touch whatever its edge) and sent again: 2,510 time_stop signals and 2,576 withdrawals in the day, while the pairs stay open (1.9 SOL each side at the end).
- ON, the closing quotes rest until their lifetime: churn falls by about 90 per cent, closes fill (256 fills against 87), and the open pairs end smaller.
- The closes cost money: they rest at the maker touch whatever the edge, so the day ends 1.32 USDT lower at mids. This is the expected price of forced closes, not a result to quote.
- Every file differs except the funding, economics and route-free files, because the orders differ; no behaviour change in v1_18 itself (the key is absent there).

The switch stays OFF in v1_18 and in the CASE profile (owner 21 Nov; time_stop stays off). Turning it on is the owner's decision.
