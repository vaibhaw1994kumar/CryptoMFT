# Acceptance (g): 30-minute paper session on the Singapore VM with the recorder I/O thread (4 Dec 2026)

**Owner, 4 Dec (relayed by the option2 session):** "yes, run the VM test after the I/O thread". This yes covers this one test only.

**Status:** pass rule written BEFORE the run (this section). Results are added below after it.

## Setup

**Profile:** `perp_perp_maker_taker_v1_21` (owner 4 Dec, item 7: "v1_21"), lifecycle TEST.
- It is v1_20 plus four switches: `oms.unwind_maker_venue_first`, `operations.paper_events_from_recording` (retention ON), `feed_health.recorder_close_worker` and `feed_health.recorder_io_thread`.
- `unwind_maker_venue_first` changes only how a residual is unwound. It does not touch the recorder, so it cannot affect the pass rule.

**Session:**
- INTERNAL_PAPER with `--queue-sim`, on the live PUBLIC Binance and Bybit linear feeds. No keys, no orders.
- 1 SOL, 30 minutes.
- `--rotate-bytes 8388608` (8 MB parts). This is the size where the inline stall was seen (about 755 ms every 17 s on Tokyo), and the size the Singapore recorder uses. It gives about 100 part closes in 30 minutes, against 3 to 4 at the 256 MB default.

**Code:**
- A frozen copy in a NEW folder on the VM, made by git archive of the committed heads and checked by sha256.
- Interpreter `/opt/cryptomft/venv/bin/python`, `nice -n 19`.
- Never touched: `~/cmft*` folders of other runs, `/opt/cryptomft`, `cryptomft.service`, the running recorder (pid 85619).

**Run wrapper:** `vm_test/run_vm_paper.py`.
- The paper config and the `live-paper` arguments are the parity command's own (steps 1 and 2 only; no replay).
- Two observation hooks: GC pauses (`gc.callbacks`) and `os.fsync` wall time.

**Analysis afterwards:**
- `scripts/rot_delay.py` on the session folder: book arrival minus exchange time, in the 2 s after each part start against elsewhere.
- `scripts/window_fit.py`.
- VM fsync per row: total fsync time divided by the rows written.
- GC pauses over the 30 minutes.

## Pass rule (written before the run)

The owner's words: "books over 500 ms no longer cluster after part closes".

**Measure:** for each venue (Binance, Bybit), from `rot_delay.py`:
- r = the share of books over 500 ms in the 2 s after a part start;
- e = the same share elsewhere.

**Verdict:**

| Verdict | When |
|---|---|
| **PASS** | For every venue, r ≤ max(1%, 2 × e). |
| **FAIL** | Any venue has r > max(1%, 2 × e). |
| **INCONCLUSIVE** | The control does not show the condition. |

**Control (same host, same time):** the Singapore recorder `rec3v_sg` (pid 85619) runs inline, with no close worker and 8 MB parts. `rot_delay.py` on its parts that fall inside the paper session's 30 minutes is the control.
- If the control's Bybit r is under 5%, the stall did not show on this host in this half hour, and the test cannot tell. The verdict is then INCONCLUSIVE.

**Binance caveat:** parts rotate by bytes, so rotations crowd into Binance bursts, when Binance is late anyway (the confounder in `../closeworker_vm_1h`). A Binance-only excess with Bybit at 0 is reported as that, not as a loop block. All arrival stamps come from one event loop, so a loop block would delay both venues.

**Earlier reference:** Tokyo VM, recorder only, close worker on, 1 h (`../closeworker_vm_1h/CLOSEWORKER_VM_1H_RESULTS.md`, section 3).

| Venue | r with the close worker | e | r inline (rec3v) |
|---|---|---|---|
| Bybit | 0 | 0 | 11.8% |
| Binance | 2.8% | 1.3% | 19.5% |

**Reported, with no pass bound:**
- the I/O thread's `max_lag_ms`;
- `signals_blocked_by_recorder_lag`: a hold that fired is a finding;
- `recorder_io_hold`;
- fsync per row, and fsync per call p50/p99/max;
- GC pauses: per generation n, p50 and max, and gen-2 over time;
- the RSS at the end.
