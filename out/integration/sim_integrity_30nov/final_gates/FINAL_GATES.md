# Final gates after all batches (2 Dec), frozen copy of the committed code: core dade37b, outer 071973b

- **G1** (the full suite, `-n 8`, run alone): the failure set **equals the 93 baseline, unchanged**; 4,464 passed, 15 xfailed, 6:31 (`g1_compare.txt`, `g1_pytest.log`). No new failure, so nothing was rerun alone (`g1_new_failures.txt` is empty).
  - The finisher exited 1 only because its last line read a rerun log that, with no new failure, does not exist.
- **G3: not run.** The owner, 2 Dec: "skip G3, save it for before push". The gate script was stopped by PID before the G3 replay started (`runs/G3_NOT_RUN.txt`). G3 runs just before a push or a freeze.
- **Covers, since the last full G1** (on the A5 tree): B2–B5 + Part D, step 1 + Part C, R1/R2, Step 4, the half-tick rounding and Part 3.
