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


if __name__ == "__main__":
    unittest.main()
