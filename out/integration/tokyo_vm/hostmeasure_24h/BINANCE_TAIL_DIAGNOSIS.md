# The Binance feed delay tail in the 24 h hostmeasure: diagnosis

Production host: Tokyo VM (owner-named 25 Nov). Mainnet public data, no keys. Capture: 22 Nov 17:15 UTC to 23 Nov 17:15 UTC.
Method: `diag_feed_tail.py` run on the VM over the whole capture, every message, read-only. Output: `diag_feed_tail.json` (aggregates only).

## What it is
- **Late, not silent.** On Binance's book streams (`bbo`, `book_events`), messages kept arriving: no receive gap over 2 s on the local monotonic clock, in 24 h. But inside a few windows each one arrived later than the last, up to **95 s** behind its exchange time, then the lag drained.
- **Nothing was replayed or reordered:** 0 `update_id` repeats, 0 going backwards, 0 exchange times going backwards. It is a **backlog on that connection**, not a reconnect, a stall or a resend.
- **When:**
  - **one episode** of 1,436 s (about 24 minutes), from **23 Nov 13:55:46 UTC**, peak 95 s;
  - then 207 s from 14:30 UTC (peak 13 s);
  - then short ones until 15:00 UTC (peak 3.3 s or less);
  - and 11 small windows in the 03:00 UTC hour.
- **Size:** about **1,843 s (31 minutes) in 24 h** were more than 1 s late. That is 11.2% of `bbo` messages and 7.7% of `book_events` messages, because the bad episode was a busy period.
- **Not the host as a whole:** over the same windows, **Bybit had no delay over 1 s on any stream**, and **Binance trades had no delay over 1 s either**. The lag was confined to Binance's book data.
  - Most likely: the book-depth plus `bbo` connection, the heaviest stream, fell behind during a burst. Either Binance delivered it late, or the reader of that one connection could not keep up.
  - The capture cannot say which. That needs the socket's receive queue, or the capture process's CPU, logged during an episode.
- **`binance:trade` p50 about 133–152 ms: confirmed batching, not network delay.** In one hour of trades the delay is p10 39 ms, then p50, p90 and p99 all 152–153 ms. That hard ceiling is what a stream pushed in batches at fixed intervals looks like: a batch of about 100 ms on top of a base of about 40–50 ms. Binance's futures aggregated-trade stream is documented as pushed every 100 ms. Treat trade receive time as up to about 150 ms late by design.

## Would the gates have handled it?
| Gate | During an episode | Why |
|---|---|---|
| Book-age gate (`max_book_age_ns`, the book's last receive time) | **No** | Messages kept arriving, so the book always looked fresh by receive time |
| Silence rules (`silence_degraded_ms` 500, `silence_unsafe_ms` 5000) | **No** | There was no silence |
| **Feed-health delay rule (v1_18: `delay_degraded_ms` 500, `delay_unsafe_ms` 2000, actions on)** | **Yes** | Measured on the clock-corrected exchange-to-receive delay (the clock was synchronised all 24 h; offset p99 0.013 ms). Over 500 ms is DEGRADED: no new quotes, quotes on the hedge venue withdrawn. Over 2 s is UNSAFE: quotes cancelled and the session paused, until 2 s of recovery. About 31 minutes of no quoting in 24 h. |
| `feed_delayed_ms` 1000 (v1_18) | **Yes** | The blocking FEED_DELAYED flag |

This is read from the profile and the rules, not from a replay of the capture through the session: the capture is ollog's format, not the session recorder's. The live session stamps on arrival (`feed_arrival_stamp` true in v1_18), so the same delay would be seen there.

## Before a latency preset is picked
- The raw p90 (175 ms) and p99 (85 s) of `binance:event` come from these episodes. **They are not network latency.** A preset should be taken from the clean periods; the feed-health rule handles the episodes, by stopping quoting.
- Clean figures (production host, 24 h): Binance REST round trip p50 4.1 ms, p99 12.9 ms. Bybit REST round trip p50 7.7 ms, p99 15.4 ms. Bybit book receive-minus-event p50 8.1 ms, p99 23.5 ms. Binance book p50 7.2 ms.
- A Binance book p99 for the clean periods alone has not been computed yet: the next step if the owner wants a preset.
- The owner picks the preset. Nothing is changed by this note.
