# 15 Oct items 5 and 6: status (3 Dec 2026)

## Item 5: OKX
| Part | Status |
|---|---|
| REST book cross-check | DONE by the build session: core 212940f, outer 3c71d13 (OFF unless rest_reconcile_seconds is set) |
| Post-only switch settable | DONE by the build session: `oms.okx_postonly_cancel_source` (OKX cancelSource 31 = post-only reject), core fb35066 + 14fb93d, outer a52df19 (switch row), OFF |
| Tier reader | OWNER DECISION (open since 2 Dec): OKX risk tiers are read by `OkxV5SwapDemoTransport.account_risk_tiers`; which source the live session uses for OKX tiers (account read vs ASSUMED table) is yours to choose |

## Item 6: the v1_19 candidate (a PROPOSAL; nothing built)
A new profile = v1_18 + switches. Which switches turn on is the owner's decision. Grouped by what they change:

| Switch | Changes decisions? | Proposal |
|---|---|---|
| quote_record, markout_views (horizons 0.05..30 s), opportunity_report, pair_ledger, cost_chain, arb.funding_counterfactual (Phase 4) | No: observation; full 29 Oct day on the VM equal decisions | ON |
| oms.persistent_http (item 2) | No (live connections only; latency gain unmeasured) | ON |
| oms.cancel_on_disconnect, BINANCE only, window 60 s, refresh 15 s (item 1) | Live safety: cancels resting Binance orders if the session stops re-arming | ON for BINANCE |
| oms.cancel_on_disconnect for BYBIT | needs an institutional account + the dcp websocket topic (not built) | OFF until the account is confirmed |
| oms.cancel_on_disconnect for OKX | UNVERIFIED endpoint | OFF until a demo drill |
| arb.funding_horizon settlements + arb.planned_holding_s (P6) | YES: changes the edge when funding data exists (none in the 29 Oct capture) | owner |
| venue max size / price band (item 3) | YES where values are set (refuses orders); no values exist yet | needs the data source first |

Building v1_19 = one new YAML (profiles/ needs `git add -f`), its switch notes, a G4 off-identity run (v1_19 with the new switches off equals v1_18) and an ON run; pinning it in GATES.md is the gates session's job.
