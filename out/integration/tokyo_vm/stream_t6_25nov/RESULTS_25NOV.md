# Testnet rerun on the production host (Tokyo VM, owner-named 25 Nov), 24 Nov 18:40 UTC

Code: core 77cb7ee and outer 9ba31cd, synced to `~/cmft2`. The 9 key files matched the Mac byte for byte, and 174 offline tests passed on the VM.
Keys: from the VM's environment file. Testnet only.
Rules: v1_18's, at the venue minimums.
Orders sent: 9 in total (T6 3, STREAM 6).
Aggregates only. TESTNET figures, not mainnet.

| Step | Result |
|---|---|
| T6 (reworded check) | **PASS**. Closed by the **residual clock**, which escalated at fill + 5.0 s against a 5.0 s bound. Path: held on a stale book, escalated, unwound. The first unwind, on Binance, was refused (-2022, reduce-only, see note 2); the second, on Bybit, FILLED. Net 0 with no cleanup. |
| STREAM | **PASS**. Real Bybit maker fill, first seen on the stream. Times: venue fill to stream 6.3 ms; stream to hedge send 4.3 ms; venue fill to hedge send **10.6 ms**. The hedge FILLED on Binance, and its stream report came **18.1 ms after the REST reply**. The pair was hedged: Bybit +0.1, Binance -0.1, closed afterwards by the drill's cleanup (an arb pair stays open until the strategy closes it). |
| Amend | Bybit again kept the root client id. The router did not apply that message and owed a query instead (the doorbell). |
| T5 | Stream cut: DOWN, new risk blocked, reconnect, gap closed. |
| Late closed-plan messages refused by the reducer | **0** this run (2 on 24 Nov). |

Notes:
1. **Not exercised:** the IOC-unfilled retry (the hedge filled at the first attempt) and the venue fee from `cumExecFee`. The drill's report does not record the fee: this one still needs checking on testnet.
2. **The drill runs the reference reduce-only rule**, not v1_18's `close_reservation`: the drill session does not build the strategy layer that sets it. This is the same reason as on 24 Nov.
