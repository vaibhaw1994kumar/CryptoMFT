# Hedging the fill of an amended quote: study (13 Dec 2026)

**Two messages asked for this, and they differ.** The side chat (quoting the owner: "yes, ask it to study the amended-quote rule") asked for a study with no code. The parent session then quoted the owner: "go with your recommendation, fix the amended-quote delay", behind a switch that is OFF. The later one was followed: this study is the design, and the switch is built OFF. Nothing is committed, and no profile has it on.

"Amended quote" = a resting order whose price we moved. "Cumulative" = the total filled so far that the exchange reports for an order.

## 1. Why we ask the exchange first today
- We treat a moved quote as two orders, the old one and its replacement. The exchange keeps **one** order, under its first id, and reports one cumulative over both.
- Put straight onto either of our two orders, that cumulative would count the earlier fills twice. So on 23 Nov the rule was: do not apply the message, ask the exchange, and let the already tested query path book it (`PrivateStreamRouter._apply_order`, test `test_an_order_of_an_amend_lineage_is_never_applied_from_the_stream_it_is_queried`).
- The rule was a precaution taken before any testnet evidence. No double hedge was ever seen; it was built in from the start.

**The rule itself has a hole (found 13 Dec, shown by test, today's code).** When a part fill lands at the exchange just before the amend takes effect, the query answers with the fills *since* the amend, and the old order is already closed on our side. The part fill is then never booked and never hedged: 0.004 filled at the stand-in exchange, 0 booked, still 0 after 20 s. Only an account check against the exchange could find it. It needs a part fill inside one amend round trip, so it is rare.

## 2. What each exchange's stream says about a fill

| | Bybit | Binance | OKX |
|---|---|---|---|
| Cumulative filled | yes (`cumExecQty`) | yes (`z`) | yes (`accFillSz`, in contracts) |
| This fill alone | not in the order topic; the execution topic has it, we read only its maker flag | yes (`l`) | yes (`fillSz`) |
| Average price | yes, over the whole order | yes | yes |
| Fee | cumulative over the whole order | per trade, not used | not used, UNVERIFIED |
| Id after an amend | the **first** id: seen on testnet 24 and 25 Nov | UNVERIFIED (never amended with the stream open) | UNVERIFIED |
| Cumulative carries on across an amend after a **part** fill | UNVERIFIED by our own run: both testnet runs amended an unfilled quote | UNVERIFIED | UNVERIFIED |

## 3. What can go wrong if we hedge at once

| Race | Danger | What stops it |
|---|---|---|
| Fill, then amend, then the message | cumulative includes a fill already booked | only the part above what the whole quote has booked is new |
| Fill while the amend is out | the fill is booked on the old order, then the exchange's reply about the new order may or may not include it: a double booking | every REST answer about an amended order is measured against the whole quote, not against one of our two orders |
| Amend refused, or no reply | the new order does not exist | fills go to the last order the exchange confirmed |
| Amend refused **because the quote has just filled** | we used to ask in the same step, in front of the fill message already waiting: the question came first after all (found 13 Dec in the first Tokyo runs) | the question waits 50 ms from the start of that step (ASSUMED), so the message goes first. If the message is lost, the hedge is up to 50 ms later than today |
| A message that shows only what we have booked already | today it makes us ask, and that holds the loop for 15 to 25 ms in front of the next fill message | nothing new, no question |
| Same fill by stream and by REST, either order | counted twice | the same measure: the second sighting adds 0 |
| Messages out of order | a lower cumulative arrives late | at or below what is booked: not applied, the exchange is asked |
| Reconnect | missed messages | unchanged: every live order is queried on reconnect |
| The exchange restarts the cumulative or the average after an amend (the unverified point) | wrong size or price | a lower cumulative is asked, as today; a price that fits none of the quote's own prices is asked, as today |

An over-hedge needs the exchange to report **more** filled than was filled. The size can never pass the quote's own size (checked before booking).

## 4. Options

| Option | Worst case | Saving at the median (PROVISIONAL, Mac stand-in runs) |
|---|---|---|
| A. Keep asking first | unhedged for one to two extra round trips, longer when the connection is busy; and the hole in section 1 | none |
| B. Hedge the stream's own execution quantity, reconcile later | one missed or repeated message = a wrong hedge until reconciled | about 30 ms |
| **C. Hedge at once only when the cumulative fits our own record, ask otherwise, and ask afterwards anyway** | as A when it does not fit; otherwise no extra exposure | about 30 ms |
| D. Amend less (cancel and replace) | no quote in the book for two extra round trips per move; queue place is lost either way on a price change | about 30 ms, paid for in missed fills |

## 5. Where the saving comes from
Stand-in exchange on the Tokyo host (final set, 14 Dec), fill arrival to hedge sent, ms:

| Group | n | p50 | p95 | p99 | max |
|---|---|---|---|---|---|
| Amended quotes, today | 157 | 36.5 | 79.2 | 125.6 | 160.3 |
| Never amended, nothing else out, today | 133 | 9.3 | 30.9 | 72.1 | 102.6 |
| Amended quotes, order gateway on | 155 | 47.5 | 102.2 | 150.5 | 154.6 |
| Never amended, nothing else out, gateway on | 121 | 10.2 | 14.5 | 31.3 | 50.1 |
| **Amended quotes, gateway on and hedge first** | 172 | 11.2 | 34.8 | 67.4 | 92.9 |

About half of the fills in these runs were on amended quotes. The full before and after is in RESULTS.md.

## 6. Recommendation
**Option C, Bybit only, OFF until one testnet check passes.** Binance and OKX stay on "ask first" until their behaviour is seen.

Before it is turned on:
1. One Bybit testnet run: fill part of a quote, amend it, fill more. Check that the first id stays, that the cumulative carries on, and that the average covers both parts. It needs keys and the owner's separate yes. **Proposed, not run.**
2. The owner's yes to put `oms.stream_amended_fills` on a profile.

Until then the hole in section 1 stays open in today's code. The switch closes it.
