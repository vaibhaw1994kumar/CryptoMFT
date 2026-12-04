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

## Results (4 Dec, run 16:24:08–16:54 UTC; written after the run)

**Run:**
- Singapore VM, folder `~/cmft_v121_vmg_20261204T162324`: frozen outer d28aa81 + core bef5200, git archive, 1,252 files checked by sha256 on the VM.
- Python pid 142125, nice 19, exit 0.
- The folder stays on the VM. Small results copied back to `vm_test/results/` (1.8 MB): `analysis/`, `run/gc_pauses.json`, `run/fsync_timing.json`, the summaries, the part manifests and `run.log`.
- Session: profile v1_21 (TEST, `candidate_evidence` false), 76 parts at 8 MB, 1,801.7 s. Integrity: `stage_counts` consistent in all 76 parts, no persistence error, no event dropped from memory, the retention rebuild missing 0 rows.
- **Control:** the Singapore recorder `rec3v_sg` (inline, no close worker, three venues, 8 MB parts). 97 of its parts started and closed inside the same window. They were linked read-only into `control_parts/`; the recorder was not touched.

### Verdict by the rule written before the run: INCONCLUSIVE

`analysis/rot_delay_vmg.json`, `analysis/rot_delay_control.json`. r = books over 500 ms in the 2 s after a part start; e = the same elsewhere.

| | Venue | r | e | Rule: r ≤ max(1%, 2e) |
|---|---|---|---|---|
| Paper, v1_21 (thread on) | Bybit | **0 / 6,607 = 0%** | 10 / 70,833 = 0.014% | met |
| Paper, v1_21 (thread on) | Binance | 10 / 1,416 = 0.71% | 13 / 15,478 = 0.084% | met (under the 1% floor; but 8.4× e) |
| Control, inline | Bybit | **66 / 8,567 = 0.77%** | 21 / 68,957 = 0.030% | |
| Control, inline | Binance | 17 / 1,867 = 0.91% | 4 / 15,313 = 0.026% | |
| Control, inline | OKX | 27 / 1,934 = 1.40% | 8 / 15,949 = 0.050% | |

- Both venues of the paper session meet the bound.
- But the control's Bybit r is 0.77%, under the 5% I set for "the stall shows on this host". So by the rule the test **cannot tell**: INCONCLUSIVE.
  - The control does cluster (25–35× its own e), but far less than rec3v on Tokyo (11.8%).
  - The Singapore recorder's 23 h of full windows stall less here than on Tokyo.
- **Pointing the same way, but not the pre-written measure:**
  - Bybit late books after a close: 66 inline against **0** with the thread.
  - The loop block at a close (`window_fit`'s `close_total`, `analysis/close_total_compare.json`):

    | | Parts | p50 ms | p90 ms | max ms | Over 100 ms |
    |---|---|---|---|---|---|
    | Control, inline | 97 | 426 | 497 | 847 | 97 |
    | Paper, thread | 76 | **20** | 100 | 221 | 7 |

    At live rates `close_total` includes the wait for the next frame, so about 20 ms is near the floor of this measure.
- **Binance still has more late books after a close than elsewhere** (0.71% against 0.084%). The control's ratio is higher (0.91% against 0.026%). This is the same confounder as on Tokyo: rotations by bytes crowd into Binance bursts. NOT PROVEN either way.
- **The 7 closes over 100 ms (118–221 ms) are NOT ATTRIBUTED.** None has a GC pause over 5 ms within −0.5 to +1 s.

### fsync on the VM (asked by the owner): about 0.40 ms per row

`run/fsync_timing.json`, `analysis/rows_*.txt`:
- 62,830 fsync calls in 30 min: p50 **3.4 ms**, p99 19.8 ms, max **537 ms**. Total 292.6 s.
- The hook timed every `os.fsync` in the process: the I/O thread's and the close worker's. So 292.6 s is fsync time **summed over both threads**, about 16% of the wall clock, not the I/O thread alone.
- **Shared disk:** the same-host recorder `rec3v_sg` was making its own durable writes, gzip and disk guard on the same disk. These times are under that contention, not a clean figure for this disk.
- 739,510 rows written (raw 179,581, wire 179,581, canonical 94,334, trades 78,664, trace 190,179, derivatives 17,171). That is **396 µs of fsync per row**. For context only, the Mac measured about 5 µs (`../designA_step1`). macOS `fsync` does not flush the drive's cache without `F_FULLFSYNC`, so the two are not the same operation and are not compared as a ratio.
- This settles "fsync on the VM, NOT MEASURED" (RETHINK point 3): it is slow, and with the I/O thread it is off the loop.

### The I/O thread's bounds on the VM: the soft hold FIRED

- Writer lag max **751 ms**, over the 500 ms soft bound. `signals_blocked_by_recorder_lag` **47**: new-quote evaluations held. By design (test e), hedges, unwinds and cancels never pass that gate. In this run, the one maker fill (Bybit BUY 1.0) was hedged in full on Binance (SELL 1.0, filled, same parent): MEASURED. Whether the hold was active at that moment was not recorded.
- The hard bound (64 MB or 30 s) was never reached: max backlog 3.0 MB.
- Most likely cause: the fsync times above (a single 537 ms fsync alone takes the writer past 500 ms). LIKELY, not split out by timers.
- `max_persistence_lag_ns` (loop to hand-over) 458 ms. Under the thread, its meaning has changed (see `../io_thread/RESULTS.md`).
- **Owner question:** durable fsync at the bounded interval makes the writer lag on this disk. Options: fsync less often (e.g. only at part close), keep durable and accept the holds, or a faster disk. Not decided here.

### GC pauses over the 30 minutes (asked by the owner); retention ON

`run/gc_pauses.json`.
- **During the session:** gen-2 7 pauses, at 0, 208, 524, 778, 1121, 1286 and 1646 s: 11.5, 21.3, 33.5, 44.8, 34.4, 38.4 and 40.0 ms. They are **flat**, max 45 ms.
  - gen-1 503, max 5.9 ms; gen-0 5,529, max 6.9 ms.
- **After trading stopped** (end-of-session rebuild and teardown, 1804–1822 s): 13 gen-2 pauses growing from 53 to **834 ms**. Off the trading path, but large (as on the Mac).

### Other observations, NOT ATTRIBUTED

- The paper session resynced Binance 9 times (`market_data_stale`) and Bybit 3 times (one `feed_backlog`, 4 frames discarded). The same-host recorder's cumulative resync counters did not move in the window.
- Max arrival-to-processing: 456 ms (Binance), 412 ms (Bybit).
- The paper process ran at nice 19 (the owner's rule) on a 2-CPU host beside the recorder at nice 0, and the process spent about 16% of the wall clock in fsync (summed over the I/O thread and the close worker). Either may starve the loop. Not split out.

### Trading (EXPLORATORY)

Profile v1_21, 1 SOL, 30 min, live public Binance and Bybit linear books with the queue simulator, profile fees, no funding in the window. 11 signals, 22 orders, 2 fills, 11 closed plans. Net +0.0227 USDT (gross +0.04).

### (b) on the VM

No close-path timers ran on the VM, so (b) itself was NOT measured there. The only measure is `close_total`, an upper bound that includes the wait for the next frame: p50 20 / max 221 ms with the thread, against 426 / 847 ms inline (the control).

### Not done

- A same-session OFF arm: option2's item 4 on Tokyo (v1_20 then v1_21) does that.
- A load where the inline stall is strong on this host.
