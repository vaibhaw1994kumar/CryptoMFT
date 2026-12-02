# W12 item 3: unwind findings, characterisation tests only (2 Dec). Any change is an OWNER DECISION; none was made.

## 3(a) The unwind after the residual clock: CONFIRMED on the plan-level path, NOT reached on v1_18's arb path
- **Code** (`oms.py`): when the residual is older than `max_residual_age` (5 s in v1_18), urgency becomes AGGRESSIVE and `_unwind_price` returns `(None, MARKET, IOC)`: **an unbanded MARKET order**. v1_18's comments say MARKET_BANDED at `unwind_band_bps`.
- **Plan-level path** (a package whose leg fails, residual on the plan): measured on fakes, `tests/test_residual_exposure.py::W12Item3UnwindFindingsCharacterisation::test_a_...`. Unwinds at 0, 1 and 3 s are LIMIT IOC at the touch minus the band; the unwinds at 6 and 8 s are **MARKET IOC (AGGRESSIVE)**.
- **The FILL_TRIGGERED hedge-chain path** (v1_18's arb): the plan's residual clock (`residual_since_ts_ns`) is **not set**, so the elapsed time reads 0 and the AGGRESSIVE branch is never reached. Every unwind is a banded LIMIT IOC (98.90 on the scenario book), even after the age deadline and three retries. Test: `tests/test_core_hedge_scenarios.py::W12Item3ChainPathUnwindStaysBanded`.
- **CORRECTED 3 Dec: this holds only with dust carry OFF. v1_18 has dust carry ON, and then even the first chain unwind is an unbanded MARKET IOC** (the design session's finding; `W12Item3ChainPathWithDustCarryIsUnbanded`, and `../../w12_findings_3dec/VERIFY_NOTES.md`). The sentence that followed, kept for the record:
- So for v1_18's arb the text (banded) matches what is sent. The unbanded MARKET applies to plan-level residuals: the shared OMS, live too.
- **Open:** a residual clock that is never set on the chain path is itself worth a look (the age rule does not apply there).

## 3(b) An unwind-exhausted plan: CONFIRMED
- **Measured** (`test_b_...`): after three missed unwinds the plan stays **HEDGE_UNWIND** (not closed), residual 0.01, with UNWIND_EXHAUSTED_ALARM.
- It is still counted in `open_plan_position_by_venue` (BINANCE 0.01). The breaker's trip flatten subtracts that ("managed by the plan"), so the breaker leaves it to the plan.
- The plan sends nothing more, and the kill switch at kill_after (30 s) sends nothing either. **400 s later no order has been sent, and the 0.01 stays open.**
- **For the owner:** whether an exhausted plan should drop out of `open_plan_position_by_venue` (so the breaker flattens it), or the kill should flatten it.

## Tests and gates
- 3 tests, all passing today (characterisation; `characterisation_tests.log`). No source change, so the replay is unchanged; the identity and G0 runs of the same commit point are item 1's (`../item1/gates/final`).
- A broad related-test sweep was stopped on purpose (the user asked to speed up): tests only, no code to cover.
