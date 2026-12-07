# Step 13: parents from strategies, the pinned candidate, the burst test, the final report (build instructions of 7 Dec)

Status 7 Dec 2026: 13a built and committed (below); 13b done by the pin session (v1_20 PINNED at ce1f11d9, outer 8f4e728; Step 10 rerun on it, Step 2 queued); 13c QUEUED on Tokyo (`~/cmft_step13c_20261207T184155`, 100 SOL clip, throughput only); 13d written in `STEP13D_FINAL_REPORT.md` with pending rows.

## 13a. Parents from strategies

**Owner decision:** 7 Dec, "yes, parents should come from strategies" (`out/integration/owner_decisions_7dec/DECISIONS.md`, row 6). Then, the same day in this session: "go with your recommendation for any question, without asking me".

Instruction: "CHANGE open_intent / _open_parent to accept it, add a priority order among parents and shared reservations. Needed before a second symbol, not before."

### Reuse note (written before any code)

**EXISTS:**
- `ems/layer.py`:
  - `ExecutionLayer.open_intent` hands a parent to `open_primary_group`, which calls `_open_parent`. `_open_parent` takes one spec and does not care where it came from.
  - Parent holds (`sor.parent.reserve_at_admission`, owner 5 Dec D11) are booked in the ONE reservation book every intent uses (`self.reservations`). `_parent_hold_sync`, `_parent_holds_sync_all` and `leg_venue_rooms` cap each hold at its venue's room. So parents and strategy entries already share reservations, and nothing new is needed for that.
- `ems/intent.py`: `PARENT_FIELDS` already carries `strategy_id` on a parent.
- `session.py`: the session opens one parent from the profile's `sor.parent` block (the desk's), with no `strategy_id`.
- Found by reading `_open_parent`, `open_primary_group`, `_parent_holds_sync_all`, `PARENT_FIELDS` and `config_schema.py` (`sor` block).

**CHANGE:**
- `ems/layer.py`, `_open_parent`:
  - A parent that names a `strategy_id` is a strategy's parent. It is refused (`RiskRefused("STRATEGY_PARENT_OFF")`, counted) unless the layer's `strategy_parents` is on. A desk parent (no `strategy_id`) is unchanged.
  - An optional `priority` (integer, default 0; lower goes first) is taken from the spec. It is not an intent field: it is kept by the layer.
- `ems/layer.py`, `_parent_holds_sync_all`, the priority order among parents:
  - Parents that reduce risk (their purpose) go first, then lower priority, then earlier opening.
  - With two or more holds, every hold is first set to zero and then re-set in that order. Each hold is still capped at its venue room, so an earlier parent takes the room first.
  - With one hold (every run today) the result is the same as before.
- `session.py`: `sor.strategy_parents` (true/false, absent = false) sets the layer's switch. Added to `config_schema.py`, with a schema test.

**NEW:** no new file or class.
- New layer attribute `strategy_parents` (default False) and dict `_parent_priority`.
- Tests in `tests/test_phase3.py`, class `SorPart7Fix`.

**Not built (named open item):** the session runs ONE parent executor (`_sor_*` state, one algo). A strategy can have a parent admitted by the layer, but the session cannot yet work two parents at once. That needs per-parent executor state, and the instruction says it is needed before a second symbol, not before.

### Result (7 Dec 2026)

Built as the note says. Switch `sor.strategy_parents` (absent = false). No profile sets it, so every run is unchanged.

Tests: `tests/test_phase3.py`, class `SorPart7Fix`, five new tests:
- a strategy parent is refused while the switch is off, and a desk parent is unchanged;
- with two holds, the lower priority number takes the venue room first;
- a risk-reducing parent goes before any entry parent, whatever its priority;
- one parent holds exactly as before;
- the key passes the config schema, and a non-bool is refused at start.

Smoke run (Mac, 29 Oct, v1_20): `--set sor.strategy_parents=true` gave rc 0 and RECONCILED; `=1` was refused at start.

Gates (`gates/13a/`):
- tests: 3,086 passed, 1 failed (the recorder rotation timing test, which fails only under the full parallel suite); run alone, `test_live_feed_a9.py` gives 33 passed;
- v1_18 3-hour identity: equal, 26 of 26 files;
- G0: PASS.
- G1 and G3 not run (owner's gate rule of 1 Dec).

Open (named): the session still works ONE parent at a time (one `_sor_*` executor). A strategy parent can be admitted by the layer, but nothing in the session sends a second parent's children yet. That is needed before a second symbol.

## Added in this order

- New files: none.
- New classes: none.
- New functions:
  - `ExecutionLayer._parent_holds_sync_all` was CHANGED, not added: it now orders the holds (risk-reducing first, then priority, then opening time) before syncing them.
- New attributes: `ExecutionLayer.strategy_parents` (the switch, default False) and `ExecutionLayer._parent_priority` (a parent's priority, kept by the layer because `priority` is not an intent field).
- New config key: `sor.strategy_parents` (bool), in `config_schema.py`.
