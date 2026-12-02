import json
from pathlib import Path
import tempfile
import unittest

from crypto_stat_arb.models import MarketEvent
from crypto_stat_arb.replay import deterministic_order
from crypto_stat_arb.time_integrity import HostClockMonitor, TimeIntegrityMonitor, TimePolicy


def event(venue: str, receive: int, exchange: int, sequence: int = 1) -> MarketEvent:
    return MarketEvent.from_dict({
        "event_type": "BOOK_DELTA",
        "venue": venue,
        "instrument_id": "BTC-USDT-SPOT",
        "source_ts_ns": exchange,
        "exchange_ts_ns": exchange,
        "receive_ts_ns": receive,
        "sequence": sequence,
    })


class TimeIntegrityTests(unittest.TestCase):
    def test_recorded_receive_time_is_primary_order(self):
        later_exchange_but_first_received = event("BYBIT", 10, 9, 1)
        earlier_exchange_but_later_received = event("BINANCE", 11, 1, 1)
        ordered = deterministic_order([earlier_exchange_but_later_received, later_exchange_but_first_received])
        self.assertEqual(ordered, [later_exchange_but_first_received, earlier_exchange_but_later_received])

    def test_negative_and_impossible_latency_are_blocking(self):
        monitor = TimeIntegrityMonitor(TimePolicy(max_event_latency_ns=100))
        negative = monitor.observe(event("BINANCE", 90, 100), now_ns=90)
        impossible = monitor.observe(event("BINANCE", 1000, 100, 2), now_ns=1000)
        self.assertTrue(negative.blocking)
        self.assertTrue(impossible.blocking)
        self.assertEqual(monitor.report()["blocked_events"], 2)

    def test_feed_age_and_cross_venue_skew_are_reported(self):
        monitor = TimeIntegrityMonitor(TimePolicy(max_feed_age_ns=10, max_cross_venue_skew_ns=5))
        first = event("BINANCE", 100, 99)
        second = event("BYBIT", 120, 119)
        monitor.observe(first, now_ns=111)
        monitor.observe(second, now_ns=120)
        report = monitor.report()
        self.assertEqual(report["venues"]["BINANCE"]["stale_feed_events"], 1)
        self.assertEqual(report["cross_venue_alignment"]["breaches"], 1)

    def test_host_clock_offset_and_drift_states(self):
        clock = HostClockMonitor(max_offset_ns=100, max_drift_ppm=100)
        self.assertEqual(clock.record_sample(local_ts_ns=1050, reference_ts_ns=1000, observed_ts_ns=1000, source="NTP"), "SYNCED")
        self.assertEqual(clock.record_sample(local_ts_ns=2250, reference_ts_ns=2000, observed_ts_ns=2000, source="NTP"), "UNSYNCED")
        self.assertEqual(clock.report()["samples"], 2)

    def test_report_is_machine_readable(self):
        monitor = TimeIntegrityMonitor(TimePolicy(), ("BINANCE", "BYBIT"))
        monitor.observe(event("BINANCE", 101, 100), now_ns=101)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "time_integrity_report.json"
            monitor.write_report(path)
            report = json.loads(path.read_text())
        self.assertEqual(report["timestamp_unit"], "nanoseconds_since_unix_epoch_utc")
        self.assertIn("host_clock", report)



class EventOrderAmbiguityA5(unittest.TestCase):
    """Phase 3 A5 (owner 21 Nov, decision 5): AMBIGUOUS when |t_a - t_b| <= u_a + u_b on offset-corrected exchange timestamps; own-host receive times ordered exactly; no guessed numbers."""

    def venues(self, res=None):
        from crypto_stat_arb.time_integrity import ClockMeasurement, venue_time_uncertainty
        by = venue_time_uncertainty("BYBIT", ClockMeasurement(offset_ns=2_000_000, uncertainty_ns=1_000_000, measured_ts_ns=1, source="server_time:BYBIT"),
                                    resolution_ns=res, resolution_source="recorded:test" if res is not None else "NOT_RECORDED")
        bn = venue_time_uncertainty("BINANCE", ClockMeasurement(offset_ns=-1_000_000, uncertainty_ns=3_000_000, measured_ts_ns=1, source="server_time:BINANCE"),
                                    resolution_ns=res, resolution_source="recorded:test" if res is not None else "NOT_RECORDED")
        return by, bn

    def test_the_rule_on_corrected_timestamps_and_its_boundary(self):
        from crypto_stat_arb.time_integrity import exchange_order
        by, bn = self.venues()
        # corrected: Bybit 10 ms + 2 ms = 12 ms; Binance t - 1 ms; window 1 + 3 = 4 ms
        self.assertEqual(exchange_order(10_000_000, by, 17_000_000, bn)["order"], "AMBIGUOUS")       # gap 16 - 12 = 4 ms: the boundary is ambiguous
        self.assertEqual(exchange_order(10_000_000, by, 17_000_001, bn)["order"], "A_FIRST")
        self.assertEqual(exchange_order(10_000_000, by, 6_999_999, bn)["order"], "B_FIRST")
        r = exchange_order(10_000_000, by, 15_000_000, bn)
        self.assertEqual((r["order"], r["gap_ns"], r["window_ns"], r["lower_bound"]), ("AMBIGUOUS", 2_000_000, 4_000_000, True))     # resolution NOT_RECORDED: a lower bound

    def test_a_recorded_resolution_widens_the_window_and_removes_the_lower_bound_label(self):
        from crypto_stat_arb.time_integrity import ordering_window_ns
        w = ordering_window_ns(*self.venues(res=1_000_000))
        self.assertEqual((w["window_ns"], w["lower_bound"]), (6_000_000, False))

    def test_only_a_probe_of_that_venue_counts_chrony_and_replay_are_not_evaluable(self):
        from crypto_stat_arb.time_integrity import ClockMeasurement, exchange_order, venue_time_uncertainty
        by, _ = self.venues()
        chrony = venue_time_uncertainty("BINANCE", ClockMeasurement(offset_ns=10, uncertainty_ns=500_000, measured_ts_ns=1, source="chrony:x:stratum2"))
        other = venue_time_uncertainty("BINANCE", ClockMeasurement(offset_ns=10, uncertainty_ns=500_000, measured_ts_ns=1, source="server_time:BYBIT"))
        replay = venue_time_uncertainty("BINANCE", None)
        for v in (chrony, other, replay):
            self.assertFalse(v.measured)
            self.assertTrue(v.measurement_source.startswith("NOT_MEASURED"))
            self.assertEqual(exchange_order(0, by, 10**12, v)["order"], "NOT_EVALUABLE")         # never a number

    def test_own_host_pairs_are_exact_and_the_report_has_two_sections_and_says_not_representative(self):
        from crypto_stat_arb.time_integrity import own_host_order, ordering_ambiguity_report
        self.assertEqual((own_host_order(1, 2), own_host_order(2, 1), own_host_order(5, 5)), ("A_FIRST", "B_FIRST", "SAME_TICK"))
        by, bn = self.venues()
        rep = ordering_ambiguity_report([by, bn], exchange_pairs=[("skew_gate", "BYBIT", 10_000_000, "BINANCE", 15_000_000), ("skew_gate", "BYBIT", 0, "BINANCE", 50_000_000),
                                                                  ("skew_gate", "BYBIT", 0, "OKX", 1)],
                                        own_host_pairs=[("fill_to_hedge_send", 1, 2), ("fill_to_hedge_send", 3, 3)])
        self.assertEqual(rep["exchange_time_pairs"], {"skew_gate": {"A_FIRST": 1, "AMBIGUOUS": 1, "NOT_EVALUABLE": 1}})
        self.assertEqual(rep["own_host_pairs"]["counts"], {"fill_to_hedge_send": {"A_FIRST": 1, "SAME_TICK": 1}})
        self.assertEqual(rep["windows_by_venue_pair"]["BINANCE|BYBIT"]["window_ns"], 4_000_000)
        self.assertTrue(rep["label"].startswith("NOT_REPRESENTATIVE"))
        self.assertEqual((rep["host"], rep["network_path"]), ("NOT_RECORDED", "NOT_RECORDED"))
        self.assertIn("PROPOSED", rep["rule"])


class _FakeResponse:
    def __init__(self, status, body, will_close):
        self.status, self._body, self.will_close = status, body, will_close

    def read(self):
        return self._body


class _FakeConnection:
    """http.client.HTTPSConnection stand-in. Each scripted step is (status, server_ms, will_close, rtt_ns) or an Exception raised by getresponse()."""

    def __init__(self, steps, clock):
        self.steps, self.clock, self.sock, self.requests = steps, clock, object(), 0

    def request(self, method, path, headers=None):
        assert (method, path) == ("GET", "/api/v5/public/time")
        self.requests += 1

    def getresponse(self):
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        status, server_ms, will_close, rtt_ns = step
        self.clock.now += rtt_ns
        body = json.dumps({"code": "0", "msg": "", "data": [{"ts": str(server_ms)}]})
        return _FakeResponse(status, body, will_close)

    def close(self):
        self.sock = None


class _Clock:
    def __init__(self, start_ns):
        self.now = start_ns

    def __call__(self):
        return self.now


class OkxServerTimeProbeTests(unittest.TestCase):
    """25 Nov: the OKX server-time probe over one kept connection (fakes; no network)."""

    T0 = 1_700_000_000_000_000_000                                   # host ns; server ms values below are chosen against it

    def probe(self, scripts):
        from crypto_stat_arb.time_integrity import PersistentServerTimeProbe

        clock = _Clock(self.T0)
        made = []

        def factory(host, timeout_s):
            conn = _FakeConnection(scripts.pop(0), clock)
            made.append((host, conn))
            return conn
        return PersistentServerTimeProbe("OKX", "www.okx.com", connection_factory=factory, clock_ns=clock), made, clock

    def test_parse_okx_shapes_and_errors(self):
        from crypto_stat_arb.time_integrity import parse_server_time_ns

        self.assertEqual(parse_server_time_ns("OKX", '{"code":"0","msg":"","data":[{"ts":"1700000000123"}]}'), 1_700_000_000_123_000_000)
        for body in ('{"code":"50011","msg":"Too Many Requests","data":[]}', '{"code":"0","data":[]}', '{"code":"0","data":[{"ts":"1"},{"ts":"2"}]}', '{"data":[{"ts":"1"}]}'):
            with self.subTest(body=body), self.assertRaises(ValueError):
                parse_server_time_ns("OKX", body)

    def test_first_call_is_discarded_and_the_sign_is_local_minus_server(self):
        ms = self.T0 // 1_000_000
        # warm-up: the fastest call and a wild server time; it must not be used. Then five probes of 2 ms round trip where the server is 3 ms ahead of the host midpoint.
        warm = (200, ms + 500, False, 1_000_000)
        probes = [(200, (self.T0 + 1_000_000 + i * 2_000_000 + 1_000_000) // 1_000_000 + 3, False, 2_000_000) for i in range(5)]
        p, made, _ = self.probe([[warm] + probes])
        m = p.measure(5)
        self.assertEqual(p.stats, {"connects": 1, "warmups_discarded": 1, "probes": 5, "errors": 0, "closed_by_venue": 0})
        self.assertEqual(made[0][1].requests, 6)
        self.assertEqual(m.source, "server_time:OKX")
        self.assertEqual(m.uncertainty_ns, 1_000_000)
        self.assertEqual(m.offset_ns, -3_000_000)                    # local minus server: a venue clock AHEAD of the host is a negative offset
        from crypto_stat_arb.time_integrity import venue_time_uncertainty
        self.assertTrue(venue_time_uncertainty("OKX", m).measured)

    def test_a_closing_response_or_an_error_makes_the_next_call_a_warm_up_again(self):
        ms = self.T0 // 1_000_000
        ok = (200, ms, False, 1_000_000)
        first = [ok, (200, ms, True, 1_000_000)]                     # warm-up, then a probe whose response says the connection will close
        second = [ok, ok, ConnectionResetError("peer reset")]        # new connection: warm-up, one probe, then an error
        third = [ok, ok, ok, ok]                                     # new connection: warm-up, then probes
        p, made, _ = self.probe([first, second, third])
        m = p.measure(5)
        self.assertIsNotNone(m)
        self.assertEqual(len(made), 3)
        self.assertEqual({h for h, _ in made}, {"www.okx.com"})
        self.assertEqual(p.stats["warmups_discarded"], 3)
        self.assertEqual(p.stats["closed_by_venue"], 1)
        self.assertEqual(p.stats["errors"], 1)
        self.assertEqual(p.stats["probes"], 3)                       # 7 requests (probes + 2): warm, probe (closing, still valid), warm, probe, error, warm, probe
        p.close()
        self.assertIsNone(made[-1][1].sock)

    def test_bad_status_counts_as_an_error_and_no_valid_probe_is_none(self):
        ms = self.T0 // 1_000_000
        p, _, _ = self.probe([[(200, ms, False, 1_000), (503, ms, False, 1_000)]] + [[(503, ms, False, 1_000)]] * 6)
        self.assertIsNone(p.measure(1))
        self.assertGreaterEqual(p.stats["errors"], 1)

    def test_refusals(self):
        from crypto_stat_arb.time_integrity import PersistentServerTimeProbe

        for args, kwargs in ((("BINANCE",), {}), (("OKX", "evil.example"), {}), (("OKX",), {"timeout_s": 0})):
            with self.subTest(args=args), self.assertRaises(ValueError):
                PersistentServerTimeProbe(*args, **kwargs)
        p, _, _ = self.probe([[]])
        with self.assertRaises(ValueError):
            p.measure(0)

    def test_venue_clock_is_report_only(self):
        from crypto_stat_arb.time_integrity import ClockMeasurement

        monitor = TimeIntegrityMonitor(TimePolicy(), ("OKX",))
        before = monitor.observe(event("OKX", 2_000, 1_000), now_ns=2_000)
        self.assertNotIn("venue_clock_offsets", monitor.report())
        monitor.record_venue_clock("OKX", ClockMeasurement(offset_ns=-2_500_000, uncertainty_ns=9_000_000, measured_ts_ns=5, source="server_time:OKX", samples=5))
        monitor.record_venue_clock("OKX", None)
        after = monitor.observe(event("OKX", 3_000, 2_000, 2), now_ns=3_000)
        self.assertEqual(before.flags, after.flags)
        self.assertFalse(monitor.host_clock_external)
        self.assertIsNone(monitor.clock_offset_estimate_ns)
        block = monitor.report()["venue_clock_offsets"]
        self.assertTrue(block["report_only"])
        self.assertEqual(block["venues"]["OKX"]["measurements"], 1)
        self.assertEqual(block["venues"]["OKX"]["failed"], 1)
        self.assertEqual(block["venues"]["OKX"]["last"]["offset_ns_local_minus_server"], -2_500_000)



class CrossVenueExchangeTimeTests(unittest.TestCase):
    """15 Oct gap order B7 (DAT07, 3 Dec): cross-venue eligibility on CORRECTED EXCHANGE time behind a switch, OFF (receive time, as before)."""

    def strategy(self, clock="receive"):
        from crypto_stat_arb.strategies.arb_strategy import MAKER_TAKER, ArbConfig, CrossVenueArbStrategy
        from new_backtest.config import BINANCE, BYBIT, make_venues
        specs = make_venues("neutral")
        cfg = ArbConfig(mode=MAKER_TAKER, max_spread_bps=1000.0, max_cross_venue_skew_s=0.2, cross_venue_skew_clock=clock)
        return CrossVenueArbStrategy("SOLUSDT", {BYBIT: specs[BYBIT], BINANCE: specs[BINANCE]}, cfg), BYBIT, BINANCE

    def books(self, a, b, recv_a, recv_b):
        from crypto_stat_arb.simulation.order_book import OrderBook
        out = []
        for venue, ts in ((a, recv_a), (b, recv_b)):
            book = OrderBook(venue, "SOLUSDT")
            book.apply_snapshot([[100.0, 1.0]], [[100.1, 1.0]], ts)
            out.append(book)
        return out

    def test_off_receive_time_decides_as_before(self):
        st, a, b = self.strategy()
        ba, bb = self.books(a, b, 10.0, 10.5)                    # received 0.5 s apart: over the 0.2 s limit
        st.note_exchange_time(a, 10.40); st.note_exchange_time(b, 10.45)
        self.assertTrue(st._cross_venue_skew_exceeded(ba, bb))

    def test_on_the_corrected_exchange_times_decide(self):
        st, a, b = self.strategy("exchange_corrected")
        ba, bb = self.books(a, b, 10.0, 10.5)
        st.note_exchange_time(a, 10.40); st.note_exchange_time(b, 10.45)            # the venues stamped them 50 ms apart
        self.assertFalse(st._cross_venue_skew_exceeded(ba, bb))
        st.set_venue_clock_offset(b, 0.30)                                           # local minus venue-b clock = +0.30 s: b's stamp on the host clock is 10.75
        self.assertTrue(st._cross_venue_skew_exceeded(ba, bb))
        self.assertEqual(st.skew_clock_counts["exchange_corrected"], 2)

    def test_on_without_exchange_time_it_falls_back_to_receive_and_counts(self):
        st, a, b = self.strategy("exchange_corrected")
        ba, bb = self.books(a, b, 10.0, 10.5)
        st.note_exchange_time(a, 10.40)                                              # b has none
        self.assertTrue(st._cross_venue_skew_exceeded(ba, bb))
        self.assertEqual(st.skew_clock_counts["fallback_receive"], 1)

    def test_an_unknown_clock_is_refused(self):
        from crypto_stat_arb.strategies.arb_strategy import ArbConfig
        with self.assertRaises(ValueError):
            ArbConfig(cross_venue_skew_clock="local")                                # refused in __post_init__

    def test_the_decision_path_feeds_the_stamps_even_with_persistent_view_books(self):
        """The review's case: a runtime that passes view_books (the replay's feeder views) never builds the per-decision mirror, so the stamps must come from the core books."""
        from types import SimpleNamespace
        from crypto_stat_arb.strategies.arb_strategy import ArbSessionStrategy
        st, a, b = self.strategy("exchange_corrected")
        ba, bb = self.books(a, b, 10.0, 10.5)
        views = {a: ba, b: bb}
        core = {(a.upper(), "SOL-PERP"): SimpleNamespace(last_exchange_ts_ns=10_400_000_000), (b.upper(), "SOL-PERP"): SimpleNamespace(last_exchange_ts_ns=10_450_000_000)}
        session = ArbSessionStrategy(st, ledger=None, oms=None, states={}, instruments=SimpleNamespace(get=lambda *a, **k: (_ for _ in ()).throw(ValueError())),
                                     instrument_id="SOL-PERP", view_books=lambda: views)
        floats = session._floats(core, 10.6)
        self.assertIs(floats, views)                                                   # the view books are what the decision reads
        self.assertFalse(st._cross_venue_skew_exceeded(floats[a], floats[b]))          # stamps 50 ms apart: not a skew, though received 0.5 s apart
        self.assertEqual(st.skew_clock_counts["exchange_corrected"], 1)
        core[(b.upper(), "SOL-PERP")].last_exchange_ts_ns = None                      # b's current book has no stamp: the older one is not reused
        session._floats(core, 10.7)
        self.assertTrue(st._cross_venue_skew_exceeded(floats[a], floats[b]))
        self.assertEqual(st.skew_clock_counts["fallback_receive"], 1)

    def test_the_core_book_keeps_the_exchange_time(self):
        from crypto_stat_arb.orderbook import OrderBook as CoreBook
        self.assertIn("last_exchange_ts_ns", CoreBook.__dataclass_fields__)


if __name__ == "__main__":
    unittest.main()
