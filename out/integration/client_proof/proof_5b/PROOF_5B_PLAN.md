# Proof 5b: forced cases on testnet and demo, three venues (plan and pass rules)

Owner 4 Dec ("yes, go ahead with your recommendations"; "start it here"). Written BEFORE any run; the rules below do not change after a run.

Scope (client proof order, step 5b): one forced case each, on Bybit testnet, Binance futures testnet and OKX demo: place, hedge, cancel, cancel on disconnect, IOC retry, residual unwind, rate limit, kill switch, restart, reconcile against the venue's own position and fills. The three-venue refusal in the testnet factory is already lifted behind `operations.testnet_three_venues` (core 5002516).

Runner: `scripts/testnet_amend_drill.py --steps P5B` (extends the existing drill, no new source file), keys from the environment on the Tokyo VM (`--keys env`), a frozen copy of the committed heads in a new folder, never `~/cmft`. It runs only when Tokyo has no replay or live session running. Profile `perp_perp_maker_taker_v1_20` (CANDIDATE) with the step 12 drill overrides (three venues, `valid_pair`, fixed route per pair).

"Forced" means the drill makes the case happen on our side (a fault injected at the drill's transport, a limit set low, an operator action), never by loading a venue. Every override is recorded in the result row.

## Case matrix

| # | Case | How it is forced | PASS when | Evidence already on file |
|---|---|---|---|---|
| 1 | place | post-only buy 20 ticks below the bid, venue minimum size | venue shows exactly 1 open drill order | step 12 (V3, 4 Dec): all three venues PASS |
| 2 | cancel | `OMS.withdraw_quote` on that order | venue shows 0 open drill orders; plan closed | step 12: all three PASS |
| 3 | kill switch | `OMS.activate_kill_switch` with the quote resting | venue shows 0 open; the next package is refused (no submit); switch reported | T6 (23 Nov) records the breaker on Bybit/Binance; OKX none |
| 4 | rate limit | the venue's order budget at the router set to the submits already made (drill override) | the next package is refused or delayed by the platform's limiter, 0 submits reach the venue | none per venue |
| 5 | cancel on disconnect | arm the venue's cancel-after (Binance countdownCancelAll, OKX cancel-all-after 10 s, Bybit DCP) with a quote resting; stop re-arming | the venue itself cancels the quote within the window + 5 s | none; Bybit DCP needs an institutional account: BLOCKED if the venue refuses |
| 6 | hedge | a real maker fill on another venue, hedged FILL_TRIGGERED on this venue | hedge filled = maker filled, net 0, no live child | step 12: hedge on Binance and OKX PASS; Bybit as hedge venue: none |
| 7 | IOC retry | the first hedge IOC on this venue sent with its price replaced by one outside the venue's price band (drill transport) | the venue rejects it; the reject is classified by the venue code table; a retry (or the unwind path) follows; net 0, no ghost | T8 (23 Nov): Binance PASS; Bybit/OKX none |
| 8 | residual unwind | maker fill on this venue, hedge held (hedge book not refreshed, `max_book_age_ns` 2 s) | the residual is closed on this venue by the unwind/breaker path; net 0 at the end without the drill's cleanup | T6 (23 Nov): Bybit maker; Binance/OKX none |
| 9 | restart | a child process places a quote on this venue and is killed; a fresh process rebuilds from the plan store | new risk held until reconciled; the resting quote adopted with no second order, then withdrawn | T2 (23 Nov): Bybit/Binance PASS; OKX none |
| 10 | reconcile vs venue position and fills | in case 9's reconciliation, with the drill orders of today named in an operator acknowledgement (core a2f8ff4) | gate opens only with venue positions = ledger; no `venue_position_differs`, every unlisted order still holds | T2/T3 on Bybit/Binance; acknowledgement new |

Cases 6, 7 and 8 need a REAL maker fill on a testnet book. No fill within `--fill-wait-s` = NOT RUN (no synthetic fill is ever used). A venue refusal of the feature itself (not of our order) = BLOCKED with the venue's reason.

## End rule
Every venue flat and with 0 open drill orders at the end, checked from the venue; otherwise the remaining cases stop and the drill's flatten runs. Aggregates only: no order ids, no raw responses. Results commit only after the owner's yes.

## Addendum, rerun 1 (owner 4 Dec: "Yes, fix and rerun"), written BEFORE the rerun

Run 1's rules above are unchanged. Run 1 left three cases open; the rerun runs only these (`--p5b-cases`), same profile, overrides and end rule:

| # | Case | Change from run 1 | PASS when |
|---|---|---|---|
| 7 (OKX only) | IOC hedge rejected by the venue | none in the drill; core now has OKX rows `51006` price_band_reject and `51169` reduce_only_reject (observed in run 1) | as in run 1: classified by the code table, no retry (not permitted), unwind, net 0, no ghost |
| 7b (new) | IOC retry itself | the first hedge IOC on the hedge venue is priced 2 ticks on the passive side of the touch (inside the band, not marketable) at the drill transport; the retry is the OMS's own, unmutated | the first hedge ends unfilled and is classified `ioc_unfilled` with a retry permitted; a second hedge child is sent and hedges the maker fill on the same venue; no unwind; net 0 without cleanup; no ghost |
| 8 | residual unwind | the hedge venue's view book is not refreshed from the moment the quote is placed (run 1 refreshed it during the fill wait, so the hedge was never held) | as in run 1, plus the hedge was held (`hedge_book_stale`) |

Case 7 on Bybit and Binance passed in run 1 and is not rerun. Case 5 on Bybit (DCP) is a venue refusal of the feature on this account and is not rerun.
The three-venue drill setup is unchanged otherwise: as in run 1, `oms.close_reservation` is NOT applied (the candidate applies it), so every unwind is reduce-only. This rerun therefore does not show the candidate's unwind rule; that is a separate run if the owner wants it.

## Addendum, rerun 2 (owner 4 Dec: "fix these, except Bybit DCP"), written BEFORE the rerun

Open after rerun 1: case 7 with OKX as the hedge venue on a real order; 7b with Binance as the hedge venue; case 8 with Binance as the maker under the held forcing; the candidate's `close_reservation` rule in the three-venue drill. Bybit DCP (case 5) stays BLOCKED (needs an institutional account).

Drill change (outer, gated before the run): `build_three` applies the candidate's rule the same way the two-venue drill does (`oms.close_reservation` on when the profile has `arb.close_pairs` on and `arb.close_reservation` true; v1_20: on), recorded in each row's `rules`. With it on, an unwind child is reduce-only only on a venue whose ledger position it reduces. Each case row now lists every unwind child's venue and reduce-only flag. `--p5b-pairs` takes any MAKER-HEDGE pair. Profile, overrides and end rule otherwise as in run 1.

Runs, in this order, `--fill-wait-s 600` (rerun 1's 240 s gave no Binance maker fill):
1. BYBIT -> BINANCE, case 7b (`ioc_retry`).
2. BYBIT -> BINANCE, BINANCE -> OKX, OKX -> BYBIT, cases 7 (`hedge_ioc_retry`) and 8 (`residual_unwind`), all with the rule on.
3. Only if case 7 on BINANCE -> OKX is NOT RUN (no Binance maker fill): BYBIT -> OKX, case 7. The hedge venue (OKX) is what case 7 tests; the maker venue only supplies the fill.

| # | Case | PASS when |
|---|---|---|
| 7b | IOC retry, Binance hedge | as in rerun 1: first hedge ends unfilled, `ioc_unfilled`, retry permitted; a second hedge child hedges the fill on Binance; no unwind; net 0 without cleanup; no ghost |
| 7 | IOC hedge rejected, rule on | as in run 1 (venue rejected the first hedge, classified by the code table, no retry when not permitted, net 0 without cleanup, no ghost, within budget), plus, when the table forbids a retry: every unwind child's reduce-only flag follows the rule (maker venue reduce-only, flat hedge venue not) and no venue refuses an unwind as `reduce_only_reject` |
| 8 | residual unwind, hedge held, rule on | hedge held (`hedge_book_stale`), net 0 without cleanup, no ghost, flags follow the rule, no `reduce_only_reject`. The residual may now close on EITHER venue; the row reports which (`closed_on`). |

What the rule does to an unwind, stated before the run: with it on, the first unwind child on the flat hedge venue is an ordinary IOC, not reduce-only. If it fills, the maker fill is in effect hedged late: the pair stays open on both venues with net 0, and the strategy's pair close would close it later (the drill's cleanup closes it here). Whether the candidate SHOULD do that after a non-retryable reject is an owner design question; this run shows what the rule does, it does not decide it.

Timing: none claimed (Tokyo is loaded with six replays).

## Addendum, rerun 3 (case 8 only), written BEFORE the rerun

Rerun 2's case 8 with the Binance and OKX makers did not test anything: the maker filled within 2 s of the quote, the hedge book was still younger than the 2 s limit, and the hedge was sent and filled normally (no residual unwind). Drill change (outer, gated): the drill's hedge book-age limit for case 8 is 1 ms (any real fill now finds the never-refreshed hedge book stale), and a case 8 whose hedge was NOT held is reported NOT RUN, not FAIL. PASS rule unchanged from rerun 2's addendum (rule on). Run: all three pairs, case 8 only, `--fill-wait-s 600`.
