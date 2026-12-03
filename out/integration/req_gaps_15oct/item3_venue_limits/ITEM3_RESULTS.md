# 15 Oct item 3: venue maximum size and price band on Instrument and in validate_order (built 3 Dec 2026; absent = not checked)

## What was built (extends existing modules; no new source file)
- `models.Instrument`: four optional fields, None by default: `max_quantity` (the limit-order maximum), `max_market_quantity`, `price_band_up_ratio`, `price_band_down_ratio`.
- `config.config_from_raw` reads them from an instrument row (`_venue_limit_fields`; absent = None); the config schema accepts the four keys.
- `instruments.InstrumentMaster.validate_order(order, at_ns, reference_price=None)`: refuses "quantity above the venue maximum", "quantity above the venue market-order maximum" (order_type MARKET), and "limit price outside the venue price band" (above reference x (1 + up) or below reference x (1 - down)). The reference is the caller's, else `band_reference(venue, instrument)`; with no reference the band is NOT EVALUABLE, counted (`band_not_evaluable`), never guessed.
- `session.TradingSession`: sets `band_reference` only when an instrument carries a band: the venue's own mark when one has arrived (`exchange_marks`), else the mid of a VALID book, else None.
- Every config today has none of the four keys: nothing new is checked, outputs byte-identical (gate below).

## Not built (needs the owner)
- Filling the four values from the venue rules. The contract master already reads the maximum quantities (Binance LOT_SIZE / MARKET_LOT_SIZE maxQty, Bybit lotSizeFilter maxOrderQty / maxMktOrderQty, OKX maxLmtSz / maxMktSz; `contract_master.py`), but no band fields, and `config/contract_master/` is untracked on this Mac. The band source is per venue: Binance PERCENT_PRICE multipliers (against the mark, per Binance's filter docs: UNVERIFIED here), Bybit and OKX price limits (OKX has a separate price-limit endpoint: UNVERIFIED). Owner to say where the instrument rows should get them (the profile, a pinned contract file, or a start-up read).

## Tests and gates
- Tests written first (`tests/test_execution_realism.py::VenueMaxSizeAndPriceBand`, 4): failed before, pass after (absent = nothing checked; limit and market maxima; the band with a reference and without one; config rows).
- Touched test files (execution realism, execution, exposure limits, fill-triggered, hedge scenarios, arb session strategy, session breaker, profiles, session replay, restart resilience, S0 session): **558 passed** (`touched_tests.log`).
- v1_18 3-hour identity and G0: `gates/gates.out`.
- Not run: full G1, G3 (owner rule of 1 Dec).
