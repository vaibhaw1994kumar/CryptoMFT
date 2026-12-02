"""7b: perpetuals are polled on their own endpoints, so settling or delisting is seen."""

from decimal import Decimal
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from crypto_stat_arb import cli

from crypto_stat_arb.config import load_config
from crypto_stat_arb.instrument_status import InstrumentStatusPoller

ROOT = Path(__file__).parents[1]
PERP = "BTC-USDT-PERP"
SPOT = "BTC-USDT-SPOT"


def binance_futures(status="TRADING", tick="0.10", min_notional="100"):
    return {"symbols": [
        {"symbol": "ETHUSDT", "status": "TRADING", "filters": []},
        {"symbol": "BTCUSDT", "status": status, "contractType": "PERPETUAL", "filters": [
            {"filterType": "PRICE_FILTER", "tickSize": tick},
            {"filterType": "LOT_SIZE", "stepSize": "0.001", "minQty": "0.001"},
            {"filterType": "MIN_NOTIONAL", "notional": min_notional},
        ]},
    ]}


def bybit_linear(status="Trading"):
    return {"retCode": 0, "result": {"category": "linear", "list": [{
        "symbol": "BTCUSDT", "status": status, "contractType": "LinearPerpetual",
        "priceFilter": {"tickSize": "0.10"},
        "lotSizeFilter": {"qtyStep": "0.001", "minOrderQty": "0.001", "minNotionalValue": "5"},
    }]}}


class Endpoints:
    def __init__(self, binance=None, bybit=None):
        self.binance, self.bybit, self.urls = binance or binance_futures(), bybit or bybit_linear(), []

    def __call__(self, url):
        self.urls.append(url)
        return self.binance if "binance" in url else self.bybit


class PerpetualStatusPollTests(unittest.TestCase):
    def poller(self, endpoints):
        cfg, _ = load_config(ROOT / "config/perp_research.json")
        poller = InstrumentStatusPoller(cfg.instruments, {"BINANCE": (PERP, "BTCUSDT"), "BYBIT": (PERP, "BTCUSDT")},
                                        http_get=endpoints)
        return cfg, poller

    def test_perpetuals_use_the_futures_and_linear_endpoints(self):
        endpoints = Endpoints()
        _, poller = self.poller(endpoints)
        fetched = poller.fetch()
        self.assertEqual(endpoints.urls, ["https://fapi.binance.com/fapi/v1/exchangeInfo",
                                          "https://api.bybit.com/v5/market/instruments-info?category=linear&symbol=BTCUSDT"])
        self.assertEqual(fetched["BINANCE"]["min_notional"], "100")       # USD-M MIN_NOTIONAL "notional"
        self.assertEqual(fetched["BYBIT"]["quantity_step"], "0.001")      # linear qtyStep
        self.assertEqual({row["status"] for row in fetched.values()}, {"TRADING"})

    def test_a_settling_or_delivering_contract_changes_the_instrument_status(self):
        cfg, poller = self.poller(Endpoints(binance_futures(status="SETTLING"), bybit_linear(status="Delivering")))
        changes = poller.poll(5_000)
        self.assertEqual(sorted(change["venue"] for change in changes), ["BINANCE", "BYBIT"])
        self.assertEqual(cfg.instruments.get("BINANCE", PERP, 5_000).status, "SETTLING")
        self.assertEqual(cfg.instruments.get("BYBIT", PERP, 5_000).status, "DELIVERING")
        self.assertEqual(cfg.instruments.get("BINANCE", PERP, 4_999).status, "TRADING")     # history kept

    def test_a_rule_change_on_the_futures_endpoint_is_applied(self):
        cfg, poller = self.poller(Endpoints(binance_futures(tick="0.20", min_notional="50")))
        poller.poll(5_000)
        spec = cfg.instruments.get("BINANCE", PERP, 5_000)
        self.assertEqual((spec.tick_size, spec.min_notional), (Decimal("0.20"), Decimal("50")))

    def test_a_contract_missing_from_exchange_info_is_a_poll_failure(self):
        _, poller = self.poller(Endpoints(binance={"symbols": [{"symbol": "ETHUSDT", "status": "TRADING"}]}))
        with self.assertRaisesRegex(ValueError, "does not list BTCUSDT"):
            poller.fetch()

    def test_spot_instruments_still_use_the_spot_endpoints(self):
        cfg, _ = load_config(ROOT / "config/research.json")
        urls = []

        def http_get(url):
            urls.append(url)
            if "binance" in url:
                return {"symbols": [{"status": "TRADING", "filters": []}]}
            return {"retCode": 0, "result": {"list": [{"status": "Trading", "priceFilter": {}, "lotSizeFilter": {}}]}}

        InstrumentStatusPoller(cfg.instruments, {"BINANCE": (SPOT, "BTCUSDT"), "BYBIT": (SPOT, "BTCUSDT")},
                               http_get=http_get).fetch()
        self.assertEqual(urls, ["https://api.binance.com/api/v3/exchangeInfo?symbol=BTCUSDT",
                                "https://api.bybit.com/v5/market/instruments-info?category=spot&symbol=BTCUSDT"])


class LivePaperCliTests(unittest.TestCase):
    def paper_session(self, *extra):
        captured = {}

        async def capture(service, runner):
            captured["paper"] = runner.__self__          # the LivePaperSession, not run
            return {}

        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(cli, "_run_with_signals", capture), \
                mock.patch.object(cli, "_print_live_result", lambda result: None), \
                mock.patch.object(sys, "argv", ["cli", "live-paper", "--config", str(ROOT / "config/perp_research.json"),
                                                "--output-dir", directory, "--binance-market", "linear",
                                                "--bybit-market", "linear", *extra]):
            cli.main()
            paper = captured["paper"]
            # Never run: release what the session opened so Windows can remove the directory.
            paper._timestamps.close()
            paper.service.recorder.abort()
            paper.service.ohlc_writer.close()
            paper.service.ltp_writer.close()
        return paper

    def test_perpetual_paper_runs_poll_instrument_status(self):
        poller = self.paper_session().status_poller
        self.assertIsNotNone(poller)                    # used to be spot-only
        self.assertEqual(poller.symbols, {"BINANCE": (PERP, "BTCUSDT"), "BYBIT": (PERP, "BTCUSDT")})

    def test_polling_can_still_be_disabled(self):
        self.assertIsNone(getattr(self.paper_session("--status-poll-seconds", "0"), "status_poller", None))



class LearnedTimeTests(unittest.TestCase):
    """15 Oct gap order B1 (REF03, 3 Dec): each instrument revision records WHEN it was learned beside its effective time; with the switch on, a lookup at a
    decision time uses only revisions learned by then. Off (the default): exactly as before."""

    def master(self):
        from test_execution import instruments
        return instruments()

    def test_the_learned_time_is_recorded_beside_the_effective_time(self):
        m = self.master()
        m.apply_status("BYBIT", "BTC-USDT-SPOT", effective_from_ns=100, source="test", tick_size=Decimal("0.5"), learned_ts_ns=250)
        self.assertEqual(m.learned_at("BYBIT", "BTC-USDT-SPOT", 100), 250)
        self.assertEqual(m.status_events[-1]["learned_ts_ns"], 250)
        m.apply_status("BYBIT", "BTC-USDT-SPOT", effective_from_ns=300, source="test", tick_size=Decimal("1"))
        self.assertNotIn("learned_ts_ns", m.status_events[-1])                   # not given: the row is exactly as before
        self.assertIsNone(m.learned_at("BYBIT", "BTC-USDT-SPOT", 300))

    def test_off_a_revision_is_used_from_its_effective_time(self):
        m = self.master()
        m.apply_status("BYBIT", "BTC-USDT-SPOT", effective_from_ns=100, source="test", tick_size=Decimal("0.5"), learned_ts_ns=250)
        self.assertEqual(m.get("BYBIT", "BTC-USDT-SPOT", 200).tick_size, Decimal("0.5"))

    def test_on_a_revision_learned_after_the_decision_is_not_used(self):
        m = self.master()
        m.use_learned_time = True
        m.apply_status("BYBIT", "BTC-USDT-SPOT", effective_from_ns=100, source="test", tick_size=Decimal("0.5"), learned_ts_ns=250)
        self.assertEqual(m.get("BYBIT", "BTC-USDT-SPOT", 200).tick_size, Decimal("0.10"))       # effective at 100 but learned at 250: not known at 200
        self.assertEqual(m.get("BYBIT", "BTC-USDT-SPOT", 260).tick_size, Decimal("0.5"))
        self.assertEqual(m.get("BYBIT", "BTC-USDT-SPOT").tick_size, Decimal("0.5"))             # no decision time: the latest, as before

    def test_revisions_learned_out_of_order_build_on_the_one_in_force(self):
        """The review's case: with the switch on, a revision effective at 200 but learned FIRST must still be built on the one effective at 100, learned later."""
        m = self.master()
        m.use_learned_time = True
        m.apply_status("BYBIT", "BTC-USDT-SPOT", effective_from_ns=100, source="test", tick_size=Decimal("0.5"), learned_ts_ns=500)
        m.apply_status("BYBIT", "BTC-USDT-SPOT", effective_from_ns=200, source="test", min_quantity=Decimal("0.01"), learned_ts_ns=150)
        latest = m.get("BYBIT", "BTC-USDT-SPOT")
        self.assertEqual((latest.tick_size, latest.min_quantity), (Decimal("0.5"), Decimal("0.01")))          # the tick change is not lost

    def test_the_poller_and_the_recorded_log_carry_the_learned_time(self):
        import json, tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from crypto_stat_arb.runner import apply_recorded_instrument_status
        m = self.master()
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "events.jsonl"
            log.write_text(json.dumps({"record_type": "INSTRUMENT_STATUS", "venue": "BYBIT", "instrument_id": "BTC-USDT-SPOT", "effective_from_ns": 100,
                                       "learned_ts_ns": 400, "source": "BYBIT_PUBLIC_REST", "changes": {"tick_size": "0.5"}}) + "\n")
            self.assertEqual(apply_recorded_instrument_status(SimpleNamespace(instruments=m), log), 1)
        self.assertEqual(m.learned_at("BYBIT", "BTC-USDT-SPOT", 100), 400)

    def test_a_config_event_may_name_when_it_was_learned(self):
        from crypto_stat_arb.config_schema import validate_config_keys
        raw = json.loads((ROOT / "config" / "research.json").read_text())
        raw["instrument_status_events"] = [{"venue": "BYBIT", "instrument_id": raw["instruments"][0]["instrument_id"], "effective_from": "2030-01-01T00:00:00Z",
                                            "learned_at": "2030-01-02T00:00:00Z", "tick_size": "0.5"}]
        raw["instrument_revisions"] = {"use_learned_time": True}
        validate_config_keys(raw)


if __name__ == "__main__":
    unittest.main()
