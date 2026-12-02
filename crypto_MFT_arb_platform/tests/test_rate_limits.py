"""EMS02: venue rate limits by scope, with capacity kept for cancels."""

from dataclasses import replace
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest

from crypto_stat_arb.capabilities import RateLimit, scoped_rate_limiter
from crypto_stat_arb.config import load_config
from crypto_stat_arb.execution import (
    CanonicalOrderRequest, OrderAction, OrderType, RateLimitPolicy, StrategyDirectedRouter, TimeInForce,
    VenueRouteStatus,
)
from crypto_stat_arb.models import Side
from crypto_stat_arb.rate_limits import CANCEL, NEW_RISK, RISK_REDUCING, ScopedRateLimiter
from crypto_stat_arb.session import ExecutionMode, TradingSession
from test_execution import book, instruments
from test_execution_realism import fixed_model

ROOT = Path(__file__).parents[1]
S = 1_000_000_000


def limiter(limit=10, interval=1.0, **reserves):
    """One Bybit IP bucket of ``limit`` per ``interval`` (owner 12 Nov: new quotes 0.8 of the window and at least 2 requests left free; hedges, unwinds, flattens and cancels the whole window)."""
    return ScopedRateLimiter({("BYBIT", "SPOT"): [RateLimit("IP", "HTTP", limit, interval, "requests", "DOCUMENTED")]},
                             **reserves)


def fill(lim, action, n, ts=0):
    for _ in range(n):
        lim.charge("BYBIT", "SPOT", action, ts)


def cancel_request(venue="BYBIT", ts=100, order_id="o-1"):
    return CanonicalOrderRequest.create(
        action=OrderAction.CANCEL, order_id=order_id, target_order_id=order_id, parent_opportunity_id="op",
        parent_order_id="p", instrument_id="BTC-USDT-SPOT", venue=venue, side=Side.BUY,
        price=Decimal("59000.00"), quantity=Decimal("0.010"), order_type=OrderType.LIMIT,
        time_in_force=TimeInForce.GTC, created_ts_ns=ts)


class TierTests(unittest.TestCase):
    def test_new_risk_stops_first_then_risk_reducing_then_cancels(self):
        lim = limiter()
        fill(lim, "SUBMIT", 7)
        self.assertTrue(lim.check("BYBIT", "SPOT", "SUBMIT", NEW_RISK, 0).admitted)      # the 8th request is still inside the quote share (8 of 10)
        fill(lim, "SUBMIT", 1)                                       # 8 used: 10 x 0.8, the new-quote share
        self.assertFalse(lim.check("BYBIT", "SPOT", "SUBMIT", NEW_RISK, 0).admitted)
        self.assertTrue(lim.check("BYBIT", "SPOT", "SUBMIT", RISK_REDUCING, 0).admitted)
        fill(lim, "SUBMIT", 1)                                       # 9 used: a hedge still has the whole window
        self.assertTrue(lim.check("BYBIT", "SPOT", "SUBMIT", RISK_REDUCING, 0).admitted)
        self.assertTrue(lim.check("BYBIT", "SPOT", "CANCEL", CANCEL, 0).admitted)
        fill(lim, "CANCEL", 1)                                       # full capacity
        decision = lim.check("BYBIT", "SPOT", "CANCEL", CANCEL, 0)
        self.assertFalse(decision.admitted)                          # nothing exceeds the venue limit
        self.assertEqual((decision.binding.name, decision.binding.status), ("HTTP", "DOCUMENTED"))

    def test_the_window_slides_and_next_free_is_exact(self):
        lim = limiter()
        fill(lim, "SUBMIT", 4, ts=0)
        fill(lim, "SUBMIT", 4, ts=S // 2)
        decision = lim.check("BYBIT", "SPOT", "SUBMIT", NEW_RISK, S // 2)
        self.assertEqual(decision.next_free_ns, S)                  # the first four expire at t = 1 s
        self.assertTrue(lim.check("BYBIT", "SPOT", "SUBMIT", NEW_RISK, S).admitted)

    def test_the_quote_share_and_the_free_requests_are_validated(self):
        with self.assertRaises(ValueError):
            limiter(quote_share=0.0)
        with self.assertRaises(ValueError):
            limiter(quote_min_free=-1)

    def test_a_new_quote_always_leaves_two_requests_free_even_in_a_tight_window(self):
        lim = limiter(limit=6)                                       # a tight limit: 80% of 6 is 4, but two must stay free, so a quote may be the 4th request at most
        fill(lim, "SUBMIT", 3)
        self.assertTrue(lim.check("BYBIT", "SPOT", "SUBMIT", NEW_RISK, 0).admitted)
        fill(lim, "SUBMIT", 1)
        self.assertFalse(lim.check("BYBIT", "SPOT", "SUBMIT", NEW_RISK, 0).admitted)          # 4 used: a 5th would leave 1 free
        self.assertTrue(lim.check("BYBIT", "SPOT", "SUBMIT", RISK_REDUCING, 0).admitted)      # a hedge and a cancel still fit
        self.assertTrue(lim.check("BYBIT", "SPOT", "CANCEL", CANCEL, 0).admitted)


class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.lim = scoped_rate_limiter({"BYBIT": "SPOT", "BINANCE": "SPOT"})

    def test_each_scope_binds_on_its_own(self):
        # Bybit create endpoint: 20/s (assumed); 16 new orders fill the new-quote share (0.8).
        fill(self.lim, "SUBMIT", 16)
        decision = self.lim.check("BYBIT", "SPOT", "SUBMIT", NEW_RISK, 0)
        self.assertEqual((decision.admitted, decision.binding.name), (False, "/v5/order/create"))
        self.assertTrue(self.lim.check("BYBIT", "SPOT", "CANCEL", CANCEL, 0).admitted)   # own endpoint
        # Binance account order count (100 / 10 s, assumed) binds before its IP weight.
        for _ in range(80):
            self.lim.charge("BINANCE", "SPOT", "SUBMIT", 0)
        binding = self.lim.check("BINANCE", "SPOT", "SUBMIT", NEW_RISK, 0).binding
        self.assertEqual((binding.scope, binding.name), ("ACCOUNT", "ORDERS"))
        for _ in range(20):                                          # the order count is now full
            self.lim.charge("BINANCE", "SPOT", "SUBMIT", 0)
        self.assertTrue(self.lim.check("BINANCE", "SPOT", "CANCEL", CANCEL, 0).admitted)   # cancels skip ORDERS

    def test_bybit_ip_is_shared_by_spot_and_linear(self):
        both = scoped_rate_limiter({"BYBIT": "SPOT"})
        both_linear = scoped_rate_limiter({"BYBIT": "PERP"})
        self.assertEqual({k for k in both.buckets if k[0] == "IP"}, {k for k in both_linear.buckets if k[0] == "IP"})

    def test_queries_spend_ip_weight(self):
        before = self.lim.buckets[("IP", "BINANCE", "api.binance.com", "REQUEST_WEIGHT", "60")].used
        self.lim.charge("BINANCE", "SPOT", "QUERY", 0)
        self.assertEqual(self.lim.buckets[("IP", "BINANCE", "api.binance.com", "REQUEST_WEIGHT", "60")].used,
                         before + 4)                                 # GET /api/v3/order weight (assumed)


class RouterTests(unittest.TestCase):
    def router(self, *, latency=False, policy=RateLimitPolicy.REJECT):
        router = StrategyDirectedRouter(instruments(), latency_model=fixed_model() if latency else None,
                                        route_status={v: VenueRouteStatus(rate_limit_policy=policy)
                                                      for v in ("BINANCE", "BYBIT")})
        router.scoped_limits = limiter(limit=10)
        return router

    def instruction(self, **overrides):
        from test_execution import ExecutionApiTests
        return ExecutionApiTests.routing_instruction(eligible_venues=("BYBIT",), route_priority=("BYBIT",),
                                                     **overrides)

    def test_new_risk_at_its_share_is_refused_and_charges_nothing(self):
        router = self.router()
        fill(router.scoped_limits, "SUBMIT", 8)
        result = router.route_controlled(self.instruction(), {("BYBIT", "BTC-USDT-SPOT"): book("BYBIT")})
        self.assertIsNone(result.selected_venue)
        self.assertIn("scoped_rate_limited", result.checks[0].reasons)
        self.assertEqual(router.scoped_limits.buckets[next(iter(router.scoped_limits.buckets))].used, 8)
        self.assertEqual(router.scoped_limits.throttled["DOCUMENTED"], 1)
        traced = [r for r in router.trace if r["record_type"] == "SCOPED_RATE_LIMITED"]
        self.assertEqual(traced[0]["limit_status"], "DOCUMENTED")

    def test_a_risk_reducing_order_still_routes_and_is_charged(self):
        router = self.router()
        fill(router.scoped_limits, "SUBMIT", 8)
        result = router.route_controlled(self.instruction(risk_reducing=True),
                                         {("BYBIT", "BTC-USDT-SPOT"): book("BYBIT")})
        self.assertEqual(result.selected_venue, "BYBIT")
        self.assertEqual(router.scoped_limits.buckets[next(iter(router.scoped_limits.buckets))].used, 9)

    def test_a_risk_reducing_order_at_a_full_window_is_queued_with_priority_never_refused(self):
        """Owner 12 Nov (the 2f finding): our own limiter never refuses a hedge, an unwind or a flatten; with the window full it waits for room (release when the window slides), under ANY venue policy."""
        for policy in (RateLimitPolicy.REJECT, RateLimitPolicy.QUEUE):
            router = self.router(policy=policy)
            fill(router.scoped_limits, "SUBMIT", 10, ts=0)
            result = router.route_controlled(self.instruction(risk_reducing=True, created_ts_ns=100), {("BYBIT", "BTC-USDT-SPOT"): book("BYBIT")})
            self.assertEqual(result.selected_venue, "BYBIT", policy)             # accepted by the router, not refused
            self.assertEqual(result.release_ts_ns, S, policy)                    # and sent when the first requests expire
            self.assertEqual(result.throttle_action.value, "QUEUE", policy)

    def test_a_new_quote_that_does_not_fit_its_share_is_skipped_not_queued_even_under_a_queue_policy(self):
        router = self.router(policy=RateLimitPolicy.QUEUE)
        fill(router.scoped_limits, "SUBMIT", 8, ts=0)
        result = router.route_controlled(self.instruction(created_ts_ns=100),
                                         {("BYBIT", "BTC-USDT-SPOT"): book("BYBIT")})
        self.assertIsNone(result.selected_venue)                    # owner 12 Nov: a quote beyond its share is refused and skipped: nothing is queued
        self.assertIsNone(result.release_ts_ns)
        self.assertEqual(len(router._pending), 0)

    def test_quote_has_room_is_read_only_and_follows_the_share(self):
        router = self.router()
        self.assertTrue(router.quote_has_room("BYBIT", "BTC-USDT-SPOT", 0))
        fill(router.scoped_limits, "SUBMIT", 8, ts=0)
        self.assertFalse(router.quote_has_room("BYBIT", "BTC-USDT-SPOT", 100))
        self.assertEqual(router.scoped_limits.buckets[next(iter(router.scoped_limits.buckets))].used, 8)     # asking charges nothing
        self.assertTrue(router.quote_has_room("BYBIT", "BTC-USDT-SPOT", S + 1))                              # the window slid

    def test_a_cancel_waits_for_room_with_latency_and_is_never_refused(self):
        router = self.router(latency=True)
        fill(router.scoped_limits, "SUBMIT", 10, ts=0)              # full: even cancels have no room
        self.assertEqual(router.route(cancel_request(ts=100)), ())
        self.assertEqual(router.scoped_limits.cancels_delayed, 1)
        delayed = [r for r in router.trace if r["record_type"] == "SCOPED_RATE_LIMIT_DELAYED"]
        self.assertEqual((delayed[0]["action"], delayed[0]["next_free_ts_ns"]), ("CANCEL", S))
        in_flight = [p for p in router._pending if p.request.action == OrderAction.CANCEL]
        self.assertEqual(in_flight[0].release_ts_ns, S + 10_000_000)   # sent at 1 s, plus 10 ms cancel latency

    def test_a_cancel_without_latency_is_sent_and_flagged(self):
        router = self.router()
        fill(router.scoped_limits, "SUBMIT", 10, ts=0)
        router.route(cancel_request(ts=100))
        self.assertEqual(router.scoped_limits.over_limit_sent, 1)
        self.assertTrue(any(r["record_type"] == "SCOPED_RATE_LIMIT_EXCEEDED" for r in router.trace))
        self.assertTrue(any(r["record_type"] == "ORDER_REQUEST" for r in router.trace))   # it was sent

    def test_the_snapshot_reports_the_binding_bucket(self):
        router = self.router()
        fill(router.scoped_limits, "SUBMIT", 5)
        self.assertEqual(router.rate_limit_snapshot()["scoped"]["max_utilization"], 0.5)


class SessionTests(unittest.TestCase):
    def config_with(self, settings):
        raw = json.loads((ROOT / "config/perp_research.json").read_text())
        raw.setdefault("oms", {})["rate_limits"] = settings
        directory = tempfile.mkdtemp()
        path = Path(directory) / "config.json"
        path.write_text(json.dumps(raw))
        return load_config(path)[0]

    def test_sessions_use_the_matrix_limits_by_default(self):
        cfg, _ = load_config(ROOT / "config/perp_research.json")
        limits = TradingSession(cfg, execution_mode=ExecutionMode.INTERNAL_SIMULATION).router.scoped_limits
        self.assertEqual({b.status for b in limits.buckets.values() if b.scope == "IP" and b.key[1] == "BYBIT"},
                         {"DOCUMENTED"})
        self.assertEqual((limits.quote_share, limits.quote_min_free), (0.8, 2))

    def test_config_keys_set_the_quote_share_or_turn_it_off(self):
        cfg = self.config_with({"quote_share": 0.6, "quote_min_free": 3})
        limits = TradingSession(cfg, execution_mode=ExecutionMode.INTERNAL_SIMULATION).router.scoped_limits
        self.assertEqual((limits.quote_share, limits.quote_min_free), (0.6, 3))
        off = self.config_with({"enabled": False})
        self.assertIsNone(TradingSession(off, execution_mode=ExecutionMode.INTERNAL_SIMULATION).router.scoped_limits)



class PollingTierTests(unittest.TestCase):
    """15 Oct gap order A2 (EMS02, 3 Dec): polling (instrument status, server clock) is the LOWEST tier and never uses capacity kept for quotes, hedges or cancels."""

    def test_polling_gets_less_than_new_quotes_and_leaves_more_free(self):
        from crypto_stat_arb.rate_limits import POLL, POLLING
        lim = limiter(10, 1.0)                                               # quotes: 8 and 2 free; polls: 5 and 4 free (defaults)
        self.assertTrue(lim.admit_batch("BYBIT", "SPOT", POLL, POLLING, 0, 5))
        self.assertFalse(lim.admit_batch("BYBIT", "SPOT", POLL, POLLING, 0, 1))        # the sixth poll: refused
        self.assertTrue(lim.check("BYBIT", "SPOT", "SUBMIT", NEW_RISK, 0).admitted)    # a new quote still fits (up to 8)
        fill(lim, "SUBMIT", 3)                                               # 8 used: quotes at their share
        self.assertTrue(lim.check("BYBIT", "SPOT", "SUBMIT", RISK_REDUCING, 0).admitted)
        self.assertTrue(lim.check("BYBIT", "SPOT", "CANCEL", CANCEL, 0).admitted)
        self.assertEqual(lim.polls_throttled, 1)

    def test_a_batch_is_all_or_nothing(self):
        from crypto_stat_arb.rate_limits import POLL, POLLING
        lim = limiter(10, 1.0)
        fill(lim, "SUBMIT", 2)                                               # 2 used: a poll batch fits only 3 more
        bucket = next(iter(lim.buckets.values()))
        self.assertFalse(lim.admit_batch("BYBIT", "SPOT", POLL, POLLING, 0, 5))        # a clock probe needs five
        self.assertEqual(bucket.used, 2)                                     # nothing charged by the refusal
        self.assertTrue(lim.admit_batch("BYBIT", "SPOT", POLL, POLLING, 0, 3))
        self.assertEqual(bucket.used, 5)

    def test_polling_cannot_be_configured_above_new_quotes(self):
        rows = {("BYBIT", "SPOT"): [RateLimit("IP", "HTTP", 10, 1.0, "requests", "DOCUMENTED")]}
        for kw in ({"poll_share": 0.9}, {"poll_min_free": 1}, {"poll_share": 0.0}):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                ScopedRateLimiter(rows, **kw)

    def test_the_router_admits_every_poll_without_scoped_limits_and_charges_with_them(self):
        router = StrategyDirectedRouter(instruments())
        self.assertTrue(router.admit_poll("BYBIT", "BTC-USDT-SPOT", 0, 5))
        router.scoped_limits = limiter(10, 1.0)
        self.assertTrue(router.admit_poll("BYBIT", "BTC-USDT-SPOT", 0, 5))
        self.assertFalse(router.admit_poll("BYBIT", "BTC-USDT-SPOT", 0, 1))
        self.assertEqual(router.scoped_limits.polls_throttled, 1)

    def test_the_paper_session_polls_as_before_unless_the_switch_is_on(self):
        from types import SimpleNamespace
        from crypto_stat_arb.paper_live import LivePaperSession
        rows = []
        router = StrategyDirectedRouter(instruments())
        router.scoped_limits = limiter(10, 1.0)
        fake = SimpleNamespace(session=SimpleNamespace(router=router), cfg=SimpleNamespace(rate_limits={}), _write_row=rows.append)
        wanted = {"BYBIT": ("BTC-USDT-SPOT", 5)}
        self.assertIsNone(LivePaperSession._admit_polls(fake, 0, wanted, "X"))                  # OFF: None = every poll is made, as before
        self.assertEqual(next(iter(router.scoped_limits.buckets.values())).used, 0)
        fake.cfg.rate_limits = {"poll_limited": True}
        self.assertEqual(LivePaperSession._admit_polls(fake, 0, wanted, "X"), {"BYBIT"})
        self.assertEqual(LivePaperSession._admit_polls(fake, 0, wanted, "X"), set())           # the window's polling share is spent
        self.assertEqual(rows, [{"record_type": "X", "ts_ns": 0, "venues": ["BYBIT"]}])

    def test_a_clock_probe_is_all_or_nothing_across_venues(self):
        """The review's case: one venue without room must not leave the other venue's probes charged for a probe that is not made."""
        from types import SimpleNamespace
        from crypto_stat_arb.paper_live import LivePaperSession
        rows = []
        router = StrategyDirectedRouter(instruments())
        router.scoped_limits = ScopedRateLimiter({("BYBIT", "SPOT"): [RateLimit("IP", "HTTP", 10, 1.0, "requests", "DOCUMENTED")],
                                                  ("BINANCE", "SPOT"): [RateLimit("IP", "REQUEST_WEIGHT", 10, 1.0, "weight", "DOCUMENTED")]})
        fill(router.scoped_limits, "SUBMIT", 2)                                        # Bybit: 2 used, so 5 more polls do not fit (0.5 share, 4 free)
        fake = SimpleNamespace(session=SimpleNamespace(router=router), cfg=SimpleNamespace(rate_limits={"poll_limited": True}), _write_row=rows.append)
        wanted = {"BYBIT": ("BTC-USDT-SPOT", 5), "BINANCE": ("BTC-USDT-SPOT", 5)}
        self.assertEqual(LivePaperSession._admit_polls(fake, 0, wanted, "CLOCK_PROBE_THROTTLED", all_or_nothing=True), set())
        used = {k[1]: b.used for k, b in router.scoped_limits.buckets.items()}
        self.assertEqual(used, {"BYBIT": 2, "BINANCE": 0})                             # nothing charged on Binance
        self.assertEqual(rows[0]["venues"], ["BINANCE", "BYBIT"])

    def test_a_throttled_clock_probe_retries_soon(self):
        from crypto_stat_arb.paper_live import LivePaperSession
        self.assertLess(LivePaperSession.CLOCK_PROBE_RETRY_SECONDS, LivePaperSession.CLOCK_PROBE_SECONDS)

    def test_the_config_accepts_the_poll_keys(self):
        from crypto_stat_arb.config_schema import validate_config_keys
        raw = json.loads((ROOT / "config" / "research.json").read_text())
        raw.setdefault("oms", {})["rate_limits"] = {"enabled": True, "poll_limited": True, "poll_share": 0.4, "poll_min_free": 5}
        validate_config_keys(raw)


if __name__ == "__main__":
    unittest.main()
