"""Phase D, D7b: paper trading on the one runtime. `LivePaperSession(queue_simulation=...)` builds the simulated venue as the Python queue simulator (queue v2) behind `QueueAwareVenueAdapter`, fed per event by the
shared `SimulatedVenueFeeder`. Fake feeds only (no network, no orders): the wiring runs end to end and a post-only order placed through the session's own router is queued and filled from a print."""
import asyncio
import json
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from crypto_stat_arb.execution import CanonicalOrderRequest, ExecutionEventType, OrderType, TimeInForce
from crypto_stat_arb.live_feed import LiveFeedSettings
from crypto_stat_arb.models import Side
from crypto_stat_arb.paper_live import LivePaperSession
from crypto_stat_arb.session import ExecutionMode
from crypto_stat_arb.simulation.queue_adapter import QueueAwareVenueAdapter, SimulatedVenueFeeder
from test_live_feed import StepClock
from test_maker_execution_path import BybitTopicSocket, RoutingConnector, WATCH_CONFIG


def feeds():
    bybit_books = [json.dumps({"topic": "orderbook.50.BTCUSDT", "type": "snapshot", "ts": 1000, "data": {"s": "BTCUSDT", "u": 1, "b": [["60000.00", "1.0"]], "a": [["60000.10", "1.0"]]}})] + [
        json.dumps({"topic": "orderbook.50.BTCUSDT", "type": "delta", "ts": 1000 + n, "data": {"s": "BTCUSDT", "u": 1 + n, "b": [["60000.00", f"{1 + n % 3}.0"]], "a": []}}) for n in range(1, 60)]
    bybit_trades = [json.dumps({"topic": "publicTrade.BTCUSDT", "data": [{"s": "BTCUSDT", "i": f"t{n}", "T": 1000 + n, "p": "60000.00" if n % 2 else "60000.10", "v": "1.5", "S": "Sell" if n % 2 else "Buy", "seq": n}]})
                    for n in range(1, 50)]
    binance_books = [json.dumps({"e": "depthUpdate", "E": 1000 + n, "T": 1000 + n, "s": "BTCUSDT", "U": 101 + n, "u": 101 + n, "b": [["59999.90", f"{1 + n % 2}"]], "a": []}) for n in range(40)]
    binance_trades = [json.dumps({"e": "trade", "E": 1000 + n, "T": 1000 + n, "s": "BTCUSDT", "t": n, "p": "59999.90" if n % 2 else "60000.00", "q": "2", "m": bool(n % 2)}) for n in range(1, 40)]
    return bybit_books, bybit_trades, binance_books, binance_trades


class PaperOnTheQueueSimulator(unittest.IsolatedAsyncioTestCase):
    async def _session(self, base: Path, **kw):
        bybit_books, bybit_trades, binance_books, binance_trades = feeds()
        clock = StepClock()

        async def http_getter(url, timeout):
            await asyncio.sleep(0)
            return json.dumps({"lastUpdateId": 100, "bids": [["59999.90", "1"]], "asks": [["60000.00", "1"]]}), clock()

        return LivePaperSession(
            WATCH_CONFIG, base / "live", "queue-sim",
            LiveFeedSettings(max_events=90, reconnect_min_seconds=0.001, reconnect_max_seconds=0.002, durable=False, udp_enabled=False, trade_streams_enabled=True),
            websocket_connector=RoutingConnector(binance_books and __import__("test_live_feed").FakeWebSocket(binance_books), __import__("test_live_feed").FakeWebSocket(binance_trades),
                                                 [BybitTopicSocket(bybit_books, []), BybitTopicSocket([], bybit_trades)]),
            http_getter=http_getter, clock_ns=clock, tick_seconds=10, **kw)

    async def test_the_session_runs_on_the_queue_simulator_and_a_post_only_order_fills_from_a_print(self):
        with tempfile.TemporaryDirectory() as directory:
            paper = await self._session(Path(directory), queue_simulation={})
            self.assertIsInstance(paper.feeder, SimulatedVenueFeeder)
            adapters = paper.session.router.adapters
            self.assertTrue(adapters and all(isinstance(a, QueueAwareVenueAdapter) for a in adapters.values()))
            self.assertEqual(len({id(a.executor) for a in adapters.values()}), 1)                       # one executor behind every venue
            await asyncio.wait_for(paper.run(), timeout=10)
            for venue, view in paper._views.items():
                self.assertTrue(view.ready, venue)                                                         # the persistent view books were fed by the live events
            # an order placed through the session's own router lands in the queue model and is filled by a later print on that venue
            venue = "BYBIT"
            book = paper.session.books[(venue, paper.cfg.instrument_id)]
            request = CanonicalOrderRequest.create(
                action=__import__("crypto_stat_arb.execution", fromlist=["OrderAction"]).OrderAction.SUBMIT, order_id="probe-1", parent_opportunity_id="op", parent_order_id="parent",
                instrument_id=paper.cfg.instrument_id, venue=venue, side=Side.BUY, price=Decimal("60000.00"), quantity=Decimal("0.001"), order_type=OrderType.LIMIT,
                time_in_force=TimeInForce.GTC, post_only=True, created_ts_ns=paper.session.last_event_ts_ns + 1)
            (ack,) = adapters[venue].handle_at(request, book, request.created_ts_ns)
            self.assertEqual(ack.event_type, ExecutionEventType.ACKNOWLEDGED)
            self.assertEqual(len(adapters[venue].executor.live_orders(venue)), 1)

    async def test_a_ledger_event_cuts_an_incident_with_the_recording_and_the_journals(self):
        """W2b (owner 17 Nov): in a paper session a ledger event of the trigger table cuts a window of the live recording into <session>/incidents/<id>/, with the paper journals of the same window, and the
        session summary reports it. With no incident block nothing is built and no directory is made."""
        from crypto_stat_arb.live_feed import SEED_LABEL
        policy = {"enabled": True, "pre_seconds": 0.02, "post_seconds": 0.005, "mark_seconds": 0.002, "cooldown_seconds": 0.0, "min_free_bytes": 0}
        with tempfile.TemporaryDirectory() as directory:
            paper = await self._session(Path(directory), queue_simulation={}, incident_capture=policy)
            incidents = paper.service.incidents
            self.assertIsNotNone(incidents)
            seen = {"n": 0}
            inner = paper.service.event_listener

            def listener(event, book, state, accepted):
                inner(event, book, state, accepted)
                seen["n"] += 1
                if seen["n"] == 60:
                    paper.session.ledger.record("BREAKER_TRIP", event.receive_ts_ns, cause="test")       # the ledger sink raises the rule
            paper.service.event_listener = listener
            await asyncio.wait_for(paper.run(), timeout=10)
            report = incidents.report()
            self.assertEqual((report["counts"]["captures"], report["triggers_by_rule"]), (1, {"breaker_trip": 1}))
            capture = report["captures"][0]
            out = Path(capture["directory"])
            self.assertEqual(out.parent, paper.service.recorder.session_dir / "incidents")
            manifest = json.loads((out / "incident_manifest.json").read_text())
            self.assertEqual((manifest["rule"], manifest["triggers"][0]["source"]), ("breaker_trip", "ledger"))
            self.assertGreaterEqual(manifest["window"]["pre_seconds"], 0.02)
            self.assertGreater(manifest["frame_counts"]["canonical"], 0)
            self.assertTrue(any(s["status"] == SEED_LABEL for s in manifest["seeds"].values()))
            ledger_rows = [json.loads(line) for line in (out / "paper" / "ledger_stream.jsonl").read_text().splitlines()]
            self.assertIn("BREAKER_TRIP", [row["event_type"] for row in ledger_rows])                    # the journal rows of the window are cut with it
            self.assertTrue((out / "paper" / "paper_timestamps.jsonl").exists())
            from new_backtest.session_replay import iter_recorded_events
            self.assertGreater(len(list(iter_recorded_events(out))), manifest["frame_counts"]["canonical"])        # the window opens in the replay's reader (the seeds are extra rows)
        with tempfile.TemporaryDirectory() as directory:
            paper = await self._session(Path(directory), queue_simulation={})
            self.assertIsNone(paper.service.incidents)
            await asyncio.wait_for(paper.run(), timeout=10)
            self.assertFalse((paper.service.recorder.session_dir / "incidents").exists())

    async def test_it_is_refused_with_other_adapters_or_outside_paper_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "INTERNAL_PAPER only"):
                await self._session(Path(directory), queue_simulation={}, adapters={"BINANCE": object(), "BYBIT": object()})


class PaperWiringEqualsReplayWiring(unittest.TestCase):
    """D7c criterion 1 in miniature: the same canonical events and the same probe order through (a) the replay wiring (feeder, the core session applying the books) and (b) the paper wiring
    (a LivePaperSession built offline, the live service's books receiving each event, then its own listeners) give the same fills, to the nanosecond."""

    def _events(self):
        from crypto_stat_arb.models import EventType, Level, MarketEvent, TradeEvent
        inst, out = "BTC-USDT-SPOT", []
        for venue in ("BINANCE", "BYBIT"):
            out.append(MarketEvent(event_id=f"{venue}-s", event_type=EventType.BOOK_SNAPSHOT, venue=venue, instrument_id=inst, exchange_ts_ns=1_000_000_000, receive_ts_ns=1_000_000_000, sequence=1,
                                   source_ts_ns=1_000_000_000, sequence_start=1, raw_ref="t", adapter_version="t", bids=(Level(Decimal("60000.00"), Decimal("2")),), asks=(Level(Decimal("60000.10"), Decimal("2")),)))
        t = 1_050_000_000
        for n in range(1, 40):
            t += 20_000_000
            out.append(MarketEvent(event_id=f"BYBIT-d{n}", event_type=EventType.BOOK_DELTA, venue="BYBIT", instrument_id=inst, exchange_ts_ns=t, receive_ts_ns=t, sequence=1 + n, source_ts_ns=t,
                                   sequence_start=1 + n, raw_ref="t", adapter_version="t", bids=(Level(Decimal("60000.00"), Decimal(str(1 + n % 3))),), asks=()))
            out.append(MarketEvent(event_id=f"BINANCE-d{n}", event_type=EventType.BOOK_DELTA, venue="BINANCE", instrument_id=inst, exchange_ts_ns=t + 1, receive_ts_ns=t + 1, sequence=1 + n, source_ts_ns=t + 1,
                                   sequence_start=1 + n, raw_ref="t", adapter_version="t", bids=(Level(Decimal("60000.00"), Decimal(str(1 + n % 2))),), asks=()))
            if n % 2 == 0:
                out.append(TradeEvent(event_id=f"BYBIT-t{n}", venue="BYBIT", instrument_id=inst, trade_id=f"t{n}", exchange_ts_ns=t + 2, source_ts_ns=t + 2, receive_ts_ns=t + 2,
                                      price=Decimal("60000.00"), quantity=Decimal("3"), aggressor_side="SELL"))
        return sorted(out, key=lambda e: (e.receive_ts_ns, e.event_id))

    def _request(self, venue, ts):
        from crypto_stat_arb.execution import OrderAction
        return CanonicalOrderRequest.create(action=OrderAction.SUBMIT, order_id="p1", parent_opportunity_id="op", parent_order_id="parent", instrument_id="BTC-USDT-SPOT", venue=venue, side=Side.BUY,
                                            price=Decimal("60000.00"), quantity=Decimal("0.5"), order_type=OrderType.LIMIT, time_in_force=TimeInForce.GTC, post_only=True, created_ts_ns=ts)

    def _run(self, session, adapters, executor, on_book, on_trade):
        from crypto_stat_arb.models import TradeEvent
        fills = []
        session.router._deliver_resting_fills = lambda venue, produced, now_ns, exchange_ts_ns=None: fills.extend((now_ns, float(cb.last_fill_quantity), float(cb.average_price)) for rq, cb in produced) or len(produced)
        placed = False
        for ev in self._events():
            if not placed and ev.receive_ts_ns >= 1_100_000_000:
                placed = True
                (ack, *_) = adapters["BYBIT"].handle_at(self._request("BYBIT", ev.receive_ts_ns), session.books[("BYBIT", "BTC-USDT-SPOT")], ev.receive_ts_ns)
                self.assertEqual(ack.event_type, ExecutionEventType.ACKNOWLEDGED)
            (on_trade if isinstance(ev, TradeEvent) else on_book)(ev)
        return fills

    def test_the_same_events_and_order_give_the_same_fills(self):
        from crypto_stat_arb.config import load_config
        from crypto_stat_arb.session import TradingSession
        from crypto_stat_arb.simulation.queue_adapter import build_queue_simulation
        cfg, _ = load_config(Path(__file__).resolve().parents[1] / "config/paper_watch.json")
        adapters, views, states, executor = build_queue_simulation(cfg)
        replay = TradingSession(cfg, execution_mode=ExecutionMode.INTERNAL_SIMULATION, adapters=adapters, strategies=[])
        feeder = SimulatedVenueFeeder(replay, {v: v for v in cfg.venues}, views, states, adapters, ets_of=lambda ns: None)
        a = self._run(replay, adapters, executor, lambda e: feeder.on_book(e), lambda e: feeder.on_trade(e))
        clock = {"now": 0}
        with tempfile.TemporaryDirectory() as tmp:
            paper = LivePaperSession(Path(__file__).resolve().parents[1] / "config/paper_watch.json", Path(tmp) / "out", "wiring", LiveFeedSettings(udp_enabled=False, durable=False),
                                     queue_simulation={}, clock_ns=lambda: clock["now"], tick_seconds=3600)
            paper.session.strategies.clear()
            books = paper.service.books

            def on_book(ev):
                clock["now"] = ev.receive_ts_ns
                books[ev.venue].apply(ev)
                paper.service.book_gate.allow(tuple(books.values()), ev.receive_ts_ns)
                paper._on_event(ev, books[ev.venue], books[ev.venue].state, True)

            def on_trade(ev):
                clock["now"] = ev.receive_ts_ns
                paper._on_trade(ev)

            b = self._run(paper.session, paper.session.router.adapters, paper.queue_executor, on_book, on_trade)
            paper._timestamps.close()
        self.assertTrue(a, "the probe order must fill in this stream")
        self.assertEqual(a, b)

    def test_paper_adapters_carry_the_venue_lot_as_the_replay_does(self):
        """User 7 Dec (maker.fill_lot_floor): the paper builder sets each adapter's lot_size from the instrument master (the replay sets it since 2 Dec), and the adapter hands it to every order."""
        from crypto_stat_arb.config import load_config
        from crypto_stat_arb.simulation.queue_adapter import build_queue_simulation
        cfg, _ = load_config(Path(__file__).resolve().parents[1] / "config/paper_watch.json")
        adapters, _views, _states, executor = build_queue_simulation(cfg, {"fill_lot_floor": True})
        self.assertTrue(executor.config.fill_lot_floor)
        for v, a in adapters.items():
            self.assertEqual(a.lot_size, float(cfg.instruments.get(v, cfg.instrument_id).quantity_step))



class PaperRecordsTradeProcessingTimes(unittest.TestCase):
    """Parity close-out option (c) (owner 4 Dec, "go ahead with option (c), record trade processing times"): paper_timestamps.jsonl carried a receive and a processed time for every BOOK
    event (EVENT rows) but none for prints, so at stage E 2280.7 s it could not be shown whether paper's prints reached its simulated venue before or after its own replace. Now every
    print paper handles gets a TRADE row: its event id, venue, exchange, receive and processed time (the session clock when paper starts handling it) and its arrival ordinal. Market data
    only (no order data); observation only: nothing the session decides reads it."""

    def _paper(self, tmp, clock):
        return LivePaperSession(Path(__file__).resolve().parents[1] / "config/paper_watch.json", Path(tmp) / "out", "trade-ts", LiveFeedSettings(udp_enabled=False, durable=False),
                                queue_simulation={}, clock_ns=lambda: clock["now"], tick_seconds=3600)

    def _trade(self, receive_ns, ordinal):
        from crypto_stat_arb.models import TradeEvent
        return TradeEvent(event_id=f"BYBIT-t{ordinal}", venue="BYBIT", instrument_id="BTC-USDT-SPOT", trade_id=f"t{ordinal}", exchange_ts_ns=receive_ns - 2_000_000, source_ts_ns=receive_ns - 2_000_000,
                          receive_ts_ns=receive_ns, price=Decimal("60000.00"), quantity=Decimal("0.5"), aggressor_side="SELL", arrival_ordinal=ordinal)

    def test_each_print_gets_a_trade_row_with_its_processed_time(self):
        clock = {"now": 0}
        with tempfile.TemporaryDirectory() as tmp:
            paper = self._paper(tmp, clock)
            paper.session.strategies.clear()
            for n, (recv, lag) in enumerate(((1_000_000_000, 5_000_000), (1_000_100_000, 91_000_000)), start=1):
                clock["now"] = recv + lag                                  # paper handles the print `lag` after it arrived (a processing backlog)
                paper._on_trade(self._trade(recv, n))
            paper._flush_for_incident()                                          # the market rows wait for the bounded flush
            paper._timestamps.close()
            rows = [json.loads(x) for x in (paper.output_dir / "paper_timestamps.jsonl").read_text().splitlines() if x.strip()]
        trades = [r for r in rows if r.get("record_type") == "TRADE"]
        self.assertEqual([(r["event_id"], r["venue"], r["receive_ts_ns"], r["processed_ts_ns"], r["exchange_ts_ns"], r["arrival_ordinal"]) for r in trades],
                         [("BYBIT-t1", "BYBIT", 1_000_000_000, 1_005_000_000, 998_000_000, 1), ("BYBIT-t2", "BYBIT", 1_000_100_000, 1_091_100_000, 998_100_000, 2)])
        self.assertTrue(all(set(r) == {"record_type", "event_id", "venue", "exchange_ts_ns", "receive_ts_ns", "processed_ts_ns", "arrival_ordinal"} for r in trades))   # market data only

    def test_each_ticker_run_gets_a_tick_row(self):
        """Paper's 50 ms idle ticker runs the session's timers on the wall clock between events (session.tick). Until 4 Dec its runs were not recorded, so a replay could not reproduce
        when paper's timers ran (parity close-out: stage E's first hedge, likely filled by a tick before a late-processed Binance update). Now each run writes a TICK row."""
        clock = {"now": 5_000_000_000}
        with tempfile.TemporaryDirectory() as tmp:
            paper = LivePaperSession(Path(__file__).resolve().parents[1] / "config/paper_watch.json", Path(tmp) / "out", "tick-ts", LiveFeedSettings(udp_enabled=False, durable=False),
                                     queue_simulation={}, clock_ns=lambda: clock["now"], tick_seconds=0.002)
            paper.session.strategies.clear()
            ticked = []
            real_tick = paper.session.tick
            paper.session.tick = lambda now: ticked.append(now) or real_tick(now)

            async def run():
                task = asyncio.create_task(paper._ticker())
                for _ in range(4):
                    await asyncio.sleep(0.03)
                    clock["now"] += 1_000_000
                paper.service.stop_event.set()
                await asyncio.wait_for(task, 2)
            asyncio.run(run())
            paper._flush_for_incident()                                          # the market rows wait for the bounded flush
            paper._timestamps.close()
            rows = [json.loads(x) for x in (paper.output_dir / "paper_timestamps.jsonl").read_text().splitlines() if x.strip()]
        ticks = [r for r in rows if r.get("record_type") == "TICK"]
        self.assertGreaterEqual(len(ticks), 4)
        self.assertEqual([r["ts_ns"] for r in ticks], ticked)                   # one row per session.tick, at the time it ran
        self.assertTrue(all(set(r) == {"record_type", "ts_ns"} for r in ticks))

    def test_trade_rows_follow_the_bounded_flush_of_event_rows(self):
        clock = {"now": 1_000_000_000}
        with tempfile.TemporaryDirectory() as tmp:
            paper = self._paper(tmp, clock)
            paper.session.strategies.clear()
            paper._journal_interval_ns = 10**18                            # no interval flush inside the test
            synced = []
            paper._journal_sync = lambda: synced.append(1)
            before = paper._event_rows_unflushed
            paper._on_trade(self._trade(1_000_000_000, 1))
            self.assertEqual(paper._event_rows_unflushed, before + 1)     # counted with the EVENT rows (recorder_flush_writes 200 by default), not flushed per record
            self.assertEqual(synced, [])
            paper._timestamps.close()


class TestnetFeeCase(unittest.TestCase):
    """Owner 22 Nov (A3 T1, in chat: "Labelled testnet fee case"): the testnet accounts are on retail rates, so the start-up fee check refused v1_18's VIP presets (correctly). The testnet command now
    accepts ONE kind of override: fee_presets.<venue> set to that venue's TESTNET tier (the accounts' own rates), with a case label. Every other override is refused before anything is built."""

    def test_only_the_testnet_fee_tiers_with_a_case_label_are_accepted(self):
        from crypto_stat_arb import cli
        from crypto_stat_arb.fees import FEE_TIERS, TESTNET_FEE_TIERS
        ok = ["fee_presets.bybit=bybit_perp_testnet", "fee_presets.binance=binance_perp_testnet"]
        self.assertEqual(cli.testnet_override_problems(ok, "testnet_account_fees"), [])
        self.assertEqual(cli.testnet_override_problems([], None), [])
        self.assertIn("needs --strategy-case", " ".join(cli.testnet_override_problems(ok, None)))
        for bad in ("arb.p_fail=0.1", "fee_presets.bybit=bybit_perp_mm", "fee_presets.bybit=binance_perp_testnet", "fee_presets.okx=bybit_perp_testnet", "fee_presets.bybit"):
            self.assertTrue(cli.testnet_override_problems([bad], "c"), bad)
        self.assertEqual({(FEE_TIERS[t]["venue"], FEE_TIERS[t]["maker_fee_bps"], FEE_TIERS[t]["taker_fee_bps"]) for t in TESTNET_FEE_TIERS},
                         {("BYBIT", "2.0", "5.5"), ("BINANCE", "2.0", "4.0")})          # the rates the 22 Nov start-up check read on the testnet accounts

    def test_no_profile_names_a_testnet_tier(self):
        from crypto_stat_arb.fees import TESTNET_FEE_TIERS
        from new_backtest.profiles import load_profile
        root = Path(__file__).resolve().parents[1] / "profiles"
        for f in sorted(root.glob("*.yaml")):
            doc = load_profile(f.stem) if not f.stem.endswith(".freeze") else None
            if doc is None:
                continue
            self.assertFalse(set((doc.get("fee_presets") or {}).values()) & TESTNET_FEE_TIERS, f.stem)

    def test_any_other_override_is_refused_before_any_secret_is_read(self):
        cmd = TestnetCommand()
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cand = cmd.config(tmp)
            for overrides, case in ((["arb.p_fail=0.1"], "c"), (["fee_presets.bybit=bybit_perp_mm"], "c"), (["fee_presets.bybit=bybit_perp_testnet"], None)):
                err, calls = cmd.run_cmd(cmd.args(tmp, cand, strategy_set=overrides, strategy_case=case), cmd.fakes(cand))
                self.assertIsInstance(err, SystemExit, overrides)
                self.assertIn("venue_testnet refuses profile overrides", str(err))
                self.assertEqual(calls, [], overrides)



class RestartReconciliationAtStart(unittest.TestCase):
    """Owner 23 Nov (fix a): a live session that sends real orders keeps its plans in a plan store outside the session folder, holds new risk from construction, and runs
    OMS.reconcile_account_after_restart once when its books are first valid, so a restarted session finds and manages a quote a killed one left. Fake venues only: no network, no key."""

    def snapshot_fakes(self, cmd, cfg, foreign=()):
        from crypto_stat_arb.models import OrderState
        from crypto_stat_arb.plan_store import VenueAccountSnapshot, VenueOrderSnapshot
        fakes = cmd.fakes(cfg)
        for venue, fake in fakes.items():
            def account_snapshot(since_ns, fake=fake, venue=venue):
                orders = [VenueOrderSnapshot(order_id=oid, venue=venue, instrument_id="SOL-USDT-PERP", state=OrderState.ACKNOWLEDGED, filled_quantity=Decimal("0"), average_price=Decimal("0"))
                          for oid in fake.open]
                orders += [VenueOrderSnapshot(order_id=oid, venue=venue, instrument_id="SOL-USDT-PERP", state=OrderState.CANCELLED, filled_quantity=Decimal("0"), average_price=Decimal("0"))
                           for v, oid in foreign if v == venue]
                return VenueAccountSnapshot(venue=venue, orders=tuple(orders), executions=(), positions={"SOL-USDT-PERP": Decimal("0")})
            fake.account_snapshot = account_snapshot
        return fakes

    def build(self, tmp, session_id, adapters):
        cmd = TestnetCommand()
        cfg = cmd.config(tmp)
        paper, _ = cmd.run_cmd(cmd.args(tmp, cfg, session_id=session_id), adapters)
        self.assertNotIsInstance(paper, SystemExit, str(paper))
        return paper

    def close(self, paper):
        LivePaperRunsTheProfileStrategy().close(paper)
        store = paper.session.oms.plan_store
        if store is not None:
            store.connection.close()

    def test_the_store_sits_at_the_output_root_and_new_risk_is_held_until_the_reconciliation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cmd = TestnetCommand()
            paper = self.build(tmp, "s1", self.snapshot_fakes(cmd, cmd.config(tmp)))
            try:
                self.assertTrue(paper.restart_reconcile)
                self.assertEqual(Path(paper.plan_store_path), (tmp / "out" / "plan_store.sqlite"))        # outside the session folder, so a restart with a new session id finds it
                self.assertIsNotNone(paper.session.oms.plan_store)
                self.assertTrue(paper.session.oms.restart_reconcile_gate)
                self.assertEqual(paper.session.oms._restart_account_problems, {"ALL": ["restart_reconciliation_pending"]})
                self.assertEqual(paper.restart_summary()["ran"], False)                                  # the books never became valid: nothing ran, no new risk
                report = paper._reconcile_after_restart(paper.clock_ns())                              # a clean account
                self.assertTrue(report["gate_open"])
                self.assertEqual(paper.restart_summary()["problem_counts"], {})
            finally:
                self.close(paper)

    def test_owner_rule_a_closed_unfilled_order_no_plan_knows_is_reported_only(self):
        """Owner 23 Nov: an order no plan knows that the venue shows CANCELLED with no fill (its own filled quantity) cannot have moved the position: it is reported, and the gate opens when the
        position agrees. Was: it held new risk for 24 h."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cmd = TestnetCommand()
            paper = self.build(tmp, "s1", self.snapshot_fakes(cmd, cmd.config(tmp), foreign=(("BINANCE", "drill-order-1"),)))
            try:
                report = paper._reconcile_after_restart(paper.clock_ns())
                self.assertTrue(report["gate_open"], report)
                self.assertEqual(report["unknown_closed_unfilled_reported"], {"BINANCE": 1})
                self.assertEqual((paper.restart_summary()["problem_counts"], paper.restart_summary()["unknown_closed_unfilled_reported"]), ({}, 1))
                self.assertEqual([e["count"] for e in paper.session.oms.ledger.events if e["event_type"] == "RESTART_UNKNOWN_ORDER_REPORTED"], [1])
            finally:
                self.close(paper)

    def test_an_operator_acknowledgement_passes_listed_closed_drill_orders_on_testnet_only(self):
        """Owner 4 Dec: --restart-ack names testnet drill orders. Without it a filled drill order (and its execution) holds new risk; with it, listed and closed at the venue, the gate opens.
        The summary keeps the file's sha256 and counts only. An internal-paper session refuses the file."""
        import json as _json
        from crypto_stat_arb.models import OrderState
        from crypto_stat_arb.plan_store import VenueAccountSnapshot, VenueExecution, VenueOrderSnapshot
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cmd = TestnetCommand()
            cfg = cmd.config(tmp)
            ack = tmp / "ack.json"
            ack.write_text(_json.dumps({"reference": "owner 4 Dec: testnet drill orders", "orders": [{"venue": "BYBIT", "order_id": "drill-9"}]}))

            def fakes_with_a_filled_drill():
                fakes = cmd.fakes(cfg)
                for venue, fake in fakes.items():
                    def account_snapshot(since_ns, venue=venue):
                        orders, executions = (), ()
                        if venue == "BYBIT":
                            orders = (VenueOrderSnapshot(order_id="drill-9", venue=venue, instrument_id="SOL-USDT-PERP", state=OrderState.FILLED, filled_quantity=Decimal("0.1"), average_price=Decimal("100")),)
                            executions = (VenueExecution("x-9", "drill-9", venue, "SOL-USDT-PERP", Decimal("0.1"), Decimal("100"), 1),)
                        return VenueAccountSnapshot(venue=venue, orders=orders, executions=executions, positions={"SOL-USDT-PERP": Decimal("0")})
                    fake.account_snapshot = account_snapshot
                return fakes

            for session_id, kw, opens in (("no-ack", {}, False), ("with-ack", {"restart_ack": str(ack)}, True)):
                paper, _ = cmd.run_cmd(cmd.args(tmp, cfg, session_id=session_id, **kw), fakes_with_a_filled_drill())
                self.assertNotIsInstance(paper, SystemExit, str(paper))
                try:
                    report = paper._reconcile_after_restart(paper.clock_ns())
                    self.assertEqual(report["gate_open"], opens, (session_id, report))
                    summary = paper.restart_summary()
                    if opens:
                        self.assertEqual((summary["acknowledged_by_operator"], summary["acknowledgement"]["orders"], summary["problem_counts"]), (1, 1, {}))
                        self.assertEqual(len(summary["acknowledgement"]["sha256"]), 64)
                        self.assertNotIn("drill-9", _json.dumps(summary))                                     # counts only, no order ids in the summary
                    else:
                        self.assertNotIn("acknowledgement", summary)
                        self.assertEqual(summary["problem_counts"], {"unknown_venue_order": 1, "execution_for_unknown_order": 1})
                finally:
                    self.close(paper)
                    (tmp / "out" / "plan_store.sqlite").unlink(missing_ok=True)
            with self.assertRaisesRegex(ValueError, "VENUE_TESTNET"):
                cmd.run_cmd(cmd.args(tmp, cfg, session_id="paper", execution_mode="internal_paper", real_orders_testnet=False, queue_sim=True, restart_ack=str(ack)))

    def test_a_restarted_session_finds_the_resting_quote_and_adopts_it_without_a_second_order(self):
        from crypto_stat_arb.models import MarketEvent, OrderState, Side
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cmd = TestnetCommand()
            adapters = self.snapshot_fakes(cmd, cmd.config(tmp))
            first = self.build(tmp, "s1", adapters)
            try:
                self.assertTrue(first._reconcile_after_restart(first.clock_ns())["gate_open"])
                inst = first.cfg.instrument_id
                for venue in first.cfg.venues:
                    first.session.books[(venue, inst)].apply(MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": venue, "instrument_id": inst, "exchange_ts_ns": first.clock_ns(),
                                                                                     "source_ts_ns": first.clock_ns(), "receive_ts_ns": first.clock_ns(), "sequence": 1,
                                                                                     "bids": [{"price": "100.00", "quantity": "50"}], "asks": [{"price": "100.10", "quantity": "50"}]}))
                from crypto_stat_arb.models import Opportunity
                now = first.clock_ns()
                fingerprint = first.session.oms.eligibility_policy.evaluate(first.session.books, now).fingerprint if first.session.oms.eligibility_policy is not None else ""
                opportunity = Opportunity(opportunity_id="opp-restart-a", strategy_id="t", instrument_id=inst, observed_ts_ns=now, buy_venue="BYBIT", sell_venue="BINANCE", eligibility_fingerprint=fingerprint,
                                          buy_price=Decimal("99.90"), sell_price=Decimal("100.00"), quantity=Decimal("0.1"), gross_edge_bps=Decimal("10"), estimated_net_edge_bps=Decimal("2"),
                                          source_event_ids=tuple(first.session.books[(v, inst)].last_event_id for v in ("BYBIT", "BINANCE")))   # the books it was built from (route eligibility)
                plan = first.session.oms.execute(opportunity, first.session.books, maker_venue="BYBIT")      # an arb package: the maker quote rests on Bybit (the fake venue), no fill
                quote = plan.children[0]
                self.assertEqual(quote.state, OrderState.ACKNOWLEDGED)
                self.assertIn(quote.order_id, adapters["BYBIT"].open)
            finally:
                self.close(first)                                                                      # the first session is "killed": its quote is still resting at the venue
            submits_before = len(adapters["BYBIT"].submits)
            second = self.build(tmp, "s2", adapters)                                                   # a new session id, the same output root: the same store
            try:
                oms = second.session.oms
                self.assertIn(plan.parent_id, oms.plans)                                               # the killed session's plan is back
                self.assertIn(plan.parent_id, oms._restart_unreconciled)
                report = second._reconcile_after_restart(second.clock_ns())
                self.assertTrue(report["gate_open"], report)
                self.assertNotIn(plan.parent_id, oms._restart_unreconciled)                            # adopted: the venue still holds it and the account agrees
                child = next(c for c in oms.plans[plan.parent_id].children if c.order_id == quote.order_id)
                self.assertEqual(child.state, OrderState.ACKNOWLEDGED)                                 # managed by the new session from here (validity or its lifetime can end it)
                self.assertEqual(len(adapters["BYBIT"].submits), submits_before)                        # no second order for it
                self.assertTrue(oms.withdraw_quote(child.order_id, second.clock_ns(), "drill", None))  # and the new session can withdraw it
                self.assertNotIn(quote.order_id, adapters["BYBIT"].open)
            finally:
                self.close(second)

    def test_an_internal_paper_session_builds_no_store_and_holds_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            paper, _ = LivePaperRunsTheProfileStrategy().build(Path(tmp))
            try:
                self.assertFalse(paper.restart_reconcile)
                self.assertIsNone(paper.session.oms.plan_store)
                self.assertFalse(paper.session.oms.restart_reconcile_gate)
                self.assertIsNone(paper.restart_summary())
                self.assertEqual(list(Path(tmp).rglob("plan_store.sqlite")), [])
            finally:
                LivePaperRunsTheProfileStrategy().close(paper)



class GracefulStopCancelsQuotes(unittest.TestCase):
    """Owner 23 Nov (fix b): SIGINT / SIGTERM on a session that sends real orders flattens, cancels every resting post-only quote, drains for at most flatten_lead_seconds while the OMS keeps querying,
    then stops and reads each venue's open orders; a second signal stops at once. The run-length bound cancels the quotes explicitly too. Any other mode stops at once, as before. Fake venues only."""
    snapshot_fakes, build, close = RestartReconciliationAtStart.snapshot_fakes, RestartReconciliationAtStart.build, RestartReconciliationAtStart.close     # the helpers only, not the tests

    def rest_quote(self, paper):
        from crypto_stat_arb.models import MarketEvent, Opportunity
        self.assertTrue(paper._reconcile_after_restart(paper.clock_ns())["gate_open"])
        inst = paper.cfg.instrument_id
        for venue in paper.cfg.venues:
            paper.session.books[(venue, inst)].apply(MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": venue, "instrument_id": inst, "exchange_ts_ns": paper.clock_ns(),
                                                                             "source_ts_ns": paper.clock_ns(), "receive_ts_ns": paper.clock_ns(), "sequence": 1,
                                                                             "bids": [{"price": "100.00", "quantity": "50"}], "asks": [{"price": "100.10", "quantity": "50"}]}))
        now = paper.clock_ns()
        fp = paper.session.oms.eligibility_policy.evaluate(paper.session.books, now).fingerprint if paper.session.oms.eligibility_policy is not None else ""
        opp = Opportunity(opportunity_id=f"opp-stop-{now}", strategy_id="t", instrument_id=inst, observed_ts_ns=now, buy_venue="BYBIT", sell_venue="BINANCE", eligibility_fingerprint=fp,
                          buy_price=Decimal("99.90"), sell_price=Decimal("100.00"), quantity=Decimal("0.1"), gross_edge_bps=Decimal("10"), estimated_net_edge_bps=Decimal("2"),
                          source_event_ids=tuple(paper.session.books[(v, inst)].last_event_id for v in ("BYBIT", "BINANCE")))
        return paper.session.oms.execute(opp, paper.session.books, maker_venue="BYBIT").children[0]

    def test_a_signal_cancels_the_resting_quote_drains_and_then_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cmd = TestnetCommand()
            adapters = self.snapshot_fakes(cmd, cmd.config(tmp))
            paper = self.build(tmp, "s1", adapters)
            try:
                quote = self.rest_quote(paper)
                self.assertIn(quote.order_id, adapters["BYBIT"].open)
                paper.request_graceful_stop()
                self.assertTrue(paper.flatten_started)
                self.assertNotIn(quote.order_id, adapters["BYBIT"].open)                     # cancelled at the venue
                self.assertFalse(paper.service.stop_event.is_set())                         # not stopped yet: the drain step decides
                paper._stop_steps(paper.clock_ns())
                self.assertTrue(paper.service.stop_event.is_set())                          # nothing live, nothing owed: stops now
                s = paper.shutdown_summary()
                self.assertEqual((s["why"], s["live_quotes_at_stop"], s["oms_live_quotes_at_end"], s["venue_open_orders_after"]), ("signal", 0, 0, {"BINANCE": 0, "BYBIT": 0}))
            finally:
                self.close(paper)

    def test_a_quote_the_venue_will_not_cancel_is_waited_on_until_the_bound_then_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cmd = TestnetCommand()
            adapters = self.snapshot_fakes(cmd, cmd.config(tmp))
            paper = self.build(tmp, "s1", adapters)
            try:
                quote = self.rest_quote(paper)
                stubborn = adapters["BYBIT"]
                real = stubborn.handle
                stubborn.handle = lambda req, book: () if req.action.value == "CANCEL" else real(req, book)    # a cancel that is never answered: the order stays live
                paper.request_graceful_stop()
                paper._stop_steps(paper.clock_ns())
                self.assertFalse(paper.service.stop_event.is_set())                         # still live: wait
                paper._stop_steps(paper.clock_ns() + paper.flatten_lead_ns + 1)
                self.assertTrue(paper.service.stop_event.is_set())                          # the bound: stop and report what is left
                s = paper.shutdown_summary()
                self.assertEqual(s["live_quotes_at_stop"], 1)
                self.assertEqual(s["venue_open_orders_after"]["BYBIT"], 1)                  # the venue still shows it: reported, never hidden
            finally:
                self.close(paper)

    def test_a_second_signal_stops_at_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cmd = TestnetCommand()
            adapters = self.snapshot_fakes(cmd, cmd.config(tmp))
            paper = self.build(tmp, "s1", adapters)
            try:
                quote = self.rest_quote(paper)
                stubborn = adapters["BYBIT"]
                real = stubborn.handle
                stubborn.handle = lambda req, book: () if req.action.value == "CANCEL" else real(req, book)
                paper.request_graceful_stop()
                self.assertFalse(paper.service.stop_event.is_set())
                paper.request_graceful_stop()
                self.assertTrue(paper.service.stop_event.is_set())
                self.assertTrue(paper.shutdown_summary()["second_signal"])
            finally:
                self.close(paper)

    def test_the_run_length_bound_cancels_the_quotes_explicitly_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cmd = TestnetCommand()
            adapters = self.snapshot_fakes(cmd, cmd.config(tmp))
            paper = self.build(tmp, "s1", adapters)
            try:
                quote = self.rest_quote(paper)
                paper.started_ts_ns = paper.clock_ns() - int(paper.settings.max_runtime_seconds * 1e9)       # at the flatten lead
                paper._stop_steps(paper.clock_ns())
                self.assertTrue(paper.flatten_started)
                self.assertNotIn(quote.order_id, adapters["BYBIT"].open)
                self.assertEqual(paper.shutdown_summary()["why"], "run_length_bound")
                self.assertFalse(paper.service.stop_event.is_set())                         # the feed stops itself at the run length, as before
            finally:
                self.close(paper)

    def test_an_internal_paper_session_stops_at_once_as_before(self):
        with tempfile.TemporaryDirectory() as tmp:
            paper, _ = LivePaperRunsTheProfileStrategy().build(Path(tmp))
            try:
                self.assertFalse(paper.graceful_stop)
                paper.request_graceful_stop()
                self.assertTrue(paper.service.stop_event.is_set())
                self.assertIsNone(paper.shutdown_summary())
                self.assertFalse(paper.flatten_started)
            finally:
                LivePaperRunsTheProfileStrategy().close(paper)


if __name__ == "__main__":
    unittest.main()


class LivePaperCommandLineTests(unittest.TestCase):
    """Phase D, D7d prerequisite: the live-paper command can select the queue simulator and the Bybit book heartbeat; both are off by default."""

    def test_flags_exist_and_default_off(self):
        import argparse
        from crypto_stat_arb import cli
        import io, contextlib
        captured = {}
        orig = cli._run_live_paper

        async def fake(args):
            captured["args"] = args
            return {}
        cli._run_live_paper = fake
        orig_print = cli._print_live_result
        cli._print_live_result = lambda result: None
        try:
            import sys
            for argv, expect_q, expect_hb in ((["live-paper", "--config", "c.json"], False, 0.0),
                                              (["live-paper", "--config", "c.json", "--queue-sim", "--book-heartbeat-seconds", "0.25"], True, 0.25)):
                old_argv = sys.argv
                sys.argv = ["crypto-stat-arb", *argv]
                try:
                    cli.main()
                finally:
                    sys.argv = old_argv
                self.assertEqual((captured["args"].queue_sim, captured["args"].book_heartbeat_seconds), (expect_q, expect_hb))
                self.assertEqual(cli._live_settings(captured["args"]).book_heartbeat_seconds, expect_hb)
        finally:
            cli._run_live_paper = orig
            cli._print_live_result = orig_print

    def test_queue_sim_and_maker_dry_run_together_are_refused(self):
        import argparse, asyncio
        from crypto_stat_arb import cli
        args = argparse.Namespace(queue_sim=True, maker_dry_run=True, execution_mode="internal_paper")
        with self.assertRaises(SystemExit):
            asyncio.run(cli._run_live_paper(args))


class LivePaperRunsTheProfileStrategy(unittest.TestCase):
    """Phase D, D7d (owner 9 Nov): `live-paper` builds the profile's own strategy (ArbSessionStrategy over the v1_5 signal) with the profile's simulator and session rules, not the default spread strategy."""

    PROFILE = "perp_perp_maker_taker_v1_5"
    CANDIDATE = "perp_perp_maker_taker_v1_20"

    def build(self, tmp: Path, overrides=None, case_label=None):
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay, live_paper_setup
        profile = load_profile(self.PROFILE)
        rep = SessionReplay(apply_profile(profile, pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", data_root="", output_dir=""), profile)
        cfg_file = tmp / "cfg.json"
        cfg_file.write_text(json.dumps(rep.raw_config))
        setup = live_paper_setup(self.PROFILE, overrides=overrides, case_label=case_label)
        paper = LivePaperSession(cfg_file, tmp / "out", "profile-strategy", LiveFeedSettings(udp_enabled=False, binance_market="linear", bybit_market="linear", durable=False),
                                 queue_simulation=setup["queue_simulation"], session_kwargs=setup["session_kwargs"], strategy_builder=setup["strategy_builder"], tick_seconds=3600)
        return paper, setup

    def close(self, paper):
        if not paper.service.recorder._closed:
            paper.service.recorder.close({})
        paper.service.ohlc_writer.close()
        paper.service.ltp_writer.close()

    def test_rpi_flag_any_case_is_applied_to_papers_feeder_and_said_in_the_summary(self):
        """Parity (owner 4 Dec, "close these"): the live Bybit trade keeps the wire item as `native`, whose RPI field is upper case ("RPI"). Until 4 Dec a paper session ignored the profile's
        rpi_flag_any_case (v1_19, v1_20: true) and did not say so: its feeder never marked an upper-case RPI print as RPI, as the replay of the same profile does. Now the paper
        feeder reads the profile's switch, and the setup summary lists it as applied. (The mark changes a fill only with the maker block's exclude_rpi_trades on: off in v1_19 and v1_20.)"""
        from crypto_stat_arb.models import TradeEvent
        from crypto_stat_arb.simulation.queue_adapter import trade_is_rpi
        with tempfile.TemporaryDirectory() as tmp:
            paper, setup = self.build(Path(tmp), overrides=["rpi_flag_any_case=true"], case_label="paper_rpi_any_case")
            try:
                self.assertIs(paper.feeder.rpi_any_case, True)
                self.assertEqual(setup["profile_lifecycle"]["feed_settings_applied_in_paper"], ["rpi_flag_any_case"])
                print_ = TradeEvent(event_id="e", venue="BYBIT", instrument_id="SOL-USDT-PERP", trade_id="t", exchange_ts_ns=1, source_ts_ns=1, receive_ts_ns=1, price=Decimal("68.21"),
                                    quantity=Decimal("0.1"), aggressor_side="SELL", native={"RPI": True, "S": "Sell"})          # the live normaliser's shape (native = the wire item)
                self.assertTrue(trade_is_rpi(print_, paper.feeder.rpi_any_case))
            finally:
                self.close(paper)

    def test_without_the_switch_papers_feeder_is_unchanged_and_nothing_is_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            paper, setup = self.build(Path(tmp))
            try:
                self.assertFalse(getattr(paper.feeder, "rpi_any_case", False))                 # v1_5 sets no rpi_flag_any_case: today's paper, unchanged
                self.assertNotIn("feed_settings_applied_in_paper", setup["profile_lifecycle"])
            finally:
                self.close(paper)

    def test_the_candidate_cancel_sweep_switch_reaches_the_paper_oms(self):
        """Owner 6 Dec (cancel sweep, live risk): a paper session built from the CANDIDATE through live_paper_setup (the same setup function the live-paper and venue-testnet commands
        load with --strategy-setup) has the OMS cancel sweep on order_may_be_live; v1_19 (no key) keeps today's sweep."""
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay, live_paper_setup
        for name, want in ((self.CANDIDATE, True), ("perp_perp_maker_taker_v1_19", False)):
            with tempfile.TemporaryDirectory() as tmp:
                tmp = Path(tmp)
                profile = load_profile(name)
                rep = SessionReplay(apply_profile(profile, pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", data_root="", output_dir=""), profile)
                cfg_file = tmp / "cfg.json"
                cfg_file.write_text(json.dumps(rep.raw_config))
                setup = live_paper_setup(name)
                paper = LivePaperSession(cfg_file, tmp / "out", "sweep-switch", LiveFeedSettings(udp_enabled=False, binance_market="linear", bybit_market="linear", durable=False),
                                         queue_simulation=setup["queue_simulation"], session_kwargs=setup["session_kwargs"], strategy_builder=setup["strategy_builder"], tick_seconds=3600)
                try:
                    self.assertIs(paper.session.oms.cancel_live_only, want, name)
                finally:
                    self.close(paper)

    def test_valid_pair_reaches_the_paper_feed_gate_and_the_session(self):
        """Owner 6 Dec (EMS and routing order, step 1 of "close these"): oms.book_gate_rule valid_pair was refused by live_paper_setup (replay only), so the normal paper / testnet command could
        not start a three-venue session. Now the paper session starts; the live feed service's gate (the gate paper acts on) gets min_valid_books 2 and the session the rule; with one of three books
        invalid the feed gate stays open and names that venue hidden. Without the key both are as before."""
        from types import SimpleNamespace
        from crypto_stat_arb.book_gate import BookIntegrityGate
        from crypto_stat_arb.orderbook import BookState
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay, live_paper_setup
        for overrides, want in ((["oms.book_gate_rule=valid_pair"], 2), ([], None)):
            with tempfile.TemporaryDirectory() as tmp:
                tmp = Path(tmp)
                profile = load_profile(self.CANDIDATE)
                rep = SessionReplay(apply_profile(profile, pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", data_root="", output_dir=""), profile)
                cfg_file = tmp / "cfg.json"
                cfg_file.write_text(json.dumps(rep.raw_config))
                setup = live_paper_setup(self.CANDIDATE, overrides=overrides, case_label="valid-pair-paper-test" if overrides else None)
                paper = LivePaperSession(cfg_file, tmp / "out", "valid-pair", LiveFeedSettings(udp_enabled=False, binance_market="linear", bybit_market="linear", durable=False),
                                         queue_simulation=setup["queue_simulation"], session_kwargs=setup["session_kwargs"], strategy_builder=setup["strategy_builder"], tick_seconds=3600)
                try:
                    self.assertEqual(paper.service.book_gate.min_valid_books, want)
                    self.assertEqual(paper.session.book_gate_rule, "valid_pair" if want else "every_venue")
                finally:
                    self.close(paper)
        book = lambda v, ok: SimpleNamespace(venue=v, state=BookState.VALID if ok else BookState.SYNCING, mark_stale_age=lambda *a: None, mark_stale=lambda *a: None)
        gate = BookIntegrityGate(10**9, lambda *_a: 0, min_valid_books=2)                 # the rule the feed gate now carries (book_gate.py, unchanged)
        self.assertTrue(gate.allow((book("BYBIT", True), book("BINANCE", True), book("OKX", False)), 1, {"BYBIT": 0, "BINANCE": 0, "OKX": 0}))
        self.assertEqual(gate.hidden_venues, ("OKX",))

    def test_the_candidate_lists_rpi_as_applied_not_as_ignored(self):
        from new_backtest.session_replay import live_paper_setup
        life = live_paper_setup(self.CANDIDATE)["profile_lifecycle"]
        self.assertEqual(life["feed_settings_applied_in_paper"], ["rpi_flag_any_case"])
        self.assertNotIn("rpi_flag_any_case", life.get("replay_only_settings_not_applied_in_paper", []))

    def test_the_session_runs_arb_session_strategy_not_the_default_spread_strategy(self):
        with tempfile.TemporaryDirectory() as tmp:
            paper, setup = self.build(Path(tmp))
            try:
                names = [type(s).__name__ for s in paper.session.strategies]
                self.assertEqual(names, ["ArbSessionStrategy"])
                self.assertIs(paper.session.strategy, paper.session.strategies[0])
                self.assertNotIn("CrossVenueSpreadStrategy", names)
                self.assertIsNone(paper.session.strategies[0].evaluate(paper.session.books, 1))           # empty books: no signal, no error
            finally:
                self.close(paper)

    def test_the_profiles_simulator_and_session_rules_are_applied(self):
        with tempfile.TemporaryDirectory() as tmp:
            paper, setup = self.build(Path(tmp))
            try:
                mc = paper.queue_executor.config
                self.assertEqual((mc.cancel_model, mc.fill_evidence), ("proportional", "trade_confirm"))      # the profile's maker block, not the executor's defaults
                self.assertEqual(setup["queue_simulation"]["cancel_model"], "proportional")
                self.assertEqual(tuple(paper.session.maker_venues), ("BYBIT",))
                self.assertGreater(paper.session.oms.order_lifetime_ns, 0)                                  # the profile's mandatory maker order lifetime
            finally:
                self.close(paper)

    def test_the_session_artifacts_can_be_written_with_the_profiles_latency_model(self):
        """The D7d live check crashed at the end of the run in write_session_artifacts (the timing latency model had no seed): finalize must write its files."""
        from crypto_stat_arb.models import MarketEvent
        with tempfile.TemporaryDirectory() as tmp:
            paper, setup = self.build(Path(tmp))
            try:
                self.assertEqual(paper.session.latency_model.seed, setup["session_kwargs"]["latency_model"].seed)
                self.assertIsInstance(paper.session.latency_model.seed, int)
                clock = 1_700_000_000_000_000_000
                snap = lambda venue, seq, bid, ask: MarketEvent.from_dict({
                    "event_type": "BOOK_SNAPSHOT", "venue": venue, "instrument_id": paper.cfg.instrument_id, "exchange_ts_ns": clock, "source_ts_ns": clock, "receive_ts_ns": clock + 1_000_000,
                    "sequence": seq, "bids": [{"price": str(bid), "quantity": "5"}], "asks": [{"price": str(ask), "quantity": "5"}]})
                for ev in (snap("BYBIT", 1, "100.000", "100.010"), snap("BINANCE", 1, "100.000", "100.010")):
                    paper.events.append(ev)
                result = paper.finalize({"venues": {}})
                self.assertNotEqual(result.get("status"), "NO_MARKET_DATA")
                self.assertTrue((paper.output_dir / "latency_report.json").exists())
            finally:
                self.close(paper)

    def test_paper_and_replay_build_the_session_from_the_same_rules(self):
        """W2a (owner 17 Nov; audit A2 12.2): one builder. For v1_5 (replay defaults), v1_9 and v1_10 (the profile's own safety values) the session arguments `live_paper_setup` hands the paper session
        are the ones `SessionReplay` passes to `TradingSession`: breaker, layer risk mode, execution config, intent journal, markout horizons, hedge policy, feed health, session limits."""
        from unittest import mock
        import new_backtest.session_replay as sr
        from new_backtest.profiles import apply_profile, load_profile
        for name in ("perp_perp_maker_taker_v1_5", "perp_perp_maker_taker_v1_9", "perp_perp_maker_taker_v1_10", "perp_perp_maker_taker_v1_11"):
            profile = load_profile(name)
            cfg = apply_profile(profile, pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", data_root="", output_dir="")
            with mock.patch.object(sr, "TradingSession", wraps=sr.TradingSession) as built:
                sr.SessionReplay(cfg, profile, recorded=True, profile_safety=sr.profile_safety_default(profile))
            replay_kw = built.call_args.kwargs
            paper_kw = sr.live_paper_setup(name)["session_kwargs"]
            rules = ("dispatch_policy", "maker_venues", "hedge_policy", "gate_on_every_event", "layer_route_mode", "breaker_config", "execution_config", "layer_risk_mode", "intent_journal",
                     "markout_horizons_s", "feed_health", "session_limits")
            for key in rules:
                self.assertIn(key, paper_kw, (name, key))
                self.assertEqual(paper_kw[key], replay_kw[key], (name, key))
            self.assertEqual(type(paper_kw["latency_model"]), type(replay_kw["latency_model"]), name)
            self.assertEqual(getattr(paper_kw["latency_model"], "seed", None), getattr(replay_kw["latency_model"], "seed", None), name)
            self.assertEqual(set(paper_kw) - set(replay_kw), {"amend_guard"} & set(paper_kw), name)          # the only argument a paper session adds: the amend guard, read only when real orders are sent
            late = sr.profile_safety_default(profile)
            self.assertEqual(late, name.endswith(("v1_9", "v1_10", "v1_11")))
            self.assertEqual(paper_kw["layer_risk_mode"], "enforce" if late else "count", name)
            self.assertEqual(paper_kw["breaker_config"] is not None, late, name)
            self.assertTrue(paper_kw["intent_journal"])

    def test_the_setup_carries_the_profiles_limits_and_incident_block_to_the_paper_session(self):
        """W2b: the session limits reach the paper session's own start-up steps through the setup (v1_10: book frames stamped at arrival), and the incident block is in the setup from v1_12 on."""
        from new_backtest.session_replay import live_paper_setup
        self.assertIsNone(live_paper_setup("perp_perp_maker_taker_v1_5")["incident_capture"])
        self.assertIsNone(live_paper_setup("perp_perp_maker_taker_v1_11")["incident_capture"])
        self.assertEqual(live_paper_setup("perp_perp_maker_taker_v1_12")["incident_capture"]["pre_seconds"], 90.0)
        with tempfile.TemporaryDirectory() as tmp:
            for name, stamped in (("perp_perp_maker_taker_v1_5", False), ("perp_perp_maker_taker_v1_10", True)):
                base = Path(tmp) / name
                base.mkdir()
                setup = live_paper_setup(name)
                paper = LivePaperSession(self.build_config(base, name), base / "out", "limits", LiveFeedSettings(udp_enabled=False, binance_market="linear", bybit_market="linear", durable=False),
                                         queue_simulation=setup["queue_simulation"], session_kwargs=setup["session_kwargs"], strategy_builder=setup["strategy_builder"], tick_seconds=3600)
                try:
                    self.assertEqual(paper.service.settings.arrival_stamp, stamped, name)
                    self.assertEqual(paper.session_limits is not None, stamped, name)
                finally:
                    self.close(paper)

    def build_config(self, tmp: Path, name: str) -> Path:
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay
        profile = load_profile(name)
        rep = SessionReplay(apply_profile(profile, pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", data_root="", output_dir=""), profile)
        cfg_file = tmp / "cfg.json"
        cfg_file.write_text(json.dumps(rep.raw_config))
        return cfg_file

    def test_a_killed_session_leaves_every_ledger_and_intent_record_on_disk(self):
        """W2a (owner 17 Nov; audit A2 2.1): the journals are appended and flushed per record. A process killed without finalize (simulated: the files are read while the session is still open and
        finalize is never called) has every record on disk, and its journal manifest says sealed false. A normal end seals it with the counts."""
        with tempfile.TemporaryDirectory() as tmp:
            paper, _ = self.build(Path(tmp))
            try:
                out = paper.output_dir
                rows = lambda name: [json.loads(line) for line in (out / name).read_text().splitlines()]
                before = len(paper.session.ledger.events)
                self.assertEqual(len(rows("ledger_stream.jsonl")), before)                             # what the session recorded while it was built is already there
                self.assertFalse(json.loads((out / "journal_manifest.json").read_text())["sealed"])
                for n in range(3):
                    paper.session.ledger.record("TEST_EVENT", 1_700_000_000_000_000_000 + n, note=f"n{n}")
                    self.assertEqual(rows("ledger_stream.jsonl")[-1], json.loads(json.dumps(paper.session.ledger.events[-1], default=str)))   # on disk BEFORE the next record, no close
                journal = paper.session.intent_observer.layer.journal
                journal.append({"record": "TEST", "n": 1})
                self.assertEqual(rows("session_intent_journal.jsonl"), [{"record": "TEST", "n": 1}])
                paper._write_row({"record_type": "DECISION", "n": 1})
                self.assertEqual(rows("paper_timestamps.jsonl")[-1], {"record_type": "DECISION", "n": 1})   # a decision row is flushed at once
                paper._write_row({"record_type": "EVENT", "n": 2})
                self.assertEqual(len(rows("paper_timestamps.jsonl")), 1)                               # a market-frame row waits for the recorder's bounded flush
                self.assertEqual(len(rows("ledger_stream.jsonl")), before + 3)
                self.assertFalse(json.loads((out / "journal_manifest.json").read_text())["sealed"])   # still unsealed: this is what a killed session leaves
                paper.finalize({"venues": {}})
                sealed = json.loads((out / "journal_manifest.json").read_text())
                self.assertTrue(sealed["sealed"])
                self.assertEqual(sealed["counts"]["ledger_events"], len(rows("ledger_stream.jsonl")))
                self.assertEqual(sealed["counts"]["intent_records"], len(rows("session_intent_journal.jsonl")))
                self.assertEqual(len(rows("paper_timestamps.jsonl")), 2)
                self.assertIsNone(paper.session.ledger.event_sink)
            finally:
                self.close(paper)

    def test_a_file_that_cannot_be_written_keeps_its_rows_and_raises_one_alarm_a_minute(self):
        """31 Dec, F17: every file of the session's own (ledger, intent, timestamps); a fault of the disk itself, not of a stand-in: the file size limit of a process."""
        import subprocess
        import sys
        code = """
import errno, json, resource, signal, sys, tempfile
from pathlib import Path
sys.path[:0] = ["tests", "src"]
import test_paper_queue_sim as t
case = next(c for c in vars(t).values() if isinstance(c, type) and "test_a_killed_session_leaves_every_ledger_and_intent_record_on_disk" in vars(c))("test_a_killed_session_leaves_every_ledger_and_intent_record_on_disk")
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
with tempfile.TemporaryDirectory() as tmp:
    paper, _ = case.build(Path(tmp))
    out, ledger, journal = paper.output_dir, paper.session.ledger, paper.session.intent_observer.layer.journal
    big = max((out / n).stat().st_size for n in ("ledger_stream.jsonl", "session_intent_journal.jsonl", "paper_timestamps.jsonl"))
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (big + 700, hard))
    n = {"i": 0}
    def rows(count):
        for _ in range(count):
            i = n["i"] = n["i"] + 1
            ledger.record("TEST_EVENT", i, note=f"n{i}"); journal.append({"record": "TEST", "n": i}); paper._write_row({"record_type": "DECISION", "n": i}); paper._write_row({"record_type": "EVENT", "n": i})
    rows(20)
    failed = [e for e in ledger.events if e["event_type"] == "LEDGER_FILE_FAILED"]
    held = paper.session.oms.journal_hold(1)
    whole = all((out / f).read_bytes()[-1:] in (b"", b"\\n") for f in ("ledger_stream.jsonl", "session_intent_journal.jsonl", "paper_timestamps.jsonl"))      # what a kill in the outage leaves
    now = failed[0]["ts_ns"]
    for s in range(1, 70): paper._files_step(now + s * 10**9)
    alarms = sum(e["event_type"] == "LEDGER_FILE_FAILED" for e in ledger.events)
    resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))
    paper._files_step(now + 80 * 10**9)
    rows(2)
    paper._flush_for_incident()
    lines = lambda f: [json.loads(x) for x in (out / f).read_text().splitlines()]
    from crypto_stat_arb.models import json_default
    print(json.dumps({"whole": whole, "failed": len(failed), "alarms": alarms, "held": held, "after": paper.session.oms.journal_hold(1), "reason": failed[0]["reason"],
        "ledger": [r["ledger_event_id"] for r in lines("ledger_stream.jsonl")] == [r["ledger_event_id"] for r in ledger.events],
        "intent": [r.get("n") for r in lines("session_intent_journal.jsonl") if r.get("record") == "TEST"] == list(range(1, 23)),
        "stamps": [(r["record_type"], r["n"]) for r in lines("paper_timestamps.jsonl") if "n" in r] == [(k, i) for i in range(1, 23) for k in ("DECISION", "EVENT")],
        "recovered": sum(e["event_type"] == "LEDGER_FILE_RECOVERED" for e in ledger.events)}))
"""
        run = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 0, run.stderr[-2000:])
        got = json.loads(run.stdout.splitlines()[-1])
        self.assertIn("File too large", got.pop("reason"))
        self.assertEqual(got, {"whole": True, "failed": 1, "alarms": 2, "held": "ledger_file_failed", "after": None, "ledger": True, "intent": True, "stamps": True, "recovered": 1})

    def test_rows_that_never_reached_the_file_leave_the_journal_unsealed(self):
        """31 Dec, F17: the end of a session with the ledger file still failing: the end is reached, and the manifest says what is missing."""
        with tempfile.TemporaryDirectory() as tmp:
            paper, _ = self.build(Path(tmp))
            try:
                real = paper._ledger_stream
                paper._ledger_stream = SimpleNamespace(write=lambda data: (_ for _ in ()).throw(OSError(28, "No space left on device")), truncate=real.truncate, seek=real.seek, flush=real.flush,
                                                       fileno=real.fileno, close=real.close)
                paper.session.ledger.record("TEST_EVENT", 1)
                paper.finalize({"venues": {}})
                manifest = json.loads((paper.output_dir / "journal_manifest.json").read_text())
                self.assertFalse(manifest["sealed"])
                self.assertGreaterEqual(manifest["rows_not_written"], 2)
            finally:
                self.close(paper)

    def test_a_disk_that_takes_the_rows_but_cannot_put_them_down_is_down_until_it_can(self):
        """31 Dec, F17: a broken disk shows itself at fsync, while the write itself still works. One alarm, one hold, and no "recovered" in between."""
        import dataclasses
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            paper, _ = self.build(Path(tmp))
            try:
                paper.settings = dataclasses.replace(paper.settings, durable=True)
                paper._journal_interval_ns = 0
                ledger, oms = paper.session.ledger, paper.session.oms
                kinds = lambda: [e["event_type"] for e in ledger.events if e["event_type"].startswith("LEDGER_FILE")]
                with mock.patch("os.fsync", side_effect=OSError(5, "Input/output error")):
                    ledger.record("TEST_EVENT", 1)
                    now = next(e["ts_ns"] for e in ledger.events if e["event_type"] == "LEDGER_FILE_FAILED")
                    for n in range(1, 31):
                        paper._files_step(now + n * 100_000_000)
                        self.assertEqual(oms.journal_hold(1), "ledger_file_failed")
                        ledger.record("TEST_EVENT", 1 + n)
                    self.assertEqual(kinds(), ["LEDGER_FILE_FAILED"])
                paper._files_step(now + 4_000_000_000)
                self.assertEqual((kinds(), oms.journal_hold(1)), (["LEDGER_FILE_FAILED", "LEDGER_FILE_RECOVERED"], None))
                written = [json.loads(line) for line in (paper.output_dir / "ledger_stream.jsonl").read_text().splitlines()]
                self.assertEqual([r["ledger_event_id"] for r in written], [r["ledger_event_id"] for r in ledger.events])
            finally:
                self.close(paper)

    def test_rows_from_a_second_thread_are_written_once_and_whole(self):
        """1 Jan, F17: the cancel-on-disconnect heartbeat runs in a worker thread and writes rows (and can set the kill switch) while the loop writes its own."""
        import threading
        with tempfile.TemporaryDirectory() as tmp:
            paper, _ = self.build(Path(tmp))
            every = sys.getswitchinterval()
            try:
                sys.setswitchinterval(1e-6)

                def rows(name):
                    for n in range(1_500):
                        paper._row_to_file("ledger_events", {"event_type": "TEST", "who": name, "n": n})
                        paper._write_row({"record_type": "EVENT" if n % 3 else "DECISION", "who": name, "n": n})
                threads = [threading.Thread(target=rows, args=(name,)) for name in "ab"]
                [t.start() for t in threads]
                [t.join(60) for t in threads]
                paper._flush_for_incident()
                for file in ("ledger_stream.jsonl", "paper_timestamps.jsonl"):
                    got = [json.loads(line) for line in (paper.output_dir / file).read_text().splitlines()]
                    for name in "ab":
                        self.assertEqual([r["n"] for r in got if r.get("who") == name], list(range(1_500)), (file, name))
            finally:
                sys.setswitchinterval(every)
                self.close(paper)

    def test_the_recording_ends_when_the_reserve_is_used(self):
        """31 Dec, F17: the space given back is for the open fills; a recorder that still works would fill it."""
        with tempfile.TemporaryDirectory() as tmp:
            paper, _ = self.build(Path(tmp))
            try:
                oms, service = paper.session.oms, paper.service
                oms.file_holds["disk_reserve_used"] = False
                oms.work_open = lambda now_ns: True
                paper._files_step(1)
                self.assertTrue(service.recorder.let_go)
                self.assertFalse(service.stop_event.is_set())
                oms.work_open = lambda now_ns: False
                paper._files_step(2)
                self.assertTrue(service.stop_event.is_set())
                self.assertEqual(sum(e["event_type"] == "RECORDING_FAILED" for e in paper.session.ledger.events), 1)
                service.recorder.wait_for_writes()                                                   # returns at once
            finally:
                service.recorder.close = lambda summary: service.recorder.abort()                     # a lost recording is never closed as a whole one
                self.close(paper)

    def test_a_save_that_blocks_raises_an_alarm_after_it_and_a_memory_clean_up_does_not(self):
        """31 Dec, F17d. The alarm comes from the session's timer, never between a save and the send that waits for it."""
        import time
        with tempfile.TemporaryDirectory() as tmp:
            paper, _ = self.build(Path(tmp))
            try:
                paper.SAVE_BLOCKED_S = 0.05
                blocked = lambda: [e for e in paper.session.ledger.events if e["event_type"] == "SAVE_BLOCKED"]
                with paper._save_timer("order journal"):
                    time.sleep(0.01)
                paper._files_step(1)
                self.assertEqual(blocked(), [])
                with paper._save_timer("order journal"):
                    time.sleep(0.08)
                self.assertEqual(blocked(), [])
                paper._files_step(2)
                self.assertEqual([(e["what"], e["blocked_ms"] >= 80) for e in blocked()], [("order journal", True)])
                with paper._save_timer("ledger file"):                                                  # the time a clean-up took is not the disk's
                    paper._gc_timer("start", {})
                    time.sleep(0.08)
                    paper._gc_timer("stop", {})
                paper._files_step(3)
                self.assertEqual(len(blocked()), 1)
            finally:
                self.close(paper)

    def test_rows_held_for_a_fill_report_reach_the_files_at_its_end_in_order_and_an_incident_cut_does_not_miss_them(self):
        """31 Dec (order F16a; oms.hedge_records_after_send, OFF): while the order manager handles a report with a fill, its rows wait; the files are then the same. Off: nothing is ever held."""
        import dataclasses
        with tempfile.TemporaryDirectory() as tmp:
            paper, _ = self.build(Path(tmp))
            try:
                self.assertIsNone(paper.session.oms.hold_rows)                                          # absent = off
                paper.session.oms.residual_policy = dataclasses.replace(paper.session.oms.residual_policy, hedge_records_after_send=True)
                paper._ledger_stream.close()
                paper._intent_stream.close()
                paper._open_journals(True)
                hold = paper.session.oms.hold_rows
                rows = lambda name: [json.loads(line) for line in (paper.output_dir / name).read_text().splitlines()]
                ledger, journal = paper.session.ledger, paper.session.intent_observer.layer.journal
                before = len(rows("ledger_stream.jsonl"))
                heard = []
                ledger.extra_event_listeners.append(lambda e: heard.append(e["event_type"]))
                hold(True)
                ledger.record("ONE", 1, note="a")
                journal.append({"record": "TEST", "n": 1})
                ledger.record("TWO", 2, note="b")
                self.assertEqual((len(rows("ledger_stream.jsonl")), rows("session_intent_journal.jsonl")), (before, []))
                self.assertEqual(heard, ["ONE", "TWO"])                                                 # a listener (the breaker's stop, an alarm) hears a row at once, held or not
                hold(False)
                self.assertEqual([r["event_type"] for r in rows("ledger_stream.jsonl")[before:]], ["ONE", "TWO"])
                self.assertEqual(rows("session_intent_journal.jsonl"), [{"record": "TEST", "n": 1}])
                ledger.record("THREE", 3)
                self.assertEqual(len(rows("ledger_stream.jsonl")), before + 3)                          # after the report: at once, as before
                hold(True)
                ledger.record("FOUR", 4)
                incidents = paper.service.incidents
                if incidents is not None:
                    incidents.extra_flush()
                    self.assertEqual(rows("ledger_stream.jsonl")[-1]["event_type"], "FOUR")
                hold(False)
                self.assertEqual([r["event_type"] for r in rows("ledger_stream.jsonl")[before:]], ["ONE", "TWO", "THREE", "FOUR"])
                self.assertEqual(paper._journal_counts["ledger_events"], len(rows("ledger_stream.jsonl")))
            finally:
                self.close(paper)

    def test_journal_streaming_off_writes_no_stream_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            from new_backtest.session_replay import live_paper_setup
            setup = live_paper_setup(self.PROFILE)
            (Path(tmp) / "a").mkdir()
            base, _ = self.build(Path(tmp) / "a")
            self.close(base)
            cfg_file = Path(tmp) / "a" / "cfg.json"
            paper = LivePaperSession(cfg_file, Path(tmp) / "b", "no-stream", LiveFeedSettings(udp_enabled=False, binance_market="linear", bybit_market="linear", durable=False),
                                     queue_simulation=setup["queue_simulation"], session_kwargs=setup["session_kwargs"], strategy_builder=setup["strategy_builder"], tick_seconds=3600, journal_stream=False)
            try:
                self.assertIsNone(paper.session.ledger.event_sink)
                self.assertFalse((paper.output_dir / "ledger_stream.jsonl").exists())
                self.assertFalse((paper.output_dir / "journal_manifest.json").exists())
            finally:
                self.close(paper)

    def real_order_session(self, tmp: Path, **kw):
        """(c), owner 17 Nov: a VENUE_TESTNET session with FAKE venue adapters (no network, nothing leaves the process) running the profile's strategy, its views fed from the live feed."""
        from crypto_stat_arb.config import load_config
        from crypto_stat_arb.fees import Liquidity
        from crypto_stat_arb.session import ExecutionMode
        from new_backtest.session_replay import live_paper_setup
        from test_oms_amend import AmendVenue
        (tmp / "base").mkdir(parents=True)
        cfg_file = self.build_config(tmp / "base", self.CANDIDATE)          # owner 21 Nov (single-candidate item 3): a session that sends orders starts only from the CANDIDATE
        cfg, _ = load_config(cfg_file)

        class FakeVenue(AmendVenue):                      # rests orders and answers as a venue would; reports the profile's own fee rates so the start-up fee check passes
            def account_fee_rates(self, instrument_id):
                rate = lambda liq: cfg.instruments.fee_schedule.raw_rate_bps(self.venue, instrument_id, liq, None) / 10_000
                return rate(Liquidity.MAKER), rate(Liquidity.TAKER)
        setup = live_paper_setup(kw.pop("profile", self.CANDIDATE))
        adapters = {v: FakeVenue(v) for v in cfg.venues}
        paper = LivePaperSession(cfg_file, tmp / "real", "real-order", LiveFeedSettings(udp_enabled=False, binance_market="linear", bybit_market="linear", durable=False),
                                 # the candidate's account start-up checks (A3 clock source, A6 tiers, A8 account) need a venue that answers them; they have their own tests, this one is about the views
                                 execution_mode=ExecutionMode.VENUE_TESTNET, adapters=adapters, session_kwargs={k: v for k, v in setup["session_kwargs"].items() if k != "session_limits"},
                                 strategy_builder=setup["strategy_builder"], tick_seconds=3600,
                                 **{"real_order_problems": setup["real_order_problems"], **kw})
        return paper, adapters, setup

    def feed(self, paper, n=3):
        from crypto_stat_arb.models import MarketEvent
        clock = 1_700_000_000_000_000_000
        for k in range(n):
            for venue, bid, ask in (("BYBIT", "100.000", "100.010"), ("BINANCE", "100.002", "100.012")):
                ev = MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": venue, "instrument_id": paper.cfg.instrument_id, "exchange_ts_ns": clock + k, "source_ts_ns": clock + k,
                                            "receive_ts_ns": clock + k * 1_000_000 + 1_000_000, "sequence": k + 1, "bids": [{"price": bid, "quantity": str(5 + k)}], "asks": [{"price": ask, "quantity": "5"}]})
                if paper.events_from_recording:                                                          # v1_20 since 2 Jan: the session reads its messages back from the recording
                    rec = paper.service.recorder
                    wire = rec.capture_wire(venue=venue, channel="depth", host="h", transport="WEBSOCKET", receive_ts_ns=ev.receive_ts_ns, original_frame="{}")
                    rec.record_event(wire, rec.append_payload(wire, payload={}, vendor=venue.lower(), adapter_version="t"), ev)
                book = paper.service.books[venue]
                book.apply(ev)
                paper._on_event(ev, book, book.state, True)

    def test_a_real_order_session_is_refused_unless_enabled_and_the_profile_qualifies(self):
        """(c): real orders stay OFF. Without the flag the session is refused; with it, a profile that misses a real-order requirement is refused (v1_5 here); the CLI still refuses venue_testnet."""
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "not enabled"):
                self.real_order_session(Path(tmp) / "a")
            with self.assertRaisesRegex(ValueError, "real-order requirements"):
                self.real_order_session(Path(tmp) / "b", real_order_strategy=True, real_order_problems=["oms.account_fee_check=None"])
        import argparse
        import asyncio as _asyncio
        from crypto_stat_arb.cli import _run_live_paper
        with self.assertRaisesRegex(SystemExit, "VENUE_TESTNET needs a CredentialBroker"):
            _asyncio.run(_run_live_paper(argparse.Namespace(queue_sim=False, maker_dry_run=False, execution_mode="venue_testnet")))

    def test_a_real_order_session_takes_its_views_from_the_live_feed_with_the_same_builder_and_no_simulated_venue(self):
        """(c), owner 17 Nov: with venue adapters the profile's strategy reads views fed from the LIVE feed through the same view builder the simulated venue uses; the queue simulator's books
        and executor do not exist in it, and the same events give the same views and venue-state readings as in simulated paper."""
        with tempfile.TemporaryDirectory() as tmp:
            real, adapters, _ = self.real_order_session(Path(tmp) / "r", real_order_strategy=True, real_order_problems=[])
            (Path(tmp) / "s").mkdir()
            sim, _ = self.build(Path(tmp) / "s")
            try:
                self.assertTrue(real.real_order_views)
                self.assertEqual(real.feeder.adapters, {})                              # no simulated venue: a fill can only come from the venue's own report
                self.assertFalse(hasattr(real, "queue_executor"))
                self.assertEqual([type(x).__name__ for x in real.session.strategies], ["ArbSessionStrategy"])
                self.assertIs(real.session.router.adapters["BYBIT"], adapters["BYBIT"])     # orders go to the venue adapters
                self.feed(real)
                self.feed(sim)
                for venue in real.cfg.venues:
                    rv, sv = real._views[venue], sim._views[venue]
                    self.assertTrue(rv.ready)
                    self.assertEqual((rv.best_bid, rv.best_ask, rv.best_bid_size, rv.best_ask_size), (sv.best_bid, sv.best_ask, sv.best_bid_size, sv.best_ask_size), venue)
                    self.assertEqual(real._states[venue].regime().bucket, sim._states[venue].regime().bucket, venue)
                self.assertEqual([x for v in adapters.values() for x in v.submits if x.time_in_force.value != "GTC"], [])      # nothing but what the strategy decided was sent
            finally:
                for p in (real, sim):
                    self.close(p)

    def test_a_strategy_builder_without_the_queue_simulator_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            from new_backtest.profiles import apply_profile, load_profile
            from new_backtest.session_replay import SessionReplay, live_paper_setup
            profile = load_profile(self.PROFILE)
            rep = SessionReplay(apply_profile(profile, pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", data_root="", output_dir=""), profile)
            cfg_file = Path(tmp) / "cfg.json"
            cfg_file.write_text(json.dumps(rep.raw_config))
            with self.assertRaises(ValueError):
                LivePaperSession(cfg_file, Path(tmp) / "out", "no-queue-sim", LiveFeedSettings(udp_enabled=False, binance_market="linear", bybit_market="linear", durable=False),
                                 strategy_builder=live_paper_setup(self.PROFILE)["strategy_builder"])

    def test_the_command_line_needs_queue_sim_and_a_profile_for_a_strategy_setup(self):
        import argparse
        from crypto_stat_arb import cli
        base = dict(queue_sim=False, maker_dry_run=False, execution_mode="internal_paper", strategy_setup="new_backtest.session_replay:live_paper_setup", strategy_profile=self.PROFILE,
                    venue=None, binance_market="linear", bybit_market="linear", binance_ws_base=None, binance_rest_base=None, bybit_ws_url=None, bybit_depth=50, http_timeout_seconds=10.0,
                    initial_sync_timeout_seconds=15.0, reconnect_min_seconds=1.0, reconnect_max_seconds=30.0, rotate_seconds=3600.0, rotate_bytes=1000, no_fsync=True, max_runtime_seconds=1.0,
                    max_events=None, no_trades=False, trade_stale_seconds=30.0, no_udp=True, udp_group="239.255.77.77", udp_port=19001, udp_interface="0.0.0.0", udp_ttl=1, udp_depth=20,
                    udp_max_datagram_bytes=60000, monitor_interval_seconds=1.0, rest_reconcile_seconds=None, book_heartbeat_seconds=0.0, config=Path("c.json"), output_dir=Path("o"),
                    session_id="x", status_poll_seconds=0.0, flatten_lead_seconds=20.0, status_only=True)
        with self.assertRaises(SystemExit):                                              # no --queue-sim
            asyncio.run(cli._run_live_paper(argparse.Namespace(**base)))
        with self.assertRaises(SystemExit):                                              # no profile
            asyncio.run(cli._run_live_paper(argparse.Namespace(**{**base, "queue_sim": True, "strategy_profile": None})))


class TestnetCommand(unittest.TestCase):
    """Owner 21 Nov (item 6 a): `live-paper --execution-mode venue_testnet --real-orders-testnet` with FAKE venue adapters only (no network, no key). The command refuses before any secret is read unless
    every check that needs no account passes; the account start-up checks (A3, A6, A8, fees) then run on the venues' own answers; nothing is sent without the arming flag."""
    CANDIDATE = "perp_perp_maker_taker_v1_20"

    def args(self, tmp: Path, cfg_file: Path, **kw):
        import argparse
        base = dict(queue_sim=False, maker_dry_run=False, execution_mode="venue_testnet", real_orders_testnet=True, strategy_setup="new_backtest.session_replay:live_paper_setup",
                    strategy_profile=self.CANDIDATE, venue=None, binance_market="linear", bybit_market="linear", binance_ws_base=None, binance_rest_base=None, bybit_ws_url=None, bybit_depth=50,
                    http_timeout_seconds=10.0, initial_sync_timeout_seconds=15.0, reconnect_min_seconds=1.0, reconnect_max_seconds=30.0, rotate_seconds=3600.0, rotate_bytes=1000, no_fsync=True,
                    max_runtime_seconds=600.0, max_events=None, no_trades=False, trade_stale_seconds=30.0, no_udp=True, udp_group="239.255.77.77", udp_port=19001, udp_interface="0.0.0.0", udp_ttl=1,
                    udp_depth=20, udp_max_datagram_bytes=60000, monitor_interval_seconds=1.0, rest_reconcile_seconds=None, book_heartbeat_seconds=0.0, config=cfg_file, output_dir=tmp / "out",
                    session_id="testnet-cmd", status_poll_seconds=0.0, flatten_lead_seconds=20.0, status_only=True)
        base.update(kw)
        return argparse.Namespace(**base)

    def config(self, tmp: Path, name: str | None = None) -> Path:
        d = tmp / f"cfg_{name or self.CANDIDATE}"
        d.mkdir(parents=True, exist_ok=True)
        return LivePaperRunsTheProfileStrategy().build_config(d, name or self.CANDIDATE)

    def fakes(self, cfg_file: Path, leverage: int = 10):
        """Fake venues that rest orders (AmendVenue) and answer every account start-up read as a correctly set up testnet account would (one-way, cross, the given leverage, the profile's fee rates)."""
        from crypto_stat_arb.config import load_config
        from crypto_stat_arb.fees import Liquidity
        from crypto_stat_arb.testnet import AccountVerificationError, account_rules_binance, risk_tier_rows_binance
        from test_oms_amend import AmendVenue
        from test_session_limits_startup import BINANCE_BRACKETS, F07AccountRules
        cfg, _ = load_config(cfg_file)

        class FakeTestnetVenue(AmendVenue):
            def account_fee_rates(self, instrument_id):
                rate = lambda liq: cfg.instruments.fee_schedule.raw_rate_bps(self.venue, instrument_id, liq, None) / 10_000
                return rate(Liquidity.MAKER), rate(Liquidity.TAKER)

            def verify_account(self, instrument_id, margin_mode, want):
                if want is not None and int(want) != leverage:
                    raise AccountVerificationError(f"leverage is {leverage}, the profile needs {want}")
                return {"event_type": "ACCOUNT_VERIFIED", "position_mode": "ONE_WAY", "margin_mode": margin_mode, "leverage": leverage}

            def account_risk_tiers(self, instrument_id):
                return tuple(risk_tier_rows_binance(BINANCE_BRACKETS, "SOLUSDT"))

            def account_rules(self, instrument_id):
                return account_rules_binance(BINANCE_BRACKETS, F07AccountRules.BINANCE_RISK, "SOLUSDT", 1)
        return {v: FakeTestnetVenue(v) for v in cfg.venues}

    def run_cmd(self, args, adapters=None, setup_edit=None):
        """build_live_paper with a counting adapter factory; never runs the session (no feed, no chrony read). Returns (paper or the SystemExit, factory calls)."""
        from unittest import mock
        from crypto_stat_arb import cli
        calls = []

        def factory(cfg, a, setup):
            calls.append(a.strategy_profile)
            return adapters
        real_setup = cli._load_strategy_setup

        def setup(a):
            s = real_setup(a)
            if setup_edit:
                setup_edit(s)
            return s
        with mock.patch.object(cli, "TESTNET_ADAPTER_FACTORY", factory), mock.patch.object(cli, "_load_strategy_setup", setup):
            try:
                return cli.build_live_paper(args), calls
            except SystemExit as exc:
                return exc, calls

    def close(self, paper):
        LivePaperRunsTheProfileStrategy().close(paper)

    def test_the_flag_exists_off_by_default_and_without_it_nothing_is_built_or_read(self):
        from unittest import mock
        from crypto_stat_arb import cli
        captured = {}

        async def fake(a):
            captured["args"] = a
            return {}
        with mock.patch.object(cli, "_run_live_paper", fake), mock.patch.object(cli, "_print_live_result", lambda r: None), mock.patch.object(sys, "argv", ["crypto-stat-arb", "live-paper", "--config", "c.json"]):
            cli.main()
        self.assertFalse(captured["args"].real_orders_testnet)
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self.config(Path(tmp))
            err, calls = self.run_cmd(self.args(Path(tmp), cfg, real_orders_testnet=False), self.fakes(cfg))
            self.assertIsInstance(err, SystemExit)
            self.assertIn("VENUE_TESTNET needs a CredentialBroker", str(err))
            self.assertEqual(calls, [])                                                          # no secret source touched
            err, calls = self.run_cmd(self.args(Path(tmp), cfg, execution_mode="internal_paper", queue_sim=True), self.fakes(cfg))
            self.assertIn("arms --execution-mode venue_testnet only", str(err))

    def test_every_refusal_comes_before_any_secret_is_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cand = self.config(tmp)
            other = self.config(tmp, "perp_perp_maker_taker_v1_17")
            cases = [
                (self.args(tmp, cand, queue_sim=True), "simulated venues"),
                (self.args(tmp, cand, strategy_setup=None), "needs --strategy-setup"),
                (self.args(tmp, cand, max_runtime_seconds=None), "--max-runtime-seconds is required"),
                (self.args(tmp, cand, strategy_profile="perp_perp_maker_taker_v1_17"), "not from profile:perp_perp_maker_taker_v1_17"),     # v1_18 config, v1_17 strategy
                (self.args(tmp, other, strategy_profile="perp_perp_maker_taker_v1_17"), "is ARCHIVED"),                                   # not the CANDIDATE
            ]
            for args, text in cases:
                err, calls = self.run_cmd(args, self.fakes(cand))
                self.assertIsInstance(err, SystemExit, text)
                self.assertIn(text, str(err))
                self.assertEqual(calls, [], text)
            edits = [
                (lambda s: s.__setitem__("real_order_problems", ["oms.account_fee_check=None"]), "real-order requirement: oms.account_fee_check=None"),
                (lambda s: s["session_kwargs"]["amend_guard"]["recorded"].__setitem__("testnet_amend_drill_passed", False), "amend guard"),
                (lambda s: s["session_kwargs"].pop("session_limits"), "no oms.session_limits"),
                (lambda s: s["session_kwargs"]["session_limits"]["clock_offset"].pop("source"), "names no clock source"),
            ]
            for edit, text in edits:
                err, calls = self.run_cmd(self.args(tmp, cand), self.fakes(cand), setup_edit=edit)
                self.assertIsInstance(err, SystemExit, text)
                self.assertIn(text, str(err))
                self.assertEqual(calls, [], text)

    def test_the_default_source_is_environment_variables_and_missing_keys_refuse_before_any_request(self):
        """Owner 21 Nov: testnet keys come from environment variables. With none set, the armed command refuses naming the VARIABLES (never a value), and no request is made."""
        import os
        from unittest import mock
        from crypto_stat_arb import cli, testnet
        self.assertIs(cli.TESTNET_ADAPTER_FACTORY, cli.environment_adapter_factory)
        names = [n for venue in ("BYBIT", "BINANCE") for n in testnet.TESTNET_KEY_ENV[venue]]       # the session's venues (K3 27 Nov: OKX's three names are asked for only when OKX is a session venue)
        env = {k: v for k, v in os.environ.items() if k not in [n for names_ in testnet.TESTNET_KEY_ENV.values() for n in names_]}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, env, clear=True):      # the missing-key check runs before the broker and any transport exist
            cfg = self.config(Path(tmp))
            with self.assertRaises(SystemExit) as ctx:
                cli.build_live_paper(self.args(Path(tmp), cfg))
            self.assertIn("testnet keys missing from the environment", str(ctx.exception))
            for n in names:
                self.assertIn(n, str(ctx.exception))

    def test_a_wrong_account_refuses_the_start_through_the_command(self):
        """The account checks run on the venues' answers before any order: Binance testnet leverage must be 10 (still open on the real account)."""
        from crypto_stat_arb.testnet import AccountVerificationError
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self.config(Path(tmp))
            adapters = self.fakes(cfg, leverage=20)
            with self.assertRaisesRegex(AccountVerificationError, "leverage is 20"):
                self.run_cmd(self.args(Path(tmp), cfg), adapters)
            self.assertEqual([x for v in adapters.values() for x in v.submits], [])

    def test_the_armed_command_builds_the_candidate_session_on_the_venue_adapters_with_its_limits_and_sends_nothing_at_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self.config(Path(tmp))
            adapters = self.fakes(cfg)
            paper, calls = self.run_cmd(self.args(Path(tmp), cfg), adapters)
            self.assertNotIsInstance(paper, SystemExit, str(paper))
            try:
                self.assertEqual(calls, [self.CANDIDATE])                                        # the factory once, after every refusal
                self.assertEqual(paper.session.execution_mode, ExecutionMode.VENUE_TESTNET)
                self.assertTrue(paper.real_order_views)
                self.assertIs(paper.session.router.adapters["BYBIT"], adapters["BYBIT"])
                self.assertEqual(paper.feeder.adapters, {})                                       # no simulated venue
                self.assertEqual(paper.profile_lifecycle["lifecycle"], "CANDIDATE")
                self.assertEqual(sorted(paper.account_checks), ["account_rules", "tier_table", "verify_account"])
                self.assertIsNotNone(paper.account_fee_check)
                limits = paper.session_limits
                self.assertEqual(limits["order_rate"], {"per_s": 2.0, "burst": 5})                # A1 from the profile
                self.assertEqual(limits["daily_loss_stop"]["limit_usdt"], -5.0)                       # A2 from the profile (1 SOL clip)
                self.assertEqual(paper.clock_source, "chrony")                                     # A3
                self.assertIsNone(paper.session.oms.amend_blocked)                                 # v1_18 records both amend proofs
                self.assertEqual(paper.settings.max_runtime_seconds, 600.0)
                self.assertEqual([x for v in adapters.values() for x in v.submits], [])            # nothing sent at start
            finally:
                self.close(paper)

    def test_the_printed_testnet_summary_holds_aggregates_only(self):
        from crypto_stat_arb.cli import testnet_printed_summary
        out = testnet_printed_summary({"status": "OK", "execution_mode": "venue_testnet", "orders": [{"order_id": "abc"}], "real_order_audit": {"alarm": False},
                                       "live_feed": {"service": {"raw": "x"}}}, Path("o"))
        self.assertNotIn("orders", out)
        self.assertEqual(out["live_feed"], {})
        self.assertEqual(out["real_order_audit"], {"alarm": False})
        self.assertTrue(out["paper_summary"].endswith("paper_summary.json"))


class EnvironmentTestnetKeys(unittest.TestCase):
    """Owner 21 Nov (item 6 a): the testnet keys' environment-variable source. Fake values only; no request leaves the process (fake HTTP, accounts not verified here: the start-up checks have their own tests)."""
    ENV = {"BYBIT_TESTNET_KEY": "fake-bybit-key", "BYBIT_TESTNET_SECRET": "fake-bybit-secret", "BINANCE_FUT_TESTNET_KEY": "fake-binance-key", "BINANCE_FUT_TESTNET_SECRET": "fake-binance-secret"}

    def test_the_manager_reads_at_request_time_is_testnet_only_and_read_only(self):
        from crypto_stat_arb.testnet import EnvironmentTestnetSecretManager
        env = dict(self.ENV)
        m = EnvironmentTestnetSecretManager(environ=env)
        self.assertFalse(m.production_ready)
        self.assertIn("testnet-only", m.backend_name)
        self.assertEqual(bytes(m.read("BYBIT", 1)), b"fake-bybit-key:fake-bybit-secret")
        env["BYBIT_TESTNET_SECRET"] = "rotated"
        self.assertEqual(bytes(m.read("BYBIT", 1)), b"fake-bybit-key:rotated")                   # read at the request, never cached
        self.assertEqual(m.missing(("BYBIT", "BINANCE")), [])
        del env["BINANCE_FUT_TESTNET_KEY"]
        self.assertEqual(m.missing(("BYBIT", "BINANCE")), ["BINANCE_FUT_TESTNET_KEY"])
        with self.assertRaisesRegex(RuntimeError, "missing from the environment"):
            m.read("BINANCE", 1)
        for call in (m.rotate, m.revoke):
            with self.assertRaisesRegex(RuntimeError, "read-only"):
                call("BYBIT", 1)

    def test_the_factory_builds_testnet_adapters_and_writes_no_secret(self):
        from crypto_stat_arb.config import load_config
        from crypto_stat_arb.testnet import TestnetVenueAdapter
        from crypto_stat_arb.testnet import TESTNET_HOSTS, environment_testnet_adapters
        from urllib.parse import urlparse
        requests = []

        def http(method, url, headers, body, timeout):
            requests.append(url)
            raise AssertionError("no request in this test")
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = TestnetCommand().config(Path(tmp))
            cfg, _ = load_config(cfg_file)
            adapters = environment_testnet_adapters(cfg, Path(tmp) / "creds", environ=dict(self.ENV), http=http, margin_mode="cross", verify_accounts=False)
            self.assertEqual(sorted(adapters), sorted(cfg.venues))
            self.assertTrue(all(isinstance(a, TestnetVenueAdapter) for a in adapters.values()))
            for a in adapters.values():
                self.assertIn(urlparse(a.transport.transport.base_url).hostname, TESTNET_HOSTS)      # testnet hosts only
            self.assertEqual(requests, [])
            written = "".join(p.read_text() for p in (Path(tmp) / "creds").iterdir())
            self.assertIn("process-environment-testnet-only", written)
            for value in self.ENV.values():
                self.assertNotIn(value, written)                                                     # no secret in the metadata or the audit
            with self.assertRaisesRegex(ValueError, r"missing from the environment: \['BYBIT_TESTNET_KEY'\]"):
                environment_testnet_adapters(cfg, Path(tmp) / "creds2", environ={k: v for k, v in self.ENV.items() if k != "BYBIT_TESTNET_KEY"}, http=http)
            self.assertFalse((Path(tmp) / "creds2").exists())                                         # refused before anything was written
