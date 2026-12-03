import json
from pathlib import Path
import tempfile
import unittest

from crypto_stat_arb.alerting import AlertType
from crypto_stat_arb.monitoring import MonitoringThresholds, PipelineMonitor


class AlertOwnershipTests(unittest.TestCase):
    def report(self, **overrides):
        values = {
            "mode": "LIVE", "generated_ts_ns": 100,
            "correlation_id": "forced-alert-test",
            "job": {"state": "RUNNING", "mode": "CONTINUOUS"},
            "data": {"event_count": 1},
            "partitions": {"total": 1, "complete": 1, "completeness": 1.0,
                           "rejected": 0},
            "books": {"BINANCE": {"state": "VALID", "age_ns": 1, "gaps": 0}},
            "versions": {"schema_mismatches": 0},
            "performance": {"replay_events_per_second": 0},
            "live": {"reconnects": 0, "stale_disconnects": 0,
                     "persistence_lag_ns": 1},
        }
        values.update(overrides)
        return PipelineMonitor(MonitoringThresholds()).build(**values)

    def test_forced_alert_matrix_assigns_owner_severity_and_response(self):
        forced = tuple(x.value for x in (
            AlertType.FAILED_INGESTION, AlertType.INVALID_BOOK,
            AlertType.REPLAY_FAILURE, AlertType.RISK_BREACH,
        ))
        report = self.report(forced_alert_types=forced)
        by_type = {row["alert_type"]: row for row in report["alerts"]}
        self.assertEqual(set(by_type), set(forced))
        for row in by_type.values():
            self.assertTrue(row["owner"].endswith("-owner"))
            self.assertIn(row["severity"], {"HIGH", "CRITICAL"})
            self.assertGreater(row["response_target_minutes"], 0)
            self.assertTrue(row["response_expectation"])
            self.assertEqual(row["coverage"], "RESEARCH_HOURS")
            self.assertTrue(row["forced_test"])
        self.assertEqual(report["health"], "CRITICAL")

    def test_failed_job_is_classified_by_ingestion_or_replay_mode(self):
        live = self.report(job={"state": "FAILED", "error": "socket exhausted"})
        replay = self.report(
            mode="REPLAY", job={"state": "FAILED", "error": "bad checkpoint"},
            performance={"replay_events_per_second": 2},
        )
        self.assertIn("FAILED_INGESTION", {x["alert_type"] for x in live["alerts"]})
        self.assertIn("REPLAY_FAILURE", {x["alert_type"] for x in replay["alerts"]})

    def test_invalid_book_and_risk_breach_have_named_owners(self):
        report = self.report(
            books={"BINANCE": {"state": "GAP_DETECTED", "age_ns": 1, "gaps": 1}},
            strategy_execution={
                "orders": {}, "residual": {}, "latency": {}, "rate_limits": {},
                "connectors": {}, "kill_switch": {"state": "ACTIVE"},
            },
        )
        relevant = [x for x in report["alerts"] if x["alert_type"] in {
            "INVALID_BOOK", "RISK_BREACH",
        }]
        self.assertTrue(relevant)
        self.assertTrue(all(x["owner"] for x in relevant))

    def test_forced_alert_is_machine_readable_and_exported(self):
        report = self.report(forced_alert_types=("RISK_BREACH",))
        with tempfile.TemporaryDirectory() as directory:
            json_path = Path(directory) / "pipeline_monitoring.json"
            prom_path = Path(directory) / "pipeline_metrics.prom"
            PipelineMonitor.write(report, json_path, prom_path)
            loaded = json.loads(json_path.read_text())
            self.assertTrue(loaded["alerts"][0]["forced_test"])
            prometheus = prom_path.read_text()
            self.assertIn("crypto_pipeline_alerts{", prometheus)
            self.assertIn('owner="paper-risk-owner"', prometheus)


if __name__ == "__main__":
    unittest.main()


class P10OutboundAlerts(unittest.TestCase):
    """P10 fix 1 (owner 3 Dec: "fix all the P10 alarm issues"; destination "Telegram"): alarm-type ledger events leave the process. operations.alerts_outbound OFF; "file" = <run_dir>/alerts.jsonl;
    "telegram" = the file plus the Telegram Bot API, token and chat id from the environment only, host api.telegram.org only, one message per alarm name per 60 s (ASSUMED, repeats counted), a
    failed send counted and never raised. The message: event, venue, UTC time, a short reason; no order or parent ids. Fakes only: no real request is made here."""

    def row(self, event="BREAKER_TRIP", ts=1_800_000_000_000_000_000, **kw):
        return {"event_type": event, "ts_ns": ts, "venue": "BINANCE", "reason": "consecutive_failures: 3 >= 3", "order_id": "o-secret", "parent_id": "p-secret", **kw}

    def test_only_alarm_events_are_kept_and_ids_never_leave(self):
        from crypto_stat_arb.alerting import alert_record
        self.assertIsNone(alert_record({"event_type": "FILL", "ts_ns": 1}))
        rec = alert_record(self.row())
        self.assertEqual((rec["event"], rec["venue"], rec["reason"]), ("BREAKER_TRIP", "BINANCE", "consecutive_failures: 3 >= 3"))
        self.assertTrue(rec["ts_utc"].endswith("Z"))
        self.assertNotIn("o-secret", json.dumps(rec)); self.assertNotIn("p-secret", json.dumps(rec))

    def test_file_sink_and_telegram_sink_with_a_fake_http(self):
        import tempfile
        from pathlib import Path
        from crypto_stat_arb.alerting import OutboundAlerts, outbound_alerts
        calls = []

        def http(url, body, timeout):
            calls.append((url, json.loads(body)))
            return 200
        env = {"CMFT_TELEGRAM_BOT_TOKEN": "123:TOKEN", "CMFT_TELEGRAM_CHAT_ID": "-42"}
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(outbound_alerts({}, Path(tmp)))                                         # OFF: nothing built
            out = outbound_alerts({"alerts_outbound": "telegram"}, Path(tmp), environ=env, http=http, clock=lambda: 1000.0)
            self.assertIsInstance(out, OutboundAlerts)
            out.on_ledger_event(self.row())
            out.on_ledger_event(self.row())                                                          # same alarm within 60 s: kept in the file, not re-sent
            out.on_ledger_event({"event_type": "FILL", "ts_ns": 1})
            lines = (Path(tmp) / "alerts.jsonl").read_text().splitlines()
            self.assertEqual(len(lines), 2)
            self.assertEqual(len(calls), 1)
            url, body = calls[0]
            self.assertTrue(url.startswith("https://api.telegram.org/bot123:TOKEN/sendMessage"))
            self.assertEqual(body["chat_id"], "-42")
            self.assertIn("BREAKER_TRIP", body["text"]); self.assertNotIn("o-secret", body["text"])
            st = out.stats()
            self.assertEqual((st["telegram"]["sent"], st["telegram"]["suppressed"]), (1, 1))
            self.assertNotIn("TOKEN", json.dumps(st))                                                 # the token is never reported

    def test_refusals_and_a_failed_send_never_raises(self):
        import tempfile
        from pathlib import Path
        from crypto_stat_arb.alerting import TelegramAlertSink, outbound_alerts
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "CMFT_TELEGRAM_BOT_TOKEN"):
                outbound_alerts({"alerts_outbound": "telegram"}, Path(tmp), environ={})
            with self.assertRaisesRegex(ValueError, "alerts_outbound"):
                outbound_alerts({"alerts_outbound": "slack"}, Path(tmp), environ={})
            only_file = outbound_alerts({"alerts_outbound": "file"}, Path(tmp), environ={})
            only_file.on_ledger_event(self.row())
            self.assertEqual(only_file.stats()["sinks"], ["file"])

            def boom(url, body, timeout):
                raise OSError("network down")
            t = TelegramAlertSink(environ={"CMFT_TELEGRAM_BOT_TOKEN": "1:T", "CMFT_TELEGRAM_CHAT_ID": "7"}, http=boom, clock=lambda: 0.0)
            self.assertFalse(t.send({"event": "HEDGE_ALARM", "venue": "BYBIT", "ts_utc": "x", "reason": "r"}))
            self.assertEqual(t.stats()["failed"], 1)
            with self.assertRaisesRegex(ValueError, "api.telegram.org"):
                TelegramAlertSink(environ={"CMFT_TELEGRAM_BOT_TOKEN": "1:T", "CMFT_TELEGRAM_CHAT_ID": "7"}, base_url="https://evil.example/bot")
