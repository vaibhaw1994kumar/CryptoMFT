# 15 Oct acceptance: proof per requirement (PART 5)

Owner's close-out and acceptance order, 3 Dec 2026, PART 5. Docs only, no code. Source of the values: `out/integration/req_gaps_15oct/acceptance_proof/proof_map.json`; the table is in `docs/requirements_traceability.md` (core and outer copies identical).
PROVEN only with an evidence file from THIS acceptance run (`out/integration/acceptance_15oct/<stage>/`).

## Counts per group

| Group | PROVEN | NOT PROVEN | BLOCKED | Rows |
| --- | --- | --- | --- | --- |
| REF | 0 | 4 | 1 | 5 |
| DAT | 0 | 7 | 0 | 7 |
| ECO | 0 | 6 | 0 | 6 |
| SDK | 0 | 4 | 1 | 5 |
| OMS | 0 | 4 | 0 | 4 |
| EMS | 0 | 2 | 1 | 3 |
| GAP | 0 | 1 | 3 | 4 |
| **All** | 0 | 28 | 6 | 34 |

## Every row that is not PROVEN

| ID | Proof | Evidence file | Stage |
| --- | --- | --- | --- |
| REF01 | NOT PROVEN | awaiting the acceptance run | - |
| REF04 | NOT PROVEN | awaiting the acceptance run | - |
| REF02 | NOT PROVEN | awaiting the acceptance run | - |
| REF03 | NOT PROVEN | awaiting the acceptance run | - |
| REF05 | BLOCKED: Bybit cancel-on-disconnect (DCP) is only for institutional accounts (Bybit docs, ITEM1_RESULTS.md); the Bybit institutional account is not available. Bybit authentication and UID limits are still ASSUMED | none for the Bybit part; the Binance part may be shown by the acceptance run | - |
| DAT01 | NOT PROVEN | awaiting the acceptance run | - |
| DAT02 | NOT PROVEN | awaiting the acceptance run | - |
| DAT03 | NOT PROVEN | awaiting the acceptance run | - |
| DAT04 | NOT PROVEN | awaiting the acceptance run | - |
| DAT05 | NOT PROVEN | awaiting the acceptance run | - |
| DAT06 | NOT PROVEN | awaiting the acceptance run | - |
| DAT07 | NOT PROVEN | awaiting the acceptance run | - |
| ECO01 | NOT PROVEN | awaiting the acceptance run | - |
| ECO02 | NOT PROVEN | awaiting the acceptance run | - |
| ECO03 | NOT PROVEN | awaiting the acceptance run | - |
| ECO04 | NOT PROVEN | awaiting the acceptance run | - |
| ECO05 | NOT PROVEN | awaiting the acceptance run | - |
| ECO06 | NOT PROVEN | awaiting the acceptance run | - |
| SDK01 | NOT PROVEN | awaiting the acceptance run | - |
| SDK02 | NOT PROVEN | awaiting the acceptance run | - |
| SDK03 | NOT PROVEN | awaiting the acceptance run | - |
| SDK04 | BLOCKED: needs a push to run CI on the current code (owner: never push to GitHub); the VM is not deployed from a built release | none: CI must run on pushed code | - |
| SDK05 | NOT PROVEN | awaiting the acceptance run | - |
| OMS01 | NOT PROVEN | awaiting the acceptance run | - |
| OMS02 | NOT PROVEN | awaiting the acceptance run | - |
| OMS03 | NOT PROVEN | awaiting the acceptance run | - |
| OMS04 | NOT PROVEN | awaiting the acceptance run | - |
| EMS01 | BLOCKED: dynamic routing is across three venues; the three-venue replay is not built and the testnet factory refuses three venues | none | - |
| EMS02 | NOT PROVEN | awaiting the acceptance run | - |
| EMS03 | NOT PROVEN | awaiting the acceptance run | - |
| GAP01 | BLOCKED: re-run with C2, by the CI job on pushed code (owner: never push) | none: the target-runtime job runs in CI | - |
| GAP03 | BLOCKED: the target platform (Linux x86-64, CPython 3.12) is validated by the CI job, which needs a push (owner: never push) | none: the target-runtime job runs in CI | - |
| GAP02 | NOT PROVEN | awaiting the acceptance run | - |
| GAP04 | BLOCKED: needs recordings across several market regimes and real order outcomes, including the first mainnet probes (no mainnet key or order allowed) | none | - |
