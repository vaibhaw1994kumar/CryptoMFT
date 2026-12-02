# Which reports read the false-zero `clip_binding` counters (owner's 2 Dec instructions, Step 4)

**This is a read-only listing.** Nothing was changed or run.

**The defect.** Three coverage fields are always 0 on maker-taker runs:
- `maker_clipped_by_hedge_depth`, `maker_sized_by_inventory` and `maker_sized_by_clip`;
- they come from `strategy.clip_binding` (`metrics.py:288`, wired at `session_replay.py:548`);
- but only the taker-taker `_evaluate_direction` increments it (`arb_strategy.py:1068`);
- see `PART2_STEP0_BINDING_LIMIT.md`.

## Reports that show or interpret them

| Report | Date | What it says | Effect |
|---|---|---|---|
| `out/integration/v1_9_ems_acceptance_report.html` | 13 Nov | It shows the three fields at 0 in its path-coverage tables (2 runs). It then lists all three under **"Paths with count 0 were not exercised in this run"**. | **Wrong conclusion.** Sizing by hedge depth, inventory or clip may well have bound; the counter cannot tell. The PASS verdicts in that report do not rest on these fields. |
| `out/integration/e2e_rehearsal_2026-10-29.html` | 13 Nov | It shows the three fields at 0 in its coverage table (`maker_placed` 2). | Shown only, not interpreted. |
| `out/integration/e2e_rehearsal_2026-10-29_v2_17nov.html` | 17 Nov | It shows the three fields at 0 in its coverage tables (`maker_placed` 5, 177 and 20). | Shown only, not interpreted. |

No `.md` report and no doc under `docs/` names the fields, apart from this folder's own reports, which describe the defect.

## Run outputs that carry them

- **196 JSON files** under `out/` (frozen `snap*` copies excluded) carry `"maker_clipped_by_hedge_depth": 0`. **None carries a non-zero value.**
- By folder:

| Folder | Files |
|---|---|
| `integration/day1` | 84 |
| `integration/phase3_build` | 18 |
| `integration/single_candidate` | 10 |
| `integration/rehearsal_20261117` | 10 |
| `integration/phase2` (includes the F02 ladder) | 9 |
| `integration/c4_30oct_fullday_funding` | 8 |
| `integration/impact_audit_29nov` | 7 |
| `integration/v118` | 6 |
| `integration/n_order` | 6 |
| 12 other folders | 2 to 4 each |

These are the run records, not reports. Each was read for these fields only if a report quotes it.

## Not checked
- **Reports outside `out/` and `docs/`,** such as chat-only summaries and the VM copies.
- **Whether any report other than the three quotes these JSON fields in its own words,** for example a paraphrase that does not use the field names.
