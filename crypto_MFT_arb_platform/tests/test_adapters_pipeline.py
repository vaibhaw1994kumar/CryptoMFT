import json
from pathlib import Path
import tempfile
import unittest

from crypto_stat_arb.adapters import normalize_binance_depth, normalize_bybit_depth
from crypto_stat_arb.pipeline import normalize_raw_file


ROOT = Path(__file__).parents[1]


class AdapterPipelineTests(unittest.TestCase):
    @staticmethod
    def resolve(venue: str, symbol: str) -> str:
        if symbol != "BTCUSDT":
            raise ValueError(symbol)
        return "BTC-USDT-SPOT"

    def test_native_payload_is_preserved(self):
        payload = {
            "s": "BTCUSDT", "u": 11, "E": 1000,
            "b": [["100", "1"]], "a": [["101", "1"]], "venueExtra": "kept",
        }
        event = normalize_binance_depth(payload, 1_000_100_000, self.resolve)
        self.assertEqual(event.sequence, 11)
        self.assertEqual(event.native["venueExtra"], "kept")

    def test_bybit_snapshot_mapping(self):
        payload = {
            "topic": "orderbook.50.BTCUSDT", "type": "snapshot", "ts": 1000,
            "data": {"s": "BTCUSDT", "u": 20, "b": [["100", "1"]], "a": [["101", "1"]]},
        }
        event = normalize_bybit_depth(payload, 1_000_200_000, self.resolve)
        self.assertEqual(event.event_type.value, "BOOK_SNAPSHOT")
        self.assertEqual(event.venue, "BYBIT")

    def test_pipeline_writes_manifest_and_canonical_records(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "canonical.jsonl"
            manifest = normalize_raw_file(
                ROOT / "config" / "research.json",
                ROOT / "tests" / "fixtures" / "raw_depth.jsonl",
                output,
            )
            self.assertEqual(manifest["normalized_records"], 2)
            self.assertEqual(manifest["rejected_records"], 0)
            self.assertTrue(Path(manifest["trace"]).exists())
            self.assertTrue(Path(manifest["quarantine"]).exists())
            rows = [json.loads(x) for x in output.read_text().splitlines()]
            self.assertEqual({x["venue"] for x in rows}, {"BINANCE", "BYBIT"})
            self.assertTrue(output.with_suffix(".jsonl.manifest.json").exists())



class AggressorSideFlagTests(unittest.TestCase):
    """15 Oct gap order B4 (DAT04, 3 Dec): how each venue's raw public-trade flag maps to the aggressor (taker) side, one test per venue, with the venue's own words."""

    def test_binance_m_is_buyer_is_maker_so_true_means_a_sell_aggressor(self):
        """Binance trade / aggTrade streams, field "m": "Is the buyer the market maker?" (developers.binance.com spot web-socket-streams, read 3 Dec 2026; the USD-M REST aggTrades
        says "Was the buyer the maker?"). Buyer is the maker -> the seller took liquidity: aggressor SELL. The docs do not use the word taker: this reading is the inference from them."""
        from crypto_stat_arb.market_data_output import normalize_binance_trade
        frame = {"e": "trade", "E": 1, "T": 1, "s": "BTCUSDT", "t": 7, "p": "100", "q": "1"}
        self.assertEqual(normalize_binance_trade({**frame, "m": True}, 1, "BTC-USDT-PERP", "raw").aggressor_side, "SELL")
        self.assertEqual(normalize_binance_trade({**frame, "m": False}, 1, "BTC-USDT-PERP", "raw").aggressor_side, "BUY")

    def test_bybit_s_is_the_side_of_the_taker(self):
        """Bybit v5 publicTrade, field "S": "Side of taker. Buy,Sell" (https://bybit-exchange.github.io/docs/v5/websocket/public/trade, read 3 Dec 2026)."""
        from crypto_stat_arb.market_data_output import normalize_bybit_trades
        def frame(side):
            return {"topic": "publicTrade.BTCUSDT", "data": [{"T": 1, "s": "BTCUSDT", "S": side, "v": "1", "p": "100", "i": "t1", "seq": 1}]}
        self.assertEqual(normalize_bybit_trades(frame("Buy"), 1, "BTC-USDT-PERP", "raw")[0].aggressor_side, "BUY")
        self.assertEqual(normalize_bybit_trades(frame("Sell"), 1, "BTC-USDT-PERP", "raw")[0].aggressor_side, "SELL")

    def test_okx_side_is_the_trade_side_of_the_taker(self):
        """OKX v5 trades channel, field "side": "Trade side of taker buy sell" (v5 docs, EEA copy https://my.okx.com/docs-v5/en/, read 3 Dec 2026)."""
        from decimal import Decimal
        from crypto_stat_arb.market_data_output import normalize_okx_trades
        def frame(side):
            return {"arg": {"channel": "trades", "instId": "BTC-USDT-SWAP"},
                    "data": [{"instId": "BTC-USDT-SWAP", "tradeId": "7", "px": "100", "sz": "2", "side": side, "ts": "1", "seqId": 1}]}
        self.assertEqual(normalize_okx_trades(frame("buy"), 1, "BTC-USDT-PERP", "raw", contract_value=Decimal("0.01"))[0].aggressor_side, "BUY")
        self.assertEqual(normalize_okx_trades(frame("sell"), 1, "BTC-USDT-PERP", "raw", contract_value=Decimal("0.01"))[0].aggressor_side, "SELL")


class OkxMaintenanceResetOnFakes(unittest.TestCase):
    """BOOK SANITY item 3 (owner 3 Dec), on fakes: OKX frames through the real adapter (normalize_okx_books) into the core order book. A frame whose seqId is BELOW its prevSeqId (OKX's
    documented reset after maintenance) and a frame whose prevSeqId is not the last seqId (a gap) both invalidate the book (GAP_DETECTED, reason named), later updates are ignored while it waits,
    and the next snapshot (prevSeqId -1) makes it VALID again. A no-change keepalive (prevSeqId == seqId, no levels) changes nothing."""

    def resolve(self, venue, symbol):
        return "SOL-USDT-PERP"

    def frame(self, action, prev, seq, bids=(("8476.97", "1"),), asks=(("8476.98", "1"),)):
        import copy
        f = copy.deepcopy(OKX_SNAPSHOT)
        f["action"] = action
        f["data"][0].update({"prevSeqId": prev, "seqId": seq, "bids": [[p, q, "0", "1"] for p, q in bids], "asks": [[p, q, "0", "1"] for p, q in asks]})
        return f

    def book_after(self, frames):
        from decimal import Decimal
        from crypto_stat_arb.adapters import normalize_okx_books
        from crypto_stat_arb.orderbook import OrderBook
        book = OrderBook("OKX", "SOL-USDT-PERP")
        states = []
        for i, f in enumerate(frames):
            ev = normalize_okx_books(f, 1_800_000_000_000_000_000 + i * 1_000_000, self.resolve, contract_value=Decimal("1"), raw_ref=f"r{i}")
            states.append(book.apply(ev).value)
        return book, states

    def test_a_maintenance_reset_forces_a_resync_and_the_next_snapshot_restores_the_book(self):
        book, states = self.book_after([self.frame("snapshot", -1, 100), self.frame("update", 100, 105), self.frame("update", 105, 3),      # seqId 3 < prevSeqId 105: the reset
                                        self.frame("update", 3, 7), self.frame("snapshot", -1, 8)])
        self.assertEqual(states, ["VALID", "VALID", "GAP_DETECTED", "GAP_DETECTED", "VALID"])
        self.assertEqual(book.stats.gaps, 1)

    def test_a_gap_and_a_keepalive(self):
        book, states = self.book_after([self.frame("snapshot", -1, 100), self.frame("update", 100, 100, bids=(), asks=()), self.frame("update", 999, 1005)])
        self.assertEqual(states, ["VALID", "VALID", "GAP_DETECTED"])                                   # the keepalive changes nothing; prevSeqId 999 != 100 is a gap
        self.assertIn("sequence_gap", book.invalid_reason)


if __name__ == "__main__":
    unittest.main()


# K1 (owner 25 Nov): OKX v5 public books and trades. The payload below is the shape of OKX's documented `books` snapshot example (v5 docs, read 25 Nov),
# cut to two levels a side; ctVal values here are TEST VALUES, not OKX facts.
OKX_SNAPSHOT = {
    "arg": {"channel": "books", "instId": "SOL-USDT-SWAP"},
    "action": "snapshot",
    "data": [{
        "asks": [["8476.98", "415", "0", "13"], ["8477", "7", "0", "2"]],
        "bids": [["8476.97", "256", "0", "12"], ["8475.55", "101", "0", "1"]],
        "ts": "1597026383085", "checksum": 0, "prevSeqId": -1, "seqId": 123456,
    }],
}


class OkxAdapterTests(unittest.TestCase):
    def resolve(self, venue, symbol):
        self.assertEqual((venue, symbol), ("OKX", "SOL-USDT-SWAP"))
        return "SOL-USDT-PERP"

    def test_snapshot_keeps_strings_and_sequence_and_skips_the_deprecated_checksum(self):
        from decimal import Decimal
        from crypto_stat_arb.adapters import normalize_okx_books
        event = normalize_okx_books(OKX_SNAPSHOT, 1_597_026_383_090_000_000, self.resolve, contract_value=Decimal("1"), raw_ref="r1")
        self.assertEqual((event.venue, event.event_type.value, event.sequence, event.sequence_start), ("OKX", "BOOK_SNAPSHOT", 123456, 123456))
        self.assertEqual(event.checksum, "")                      # OKX: fixed to 0, "must no longer be used"
        self.assertEqual(event.native["prevSeqId"], -1)
        self.assertEqual(event.exchange_ts_ns, 1_597_026_383_085_000_000)
        self.assertEqual([str(x.price) for x in event.bids], ["8476.97", "8475.55"])
        self.assertEqual([str(x.quantity) for x in event.asks], ["415", "7"])
        self.assertNotIn("EXCHANGE_TS_SUBSTITUTED", event.quality_flags)

    def test_contracts_become_base_quantities_in_one_place(self):
        from decimal import Decimal
        from crypto_stat_arb.adapters import normalize_okx_books, okx_contracts_to_base
        event = normalize_okx_books(OKX_SNAPSHOT, 1_597_026_383_090_000_000, self.resolve, contract_value=Decimal("0.01"))
        self.assertEqual([x.quantity for x in event.asks], [Decimal("4.15"), Decimal("0.07")])
        self.assertEqual(okx_contracts_to_base("415", Decimal("1")), "415")
        with self.assertRaises(ValueError):
            okx_contracts_to_base("1", Decimal("0"))

    def test_update_and_refusals(self):
        import copy
        from decimal import Decimal
        from crypto_stat_arb.adapters import normalize_okx_books
        update = copy.deepcopy(OKX_SNAPSHOT)
        update["action"] = "update"
        update["data"][0].update({"prevSeqId": 123456, "seqId": 123460})
        event = normalize_okx_books(update, 1_597_026_383_090_000_000, self.resolve, contract_value=Decimal("1"))
        self.assertEqual((event.event_type.value, event.native["prevSeqId"]), ("BOOK_DELTA", 123456))
        two = copy.deepcopy(OKX_SNAPSHOT)
        two["data"].append(two["data"][0])
        other = copy.deepcopy(OKX_SNAPSHOT)
        other["arg"]["channel"] = "bbo-tbt"
        for bad in (two, other):
            with self.assertRaises(ValueError):
                normalize_okx_books(bad, 1, self.resolve, contract_value=Decimal("1"))

    def test_trades_push(self):
        from decimal import Decimal
        from crypto_stat_arb.market_data_output import normalize_okx_trades
        payload = {"arg": {"channel": "trades", "instId": "SOL-USDT-SWAP"}, "data": [
            {"instId": "SOL-USDT-SWAP", "tradeId": "130639474", "px": "142.19", "sz": "12", "side": "buy", "ts": "1630048897897", "count": "3", "source": "0", "seqId": 1234}]}
        (tick,) = normalize_okx_trades(payload, 1_630_048_897_900_000_000, "SOL-USDT-PERP", "r1", contract_value=Decimal("0.1"))
        self.assertEqual((tick.venue, tick.trade_id, tick.price, tick.quantity, tick.aggressor_side, tick.sequence),
                         ("OKX", "130639474", Decimal("142.19"), Decimal("1.2"), "BUY", 1234))
