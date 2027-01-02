"""W1 feed health and clock (owner 17 Nov). The state model (HEALTHY / DEGRADED / UNSAFE per venue, instrument and stream, with hysteresis), the rollups, the time-integrity fixes and boundaries, the
host clock's independent reference, and the session wiring: observation by default, two actions behind switches that are off. SYNTHETIC streams: nothing here is a profit figure."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from crypto_stat_arb.config import feed_health_from_profile
from crypto_stat_arb.models import MarketEvent
from crypto_stat_arb.time_integrity import ClockMeasurement, FeedHealthMonitor, FeedHealthPolicy, HostClockMonitor, TimeIntegrityMonitor, TimePolicy

S, MS = 10 ** 9, 10 ** 6


def policy(**kw):
    base = dict(delay_degraded_ns=500 * MS, delay_unsafe_ns=2000 * MS, silence_degraded_ns=500 * MS, silence_unsafe_ns=5000 * MS, own_lag_ns=100 * MS, recover_ns=2 * S)
    base.update(kw)
    return FeedHealthPolicy(**base)


def feed(m, venue, t_ns, delay=10 * MS, stream="book", lag=0, **kw):
    return m.observe(venue, "SOL", stream, receive_ts_ns=t_ns, now_ns=t_ns + lag, corrected_delay_ns=delay, **kw)


def moves(rows):
    return [(r["venue"], r["stream"], r["previous"], r["state"], r["cause"]) for r in rows]


class StateModel(unittest.TestCase):
    def test_a_quiet_stream_degrades_then_is_unsafe_and_recovers_only_after_the_hold_one_row_per_change(self):
        m = FeedHealthMonitor(policy())
        feed(m, "A", 1 * S); feed(m, "B", 1 * S)
        seen = []
        t = 1 * S
        while t < 8 * S:                                             # B keeps sending every 100 ms, A is silent from 1 s
            t += 100 * MS
            seen += feed(m, "B", t)
        self.assertEqual(moves(seen), [("A", "book", "HEALTHY", "DEGRADED", "silence"), ("A", "book", "DEGRADED", "UNSAFE", "silence")])
        self.assertEqual((seen[0]["ts_ns"], seen[1]["ts_ns"]), (1 * S + 600 * MS, 6 * S + 100 * MS))        # the first observation strictly beyond 500 ms and beyond 5 s
        back = []
        for k in range(1, 40):                                       # A is back, every 100 ms
            back += feed(m, "A", 8 * S + k * 100 * MS)
            back += feed(m, "B", 8 * S + k * 100 * MS + 1)
        self.assertEqual(moves(back), [("A", "book", "UNSAFE", "HEALTHY", "recovered")])                   # one recovery event, after 2 s of clean observations
        self.assertEqual(back[0]["ts_ns"], 8 * S + 100 * MS + 2 * S)
        rep = m.report(12 * S)["feeds"]["A|SOL|book"]
        self.assertEqual((rep["episodes"], rep["state"]), ({"DEGRADED": 1, "UNSAFE": 1}, "HEALTHY"))
        self.assertEqual(m.transition_count, 3)

    def test_the_delay_limits_are_strict_and_a_noisy_threshold_does_not_flap(self):
        m = FeedHealthMonitor(policy())
        self.assertEqual(feed(m, "A", 1 * S, delay=500 * MS), [])                                            # exactly at the limit: still HEALTHY
        self.assertEqual(moves(feed(m, "A", 1 * S + 10 * MS, delay=500 * MS + 1)), [("A", "book", "HEALTHY", "DEGRADED", "delay")])
        rows = []
        for k in range(1, 60):                                       # the delay flips around the limit every 50 ms for 3 s
            rows += feed(m, "A", 1 * S + 10 * MS + k * 50 * MS, delay=(500 * MS + 1) if k % 2 else 400 * MS)
        self.assertEqual(rows, [])                                   # no flapping: it stays DEGRADED
        self.assertEqual(m.state("A"), "DEGRADED")
        self.assertEqual(moves(feed(m, "A", 5 * S, delay=2000 * MS + 1)), [("A", "book", "DEGRADED", "UNSAFE", "delay")])
        self.assertEqual(feed(m, "A", 5 * S + 1, delay=2000 * MS), [])                                       # exactly the unsafe limit is not unsafe, but an improvement waits for the hold

    def test_a_trade_stream_is_judged_on_delay_only_and_does_not_make_the_book_stream_healthy(self):
        m = FeedHealthMonitor(policy())
        feed(m, "A", 1 * S); feed(m, "A", 1 * S, stream="trade", check_silence=False)
        rows = feed(m, "A", 9 * S, stream="trade", check_silence=False)                                      # 8 s with no trade and no book update
        self.assertEqual(moves(rows), [("A", "book", "HEALTHY", "UNSAFE", "silence")])                       # the BOOK stream is unsafe; the trade stream's own quiet is not a fault
        self.assertEqual(m.report()["feeds"]["A|SOL|trade"]["state"], "HEALTHY")
        self.assertEqual(m.state("A"), "UNSAFE")                                                             # the venue reads its worst stream

    def test_own_lag_is_a_flag_with_its_own_cause_not_the_venues_silence(self):
        m = FeedHealthMonitor(policy())
        feed(m, "A", 1 * S)
        self.assertEqual(feed(m, "A", 2 * S, lag=100 * MS), [])                                              # exactly the own-lag limit: no flag
        self.assertFalse(m.own_lag_active)
        rows = feed(m, "A", 2 * S + 10 * MS, lag=600 * MS)                                                   # processed 600 ms after it arrived
        self.assertTrue(m.own_lag_active)
        self.assertEqual(moves(rows), [("A", "book", "HEALTHY", "DEGRADED", "own_lag")])
        self.assertTrue(rows[0]["own_lag"])
        self.assertEqual(m.own_lag_episodes, 1)
        self.assertEqual(m.report()["feeds"]["A|SOL|book"]["own_lag_events"], 1)

    def test_an_unsynced_host_clock_degrades_every_feed_and_unknown_changes_nothing(self):
        clock = HostClockMonitor(100 * MS, 500.0)
        m = FeedHealthMonitor(policy(), clock)
        self.assertEqual(feed(m, "A", 1 * S), [])                                                            # UNKNOWN: not evaluable, nothing changes
        clock.record_sample(local_ts_ns=2 * S, reference_ts_ns=2 * S - 100 * MS, observed_ts_ns=2 * S, source="t")
        self.assertEqual(clock.state, "SYNCED")                                                              # exactly 100 ms: within the limit
        self.assertEqual(feed(m, "A", 2 * S), [])
        clock.record_sample(local_ts_ns=3 * S, reference_ts_ns=3 * S - 100 * MS - 1, observed_ts_ns=3 * S, source="t")
        self.assertEqual(clock.state, "UNSYNCED")
        self.assertEqual(moves(feed(m, "A", 3 * S)), [("A", "book", "HEALTHY", "DEGRADED", "host_clock_unsynced")])

    def test_rollup_counts_rate_gap_and_one_burst_per_episode(self):
        m = FeedHealthMonitor(policy(burst_window_ns=100 * MS, burst_count=5))
        t = 1 * S
        for k in range(10):                                          # one message per second
            feed(m, "A", t + k * S, delay=(k + 1) * MS)
        for k in range(8):                                           # then 8 messages inside 8 ms: one burst
            feed(m, "A", t + 9 * S + (k + 1) * MS)
        r = m.report()["feeds"]["A|SOL|book"]
        self.assertEqual((r["events"], r["bursts"], r["max_gap_ms"]), (18, 1, 1000.0))
        self.assertEqual(r["delay_ms"]["max"], 10.0)
        self.assertAlmostEqual(r["rate_per_s"], 18 / 9.008, places=2)

    def test_the_policy_refuses_inverted_or_non_positive_limits(self):
        with self.assertRaises(ValueError):
            policy(delay_degraded_ns=3000 * MS)
        with self.assertRaises(ValueError):
            policy(own_lag_ns=0)


def event(venue, exchange_ns, receive_ns, seq=1):
    return MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": venue, "instrument_id": "SOL", "exchange_ts_ns": exchange_ns, "receive_ts_ns": receive_ns, "sequence": seq,
                                  "bids": [["99", "1"]], "asks": [["101", "1"]]})


class TimeIntegrityFixes(unittest.TestCase):
    def test_a_corrected_negative_event_beyond_the_delay_limit_is_feed_delayed(self):
        """Audit A1 1.6 f: the delay check sat in the elif after the negative-latency branch, so an event whose raw latency was negative was never tested for FEED_DELAYED."""
        m = TimeIntegrityMonitor(TimePolicy(max_feed_delay_ns=2000 * MS), ("A",))
        m.clock_offset_estimate_ns = -3000 * MS                      # the host clock is 3 s behind the venue
        a = m.observe(event("A", 10 * S, 10 * S - 500 * MS), now_ns=10 * S - 500 * MS)                       # raw latency -0.5 s, corrected +2.5 s: beyond the 2 s limit
        self.assertIn("NEGATIVE_RECEIVE_LATENCY_CORRECTED", a.flags)
        self.assertIn("FEED_DELAYED", a.flags)
        self.assertTrue(a.blocking)
        b = m.observe(event("A", 11 * S, 11 * S - 1500 * MS, 2), now_ns=11 * S - 1500 * MS)                  # corrected +1.5 s: inside the limit
        self.assertNotIn("FEED_DELAYED", b.flags)

    def test_delay_exactly_at_the_limit_is_not_delayed_and_one_nanosecond_more_is(self):
        m = TimeIntegrityMonitor(TimePolicy(max_feed_delay_ns=2000 * MS), ("A",))
        self.assertNotIn("FEED_DELAYED", m.observe(event("A", 10 * S, 12 * S), now_ns=12 * S).flags)
        self.assertIn("FEED_DELAYED", m.observe(event("A", 20 * S, 22 * S + 1, 2), now_ns=22 * S + 1).flags)

    def test_tolerance_zero_blocks_the_smallest_negative_latency_and_a_tolerance_admits_it(self):
        strict = TimeIntegrityMonitor(TimePolicy(), ("A",))
        a = strict.observe(event("A", 10 * S, 10 * S - 1), now_ns=10 * S)
        self.assertEqual(a.flags, ("NEGATIVE_RECEIVE_LATENCY",))
        self.assertTrue(a.blocking)
        tolerant = TimeIntegrityMonitor(TimePolicy(negative_latency_tolerance_ns=5 * MS), ("A",))
        self.assertEqual(tolerant.observe(event("A", 10 * S, 10 * S - 5 * MS), now_ns=10 * S).flags, ("NEGATIVE_RECEIVE_LATENCY_CORRECTED",))       # exactly the tolerance
        self.assertIn("NEGATIVE_RECEIVE_LATENCY", tolerant.observe(event("A", 20 * S, 20 * S - 5 * MS - 1, 2), now_ns=20 * S).flags)

    def test_the_host_clock_offset_limit_is_strict(self):
        clock = HostClockMonitor(100 * MS, 500.0)
        self.assertEqual(clock.record_sample(local_ts_ns=S, reference_ts_ns=S - 100 * MS, observed_ts_ns=S, source="t"), "SYNCED")
        self.assertEqual(clock.record_sample(local_ts_ns=2 * S, reference_ts_ns=2 * S + 100 * MS + 1, observed_ts_ns=2 * S, source="t"), "UNSYNCED")       # ahead or behind: the absolute offset

    def test_an_independent_reference_feeds_the_host_clock_and_ends_the_circular_self_feed(self):
        """Audit A1 1.6: the monitor's only sample source was its own low-quantile estimate. A server-time measurement is the reference; the estimate stays as a cross-check."""
        m = TimeIntegrityMonitor(TimePolicy(correct_host_offset=True, host_offset_min_samples=5), ("A",))
        for k in range(300):                                         # raw latency -20 ms on every event: the estimate settles at -20 ms and (old rule) feeds the host clock
            m.observe(event("A", (10 + k) * S, (10 + k) * S - 20 * MS, k + 1), now_ns=(10 + k) * S)
        self.assertEqual(m.host_clock.source, "EXCHANGE_TIMESTAMP_LOW_QUANTILE")
        before = m.host_clock.samples
        state = m.record_clock_reference(ClockMeasurement(offset_ns=150 * MS, uncertainty_ns=3 * MS, measured_ts_ns=400 * S, source="server_time:A"))
        self.assertEqual(state, "UNSYNCED")                                                                  # 150 ms ahead: something the one-sided estimate could never see
        self.assertEqual((m.host_clock.source, m.host_clock.samples), ("server_time:A", before + 1))
        for k in range(300, 600):
            m.observe(event("A", (10 + k) * S, (10 + k) * S - 20 * MS, k + 1), now_ns=(10 + k) * S)
        self.assertEqual((m.host_clock.source, m.host_clock.samples), ("server_time:A", before + 1))         # the estimate no longer feeds it
        check = m.report()["host_offset_correction"]["reference_cross_check"]
        self.assertEqual((check["reference_offset_ns"], check["low_quantile_estimate_ns"], check["gap_ns"]), (150 * MS, -20 * MS, 170 * MS))

    def test_a_run_without_a_reference_has_no_cross_check_key(self):
        m = TimeIntegrityMonitor(TimePolicy(), ("A",))
        m.observe(event("A", 10 * S, 10 * S + MS), now_ns=10 * S + MS)
        self.assertNotIn("reference_cross_check", m.report()["host_offset_correction"])


class ProfileBlock(unittest.TestCase):
    def test_v1_11_is_v1_10_plus_the_feed_health_block_with_the_owners_actions(self):
        from new_backtest.profiles import load_profile

        def flat(d, p=""):
            out = {}
            for k, v in d.items():
                if k.startswith("_"):
                    continue
                out.update(flat(v, p + k + ".") if isinstance(v, dict) else {p + k: v})
            return out
        a, b = flat(load_profile("perp_perp_maker_taker_v1_10")), flat(load_profile("perp_perp_maker_taker_v1_11"))
        changed = {k for k in set(a) | set(b) if a.get(k) != b.get(k)}
        self.assertEqual(changed, {"name", "description", "feed_health.delay_degraded_ms", "feed_health.delay_unsafe_ms", "feed_health.silence_degraded_ms", "feed_health.silence_unsafe_ms",
                                   "feed_health.own_lag_ms", "feed_health.recover_s", "feed_health.recorder_health_block", "feed_health.actions.block_new_quotes_on", "feed_health.actions.withdraw_quotes_on",
                                   "feed_health.actions.withdraw_quotes_scope", "feed_health.actions.unsafe", "feed_health.actions.own_lag", "feed_health.feed_delayed_ms"})
        cfg = feed_health_from_profile(load_profile("perp_perp_maker_taker_v1_11"))
        self.assertEqual(cfg["actions"], {"block_new_quotes_on": "DEGRADED", "withdraw_quotes_on": "DEGRADED", "withdraw_quotes_scope": "hedge_venue", "unsafe": "cancel_quotes_and_pause",
                                          "own_lag": "no_new_quotes"})                                       # the owner's decisions of 16 Nov
        self.assertEqual(cfg["feed_delayed_ms"], 1000.0)
        self.assertIsNone(feed_health_from_profile(load_profile("perp_perp_maker_taker_v1_10")))
        self.assertIsNone(feed_health_from_profile(load_profile("perp_perp_maker_taker_v1_9")))

    def test_v1_21_is_v1_20_plus_the_two_recorder_switches_and_they_reach_the_paper_recorder(self):
        """Owner 4 Dec (recorder stall): v1_21 = v1_20 + feed_health.recorder_close_worker ("Yes, turn it on") + recorder_io_thread (the VM paper test). The resolved block of every earlier
        profile is unchanged (the keys are added only when set), a non-boolean is refused, and LivePaperSession turns the recorder's settings on from the profile's block."""
        import tempfile
        from crypto_stat_arb.config import PROFILE_LIFECYCLE, TEST
        from crypto_stat_arb.live_feed import LiveFeedSettings
        from crypto_stat_arb.paper_live import LivePaperSession
        from new_backtest.profiles import load_profile

        def flat(d, p=""):
            out = {}
            for k, v in d.items():
                out.update(flat(v, p + k + ".") if isinstance(v, dict) else {p + k: v})
            return out
        a, b = flat(load_profile("perp_perp_maker_taker_v1_20")), flat(load_profile("perp_perp_maker_taker_v1_21"))
        changed = {k for k in set(a) | set(b) if a.get(k) != b.get(k)} - {"_path", "_sha256"}
        rec = {k for k in b if k.startswith(("impact.", "split."))}                  # owner 6 Dec ("Tier 2 curve (record), Split evidence (record)"): two record-only blocks, in v1_21 only
        self.assertTrue(rec and not any(k.startswith(("impact.", "split.")) for k in a))
        changed -= rec
        self.assertEqual(changed, {"name", "description", "operations.paper_markouts", "operations.persist_stops", "operations.operator_control", "maker.fill_lot_floor", "oms.unwind_leave_closable", "oms.residual_events_on_change", "oms.unsent_orders_final", "oms.fill_one_save",
                                   "timing.processing_ms.strategy", "timing.processing_ms.ioc", "timing.processing_source"})   # owner 6 Dec: v1_20 now sets the two recorder switches, the unwind rule, persist_stops and operator_control (the last two not set in v1_21)
        for key in ("operations.monitor_session_state", "operations.economics_open_basis", "incident_capture.risk_state", "incident_capture.rules.unwind_no_venue"):
            self.assertIs(a[key], True, key)                                        # owner 7 Dec ("Yes, all four", then "Yes, both"): the four observe-only switches, in v1_20 and in v1_21 (and v1_22)
            self.assertIs(b[key], True, key)
        self.assertIs(a["oms.unwind_maker_venue_first"], True)
        self.assertIs(a["maker.fill_lot_floor"], True)                              # owner 7 Dec ("Yes, with a re-measure"): v1_20 only
        self.assertNotIn("maker.fill_lot_floor", b)
        self.assertEqual((a["timing.processing_ms.strategy"], a["timing.processing_ms.ioc"]), (0.90, 2.04))     # owner 9 Dec ("yes put measured processing time in v1_20"): v1_20 only
        self.assertFalse([k for k in b if k.startswith("timing.processing")])
        for key in ("oms.unwind_leave_closable", "oms.residual_events_on_change", "oms.unsent_orders_final", "oms.fill_one_save"):   # owner 9 Dec ("yes turn both switches on in v1_20"), 16 Dec ("Yes, turn it on") and 17 Dec ("Turn it on"): v1_20 only
            self.assertIs(a[key], True, key)
            self.assertNotIn(key, b)
        self.assertIs(a["operations.persist_stops"], True)
        self.assertNotIn("operations.persist_stops", b)
        self.assertIs(a["operations.operator_control"], True)
        self.assertNotIn("operations.operator_control", b)
        self.assertIs(a["feed_health.recorder_close_worker"], True)
        self.assertIs(a["feed_health.recorder_io_thread"], True)
        self.assertIs(b["oms.unwind_maker_venue_first"], True)
        self.assertIs(a["operations.paper_events_from_recording"], True)             # owner 2 Jan 2027 ("Yes, turn it on"): in v1_20 too
        self.assertIs(b["operations.paper_events_from_recording"], True)
        self.assertEqual(b["name"], "perp_perp_maker_taker_v1_21")             # the name the paper command and the lifecycle check read (a copy of v1_20 would run AS v1_20)
        cfg = feed_health_from_profile(load_profile("perp_perp_maker_taker_v1_21"))
        self.assertIs(cfg["recorder_close_worker"], True)
        self.assertIs(cfg["recorder_io_thread"], True)
        for name in ("perp_perp_maker_taker_v1_18", "perp_perp_maker_taker_v1_19"):
            old = feed_health_from_profile(load_profile(name))
            self.assertNotIn("recorder_close_worker", old, name)
            self.assertNotIn("recorder_io_thread", old, name)
            self.assertFalse((load_profile(name).get("operations") or {}).get("paper_events_from_recording"), name)
        self.assertEqual(PROFILE_LIFECYCLE["perp_perp_maker_taker_v1_21"], TEST)
        good = {"delay_degraded_ms": 500, "delay_unsafe_ms": 2000, "silence_degraded_ms": 500, "silence_unsafe_ms": 5000, "own_lag_ms": 100, "recover_s": 2}
        for bad in ("yes", 1, None):
            with self.assertRaises(ValueError):
                feed_health_from_profile({"feed_health": {**good, "recorder_io_thread": bad}})
        config = Path(__file__).resolve().parents[1] / "config/perp_research.json"
        settings = LiveFeedSettings(udp_enabled=False, binance_market="linear", bybit_market="linear")
        for block, want in ((cfg, (True, True)), (feed_health_from_profile(load_profile("perp_perp_maker_taker_v1_20")), (True, True)),
                            (feed_health_from_profile(load_profile("perp_perp_maker_taker_v1_19")), (False, False)), (None, (False, False))):
            with tempfile.TemporaryDirectory() as d:
                paper = LivePaperSession(config, Path(d), "v1-21", settings, session_kwargs={"feed_health": block} if block else None)
                rec = paper.service.recorder
                self.assertEqual((paper.service.settings.recorder_close_worker, paper.service.settings.recorder_io_thread), want)
                self.assertEqual((bool(rec.close_worker), bool(rec.io_thread)), want)
                rec.close({})
        # operations.paper_events_from_recording (v1_21; v1_20 since 2 Jan 2027): the core config built from the profile carries it, and the paper session turns the retention switch on from it
        import json as _json
        from new_backtest.profiles import apply_profile
        from new_backtest.session_replay import SessionReplay
        for name, want in (("perp_perp_maker_taker_v1_21", True), ("perp_perp_maker_taker_v1_20", True)):
            prof = load_profile(name)
            bt = apply_profile(prof, dataset=None, data_root="", pair="SOLUSDT", start_date="2026-12-04", end_date="2026-12-04", output_dir="/tmp/v121_cfg")
            raw = SessionReplay(bt, prof).raw_config
            self.assertEqual(bool((raw.get("operations") or {}).get("paper_events_from_recording")), want, name)
            with tempfile.TemporaryDirectory() as d:
                cfg_path = Path(d) / "config.json"
                cfg_path.write_text(_json.dumps(raw))
                paper = LivePaperSession(cfg_path, Path(d) / "out", name, settings)
                self.assertIs(paper.events_from_recording, want, name)
                self.assertIsNone(paper.session.oms.disk_space)
                paper.service.recorder.close({})
        # operations.disk_space (23 Dec, F5; absent in every profile): only a paper or order session turns it on
        space = {"warn_mb": 2000, "hold_mb": 500, "every_s": 60}
        for block, error in ((space, None), ({**space, "hold_mb": 3000}, "disk_space"), ({"warn_mb": 2000}, "disk_space"), ({**space, "every_s": 0}, "disk_space")):
            with tempfile.TemporaryDirectory() as d:
                cfg_path = Path(d) / "config.json"
                cfg_path.write_text(_json.dumps({**raw, "operations": {**raw["operations"], "disk_space": block}}))
                if error:
                    with self.assertRaisesRegex(ValueError, error):
                        LivePaperSession(cfg_path, Path(d) / "out", "disk", settings)
                    continue
                paper = LivePaperSession(cfg_path, Path(d) / "out", "disk", settings)
                self.assertEqual(paper.session.oms.disk_space, space)
                paper.service.recorder.close({})

    def test_the_block_is_validated(self):
        good = {"delay_degraded_ms": 500, "delay_unsafe_ms": 2000, "silence_degraded_ms": 500, "silence_unsafe_ms": 5000, "own_lag_ms": 100, "recover_s": 2}
        self.assertEqual(feed_health_from_profile({"feed_health": dict(good)})["actions"]["withdraw_quotes_on"], "none")
        for bad in ({**good, "surprise": 1}, {k: v for k, v in good.items() if k != "recover_s"}, {**good, "actions": {"withdraw_quotes_on": "ALWAYS"}}, {**good, "actions": {"cancel_all": "UNSAFE"}}):
            with self.assertRaises(ValueError):
                feed_health_from_profile({"feed_health": bad})

    def test_feed_delayed_ms_reaches_the_time_policy_only_when_the_profile_sets_it(self):
        from new_backtest.session_replay import feed_health_config_table
        table = feed_health_config_table(["perp_perp_maker_taker_v1_2", "perp_perp_maker_taker_v1_9", "perp_perp_maker_taker_v1_10", "perp_perp_maker_taker_v1_11"])
        for name in ("perp_perp_maker_taker_v1_9", "perp_perp_maker_taker_v1_10", "perp_perp_maker_taker_v1_11"):
            self.assertEqual(table[name]["time_policy"]["max_feed_delay_ms (FEED_DELAYED, blocking)"], 1000.0 if name.endswith("v1_11") else None, name)      # owner 16 Nov: 1000 ms in v1_11
            self.assertEqual(table[name]["book_gate_max_book_age_ms"], 500.0)
        self.assertEqual(table["perp_perp_maker_taker_v1_9"]["feed_health_block"], "absent (no feed-health state model; nothing is built)")
        self.assertEqual(table["perp_perp_maker_taker_v1_11"]["feed_health_block"]["silence_unsafe_ms"], 5000.0)
        self.assertIn("runtime backtester", table["perp_perp_maker_taker_v1_2"]["note"])
        self.assertTrue(table["perp_perp_maker_taker_v1_11"]["session_limits_feed_arrival_stamp"])


try:
    from test_session_replay import SLICES, TRADE, snap, timed
    from new_backtest.profiles import apply_profile, load_profile
    from new_backtest.session_replay import SessionReplay
    HAVE_SLICES = SLICES.is_dir()
except Exception:                                    # pragma: no cover
    HAVE_SLICES = False


def hedge_feed_stops(stop_t=3.0, end_t=12.0, back_t=None):
    """Both books every 100 ms; a Bybit bid rests (the edge is there from the start); the hedge venue (Binance) sends nothing from `stop_t` (until `back_t` when given) while Bybit keeps updating."""
    ev = [snap(1.0, "bybit", 100.00, 100.30), snap(1.0, "binance", 100.30, 100.31)]
    t = 1.1
    while t < end_t:
        if t < stop_t or (back_t is not None and t >= back_t):
            ev.append(snap(t, "binance", 100.30, 100.31))
        ev.append(snap(t + 0.01, "bybit", 100.00, 100.30))
        t = round(t + 0.1, 6)
    return sorted(ev, key=lambda e: (e.exchange_ts, e.venue))


OFF = {"block_new_quotes_on": "none", "withdraw_quotes_on": "none", "withdraw_quotes_scope": "any", "unsafe": "none", "own_lag": "none"}       # observation only (the W1 build before the owner's decisions)


@unittest.skipUnless(HAVE_SLICES, "March slices not available (the profile needs a data root)")
class SessionWiring(unittest.TestCase):
    def replay(self, stream_events, profile_name="perp_perp_maker_taker_v1_11", actions=None, **over):
        profile = copy.deepcopy(load_profile(profile_name))
        if actions:
            profile["feed_health"]["actions"].update(actions)
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_fh")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        cfg.arb.quote_withdraw = False                               # validity is not the subject here (and never withdraws on an unmeasurable edge)
        for k, v in over.items():
            setattr(cfg.arb, k, v)
        return SessionReplay(cfg, profile, stream=stream_events)

    def health(self, rep):
        return [(e["venue"], e["stream"], e["previous"], e["state"], e["cause"]) for e in rep.session.ledger.events if e["event_type"] == "FEED_HEALTH_STATE"]

    def resting(self, rep):
        return [c for p in rep.session.oms.plans.values() for c in p.children if c.post_only and c.state.value in ("ACKNOWLEDGED", "PARTIAL")]

    def withdrawn(self, rep):
        return [e for e in rep.session.ledger.events if e["event_type"] == "QUOTE_WITHDRAWN" and str(e.get("reason", "")).startswith("feed_health")]

    def test_v1_10_builds_nothing(self):
        rep = self.replay(hedge_feed_stops(end_t=5.0), "perp_perp_maker_taker_v1_10", actions=None)
        rep.run()
        self.assertIsNone(rep.session.feed_health)
        self.assertNotIn("feed_health", rep.session.breaker_report())
        self.assertEqual(self.health(rep), [])
        self.assertNotIn("feed_health", rep.config_notes)

    def test_the_hedge_feed_goes_stale_with_a_quote_resting_observation_only_one_event_per_change_and_the_quote_stays(self):
        """Audit A1 1.4 gap 5, now on record: with the actions off (v1_11 as it is) a resting maker quote is NOT taken down when the hedge venue's feed goes silent. The state model records
        DEGRADED and then UNSAFE once each, with the alert context; nothing else changes."""
        rep = self.replay(hedge_feed_stops(stop_t=3.0, end_t=6.0), actions=OFF)    # ends before the quote's 15 s lifetime
        rep.run()
        self.assertEqual([m for m in self.health(rep) if m[0] == "BINANCE"], [("BINANCE", "book", "HEALTHY", "DEGRADED", "silence")])
        self.assertEqual(self.withdrawn(rep), [])
        self.assertTrue(self.resting(rep))                                           # the quote is still live with the hedge feed dead: the documented behaviour without an action
        (ev,) = [e for e in rep.session.ledger.events if e["event_type"] == "FEED_HEALTH_STATE" and e["venue"] == "BINANCE"]
        for key in ("confirmed_residual_base", "pending_hedge_qty", "execution_blocked_reason"):
            self.assertIn(key, ev)                                                   # a worsening is an alert and carries its context
        self.assertEqual(rep.session.feed_health_report()["actions"], OFF)
        self.assertIn("feed_health", rep.config_notes)

    def test_unsafe_after_five_seconds_and_one_recovery_after_the_feed_returns(self):
        rep = self.replay(hedge_feed_stops(stop_t=3.0, end_t=14.0, back_t=9.0), actions=OFF)
        rep.run()
        self.assertEqual([m for m in self.health(rep) if m[0] == "BINANCE"],
                         [("BINANCE", "book", "HEALTHY", "DEGRADED", "silence"), ("BINANCE", "book", "DEGRADED", "UNSAFE", "silence"), ("BINANCE", "book", "UNSAFE", "HEALTHY", "recovered")])
        r = rep.session.feed_health_report()
        self.assertEqual(r["feeds"]["BINANCE|SOL-USDT-PERP|book"]["episodes"], {"DEGRADED": 1, "UNSAFE": 1})
        self.assertEqual(r["counters"], {"to_DEGRADED": 1, "to_HEALTHY": 1, "to_UNSAFE": 1})

    def test_withdraw_on_degraded_takes_the_resting_quote_down_once_when_the_switch_is_on(self):
        rep = self.replay(hedge_feed_stops(stop_t=3.0, end_t=6.0), actions={"withdraw_quotes_on": "DEGRADED"})
        rep.run()
        self.assertEqual(len(self.withdrawn(rep)), 1)                                # one withdrawal, at the DEGRADED transition
        self.assertEqual(self.resting(rep), [])                                      # no quote is live after the transition
        self.assertEqual(rep.session.feed_health_counters["withdraw_actions"], 1)
        self.assertEqual(rep.session.feed_health_counters["quotes_withdrawn_by_feed_health"], 1)

    def test_withdraw_on_unsafe_waits_for_unsafe(self):
        rep = self.replay(hedge_feed_stops(stop_t=3.0, end_t=7.0), actions={"withdraw_quotes_on": "UNSAFE"})
        rep.run()
        self.assertEqual(self.withdrawn(rep), [])                                    # 4 s of silence: DEGRADED only
        rep = self.replay(hedge_feed_stops(stop_t=3.0, end_t=10.0), actions={"withdraw_quotes_on": "UNSAFE"})
        rep.run()
        self.assertEqual(len(self.withdrawn(rep)), 1)

    def test_block_new_quotes_holds_quoting_through_the_recovery_hold_when_the_switch_is_on(self):
        """While a book is stale the existing book gate already stops the strategy (so the switch adds nothing there). What it adds is everything the gate does not see: here the 2 s recovery hold
        after the feed returns (the gate resumes on the first fresh frame; the state model does not), and in live a delay, an own lag or an unsynced clock on a fresh book."""
        on = self.replay(hedge_feed_stops(stop_t=3.0, end_t=9.0, back_t=5.0), actions={**OFF, "block_new_quotes_on": "DEGRADED"})
        on.run()
        blocked = on.session.feed_health_counters.get("signals_blocked_by_feed_health", 0)
        self.assertGreater(blocked, 0)
        self.assertLessEqual(blocked, 2 * 21)                                        # only during the hold: about 2 s of book events on two venues at 10 per second each
        off = self.replay(hedge_feed_stops(stop_t=3.0, end_t=9.0, back_t=5.0), actions=OFF)
        off.run()
        self.assertNotIn("signals_blocked_by_feed_health", off.session.feed_health_counters)
        self.assertEqual(self.health(on), self.health(off))                          # the state model itself is the same with the action on or off



def maker_feed_stops(stop_t=3.0, end_t=6.0):
    """As hedge_feed_stops, but the MAKER venue (Bybit) goes silent while the hedge venue keeps updating."""
    ev = [snap(1.0, "bybit", 100.00, 100.30), snap(1.0, "binance", 100.30, 100.31)]
    t = 1.1
    while t < end_t:
        ev.append(snap(t, "binance", 100.30, 100.31))
        if t < stop_t:
            ev.append(snap(t + 0.01, "bybit", 100.00, 100.30))
        t = round(t + 0.1, 6)
    return sorted(ev, key=lambda e: (e.exchange_ts, e.venue))


@unittest.skipUnless(HAVE_SLICES, "March slices not available (the profile needs a data root)")
class OwnerActions(SessionWiring):
    """Queue item (d), owner decisions of 16 Nov, as v1_11 carries them: withdraw on the HEDGE feed DEGRADED, no new quotes on either feed DEGRADED, UNSAFE cancels and pauses, OWN_LAG blocks."""

    def test_the_hedge_feed_degraded_withdraws_the_resting_quote_once(self):
        rep = self.replay(hedge_feed_stops(stop_t=3.0, end_t=6.0))
        rep.run()
        self.assertEqual(len(self.withdrawn(rep)), 1)
        self.assertIn(":DEGRADED:BINANCE:", self.withdrawn(rep)[0]["reason"])
        self.assertEqual(self.resting(rep), [])

    def test_the_maker_feed_degraded_blocks_new_quotes_but_withdraws_nothing(self):
        rep = self.replay(maker_feed_stops(stop_t=3.0, end_t=4.5))                  # Bybit silent 1.5 s: DEGRADED, not UNSAFE
        rep.run()
        self.assertEqual([m[:4] for m in self.health(rep) if m[0] == "BYBIT"], [("BYBIT", "book", "HEALTHY", "DEGRADED")])
        self.assertEqual(self.withdrawn(rep), [])                                    # the scope is the hedge venue: a maker-feed DEGRADED is not a feed-health withdrawal (the book gate's own rules act on a stale maker book, as before)
        self.assertTrue(rep.session._feed_health_blocks(rep.last_ns))                # and no new quote may go out while it is DEGRADED (the book gate also blocks a stale book: the two agree here)

    def test_unsafe_cancels_every_resting_quote_and_pauses_even_with_no_level_of_its_own(self):
        rep = self.replay(hedge_feed_stops(stop_t=3.0, end_t=9.5), actions={**OFF, "unsafe": "cancel_quotes_and_pause"})       # the hedge feed silent > 5 s: UNSAFE; no DEGRADED action set
        rep.run()
        self.assertTrue(any(m[:4] == ("BINANCE", "book", "DEGRADED", "UNSAFE") for m in self.health(rep)))
        self.assertEqual(len(self.withdrawn(rep)), 1)
        self.assertIn(":UNSAFE:BINANCE:", self.withdrawn(rep)[0]["reason"])           # at UNSAFE, not at DEGRADED
        self.assertEqual(self.resting(rep), [])
        self.assertTrue(rep.session._feed_health_blocks(rep.last_ns))                # and new quotes pause while it is UNSAFE
        off = self.replay(hedge_feed_stops(stop_t=3.0, end_t=9.5), actions=OFF)
        off.run()
        self.assertEqual(self.withdrawn(off), [])

    def test_own_lag_blocks_new_quotes(self):
        rep = self.replay(hedge_feed_stops(stop_t=99.0, end_t=3.0), actions={**OFF, "own_lag": "no_new_quotes"})
        rep.session.feed_health.own_lag_active = True                                # our processing is behind (in live: the arrival stamp; set here directly)
        self.assertTrue(rep.session._feed_health_blocks(1))
        self.assertEqual(rep.session.feed_health_counters["signals_blocked_by_own_lag"], 1)
        rep.session.feed_health.own_lag_active = False
        self.assertFalse(rep.session._feed_health_blocks(2))

    def test_the_new_action_keys_are_validated_and_default_to_the_w1_behaviour(self):
        good = {"delay_degraded_ms": 500, "delay_unsafe_ms": 2000, "silence_degraded_ms": 500, "silence_unsafe_ms": 5000, "own_lag_ms": 100, "recover_s": 2}
        self.assertEqual({k: v for k, v in feed_health_from_profile({"feed_health": dict(good)})["actions"].items()}, OFF)
        for bad in ({"withdraw_quotes_scope": "maker"}, {"unsafe": "flatten"}, {"own_lag": "slow"}):
            with self.assertRaises(ValueError):
                feed_health_from_profile({"feed_health": {**good, "actions": bad}})


class OwnLagPerVenue(unittest.TestCase):
    """12 Dec, C2: the monitor keeps the own lag per venue, from that venue's book messages."""

    def test_the_lag_of_one_venue_is_not_the_lag_of_the_other(self):
        m = FeedHealthMonitor(policy(own_lag_ns=20 * MS))
        m.observe("BINANCE", "SOL", "book", receive_ts_ns=0, now_ns=30 * MS, corrected_delay_ns=0)
        m.observe("BYBIT", "SOL", "book", receive_ts_ns=30 * MS, now_ns=31 * MS, corrected_delay_ns=0)
        self.assertEqual((m.own_lag_book_ns, m.own_lag_active), ({"BINANCE": 30 * MS, "BYBIT": MS}, False))       # the old flag is the last message's, whatever its venue
        m.observe("BINANCE", "SOL", "trade", receive_ts_ns=31 * MS, now_ns=31 * MS, corrected_delay_ns=0, check_silence=False)
        self.assertEqual(m.own_lag_book_ns["BINANCE"], 30 * MS)                       # a trade says nothing about the book


@unittest.skipUnless(HAVE_SLICES, "March slices not available (the profile needs a data root)")
class OwnLagOnTheHedgeVenue(SessionWiring):
    """12 Dec, C2 (feed_health.actions.own_lag no_new_quotes_hedge_venue / withdraw_quotes, in no profile): the rule reads the HEDGE venue's lag."""

    def run_with_lag(self, action, lag_ms, host_queue=True, stream=None, limit=20):
        """Both books every 100 ms and one Bybit bid resting from the start; `lag_ms(venue, session seconds)` is the lag a live feed would report."""
        import dataclasses
        kinds = ("book", "trade", "derivative", "report", "timer")
        zero = {"service_ms": dict.fromkeys(kinds, 0), "request_ms": dict.fromkeys(("quote", "amend", "cancel", "hedge", "hedge_asked", "ask"), [[0, 0]]),
                "reply_ms": {v: dict.fromkeys(("SUBMIT", "REPLACE", "CANCEL", "QUERY", "QUERY_FILL"), 0) for v in ("bybit", "binance")}, "requests": "on_loop", "order": "arrival", "ties": "fill_first", "source": "ASSUMED: zero", "host": "test-host"}
        profile = copy.deepcopy(load_profile("perp_perp_maker_taker_v1_11"))
        profile["feed_health"]["actions"].update({**OFF, "own_lag": action})
        profile["feed_health"]["own_lag_ms"] = limit
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_fh")
        cfg.arb.max_position_base, cfg.arb.participation_max, cfg.arb.quote_withdraw = 1.0, 0.0, False
        if host_queue:
            cfg.timing = dataclasses.replace(cfg.timing, host="test-host", host_queue=zero)
        rep = SessionReplay(cfg, profile, stream=stream or hedge_feed_stops(stop_t=99.0, end_t=5.0))
        first = []

        def lag(venue):
            now = rep.session.last_event_ts_ns
            first.append(now) if not first and now else None
            got = lag_ms(venue, (now - first[0]) / S if first else 0.0)
            return {"lag_ns": None if got is None else int(got * MS), "queued_frames": 0}
        rep.session.feed_lag_provider = lag
        rep.run()
        return rep

    behind = staticmethod(lambda venue, s: 25 if venue == "BINANCE" and 1.0 <= s < 2.0 else 0)

    def quotes(self, rep):
        return [c for p in rep.session.oms.plans.values() for c in p.children if c.post_only]

    def test_the_quote_is_withdrawn_once_and_no_new_one_is_made_until_the_lag_is_gone(self):
        rep = self.run_with_lag("withdraw_quotes", self.behind)
        self.assertEqual([e["reason"] for e in self.withdrawn(rep)], ["feed_health:own_lag:BINANCE"])
        c = rep.session.feed_health_counters
        self.assertEqual((c["quotes_withdrawn_by_own_lag"], rep.session.quotes_withdrawn), (1, 1))
        self.assertGreater(c["signals_blocked_by_own_lag"], 10)                      # one second of book events
        self.assertEqual((len(self.quotes(rep)), len(self.resting(rep))), (2, 1))      # the second quote, after the lag

    def test_no_new_quotes_hedge_venue_leaves_the_resting_quote(self):
        rep = self.run_with_lag("no_new_quotes_hedge_venue", self.behind)
        self.assertEqual((self.withdrawn(rep), len(self.quotes(rep)), len(self.resting(rep))), ([], 1, 1))
        rep = self.run_with_lag("no_new_quotes_hedge_venue", lambda venue, s: 25 if venue == "BINANCE" else 0)
        self.assertEqual(self.quotes(rep), [])

    def test_the_maker_venues_lag_and_a_lag_at_the_limit_do_nothing(self):
        for lag in (lambda venue, s: 25 if venue == "BYBIT" else 0, lambda venue, s: 20):
            rep = self.run_with_lag("withdraw_quotes", lag)
            self.assertEqual((self.withdrawn(rep), len(self.resting(rep)), rep.session.feed_health_counters.get("signals_blocked_by_own_lag", 0)), ([], 1, 0))

    def test_without_a_live_reading_the_monitors_lag_of_the_venue_is_used(self):
        rep = self.run_with_lag("withdraw_quotes", lambda venue, s: None)
        self.assertEqual(self.withdrawn(rep), [])
        rep.session.feed_health.own_lag_book_ns["BINANCE"] = 25 * MS
        self.assertTrue(rep.session._feed_health_blocks(rep.last_ns))
        rep.session._withdraw_for_own_lag(rep.last_ns)
        self.assertEqual(len(self.withdrawn(rep)), 1)

    def test_a_hedge_is_sent_while_the_venue_is_behind(self):
        """A quote filled while the rule holds: the hedge goes out (nothing here may hold a hedge, an unwind or a cancel)."""
        import test_session_replay as t
        print_through = t.timed(2.5, "bybit", t.TRADE, {"exchange_ts": 2.5, "price": "100.24", "volume": "30", "side": "sell"})       # a sell print through the resting bid at 100.247
        stream = sorted([*hedge_feed_stops(stop_t=99.0, end_t=5.0), print_through], key=lambda e: (e.exchange_ts, e.venue))
        rep = self.run_with_lag("no_new_quotes_hedge_venue", lambda venue, s: 90 if venue == "BINANCE" and s > 0.5 else 0, stream=stream)
        kids = [c for p in rep.session.oms.plans.values() for c in p.children if c.filled_quantity]
        self.assertEqual([(c.venue, c.order_role) for c in kids], [("BYBIT", "PRIMARY"), ("BINANCE", "HEDGE")])
        self.assertEqual(kids[0].filled_quantity, kids[1].filled_quantity)
        self.assertEqual(len(self.quotes(rep)), 1)                                    # and no new quote after it

    def test_a_quote_waiting_in_the_order_gateway_is_dropped_while_the_venue_is_behind(self):
        from types import SimpleNamespace as N
        rep = self.run_with_lag("no_new_quotes_hedge_venue", lambda venue, s: 0)
        (quote,) = self.resting(rep)
        request = N(order_id=quote.order_id, parent_order_id=next(p.parent_id for p in rep.session.oms.plans.values() if quote in p.children), venue=quote.venue, price=quote.limit_price)
        self.assertIsNone(rep.session._quote_retest(request, rep.last_ns))
        rep.session.feed_lag_provider = lambda venue: {"lag_ns": 25 * MS if venue == "BINANCE" else 0, "queued_frames": 1}
        self.assertEqual(rep.session._quote_retest(request, rep.last_ns), "feed_health:own_lag:BINANCE")

    def test_a_replay_without_the_host_queue_is_refused_and_no_profile_has_the_new_values(self):
        with self.assertRaisesRegex(ValueError, "host_queue"):
            self.run_with_lag("withdraw_quotes", self.behind, host_queue=False)
        for path in sorted((Path(__file__).resolve().parents[1] / "profiles").glob("*.yaml")):
            for value in ("no_new_quotes_hedge_venue", "own_lag: withdraw_quotes"):
                self.assertNotIn(value, path.read_text(), path.name)


class BookHealthSummary(unittest.TestCase):
    """BOOK SANITY item 4 (owner 3 Dec): the daily per-venue book-health page from the recorder's session manifests (cycle_report.book_health)."""

    @staticmethod
    def manifest(started_ns, *, disconnects=0, gaps=0, ok=0, mismatch=0, state="VALID", name="live_manifest.json"):
        venue = {"connection_attempts": 2, "connections": 2, "disconnects": disconnects, "reconnects": disconnects, "stale_disconnects": 0, "book_syncs": 5,
                 "resyncs": 1, "reconciles_ok": ok, "reconcile_mismatches": mismatch, "reconcile_deep_diffs": 0, "reconcile_fetch_errors": 0, "reconcile_skipped": 0}
        book = {"state": state, "stats": {"snapshots": 2, "resyncs": 1, "gaps": gaps, "checksum_failures": 0, "crossed_or_locked": 0, "stale_transitions": 4}}
        return name, {"session_id": f"s{started_ns}", "service": {"started_ts_ns": started_ns, "stopped_ts_ns": started_ns + 3600 * S, "duration_ns": 3600 * S,
                                                                   "venues": {"BYBIT": venue, "BINANCE": dict(venue)}, "books": {"BYBIT": book, "BINANCE": dict(book)}}}

    def write(self, root, sid, doc):
        import json
        d = root / sid
        d.mkdir(parents=True)
        (d / doc[0]).write_text(json.dumps(doc[1]))

    def test_sums_per_venue_for_one_date_and_flags(self):
        import tempfile
        from crypto_stat_arb.cycle_report import book_health, render_book_health_markdown
        day = 1_796_169_600 * S                      # 2026-12-02 00:00 UTC
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write(root, "a", self.manifest(day + 60 * S, disconnects=1, ok=10))
            self.write(root, "b", self.manifest(day + 7200 * S, gaps=2, ok=5, mismatch=1, state="GAP_DETECTED", name="catalog.json"))
            self.write(root, "c", self.manifest(day + 86_400 * S, disconnects=9))        # the next day: left out
            r = book_health(root, "2026-12-02")
            self.assertEqual(len(r["sessions"]), 2)
            by = r["venues"]["BYBIT"]
            self.assertEqual((by["sessions"], by["disconnects"], by["book_gaps"], by["reconciles_ok"], by["reconcile_mismatches"]), (2, 1, 2, 15, 1))
            self.assertEqual(by["rest_checks_made"], 16)
            self.assertEqual(by["rest_cross_check"], "ran")
            self.assertEqual(by["status"], "CHECK")
            self.assertTrue(any("sequence gaps" in f for f in by["flags"]))
            self.assertTrue(any("not VALID" in f for f in by["flags"]))
            md = render_book_health_markdown(r)
            self.assertIn("| Sequence gaps | 2 | 2 |", md)
            self.assertIn("NOT_RECORDED", md)

    def test_a_quiet_day_is_ok_and_no_checks_says_so(self):
        import tempfile
        from crypto_stat_arb.cycle_report import book_health
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write(root, "a", self.manifest(1_796_169_600 * S))
            r = book_health(root, None)
            self.assertEqual(r["venues"]["BINANCE"]["status"], "OK")
            self.assertTrue(r["venues"]["BINANCE"]["rest_cross_check"].startswith("no checks recorded"))
            self.assertEqual(book_health(root, "2026-11-30")["venues"], {})


if __name__ == "__main__":
    unittest.main()
