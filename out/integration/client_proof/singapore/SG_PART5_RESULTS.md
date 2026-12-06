# Singapore second-host run of the 15 Oct requirement row tests (client proof, 3 Dec 2026)

**What was run:**
- **Host:** the Singapore VM (`[SG_VM_HOST_REDACTED]`, Azure Southeast Asia, 2 CPU, 3.8 GB RAM), Python 3.12.3 from `/opt/cryptomft/venv`. Nothing there was installed or changed.
- **Code:** the coordinator's frozen copy of the committed heads, `~/cmft_sg/crypto_MFT_arb_platform` (outer 93124c1 / core 3884247, sha256-checked by the coordinator). The copy has no `.git`, so the heads are as the coordinator stated them.
- **Runner:** `run_part5_sg.sh` (this folder). It runs the same 18 groups and two CLI checks as `out/integration/acceptance_15oct/part5_tests/run_tests.sh`, one at a time at nice 10, with no bytecode and no pytest cache.
- **Outputs:** `~/cmft_sg_checks/part5/` only, copied back to `part5/` here (logs and junit XML).
- **Duration:** 18:03:28 to 18:04:58 UTC, alongside the running three-venue recorder (pid 85619, untouched).

| Group | Singapore | Mac run (heads 41f2783 / dd2c6b3) | Verdict |
|---|---|---|---|
| REF02 | 13 passed | 13 passed | **PROVEN** |
| REF03 | 13 passed | 13 passed | **PROVEN** |
| REF01_REF04 | 27 passed, **1 skipped** | 28 passed | **PROVEN**, except the skip |
| DAT01 | 17 passed | 17 passed | **PROVEN** |
| DAT03 | 24 passed | 24 passed | **PROVEN** |
| DAT04 | 12 passed | 12 passed | **PROVEN** |
| DAT05 | 31 passed | 31 passed | **PROVEN** |
| DAT07 | 21 passed | 21 passed | **PROVEN** |
| ECO01 | 15 passed | 15 passed | **PROVEN** |
| ECO03_ECO05 | 13 passed | 13 passed | **PROVEN** |
| ECO06 | 34 passed | 34 passed | **PROVEN** |
| SDK01_SDK02 | 11 passed, **1 skipped** | 12 passed | **PROVEN**, except the skip |
| SDK03 | 16 passed (+ `cli version` and `cli health` exit 0) | 16 passed | **PROVEN** |
| SDK05 | 42 passed | 42 passed | **PROVEN** |
| OMS01_OMS03 | 207 passed, 6 xfailed | 207 passed, 6 xfailed | **PROVEN** |
| EMS02 | 25 passed | 25 passed | **PROVEN** |
| EMS03 | 78 passed | 78 passed | **PROVEN** |
| GAP02 | 26 passed, **1 skipped** | 27 passed | **PROVEN**, except the skip |

**No failures.** The three skips are tests that need a local file the Singapore copy does not have. Each skip is **BLOCKED** on that host, not failed:

| Test | Skip message | Status |
|---|---|---|
| `test_execution_realism::VenueMaxSizeFromTheContractMaster::test_off_then_on` | "no contract-master dump on this machine" | BLOCKED on Singapore (data file) |
| `test_session_parity_synthetic::SameTimingOnBothRuntimes::test_every_order_has_the_same_decision_send_arrival_and_fill_times` | "queue fit file not available" | BLOCKED on Singapore (data file) |
| `test_markout_by_venue_role::MarkoutDecomposeParityTests::test_decompose_true_matches_the_mm_decomposing_tracker_row_for_row` | "the MM worktree is not on this machine" | BLOCKED on Singapore (a separate worktree) |

## Not checked
- **The code differs between the runs.** The Mac run used outer 41f2783 / core dd2c6b3, an earlier commit than Singapore's 93124c1 / 3884247. The two runs agree group by group, but they are not the same code.
- **The full suite** (G1) was not run on Singapore. Only these groups were.
