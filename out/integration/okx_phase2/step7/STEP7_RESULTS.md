# OKX phase 2, step 7: the book gate with an invalid third venue, and the loss stop with a missing mid (2 Dec; both switches OFF)

**Owner decisions (typed in the build chat, 2 Dec):**
- Loss stop: use the last valid mid for up to 5 s (ASSUMED); then the mid is missing: block new entries; keep the missing-marks kill; never skip silently; switch OFF; test with an invalid third-venue book.
- Book gate: "Hide invalid books (Recommended)": the gate passes while at least two venues have valid books; the strategy sees only the valid books; suspended time counts only below two valid books; hedges, unwinds and cancels are never held.
- "Only venues with a position (Recommended)": a venue with zero position needs no mid; its cash still counts.
- "Withdraw it (Recommended)": a resting maker quote whose plan's hedge venue is hidden is withdrawn and recorded.
- Gates: targeted tests, the v1_18 3-hour identity and G0; G1 and G3 deferred (owner).

**Both switches are absent in every profile, so nothing changes today** (the identity check below). Three-venue sessions are still refused at start (step 0) until step 8.

## Switch 1: `oms.book_gate_rule` (absent / `every_venue` = today; `valid_pair`)
| Piece | Where | What |
|---|---|---|
| Gate threshold | core `book_gate.py` `BookIntegrityGate.min_valid_books` (None = today) | `allow()` still loops over every book: staleness marking and the per-venue control (`apply_feed_control`: the invalid venue goes RISK_REDUCING_ONLY and its own orders are cancelled) are unchanged. Only the final decision changes: with at least two valid books an invalid book is **hidden** (`hidden_venues`), not a suspension. Hidden seconds per UTC day and venue (`hidden_seconds_by_day`), observation only. |
| Session | core `session.py` | `TradingSession(book_gate_rule=...)`, validated; the gate gets `min_valid_books=2` only under `valid_pair`. `_hidden_venues()` = the venues whose book is not valid (always empty when off). After the gate passes, the session hands the strategies the hook. `book_policy_report` adds `book_gate_rule` and `hidden_seconds_by_day` only when on. Two venues with one invalid: still suspended (fewer than two valid), as today. |
| Strategy | core `strategies/arb_strategy.py` `ArbSessionStrategy` | `_visible(floats)`: the float books without the hidden feeds (nothing hidden: the same mapping object); `evaluate` gives no signal with fewer than two visible books; the eligibility check skips the hidden venues; `quote_targets` does not reprice a quote on, or hedged on, a hidden venue; `quotes_to_withdraw` withdraws a resting quote whose plan's hedge venue is hidden (reason `hedge_venue_hidden`), **whether or not `quote_withdraw` is on**. |
| Eligibility | core `alignment.py` `CrossVenueEligibilityPolicy.evaluate(..., exclude=())` | Hidden venues are not required. Empty = today. |
| Profile | core `config.py` `book_gate_rule_from_profile`; outer `session_replay.py` `profile_session_rules` (passed only when the profile sets it); outer `profiles.py` switch row | **Paper refuses `valid_pair`**: the paper session takes its gate from the live feed service, which this build does not change. |

## Switch 2: `oms.session_limits.loss_stop_last_mid_s` (absent = today)
- core `config.py`: the key is validated (> 0) and passed only when set.
- core `session.py` `_loss_equity(now, hold_s)`, used by the daily loss stop only when the key is set (`_equity_at_mids`, the reset baseline and the report, is unchanged):
  - cash of **every** venue plus each held position at its venue's valid mid;
  - a venue **holding a position** with no valid mid: its last valid mid, aged from that book's last receive time (event time), for up to `hold_s` (counted `loss_stop_last_mid_used`);
  - beyond the hold: no evaluation (counted `loss_stop_skipped_evaluations`), and **new entries are blocked**: `LIMIT_STATE loss_stop_mid ACTIVE` with the venues and the alert context, then `CLEARED` when a valid mid is back. The block is `_new_quote_stop` reason `loss_stop_mid_missing`: hedges, unwinds and cancels never ask;
  - a venue with zero position needs no mid.
  - The missing-marks kill (A5) is its own rule, unchanged.

## Tests, written first (12)
- `tests/test_book_gate.py::Phase2Step7ValidPairRule` (2): default, any invalid book suspends; `valid_pair` hides OKX while Bybit and Binance are valid (no suspension, per-venue control fired, hidden time counted), suspends with one valid book, and resumes.
- `tests/test_phase3.py::Phase2Step7HiddenVenues` (4): a quote hedged on hidden OKX is withdrawn with `quote_withdraw` off, a Binance-hedged one is not; nothing hidden or no hook = today; the strategy reads only the visible feeds (the same object when off); eligibility skips a hidden venue; the profile key is validated and absent by default.
- `tests/test_session_breaker.py::Phase2Step7BookGateAndLossStop` (6): the rule reaches the session gate (and two venues with one invalid still suspend); a held venue uses its last mid for 5 s, then new entries stop (the strategy is not asked), not a kill, and resume when the mid is back (ACTIVE then CLEARED); a venue with no position needs no mid; **an invalid third-venue book** (OKX added to a two-venue session after start, test only, since step 0 refuses three venues at start): no block while OKX holds nothing, a block once it holds a short with a stale mid; off by default; the profile key.
- **Before the build:** 10 failed, 2 passed (`tests_before_build.log`). The 2 that passed guard today's behaviour (off by default; a venue with no position never blocks).
- **After the build:** 12/12; the four touched test files 189 passed. **Revert check:** 10 fail again with the old files (`revert_check.log`).

## Built along the way
- A wrapper or session built without `__init__` (some existing tests do this) reads the new attributes with today's default, so those paths are unchanged.
- **Found, not changed:** a misspelt key under `oms` (for example `oms.book_gate_rulez`) is accepted by `apply_profile` without an error. This was there before step 7 (no `oms.*` key is checked against the switch table), so it is listed as a follow-up.

## Not done
- Paper/live: `valid_pair` is refused for paper; the live feed service's gate is unchanged.
- No three-venue replay: Phase 3 (OKX in the replay) and step 8.

## Related tests and gates (frozen copy `treeP2S7`)
- **Related test files** (94: every file naming the session, the book gate, alignment, the arb strategy, paper, the replay, the session limits or profile loading): **2,540 passed**, 3 skipped, 14 xfailed, **0 failed** (`related_tests.log`).
- **v1_18 3-hour identity: 26/26 equal; G0: PASS 31/31** (`gates/`). G1 and G3 deferred (owner).

## Backup
- `crypto_MFT_arb_platform/_backups/okx_p2_step7_20261202_213930/`.
