"""QueueAwareVenueAdapter (Phase D, step D3): the simulated venue for the arb maker leg, behind ``VenueExecutionAdapter``.

A resting post-only order is placed in ``MakerExecutor`` (queue v2) and fills only where the executor says so. The executor requires a real print for every fill
(``fill_evidence`` in a trade-confirm mode); the adapter refuses an executor without that rule, so a depth change can move the queue but never fills an order
(CLAUDE.md: a fill needs a real trade). Entry points:

  handle(request, book)   post-only GTC limit -> executor.place; cancel and replace of its own orders; everything else (IOC, FOK, market: taker fills) goes to
                          ``DeterministicVenueAdapter``, the class this one extends and keeps for taker fills only (F9: its resting fills come from a book cross, not a print)
  on_trade(trade)         the print: queue drain and fills (the hook the router calls beside ``on_book_update``, D2)
  on_book_update(book)    queue movement from the levels our orders rest on (``on_delta``) and the opposite-cross rule; fills only through the executor's evidence rules

The float/Decimal conversion lives here and nowhere else: the executor works in float seconds and float prices, the core in Decimal and nanoseconds.
Known difference from the backtester's own loop, recorded for the D5 parity manifest: a core book update does not say whether it was a snapshot or a delta, so the snapshot-shrink
signal (``on_snapshot``) is not fed; queue movement comes from the level diff.
"""
from __future__ import annotations

import dataclasses

import hashlib
import random
from collections import deque
from decimal import Decimal

from ..execution import (
    CanonicalOrderRequest, DeterministicVenueAdapter, ExecutionCallback, ExecutionEventType, OrderAction, OrderType, TimeInForce,
)
from ..models import EventType, Level, stable_id
from ..models import MarketEvent, Side as CoreSide
from ..models import TradeEvent
from ..orderbook import OrderBook as CoreBook
from .fill_engine import Fill, MakerExecutor
from .hedge_faults import DisconnectGen, HedgeFaultConfig, Outage
from .models import Side as SimSide
from .order_book import OrderBook as SimBook, core_book_from_float, float_mirror
from .postonly import would_cross
from .venue_state import VenueState

# fill_evidence modes in which every fill that rests on a depth change needs a confirming print (see MakerConfig.fill_evidence).
EVIDENCE_REQUIRED_MODES = ("trade_confirm", "trade_confirm+fractional", "confirm_delta_snapshot", "confirm_delta")
_NS = 1_000_000_000          # an int: ns / _NS is the correctly rounded float seconds (dividing by 1e9 loses about 100 ns at today's epoch)
_EPS = 1e-12


def trade_is_rpi(trade, any_case: bool = False) -> bool:
    """True when a canonical trade print is flagged as a Retail Price Improvement print: `native["rpi"]` (True, or the text "true" / "1" of a CSV column). A print with no flag is not RPI, so every existing feed is unaffected."""
    if "RPI" in (getattr(trade, "quality_flags", None) or ()):
        return True                                      # item 4 (owner 20 Nov), upstreamed from the MM session (5201b34): a print whose quality flags carry "RPI" (the MM spot feed's marking) is RPI too
    native = getattr(trade, "native", None) or {}
    flag = native.get("rpi", False)
    if any_case and "rpi" not in native:
        flag = native.get("RPI", False)                  # W12 item 7 (switch rpi_flag_any_case, OFF): the recorder writes Bybit's "RPI" in upper case
    return flag is True or str(flag).strip().lower() in ("true", "1")


class QueueAwareVenueAdapter(DeterministicVenueAdapter):
    def __init__(
        self, venue: str, executor: MakerExecutor, *, tick_size: float, maker_fee_bps: float, pair: str = "",
        state: VenueState | None = None, truth=None, feed_venue: str = "", view_book=None, driver_fed: bool = False,
        fault_config: HedgeFaultConfig | None = None,
    ) -> None:
        if executor.config.fill_evidence not in EVIDENCE_REQUIRED_MODES:
            raise ValueError(
                f"QueueAwareVenueAdapter needs MakerConfig.fill_evidence in {EVIDENCE_REQUIRED_MODES}, got {executor.config.fill_evidence!r}: "
                "a fill needs a real trade, so a depth change must never fill an order on its own"
            )
        super().__init__(venue, consume_liquidity=True)
        self.impact = None            # step C level 3 (owner 14 Nov): an ImpactOverlay, set by the replay driver when impact.level is 3; None = every taker walk is exactly as before
        self.raw_books: dict | None = None   # A5 (owner 1 Dec, impact.one_market_state): the session's core books carry the Level 3 shift; the fill walk reads these raw copies (keyed (venue, instrument)), so A1's raw-frame takes hold. None = the book given is raw
        self.own_ledger = None        # step 2 (owner 15 Nov, own_impact "refill"): a simulation.impact.OwnTakeLedger, set by the replay driver; None = every taker walk is exactly as before. With it the walk reads a COPY of the book with our recent
        #                               takes removed (refilling as 1 - exp(-t / tau)) and the real core book is never touched, so two orders in a row cannot take the same liquidity
        self.observer = None          # E0 step (g): an optional observation sink (place / fill / hedge_arrival); it only RECORDS, nothing here reads it back
        self.executor = executor
        self.tick_size = float(tick_size)
        self.lot_size: float | None = None          # the venue's quantity step (owner 2 Dec, audit row 8): with it the refill walk floors each level's size left to the lot; None = today (no floor)
        self.maker_fee_bps = float(maker_fee_bps)
        self.pair = pair
        # A replay driver that owns the float view books (`view_book()` returns this venue's persistent view) and feeds the executor itself, exactly as the backtester's event loop does (`feed_*`): the
        # router's per-event hooks below then do nothing, so the executor sees every snapshot, delta, print and cross check once.
        self.view_book = view_book
        self.driver_fed = driver_fed
        self.truth = truth                                             # timing.TruthBooks (the shared rule) or None: taker arrivals execute against the venue-truth book, PostOnly is judged on it when complete
        self.feed_venue = feed_venue or venue.lower()
        self._owns_state = state is None
        self.state = state or VenueState(venue)
        self._maker_id: dict[str, int] = {}                            # core order id -> executor order id
        self._order: dict[int, CanonicalOrderRequest] = {}             # executor order id -> the request that placed it
        self._cum: dict[str, tuple[float, float]] = {}                 # core order id -> (filled quantity, notional)
        self._cum_exact: dict[str, Decimal] = {}                       # user 7 Dec (maker.fill_lot_floor only): core order id -> filled quantity as an exact sum of the whole-lot fills
        self._seen_size: dict[tuple[str, float], float] = {}           # (side, price) -> displayed size at the last book update we looked at
        self._arrival_ns: int | None = None                            # set by handle_at for the one request being handled
        self.fills_by_source: dict[str, int] = {}                      # cause of each fill the executor produced (trade, delta, ...): evidence for the parity manifest
        # Fault injection (opt-in; None = no faults, same behaviour as before)
        self._fault_config = fault_config
        self.hedge_faults_injected: dict[str, int] = {}                # reason -> count, evidence for tests and reports
        # The ghost hedge (owner 11 Nov): a hedge sent into a gateway outage with outage_policy "ghost" is held (no report, nothing the strategy can see) and EXECUTED at the reconnect time, against the book
        # as it is then. (release ts ns, ordinal, request, book the router passed): the book is the live object, so it is the book at the first event at or after the reconnect.
        # outage_on_fill_s (the fault presets' conditional outage): the hedge venue's gateway goes down for that long from the first hedge order of every plan, one window per plan. The driver sets
        # `outage_on_fill_here` on the hedge venue's adapter only (the maker venue is not simulated: see the replay's check). "gateway" kind only: the feed is not darkened here.
        self.outage_on_fill_here = False
        # A MAKER venue's gateway outage (owner 12 Nov, case 2l; the replay sets it on a maker-venue adapter that a static outage names): order entry and the private stream are down, the public feed is not.
        # A submit, cancel or amend that arrives inside the window is lost (no report of any kind: policy "blackhole" only); a resting order stays live at the venue and can fill, and the report of such a
        # fill is delivered when the gateway is back (`report_blackout_end_ns`); the fill happens, and is stamped, at the venue's time, and is booked when the report arrives.
        self.maker_outage_here = False
        # A thinned hedge book (owner 12 Nov, case 2c): attempt i of each hedge plan (the i-th IOC sent for one parent order) executes against a venue-truth book that shows only `levels` of the levels its limit could
        # take, with at most `quantity` at each (levels beyond its limit stay as they are); attempts beyond the list see the book as it is. (0, 0) leaves nothing to take: the IOC ends unfilled. The OMS decided the price and size from ITS view (the full book), so the walk fills part or none.
        # No depth is invented: the thinned book only ever shows LESS than the real one. levels = -1 (owner 13 Nov): only the TOUCH is capped at `quantity`, every deeper level stays as captured, so a hedge larger than
        # the touch takes the rest from the real deeper levels, inside its own limit.
        self.hedge_thin_attempts: tuple[tuple[int, float], ...] = ()
        self._hedge_attempts: dict[str, int] = {}
        self._windows: dict[str, "Outage"] = {}
        self._held: list[tuple[int, int, CanonicalOrderRequest, CoreBook | None]] = []
        self._held_ordinal = 0
        self.ghost_delivered: dict[str, int] = {}                      # order id -> the held-for time in ns, evidence for tests and reports
        # The stressed preset's faults on the session path (coordinator 4 Dec, OFF unless the replay's hedge-fault injection is on): this venue's mids for the fast-move rule (fed by
        # observe_mid) and its random disconnect windows (the backtester's generator and seeds: seed + 15_485_863 + 7919 * i over the config's disconnect specs, so a seed fixes the same windows).
        self._mid_hist: deque = deque()
        self._disc: list | None = None

    # ---- fault injection (IOC taker / hedge orders only) -----------------------------------------------------------------------

    def _fault_draw(self, order_id: str, suffix: str) -> float:
        """Uniform [0,1) hash draw keyed on (seed, order_id, suffix). Monotone subset property: a draw < p0 implies draw < p1 for p1 > p0."""
        fc = self._fault_config
        h = hashlib.sha256(f"{fc.seed}:{order_id}:{suffix}".encode()).digest()  # type: ignore[union-attr]
        return int.from_bytes(h[:8], "big") / (2**64)

    def _outage_at(self, ts_ns: int):
        """The outage of THIS venue that covers `ts_ns` (outages of another venue do not touch it), or None."""
        fc = self._fault_config
        if fc is None:
            return None
        now_s = ts_ns / _NS
        hit = next((o for o in (*fc.outages, *self._windows.values()) if o.venue.lower() == self.venue.lower() and o.covers(now_s)), None)
        if hit is None and fc.disconnects:
            hit = next((w for w in (g.active(now_s) for g in self._disconnect_gens()) if w is not None), None)
        return hit

    def _disconnect_gens(self) -> list:
        """This venue's disconnect generators, built once. The index i counts over ALL the config's specs, as the backtester's does, so each venue's windows equal the old engine's."""
        if self._disc is None:
            fc = self._fault_config
            self._disc = [DisconnectGen(spec, random.Random(fc.seed + 15_485_863 + 7919 * i)) for i, spec in enumerate(fc.disconnects)
                          if spec.venue.lower() == self.venue.lower()] if fc is not None else []
        return self._disc

    def disconnect_windows(self, upto_s: float | None = None) -> list[list[float]]:
        """This venue's disconnect windows ([start, end] host seconds) that start before `upto_s` (the run's last event; generated up to it, the same windows a send would meet), for the
        manifest. None = only those generated so far."""
        gens = self._disconnect_gens() if upto_s is not None else (self._disc or [])
        for g in gens:
            g.extend(upto_s) if upto_s is not None else None
        return [[w.start_ts, w.end_ts] for g in gens for w in g.windows if upto_s is None or w.start_ts < upto_s]

    def observe_mid(self, now_s: float, mid: float) -> None:
        """The venue's mid as each book event leaves it (the feeder calls this); kept only when the fast-move rule is configured, for 2 x its window (the backtester's horizon)."""
        fc = self._fault_config
        if fc is None or not (fc.fast_move_reject_prob and fc.fast_move_bps) or not mid or mid <= 0:
            return
        h = self._mid_hist
        h.append((now_s, mid))
        horizon = now_s - 2.0 * fc.fast_move_window_s
        while len(h) > 1 and h[1][0] < horizon:
            h.popleft()

    def _fast_move(self, now_s: float) -> bool:
        """The backtester's rule: |last mid - the first mid inside the window| / that mid >= fast_move_bps."""
        fc, h = self._fault_config, self._mid_hist
        if len(h) < 2:
            return False
        edge = now_s - fc.fast_move_window_s
        ref = next((m for t, m in h if t >= edge), h[0][1])
        return ref > 0 and abs(h[-1][1] - ref) / ref * 1e4 >= fc.fast_move_bps

    def _venue_reject_p(self) -> float:
        fc = self._fault_config
        return next((float(p) for v, p in fc.reject_prob_by_venue if v.lower() == self.venue.lower()), 0.0)

    def _count_fault(self, reason: str) -> None:
        self.hedge_faults_injected[reason] = self.hedge_faults_injected.get(reason, 0) + 1

    def query_unanswered(self, now_ns: int) -> bool:
        """A status query sent while the gateway is down gets no answer (the router counts it as failed)."""
        return self._outage_at(now_ns) is not None

    def report_blackout_end_ns(self, now_ns: int) -> int | None:
        """When the maker venue's private stream is down at `now_ns`: the reconnect time (the end of the outage, and of any outage that follows it directly), else None."""
        if not self.maker_outage_here:
            return None
        outage = self._outage_at(now_ns)
        if outage is None:
            return None
        end_ns = int(round(outage.end_ts * _NS))
        while (nxt := self._outage_at(end_ns)) is not None:
            later = int(round(nxt.end_ts * _NS))
            end_ns = later if later > end_ns else end_ns + 1
        return end_ns

    def next_held_ts(self) -> int | None:
        return min((item[0] for item in self._held), default=None)

    def release_held(self, now_ns: int) -> list[tuple[CanonicalOrderRequest, tuple[ExecutionCallback, ...], int]]:
        """The held hedges whose reconnect time has come: each reaches the venue at its release time and is matched like any taker arrival."""
        due = sorted((item for item in self._held if item[0] <= now_ns), key=lambda item: (item[0], item[1]))
        if not due:
            return []
        self._held = [item for item in self._held if item[0] > now_ns]
        out = []
        for release_ns, _, request, book in due:
            self._arrival_ns = release_ns
            try:
                callbacks = self._taker_fill(request, book)
            finally:
                self._arrival_ns = None
            self.ghost_delivered[request.order_id] = release_ns
            out.append((request, callbacks, release_ns))
        return out

    def _apply_hedge_fault(
        self, request: CanonicalOrderRequest, arrival_ts_ns: int, book: CoreBook | None = None
    ) -> tuple[ExecutionCallback, ...] | None:
        """Return a fault callback to substitute for the normal fill, or None if no fault fires.

        Supported: reject_prob, static outages of this venue. Policy "ghost" holds the order and executes it at the reconnect (`release_held`); "reject", "blackhole" and "queue" are all mapped to REJECTED
        (parity differences with the backtester, logged in hedge_faults_injected).  partial_prob is a parity difference (the
        DeterministicVenueAdapter fill walk is not intercepted here); it is noted but not injected.
        """
        fc = self._fault_config
        if fc is None or not fc.injects:
            return None

        now_s = arrival_ts_ns / _NS

        # Static outage windows --------------------------------------------------------------------------------------------
        if self.outage_on_fill_here and fc.outage_on_fill_s > 0 and request.parent_order_id not in self._windows:
            start_s = request.created_ts_ns / _NS                              # the first hedge order of the plan: the fill that triggered it is just before
            self._windows[request.parent_order_id] = Outage(self.venue, start_s, start_s + fc.outage_on_fill_s, kind=fc.outage_on_fill_kind)
            self.hedge_faults_injected["outage_on_fill:window"] = self.hedge_faults_injected.get("outage_on_fill:window", 0) + 1
        outage = self._outage_at(arrival_ts_ns)
        if outage is not None:
            reason = f"outage:{outage.kind}:{fc.outage_policy}"
            self.hedge_faults_injected[reason] = self.hedge_faults_injected.get(reason, 0) + 1
            if fc.outage_policy == "ghost":
                release_ns = int(round(outage.end_ts * _NS))
                while (nxt := self._outage_at(release_ns)) is not None:        # back to back outages: reconnect after the last one
                    later = int(round(nxt.end_ts * _NS))
                    release_ns = later if later > release_ns else release_ns + 1     # always advance: float rounding can leave the rounded end inside its own window by a nanosecond
                self._held_ordinal += 1
                self._held.append((release_ns, self._held_ordinal, request, book))
                return ()                                                    # no report of any kind: the strategy cannot tell this order from a lost one
            return (self._callback(request, ExecutionEventType.REJECTED, reason=reason),)

        # reject_prob (hash-based, monotone subset across different reject_prob values) ------------------------------------
        if fc.reject_prob > 0.0 and self._fault_draw(request.order_id, "reject") < fc.reject_prob:
            reason = "fault:reject_prob"
            self.hedge_faults_injected[reason] = self.hedge_faults_injected.get(reason, 0) + 1
            return (self._callback(request, ExecutionEventType.REJECTED, reason=reason),)

        # The stressed preset's hedge faults (coordinator 4 Dec): hash draws per order (own suffixes), on hedges and their retries (not on a reduce-only unwind), in the backtester's order:
        # the venue's own reject rate (only with venue_reject_applies_to_hedges), a fast move on this venue, then a lost acknowledgement.
        if not request.reduce_only:
            venue_p = self._venue_reject_p() if fc.venue_reject_applies_to_hedges else 0.0
            if venue_p and self._fault_draw(request.order_id, "venue_reject") < venue_p:
                self._count_fault("fault:reject_prob_by_venue")
                return (self._callback(request, ExecutionEventType.REJECTED, reason="fault:reject_prob_by_venue"),)
            if fc.fast_move_reject_prob and fc.fast_move_bps and self._fast_move(now_s):
                self._count_fault("hedges_sent_in_fast_move")
                if self._fault_draw(request.order_id, "fast_move") < fc.fast_move_reject_prob:
                    self._count_fault("fault:fast_move")
                    return (self._callback(request, ExecutionEventType.REJECTED, reason="fault:fast_move"),)
        if fc.ack_unknown_prob and fc.ack_unknown_scope != "maker" and self._fault_draw(request.order_id, "unknown") < fc.ack_unknown_prob:
            # The order reaches the venue and executes; every report of it is lost. The venue's state is kept, so the OMS's own status query (its ack timeout and query rule) finds it.
            self._count_fault("fault:ack_unknown")
            callbacks = self._taker_fill(request, book)
            self._remember(callbacks)
            return ()

        return None

    def _passive_fault(self, request: CanonicalOrderRequest) -> str | None:
        """The stressed preset's faults on a passive (resting) order at its arrival (coordinator 4 Dec): the venue's reject rate first, then a lost acknowledgement (scope maker or both)."""
        fc = self._fault_config
        if fc is None or not fc.injects:
            return None
        p = self._venue_reject_p()
        if p and self._fault_draw(request.order_id, "venue_reject") < p:
            return "reject"
        if fc.ack_unknown_prob and fc.ack_unknown_scope != "hedge" and self._fault_draw(request.order_id, "unknown") < fc.ack_unknown_prob:
            return "unknown"
        return None

    # ---- boundary conversions -------------------------------------------------------------------------------------------------

    @staticmethod
    def _secs(ns: int) -> float:
        return ns / _NS

    def _mirror(self, book: CoreBook, now: float) -> SimBook:
        """The core's Decimal book as the float book the executor reads. Rebuilt from the current levels, never mutated by our orders."""
        mirror = float_mirror(self.venue, self.pair or book.instrument_id, book.bids, book.asks, now)
        if self._owns_state:
            self.state.on_book(mirror, now)               # an externally supplied state is updated by its owner, once per market event
        return mirror

    def _view(self, book: CoreBook, now: float) -> SimBook:
        return self.view_book() if self.view_book is not None else self._mirror(book, now)

    def _decimal(self, value: float) -> Decimal:
        return Decimal(repr(round(value, 12)))

    def _reported_filled(self, order_id: str, filled: float) -> Decimal:
        """User 7 Dec ("Yes, fix it here"): the filled quantity an order report carries. Under maker.fill_lot_floor it is the exact sum of the order's whole-lot fills, so the report stays on
        the lot grid (a float sum of 542 fills of 0.1 is 54.2000000000005, which round(., 12) reports as 54.200000000001). Switch off: round(float sum, 12), as before."""
        if self.executor.config.fill_lot_floor and order_id in self._cum_exact:
            return self._cum_exact[order_id]
        return self._decimal(filled)

    # ---- requests -------------------------------------------------------------------------------------------------------------

    def handle_at(self, request: CanonicalOrderRequest, book: CoreBook | None, arrival_ts_ns: int) -> tuple[ExecutionCallback, ...]:
        """The router calls this with the time the request reached the venue (creation time plus entry latency): the order is placed, or cancelled, then, against the book as it is at arrival."""
        if request.action in (OrderAction.SUBMIT, OrderAction.REPLACE):     # Step 2.4: the order's side and instrument, for the account snapshot's position
            self.order_meta.setdefault(request.order_id, (request.side, request.instrument_id))
        self._arrival_ns = arrival_ts_ns
        try:
            return self.handle(request, book)
        finally:
            self._arrival_ns = None

    def account_snapshot(self, since_ns: int):
        """Step 2.4 (owner 10 Dec: "yes build 13a and 2.4 as proposed"), a restart in a replay: this simulated venue's account, as the live adapter's account_snapshot gives it
        (sdk.py), from the venue's own records. Orders: every order with a state that changed at or after `since_ns` or is still open (state, cumulative fill, average price). Executions: every fill
        at or after `since_ns`, one per increase of an order's cumulative fill, id = order id and its number. Positions: per instrument, the sum of every fill the venue has made, signed by the
        order's side (the simulated account starts flat). Read only."""
        from ..models import OrderState
        from ..plan_store import VenueAccountSnapshot, VenueExecution, VenueOrderSnapshot
        state_of = {ExecutionEventType.ACKNOWLEDGED: OrderState.ACKNOWLEDGED, ExecutionEventType.PARTIAL: OrderState.PARTIAL, ExecutionEventType.FILLED: OrderState.FILLED,
                    ExecutionEventType.CANCELLED: OrderState.CANCELLED, ExecutionEventType.REJECTED: OrderState.REJECTED, ExecutionEventType.TIMED_OUT: OrderState.TIMED_OUT}
        orders = tuple(VenueOrderSnapshot(order_id=s.order_id, venue=self.venue, instrument_id=s.instrument_id, state=state_of[s.state], filled_quantity=s.cumulative_filled_quantity,
                                          average_price=s.average_price, venue_order_id=s.venue_order_id, observed_ts_ns=s.venue_ts_ns)
                       for s in self.order_status.values() if s.state in state_of
                       and (s.venue_ts_ns >= since_ns or s.state in (ExecutionEventType.ACKNOWLEDGED, ExecutionEventType.PARTIAL)))
        executions = tuple(VenueExecution(execution_id=f"{oid}:{n}", order_id=oid, venue=self.venue, instrument_id=self.order_status[oid].instrument_id, quantity=q, price=p, ts_ns=ts)
                           for oid, q, p, ts, n in self.executions if ts >= since_ns)
        positions: dict[str, Decimal] = {}
        for oid, q, _p, _ts, _n in self.executions:
            side, instrument = self.order_meta.get(oid, (None, self.order_status[oid].instrument_id))
            if side is None:
                raise ValueError(f"{self.venue}: a fill of order {oid} with no recorded side: the position cannot be given")
            positions[instrument] = positions.get(instrument, Decimal("0")) + (q if side == CoreSide.BUY else -q)
        return VenueAccountSnapshot(venue=self.venue, orders=orders, executions=executions, positions=positions)

    def _at(self, request: CanonicalOrderRequest) -> float:
        return self._secs(request.created_ts_ns if self._arrival_ns is None else self._arrival_ns)

    def handle(self, request: CanonicalOrderRequest, book: CoreBook | None) -> tuple[ExecutionCallback, ...]:
        mine = request.action == OrderAction.CANCEL and (request.target_order_id or request.order_id) in self._maker_id
        replace_mine = request.action == OrderAction.REPLACE and (request.target_order_id or "") in self._maker_id
        resting = (
            request.action == OrderAction.SUBMIT and request.time_in_force == TimeInForce.GTC
            and request.order_type == OrderType.LIMIT
        )
        if self.maker_outage_here and (mine or replace_mine or resting):
            ts_ns = self._arrival_ns if self._arrival_ns is not None else request.created_ts_ns
            if self._outage_at(ts_ns) is not None:                             # the gateway is down: the request never reaches the venue and nothing comes back
                reason = f"maker_outage:{request.action.value.lower()}"
                self.hedge_faults_injected[reason] = self.hedge_faults_injected.get(reason, 0) + 1
                return ()
        if not (mine or replace_mine or resting):
            # Fault injection for IOC limit orders (hedge orders): checked before the fill walk so the OMS sees REJECTED and
            # triggers its own retry/unwind machinery.  Only IOC LIMIT is a hedge; FOK and market orders are not injected.
            if (self._fault_config is not None and request.time_in_force == TimeInForce.IOC
                    and request.order_type == OrderType.LIMIT):
                # Use arrival_ts_ns when set by handle_at; fall back to request creation time when the
                # router calls handle() directly (session runtime path where handle_at is not invoked).
                ts_ns = self._arrival_ns if self._arrival_ns is not None else request.created_ts_ns
                fault_cb = self._apply_hedge_fault(request, ts_ns, book)
                if fault_cb is not None:
                    self._remember(fault_cb)
                    return fault_cb
            return self._duplicated(request.order_id, self._taker_fill(request, book))
        if resting and not request.post_only:
            callbacks: tuple[ExecutionCallback, ...] = (self._callback(
                request, ExecutionEventType.REJECTED,
                reason="queue adapter rests post-only orders only; a marketable order is a taker fill",
            ),)
        elif mine and self._fault_config is not None and self._fault_config.cancel_race_prob and self._fault_draw(request.target_order_id or request.order_id, "cancel_race") < self._fault_config.cancel_race_prob:
            # 8 Dec (fault cancel_race): the cancel takes effect cancel_race_s after it reaches the venue; until then the order rests and can fill. Its answer comes through the held-cancel
            # delivery (_due_cancels); a filled order's cancel is answered REJECTED.
            target = request.target_order_id or request.order_id
            self.pending_cancels = getattr(self, "pending_cancels", {})
            self.pending_cancels[target] = (request, self._at(request) + self._fault_config.cancel_race_s)
            self._race_cancels = getattr(self, "_race_cancels", set()) | {target}
            self._count_fault("fault:cancel_race")
            callbacks = ()
        elif mine and getattr(self, "cancel_time_basis", "receive") == "exchange":
            # W12 item 2b (switch session_cancel_time_basis, OFF): the cancel takes effect at the venue before the first venue event stamped at or after its effective (arrival) time; until then the
            # order rests and can still fill. Its answer comes with that event (_due_cancels), through the resting-fill delivery.
            target = request.target_order_id or request.order_id
            self.pending_cancels = getattr(self, "pending_cancels", {})
            self.pending_cancels[target] = (request, self._at(request))
            callbacks = ()
        elif mine:
            callbacks = self._cancel_own(request)
        elif replace_mine:
            callbacks = self._replace_own(request, book)
        else:
            fault = self._passive_fault(request)
            if fault == "reject":
                self._count_fault("fault:reject_prob_by_venue")
                callbacks = (self._callback(request, ExecutionEventType.REJECTED, reason="fault:reject_prob_by_venue"),)
            else:
                callbacks = self._place(request, book)
                if fault == "unknown" and callbacks and callbacks[0].event_type == ExecutionEventType.ACKNOWLEDGED:
                    self._count_fault("fault:ack_unknown")     # the order rests; its acknowledgement is lost (the OMS's ack deadline and query find it; a fill still reports)
                    self._remember(callbacks)
                    return ()
        self._remember(callbacks)
        return callbacks

    def _taker_fill(self, request: CanonicalOrderRequest, book: CoreBook | None) -> tuple[ExecutionCallback, ...]:
        if self.observer is not None and request.action == OrderAction.SUBMIT:
            self.observer.hedge_arrival(self, request, self._at(request))
        # Level 3 (order 30 Nov, A1; impact audit R-1): the walk runs on the RAW book, with the request's cap moved into the raw frame, and the fill prices are moved back into the shifted frame
        # the feed carries. Our withheld takes therefore stay keyed by raw prices and read the raw book's snapshot marker, so changing or reverting the shift never resets or moves them (until
        # 30 Nov the walk ran on a shifted copy: a frame change read as "level gone", fell on another level, or released every take on the copy's own marker). No shift: the request as sent.
        dp = self._impact_dp()
        walk_request = dataclasses.replace(request, price=request.price - dp) if dp and request.price is not None else request
        if self.raw_books is not None and book is not None and book.is_tradable:           # A5: the given core book is raw + shift; walk its raw copy (the shift is added back to the fill prices below)
            book = self.raw_books.get((book.venue, book.instrument_id), book)
        taker_book = self._taker_book(walk_request, book)
        own_book = None
        if self.own_ledger is not None and taker_book is not None:
            own_book = taker_book = self._own_consumed(taker_book, self._at(request))     # step 2: our own recent takes are missing from the book (unshifted frame)
        pre_walk = self._impact_levels(walk_request, taker_book) if self.impact is not None else None      # B2: what we may take before this walk (only with the overlay on)
        callbacks = super().handle(walk_request, taker_book)      # IOC / FOK / market: a taker fill, the deterministic walk
        if dp:
            callbacks = tuple(dataclasses.replace(cb, average_price=cb.average_price + dp) if cb.average_price else cb for cb in callbacks)
            self._remember(callbacks)
        if taker_book is not None:
            self._count_walk_to_capture_end(walk_request, taker_book, callbacks)
        if self.impact is not None:
            self._impact_record(request, callbacks, pre_walk)
        if self.own_ledger is not None and own_book is not None:
            self._own_record(request, callbacks, own_book)
        if (request.time_in_force == TimeInForce.IOC and len(callbacks) == 1 and callbacks[0].event_type == ExecutionEventType.REJECTED
                and callbacks[0].reason == "no executable liquidity"):
            # An IOC that finds nothing inside its limit is not a venue reject: the exchange ends it unfilled (Bybit "Cancelled", Binance "EXPIRED"). The OMS then sees an unfilled IOC (retry or unwind by its own rule)
            # instead of an unclassified reject (which fails closed to an unwind at once).
            callbacks = (self._callback(request, ExecutionEventType.CANCELLED, reason="IOC expired unfilled"),)
            self._remember(callbacks)
        return callbacks

    def _count_walk_to_capture_end(self, request: CanonicalOrderRequest, book: CoreBook, callbacks) -> None:
        """Item 5 (owner 20 Nov): a taker walk that consumed the LAST captured level of its side (the book ran out inside the order's limit) reached the end of the captured depth: counted (a fill there
        is the fill at the capture's edge; nothing beyond it is ever filled). Never refused: a hedge or an unwind must go out."""
        buy = request.side == CoreSide.BUY
        levels = sorted(book.asks.items()) if buy else sorted(book.bids.items(), reverse=True)
        if not levels:
            return
        limit = request.price
        inside = [(p, q) for p, q in levels if limit is None or (p <= limit if buy else p >= limit)]
        if not inside or len(inside) != len(levels):
            return                                                                         # the limit stops the walk before the capture ends
        filled = max((cb.cumulative_filled_quantity for cb in callbacks if cb.event_type in (ExecutionEventType.FILLED, ExecutionEventType.PARTIAL)), default=Decimal("0"))
        if filled >= sum((q for _p, q in inside), Decimal("0")) and filled > 0:
            d = self.executor.diag
            d["captured_depth_taker_walks_to_end"] = d.get("captured_depth_taker_walks_to_end", 0) + 1
            d["captured_depth_taker_qty_at_edge"] = d.get("captured_depth_taker_qty_at_edge", 0.0) + float(inside[-1][1])

    def _own_consumed(self, book: CoreBook, now_s: float) -> CoreBook:
        """A copy of the core book with our own takes that have not refilled yet removed (OwnTakeLedger.missing_by_price at `now_s`); a level whose size falls to zero is dropped. The real core book is never touched; no copy when nothing is missing."""
        miss = {side: self.own_ledger.missing_by_price(side, now_s) for side in ("ask", "bid")}
        if not miss["ask"] and not miss["bid"]:
            return book
        lot = Decimal(repr(self.lot_size)) if self.lot_size else None
        def reduced(levels, side):
            m = miss[side]
            out = []
            for price, qty in levels.items():
                rem = qty - Decimal(repr(round(m.get(float(price), 0.0), 12))) if m else qty
                if lot is not None and m and float(price) in m:                 # audit row 8 (owner 2 Dec): a level our refilling take reduced keeps whole lots only; the walk carries the rest to the next level
                    rem = (rem / lot).to_integral_value(rounding="ROUND_FLOOR") * lot
                if rem > 0:
                    out.append(Level(price, rem))
            return tuple(out)
        copy = CoreBook(book.venue, book.instrument_id)
        ts_ns = self._arrival_ns if self._arrival_ns is not None else 0
        copy.apply(MarketEvent(event_id=stable_id("own-consumed-book", book.venue, ts_ns), event_type=EventType.BOOK_SNAPSHOT, venue=book.venue, instrument_id=book.instrument_id, exchange_ts_ns=ts_ns,
                               receive_ts_ns=ts_ns, sequence=1, source_ts_ns=ts_ns, sequence_start=1, raw_ref="own-consumed-book", adapter_version="own-consume-v1", quality_flags=("OWN_CONSUMED_BOOK",),
                               bids=reduced(book.bids, "bid"), asks=reduced(book.asks, "ask")))
        return copy

    def _own_record(self, request: CanonicalOrderRequest, callbacks, book: CoreBook) -> None:
        """Record what an aggressive order of ours took, level by level: the deterministic walk takes best price first inside the limit, so the filled quantity laid over the levels of the book it walked (the ledger-adjusted one, in the unshifted frame) gives the levels."""
        qty = max((float(cb.cumulative_filled_quantity) for cb in callbacks if cb.event_type in (ExecutionEventType.FILLED, ExecutionEventType.PARTIAL)), default=0.0)
        if qty <= 0:
            return
        buy = request.side == CoreSide.BUY
        levels = sorted(book.asks.items()) if buy else sorted(book.bids.items(), reverse=True)
        dp = Decimal(repr(round(self.impact.applied_ticks.get(self.feed_venue, 0) * self.tick_size, 12))) if self.impact is not None else Decimal(0)
        limit = None if request.price is None else request.price - dp                     # the request's cap is in the shifted frame the walk ran in
        now_s = self._at(request)
        remaining = Decimal(repr(round(qty, 12)))
        for price, size in levels:
            if limit is not None and ((buy and price > limit) or (not buy and price < limit)):
                break
            take = min(size, remaining)
            if take > 0:
                self.own_ledger.record("ask" if buy else "bid", float(price), float(take), now_s)
                remaining -= take
            if remaining <= Decimal("1e-12"):
                break

    def _impact_dp(self) -> Decimal:
        """Level 3: the price shift (whole ticks x tick size) the overlay has applied to this venue's feed, as a Decimal; 0 with no overlay or no shift."""
        if self.impact is None:
            return Decimal(0)
        ticks = self.impact.applied_ticks.get(self.feed_venue, 0)
        return Decimal(repr(round(ticks * self.tick_size, 12))) if ticks else Decimal(0)

    def _impact_shifted(self, book: CoreBook) -> CoreBook:
        """A copy of the core book with every price moved by the whole ticks the overlay has applied to this venue's feed (the real core book is never touched). No copy when the shift is zero."""
        ticks = self.impact.applied_ticks.get(self.feed_venue, 0)
        if not ticks:
            return book
        dp = Decimal(repr(round(ticks * self.tick_size, 12)))
        shifted = CoreBook(book.venue, book.instrument_id)
        ts_ns = self._arrival_ns if self._arrival_ns is not None else 0
        shifted.apply(MarketEvent(event_id=stable_id("impact-shifted-book", book.venue, ts_ns), event_type=EventType.BOOK_SNAPSHOT, venue=book.venue, instrument_id=book.instrument_id, exchange_ts_ns=ts_ns,
                                  receive_ts_ns=ts_ns, sequence=1, source_ts_ns=ts_ns, sequence_start=1, raw_ref="impact-shifted-book", adapter_version="impact-shift-v1", quality_flags=("IMPACT_SHIFTED_BOOK",),
                                  bids=tuple(Level(p + dp, q) for p, q in book.bids.items()), asks=tuple(Level(p + dp, q) for p, q in book.asks.items())))
        return shifted

    def _impact_levels(self, request: CanonicalOrderRequest, book: CoreBook | None):
        """B2 (audit T-2, owner 2 Dec): before a taker walk, the levels of the side it takes as (price, size we may take), touch first, the other side's best price, and whether our takes are
        withheld (consume_liquidity on or an own-take ledger). Not withheld: the next order sees no depletion, so Level 1 charges nothing that Level 3 could charge again (depletion 0); the levels
        still give Tier 1 (owner 2 Dec, the tiers)."""
        if book is None:
            return None
        withheld = self.consume_liquidity or self.own_ledger is not None
        buy = request.side == CoreSide.BUY
        levels = sorted(book.asks) if buy else sorted(book.bids, reverse=True)
        mine = [(p, self.available(book, request.side, p) if self.consume_liquidity else (book.asks if buy else book.bids)[p]) for p in levels]
        other = (max(book.bids) if book.bids else None) if buy else (min(book.asks) if book.asks else None)
        return [(p, q) for p, q in mine if q > 0], other, withheld

    @staticmethod
    def _depletion_mid_move_bps(pre_walk, filled: Decimal) -> float:
        """B2: the mid move (bps, >= 0) our walk's depletion leaves: the touch of the side taken before and after removing `filled` from the sizes we could take, the other side unchanged. A walk that
        empties every level shown keeps the last level as the touch (nothing beyond the capture is known)."""
        if pre_walk is None or filled <= 0 or not pre_walk[2]:
            return 0.0
        levels, other, _ = pre_walk
        if not levels:
            return 0.0
        before, after, left = levels[0][0], levels[-1][0], filled
        for price, size in levels:
            if size > left:
                after = price
                break
            left -= size
        mid = lambda touch: (touch + other) / 2 if other is not None else touch
        m0 = mid(before)
        return float(abs(mid(after) - m0) / m0 * 10000)

    def _tier1_record(self, pre_walk, filled: Decimal, now_s: float, side: str) -> None:
        """Tier 1 (owner 2 Dec): the walk of this order on the sizes it could take, against the touch at arrival: average bps, extra USDT, the touch notional, and the half-spread at arrival as its
        own line. Prices in the walk's (raw) frame: a shift moves every level alike, so the differences are the same."""
        if pre_walk is None or filled <= 0 or not pre_walk[0]:
            return
        levels, other, _ = pre_walk
        touch, left, notional = levels[0][0], filled, Decimal(0)
        for price, size in levels:
            take = min(size, left)
            notional += take * price
            left -= take
            if left <= 0:
                break
        done = filled - max(left, Decimal(0))
        if done <= 0:
            return
        extra = abs(notional - done * touch)
        half = float(abs(touch - other) / 2 / ((touch + other) / 2) * 10000) if other is not None else None
        self.impact.record_tier1(self.feed_venue, now_s, side, float(done), avg_bps=float(extra / (done * touch) * 10000), total_usdt=float(extra), reference_notional=float(done * touch),
                                 half_spread_bps=half)

    def _impact_record(self, request: CanonicalOrderRequest, callbacks, pre_walk=None) -> None:
        """Level 3: an aggressive order of ours that filled moves the later prices: record it with the depth within k bps of the touch it consumed (the decision-time state of the level-2 form), less
        the mid move our own withheld depletion already leaves on the book (B2)."""
        qty = max((float(cb.cumulative_filled_quantity) for cb in callbacks if cb.event_type in (ExecutionEventType.FILLED, ExecutionEventType.PARTIAL)), default=0.0)
        if qty <= 0:
            return
        filled = max(cb.cumulative_filled_quantity for cb in callbacks if cb.event_type in (ExecutionEventType.FILLED, ExecutionEventType.PARTIAL))
        depletion = self._depletion_mid_move_bps(pre_walk, filled)
        now_s = self._at(request)
        side = "buy" if request.side == CoreSide.BUY else "sell"
        self._tier1_record(pre_walk, filled, now_s, side)
        depth_k = None
        view = self.view_book() if self.view_book is not None else None
        if view is not None and view.ready:
            k = self.impact.cfg.depth_k_bps
            touch = view.best_ask if side == "buy" else view.best_bid
            limit = touch * (1.0 + k / 1e4) if side == "buy" else touch * (1.0 - k / 1e4)
            depth_k = view.depth_within("ask" if side == "buy" else "bid", limit)
        self.impact.add_order(self.feed_venue, now_s, side, qty, depth_k=depth_k, depletion_bps=depletion)

    def _thinned(self, request: CanonicalOrderRequest, book: CoreBook | None) -> CoreBook | None:
        """The book a hedge attempt executes against when `hedge_thin_attempts` thins it (see the attribute), else the book it was given."""
        if not self.hedge_thin_attempts or book is None or request.action != OrderAction.SUBMIT or request.time_in_force != TimeInForce.IOC or request.order_type != OrderType.LIMIT:
            return book
        attempt = self._hedge_attempts.get(request.parent_order_id, 0)
        self._hedge_attempts[request.parent_order_id] = attempt + 1
        if attempt >= len(self.hedge_thin_attempts):
            return book
        levels, quantity = self.hedge_thin_attempts[attempt]
        reason = f"thin_book:attempt{attempt}:{'top' if levels < 0 else levels}x{quantity}"
        self.hedge_faults_injected[reason] = self.hedge_faults_injected.get(reason, 0) + 1
        cap = Decimal(repr(quantity))
        sell = request.side == CoreSide.SELL                                                      # a sell hits the bids, a buy the asks
        hit = book.bids if sell else book.asks
        best_first = sorted(hit, reverse=sell)
        if levels < 0:                                                                            # owner 13 Nov: the TOUCH only shows at most `quantity`; every deeper level is the real one
            kept = tuple(Level(price, min(hit[price], cap) if price == best_first[0] else hit[price]) for price in best_first if price != best_first[0] or min(hit[price], cap) > 0)
        else:
            executable = [price for price in best_first if (price >= request.price if sell else price <= request.price)]      # the levels this IOC could take at its limit
            shown = {price: min(hit[price], cap) for price in executable[:levels] if min(hit[price], cap) > 0}
            kept = tuple(Level(price, shown[price] if price in shown else hit[price]) for price in best_first if price not in executable or price in shown)      # levels beyond the limit stay as they are
        thin = CoreBook(book.venue, book.instrument_id)
        ts_ns = request.created_ts_ns if self._arrival_ns is None else self._arrival_ns
        sides = {"bids": kept, "asks": tuple(Level(p, q) for p, q in book.asks.items())} if sell else {"bids": tuple(Level(p, q) for p, q in book.bids.items()), "asks": kept}
        thin.apply(MarketEvent(event_id=stable_id("thin-book", book.venue, request.order_id), event_type=EventType.BOOK_SNAPSHOT, venue=book.venue, instrument_id=book.instrument_id, exchange_ts_ns=ts_ns,
                               receive_ts_ns=ts_ns, sequence=1, source_ts_ns=ts_ns, sequence_start=1, raw_ref="thin-book", adapter_version="thin-book-v1", quality_flags=("THINNED_HEDGE_BOOK",), **sides))
        return thin

    def _taker_book(self, request: CanonicalOrderRequest, book: CoreBook | None) -> CoreBook | None:
        return self._thinned(request, self._truth_book(request, book))

    def _truth_book(self, request: CanonicalOrderRequest, book: CoreBook | None) -> CoreBook | None:
        """A taker arrival executes against the venue-truth book at its arrival's exchange time (hedge_arrival_book 'truth'); the view when the truth book is not ready."""
        if self.truth is None or self._arrival_ns is None or book is None or request.action != OrderAction.SUBMIT:
            return book
        now = self._secs(self._arrival_ns)
        view = self._view(book, now)
        chosen = self.truth.at_arrival(self.feed_venue, now, view)
        return book if chosen is view else core_book_from_float(self.venue, book.instrument_id, chosen, self._arrival_ns)

    def _place_check(self, request: CanonicalOrderRequest, book: CoreBook | None) -> ExecutionCallback | None:
        """The venue's acceptance checks of a resting post-only order at arrival: a tradable book, and no cross of the book the matching engine held. The reject, or None when it would rest."""
        if book is None or not book.is_tradable:
            return self._callback(request, ExecutionEventType.REJECTED, reason="no valid book at arrival")
        side = "buy" if request.side == CoreSide.BUY else "sell"
        best_bid, best_ask = float(book.best_bid), float(book.best_ask)
        if self.truth is not None and self._arrival_ns is not None:
            if self.truth.complete_at(self.feed_venue, self._secs(self._arrival_ns)):
                tb = self.truth.books[self.feed_venue]                                 # PostOnly is judged at ARRIVAL on the book the matching engine held (postonly_reject_model 'on'), when that book is complete
                best_bid, best_ask = tb.best_bid, tb.best_ask
                if self.raw_books is not None:                                         # A5: the truth book is raw; the venue the order meets carries the shift
                    best_bid, best_ask = best_bid + float(self._impact_dp()), best_ask + float(self._impact_dp())
                self.truth.stats["postonly_checks_truth_at_arrival"] += 1
            else:                                                                      # the backtester waits for a later event here; this path checks the view now (counted: BUILD item if it ever happens)
                self.truth.stats["postonly_view_fallback_truth_incomplete"] += 1
        if would_cross(side, float(request.price), best_bid, best_ask):
            return self._callback(request, ExecutionEventType.REJECTED, reason="postonly_would_take_liquidity")
        return None

    def _place(self, request: CanonicalOrderRequest, book: CoreBook | None, *, checked: bool = False) -> tuple[ExecutionCallback, ...]:
        if not checked:
            refused = self._place_check(request, book)
            if refused is not None:
                return (refused,)
        side = "buy" if request.side == CoreSide.BUY else "sell"
        now = self._at(request)
        mirror = self._view(book, now)
        if getattr(self.executor.config, "captured_depth_action", "flag") == "refuse" and self.executor.outside_captured_depth(mirror, SimSide.BID if side == "buy" else SimSide.ASK, float(request.price), self.tick_size):
            self.executor.diag["captured_depth_quotes_refused"] = self.executor.diag.get("captured_depth_quotes_refused", 0) + 1      # item 5: the profile turned the flag into a refusal
            return (self._callback(request, ExecutionEventType.REJECTED, reason="outside_captured_depth"),)
        order = self.executor.place(
            venue=self.venue, pair=self.pair or request.instrument_id, symbol=self.pair or request.instrument_id,
            side=SimSide.BID if side == "buy" else SimSide.ASK, price=float(request.price), size=float(request.quantity),
            book=mirror, state=self.state.to_market_state(mirror, now), regime_bucket=self.state.regime().bucket, now=now,
            active_ts=now, tick_size=self.tick_size, arrival_ts=now,        # placed at arrival: queue position and the pre-arrival gate are judged from then
            lot=self.lot_size or 0.0,                                     # user 7 Dec: read only under maker.fill_lot_floor
        )
        lc_accept = getattr(self.executor, "lc_accept", None)
        if lc_accept is not None:
            lc_accept(order.order_id, order, now, "modelled")             # the executor's lifecycle record, as the backtester's _place_passive
        self._maker_id[request.order_id] = order.order_id
        self._order[order.order_id] = request
        self._cum[request.order_id] = (0.0, 0.0)
        if self.observer is not None:
            self.observer.place(self, request, order, now)
        return (self._callback(request, ExecutionEventType.ACKNOWLEDGED),)

    def _cancel_own(self, request: CanonicalOrderRequest, at: float | None = None) -> tuple[ExecutionCallback, ...]:
        target = request.target_order_id or request.order_id
        order = self.executor.cancel(self._maker_id[target], self._at(request) if at is None else at)
        if order is None:
            return (self._callback(request, ExecutionEventType.REJECTED, reason="cancel target is not open"),)
        filled, notional = self._cum.get(target, (0.0, 0.0))
        return (self._callback(
            request, ExecutionEventType.CANCELLED, filled=self._reported_filled(target, filled),
            average_price=self._decimal(notional / filled) if filled > _EPS else Decimal("0"),
        ),)

    AMEND_CROSS_ENDED = "post-only amend to a crossing price: order cancelled by venue"

    def _replace_own(self, request: CanonicalOrderRequest, book: CoreBook | None) -> tuple[ExecutionCallback, ...]:
        """2i item 1b (owner 17 Nov): Bybit amends IN PLACE. Every check is made BEFORE the resting order is touched: the order is open, something is left to offer, the book at arrival is valid and the new price
        would not cross it. A failed check rejects the AMEND and the order rests unchanged, at its old price and queue place. Only then is the order moved: it rests at the new price with the queue place LOST
        (any price amend; conservative: a real venue may keep it for a size-down only), reported as REPLACED followed by the order live (ACKNOWLEDGED). Until 17 Nov the old order was cancelled first and a
        refused replacement then left nothing resting. ASSUMED: an amend of a PostOnly order to a crossing price is rejected and the order kept (not cancelled); the venue documentation has not been checked."""
        target = request.target_order_id or ""
        maker_id = self._maker_id.get(target)
        old = self.executor.orders.get(maker_id) if maker_id is not None else None
        if old is None:
            return (self._callback(request, ExecutionEventType.REJECTED, reason="replace target is not open"),)
        fc = self._fault_config
        if fc is not None and fc.amend_reject_prob and self._fault_draw(request.order_id, "amend_reject") < fc.amend_reject_prob:
            self._count_fault("fault:amend_reject")                    # 8 Dec (fault amend_reject): the venue rejects the amend; the order rests unchanged
            return (self._callback(request, ExecutionEventType.REJECTED, reason="amend rejected, order unchanged: fault:amend_reject"),)
        left = request.quantity - self._reported_filled(target, old.filled_qty)         # the REPLACE carries the quote's total (owner 12 Nov): what the old order filled before the venue processed the amend is not offered again (lineage)
        if left <= 0:
            return (self._callback(request, ExecutionEventType.REJECTED, reason="replace target is already filled"),)
        moved = dataclasses.replace(request, quantity=left) if left != request.quantity else request
        refused = self._place_check(moved, book)
        rule = getattr(self.executor.config, "postonly_amend_cross", "reject_keep")
        named = getattr(self.executor.config, "postonly_amend_cross_by_venue", None)       # Step 9e: this venue's own rule when the map names it (None in every profile: the general rule)
        if named:
            rule = next((r for v, r in named.items() if str(v).lower() == self.venue.lower()), rule)
        if refused is not None and refused.reason == "postonly_would_take_liquidity" and rule == "cancel_order":
            # owner 18 Nov (v1_15): a PostOnly amend to a crossing price ENDS the order, as both testnets did on 17 Nov: the amend is rejected and the resting order is cancelled (nothing rests)
            self.executor.cancel(maker_id, self._at(request))
            self.amends_ended_by_crossing = getattr(self, "amends_ended_by_crossing", 0) + 1
            filled, notional = self._cum.get(target, (0.0, 0.0))
            ended = self._callback(dataclasses.replace(request, order_id=target), ExecutionEventType.CANCELLED, filled=self._reported_filled(target, filled),
                                   average_price=self._decimal(notional / filled) if filled > _EPS else Decimal("0"), reason=self.AMEND_CROSS_ENDED)
            return (dataclasses.replace(refused, reason=f"{self.AMEND_CROSS_ENDED}: {refused.reason}"), ended)
        if refused is not None:
            return (dataclasses.replace(refused, reason=f"amend rejected, order unchanged: {refused.reason}"),)
        self.executor.cancel(maker_id, self._at(request))
        return (self._callback(request, ExecutionEventType.REPLACED), *self._place(moved, book, checked=True))

    # ---- market data ----------------------------------------------------------------------------------------------------------

    def on_trade(self, trade: TradeEvent) -> tuple[tuple[CanonicalOrderRequest, ExecutionCallback], ...]:
        if trade.venue != self.venue or self.driver_fed:
            return ()
        now = self._secs(trade.receive_ts_ns)
        sign = 1 if trade.aggressor_side == CoreSide.BUY.value else -1
        if self._owns_state:                                           # an externally supplied state is fed by its owner, once per print
            self.state.on_trade(now, float(trade.price), float(trade.quantity), sign)
        fills = self.executor.on_trade(
            self.venue, float(trade.price), float(trade.quantity), sign, now, self.maker_fee_bps,
            event_ts=self._secs(trade.exchange_ts_ns), rpi=trade_is_rpi(trade),
        )
        return self._relay(fills)

    def on_book_update(self, book: CoreBook) -> tuple[tuple[CanonicalOrderRequest, ExecutionCallback], ...]:
        if self.driver_fed:
            return ()
        live = self.executor.live_orders(self.venue)
        if not live or not book.is_tradable:
            self._seen_size.clear()
            return ()
        now = self._secs(book.last_receive_ts_ns or 0)
        fills: list[Fill] = []
        for key in sorted({("bid" if o.side == SimSide.BID else "ask", o.price) for o in live}):
            side, price = key
            levels = book.bids if side == "bid" else book.asks
            size = float(levels.get(Decimal(repr(price)), Decimal("0")))
            if key in self._seen_size and abs(self._seen_size[key] - size) > _EPS:
                fills += self.executor.on_delta(self.venue, side, price, size, now, self.tick_size, self.maker_fee_bps)
            self._seen_size[key] = size
        if self.executor.config.opposite_cross_fills:
            fills += self.executor.on_opposite_cross(self.venue, self._mirror(book, now), now, self.maker_fee_bps)
        return self._relay(fills)

    # ---- the driver feeds the executor (the backtester loop's calls, in its order) ---------------------------------------------

    def _due_cancels(self, ets: float | None, now: float) -> tuple:
        """W12 item 2b: the held cancels whose effective time this venue event has reached (stamped after it, or at it under cancel-first ties), applied BEFORE the event; their answers as
        (request, callback) pairs for the resting-fill delivery. A cancel whose order has ended meanwhile (filled) is dropped: nothing is open to answer for."""
        pending = getattr(self, "pending_cancels", None)
        if not pending:
            return ()
        t = ets if ets is not None else now
        out = []
        for target, (request, effective) in list(pending.items()):
            if t > effective or (t == effective and not getattr(self, "market_first_ties", True)):
                del pending[target]
                if self._maker_id.get(target) is None or self.executor.orders.get(self._maker_id[target]) is None:
                    if target in getattr(self, "_race_cancels", ()):          # a raced cancel is answered, as a venue answers a cancel of an order that has ended
                        self._race_cancels.discard(target)
                        self._count_fault("fault:cancel_race:order_ended_first")
                        callbacks = (self._callback(request, ExecutionEventType.REJECTED, reason="cancel target is not open"),)
                        out.extend((request, cb) for cb in callbacks)
                    continue
                getattr(self, "_race_cancels", set()).discard(target)
                callbacks = self._cancel_own(request, at=effective)
                self._remember(callbacks)
                out.extend((request, cb) for cb in callbacks)
        return tuple(out)

    def feed_snapshot(self, view: SimBook, now: float, ets: float | None):
        held = self._due_cancels(ets, now)
        self.executor.mark_adverse(self.venue, view, now, self.tick_size)
        return held + self._relay(self.executor.on_snapshot(self.venue, view, now, self.tick_size, self.maker_fee_bps, event_ts=ets))

    def feed_delta(self, side: str, price: float, new_size: float, now: float, ets: float | None):
        held = self._due_cancels(ets, now)
        return held + self._relay(self.executor.on_delta(self.venue, side, price, new_size, now, self.tick_size, self.maker_fee_bps, event_ts=ets))

    def feed_trade(self, price: float, volume: float, sign: int, now: float, ets: float | None, rpi: bool = False):
        held = self._due_cancels(ets, now)
        if held:
            return held + self.feed_trade(price, volume, sign, now, ets, rpi)
        if self.own_take_rule == "provably_gone" and self.consume_liquidity:     # A2 option 2: a print THROUGH a price shows its original orders are gone; compared in the raw frame (A1)
            self.release_traded_through(Decimal(repr(price)) - self._impact_dp(), CoreSide.BUY if sign > 0 else CoreSide.SELL)
        return self._relay(self.executor.on_trade(self.venue, price, volume, sign, now, self.maker_fee_bps, event_ts=ets, rpi=rpi))

    def feed_cross(self, view: SimBook, now: float, ets: float | None):
        if not self.executor.config.opposite_cross_fills:
            return ()
        return self._relay(self.executor.on_opposite_cross(self.venue, view, now, self.maker_fee_bps, event_ts=ets))

    # ---- fills -> reports -----------------------------------------------------------------------------------------------------

    def _relay(self, fills: list[Fill]) -> tuple[tuple[CanonicalOrderRequest, ExecutionCallback], ...]:
        out = []
        for fill in fills:
            request = self._order.get(fill.order_id)
            if request is None or fill.qty <= 0:
                continue
            self.fills_by_source[fill.cause or "unknown"] = self.fills_by_source.get(fill.cause or "unknown", 0) + 1
            if self.observer is not None:
                self.observer.fill(self, request, fill)
            filled, notional = self._cum[request.order_id]
            filled, notional = filled + fill.qty, notional + fill.qty * fill.price
            self._cum[request.order_id] = (filled, notional)
            if self.executor.config.fill_lot_floor:                                   # user 7 Dec: whole lots summed exactly; the report and the end are judged on that sum
                exact = self._cum_exact[request.order_id] = self._cum_exact.get(request.order_id, Decimal(0)) + self._decimal(fill.qty)
                complete = exact >= request.quantity
                cumulative = request.quantity if complete else exact
            else:
                complete = filled >= float(request.quantity) - _EPS
                cumulative = request.quantity if complete else self._decimal(filled)
            callback = self._callback(
                request, ExecutionEventType.FILLED if complete else ExecutionEventType.PARTIAL, filled=cumulative,
                last_fill=self._decimal(fill.qty), average_price=self._decimal(notional / filled), liquidity="MAKER",
            )
            if complete:
                self._maker_id.pop(request.order_id, None)
                self.terminal_orders.add(request.order_id)
            self._remember((callback,))
            out.append((request, callback))
            fc = self._fault_config
            if fc is not None and fc.duplicate_report_prob and self._fault_draw(f"{request.order_id}:{cumulative}", "duplicate") < fc.duplicate_report_prob:
                self._count_fault("fault:duplicate_report")          # 8 Dec (fault duplicate_report): the same fill report again
                out.append((request, callback))
        return tuple(out)

    def _duplicated(self, order_id: str, callbacks: tuple) -> tuple:
        """8 Dec (fault duplicate_report): a taker order's fill report delivered twice (the last fill report, identical), drawn once per order."""
        fc = self._fault_config
        if fc is None or not fc.duplicate_report_prob or not callbacks:
            return callbacks
        fills = [cb for cb in callbacks if cb.event_type in (ExecutionEventType.FILLED, ExecutionEventType.PARTIAL)]
        if fills and self._fault_draw(order_id, "duplicate") < fc.duplicate_report_prob:
            self._count_fault("fault:duplicate_report")
            return (*callbacks, fills[-1])
        return callbacks


_NS_PER_S = 1_000_000_000


def shift_tag(dp: float) -> str:
    """A5: the market-data version a shifted core book carries in its last_event_id (the overlay's shift in price units)."""
    return f"|shift{round(dp, 12)!r}"


def shifted_event(event: MarketEvent, dp: float) -> MarketEvent:
    """A5: a book event with every price moved by `dp` (price units) and the shift in its id; the event itself when there is no shift."""
    if not dp:
        return event
    d = Decimal(repr(round(dp, 12)))
    return dataclasses.replace(event, event_id=event.event_id + shift_tag(dp), bids=tuple(Level(l.price + d, l.quantity) for l in event.bids),
                               asks=tuple(Level(l.price + d, l.quantity) for l in event.asks))


def reprice_core_book(core: CoreBook, raw: CoreBook, dp: float) -> None:
    """A5: a change of shift re-prices the core book from its raw copy (raw + dp). No event is applied, so no snapshot or resync is counted and no withheld take is released; the id records the shift."""
    d = Decimal(repr(round(dp, 12)))
    core.bids = {p + d: q for p, q in raw.bids.items()}
    core.asks = {p + d: q for p, q in raw.asks.items()}
    core.last_event_id = (raw.last_event_id or "") + shift_tag(dp)


class SimulatedVenueFeeder:
    """Phase D, D7a: the per-event feeding of the venue simulator, shared by replay and paper (moved here from the replay driver; the core never imports `new_backtest`).

    For every market event it does what the backtester's event loop does, in its order: first a book whose resync wait is over is resynced and the OMS timers and in-flight arrivals up to the event time
    run (an order sent at t - latency never sees an event received at t), then the core book applies the event (replay) or already has (live, `apply_core=False`), the persistent float VIEW book and
    the venue state read it, the maker executor is fed through the venue's adapter (a snapshot, or each level of the message, then the opposite-cross check), the fills it produces reach the router at the
    time the strategy would learn of them, and last the core session runs its gates, strategy and dispatch. A print goes to the view book, the venue state and the executor in the same way.

    `views` and `states` are keyed by the data source's venue name, `adapters` by the core venue name, `names` maps the first to the second; `ets_of(exchange_ts_ns)` gives the event's host-clock time
    (None until the clock has a sample); `delta_uses_book_size` is the profile's depth-size rule (the executor gets the level's new size, read back from the view book)."""

    def __init__(self, session, names: dict[str, str], views: dict, states: dict, adapters: dict, *, ets_of, delta_uses_book_size: bool = True, price_shift_of=None,
                 seed_view_from_core: bool = True, mark_from_mid: bool = False, exchange_mark_venues: set | None = None, mark_ticks: dict | None = None) -> None:
        """Order 30 Nov, A4: the replay's book events come through `on_book` too (until then `SessionReplay._book` was an inline copy). Its three differences are options here:
        - `price_shift_of(feed_venue, now_s, ets) -> float`: Level 3, the price shift the venue's feed carries (called after the core book applies the event, before the view reads it; it may re-seed
          the view and feed the executor itself). None = no shift: every view price is exactly the event's.
        - `seed_view_from_core`: a delta reaching a view that is not ready seeds the view from the core book once that is valid (a live feed can start with a REST snapshot that never reached us as an
          event). True for paper; the replay passes its own setting.
        - `mark_from_mid` (replay only, off unless asked): after the session has run, the last valid mid of the venue's core book becomes its mark, at most every 100 ms, for a venue with no exchange mark
          (`exchange_mark_venues`, filled by the caller from the recorded derivatives stream); counted in `mark_ticks["MARK_FROM_MID"]`. The core's own rule (fail closed on a missing mark) is unchanged."""
        self.session, self.names, self.views, self.states, self.adapters = session, names, views, states, adapters
        self._feed_name = {core: feed for feed, core in names.items()}
        self.ets_of = ets_of
        self.delta_uses_book_size = delta_uses_book_size
        self.price_shift_of = price_shift_of
        self.seed_view_from_core = seed_view_from_core
        self.mark_from_mid = mark_from_mid
        self.exchange_mark_venues = exchange_mark_venues if exchange_mark_venues is not None else set()
        self.mark_ticks = mark_ticks if mark_ticks is not None else {"MARK_FROM_MID": 0}
        self._last_synth_mark_ns: dict[str, int] = {}
        self.views_seeded_from_core = 0                                   # observation only: how often the not-ready seeding fired (never written by the feeder)
        self.raw_books: dict | None = None                                # A5 (impact.one_market_state): raw copies of the core books; the core books then get each event moved by the shift

    def _deliver(self, adapter, produced, now_ns: int, exchange_ts_ns: int) -> None:
        if produced:
            self.session.router._deliver_resting_fills(adapter.venue, produced, now_ns, exchange_ts_ns=exchange_ts_ns)

    def on_book(self, event: MarketEvent, *, apply_core: bool = True, gate_allowed: bool | None = None):
        session, now = self.session, event.receive_ts_ns
        now_s = now / _NS_PER_S
        session.resync_if_due(now)
        market_first = getattr(self, "market_first_ties", False)           # W12 item 2c (switch session_equal_time_policy, OFF): the timers due AT the event's time run after the venue has it
        session.oms.advance_time(now - 1 if market_first else now, session.books)
        if getattr(getattr(session.router, "latency_model", None), "host", None) is not None:                                               # 12 Dec C5 (timing.host_queue): after the reports due before it, before those due at its own time under market_first
            session.router.latency_model.host_message("book", now, f"book:{event.venue}")
        fv = self._feed_name[event.venue]
        view, state, adapter, ets = self.views[fv], self.states[fv], self.adapters.get(event.venue), self.ets_of(event.exchange_ts_ns)
        if self.raw_books is not None and apply_core:                     # A5: the shift first (it may re-price the core book), then the raw copy and the core book (raw + shift) apply the event
            dp = self.price_shift_of(fv, now_s, ets) if self.price_shift_of is not None else 0.0
            self.raw_books[(event.venue, event.instrument_id)].apply(event)
            session.books[(event.venue, event.instrument_id)].apply(shifted_event(event, dp))
        else:
            if apply_core:
                session.books[(event.venue, event.instrument_id)].apply(event)
            dp = self.price_shift_of(fv, now_s, ets) if self.price_shift_of is not None else 0.0      # Level 3 (only through an explicit --impact since Part D, 1 Dec): 0.0 = every price below is exactly the event's
        if adapter is not None and getattr(adapter, "own_take_refresh", "on_read") == "on_book_event":     # the A2 refresh gap (owner 2 Dec, OFF): re-check our withheld takes on this event, on the book the adapter walks
            key = (event.venue, event.instrument_id)
            adapter.refresh_on_book((self.raw_books or {}).get(key) or session.books[key])
        shift = (lambda price: float(price)) if not dp else (lambda price: round(float(price) + dp, 8))
        px = lambda l: shift(l.price)                                                             # noqa: E731
        produced: list = []
        if event.event_type == EventType.BOOK_SNAPSHOT:
            bids, asks = [[px(l), float(l.quantity)] for l in event.bids], [[px(l), float(l.quantity)] for l in event.asks]
            if bids and asks:
                view.apply_snapshot(bids, asks, now_s)
                state.on_book(view, now_s)
                if adapter is not None:
                    produced += adapter.feed_snapshot(view, now_s, ets)
        else:
            if not view.ready and self.seed_view_from_core:               # a live feed can start with a REST snapshot that never reached us as an event: the view is seeded from the core book once it is valid
                core = session.books[(event.venue, event.instrument_id)]
                if core.state.value == "VALID" and core.bids and core.asks:
                    view.apply_snapshot([[shift(p), float(q)] for p, q in core.bids.items()], [[shift(p), float(q)] for p, q in core.asks.items()], now_s)
                    self.views_seeded_from_core += 1
            levels = [("bid", px(l), float(l.quantity)) for l in event.bids] + [("ask", px(l), float(l.quantity)) for l in event.asks]
            for side, price, size in levels:
                view.apply_delta(side, price, size, "modify", now_s)
            view.end_message()
            state.on_book(view, now_s)
            if adapter is not None:
                for side, price, size in levels:
                    produced += adapter.feed_delta(side, price, view.level_size(side, price) if self.delta_uses_book_size else size, now_s, ets)
        if adapter is not None:                                   # (c), owner 17 Nov: a venue with no simulated adapter (a real-order session) gets the view and state update only
            if getattr(adapter, "_fault_config", None) is not None and view.ready:          # coordinator 4 Dec: the fast-move rule's mids (kept only when the rule is configured)
                adapter.observe_mid(now_s, view.mid)
            produced += adapter.feed_cross(view, now_s, ets)
            self._deliver(adapter, produced, now, event.exchange_ts_ns)
        if market_first:
            session.oms.advance_time(now, session.books)
        out = session.on_event(event, apply_book=False, **({} if gate_allowed is None else {"gate_allowed": gate_allowed}))
        if self.mark_from_mid:
            self._synth_mark(event)
        return out

    def _synth_mark(self, event: MarketEvent) -> None:
        """MARK_FROM_MID (replay only, off unless asked): the last valid mid of the venue's core book as its mark, for a venue with no exchange mark, at most every 100 ms."""
        if event.venue in self.exchange_mark_venues:
            return
        key = (event.venue, event.instrument_id)
        book = self.session.books[key]
        now = event.receive_ts_ns
        if book.state.value != "VALID" or not book.bids or not book.asks or now - self._last_synth_mark_ns.get(event.venue, -10**18) < 100_000_000:
            return
        self._last_synth_mark_ns[event.venue] = now
        self.session.exchange_marks[key] = (now, (book.best_bid + book.best_ask) / 2)
        self.mark_ticks["MARK_FROM_MID"] = self.mark_ticks.get("MARK_FROM_MID", 0) + 1

    def on_trade(self, trade: TradeEvent) -> bool:
        """False when the print is unusable (non-positive price or size) and nothing was done."""
        session, now = self.session, trade.receive_ts_ns
        now_s = now / _NS_PER_S
        price, volume = float(trade.price), float(trade.quantity)
        if price <= 0 or volume <= 0:
            return False
        market_first = getattr(self, "market_first_ties", False)           # W12 item 2c (OFF): as for a book event
        session.oms.advance_time(now - 1 if market_first else now, session.books)
        if getattr(getattr(session.router, "latency_model", None), "host", None) is not None:          # 12 Dec C5: as in on_book
            session.router.latency_model.host_message("trade", now, f"trade:{trade.venue}")
        session.note_venue_message(trade.venue, now)                      # a print proves the feed alive: its books' age runs from it (owner 8 Nov, Q-G1)
        if getattr(session, "feed_health", None) is not None:             # W1: the trade stream's rate and delay (observation; its silence is not a fault)
            session.feed_health_trade(trade, now)
        if getattr(session, "_sor_parent_state", ""):                     # SOR parent (owner 5 Dec): the session's own print count, the same call as session.on_trade
            session.sor_note_trade(trade, now)
        sign = 1 if trade.aggressor_side == "BUY" else -1
        fv = self._feed_name[trade.venue]
        view, state, adapter, ets = self.views[fv], self.states[fv], self.adapters.get(trade.venue), self.ets_of(trade.exchange_ts_ns)
        view.on_trade(price, volume, sign, now_s)
        state.on_trade(now_s, price, volume, sign)
        if adapter is not None:                                   # (c): no simulated venue, no simulated fill: a fill can only come from the real venue's own report
            produced = list(adapter.feed_trade(price, volume, sign, now_s, ets, rpi=trade_is_rpi(trade, getattr(self, "rpi_any_case", False)))) + list(adapter.feed_cross(view, now_s, ets))
            self._deliver(adapter, produced, now, trade.exchange_ts_ns)
        if market_first:
            session.oms.advance_time(now, session.books)
        return True


class NullOrderEventSink:
    """The maker executor writes one record per completed order to its fill model's sink (research training data). Paper trading needs none of it and never trains on simulator fills: a sink that keeps nothing."""

    def record_order_event(self, *args, **kwargs) -> None:
        return None


def withheld_in_frame(adapter, book, side, dp: Decimal = Decimal(0)) -> dict:
    """OWN-1 (owner 2 Dec): the adapter's withheld takes on `book` (adapter.withheld, pure) for `side` (a CoreSide, or "bid" / "ask": the side of the BOOK), moved by `dp` into the frame of the
    book that reads them (the takes are kept in the raw frame, A1; a shifted view or core book adds the Level-3 shift)."""
    if isinstance(side, str):
        side = CoreSide.BUY if side.startswith("a") else CoreSide.SELL
    return {price + dp: qty for price, qty in adapter.withheld(book, side).items()}


def own_take_decision_books(adapters: dict, core_books: dict, instrument_id: str, ticks: dict, *, walk_book_of=None, dp_of=None, stats: dict | None = None):
    """OWN-1 (owner 2 Dec; paper wiring owner 5 Dec): the ONE provider of the decisions' net books, for the replay and for paper on the simulated venue. Returns (net_views, net_core):
      net_views(views, name_of) -> {key: NetView}   the strategy's books for ONE decision, net of the adapters' withheld takes (`name_of(key)` gives the adapter / core-book venue name);
      net_core(book) -> NetBook | book                 the OMS's hedge cap and residual unwind book; a venue with no adapter here keeps the public book.
    `adapters` {venue: an adapter with withheld()} (a real venue adapter has none: leave it out); `core_books` {(venue, instrument_id): core book}; `ticks` {venue: tick}. `walk_book_of(venue)` is
    the book the adapter walks (default the core book; the raw copy under A5); `dp_of(venue, frame)` the Level-3 shift of `frame` "view" or "core" (default 0). Each query is cached on the adapter's take
    version and the walk book's state. `stats` (observation only): decisions, decisions_nonzero (a decision where some venue withholds something on a side), queries, cache_hits."""
    from ..orderbook import NetBook
    from .order_book import NetView
    st = stats if stats is not None else {}
    for k in ("decisions", "decisions_nonzero", "queries", "cache_hits"):
        st.setdefault(k, 0)
    cache: dict = {}

    def walk_book(name):
        return walk_book_of(name) if walk_book_of is not None else core_books[(name, instrument_id)]

    def dp(name, frame):
        return dp_of(name, frame) if dp_of is not None else Decimal(0)

    def withheld(name, side, shift) -> dict:
        wb, adapter = walk_book(name), adapters[name]
        side_key = side if isinstance(side, str) else ("ask" if side == CoreSide.BUY else "bid")
        ck = (adapter._take_version, wb.sequence, getattr(wb, "last_event_id", None), wb.stats.snapshots, wb.stats.resyncs, len(wb.bids), len(wb.asks))
        hit = cache.get((name, side_key, shift))
        st["queries"] += 1
        if hit is not None and hit[0] == ck:
            st["cache_hits"] += 1
            return hit[1]
        out = withheld_in_frame(adapter, wb, side, shift)
        cache[(name, side_key, shift)] = (ck, out)
        return out

    def net_views(views: dict, name_of) -> dict:
        out = {}
        nonzero = False
        for key, view in views.items():
            name = name_of(key)
            if name not in adapters:
                out[key] = view
                continue
            shift = dp(name, "view")
            nonzero = nonzero or bool(withheld(name, "bid", shift)) or bool(withheld(name, "ask", shift))
            out[key] = NetView(view, (lambda side, name=name, shift=shift: withheld(name, side, shift)), float(ticks[name]))
        st["decisions"] += 1
        st["decisions_nonzero"] += int(nonzero)
        return out

    def net_core(book):
        name = book.venue
        if name not in adapters:
            return book
        shift = dp(name, "core")
        return NetBook(book, lambda side: withheld(name, side, shift))

    return net_views, net_core


def build_live_views(session_cfg) -> tuple[dict, dict]:
    """(c), owner 17 Nov: the strategy's view books and venue states, one per venue: a persistent float view book (`SimBook`, absolute deltas, no tape repair, message-atomic) and a `VenueState`.
    The ONE builder of these objects: the simulated venue (`build_queue_simulation`) and a real-order session (views fed from the live feed, no simulated venue) both use it, so they cannot drift."""
    pair = session_cfg.instrument_id
    views = {venue: SimBook(venue, pair, delta_semantics="absolute", tape_repair=False, message_atomic=True) for venue in session_cfg.venues}       # tape repair off: a public print never edits the view book
    from .venue_state import VenueStateConfig
    dq = bool(getattr(session_cfg, "depth_quality", False))                 # Part 3 item 2 (owner 2 Dec): the core config's venue_state.depth_quality; off = today's VenueState, unchanged
    block = {**dict(getattr(session_cfg, "venue_state", None) or {}), **({"depth_quality": True} if dq else {})}
    states = {}
    for venue in session_cfg.venues:
        # live-path gap (owner 5 Dec, "close it"): the tracker the replay builds: VenueStateConfig from the profile's whole venue_state block, and the venue's own instrument tick for the
        # thin-tick run rule (the replay's set_tick; without it only the jump rule and the absolute level-size rule find a gap)
        st = VenueState(venue, VenueStateConfig(**block)) if block else VenueState(venue)
        if dq:
            st.set_tick(float(session_cfg.instruments.get(venue, session_cfg.instrument_id).tick_size))
        states[venue] = st
    return views, states


def build_queue_simulation(session_cfg, maker: dict | None = None):
    """Phase D, D7b: the venue simulator for a paper session, from the session's own config: one shared `MakerExecutor` (queue v2) behind one `QueueAwareVenueAdapter` per venue, persistent float view
    books and venue states, and nothing else. Returns (adapters, views, states, executor); the caller builds the `TradingSession` with `adapters` and a `SimulatedVenueFeeder` over the rest.
    `maker` overrides `MakerConfig` fields; `fill_evidence` is always a trade-confirm mode (a fill needs a real trade)."""
    from ..fees import Liquidity
    from .fill_engine import MakerConfig

    settings = {"fill_evidence": "trade_confirm", **(maker or {})}
    executor = MakerExecutor(NullOrderEventSink(), MakerConfig(**settings))
    pair = session_cfg.instrument_id
    adapters = {}
    views, states = build_live_views(session_cfg)
    for venue in session_cfg.venues:
        spec = session_cfg.instruments.get(venue, session_cfg.instrument_id)
        adapters[venue] = QueueAwareVenueAdapter(
            venue, executor, tick_size=float(spec.tick_size), maker_fee_bps=float(session_cfg.instruments.fee_bps(venue, session_cfg.instrument_id, Liquidity.MAKER)), pair=pair,
            state=states[venue], view_book=(lambda v=venue: views[v]), driver_fed=True,
        )
        adapters[venue].lot_size = float(spec.quantity_step)               # user 7 Dec: as the replay sets it (read by the refill walk and maker.fill_lot_floor), so paper floors alike
    return adapters, views, states, executor
