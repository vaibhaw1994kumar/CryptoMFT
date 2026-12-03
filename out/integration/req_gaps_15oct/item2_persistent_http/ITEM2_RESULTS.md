# 15 Oct item 2: persistent connection per venue (built 3 Dec 2026; OFF in every profile)

No keys, no venue call: tested against a local plain-HTTP server.

## What was built (extends existing modules; no new source file)
- `testnet.PersistentHttp`: an `HttpCall` (the same signature as `urllib_http`) that keeps ONE kept-alive connection per (scheme, host, port) instead of a new TLS connection per request. Certificate verification is the same as `urllib_http` (`verified_ssl_context`). Thread-safe (one lock per host). An HTTP error status comes back with its body, as before.
- Failure rule: a request that fails on a REUSED connection before an answer is read is retried once on a fresh connection only when it is a GET (idempotent). A POST is NEVER resent: the venue may have applied it, so `ConnectionError` is raised and the existing query path settles the order. Counters: connections_opened, requests, reused, get_retries, post_not_resent (`stats()`).
- `config.persistent_http_from_profile`: profile key `oms.persistent_http` (bool; absent = false, every profile today). `session_replay.live_paper_setup` carries it; `cli.environment_adapter_factory` hands the venue transports a `PersistentHttp` when it is true. Switch row `oms.persistent_http`. Live sessions only; a replay never reads it.

## Tests and gates
- Tests written first (`tests/test_restart_resilience.py::PersistentHttpTests`, 3): failed before, pass after. They cover: four requests over one connection and an HTTP error returned as a status; a GET on a connection the server dropped retried once; a POST on a dropped connection NOT resent (the server saw no second POST); the profile key off by default and validated.
- Touched test files: **365 passed** (`touched_tests.log`).
- v1_18 3-hour identity and G0: `gates/gates.out`.
- Not run: full G1, G3 (owner rule of 1 Dec); no venue drill (needs a yes): the latency gain on the real venues is not measured.

## Open
- Measure the gain on testnet (send-to-ack with and without), part of the next testnet drill (owner's yes).
- Which profile version turns it on (item 6, v1_19).
