# 15 Oct acceptance: proof per requirement (PART 5)

Owner's close-out and acceptance order, 3 Dec 2026, PART 5. Docs only, no code. Source of the values: `out/integration/req_gaps_15oct/acceptance_proof/proof_map.json`; the table is in `docs/requirements_traceability.md` (core and outer copies identical).
PROVEN only with an evidence file from THIS acceptance run (`out/integration/acceptance_15oct/<stage>/`).
Evidence so far: `part5_tests/` (each row's own tests, run 3 Dec on committed heads outer 41f2783 / core dd2c6b3, all passing; `run_tests.sh`, `summary.txt`, `heads.txt`) and `part2/gates/` (v1_18 3-hour identity 26/26, G0 31 PASS). PROVEN by a test means the mechanism works under test; where its switch is OFF in v1_19, that is unchanged, and the table's Not verified column still applies.

## Counts per group

| Group | PROVEN | NOT PROVEN | BLOCKED | Rows |
| --- | --- | --- | --- | --- |
| REF | 2 | 2 | 1 | 5 |
| DAT | 5 | 2 | 0 | 7 |
| ECO | 4 | 2 | 0 | 6 |
| SDK | 3 | 1 | 1 | 5 |
| OMS | 3 | 1 | 0 | 4 |
| EMS | 2 | 1 | 0 | 3 |
| GAP | 1 | 0 | 3 | 4 |
| **All** | 20 | 9 | 5 | 34 |

## Every row that is not PROVEN

| ID | Proof | Evidence file | Stage |
| --- | --- | --- | --- |
| REF01 | NOT PROVEN: venue max size is held for Binance and Bybit (operations.venue_max_size_from, OFF), but the venue price bands are not held (source UNVERIFIED) and OKX is not in the contract-master dump | `acceptance_15oct/part5_tests/REF01_REF04.xml` (venue max size, test_execution_realism.py) | test: test_execution_realism.py (close-out Part 2 item 3) |
| REF04 | NOT PROVEN: as REF01 (venue price band not held; OKX max size unchecked) | `acceptance_15oct/part5_tests/REF01_REF04.xml` | test: as REF01 |
| REF05 | BLOCKED: Bybit cancel-on-disconnect (DCP) is only for institutional accounts (Bybit docs, ITEM1_RESULTS.md); the Bybit institutional account is not available. Bybit authentication and UID limits are still ASSUMED | none for the Bybit part; the Binance part may be shown by the acceptance run | - |
| DAT02 | NOT PROVEN: partial; the start refusal without the derivatives stream (ordered 2 Dec) has no evidence in this run; OKX derivatives OFF; 29 Oct has no stream | none | - |
| DAT06 | NOT PROVEN: backup-and-restore needs a run on the VM (C3), which needs the owner's yes | none | - |
| ECO02 | NOT PROVEN: depends on DAT02 (without the stream the predicted-funding term falls back to zero) | none | - |
| ECO04 | NOT PROVEN: auto-deleveraging and the insurance fund are labelled NOT MODELLED; margin tiers ASSUMED in replay | `acceptance_15oct/part5_tests/ECO03_ECO05.xml` (the label only) | test: test_transfers.py RequirementGapsC4Tests |
| SDK04 | BLOCKED: needs a push to run CI on the current code (owner: never push to GitHub); the VM is not deployed from a built release | none: CI must run on pushed code | - |
| SDK05 | NOT PROVEN: the owner lease is wired but OFF and fences one host only; two hosts on one account are not prevented; no restart drill | `acceptance_15oct/part5_tests/SDK05.xml` (resilience.py tests only) | test: test_restart_resilience.py |
| OMS04 | NOT PROVEN: partial; replace_queue_priority is assumed (no venue docs), and okx_postonly_cancel_source is not in the session config | none | - |
| EMS01 | NOT PROVEN (no longer BLOCKED): the three-venue replay runs a full day (map respected, ROUTE_NOT_MAPPED 0, pair = bridge) and the testnet factory starts three venues (drill: quote, cancel, real fill and hedge PASS on all three pairs); dynamic routing showed one decision kind only, no hedge was split across venues, and decisions cannot be reproduced from their records (scores not recorded) (EMS 4 Dec) | `ems_routing_4dec/EMS_ROUTING_RESULTS.md` (steps 8-12) | EMS 4 Dec: three-venue replay day + testnet drill |
| GAP01 | BLOCKED: re-run with C2, by the CI job on pushed code (owner: never push) | none: the target-runtime job runs in CI | - |
| GAP03 | BLOCKED: the target platform (Linux x86-64, CPython 3.12) is validated by the CI job, which needs a push (owner: never push) | none: the target-runtime job runs in CI | - |
| GAP04 | BLOCKED: needs recordings across several market regimes and real order outcomes, including the first mainnet probes (no mainnet key or order allowed) | none | - |
