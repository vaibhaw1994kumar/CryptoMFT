"""Part 1 (B01, B02, OWN): the strategy's float view-book walk against the OMS core-book walk / reach, on the SAME levels, in memory.
Imports from crypto_MFT_arb_platform/src; writes no repo file (prints only). SYNTHETIC books (test-style), no profit figure.

Run from crypto_MFT_arb_platform/:  PYTHONPATH=src python3.12 -I ../out/integration/option2_tier1_holes_30nov/scripts/part1_walk_compare.py
(-I drops PYTHONPATH, so the script adds src itself.)
"""
import sys
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace

SRC = Path(__file__).resolve().parents[3].parent / "crypto_MFT_arb_platform" / "src"
sys.path.insert(0, str(SRC))

from crypto_stat_arb.models import Side                                  # noqa: E402
from crypto_stat_arb.simulation.order_book import OrderBook, core_book_from_float, float_mirror   # noqa: E402
from crypto_stat_arb.ems.layer import hedge_cap_on_grid, hedge_cap_size_aware                 # noqa: E402
from crypto_stat_arb.strategies.arb_strategy import ArbConfig, CrossVenueArbStrategy          # noqa: E402

TICK = D("0.01")
NOW = 100.0


def strategy(**kw):
    venues = {"bybit": SimpleNamespace(fees=SimpleNamespace(maker_bps=-0.5, taker_bps=5.5)), "binance": SimpleNamespace(fees=SimpleNamespace(maker_bps=2.0, taker_bps=5.0))}
    cfg = dict(mode="maker_taker", maker_venues=("bybit",), profile="perp_perp_maker_taker_v1", entry_hedge_price="vwap", max_clip_base=1000.0, max_position_base=1000.0,
               depth_utilisation=0.5, max_walk_bps=2.0, safety_buffer_bps=0.5, min_net_edge_bps=1.0, max_touch_age_s=60.0)
    cfg.update(kw)
    return CrossVenueArbStrategy("SOLUSDT", venues, ArbConfig(**cfg))


def both(bids, asks):
    view = float_mirror("binance", "SOLUSDT", bids, asks, NOW)
    core = core_book_from_float("BINANCE", "SOL-USDT-PERP", view, int(NOW * 1e9))
    return view, core


def size_aware_cap(core, side, qty, slack=5.0, max_slip=15.0):
    """The body of OMS._size_aware_cap (oms.py:5034-5042) with vol_k 0: the cap and whether it fell back."""
    touch = core.best_ask if side == Side.BUY else core.best_bid
    deepest, covered, n = core.reach(side, qty)
    fallback = n <= 1 and covered < qty
    if fallback or deepest is None:
        return hedge_cap_on_grid(side.value, touch, slack, TICK), False, covered, n, fallback, deepest
    cap, binds = hedge_cap_size_aware(side.value, touch, deepest, slack, 0.0, max_slip, TICK)
    return cap, binds, covered, n, fallback, deepest


print("== D1 (B01) multi-level buy and sell, same levels: view walk vs core walk / reach")
bids = {100.30: 0.5, 100.29: 2.0, 100.28: 5.0, 100.25: 40.0}
asks = {100.31: 0.7, 100.32: 1.3, 100.34: 6.0, 100.40: 30.0}
view, core = both(bids, asks)
for side_view, side_core, qty in (("ask", Side.BUY, 5.0), ("bid", Side.SELL, 5.0), ("ask", Side.BUY, 2.0), ("bid", Side.SELL, 7.5)):
    w = view.walk(side_view, qty)
    f, v = core.walk(side_core, D(repr(qty)), D("Infinity") if side_core == Side.BUY else D("0"))
    deepest, covered, n = core.reach(side_core, D(repr(qty)))
    print(f"  {side_core.value:4s} {qty:5.1f}: view filled {w.filled_qty} vwap {w.vwap!r} worst {w.worst_price} | core filled {f} vwap {v} reach deepest {deepest} covered {covered}"
          f" | vwap diff {abs(float(v) - w.vwap):.2e}")

print("\n== D2 (B01) C3 / sizing bound in float vs the OMS cap in Decimal at an exact boundary")
# touch 120.00, 15 bps: Decimal 120 x (1 - 0.0015) = 119.82 exactly; float 120 x (1 - 15/1e4) = 119.82000000000001
s = strategy(entry_hedge_depth_check="refuse_short", entry_hedge_depth_cap_bps=15.0)
view, core = both({120.00: 1.0, 119.82: 50.0, 119.50: 100.0}, {120.01: 100.0})
float_bound = 120.00 * (1.0 - 15.0 / 10_000.0)
print(f"  C3 bound (float, arb_strategy.py:797): {float_bound!r}; depth_within(bid, bound) = {view.depth_within('bid', float_bound)}")
print(f"  C3 verdict for 10 SOL: {s._hedge_depth_at_cap(view, 'bid', 10.0)!r}")
cap = hedge_cap_on_grid("sell", D("120.00"), 15.0, TICK)
f, v = core.walk(Side.SELL, D("10"), cap)
print(f"  OMS cap at 15 bps (Decimal, touch_slack): {cap}; a 10 SOL IOC at that cap fills {f} @ {v}")
cap_sa, binds, covered, n, fb, deepest = size_aware_cap(core, Side.SELL, D("10"))
f2, v2 = core.walk(Side.SELL, D("10"), cap_sa)
print(f"  OMS size_aware cap for 10 SOL: deepest {deepest}, cap {cap_sa}, abs-limit binds {binds}; IOC fills {f2} @ {v2}")
print("  -> C3 says 'short' (refuse) while the hedge IOC at the OMS cap fills in full: the float bound excludes the level AT the bound.")

print("\n== D3 (B02) size above visible depth")
view, core = both({100.30: 0.5, 100.29: 2.0}, {100.31: 10.0})
w = view.walk("bid", 5.0)
print(f"  view walk 5 SOL on 2.5 visible: filled {w.filled_qty} exhausted {w.exhausted}; _hedge_vwap_view -> {CrossVenueArbStrategy._hedge_vwap_view(view, 'bid', 5.0)}")
cap_sa, binds, covered, n, fb, deepest = size_aware_cap(core, Side.SELL, D("5"))
print(f"  OMS size_aware, 2 levels: covered {covered} < 5, levels {n}, fallback {fb}, deepest {deepest}, cap {cap_sa}: no insufficient-depth flag (only covered_qty in HEDGE_CAP_SIZE_AWARE)")
view1, core1 = both({100.30: 0.5}, {100.31: 10.0})
cap_1, _, covered1, n1, fb1, _ = size_aware_cap(core1, Side.SELL, D("5"))
print(f"  OMS size_aware, 1 level : covered {covered1}, levels {n1}, fallback {fb1}, cap {cap_1} (touch_slack, counted hedge_cap_depth_fallback)")
print(f"  strategy C3 on the 2-level book (cap 15 bps): {strategy(entry_hedge_depth_check='refuse_short', entry_hedge_depth_cap_bps=15.0)._hedge_depth_at_cap(view, 'bid', 5.0)!r}"
      f"; on the 1-level book: {strategy(entry_hedge_depth_check='refuse_short', entry_hedge_depth_cap_bps=15.0)._hedge_depth_at_cap(view1, 'bid', 5.0)!r}")

print("\n== D4 (OWN) own unrefilled takes: walk subtracts them, depth_within does not (view book with own_overlay, as built by session_replay.py:235)")
ob = OrderBook("binance", "SOLUSDT", own_overlay=True)
ob.apply_snapshot([[100.30, 3.0], [100.29, 3.0], [100.28, 3.0]], [[100.31, 10.0]], NOW)
ob.consume_overlay("bid", 4.0)                                           # our earlier take: 3.0 @ 100.30 + 1.0 @ 100.29
bound = 100.30 - 100.30 * 2.0 / 10_000.0
w = ob.walk("bid", 5.0)
print(f"  overlay {ob.overlay_bid}; depth_within(2 bps) = {ob.depth_within('bid', bound)} (no subtraction); walk 5 SOL: filled {w.filled_qty} vwap {w.vwap:.4f} worst {w.worst_price}")
st = strategy()
print(f"  strategy sizing _tradeable_depth = {st._tradeable_depth(ob, 'bid', ob.best_bid)} (= 0.5 x depth_within, own takes NOT subtracted)")
print(f"  strategy edge  _hedge_vwap_view(5) = {CrossVenueArbStrategy._hedge_vwap_view(ob, 'bid', 5.0).best_bid:.4f} (own takes subtracted)")
core_own = core_book_from_float("BINANCE", "SOL-USDT-PERP", ob, int(NOW * 1e9))
print(f"  OMS reach on a core copy of the same levels: {core_own.reach(Side.SELL, D('5'))} (a core book has no own-take notion)")
