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
