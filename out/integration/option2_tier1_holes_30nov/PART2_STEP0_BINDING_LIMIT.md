# Part 2 step 0: which limit set each quote's size (read-only)

**Short answer: the runs do not record the binding limit, so step 0 can be answered only in part.**
- **Participation can be identified exactly**, and so can **clip**, apart from ties.
- **Hedge depth and inventory cannot be told apart** from what the runs wrote.
- **The counter that looks like the answer is always 0 on maker-taker runs.** That is a reporting bug, described in section 3.

## 1. The runs read

- **Runs:** the F02 SOL size ladder, series i, from 20 Nov (`out/integration/phase2/f02/ladder/i_01k … i_50k`, written by `phase2/f02/run_ladder.sh`).
- **Setup:** profile v1_17 with pair close on; the full 29 Oct 2026 capture (REJECTED / CRITICAL, so mechanics only); singapore latency; EXPLORATORY.
- **Series ii was dropped by the owner on 20 Nov** (`phase2/f02/run_ladder_rest.sh`: "cut the ladder to series i only"). No `ii_*` output exists.
- **v1_17's effective sizing values,** read through `apply_profile` and the same as v1_18:

  | Setting | Value |
  |---|---|
  | `max_walk_bps` (the "2 bps band") | 2.0 |
  | `depth_utilisation` | 0.5 |
  | `max_clip_notional` | 25,000 USDT |
  | `participation_max` | 0.10 of 60 s |
  | `max_position_base` | the rung's `--size` |

- **Unit counted:** **signals** (`session_signals.jsonl`), one per new quote decision. Three counts differ in `i_10k`: 129 signals, 133 `maker_placed` (coverage table) and 123 `maker_place` observations. **The differences are not explained here** (amends, close quotes and rate-limit skips are candidates; not checked). Repricing keeps the size and is not counted.
- **Method:** `scripts/step0_binding_limit.py`, read-only. Its output is reproduced below.

## 2. What the records allow

The sizing code orders the limits this way (`crypto_stat_arb/strategies/arb_strategy.py`):
- The bid path sizes at `:1187-1198`, the ask path at `:1353-1364`.
- `qty = min(hedge_depth, inventory_room or close_cap, clip)`, where:
  - `hedge_depth` = 0.5 × `depth_within(touch ∓ 2 bps)`;
  - `clip` = min(`max_position_base`, 25,000 / price).
- The participation cut is applied after that.
- Each signal's `estimate.edge_size_base` is `_entry_quote_qty`, which is the same `min(...)` before participation (`:725-731, 1162`).

So for each signal:

| Condition | Binding limit | Certainty |
|---|---|---|
| `qty < edge_size_base` | **participation** | exact: it is the only cut after `_entry_quote_qty` |
| `qty == edge_size_base == clip` | **clip** | a tie with depth or inventory cannot be excluded |
| `qty == edge_size_base < clip` | **hedge depth OR inventory (or close cap)** | the record cannot tell them apart |

Part of the last class can be split, approximately. `maker_observations.jsonl` (`maker_place`) records the hedge venue's **touch size** at placement, about one latency after the decision. Depth in the 2 bps band is at least the touch size. So if `edge_size_base` < 0.5 × touch size, depth was not binding, and the limit was inventory or the close cap.

## 3. Counts (EXPLORATORY, SOL, the 29 Oct capture, mechanics only)

| Rung | Parent SOL | Signals | Participation | Clip (or a tie) | Inventory / close cap (depth excluded, approx.) | Depth or inventory, unresolved | Not matched to a placement |
|---|---|---|---|---|---|---|---|
| i_01k | 10.2 | 72 | 12 | 50 | 8 | 1 | 1 |
| i_05k | 51.0 | 101 | 35 | 34 | 29 | 0 | 3 |
| i_10k | 102.0 | 129 | 91 | 19 | 16 | 1 | 2 |
| i_20k | 204.1 | 129 | 102 | 7 | 17 | 2 | 1 |
| i_30k | 306.1 | 134 | 108 | 6 | 17 | 2 | 1 |
| i_50k | 510.2 | 139 | 111 | 6 | 16 | 5 | 1 |

**What this says:**
- From the 10k rung up, **participation sets the size of 71–80% of quotes**. At 1k, **clip** sets it for 69%.
- **Hedge depth in the 2 bps band is never confirmed as the binding limit.**
  - At most the "unresolved" plus "not matched" quotes could be depth-bound: 2 to 6 per rung, under 5%.
  - The rest of the depth-or-inventory class is shown to be inventory or the close cap.
- One day, one symbol, one capture marked REJECTED for economics. This is mechanics only, not a sizing conclusion.
- **Consequence for Option 2:**
  - On this day a larger hedge-depth allowance would mostly be cut by participation (10%, ASSUMED) before depth mattered.
  - The Part 2 step 4 study has to report participation beside each rule, or the comparison will show little difference for a reason unrelated to depth.

**The counter that looks like the answer is always 0 (a reporting bug).**
- `session_ems_path_coverage.json` has `maker_clipped_by_hedge_depth`, `maker_sized_by_inventory` and `maker_sized_by_clip`. All are **0** on every rung: in i_10k, against 133 makers placed.
- They are filled from `strategy.clip_binding` (`crypto_stat_arb/metrics.py:288`).
- `clip_binding` is incremented **only in the taker-taker path** `_evaluate_direction` (`arb_strategy.py:1067-1068`). Neither maker-taker path increments it.
- So on every maker-taker run these three fields are false zeros, not "never bound". No report should read them as evidence.

## 4. What field is needed

At each maker-taker signal, record in `session_signals.jsonl` (for example under `estimate.sizing`):
- `depth_cap` (0.5 × depth in the band);
- `band_bps`;
- `inv_cap` (or `close_cap`, named as such);
- `clip_cap`;
- `participation_limit` (participation_max × the volume printed at the level), or `null` when the limit is off;
- `binding`: the name of the smallest, with ties listed.

The maker-taker paths should also increment `clip_binding` (with a `participation` key) so that the coverage table is true. That is observation only, behind no switch; the output files change, but no decision does.

Under Option 2, also record `rule` (`walk_band` or `hedge_cap`), `cap_bound_bps`, `own_unrefilled_netted` and `visible_depth`, so that step 4 can count "cap bound hits" from the records.

None of this is built. It belongs to the Part 2 build, after the owner's yes.
