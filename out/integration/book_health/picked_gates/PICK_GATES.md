# Book-health picks (owner 3 Dec, "Yes, pick them"): gates on the committed heads
- **Picked:**
  - core 7113dbe as **534d68f**, by hunk: core `cli.py` holds another session's uncommitted edits, which stay out of the commit and in its working tree;
  - outer 2674826 as **74095fd** (its message names core 534d68f).
- **Gate copy:** made from the COMMITTED heads only (`git archive HEAD` of both repos), so no session's uncommitted edits are in it.
- **Results:** `tests/test_feed_health.py` + `tests/test_metrics.py`: 56 passed. v1_18 3-hour identity: 26/26. G0: PASS 31/31.
