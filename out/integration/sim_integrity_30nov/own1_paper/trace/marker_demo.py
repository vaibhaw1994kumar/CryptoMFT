"""OWN-1 trace, the mechanism on synthetic books (read only): a take recorded on a throwaway truth copy (core_book_from_float: one snapshot, marker (1, 0)) and then queried by withheld()
on a session book with the SAME levels, once with marker (1, 0) and once with (2, 0). usage: python3.12 -I marker_demo.py SRC"""
import sys
sys.path.insert(0, sys.argv[1])
from decimal import Decimal as D
from crypto_stat_arb.execution import DeterministicVenueAdapter
from crypto_stat_arb.models import EventType, Level, MarketEvent, Side, stable_id
from crypto_stat_arb.orderbook import OrderBook as CoreBook
from crypto_stat_arb.simulation.order_book import OrderBook as SimBook, core_book_from_float

def session_book(n_snapshots):
    b = CoreBook("BINANCE", "SOLUSDT")
    for i in range(n_snapshots):
        b.apply(MarketEvent(event_id=stable_id("s", i), event_type=EventType.BOOK_SNAPSHOT, venue="BINANCE", instrument_id="SOLUSDT", exchange_ts_ns=10 + i, receive_ts_ns=10 + i, sequence=1 + i,
                            source_ts_ns=10 + i, sequence_start=1 + i, raw_ref="x", adapter_version="x", bids=(Level(D("99.9"), D("50")),), asks=(Level(D("100.0"), D("50")), Level(D("100.1"), D("50")))))
    return b
sim = SimBook("BINANCE", "SOLUSDT")
sim.apply_snapshot([(99.9, 50.0)], [(100.0, 50.0), (100.1, 50.0)], 0.0)
truth = core_book_from_float("BINANCE", "SOLUSDT", sim, 20)
a = DeterministicVenueAdapter("BINANCE")
filled, vwap, takes = a._walk(truth, Side.BUY, D("30"), D("100.0"))
a._consume(truth, Side.BUY, takes)
print("truth copy marker", (truth.stats.snapshots, truth.stats.resyncs), "takes", takes, "stored marker", a._book_marker)
for n in (1, 2):
    b = session_book(n)
    print(f"session book marker {(b.stats.snapshots, b.stats.resyncs)}: withheld(BUY) = {a.withheld(b, Side.BUY)}")
