import json
from pathlib import Path
import tempfile
import unittest

from crypto_stat_arb.canonical import (
    CallbackEventSink,
    CanonicalEventDispatcher,
    CanonicalEventRecorder,
    validate_canonical_event,
)
from crypto_stat_arb.adapters import normalize_binance_depth
from crypto_stat_arb.models import MarketEvent


ROOT = Path(__file__).parents[1]


class CanonicalEnvelopeTests(unittest.TestCase):
    def load_sample(self, venue: str) -> MarketEvent:
        row = json.loads(
            (ROOT / "tests" / "fixtures" / f"{venue}_book_snapshot.json").read_text()
        )
        return MarketEvent.from_dict(row)

    def test_published_samples_have_complete_envelopes(self):
        for venue in ("binance", "bybit"):
            event = self.load_sample(venue)
            validate_canonical_event(event)
            self.assertEqual(event.schema_version, "1.2.0")
            self.assertGreater(event.source_ts_ns, 0)
            self.assertTrue(event.raw_ref)

    def test_same_immutable_object_reaches_strategy_and_recorder(self):
        event = self.load_sample("binance")
        strategy_object_ids = []
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.jsonl"
            with CanonicalEventRecorder(path) as recorder:
                recorder_object_ids = []
                original = recorder.on_event

                def observed(candidate):
                    recorder_object_ids.append(id(candidate))
                    original(candidate)

                recorder.on_event = observed
                dispatcher = CanonicalEventDispatcher((
                    CallbackEventSink(lambda candidate: strategy_object_ids.append(id(candidate))),
                    recorder,
                ))
                dispatcher.dispatch(event)
            self.assertEqual(strategy_object_ids, [id(event)])
            self.assertEqual(recorder_object_ids, [id(event)])
            recorded = json.loads(path.read_text())
            self.assertEqual(recorded["event_id"], event.event_id)
            self.assertEqual(recorded["raw_ref"], event.raw_ref)

    def test_live_or_paper_delivery_requires_raw_reference(self):
        event = MarketEvent.from_dict({
            "event_type": "CONTROL", "venue": "BINANCE", "instrument_id": "BTC-USDT-SPOT",
            "source_ts_ns": 1, "exchange_ts_ns": 1, "receive_ts_ns": 1, "sequence": 1,
            "adapter_version": "test-v1",
        })
        with self.assertRaisesRegex(ValueError, "raw_ref"):
            validate_canonical_event(event)

    def test_negative_receive_latency_is_flagged(self):
        event = normalize_binance_depth(
            {"s": "BTCUSDT", "u": 7, "E": 2000, "b": [], "a": []},
            1_000_000_000,
            lambda _venue, _symbol: "BTC-USDT-SPOT",
            raw_ref="raw-7",
        )
        self.assertIn("NEGATIVE_RECEIVE_LATENCY", event.quality_flags)
        schema = json.loads((ROOT / "docs" / "schemas" / "canonical_event_envelope.schema.json").read_text())
        self.assertIn("quality_flags", schema["required"])
        self.assertEqual(schema["properties"]["schema_version"]["enum"], ["1.2.0", "1.3.0"])         # B5 (3 Dec): 1.3.0 adds the connection epoch and reference-data version



class EnvelopeEpochAndReferenceVersionTests(unittest.TestCase):
    """15 Oct gap order B5 (DAT03, 3 Dec): connection epoch and reference-data version on the event envelope, ADDITIVE, schema 1.3.0. Old recordings still load."""

    def test_an_old_row_loads_with_defaults(self):
        row = json.loads((ROOT / "tests" / "fixtures" / "bybit_book_snapshot.json").read_text())
        self.assertNotIn("connection_epoch", row)
        event = MarketEvent.from_dict(row)
        self.assertEqual((event.connection_epoch, event.reference_data_version, event.schema_version), (0, "", "1.2.0"))

    def test_the_new_fields_round_trip_for_books_and_trades(self):
        from dataclasses import asdict, replace
        from crypto_stat_arb.models import TradeEvent, json_default
        row = json.loads((ROOT / "tests" / "fixtures" / "bybit_book_snapshot.json").read_text())
        event = replace(MarketEvent.from_dict(row), connection_epoch=3, reference_data_version="instruments@1700000000000000000", schema_version="1.3.0")
        back = MarketEvent.from_dict(json.loads(json.dumps(asdict(event), default=json_default)))
        self.assertEqual((back.connection_epoch, back.reference_data_version, back.schema_version), (3, "instruments@1700000000000000000", "1.3.0"))
        from crypto_stat_arb.market_data_output import normalize_bybit_trades
        tick = normalize_bybit_trades({"topic": "publicTrade.BTCUSDT", "data": [{"T": 1, "s": "BTCUSDT", "S": "Buy", "v": "1", "p": "100", "i": "t1", "seq": 1}]}, 1, "BTC-USDT-SPOT", "raw")[0]
        self.assertEqual((tick.connection_epoch, tick.reference_data_version), (0, ""))
        tick2 = TradeEvent.from_dict(replace(tick, connection_epoch=2, reference_data_version="v", schema_version="1.2.0").to_dict())
        self.assertEqual((tick2.connection_epoch, tick2.reference_data_version), (2, "v"))

    def test_a_negative_epoch_is_refused(self):
        from dataclasses import replace
        row = json.loads((ROOT / "tests" / "fixtures" / "bybit_book_snapshot.json").read_text())
        with self.assertRaises(ValueError):
            validate_canonical_event(replace(MarketEvent.from_dict(row), connection_epoch=-1))

    def test_the_schema_allows_both_versions_and_the_two_fields(self):
        schema = json.loads((ROOT / "docs" / "schemas" / "canonical_event_envelope.schema.json").read_text())
        self.assertEqual(schema["properties"]["connection_epoch"]["type"], "integer")
        self.assertEqual(schema["properties"]["reference_data_version"]["type"], "string")
        self.assertNotIn("connection_epoch", schema["required"])                 # additive: old rows stay valid

    def test_the_live_service_stamps_the_epoch_and_the_instrument_revision(self):
        import tempfile
        from crypto_stat_arb.live_feed import LiveFeedSettings, LiveOrderBookService
        row = json.loads((ROOT / "tests" / "fixtures" / "bybit_book_snapshot.json").read_text())
        with tempfile.TemporaryDirectory() as d:
            service = LiveOrderBookService(ROOT / "config" / "research.json", Path(d), "b5", LiveFeedSettings(durable=False, udp_enabled=False))
            service.stats["BYBIT"].connections = 4
            event = service._stamp_envelope("BYBIT", MarketEvent.from_dict(row), service.stats["BYBIT"].connections)
            inst = service.config.instruments.get("BYBIT", service.config.instrument_id, event.receive_ts_ns)
            service.recorder.close({}); service.ohlc_writer.close(); service.ltp_writer.close()
        self.assertEqual(event.connection_epoch, 4)
        self.assertEqual(event.reference_data_version, f"instruments@{inst.effective_from_ns}")
        self.assertEqual(event.schema_version, "1.3.0")
        self.assertEqual(event.event_id, MarketEvent.from_dict(row).event_id)          # the id does not change


if __name__ == "__main__":
    unittest.main()
