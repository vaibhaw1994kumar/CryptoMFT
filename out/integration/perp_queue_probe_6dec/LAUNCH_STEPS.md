# Perp queue probe, phase 1 (Bybit linear + Binance USD-M): launch steps for the owner

Written 6 Dec 2026. **The owner runs every step that sends an order.** I (Claude) do not start mainnet orders, do not handle keys, and do not run anything on a VM without a separate yes. Gates: `PERP_PROBE_GATES.md` (fixed before any order). Plan: `out/integration/cost/PERP_QUEUE_VALIDATION_PLAN.md`.

Checked today without sending anything: the planned limits pass the mainnet guard. `mainnet.violations_v2(bybit_linear + binance_futures, SOLUSDT/ADAUSDT/MNTUSDT, 5000 orders, 25 per order, 200 inventory, 20 per day, 200 total, 2 open)` returns no limit violation; with no confirmation and no `OLLOG_MAINNET` it returns exactly those two refusals.

## Decisions first (owner)

1. Go or no-go for mainnet orders. Worst case by the probe's own caps: 200 USDT in total (20 per UTC day).
2. Host: the Tokyo VM (the production host, chrony, the clock is measured) or the Mac (no chrony: the run is labelled HOST CLOCK UNKNOWN). Suggested: Tokyo, from a frozen copy in a new folder, never `~/cmft` or the recorders' folders.
3. Length: 10 UTC days suggested (FIT days 1–6, CHECK 7–10, the rule in the gates file). At about 360 orders a day the 5,000-order cap lasts about 14 days, so the run is ended with the stop file.
4. Keys: a sub-account with only these markets, trade permission, no withdrawal.
5. `--fast-streams` (Binance bookTicker, Bybit orderbook.1) on or off. Suggested on: it records the top of book at about 10 ms, at the cost of disk (check free disk first; Tokyo was 79% used on 6 Dec).

## Step 1: rehearsal (no keys, nothing sent): P0a

From `order_lifecycle_logger/` on the run host, 1 hour, the private side simulated against the live mainnet public feed:

```bash
python3.12 -m ollog fillprobe --network mainnet --plan perp_v2 --paper --markets bybit_linear,binance_futures --coins-list SOLUSDT,ADAUSDT,MNTUSDT --max-orders 5000 --max-notional 25 --max-net-notional 200 --max-open 2 --loss-cap-day 20 --loss-cap-total 200 --duration-s 3600 --fast-streams --out <run folder outside data/>
```

Pass: exit 0, 0 errors, every order in a terminal state, the first REST check exact. Then `python3.12 -m ollog summarize <run>` for the aggregates.

## Step 2: keys in the run shell only: P0b

In the shell that will run the probe, typed by the owner, never written to a file or printed:

```bash
for v in BYBIT_MAINNET_KEY BYBIT_MAINNET_SECRET BINANCE_FUT_MAINNET_KEY BINANCE_FUT_MAINNET_SECRET; do read -rs "?$v: " val; export "$v=$val"; echo; done; unset val; export OLLOG_MAINNET=1
```

(`read -rs` keeps the values off the screen and out of the shell history. The `"?$v: "` prompt form is zsh; in bash use `read -rsp "$v: " val`.)

## Step 3: start (owner types the confirmation): P0c–P0e

The same command as the rehearsal, without `--paper` and `--duration-s`, with the confirmation and a stop file:

```bash
python3.12 -m ollog fillprobe --network mainnet --plan perp_v2 --markets bybit_linear,binance_futures --coins-list SOLUSDT,ADAUSDT,MNTUSDT --max-orders 5000 --max-notional 25 --max-net-notional 200 --max-open 2 --loss-cap-day 20 --loss-cap-total 200 --stop-file <run folder>/STOP --fast-streams --out <run folder outside data/> --confirm-mainnet I-ACCEPT-REAL-ORDERS
```

Run it under `nohup` or `tmux` on a VM. The probe places a far-from-touch preflight order first to prove the private stream delivers order events, and flattens reduce-only at the end (the defaults).

## Step 4: during the run

- Once a day: `python3.12 -m ollog summarize <run>`; read only aggregates (orders, fills, loss account, rejects, kill-switch stops). No order IDs or raw responses in any report.
- To stop: create the stop file (`touch <run folder>/STOP`). The loss caps and the kill switch stop it by themselves.
- Record the host clock offset at the start and once a day (P0d).

## Step 5: after the run (I can do these, on the owner's yes, from the run folder)

1. D1–D4 per day; the day split (FIT / CHECK) written with its sha256 before any CHECK row is read.
2. On the FIT days only: `ollog replay` on every configuration, `ollog calibrate` and the fill-model fit; choose the headline configuration; build and test G-1 and G-2 (gates file) on the testnet and rehearsal runs.
3. Then once: Q1–Q4 on the CHECK days, with a frozen `--src` snapshot (`python3.12 -m ollog replay --run <run> --src <frozen src> --configs ... --out ...`).
4. Results in this folder, every number with its path and label (EXPLORATORY, MEASURED_PERP_2026 for Q4), aggregates only.

## Phase 2 (OKX)

After phase 1 is running cleanly: `OKX_PHASE2.md`.
