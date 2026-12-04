> SUPERSEDED (4 Dec): the owner approved design A instead (`out/integration/designs/RECORDER_PROCESS_SPLIT_DESIGN.md`, outer 8aa87ba, "Approve, my picks").
> Design A keeps every identity (line text, wire_ref, hash chain, raw_ref, rotation) in the trading process and moves only disk and statistics work.
> This document is kept for its measurements: the ID constraint in section 3 and `scripts/split_bench.py`. It also holds the capacity option (R3), in case design A's step 1 shows that serialisation dominates.

# Recorder split: the recorder in its own process (DESIGN, for the owner's approval, 4 Dec 2026)

**Status:** design only. No code has been written. Nothing is built until the owner approves the decisions in section 10.

**Owner, 4 Dec:** "I have given a suggestion to keep this in a separate process" and "Design full recorder split" (`ARCHITECT_QUESTION.md`, questions 1 and 5).

**The thread close worker** (switch `recorder_close_worker`; `STEP2_5_RESULTS.md`, gates PASS) is the interim fix.
- It is still uncommitted and waits for the owner's yes.
- This split would supersede it.
- Nothing here changes v1_19, the frozen profiles or `legacy_v0`. The new switch is OFF by default.

## 1. Why

**Rotation.** A part close blocks the feed and trading loop:
- 0.75 s p50 on Tokyo rec3v (`STEP1_RESULTS.md`, `CAUSE_TEST_RESULTS.md`);
- 190–470 ms on the Mac (`STEP2_5_RESULTS.md`).

The thread worker fixes this on the Mac. But it shares the interpreter lock (GIL) with the loop: the 1 MB regex stall showed how easily a background thread stalls the loop.

**Capacity.** Writing the record takes about 41% of the loop's busy time: JSON encoding, capture, uuid, writes and hashing (profiled, `final/books1000_trades500_part8mb_on_profiled.json`).
- That is why the Mac sustains only about 2,000 events/s per venue with recording.
- Trading shares that loop: v1_11..v1_20 run the recorder inside paper/live (`paper_live.py:210`).

**The contract to keep.** Today a recording failure stops trading, fail-closed (`live_feed.py` `_fail_closed_on_persistence`): every book is invalidated, the gate suspends and cancels quotes, and the session stops.
- "Never a silent gap" is a hard rule.
- The split keeps it unless the owner relaxes it (decision D3).

## 2. What stays on the loop and what moves

| Work, per frame or row | Today | After the split |
|---|---|---|
| Socket read, arrival stamps | loop | loop |
| JSON parse, normalise, validate, book, gate, strategy, OMS | loop | loop (trading needs them now) |
| The IDs the loop hands on (`raw_ref`, hence `event_id`) | loop (recorder) | **loop**: section 3 |
| Wire record and its hash chain (`capture_wire`) | loop | **writer** |
| Raw record (payload hash, record hash, line) | loop | **writer** (only the ID part stays; section 3) |
| Canonical, trades, derivatives, trace, quarantine lines | loop | **writer** |
| File writes, flush, fsync, rotation, line counts, sha256, manifests | loop (or the close thread) | **writer** |
| Feed-health block (percentiles of the latency windows) | loop (or the close thread) | **writer** (section 7) |
| paper_timestamps.jsonl EVENT rows (one per frame) | loop | **writer** (a row type on the same channel) |
| Paper journals: decisions, orders, fills, ledger rows | loop, flushed per record | **loop** (few, trading-critical; unchanged) |
| Structured log, OHLC/LTP, monitoring files | loop | loop (low rate; unchanged) |
| Incident capture | loop | phase 2 (section 8) |

## 3. The decisive constraint: the IDs the loop needs at once (DECISION D1)

**How the IDs are formed today:**
- `raw_ref = uuid5("raw|{session}/part-NNNNNN|{ordinal in the part}|venue|channel|receive_ts|sequence|payload_sha256")`.
- `payload_sha256 = sha256(canonical json.dumps(parsed payload))`.
- Every canonical event's `event_id` is `stable_id(..., raw_ref, ...)`: `adapters.py`, `market_data_output.py`.
- `validate_canonical_event(require_raw_ref=True)`.

So the loop needs `raw_ref` before it can normalise. `raw_ref` depends on the part number and the ordinal within the part. A part closes when the encoded bytes of raw + wire + canonical + trades reach the limit. If the writer encodes the lines, the loop cannot know the part boundary.

**Measured per-frame cost** on real recorded frames, three recordings (Bybit; Binance + Bybit; OKX), best of 3, this Mac. The script is `scripts/split_bench.py` in this folder (run from `Newproject/` with a `wire.jsonl` path).

| Piece | µs per frame |
|---|---|
| `json.loads` (stays in every option) | 2.4–5.0 |
| sha256 of the raw frame bytes | 0.5–0.6 |
| `payload_sha256` (canonical dumps of the payload plus sha256), which feeds `raw_ref` today | 4.0–6.8 |
| uuid5 for `raw_ref` | 2.0 |
| `RawCaptureWriter.append`, all of it (it encodes the payload three times) | 28–43 |
| `capture_wire`, all of it | 14.6–17.1 |

**Options:**

| | ID formula | Part boundaries | Loop keeps | Files vs today |
|---|---|---|---|---|
| **R1** | unchanged | the loop still decides rotation, so it must keep encoding line lengths | most of the write cost (no capacity gain) | identical |
| **R2** | unchanged formula; the loop decides rotation on what it knows cheaply (raw frame bytes × a fitted factor, or frame count, or time) | move a little against today; deterministic | payload hash plus uuid5, about 6.6–8.8 µs per frame | same format; part sizes approximate |
| **R3 (recommended)** | `raw_ref` v2 = `uuid5("raw2\|{session}\|{session-wide frame ordinal}\|venue\|channel\|receive_ts\|frame_sha256")`, with no part and no payload hash; `RAW_SCHEMA_VERSION` bump | the writer rotates on exact bytes, as today | frame sha256 plus uuid5, about 2.5 µs per frame | same format; new recordings carry v2 refs |

**Why R3:**
- It is the cheapest for the loop, and it frees part rotation from the loop entirely.
- Nothing outside the recorder reads `record_hash`, `previous_record_hash` or `payload_sha256` (grep, 4 Dec).
- `verify-raw` checks the stored `payload_sha256` but never recomputes `raw_ref`. The raw record keeps `payload_sha256`, computed in the writer, so verification is unchanged.
- Old recordings are unaffected: replay reads the recorded IDs.

**`wire_ref` follows the same choice.** `wire_ref = sha256("{session}|{part}|{ordinal in the part}|venue|channel|receive_ts|frame_sha256")` also contains the part number. The loop uses it in `_open_frames`, in rejections and in connector-log payloads (for example `FRAME_PARSE_REJECTED`).
- Under R3 the writer owns `wire_ref`, with its formula unchanged: it knows the part.
- The loop refers to a frame by its session-wide frame ordinal. Loop-side logs carry that ordinal, and the writer's trace and quarantine rows carry both.
- No `wire_ref` v2 is needed.

**The cost of R3:**
- New recordings' event IDs are formed differently, so any tool that joins IDs across old and new recordings must not assume one formula.
- Paper and its replay read the same recording, so they agree.

## 4. The hand-off: shared-memory ring plus a notify pipe

**What the loop sends per frame:**
- a fixed binary header: frame ordinal, venue/channel codes, receive_ts_ns, receive_mono_ns, arrival ordinal, connection epoch, reference-data version, disposition code, the loop's `event_id` / `raw_ref`;
- the raw frame bytes as received.

Not pickled dicts: pickling a row would cost about what `json.dumps` costs today.

**Transport:**
- The data goes in a single-producer, single-consumer ring in `multiprocessing.shared_memory`, holding length-prefixed records.
- After each batch (one loop iteration), the loop writes an 8-byte count to a notify pipe.
- The pipe write is a syscall, so it is a memory barrier. This matters: Python has no atomics, and the Mac is ARM, which can reorder stores.
- The writer reads the count, then that many records, and returns its new tail plus progress acks on a second pipe (section 6).
- A plain pipe alone is too small. The Linux default is 64 KB (1 MB with `F_SETPIPE_SZ`), which fills in well under a second at the peak rate, and then the loop blocks: the stall again.

**How the writer gets the rows.** There are two candidates, and P0 measures both before one is chosen.
- **(a) Re-derive.** The writer runs the same adapter functions on the raw payload.
  - It then applies what the loop applies after normalising, all carried in the header:
    - `_stamp_envelope`'s `connection_epoch`, `reference_data_version` and `schema_version` (the instrument revision at receive time);
    - the trade path's `replace(arrival_ordinal=...)`;
    - the book path's arrival ordinal, which goes into the trace row;
    - the REST path's `adapter_version` and `symbol_override`.
  - (List checked on 4 Dec from `_normalize`/`_process_trade_frame` to `record_event`/`record_trade`. Any later field the loop adds must be added to the header too.)
  - It checks the writer's `event_id` against the loop's on every row. This is a **sanity check only**: two rows can share an `event_id` and differ in a later field.
  - **What guarantees equal rows** is the P1 test: full rows compared byte for byte against the loop's own rows, on real recordings.
  - Risk: two normalisers that can drift apart. Benefit: the loop sends no event fields.
- **(b) Send the fields.** The loop sends the event's field tuple with `marshal` (C-fast, no pickle). The writer only encodes. There is one normaliser and no drift, but more bytes and loop time per row.
- Stateful normalisers send their derived row as a compact serialised record instead: the OKX derivative merger, REST reconcile. These are low-volume streams.
- Dispositions the loop decided are carried in the header: rejected stage and error, gap, out-of-order, control.

**Sizing:**
- Planning peak: 10,000 frames/s in all, at about 0.6 KB each (header plus raw; real frames average 0.23–0.53 KB), so about 6 MB/s.
- A **256 MB ring** holds about 40 s at that peak, and about 3 min at the sustained 3,000 rows/s.
- The writer's worst pause is not its intake. Part finishing (sha256, line counts, manifest: 1.2 s on the Mac for a 256 MB part, about 3x on the VM) runs on the writer's own finish thread. The writer's intake never waits for it, and its GIL is not the loop's.
- Memory: Tokyo has 30 GB, so 256 MB is fine. Singapore's size is to be checked before any run there.

**The writer has a ceiling of its own.** One process uses at most one core.
- The movable work is about 41% of the loop's busy time at 3,000 rows/s and 0.79 core: about 108 µs per row.
- With option (a) the writer also re-parses and re-normalises.
- So one writer tops out somewhere around 6,000–8,000 rows/s (ESTIMATE). That is below the 10,000 frames/s planning peak.
- Above its ceiling the ring fills (256 MB in about 40 s), and under D3's fail-closed that becomes **a new way for load to stop trading**.
- So the writer's sustained rate and the ring fill are acceptance numbers in P0 and P3.
- Mitigations, if P0 shows it is needed (not built):
  - one writer per venue;
  - a faster encoder (orjson or msgspec; a dependency, owner's call);
  - removing the raw writer's three encodes of each payload down to one;
  - deriving the canonical, trace and trade files offline from raw (architect question 7).

**How the writer starts:**
- `spawn` (or `forkserver`), never `fork`: the trading process already runs asyncio and thread pools.
- It is started before the feed connects.
- Liveness comes from the pipe: EOF, plus a heartbeat on the ack pipe.

## 5. Where the code lives (needs the owner's yes: a new source file)

**A new module, `src/crypto_stat_arb/recorder_process.py`:**
- the ring;
- the writer's main loop, which reuses `RotatingLiveRecorder` and `RawCaptureWriter` unchanged inside the writer, so lines stay byte-identical for the same inputs;
- a loop-side `RecorderClient` with the recorder's current interface (`capture_wire`, `append_payload`, `record_*`, `frame_accounting`, `close`, `abort`), returning lightweight refs. `LiveOrderBookService` then changes little.

**A switch `recorder_process`** in `LiveFeedSettings` (OFF), plus the profile key `feed.recorder_process` for a later profile. v1_19 is not edited.

**With the switch OFF,** everything is byte-identical to today. The gates check this: v1_18 3h identity and G0.

## 6. What the loop reads back (the ack channel)

| Read today | From | After the split |
|---|---|---|
| `persistence_error`, `PersistenceFailure` | recorder | the writer's error or death; the loop raises at its next hand-off and fails closed |
| `max_persistence_lag_ns` (monitoring: DEGRADED above 5 s) | recorder | real queue lag: the frame's receive time to the writer's persisted ack |
| `last_persisted_receive_ts_ns`, `wire_count` | recorder | from the acks |
| `frame_accounting()` (dispositions, unresolved) | recorder | the loop keeps its own counts; the writer's must match at close (a mismatch is a failure) |
| `parts`, `part_number` (service summary, health) | recorder | from the acks, final at close |
| `session_dir` (paper's output folder) | recorder | unchanged: the loop creates the folder and hands it to the writer |
| `last_record_write_ns` (paper TRADE/EVENT rows) | service | becomes the hand-off time; label the change in the row's schema |

## 7. The health block and the time monitor (DECISION D5)

**Recommended:** the writer computes the health block from the same observations.
- It sees every frame's stamps, and its re-derived events carry the exchange times.
- Fed in the same order, its latency windows equal the loop's, so the percentiles come out identical.
- The loop then sends no 5 MB window copy and does no sort.
- **To check before building:** which time-monitor values the loop's own decisions read, for example feed delayed. Those stay on the loop. Only the percentile summary moves.

**Alternative:** a streaming quantile sketch (architect question 3). Its values differ from today's, so it needs a label.

## 8. Other writers in the trading process

- **Paper journals** (decisions, orders, fills, ledger): stay on the loop, flushed per record. They are few, and losing one is a trading problem, not a recording one.
- **Paper EVENT rows** (one per frame): move to the writer as a row type.
- **Incident capture.** Its `_mark` copies books (loop state) and reads the open part files' sizes and tails.
  - Phase 2: the book copies stay on the loop, and the file cut moves to the writer through a "cut window" request on the channel.
  - Until then, incident capture is refused with `recorder_process` ON (a startup check), so it never reads half-written files silently.
- **Structured log, OHLC/LTP, monitoring:** unchanged.

## 9. Failure policy (DECISION D3)

| Event | Option A: fail closed (recommended) | Option B: block the loop | Option C: drop and mark a gap |
|---|---|---|---|
| Writer process dies, or the pipe breaks | `_fail_closed_on_persistence`, as a disk error today | n/a | not allowed: a silent gap |
| Writer hangs (no ack for N s) | DEGRADED at 5 s of queue lag (monitoring's existing limit); fail closed at 10 s or more | n/a | n/a |
| Ring full | fail closed. With 256 MB this needs about 40 s of writer outage at the peak, so it is a real failure | the loop waits: the stall returns, but nothing is lost | the gap is recorded in the next manifest; trading continues |
| Disk error in the writer | writer reports, loop fails closed (as today) | n/a | n/a |
| Loop crashes | the writer drains the ring, seals the part and marks the session unsealed-by-loop; less is lost than today (A9's flush window) | | |
| Host crash | ring plus page cache lost; about today's bound | | |

## 10. Owner decisions

- **D1, IDs:** R3 (`raw_ref` v2, recommended), R2 (same formula, approximate parts) or R1 (no capacity gain)?
- **D2, new module:** `recorder_process.py`, yes or no?
- **D3, failure policy:** fail closed (recommended), block, or drop and mark?
- **D4, scope of phase 1:** the market-data record plus paper EVENT rows (recommended), with incident capture in phase 2?
- **D5, health stats:** computed in the writer from the same observations (identical values, recommended), or a streaming sketch?
- **D6, the thread close worker:** commit it now as the interim fix (gated, uncommitted), or wait for the split?
- **D7, row source:** re-derive in the writer (a) or send marshal fields (b)? P0's numbers decide; the owner confirms.

## 11. Build plan (each step gated: targeted tests, v1_18 3h identity, G0)

**P0, prototype the hand-off and measure its loop cost.**
- A ring plus notify pipe; the loop pushes the frames of `split_bench`.
- Go/no-go: at most 5 µs per frame on the loop, including the batch notify, for header plus raw.
- Also measure (b)'s marshal cost per row, and the writer's sustained rows/s under (a) and under (b). P0 chooses between them.
- If it is slower, the capacity gain shrinks and the design comes back to the owner.

**P1, the writer process behind the switch, no failure policy yet.**
- **The P1 baseline.** Files from the writer equal the in-process recorder's for the same frame sequence and the same ID scheme.
  - Under R3 the in-process recorder needs an R3 path first, behind the same switch. Today's recorder writes v1 refs, so it can't be the baseline as it is.
  - The test mirrors `test_the_same_files_and_manifests_as_the_inline_close` and the rotated golden.
- With option (a), the writer's rows are compared field for field with the loop's, on real recordings.

**P2, acks and failure handling.**
- Acks, monitoring lag and the failure policy.
- Fault tests: kill the writer, a full ring, a disk error, a loop crash.

**P3, measure.**
- `stress_feed.py` matrix and profile, OFF against ON.
- Acceptance: the loop's busy share falls by most of the 41%.
- Capacity: expected about 2,000 → 2,800–3,200 events/s per venue on the Mac. This is an ESTIMATE, NOT PROVEN, and depends on P0.
  - The 41% includes work that stays on the loop: the paper journal and ledger rows inside the JSON-encode share, part of `_apply_and_record` (book work), and the uuid5 that `raw_ref` still needs. The real gain is somewhat smaller.
  - The writer's own ceiling (section 4) caps the recording rate whatever the loop gains.
- The VM run needs the owner's yes.

**P4, incident capture through the writer.**

**Step 4** (restart the recorder with the switch, labels) still needs disk and the owner's yes.
