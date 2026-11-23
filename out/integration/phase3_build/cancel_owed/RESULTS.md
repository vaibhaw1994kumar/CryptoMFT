# Cancel-owed fix (owner 23 Nov, "Yes, both"): gates

Uncommitted. The fix is in core `oms.py`, `execution.py`, `config.py`, `config_schema.py`, outer `new_backtest/profiles.py`, and the tests in `tests/test_oms_amend.py::CancelOwedResend` (8). The design and the bug it closes are in `out/integration/cancel_race/CANCEL_RACE_FINDING_23NOV.md`. The switch `oms.cancel_owed_resends` is OFF in every profile; v1_18 is unchanged (f2f2f096). Backups: `crypto_MFT_arb_platform/_backups/cancel_owed_20261123_021532/`. Replays read the frozen snapshot `snap/` (core e99f289 + the diff in `snap/core_head.txt`).

| Gate | Result |
|---|---|
| G1, full suite against 93 | **UNCHANGED** (93: 92 failed + 1 error; 4,141 passed = 4,133 + 8 new), 939 s; `g1_serial.log`, `g1_compare.txt` |
| Related OMS and session suites | 204 passed (test_oms_amend, test_restart_resilience, test_failure_injection, test_s0_session, test_feed_health, test_session_breaker) |
| G3, v1_9 identity, full 29 Oct day | **14/14 equal** (`runs/compare_G3.json`) |
| Switch-off identity, full 29 Oct day, v1_18 against `c4/runs/v118_off` | **27/27 equal**, no difference at all (`runs/compare_v118_off_vs_c4_early.json`) |
| Switch on (`oms.cancel_owed_resends=2`, CASE cancel_owed_resends_2) against off, FIRST 3 HOURS of 29 Oct (owner 23 Nov: "cut short and accelerate"; the full-day on run was stopped) | every file equal; only the effective-settings hash differs (the labelled override): the simulator never rejects a cancel for an open order, so the switch is inert in replays (`runs/compare_on_vs_off_3h.json`) |
| G0 | not re-run for this change (no pinned file touched); last 30/30 after the three commits |

Not verified: the resend on a real venue that rejects a cancel for a resting order. The testnet drill (`out/integration/tokyo_vm/option_iii/`) never saw that race (0 of 10 immediate cancels rejected), so the resend never fired there.
