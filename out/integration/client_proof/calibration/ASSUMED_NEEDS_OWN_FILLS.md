# v1_19 parameters that need OUR OWN fills or orders, and so stay ASSUMED (client proof step 6, 3 Dec 2026)

**What this is.**
- Public market data (books, trades, funding, marks) cannot calibrate any of the parameters below.
- Each one needs our own orders on a venue: acknowledgements, fills, cancels or hedge outcomes. No mainnet orders exist. Testnet orders exist only for a few drills.
- Source: `profiles/perp_perp_maker_taker_v1_19.yaml`, its own labels quoted.

| Parameter (v1_19) | Value | Its own label | What would calibrate it | Status |
|---|---|---|---|---|
| Entry and cancel latency (`latency_preset: tokyo_host_measured`, entry_ms / cancel_ms) | 5 ms one way per venue | "ASSUMED: intra_tokyo_5ms_not_measured_on_mainnet" (`simulation/latency_model.py:90`) | Send-to-ack and cancel-to-ack times of our own mainnet orders from the Tokyo VM. The testnet REST round trips (35-280 ms) open a new TLS connection per request and are not used | ASSUMED; BLOCKED (no mainnet orders) |
| `arb.p_fail` | 0.07 | "PLACEHOLDER — NOT MEASURED" | Our hedge failure rate | ASSUMED |
| `arb.loss_fail_bps` | 7.8 | "SCENARIO, NOT CALIBRATED" | The cost of our failed hedges | ASSUMED |
| Maker queue (`maker.unknown_queue_model` depth_aware, fitted per day; `unknown_queue_fallback` 25) | per-day fit | `queue_parameters: SPOT_PRIOR_PERP_UNVALIDATED` | Our resting perp quotes' fill times against the queue ahead at placement | ASSUMED |
| `maker.cancel_model: proportional` | — | "CALIBRATED (fill-evidence study 2026-10-30)", but under `queue_parameters` SPOT_PRIOR_PERP_UNVALIDATED | Our perp quote fills | ASSUMED for the perp |
| Fill evidence rules (`fill_evidence: trade_confirm`, `opposite_cross_fills`, `opposite_cross_confirm_ms: 500`, `opposite_cross_cap_to_print`) | as set | "CALIBRATED — PROVISIONAL" | Our fills compared with the public prints | ASSUMED (rules, not fitted on our fills) |
| `postonly_reject_model: on` (modelled PostOnly rejects) | — | MANDATORY | Our PostOnly reject rate at arrival | ASSUMED |
| `hedge_move_calibration` (45 ms arrival estimate) and `adverse_table` (S1) | pinned files | "PROBE_ARRIVAL_ESTIMATE_45MS…EXPLORATORY", "MARKET_DATA_LABELS_TRAIN_ONLY…" | Public data gives the market's move; **the move after OUR fill** (selection on our quotes) needs our fills. Fitted on March 2024 | Market part: data; own-fill part ASSUMED |
| `execution.hedge.max_slip_bps` | 15 | "ASSUMED (owner 12 Nov)" | Our hedge slippage distribution | ASSUMED |
| Residual and unwind (`unwind_band_bps`, `unwind_max_attempts`, `residual_limit`, `hedge_unknown_escalation`) | 15 bps, 3, 5 s / 30 s | "DECISION_PENDING_CALIBRATION" | Our hedge outcomes | ASSUMED |
| `fill_headroom_base`, `net_ceiling_multiple`, breaker thresholds | 0.25, 1.0, as set | "DECISION_PENDING_CALIBRATION" | Our fills and residuals over time | ASSUMED |
| `arb.funding_expected_holding_s` | 28800 (8 h) | "ASSUMED; to be replaced by the measured median holding time from the stage-0 logs" | How long our pairs stay open (fill to close), which only our own fills show. The recorded RATES are public data (`CALIBRATION_REPORT.md` section 6): as a difference of the 2–3 Dec medians the 8 h charge is about 0.8 bps for long Bybit / short Binance, close to `min_net_edge_bps` 1.0 (0 on 29 and 30 Oct, a credit floored at zero) | ASSUMED (holding time); rates PROVEN from data |
| `arb.participation_max` / window | 0.10 / 60 s | E3 owner decision (a policy) | A policy, not a fitted number; our market share would show whether it binds | ASSUMED (policy) |
| Fees (`fee_presets`) | Bybit VIP5 + Binance VIP9 | `PUBLIC_SCHEDULE_UNVERIFIED…` | The accounts' own rates (`account_fee_check` reads them at a real-order start) | NOT PROVEN until an account read |
| `cancel_on_disconnect` window / refresh | 60 s / 15 s, Binance only | ASSUMED | A disconnect drill on our account | ASSUMED |
| `own_impact: overlay` and Level 3 impact (when used) | — | the impact fit is OBSERVATIONAL (public prints, no trader ids) | Our own takes' effect on the book | ASSUMED (observational proxy) |

**Not on this list:** parameters that public recorded data can check. Those are in `CALIBRATION_REPORT.md`: feed latency, book gaps, spread, depth and walk, trade arrival, funding and the cross-venue basis.
