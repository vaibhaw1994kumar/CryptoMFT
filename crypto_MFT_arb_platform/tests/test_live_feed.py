import asyncio
import json
from pathlib import Path
import tempfile
import unittest

from crypto_stat_arb.live_feed import (
    LiveFeedSettings,
    LiveOrderBookService,
    verify_wire_file,
)


ROOT = Path(__file__).parents[1]


class StepClock:
    def __init__(self, start: int = 1_000_000_000):
        self.value = start

    def __call__(self) -> int:
        self.value += 1_000_000
        return self.value


class FakeWebSocket:
    def __init__(self, messages):
        self.messages = list(messages)
        self.sent = []
        self._never = asyncio.Event()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def recv(self):
        await asyncio.sleep(0)
        if self.messages:
            return self.messages.pop(0)
        await self._never.wait()

    async def send(self, message):
        self.sent.append(message)


class FakeConnector:
    def __init__(self, connections):
        self.connections = {
            venue: list(items) for venue, items in connections.items()
        }
        self.urls = []

    def __call__(self, venue, url):
        self.urls.append((venue, url))
        if not self.connections[venue]:
            raise RuntimeError(f"no fake connection remaining for {venue}")
        return self.connections[venue].pop(0)


class RecordingPublisher:
    def __init__(self):
        self.books = []
        self.bars = []
        self.trades = []
        self.ltp_bars = []
        self.closed = False

    def publish_orderbook(self, book, event, published_ts_ns):
        self.books.append((book.venue, book.state.value, event, published_ts_ns))
        return True

    def publish_ohlc(self, bar, published_ts_ns):
        self.bars.append((bar, published_ts_ns))
        return True

    def publish_trade(self, tick, published_ts_ns):
        self.trades.append((tick, published_ts_ns))
        return True

    def publish_ltp_ohlc(self, bar, published_ts_ns):
        self.ltp_bars.append((bar, published_ts_ns))
        return True

    def stats_snapshot(self):
        return {
            "enabled": True,
            "orderbook_messages": len(self.books),
            "ohlc_messages": len(self.bars),
            "trade_messages": len(self.trades),
            "ltp_ohlc_messages": len(self.ltp_bars),
        }

    def close(self):
        self.closed = True


class LiveFeedTests(unittest.IsolatedAsyncioTestCase):
    async def test_two_venue_service_captures_normalizes_and_reconstructs(self):
        binance = FakeWebSocket([
            json.dumps({
                "e": "depthUpdate", "E": 1000, "T": 1000,
                "s": "BTCUSDT", "U": 101, "u": 101,
                "b": [["100.0", "2"]], "a": [],
            })
        ])
        bybit = FakeWebSocket([
            json.dumps({
                "topic": "orderbook.50.BTCUSDT", "type": "snapshot", "ts": 1000,
                "data": {
                    "s": "BTCUSDT", "u": 10,
                    "b": [["100.0", "1"]], "a": [["101.0", "1"]],
                },
            }),
            json.dumps({
                "topic": "orderbook.50.BTCUSDT", "type": "delta", "ts": 1001,
                "data": {"s": "BTCUSDT", "u": 11, "b": [["100.0", "2"]], "a": []},
            }),
        ])
        connector = FakeConnector({"BINANCE": [binance], "BYBIT": [bybit]})
        publisher = RecordingPublisher()

        async def http_getter(url, timeout):
            self.assertIn("/depth?symbol=BTCUSDT", url)
            self.assertGreater(timeout, 0)
            return json.dumps({
                "lastUpdateId": 100,
                "bids": [["99.9", "1"]],
                "asks": [["101.0", "1"]],
            }), 1_001_000_000

        with tempfile.TemporaryDirectory() as directory:
            service = LiveOrderBookService(
                ROOT / "config" / "research.json",
                Path(directory),
                "two-venue-live",
                LiveFeedSettings(
                    max_events=4,
                    reconnect_min_seconds=0.001,
                    reconnect_max_seconds=0.002,
                    rotate_seconds=3600,
                    rotate_bytes=10_000_000,
                    durable=False,
                ),
                websocket_connector=connector,
                http_getter=http_getter,
                clock_ns=StepClock(),
                publisher=publisher,
            )
            # Hang guards, not speed limits (windows-latest runs 0.3-0.6 s loop steps).
            manifest = await asyncio.wait_for(service.run(), timeout=30)

            self.assertEqual(manifest["canonical_events"], 4)
            self.assertEqual(manifest["wire_records"], 4)
            self.assertEqual(service.books["BINANCE"].sequence, 101)
            self.assertEqual(service.books["BYBIT"].sequence, 11)
            self.assertEqual(service.books["BINANCE"].state.value, "VALID")
            self.assertEqual(service.books["BYBIT"].state.value, "VALID")
            self.assertTrue(bybit.sent)
            self.assertGreaterEqual(len(publisher.books), 4)
            self.assertEqual(len(publisher.bars), 2)
            self.assertTrue(all(not bar.is_final for bar, _ in publisher.bars))
            self.assertTrue(publisher.closed)

            part = Path(directory) / "two-venue-live" / "part-000001"
            wires = [json.loads(x) for x in (part / "wire.jsonl").read_text().splitlines()]
            raws = [json.loads(x) for x in (part / "raw.jsonl").read_text().splitlines()]
            events = [json.loads(x) for x in (part / "canonical.jsonl").read_text().splitlines()]
            traces = [json.loads(x) for x in (part / "trace.jsonl").read_text().splitlines()]
            self.assertEqual(len(wires), len(raws))
            self.assertEqual(len(events), len(traces))
            self.assertEqual({x["wire_ref"] for x in raws}, {x["wire_ref"] for x in wires})
            self.assertEqual({x["raw_ref"] for x in events}, {x["raw_ref"] for x in raws})
            verification = verify_wire_file(part / "wire.jsonl")
            self.assertTrue(verification["valid"])
            self.assertEqual(verification["record_count"], 4)
            ohlc_rows = (Path(directory) / "two-venue-live" / "ohlc_1m.csv").read_text().splitlines()
            self.assertEqual(len(ohlc_rows), 3)
            monitoring = Path(directory) / "two-venue-live" / "pipeline_monitoring.json"
            metrics = Path(directory) / "two-venue-live" / "pipeline_metrics.prom"
            self.assertTrue(monitoring.exists())
            self.assertTrue(metrics.exists())
            self.assertEqual(json.loads(monitoring.read_text())["job"]["state"], "COMPLETE")
            log_dir = Path(directory) / "two-venue-live"
            self.assertTrue((log_dir / "structured_logs.jsonl").exists())
            self.assertTrue((log_dir / "structured_logs.sqlite").exists())
            log_rows = [
                json.loads(line) for line in
                (log_dir / "structured_logs.jsonl").read_text().splitlines()
            ]
            self.assertTrue(any(row["event_type"] == "CONNECTED" for row in log_rows))
            self.assertTrue(any(
                row["event_type"] == "BOOK_STATE" and row["source_event_id"]
                and row["raw_ref"] for row in log_rows
            ))
            monitor_row = json.loads(monitoring.read_text())
            self.assertEqual(
                monitor_row["structured_logs"]["records"], len(log_rows)
            )

    async def test_sequence_gap_forces_reconnect_and_snapshot_recovery(self):
        first = FakeWebSocket([
            json.dumps({
                "topic": "orderbook.50.BTCUSDT", "type": "snapshot", "ts": 1000,
                "data": {"s": "BTCUSDT", "u": 10, "b": [["100", "1"]], "a": [["101", "1"]]},
            }),
            json.dumps({
                "topic": "orderbook.50.BTCUSDT", "type": "delta", "ts": 1001,
                "data": {"s": "BTCUSDT", "u": 12, "b": [["100", "2"]], "a": []},
            }),
        ])
        second = FakeWebSocket([
            json.dumps({
                "topic": "orderbook.50.BTCUSDT", "type": "snapshot", "ts": 1002,
                "data": {"s": "BTCUSDT", "u": 20, "b": [["100", "2"]], "a": [["101", "2"]]},
            })
        ])
        connector = FakeConnector({"BYBIT": [first, second]})
        cancellations = []

        def cancel_callback(reason, now_ns):
            cancellations.append((reason, now_ns))
            return 2

        with tempfile.TemporaryDirectory() as directory:
            service = LiveOrderBookService(
                ROOT / "config" / "research.json",
                Path(directory),
                "gap-recovery",
                LiveFeedSettings(
                    venues=("BYBIT",),
                    max_events=3,
                    reconnect_min_seconds=0.001,
                    reconnect_max_seconds=0.002,
                    durable=False,
                ),
                websocket_connector=connector,
                clock_ns=StepClock(),
                cancel_callback=cancel_callback,
            )
            await asyncio.wait_for(service.run(), timeout=30)       # hang guard, not a speed limit

            self.assertEqual(service.stats["BYBIT"].resyncs, 1)
            self.assertEqual(service.stats["BYBIT"].reconnects, 1)
            self.assertEqual(service.stats["BYBIT"].connections, 2)
            self.assertEqual(service.books["BYBIT"].state.value, "VALID")
            self.assertEqual(service.books["BYBIT"].sequence, 20)
            self.assertEqual(service.book_gate.cancel_requests, 1)
            self.assertEqual(service.book_gate.cancelled_orders, 2)
            self.assertEqual(service.book_gate.resume_count, 2)
            self.assertEqual(len(cancellations), 1)

    async def test_malformed_frame_is_preserved_before_parse_rejection(self):
        with tempfile.TemporaryDirectory() as directory:
            service = LiveOrderBookService(
                ROOT / "config" / "research.json",
                Path(directory),
                "malformed-frame",
                LiveFeedSettings(venues=("BYBIT",), durable=False),
                clock_ns=StepClock(),
            )
            result = service._process_websocket_frame(
                "BYBIT", "wss://stream.bybit.com/v5/public/spot", "{not-json"
            )
            self.assertIsNone(result)
            service.ohlc_writer.close()
            service.ltp_writer.close()
            service.recorder.close(service._service_summary())

            part = Path(directory) / "malformed-frame" / "part-000001"
            wires = (part / "wire.jsonl").read_text().splitlines()
            raws = (part / "raw.jsonl").read_text().splitlines()
            rejected = (part / "quarantine.jsonl").read_text().splitlines()
            self.assertEqual(len(wires), 1)
            self.assertEqual(len(raws), 0)
            self.assertEqual(len(rejected), 1)
            self.assertEqual(json.loads(wires[0])["frame_data"], "{not-json")
            log_rows = [
                json.loads(line) for line in
                (Path(directory) / "malformed-frame" / "structured_logs.jsonl")
                .read_text().splitlines()
            ]
            self.assertEqual(log_rows[-1]["event_type"], "FRAME_PARSE_REJECTED")
            self.assertEqual(log_rows[-1]["level"], "ERROR")

    async def test_trade_ticks_are_raw_preserved_resampled_and_published(self):
        publisher = RecordingPublisher()
        clock = StepClock()
        with tempfile.TemporaryDirectory() as directory:
            service = LiveOrderBookService(
                ROOT / "config" / "research.json",
                Path(directory),
                "trade-ltp",
                LiveFeedSettings(venues=("BYBIT",), durable=False),
                clock_ns=clock,
                publisher=publisher,
            )
            count = service._process_trade_frame(
                "BYBIT",
                "wss://stream.bybit.com/v5/public/spot",
                json.dumps({
                    "topic": "publicTrade.BTCUSDT",
                    "type": "snapshot",
                    "data": [
                        {"s": "BTCUSDT", "i": "a", "T": 1000,
                         "p": "100", "v": "1", "S": "Buy"},
                        {"s": "BTCUSDT", "i": "b", "T": 1001,
                         "p": "102", "v": "2", "S": "Sell"},
                    ],
                }),
                channel="publicTrade.BTCUSDT",
            )
            self.assertEqual(count, 2)
            for bar in service.ltp_resampler.flush_partial():
                service._emit_ltp_ohlc(bar)
            service.ohlc_artifact = service.ohlc_writer.close()
            service.ltp_artifact = service.ltp_writer.close()
            manifest = service.recorder.close(service._service_summary())

            part = Path(directory) / "trade-ltp" / "part-000001"
            self.assertEqual(len((part / "wire.jsonl").read_text().splitlines()), 1)
            self.assertEqual(len((part / "raw.jsonl").read_text().splitlines()), 1)
            self.assertEqual(len((part / "trades.jsonl").read_text().splitlines()), 2)
            self.assertEqual(manifest["trade_ticks"], 2)
            self.assertEqual(len(publisher.trades), 2)
            self.assertEqual(len(publisher.ltp_bars), 1)
            bar = publisher.ltp_bars[0][0]
            self.assertEqual((str(bar.open), str(bar.high), str(bar.low), str(bar.close)),
                             ("100", "102", "100", "102"))
            csv_rows = (Path(directory) / "trade-ltp" / "ltp_ohlc_1m.csv").read_text().splitlines()
            self.assertEqual(len(csv_rows), 2)


if __name__ == "__main__":
    unittest.main()


class OkxLiveFeedTests(unittest.IsolatedAsyncioTestCase):
    """K1 (owner 25 Nov): OKX public books + trades through the live service, on fake websockets (no network). The instrument row and ctVal are TEST VALUES."""

    def config_with_okx(self, directory: str) -> Path:
        config = json.loads((ROOT / "config" / "research.json").read_text())
        okx_row = dict(next(x for x in config["instruments"] if x["venue"] == "BYBIT"), venue="OKX", symbol="BTC-USDT")
        config["instruments"].append(okx_row)
        path = Path(directory) / "with_okx.json"
        path.write_text(json.dumps(config))
        return path

    @staticmethod
    def book(action, previous, sequence, bids, asks):
        return json.dumps({"arg": {"channel": "books", "instId": "BTC-USDT"}, "action": action, "data": [
            {"asks": asks, "bids": bids, "ts": "1000", "checksum": 0, "prevSeqId": previous, "seqId": sequence}]})

    async def test_books_trades_ping_pong_and_recording(self):
        ack = json.dumps({"event": "subscribe", "arg": {"channel": "books", "instId": "BTC-USDT"}, "connId": "c1"})
        books = FakeWebSocket([
            ack,
            self.book("snapshot", -1, 10, [["100.0", "1", "0", "1"]], [["101.0", "1", "0", "1"]]),
            "pong",
            self.book("update", 10, 15, [["100.0", "2", "0", "2"]], []),
            self.book("update", 15, 15, [], []),                     # the documented keepalive
        ])
        trades = FakeWebSocket([
            json.dumps({"event": "subscribe", "arg": {"channel": "trades", "instId": "BTC-USDT"}, "connId": "c2"}),
            json.dumps({"arg": {"channel": "trades", "instId": "BTC-USDT"}, "data": [
                {"instId": "BTC-USDT", "tradeId": "7", "px": "100.5", "sz": "0.5", "side": "sell", "ts": "1000", "count": "1", "source": "0", "seqId": 16}]}),
            "pong",
        ])
        connector = FakeConnector({"OKX": [books, trades]})
        with tempfile.TemporaryDirectory() as directory:
            service = LiveOrderBookService(
                self.config_with_okx(directory), Path(directory), "okx-live",
                LiveFeedSettings(venues=("OKX",), okx_market="spot", okx_contract_value="1", trade_streams_enabled=True, max_events=3,
                                 reconnect_min_seconds=0.001, reconnect_max_seconds=0.002, durable=False, udp_enabled=False),
                websocket_connector=connector, clock_ns=StepClock(),
            )
            manifest = await asyncio.wait_for(service.run(), timeout=30)
            book = service.books["OKX"]
            self.assertEqual((book.state.value, book.sequence, book.bids[book.best_bid]), ("VALID", 15, 2))
            self.assertEqual(book.stats.gaps, 0)
            stats = service.stats["OKX"]
            self.assertEqual(stats.subscription_acks, 2)
            self.assertGreaterEqual(stats.control_frames, 3)        # two acks and at least one pong
            self.assertEqual((stats.parse_errors, stats.normalization_errors), (0, 0))
            self.assertEqual(stats.trade_ticks, 1)
            self.assertEqual({u for _, u in connector.urls}, {"wss://ws.okx.com/ws/v5/public"})
            self.assertEqual(json.loads(books.sent[0]), {"op": "subscribe", "args": [{"channel": "books", "instId": "BTC-USDT"}]})
            self.assertEqual(json.loads(trades.sent[0])["args"][0]["channel"], "trades")
            self.assertEqual(manifest["canonical_events"], 3)
            part = Path(directory) / "okx-live" / "part-000001"
            events = [json.loads(x) for x in (part / "canonical.jsonl").read_text().splitlines()]
            self.assertEqual([e["sequence"] for e in events], [10, 15, 15])
            self.assertEqual({e["venue"] for e in events}, {"OKX"})
            self.assertTrue(verify_wire_file(part / "wire.jsonl"))

    async def test_a_recorded_part_keeps_the_epoch_and_reference_version_through_the_replay_reader(self):
        """15 Oct gap order B5 (DAT03), end to end: the live recorder writes 1.3.0 book rows and 1.2.0 trade rows with both fields, and the replay's own reader reads them back."""
        from crypto_stat_arb.models import MarketEvent, TradeEvent
        from new_backtest.session_replay import iter_recorded_events
        books = FakeWebSocket([self.book("snapshot", -1, 10, [["100.0", "1", "0", "1"]], [["101.0", "1", "0", "1"]]), self.book("update", 10, 15, [["100.0", "2", "0", "2"]], []),
                               self.book("update", 15, 15, [], [])])                     # three book events: max_events counts books
        trades = FakeWebSocket([json.dumps({"arg": {"channel": "trades", "instId": "BTC-USDT"}, "data": [
            {"instId": "BTC-USDT", "tradeId": "7", "px": "100.5", "sz": "0.5", "side": "sell", "ts": "1000", "count": "1", "source": "0", "seqId": 16}]})])
        connector = FakeConnector({"OKX": [books, trades]})
        with tempfile.TemporaryDirectory() as directory:
            service = LiveOrderBookService(
                self.config_with_okx(directory), Path(directory), "okx-b5",
                LiveFeedSettings(venues=("OKX",), okx_market="spot", okx_contract_value="1", trade_streams_enabled=True, max_events=3,
                                 reconnect_min_seconds=0.001, reconnect_max_seconds=0.002, durable=False, udp_enabled=False),
                websocket_connector=connector, clock_ns=StepClock(),
            )
            await asyncio.wait_for(service.run(), timeout=30)
            part = Path(directory) / "okx-b5" / "part-000001"
            rows = [json.loads(x) for x in (part / "canonical.jsonl").read_text().splitlines()]
            read = list(iter_recorded_events(Path(directory) / "okx-b5"))
        self.assertTrue(rows and all(r["schema_version"] == "1.3.0" and r["connection_epoch"] == 1 and r["reference_data_version"].startswith("instruments@") for r in rows))
        book_events = [e for e in read if isinstance(e, MarketEvent)]
        self.assertTrue(book_events and all(e.connection_epoch == 1 and e.reference_data_version.startswith("instruments@") for e in book_events))
        trade_events = [e for e in read if isinstance(e, TradeEvent)]
        self.assertTrue(all(e.connection_epoch == 1 and e.schema_version == "1.2.0" for e in trade_events))

    async def test_subscription_error_is_not_silence(self):
        error = json.dumps({"event": "error", "code": "60012", "msg": "Invalid request", "connId": "c1"})
        books = FakeWebSocket([error])
        later = FakeWebSocket([self.book("snapshot", -1, 10, [["100.0", "1", "0", "1"]], [["101.0", "1", "0", "1"]])])
        connector = FakeConnector({"OKX": [books, later]})
        with tempfile.TemporaryDirectory() as directory:
            service = LiveOrderBookService(
                self.config_with_okx(directory), Path(directory), "okx-reject",
                LiveFeedSettings(venues=("OKX",), okx_market="spot", okx_contract_value="1", max_events=1,
                                 reconnect_min_seconds=0.001, reconnect_max_seconds=0.002, durable=False, udp_enabled=False),
                websocket_connector=connector, clock_ns=StepClock(),
            )
            await asyncio.wait_for(service.run(), timeout=30)
            self.assertEqual(service.stats["OKX"].subscription_rejections, 1)
            self.assertIn("60012", service.stats["OKX"].last_error)


class OkxSettingsTests(unittest.TestCase):
    def test_refusals(self):
        good = dict(venues=("OKX",), okx_market="linear", okx_contract_value="0.1")
        LiveFeedSettings(**good).validate()
        for change in ({"okx_contract_value": None}, {"okx_ws_url": "wss://ws.okx.com/ws/v5/private"}, {"okx_ws_url": "wss://evil.example/ws/v5/public"},
                       {"okx_ws_url": "ws://ws.okx.com/ws/v5/public"}, {"okx_ping_seconds": 30}, {"rest_reconcile_seconds": 0.5},      # BOOK SANITY item 1 (3 Dec): the OKX cross-check exists; below its 1 s floor it is refused
                       {"okx_market": "spot"}, {"okx_market": "inverse"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                LiveFeedSettings(**{**good, **change}).validate()
        LiveFeedSettings(venues=("OKX",), okx_ws_url="wss://wseea.okx.com/ws/v5/public", okx_contract_value="0.1").validate()

    def test_clock_probe_switch_refusals(self):
        good = dict(venues=("OKX",), okx_market="linear", okx_contract_value="0.1")
        self.assertIsNone(LiveFeedSettings().okx_clock_probe_seconds)                 # OFF by default
        LiveFeedSettings(**good, okx_clock_probe_seconds=60.0).validate()
        LiveFeedSettings(**good, okx_clock_probe_seconds=60.0, okx_time_host="my.okx.com").validate()
        for change in ({"okx_clock_probe_seconds": 5.0}, {"okx_clock_probe_seconds": 0}, {"okx_clock_probe_seconds": -1.0},
                       {"okx_clock_probe_seconds": 60.0, "okx_time_host": "evil.example"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                LiveFeedSettings(**{**good, **change}).validate()
        with self.assertRaises(ValueError):
            LiveFeedSettings(venues=("BINANCE", "BYBIT"), okx_clock_probe_seconds=60.0).validate()   # needs OKX in venues


    def test_okx_derivatives_switch(self):
        """2 Dec work order: OKX mark / index / funding. OFF by default; derivatives with OKX listed stay refused unless the switch is on; the switch needs the derivative streams, OKX in
        venues, a linear market and the mainnet public host (the demo host is not known to carry these channels)."""
        good = dict(venues=("BINANCE", "BYBIT", "OKX"), binance_market="linear", bybit_market="linear", okx_market="linear", okx_contract_value="0.01", derivative_streams_enabled=True)
        self.assertFalse(LiveFeedSettings().okx_derivatives)
        with self.assertRaisesRegex(ValueError, "okx_derivatives"):
            LiveFeedSettings(**good).validate()
        LiveFeedSettings(**good, okx_derivatives=True).validate()
        LiveFeedSettings(**good, okx_derivatives=True, okx_derivative_channels=("mark-price", "funding-rate")).validate()
        for change in ({"derivative_streams_enabled": False}, {"okx_market": "spot", "okx_contract_value": "1"}, {"okx_demo": True},
                       {"okx_derivative_channels": ()}, {"okx_derivative_channels": ("index-tickers",)}, {"okx_derivative_channels": ("mark-price", "tickers")}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                LiveFeedSettings(**{**good, "okx_derivatives": True, **change}).validate()
        with self.assertRaises(ValueError):
            LiveFeedSettings(venues=("BINANCE", "BYBIT"), derivative_streams_enabled=True, okx_derivatives=True).validate()      # needs OKX in venues


class OkxDerivativeLiveTests(unittest.IsolatedAsyncioTestCase):
    """2 Dec: the OKX derivatives connection through the live service on fake websockets (no network). One connection, the three public channels; a rejection reconnects and is counted."""

    def config(self, directory):
        config = json.loads((ROOT / "config" / "perp_research.json").read_text())
        config["instruments"].append(dict(next(x for x in config["instruments"] if x["venue"] == "BYBIT"), venue="OKX", symbol="BTC-USDT-SWAP"))
        path = Path(directory) / "perp_okx.json"
        path.write_text(json.dumps(config))
        return path

    def settings(self, **extra):
        return LiveFeedSettings(venues=("OKX",), okx_market="linear", okx_contract_value="0.01", derivative_streams_enabled=True, okx_derivatives=True,
                                reconnect_min_seconds=0.001, reconnect_max_seconds=0.002, durable=False, udp_enabled=False, **extra)

    async def test_one_connection_subscribes_the_three_channels_and_records_tickers(self):
        from crypto_stat_arb.live_feed import OKX_DEFAULT_PUBLIC_WS
        swap = "BTC-USDT-SWAP"
        derivs = FakeWebSocket([
            json.dumps({"event": "subscribe", "arg": {"channel": "mark-price", "instId": swap}, "connId": "c"}),
            "pong",
            json.dumps({"arg": {"channel": "mark-price", "instId": swap}, "data": [{"instId": swap, "markPx": "60000", "ts": "1000"}]}),
            json.dumps({"arg": {"channel": "funding-rate", "instId": swap}, "data": [{"instId": swap, "fundingRate": "0.0001", "fundingTime": "28800000", "nextFundingTime": "57600000", "ts": "2000"}]}),
        ])
        connector = FakeConnector({"OKX": [derivs]})
        with tempfile.TemporaryDirectory() as directory:
            seen = []
            service = LiveOrderBookService(self.config(directory), Path(directory), "okx-derivs", self.settings(), websocket_connector=connector, clock_ns=StepClock(),
                                           derivative_listener=lambda t: (seen.append(t), len(seen) >= 2 and service.request_stop()))
            service._venue_forever = lambda venue: asyncio.sleep(3600)                  # this test drives the derivatives connection only; the listener stops the run
            await asyncio.wait_for(service.run(), timeout=30)
            stats = service.stats["OKX"]
            sent = [json.loads(x) for x in derivs.sent if x != "ping"]
            rows = [json.loads(x) for x in (Path(directory) / "okx-derivs" / "part-000001" / "derivatives.jsonl").read_text().splitlines()]
        self.assertEqual(sent[0], {"op": "subscribe", "args": [{"channel": "mark-price", "instId": swap}, {"channel": "funding-rate", "instId": swap},
                                                                {"channel": "index-tickers", "instId": "BTC-USDT"}]})
        self.assertIn(OKX_DEFAULT_PUBLIC_WS, {u for _, u in connector.urls})
        self.assertEqual((stats.derivative_ticks, stats.derivative_errors, stats.subscription_acks), (2, 0, 1))
        self.assertEqual([r["funding_rate"] for r in rows], [None, "0.0001"])

    async def test_a_rejected_channel_reconnects_and_is_counted(self):
        error = FakeWebSocket([json.dumps({"event": "error", "code": "60018", "msg": "channel doesn't exist", "connId": "c"})])
        later = FakeWebSocket([json.dumps({"arg": {"channel": "mark-price", "instId": "BTC-USDT-SWAP"}, "data": [{"instId": "BTC-USDT-SWAP", "markPx": "60000", "ts": "1000"}]})])
        connector = FakeConnector({"OKX": [error, later]})
        with tempfile.TemporaryDirectory() as directory:
            service = LiveOrderBookService(self.config(directory), Path(directory), "okx-derivs-reject", self.settings(), websocket_connector=connector, clock_ns=StepClock(),
                                           derivative_listener=lambda t: service.request_stop())
            service._venue_forever = lambda venue: asyncio.sleep(3600)
            await asyncio.wait_for(service.run(), timeout=30)
            stats = service.stats["OKX"]
        self.assertEqual(stats.subscription_rejections, 1)
        self.assertIn("60018", stats.last_error)
        self.assertEqual(stats.derivative_connections, 2)
        self.assertEqual(stats.derivative_ticks, 1)


class OkxClockProbeServiceTests(unittest.IsolatedAsyncioTestCase):
    """25 Nov: the OKX server-time probe inside the live service, on a fake HTTPS connection (no network). REPORT-ONLY."""

    config_with_okx = OkxLiveFeedTests.config_with_okx
    book = staticmethod(OkxLiveFeedTests.book)

    def make(self, directory, probe_seconds, factory):
        return LiveOrderBookService(
            self.config_with_okx(directory), Path(directory), "okx-clock",
            LiveFeedSettings(venues=("OKX",), okx_market="spot", okx_contract_value="1", okx_clock_probe_seconds=probe_seconds, max_events=1,
                             reconnect_min_seconds=0.001, reconnect_max_seconds=0.002, durable=False, udp_enabled=False),
            websocket_connector=FakeConnector({"OKX": [FakeWebSocket([self.book("snapshot", -1, 10, [["100.0", "1", "0", "1"]], [["101.0", "1", "0", "1"]])])]}),
            clock_ns=StepClock(), server_time_connection_factory=factory,
        )

    async def test_probe_reports_okx_offset_and_closes_its_connection(self):
        from tests.test_time_integrity import _FakeConnection

        made = []

        class Clock:
            now = 1_700_000_000_000_000_000

            def __call__(self):
                return self.now

        clock = Clock()
        ms = clock.now // 1_000_000

        def factory(host, timeout_s):
            conn = _FakeConnection([(200, ms + i, False, 1_000_000) for i in range(10)], clock)
            made.append(conn)
            return conn
        with tempfile.TemporaryDirectory() as directory:
            service = self.make(directory, 10.0, factory)
            service.clock_ns = clock
            task = asyncio.create_task(service._okx_clock_forever())
            for _ in range(500):
                if service.time_monitor.venue_clocks:
                    break
                await asyncio.sleep(0.01)
            service.stop_event.set()
            await asyncio.wait_for(task, timeout=10)
            entry = service.time_monitor.venue_clocks["OKX"]
            self.assertEqual((entry["measurements"], entry["failed"]), (1, 0))
            self.assertEqual(entry["last"]["source"], "server_time:OKX")
            self.assertEqual(entry["last"]["samples"], 5)
            self.assertEqual(service.okx_clock_probe_stats["warmups_discarded"], 1)
            self.assertEqual(len(made), 1)
            self.assertIsNone(made[0].sock)                                         # closed after the measurement
            self.assertFalse(service.time_monitor.host_clock_external)             # never the host clock reference
            self.assertIn("venue_clock_offsets", service.time_monitor.report())

    async def test_off_makes_no_connection_and_no_report_block(self):
        calls = []
        with tempfile.TemporaryDirectory() as directory:
            service = self.make(directory, None, lambda host, timeout_s: calls.append(host))
            await asyncio.wait_for(service.run(), timeout=30)
            self.assertEqual(calls, [])
            self.assertEqual(service.time_monitor.venue_clocks, {})
            self.assertNotIn("venue_clock_offsets", service.time_monitor.report())

    async def test_a_failing_probe_is_counted_and_never_stops_the_feed(self):
        def factory(host, timeout_s):
            raise OSError("no route")
        with tempfile.TemporaryDirectory() as directory:
            service = self.make(directory, 10.0, factory)
            await asyncio.wait_for(service.run(), timeout=30)
            self.assertEqual(service.books["OKX"].state.value, "VALID")
            if service.time_monitor.venue_clocks:                                   # the feed may stop before the first measurement ends
                self.assertEqual(service.time_monitor.venue_clocks["OKX"]["measurements"], 0)
