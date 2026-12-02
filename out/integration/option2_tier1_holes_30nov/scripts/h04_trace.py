"""H04 trace (read-only, in memory): a maker fill whose hedge book is not valid, with (case A) the maker venue's book valid and (case B) BOTH books not valid.
Built on tests/test_core_hedge_scenarios.Scenario (scripted venues, core OMS under FILL_TRIGGERED). v1_18's residual policy values (read from the profile loader 30 Nov):
max_residual_base 0.01 (the scenario instrument's lot is 0.001, so 0.002 here), max_residual_age 5 s, kill_after 30 s, hedge_venue_priority (BINANCE, BYBIT), 3 unwind attempts.
Prints the state at each time. Writes nothing."""
import sys
from decimal import Decimal
from pathlib import Path
T = Path("/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/tests")
sys.path.insert(0, str(T)); sys.path.insert(0, str(T.parent / "src"))
from test_core_hedge_scenarios import Scenario, INSTR, S          # noqa: E402
from crypto_stat_arb.execution import ResidualPolicy, ExecutionEventType   # noqa: E402

def policy():
    return ResidualPolicy(max_residual_base=Decimal("0.002"), max_residual_age_ns=5 * S, kill_after_ns=30 * S, hedge_venue_priority=("BINANCE", "BYBIT"), max_unwind_attempts=3)

def run(both_down, label, recover_at=None):
    sc = Scenario(); sc.build(hedge=[("fill", None)], residual=policy())
    sc.bybit.script = [("fill", None)]
    sc.books[("BINANCE", INSTR)].start_resync("stale")
    if both_down:
        sc.books[("BYBIT", INSTR)].start_resync("stale")
    sc.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
    print(f"== {label}")
    for t in (5.5, 9.0, 10.5, 12.0, 20.0, 34.0, 36.0, 60.0, 120.0):
        if recover_at is not None and t >= recover_at and sc.books[("BYBIT", INSTR)].state.value != "VALID":
            from test_fill_triggered import book_at
            fresh = book_at("BYBIT", "99.0", "101.0", int(t * 1e9) - 1)
            sc.oms._books[("BYBIT", INSTR)] = fresh; sc.books[("BYBIT", INSTR)] = fresh
            sc.oms.on_book_update("BYBIT", INSTR, int(t * 1e9))
        sc.oms.advance_time(int(t * S))
        ev = [e["event_type"] for e in sc.ledger.events]
        c = sc.chain
        print(f"  t={t:6.1f}s chain {c.state.value:13s} hedges {len([o for o in sc.plan.children if o.order_role == 'HEDGE'])} unwinds {len(sc.unwinds())} "
              f"pos bybit {sc.position('BYBIT'):+.3f} binance {sc.position('BINANCE'):+.3f} residual {sc.plan.residual_base} unwind_attempts {sc.plan.unwind_attempts} "
              f"kill {sc.oms.risk.kill_switch} exhausted_alarm {sc.plan.parent_id in sc.oms.unwind_exhausted_alarms} "
              f"held_events {ev.count('HEDGE_DISPATCH_HELD')} skipped {ev.count('UNWIND_VENUE_SKIPPED')} kill_esc {ev.count('RESIDUAL_BREACH_KILL_ESCALATION')}")
    print("  counters:", {k: v for k, v in sc.oms.realism_counters.items() if v and any(s in k for s in ("hedge", "unwind", "residual", "new_risk"))})

run(False, "A: hedge book (BINANCE) not valid, maker book (BYBIT) valid")
run(True, "B: BOTH books not valid for the whole run")
run(True, "C: both not valid, BYBIT valid again at 60 s", recover_at=60.0)
