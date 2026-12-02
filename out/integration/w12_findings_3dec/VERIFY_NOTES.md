# Two findings from the design session, verified in the code (3 Dec). No code was changed.

**Source:** the coordinator, on the owner's "Yes, send them to the build session". Report "SOLUSDT Arb Backtester Status", revision 3. The coordinator had not verified either finding.

## 1. Tick grid mismatch: VERIFIED
- **Where the 0.001 comes from:** v1_18 itself. `profiles/perp_perp_maker_taker_v1_18.yaml` line 145 sets `arb.venue_ticks: {bybit: 0.001, binance: 0.001}`, the MARCH-2024 grid (its own comment on line 142 says so). The session command builds the instruments from the dated 2026 tick (`session_replay.DATED_TICKS["2026"]` = 0.01 on both venues), but the strategy rounds its quote with `arb.venue_ticks` (`arb_strategy.py` lines 567, 627, 787).
- **The edge is decided on a price that is never sent:**
  - The strategy rounds onto 0.001 and computes the net edge there.
  - `ArbSessionStrategy.to_opportunity` then snaps the prices onto the instruments' 0.01 grid (`_snap`: a bid is floored, an ask raised; counted in `grid_snaps["price"]`, `arb_strategy.py` ~1981).
  - It carries the strategy's `estimated_net_edge_bps` over unchanged: the edge is not recomputed at the sent price.
  - The sent bid is lower, or the ask higher, than the priced one: the snap makes the quote less aggressive. So the gate's edge and the sent order differ by up to one 0.01 tick (about 1.4 bps at 70 USDT).
- **Counts in the pinned baselines:**
  - v1_18 3-hour window: 1 signal, 0 snaps.
  - v1_9 full day of 29 Oct: **4 of 5 signals snapped**.
  - The design session's 49 of 70 is from another run (not re-counted here).
- **Effect on v1_18 decisions:** a quote passes or fails the edge gate at a price 0-0.009 USDT better than the one sent; the sent order is never more aggressive than priced. Fills and the queue use the sent (snapped) price.
- **Proposed fix (needs the owner's yes; it would change v1_18 if made the default):** a switch, OFF by default, that sets `arb.venue_ticks` from the dated instrument ticks for the run (or recomputes the edge at the snapped price), with a before/after on the 3-hour identity.
  - The 3-hour window has no snapped signal, so it would show nothing. A full day is needed to see the effect.
- **Related:** the adverse (S1) table is fitted in 0.001 ticks (its depth buckets); on a 0.01 grid its depth buckets mean ten times the price distance. A refit on 2026 data (item F's recording input) is the clean answer.

## 2. Unwind risk under dust carry (v1_18 has `hedge_faults.dust_carry: next_hedge`): CORRECTED 3 Dec. The first unwind IS unbanded. My first note here was WRONG.
- **My first note** said "not on the dust path" for the unbanded unwind, from item 3's chain-path test. That test ran with dust carry OFF (the default), not as v1_18 runs.
- **The design session's re-check (3 Dec) is right.** With dust carry on, `_dust_apply` calls `_recompute_plan_economics`, which starts the plan's residual clock (`residual_since_ts_ns`) at the maker fill. A chain that escalates on its own 5 s age then sends EVEN ITS FIRST unwind through the AGGRESSIVE branch: an **unbanded MARKET IOC**.
- **Measured on fakes** (`tests/test_core_hedge_scenarios.py`, same scenario, v1_18's residual values):

  | Dust carry | Unwind intents | Unwind orders |
  |---|---|---|
  | off | 3 x NORMAL LIMIT | LIMIT IOC 98.90 (banded) |
  | **next_hedge (v1_18)** | **3 x AGGRESSIVE MARKET** | **MARKET IOC (unbanded)** |

  Tests: `W12Item3ChainPathUnwindStaysBanded` (relabelled: dust carry off, not v1_18) and `W12Item3ChainPathWithDustCarryIsUnbanded`.
- **Oversize? No, by construction.** The plan's residual includes the dust it took into its hedge (`_dust_plan_adj`), so the unwind is the net exposure, larger than the plan's own fill.
- **Wrong venue? No.** The dust is keyed by hedge venue; the unwind venues are the plan's own (two venues; three or more: Phase 2 step 2).
- **Any change is an OWNER DECISION** (no change made): whether v1_18's unwind should be banded (MARKET_BANDED, as its comments say), and whether the dust bookkeeping should start the residual clock.

## 3. Inert profile keys (the design session's finding 3): VERIFIED; labelled, nothing wired
- **`hedge_arrival_book: truth`:** the session never reads it. The adapter walks the venue-truth book whenever one exists; on a recorded run that means only with `recorded_truth_books` on (W12 item 2a). Otherwise it walks the core book as received. Added to `profiles.SESSION_RUNTIME_IGNORES`.
- **`own_impact: overlay`:** the session READS it (it sets the view books' `own_overlay` flag), but nothing on the session path writes the overlay (`consume_overlay` is the old engine's TakerExecutor only). The session acts on our takes through the adapters' withheld takes. Listed in the new `profiles.SESSION_RUNTIME_NO_EFFECT`. The test checks that the session code never calls `consume_overlay`.
- **The breaker text:** the replay's docstring said the circuit breaker is not wired; it is, on through profile_safety. The docstring is fixed. The MANIFEST's own sentence is written into every run, so it goes on the owner's re-pin list.
- **v1_18's comments on these keys:** pinned, left for the owner.

## Gates (frozen copy `treeW4`, `gates/`)
- Test files touched: test_core_hedge_scenarios (W12Item3, 2 passed) and test_session_replay (W12 inert keys and item 4, 4 passed).
- **v1_18 3-hour identity: 26/26 equal; G0: PASS 31/31.**
