# Changes after the C4 gate (22-23 Nov): suite run

Uncommitted, on the Mac working copy only. They are separate from C4 and stay out of a C4 commit. `working_tree_diff.txt` lists the whole working-tree diff at the start of this run; it includes C4, which has its own gate in `../c4/`.

| Change | Files | Switch | Tests |
|---|---|---|---|
| Testnet fee case (A3 T1, owner 22 Nov) | core `fees.py` (tiers `bybit_perp_testnet` 2.0/5.5, `binance_perp_testnet` 2.0/4.0), core `cli.py` (`testnet_override_problems`: venue_testnet accepts only `fee_presets.<venue>=<that venue's testnet tier>` with `--strategy-case`) | none (no profile names the tiers) | `tests/test_paper_queue_sim.py::TestnetFeeCase` (3) |
| Recorder write timer (A1 follow-up, owner 23 Nov) | core `live_feed.py` (`_note_record_write`, `recorder_write_report`, timing around `record_event` and `record_trade`; summary and feed-health block), core `paper_live.py` (paper EVENT row `record_write_ns`) | none: measurement only | `tests/test_live_feed_a9.py::RecorderWriteTimerAndTradeArrival` (5, shared) |
| Trade arrival stamps (A1 follow-up, owner 23 Nov) | core `live_feed.py` (`trade_arrival_stamp` setting, trade reader task, stamps on the wire record and the trade trace row; `receive_ts_ns` unchanged), core `paper_live.py` (mapping), core `config.py` (session_limits key) | `oms.session_limits.trade_arrival_stamp`, OFF by default, absent from every profile; observe-only | as above |

## Gate
| Gate | Result |
|---|---|
| G1, full suite against 93 | **UNCHANGED** (93: 92 failed + 1 error; 4,133 passed = 4,125 after C4 + 8 new), 941 s; `g1_serial.log`, `g1_compare.txt` |
| Recorder byte identity (golden hashes in `test_live_feed_a9.py::RecorderBytes`) | equal: recordings are byte-identical with the new switch off |
| Replays | not affected by construction: the fee tiers are named by no profile, and the timer and the trade stamps live only in the live feed (a replay has no live feed). No replay run was needed for this batch |

Backups: `crypto_MFT_arb_platform/_backups/a3_testnet_fee_case_20261122_230401/`, `crypto_MFT_arb_platform/_backups/a1_recorder_timer_trade_arrival_20261123_003850/`.
