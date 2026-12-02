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

## 2. Unwind risk under dust carry (v1_18 has `hedge_faults.dust_carry: next_hedge`): NOT VERIFIED as a defect (code reading; no test run)
- **Oversize? No, by construction.** With dust carry, a plan's residual is its raw residual plus `_dust_plan_adj` (`oms.py` ~1244): the carried dust it took into its hedge (`_hedge_for_maker_fill_dust`) is counted in it.
  - If that hedge fails, the unwind is the plan's own fill PLUS the dust it took in. That is larger than its own maker fill, but it is exactly the net exposure (the adjustments sum to minus the balance, so the dust is counted once).
- **Unbanded? Not on the dust path.** Dust rides the FILL_TRIGGERED hedge chain. On that path the plan's residual clock is not set, so the unwind stays a banded LIMIT IOC (W12 item 3, `tests/test_core_hedge_scenarios.py::W12Item3ChainPathUnwindStaysBanded`). The unbanded MARKET after the 5 s clock is on the plan-level path only (item 3a).
- **Wrong venue? No.** The dust balance is keyed by (hedge venue, instrument) and taken only into a hedge for that venue. The unwind venues are the configured priority: two venues, the plan's own pair; three or more, restricted to the plan's own venues (Phase 2 step 2).
- **Not checked:**
  - a test that fails a hedge carrying included dust and checks the unwind quantity and venue (worth adding);
  - a flatten plan (`inherited_base`) after a breaker trip with dust outstanding: `dust_adj_closed` is subtracted from the net there (`session._breaker_on_trip`), not traced further.
