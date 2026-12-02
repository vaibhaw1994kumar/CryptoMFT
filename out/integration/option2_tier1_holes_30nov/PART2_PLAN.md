# Part 2: Option 2 sizing. Plan for the owner's yes (nothing built)

**Common rules for everything below:**
- Every new behaviour sits behind a switch that is OFF in v1_18, and the v1_18 hash is unchanged.
- No tuning. Every number without data is labelled ASSUMED.
- Gates: G1 against the 93 baseline, G3 14/14, the G0 pins, and switch-off identity on the full 29 Oct day.
- Commit by file after the owner's go. No push. The build session is the only writer.

Step 0 is in `PART2_STEP0_BINDING_LIMIT.md`.

## Prerequisites (from Part 1). Decide these first

| # | Prerequisite | Why Option 2 needs it |
|---|---|---|
| P1 | **B01-1:** compare band bounds on the price grid. | `hedge_cap` sizes on, and C3 checks, a 15 bps bound computed in float. At a bound that lands on the grid, float drops a level the Decimal cap keeps. Example: touch 100.00 gives 99.85000000000001 against 99.85 (`PART1_TIER1_REPORT.md` §1). Without the fix, size and C3 disagree with the OMS cap at those touches. |
| P2 | **OWN: what "net of own unrefilled takes" means on the session path.** On `batch_backtest session` no decision book holds our takes (the view overlay is never filled; Part 1 §4). Only the simulated venue's execution walk does. | The order says "net of own unrefilled takes". Two choices: **(a)** build OWN-1 first, so the decision books see the adapter's withheld takes, following the 30 Nov order's A2 rule for refill; **(b)** build `hedge_cap` with netting = 0 on the session path and say so in every output (`own_unrefilled_netted: false`). **Recommended: (b) first,** because it is one change at a time. A larger size makes our own depletion matter more, so the study's VWAP cost must then be read as the execution walk's, which does net our takes. |
| P3 | **Sizing fields in the signal record** (step 0 §4), and the `clip_binding` fix for maker-taker. | Otherwise step 4 cannot count the binding limit, the very thing it is asked for. Observation only; the output bytes change, no decision does. |

## Item 1: the switch `arb.entry_size_rule: walk_band | hedge_cap`

- **`walk_band`** (default, today's rule, v1_18): `hedge_depth = 0.5 × depth_within(touch ∓ touch·max_walk_bps)` (`arb_strategy.py:781-788`).
- **`hedge_cap`:** `hedge_depth = min(visible_depth, depth_utilisation × (depth_within(B) − own_unrefilled_within(B)))`.
  - **B** is the hedge cap's own bound: touch ∓ `max_slip_bps` (15 bps, ASSUMED). That is the absolute limit that `hedge_cap_size_aware` never passes (`ems/layer.py:132-146`). It is also the value C3 already copies into `entry_hedge_depth_cap_bps` at load (`test_phase3.py::C3EntryHedgeDepth::test_validation_profile_copy_and_off_in_the_candidate`).
  - B is **not** the size-dependent `size_aware` cap (deepest reached level + 5 bps). That depends on the size being chosen, so it cannot be the bound that chooses it.
  - `depth_utilisation` stays 0.5.
  - `own_unrefilled_within(B)` is 0 under P2(b).
  - `visible_depth` is the whole side, as a guard. With a utilisation below 1 it never binds. It is kept because the order asks for it, and it binds if utilisation is ever set above 1.
- **One helper.** `_tradeable_depth` takes the rule, so that `_entry_quote_qty` (the edge's size), the signal's size and C3 all read the same number. This is today's design, where entry and quote validity cannot disagree.
- **Where it touches:**
  - `strategies/arb_strategy.py`: an `ArbConfig` field with validation, plus `_tradeable_depth`.
  - `new_backtest/profiles.py`: the `Switch(...)` entry and the block tuple. Both must be edited; this is the overlap noted in the W6 design.
  - `docs/strategy_contract.md`.
  - Tests.
  - No new profile. The study uses `--set` overrides on v1_18.
- **Labels:** `max_slip_bps` 15 and `depth_utilisation` 0.5 are ASSUMED (no data). The rule is EXPLORATORY.

## Item 2: when the larger size worsens the hedge VWAP, what happens to the quote price and edge

**Today (code, v1_18 `entry_hedge_price: vwap`):**
- The hedge is priced at the VWAP the hedge book gives **for the quote's size** (`_hedge_vwap_view`).
- The quote limit is built from that VWAP, the expected hedge move, the fees, the minimum edge, the buffer, p_fail × loss and funding (`_quote_limit`, `arb_strategy.py:541-563`).
- **So a larger size already moves the quote further away** (a lower bid, a higher ask), by the extra walk in bps. The edge at that price stays at the threshold by construction.
- If the further price no longer rests inside the maker spread (`max_bid <= touch_bid`), the quote is **dropped** (`no_edge`; `tick_rounding_no_improve` after rounding) (`:1135-1155`).
- **Today's answer is therefore "quote further away, else drop". The size is never reduced to save the edge.**

**Two existing details that `hedge_cap` makes larger:**
1. **The edge is priced at the size before participation** (`edge_size_base` = `_entry_quote_qty`, `:1162`), but the participation limit can cut the quoted size afterwards (`:1197-1198`).
   - In the step 0 data, participation cut 71–80% of quotes from 10k up.
   - So the quote is priced for a larger hedge than it can ever fill: conservative, but it worsens the price for no reason.
   - Under `hedge_cap` the gap between the two sizes grows.
2. **A maker quote that fills only partly is still priced at the VWAP of the full size.** This is also conservative.

**Proposed behaviour under `hedge_cap` (the owner chooses):**

| Option | What it does | Recommended |
|---|---|---|
| **2a** | Keep today's rule: further away, else drop. Measure only. | **Yes, for the first study** (one change at a time) |
| 2b | Price the edge at the **final** size, after participation: one walk at the size actually quoted. A second switch, `arb.edge_size: pre_participation \| final`. | Next, after 2a is measured |
| 2c | Size search: when the full size is dropped, try smaller sizes (for example halving, down to the `walk_band` size) and quote the largest that clears. New behaviour; ASSUMED step rule; more walks per decision. | Only if 2a or 2b shows many drops at sizes that would clear when smaller |

Under every option, the hedge cap at dispatch is unchanged (`size_aware`). A larger size reaches the 15 bps absolute limit more often. That is counted already (`hedge_cap_abs_limit_binds`) and is the study's "cap bound hits".

## Item 3: `hedge_cap` requires `arb.entry_hedge_depth_check: refuse_short` (C3)

- **The refusal at load:**
  - in `CrossVenueArbStrategy.__init__`, next to the existing C3 checks (`arb_strategy.py:426-429`): "`entry_size_rule hedge_cap` needs `entry_hedge_depth_check` `refuse_short` or `refuse_short_and_unknown`";
  - and the same check in the profile loader, so `batch_backtest session` refuses before it reads any data. This follows the level-3 refusal pattern (`test_impact_model.py::...::test_the_session_command_refuses_impact_level_3_before_reading_any_data`).
- **What C3 will do on the `hedge_cap` path.** Under `hedge_cap`, the size is at most 0.5 × the depth inside the same bound B that C3 checks. Once P1 is fixed, C3 therefore **never refuses on its own size**. It is an interlock that fires only when:
  - size and C3 read different bounds or books (P1, or a later change);
  - own-take netting differs between them (P2(a) half-built);
  - or the book is short in a way sizing missed.
- **Its "unknown" verdict** (the visible book ends inside B: a best bid/ask-only or captured-depth book) is admitted under `refuse_short` and counted. March 2024 Binance is best bid/ask only, so there `hedge_cap` sizes on the touch alone and every entry is "unknown". The 29 Oct capture has deep Binance depth.
- **Recommended:** accept both `refuse_short` and `refuse_short_and_unknown`. Default to `refuse_short` as ordered.
- **Tests:**
  - load refused without C3;
  - accepted with it;
  - v1_18 unchanged (`entry_size_rule` absent means `walk_band`);
  - on identical books, `hedge_cap` never gets a C3 refusal once P1 is fixed (the interlock property);
  - with P1 unfixed, the 100.00 touch case is refused (it documents the defect).

## Item 4: the study (waits for the owner's yes and the build session)

**A conflict to decide first:**
- The owner's standing rule (passed on by the build session's brief) is: no on-against-off economics runs on the 29 Oct or 8 Nov recordings.
- Item 4 asks for a full 29 Oct day comparing two rules, including the pair result.
- Options:
  - run it labelled **MECHANICS ONLY**, with the pair result reported but not used for any decision (the F02 ladder's precedent: "REJECTED / CRITICAL: mechanics only");
  - or use the 30 Oct VM recording, which no study has read.
- The owner decides.

**Design, as ordered:**
- full 29 Oct day, SOL only, EXPLORATORY;
- clips 1, 25, 100 and 300 SOL (`arb.max_clip_base`, with `max_position_base` raised to match, as F02 did);
- × `walk_band` / `hedge_cap` = 8 runs, serial (RAM).

**Per run:**
- the size each rule allowed (distribution of `depth_cap` and the final `qty`);
- the binding limit (P3 fields: depth, inventory, clip, participation);
- VWAP cost of the hedge (the execution walk, bps against the touch, plus total USDT);
- C3 refusals (`hedge_depth_*_at_cap`);
- cap bound hits (`hedge_cap_abs_limit_binds`) and `hedge_cap_depth_fallback`;
- maker fills, hedge IOC full / partial / zero, unwinds;
- pair result (labelled as above).

**Say in the report:** one day, one symbol, one capture, latency singapore, fees as in the profile, own takes not netted at decision (P2(b)), participation 10% ASSUMED.

**What step 0 predicts:** at 100 and 300 SOL, participation will set most sizes under both rules. Read the binding-limit table first.

## Decisions asked of the owner

1. P2: (a) or (b).
2. Item 2: 2a for the first study. Approve, or choose 2b or 2c.
3. Item 3: allow `refuse_short_and_unknown` as well.
4. Item 4: label as mechanics only on 29 Oct, or move to 30 Oct.
5. Approve P1 and P3 as build steps before `hedge_cap`.

## Owner decisions, 30 Nov

The owner's words: "Approve R1 and R2; run the study as mechanics only".
- **R1 and R2 are approved; R3 is not.** Passed to the build session, which is the core's only writer.
- **The Part 2 step 4 study runs on 29 Oct, labelled MECHANICS ONLY.** The pair result is reported and used for no decision.
- **Still open, needed before the study can run:** the `hedge_cap` build choices: P2 (a)/(b), item 2 (2a/2b/2c), and whether `refuse_short_and_unknown` is allowed.
