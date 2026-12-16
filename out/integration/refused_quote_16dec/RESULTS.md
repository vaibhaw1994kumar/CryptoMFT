# One refused opening quote stops a session (16 December 2026)

Order: the owner, 16 December: "Yes, build it next". The fault is described in `../c5_14dec/RESULTS.md`, "One refused quote stops a session". Built with the switch OFF in every profile.

**Since the evening of 16 December it is ON in v1_20**, the owner's exception to the pin: "Yes, turn it on". See "Turned on in v1_20" below. It stays off in every other profile.

## Reuse note (written before the code)

**EXISTS** (searched `_close_without_exposure`, `pending_and_live_makers`, `OrderState.CREATED`, `OrderState.REJECTED`, `order_may_be_live`, `ORDER_NOT_SENT_REJECTED`, `orders_without_intent`, `rebuild_from_plans` in `src/crypto_stat_arb` and `src/new_backtest`)
- `oms.OMS._close_without_exposure`: closes a plan refused before anything was sent. Since 17 November it gives the orders of a market-making plan a final state; an arbitrage plan's orders keep the state "created".
- `strategies/arb_strategy.py`, `pending_and_live_makers`: counts every "created" order as a live quote.
- `oms.order_may_be_live`: already says that a "created" order of a closed plan is not live. Other readers use it (graceful stop, parent expiry, margin room); the strategy's count does not.
- `oms.OMS.__init__`: a restart loads every plan of the journal, the closed ones too. So the fault comes back after a restart.

**CHANGE**
- `_close_without_exposure`: with the switch on, the rule of 17 November also holds for arbitrage plans.
- `OMS.__init__`: with the switch on, the same rule is applied once to closed plans loaded from the journal that were never dispatched. They may have been written by the old code.
- `ledger.rebuild_from_plans`, `ems/layer.orders_without_intent`, `tca.py`: a never-sent order must not be read as sent, or as refused by a venue, because its state is now "rejected".
- `execution.ResidualPolicy`, `config.py`, `config_schema.py`, `new_backtest/profiles.py`: the switch `oms.unsent_orders_final`, default false.

**NEW** (no new file, no new class)
- `OMS._end_unsent`: the loop that is inside `_close_without_exposure` today, moved out so that the restart uses the same lines.
- `ChildOrder.never_sent`: one property that names such an order for the three readers above. Its refusal reason starts with "not sent: ".

**Not chosen:** making the strategy's count use `order_may_be_live`. It is the smaller change, but the order asked for the final state, and the next reader of these orders would fall into the same hole.

Changed after this note was written: a fourth reader needed the property, `monitoring.py`. Its report turns CRITICAL at the first order a venue refuses, and our own refusal would have raised that alarm.

## Where the fault was: the callers of `_close_without_exposure`

There are ten places that refuse a plan this way, and one more for a closing quote with nothing to close. All of them are before the step "dispatched", so in none of them anything was sent.

| refusal | stopped the quoting after an opening quote |
|---|---|
| restart reconciliation not finished | yes |
| residual held too long | yes |
| a hedge whose outcome is unknown | yes |
| unwind attempts used up | yes |
| lot residual alarm | yes |
| venue not fit, or books not in line | yes |
| pre-trade check | yes |
| the layer's risk check, before the reserve | yes |
| the package risk check | yes |
| the layer's risk check, after the reserve | yes |
| closing quote with nothing to close | no, see below |

So the fault was the same in every one of them for an opening quote: one hold, however short, ended the session's quoting. The leftover order also took up room in the strategy's pending size.

A refused **closing** quote never counted as an opening quote. Its size was taken off what may still be closed, but only when `arb.close_reservation` is off. v1_20 has it on, so nothing changed there.

## What the switch does

- When an arbitrage plan is refused before dispatch, its orders end "rejected" with the reason "not sent: ...". The strategy stops counting them.
- After a restart the same is done for closed plans read from the journal, also when the old code wrote them.
- **An order that was sent, may have been sent, or has an unknown outcome is never touched.** The plan's whole saved history must show a refusal before dispatch. A lost answer leaves the order in the state "created" although it may be at the venue, so the order's own state is not enough. My first version only looked for the mark "dispatched". A flatten plan sends without that mark, so I turned the rule round before any commit: only a plan that never left the steps before dispatch is touched.

## Proof: 22 minutes of v1_20, one opening quote refused on purpose

Recording of 8 November, same settings as on 14 December. EXPLORATORY, mechanics only: no profit or loss is read.

| run | switch | packages asked for | last one, seconds after the first |
|---|---|---|---|
| no refusal | off | 475 | 1,307.3 |
| no refusal | on | 475 | 1,307.3 |
| one opening quote refused at 5.2 s | off | **8** | **48.1** |
| one opening quote refused at 5.2 s | on | **476** | **1,307.3** |
| the same, with `oms.fill_one_save` on too | on | 476 | 1,307.3 |
| one closing quote refused at 28.2 s | off | 479 | 1,307.3 |
| one closing quote refused at 28.2 s | on | 479 | 1,307.3 |

With the switch on, the run with a refusal makes the same 826 fills as the run without one. A replay keeps no plan store, so the row with `oms.fill_one_save` shows only that the two switches do not disturb each other there; their work together on the store is in the restart tests.

**No refusal, off against on:** all 826 fills, 430 decisions and 3,625 safety events are the same. One order differs: the run itself had one refused quote, with the size 0.0, and it now ends "rejected" instead of "created". (It did not stop the run with the switch off, so it was not counted as an opening quote.) Because of its extra row in the ledger the running numbers of later rows differ. Nothing else does.

## Tests (in `tests/test_restart_resilience.py`, class `RefusedOpeningQuote16Dec`)

- All ten refusals: with the switch off the next quote is blocked (the fault), with it on the next one goes out. A test counts the callers, so a new one cannot be added without a test.
- Five refusals in a row, a refused closing quote (both kinds), and the limit of one live opening quote for real quotes.
- A sent order, a lost answer and a venue's refusal are not touched. Seven saved histories after a restart: only the two that show a refusal before dispatch are.
- Restart: written with the switch off or on, read with it off or on, each with `oms.fill_one_save` off and on. A stop at every save of a refusal.
- The reports take such an order neither for a sent one nor for a venue's refusal. A real refusal by the venue still raises the alarm.
- `tests/test_core_hedge_scenarios.py`: on in v1_20 only (off in every profile until the owner's yes), read from the profile, known to the settings check.
- The tests fail when the fix is taken out (22), when the property is (20), and when the history check is (5). With my first version of that check, which only looked for "dispatched", 1 fails: the flatten plan.

## Gates

On a frozen copy of the final code:

- v1_18, 3 hours: 26 of 26 files identical.
- G0: PASS (32 pass, 0 fail).
- 32 targeted test files: all pass. The SDK page test ran in the working tree (19 of 19), because the copy leaves out the `runs/` folders that page lists.
- 22 test files with the switch forced on: the only failures are tests that expect the old state "created", or the switch to be off. That is what the switch changes.
- The class above also passes with the running totals and the pair positions checked against the full count.

Checked after the commit:

- **Market-making quotes, switch off.** They now go through the moved loop too. Their plans are refused only inside `execute`, before dispatch, so the new history check changes nothing for them. In the test files that build such plans, the refused ones end exactly as the old loop ended them (4 refusals, one order each).
- **Together with `oms.session_limits.cancel_sweep_live_only`.** With either setting of it, a refused order gets no cancel request and keeps its refusal reason.

The gates and the ten 22-minute replays (3 to 6 minutes each, two at a time) ran on the Mac, because Tokyo was busy with the one-save timing runs, which need an idle host.

Not run: the full test suite, G1, G3, any testnet or paper session.

## Turned on in v1_20 (16 December, the owner: "Yes, turn it on")

An approved exception to the pin. One line in the profile, `oms.unsent_orders_final: true`, and a dated header line. Pin `5545f5b0` -> `ea702255`. No change to the core. v1_21, v1_22 and every other profile are unchanged.

**Measured with the profile itself**, not with an override of the switch, on the same 22 minutes. EXPLORATORY, mechanics only: no profit or loss is read.

| run | v1_20 | packages asked for | last one, seconds after the first |
|---|---|---|---|
| no refusal | old | 475 | 1,307.3 |
| no refusal | new | 475 | 1,307.3 |
| one opening quote refused at 5.2 s | old | **8** | **48.1** |
| one opening quote refused at 5.2 s | new | **476** | **1,307.3** |
| v1_20's own trading settings, no refusal | old | 4 | 270.7 |
| v1_20's own trading settings, no refusal | new | 4 | 270.7 |

The first four rows use the lowered edge and size limits of the runs above, because v1_20's own settings trade only four times in this window. The last two rows use v1_20 with nothing changed.

- **No refusal:** the same fills, decisions and safety events, old against new. The one zero-size quote the run refused by itself ends "rejected" instead of "created", as above.
- **v1_20's own settings:** every result file is the same. Only the two files that describe the run differ: folder names, code and settings hashes, run time.
- **New profile against the earlier run with the override:** every result file is the same.
- **Restart with a refused plan in the journal:** covered by the switch's own tests, not by a run with the whole v1_20 profile.

Gates: 39 targeted test files pass, 0 fail. The v1_18 3-hour identity was not repeated: the core is the one that gave 26 of 26 (`bffb8b4`), and v1_18 is not touched. `compare_baselines.py hashes-selftest` passes 15 of 15. G0 compares with the last commit, so it was run again after the commit and before the push: PASS (32 pass, 0 fail). Not run: the full test suite, G1, G3, any paper or testnet session.

## Proposal (not built)

The replay and the speed harness report nothing when a session stops quoting early: the 14 December run with 8 packages ended as a normal run. A check at the end could fail a run whose last quote is much older than the end of the data while the strategy still had signals it refused for "one live quote already". It needs a rule for "much older", which is the owner's to choose.

## Added in this order

- New files: none. New classes: none (one test class, `RefusedOpeningQuote16Dec`).
- New function `OMS._end_unsent`: the rule of 17 November, taken out of `_close_without_exposure` so that the restart uses the same lines.
- New property `ChildOrder.never_sent`: lets four readers tell our own refusal from a venue's.
- New constants `models.NOT_SENT` (how the reason starts) and `oms._BEFORE_DISPATCH` (the steps a never-sent plan passes through).
- New switch `oms.unsent_orders_final`, default off; on in v1_20 only.
- Turning it on in v1_20 added no file, class or function.
