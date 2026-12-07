"""Queue item (e), owner 17 Nov: the TESTNET amend drill on the platform's own order manager (OMS), SOLUSDT linear perpetuals, Bybit and Binance.

TESTNET ONLY: the transports refuse any host that is not a testnet host (testnet.TESTNET_HOSTS), and this script adds its own check. Keys are read from the macOS Keychain (the items the
order_lifecycle_logger/testnet_keys.sh helper stores) inside the credential broker's read call, used for the request signature and wiped; they are never printed, logged or written.
The report holds aggregates only: no order ids, no raw venue responses.

Steps, per venue unless stated:
  A  amend moves the SAME order: a post-only buy far below the touch, amended one tick up through OMS.request_amend; the venue must show exactly ONE open drill order afterwards, and the OMS one
     live order at the new price (AMEND_CONFIRMED only after the venue showed it).
  B  a refused amend: the same, amended to a price that would cross the book (a post-only buy above the ask); the OMS must record AMEND_REJECTED and never show a live quote the venue does not have.
  C  an amend after a fill (Binance, where the testnet spread is wide): a post-only buy one tick under the ask, waited on for up to --fill-wait-s; if it fills, an amend must be refused as "replace
     target is not open". No fill in time: UNVERIFIED.
  D  a reduce-only close at the Binance minimum: with a long position (from C, or a market buy of the minimum notional), a reduce-only sell of the minimum QUANTITY (0.01 SOL, far below the 5 USDT
     minimum notional) shows whether a reduce-only order is exempt from the minimum notional; the rest is then closed reduce-only.
At the end every drill order is cancelled and both positions are checked flat (a non-flat position is closed reduce-only and reported).

F04 rerun (owner 20 Nov): `--profile` (default perp_perp_maker_taker_v1_15); every step on BOTH venues (D on Bybit = a reduce-only order at the 0.1 SOL minimum QUANTITY; the Bybit minimum-notional
exemption stays UNTESTED); step B asserts the end state the v1_15 simulator gives (order ended, nothing resting, no second order, fills kept) and the event path where the venue gave the post-only reason;
every drill order's venue-reported fill is booked once; the amend journal audit runs at the end (two live orders and booked twice must be 0); read-only account / position / leverage-bracket responses are
recorded as REDACTED fixtures for F07 (only the fields F07 parses, prices rounded, times to the hour, no ids, no balances) in tests/fixtures/f07_account_rules; a per-venue outcome table is written.
The drill sets oms.amend_enabled directly (testnet only); the profile flags testnet_amend_drill_passed and case2i_passed are NOT changed (bypassed for the drill, they stay false).

Option (iii) of A3 T1 (owner 23 Nov): `--keys env` reads the four testnet variables from the environment (the VM; the Keychain stays the default), and `--steps` runs only the named steps (default: the
original A,B,B2,C,D,F07). Two more steps, both on the platform's OMS, post-only buys 20 ticks below the bid at the venue minimum (no fill):
  T1 rest one quote and cancel it: the venue must show it open, the arb's own withdrawal path (OMS.withdraw_quote) must end it, and the venue must show it gone; submit and cancel round trips are timed.
  R  the cancel race: place and withdraw at once, --race-n times per venue, with the OMS's owed-cancel resend on (oms.cancel_owed_resends 2, set directly for the drill): counts the cancels the venue
     rejected as "not open", the OMS's resends and any CANCEL_OWED_UNRESOLVED; every drill order must end with nothing open at the venue.

K3B (owner 28 Nov): `--steps OKX` runs the OKX DEMO drill (OKX's testnet) on the transport and the private stream, keys from OKX_DEMO_* environment variables (step_okx).

Usage: python3.12 scripts/testnet_amend_drill.py OUT_DIR [--fill-wait-s 60] [--profile NAME] [--keys keychain|env] [--steps A,B,B2,C,D,F07,T1,R] [--race-n 5] [--venues BYBIT,BINANCE]
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from crypto_stat_arb.credentials import CallbackSecretManager, CredentialBroker, CredentialEnvironment, CredentialPermission  # noqa: E402
from crypto_stat_arb.ems.config import ExecutionConfig  # noqa: E402
from crypto_stat_arb.execution import ExecutionEventType  # noqa: E402
from crypto_stat_arb.models import MarketEvent, OrderState, Side  # noqa: E402
from crypto_stat_arb.session import ExecutionMode, TradingSession  # noqa: E402
from crypto_stat_arb.testnet import BINANCE_FUTURES_TESTNET_URL, BYBIT_TESTNET_URL, TESTNET_HOSTS, build_testnet_adapters  # noqa: E402

SERVICE = "cryptomft-testnet"                      # the Keychain service of testnet_keys.sh
KEYS = {"BYBIT": ("BYBIT_TESTNET_KEY", "BYBIT_TESTNET_SECRET"), "BINANCE": ("BINANCE_FUT_TESTNET_KEY", "BINANCE_FUT_TESTNET_SECRET")}
PUBLIC = {"BYBIT": "https://api-testnet.bybit.com/v5/market/orderbook?category=linear&symbol=SOLUSDT&limit=50",
          "BINANCE": "https://testnet.binancefuture.com/fapi/v1/depth?symbol=SOLUSDT&limit=50"}
SIZE = {"BYBIT": Decimal("0.1"), "BINANCE": Decimal("0.07")}      # the venues' minimums (Bybit 0.1 SOL; Binance 5 USDT notional at about 72.6)
TICK = Decimal("0.01")
for url in (BYBIT_TESTNET_URL, BINANCE_FUTURES_TESTNET_URL, *PUBLIC.values()):
    if urlparse(url).hostname not in TESTNET_HOSTS:
        raise SystemExit(f"refusing a non-testnet host: {url}")


def keychain(account: str) -> str:
    out = subprocess.run(["security", "find-generic-password", "-s", SERVICE, "-a", account, "-w"], capture_output=True, text=True)
    if out.returncode != 0 or not out.stdout.strip():
        raise RuntimeError(f"the Keychain has no {account} (run: sh order_lifecycle_logger/testnet_keys.sh check)")
    return out.stdout.strip()


def read_secret(reference: str, version: int) -> bytearray:
    key_name, secret_name = KEYS[reference]
    return bytearray(f"{keychain(key_name)}:{keychain(secret_name)}".encode("ascii"))


def refuse(*args):
    raise RuntimeError("the drill's secret manager is read-only (keys live in the Keychain)")


def public_book(venue: str, instrument_id: str, seq: int) -> MarketEvent:
    from crypto_stat_arb.testnet import verified_ssl_context
    with urlopen(PUBLIC[venue], timeout=10, context=verified_ssl_context()) as response:
        doc = json.loads(response.read())
    ts_ns = time.time_ns()                                  # stamped when the book ARRIVED (a stamp taken before the request made a slow answer look stale)
    bids, asks = (doc["result"]["b"], doc["result"]["a"]) if venue == "BYBIT" else (doc["bids"], doc["asks"])
    return MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": venue, "instrument_id": instrument_id, "exchange_ts_ns": ts_ns, "source_ts_ns": ts_ns, "receive_ts_ns": ts_ns,
                                  "sequence": seq, "bids": [{"price": p, "quantity": q} for p, q in bids], "asks": [{"price": p, "quantity": q} for p, q in asks]})


def apply_close_reservation(session, cfg) -> bool:
    """F05 (owner 25 Nov): what the strategy shim sets for the profile: the OMS's close_reservation ON only with arb.close_pairs on and arb.close_reservation true (v1_18..v1_20: on). The drill runs no
    strategy, so it sets it the same way. With it on, an unwind child is reduce-only only on a venue whose ledger position it reduces (OMS._reduces_position)."""
    arb = cfg.arb
    on = arb.close_pairs != "off" and bool(arb.close_reservation)
    if on:
        session.oms.close_reservation = True
    return on


def build(tmp: Path, profile_name: str = "perp_perp_maker_taker_v1_15", keys: str = "keychain", plan_store_path: Path | None = None, breaker: bool = False, routing: dict | None = None):
    from new_backtest.profiles import apply_profile, load_profile
    from new_backtest.session_replay import SessionReplay, dated_ticks
    from crypto_stat_arb.config import config_from_raw
    profile = load_profile(profile_name)
    cfg = apply_profile(profile, dataset=None, data_root="", pair="SOLUSDT", start_date="2026-10-29", end_date="2026-10-29", output_dir=str(tmp))
    raw = SessionReplay(cfg, profile, ticks=dated_ticks("2026-10-29"), recorded=True).raw_config
    app, _ = config_from_raw(raw)
    if keys == "env":                                        # option (iii), owner 23 Nov: the VM's environment variables (names only in any message)
        from crypto_stat_arb.testnet import EnvironmentTestnetSecretManager
        manager = EnvironmentTestnetSecretManager()
        missing = manager.missing(tuple(KEYS))
        if missing:
            raise SystemExit(f"testnet keys missing from the environment: {missing}")
        broker = CredentialBroker(manager, tmp / "credentials.json", tmp / "credential_audit.jsonl", production=False)
    else:
        manager = CallbackSecretManager("macos-keychain", create=lambda *a: None, read=read_secret, rotate=refuse, revoke=refuse)
        broker = CredentialBroker(manager, tmp / "credentials.json", tmp / "credential_audit.jsonl")
    for venue in KEYS:
        broker.register(credential_id=f"drill-{venue.lower()}", venue=venue, environment=CredentialEnvironment.TESTNET,
                        permissions=(CredentialPermission.READ_MARKET, CredentialPermission.READ_ACCOUNT, CredentialPermission.TRADE, CredentialPermission.CANCEL),
                        secret_reference=venue, secret=b"keychain-reference", actor="testnet-amend-drill")
    adapters = build_testnet_adapters(broker, {v: f"drill-{v.lower()}" for v in KEYS}, {v: {app.instrument_id: "SOLUSDT"} for v in KEYS},
                                      markets={v: "linear" for v in KEYS}, margin_modes={"BYBIT": "CROSS"}, verify_accounts=True)
    store = {}
    execution_config = ExecutionConfig(pairing="none", quote={"inventory_cap_base": "1"})
    if plan_store_path is not None:                          # T2 (owner 23 Nov): the live session's own plan store (paper_live keeps it at <output root>/plan_store.sqlite) and the profile's own
        from crypto_stat_arb.plan_store import ParentPlanStore   # execution block (pairing maker_taker: an arb package, as the candidate trades)
        from new_backtest.session_replay import live_paper_setup
        rules = live_paper_setup(profile_name)["session_kwargs"]          # the live testnet command's own session rules: FILL_TRIGGERED dispatch (the hedge only after a maker fill), the hedge
        store = {"plan_store": ParentPlanStore(plan_store_path), **{k: rules[k] for k in ("dispatch_policy", "hedge_policy", "maker_venues")}}   # policy, the maker venues (owner 23 Nov: a first
        execution_config = rules["execution_config"]                                  # T2 run without them dispatched the package simultaneously on testnet; see T2 results)
        if breaker:                                                                    # T6: the profile's own circuit breaker
            store["breaker_config"] = rules["breaker_config"]
    layer_mode = "count"
    if plan_store_path is not None:
        layer_mode = rules["layer_risk_mode"]                                          # owner 25 Nov: the profile's OWN layer mode (v1_18: enforce); until then the drill ran count, where nothing is refused
        store["layer_route_mode"] = rules["layer_route_mode"]
    if routing is not None:                                                            # D1/D2 drill (owner 25 Nov): a DRILL OVERRIDE of the routing mode only; the profile is not edited
        execution_config = __import__("dataclasses").replace(execution_config, routing=dict(routing))
    session = TradingSession(app, execution_mode=ExecutionMode.VENUE_TESTNET, live_data=True, adapters=adapters, strategies=[], intent_journal=True, layer_risk_mode=layer_mode,
                             execution_config=execution_config, **store)
    session.oms.amend_enabled = True             # the OMS's own switch, for this drill only; no profile's real-order amend guard is changed
    if plan_store_path is not None and profile_name != "perp_perp_maker_taker_v1_15":
        apply_close_reservation(session, cfg)                # owner 25 Nov: what the strategy shim sets for this profile (v1_18: true); the drill has no strategy, so it sets it the same way
    session.drill_rules_applied = {"layer_risk_mode": layer_mode, "layer_route_mode": store.get("layer_route_mode", "count"), "close_reservation": bool(session.oms.close_reservation),
                                   "routing": dict(routing) if routing else "profile", "breaker": bool(store.get("breaker_config"))}
    return app, session, adapters


class Drill:
    def __init__(self, app, session, adapters):
        self.app, self.session, self.adapters, self.seq, self.n = app, session, adapters, 0, 0
        self.inst = app.instrument_id
        self.report: dict = {"label": "TESTNET drill on the platform OMS, SOLUSDT linear; aggregates only (no order ids, no raw responses)", "steps": {}}
        self.drill_orders: dict[str, list[str]] = {v: [] for v in adapters}

    def now(self) -> int:
        return time.time_ns()

    def refresh(self, venue: str):
        self.seq += 1
        ev = public_book(venue, self.inst, self.seq)
        self.session.books[(venue, self.inst)].apply(ev)
        return self.session.books[(venue, self.inst)]

    def events(self, *names):
        return [e for e in self.session.ledger.events if e["event_type"] in names]

    def snapshot(self, venue: str) -> dict:
        (native,) = self.adapters[venue].transport({"action": "ACCOUNT_SNAPSHOT", "instrument_id": self.inst, "since_ns": self.now() - 3_600_000_000_000})
        ids = set(self.drill_orders[venue])
        mine = [o for o in native["orders"] if o["order_id"] in ids]
        return {"open_drill_orders": sum(1 for o in mine if o["state"] in ("NEW", "PARTIAL")), "position": native["positions"].get(self.inst, "0")}

    def quote(self, venue: str, price: Decimal) -> object:
        self.n += 1
        plan = self.session.oms.execute_quote(quote_id=f"drill-{venue.lower()}-{self.n}-{int(time.time())}", strategy_id="drill", instrument_id=self.inst, venue=venue, side=Side.BUY, price=price,
                                              quantity=self.size(venue, price), books=self.session.books, observed_ts_ns=self.now())
        self.drill_orders[venue] += [c.order_id for c in plan.children]
        return plan

    def size(self, venue: str, price: Decimal) -> Decimal:
        """The venue minimum, and on Binance at least 5 USDT notional AT THIS PRICE with a 10 % margin (owner 23 Nov: 0.07 SOL was set at about 72.6; at 70.3, 20 ticks below the bid, it is 4.92 USDT
        and Binance refuses it, -4164), rounded UP to the 0.01 SOL lot."""
        if venue != "BINANCE" or price <= 0:
            return SIZE[venue]
        need = (Decimal("5.5") / price / Decimal("0.01")).to_integral_value(rounding="ROUND_CEILING") * Decimal("0.01")
        return max(SIZE[venue], need)

    def live(self, plan):
        return [c for c in plan.children if c.state in (OrderState.ACKNOWLEDGED, OrderState.PARTIAL, OrderState.AMEND_PENDING, OrderState.SENT)]

    def settle(self, seconds=1.0):
        end = time.time() + seconds
        while time.time() < end:
            self.session.oms.check_order_deadlines(self.now())
            time.sleep(0.2)

    def cancel_all(self, plan):
        for c in self.live(plan):
            self.session.oms.urgent_cancel(c.order_id, self.now(), "drill_cleanup")
        self.settle(1.0)

    def step_a(self, venue):
        book = self.refresh(venue)
        price = Decimal(str(book.best_bid)) - 20 * TICK
        plan = self.quote(venue, price)
        head = plan.children[0]
        out = {"placed_state": head.state.value, **({"placed_reject_reason": str(head.reject_reason)[:160]} if head.reject_reason else {})}
        before = len(self.events("AMEND_CONFIRMED"))
        out["amend_request"] = self.session.oms.request_amend(head.order_id, price + TICK, self.now(), "drill")
        self.drill_orders[venue] += [c.order_id for c in plan.children if c.replaces_order_id]
        self.settle(1.5)
        live = self.live(plan)
        snap = self.snapshot(venue)
        out.update({"amend_confirmed": len(self.events("AMEND_CONFIRMED")) - before, "oms_live_orders": len(live), "oms_live_price_is_new": bool(live) and live[-1].limit_price == price + TICK,
                    "venue_open_drill_orders": snap["open_drill_orders"]})
        out["result"] = "PASS" if (out["amend_confirmed"] == 1 and out["oms_live_orders"] == 1 and out["oms_live_price_is_new"] and snap["open_drill_orders"] == 1) else "FAIL"
        self.cancel_all(plan)
        out["venue_open_after_cancel"] = self.snapshot(venue)["open_drill_orders"]
        return out

    def step_b(self, venue):
        book = self.refresh(venue)
        plan = self.quote(venue, Decimal(str(book.best_bid)) - 20 * TICK)
        head = plan.children[0]
        if head.state != OrderState.ACKNOWLEDGED:
            return {"result": "ERROR", "placed_state": head.state.value, "placed_reject_reason": str(head.reject_reason)[:160]}
        before = {k: len(self.events(k)) for k in ("AMEND_REJECTED", "AMEND_CONFIRMED", "AMEND_TIMEOUT")}
        crossing = Decimal(str(self.refresh(venue).best_ask)) + 2 * TICK
        out = {"amend_request": self.session.oms.request_amend(head.order_id, crossing, self.now(), "drill_crossing")}
        self.drill_orders[venue] += [c.order_id for c in plan.children if c.replaces_order_id]
        self.settle(2.0)
        out.update({k: len(self.events(k)) - before[k] for k in before})
        snap = self.snapshot(venue)
        venue_status = self.session.router.query_order(venue, head.order_id, self.now())
        reasons = sorted({str(e.get("reason", ""))[:160] for e in self.events("AMEND_REJECTED")[before["AMEND_REJECTED"]:]})
        out.update({"oms_live_orders": len(self.live(plan)), "venue_open_drill_orders": snap["open_drill_orders"], "reject_reasons": reasons,
                    "venue_state_of_the_order": None if venue_status is None or venue_status.state is None else venue_status.state.value,
                    "head_state": head.state.value, "fills_kept": str(head.filled_quantity)})
        # F04 a: the SAME end state the v1_15 simulator gives for this sequence (order ended, nothing resting, no second order, fills kept), always asserted; the event path (AMEND_REJECTED with the
        # AMEND_CROSS_ENDED reason, the old order CANCELLED, no AMEND_CONFIRMED) only where the venue gave the post-only reason (owner condition 1a)
        from crypto_stat_arb.testnet import AMEND_CROSS_ENDED
        end_state = out["oms_live_orders"] == 0 and snap["open_drill_orders"] == 0 and out["AMEND_CONFIRMED"] == 0 and head.state == OrderState.CANCELLED
        cross_reason = any(r.startswith(AMEND_CROSS_ENDED) for r in reasons)
        out["simulator_end_state_equal"] = end_state
        out["venue_gave_postonly_reason"] = cross_reason
        out["event_path"] = "AMEND_TIMEOUT then the owed query then CANCELLED" if out["AMEND_TIMEOUT"] else "AMEND_REJECTED then CANCELLED" if out["AMEND_REJECTED"] else "other"
        out["simulator_event_path_equal"] = (cross_reason and out["AMEND_REJECTED"] == 1 and out["AMEND_TIMEOUT"] == 0) if cross_reason else "NOT ASSERTED (no post-only reason from the venue)"
        out["result"] = "PASS" if end_state and (not cross_reason or out["simulator_event_path_equal"] is True) else "FAIL"
        self.cancel_all(plan)
        return out

    def step_b2(self, venue):
        """An amend the venue must REFUSE outright and leave the order as it was: a price far below the venue's band (half the bid)."""
        book = self.refresh(venue)
        price = Decimal(str(book.best_bid)) - 20 * TICK
        plan = self.quote(venue, price)
        head = plan.children[0]
        if head.state != OrderState.ACKNOWLEDGED:
            return {"result": "ERROR", "placed_state": head.state.value, "placed_reject_reason": str(head.reject_reason)[:160]}
        before = {k: len(self.events(k)) for k in ("AMEND_REJECTED", "AMEND_CONFIRMED", "AMEND_TIMEOUT")}
        far = (Decimal(str(book.best_bid)) / 2).quantize(TICK)
        out = {"amend_request": self.session.oms.request_amend(head.order_id, far, self.now(), "drill_out_of_band")}
        self.drill_orders[venue] += [c.order_id for c in plan.children if c.replaces_order_id]
        self.settle(2.0)
        out.update({k: len(self.events(k)) - before[k] for k in before})
        snap = self.snapshot(venue)
        live = self.live(plan)
        out.update({"oms_live_orders": len(live), "oms_live_price_unchanged": bool(live) and live[-1].limit_price == price, "venue_open_drill_orders": snap["open_drill_orders"],
                    "reject_reasons": sorted({str(e.get("reason", ""))[:160] for e in self.events("AMEND_REJECTED")[before["AMEND_REJECTED"]:]})})
        out["result"] = "PASS" if (out["AMEND_REJECTED"] == 1 and out["oms_live_orders"] == 1 and out["oms_live_price_unchanged"] and snap["open_drill_orders"] == 1) else "FAIL"
        self.cancel_all(plan)
        return out

    def step_c(self, venue, wait_s):
        book = self.refresh(venue)
        bid, ask = Decimal(str(book.best_bid)), Decimal(str(book.best_ask))
        if ask - bid < 2 * TICK:
            return {"result": "UNVERIFIED", "why": "spread is one tick: no price inside the spread"}
        plan = self.quote(venue, ask - TICK)
        head = plan.children[0]
        deadline = time.time() + wait_s
        while time.time() < deadline and head.state != OrderState.FILLED:
            status = self.session.router.query_order(venue, head.order_id, self.now())
            if status is not None and status.state is not None:
                self.session.oms._apply_venue_status(plan, head, status, self.now())
            time.sleep(2.0)
        if head.state != OrderState.FILLED:
            self.cancel_all(plan)
            return {"result": "UNVERIFIED", "why": f"no fill within {wait_s} s at one tick under the ask", "filled": str(head.filled_quantity)}
        before = len(self.events("AMEND_REJECTED"))
        out = {"amend_request": self.session.oms.request_amend(head.order_id, head.limit_price - TICK, self.now(), "drill_after_fill")}
        self.settle(1.0)
        reasons = sorted({str(e.get("reason", ""))[:120] for e in self.events("AMEND_REJECTED")[before:]})
        out.update({"amend_rejected": len(self.events("AMEND_REJECTED")) - before, "reasons": reasons, "filled": str(head.filled_quantity)})
        out["result"] = "PASS" if (out["amend_request"].startswith("REFUSED") or any("not open" in r for r in reasons)) else "FAIL"
        return out

    def raw(self, venue, side, qty, *, reduce_only, tag):
        self.n += 1
        oid = str(__import__("uuid").uuid4()) if venue == "OKX" else f"drill-{tag}-{self.n}-{int(time.time())}"    # OKX clOrdId takes only a UUID order id (the adapter refuses others)
        natives = self.adapters[venue].transport({"action": "SUBMIT", "order_id": oid, "instrument_id": self.inst, "side": side, "order_type": "MARKET", "time_in_force": "IOC",
                                                  "quantity": str(qty), "price": "0", "reduce_only": reduce_only, "post_only": False})
        self.drill_orders[venue].append(oid)
        return [n.get("event_type") for n in natives], [str(n.get("reason", ""))[:120] for n in natives if n.get("event_type") == "REJECTED"]

    def step_d(self, venue="BINANCE"):
        """Binance: a reduce-only sell of 0.01 SOL, far below the 5 USDT minimum notional (is it exempt?). Bybit (owner 20 Nov, item 3): a reduce-only sell AT the 0.1 SOL minimum quantity, its own row; the
        Bybit minimum-notional exemption stays UNTESTED."""
        qty = Decimal("0.01") if venue == "BINANCE" else SIZE[venue]
        pos = Decimal(self.snapshot(venue)["position"])
        out = {"position_before": str(pos), "reduce_only_quantity": str(qty)}
        if pos < SIZE[venue]:
            out["open"] = self.raw(venue, "BUY", SIZE[venue], reduce_only=False, tag="open")[0]
        pos = Decimal(self.snapshot(venue)["position"])
        out["position_open"] = str(pos)
        events, reasons = self.raw(venue, "SELL", qty, reduce_only=True, tag="ro-min")
        out.update({"reduce_only_events": events, "reduce_only_reject_reasons": reasons})
        out["outcome"] = "ACCEPTED" if "FILLED" in events else "REFUSED" if "REJECTED" in events else "UNCLEAR"
        out["result"] = "PASS" if out["outcome"] != "UNCLEAR" else "UNVERIFIED"
        return out

    def booked_once(self) -> dict:
        """F04 item 2: each drill order's cumulative fill as the VENUE reports it equals what the OMS booked (once), per venue; and the amend journal audit's must-be-zero counts."""
        from crypto_stat_arb.session_audit import real_order_audit
        out = {}
        for venue in self.adapters:
            (native,) = self.adapters[venue].transport({"action": "ACCOUNT_SNAPSHOT", "instrument_id": self.inst, "since_ns": self.now() - 3_600_000_000_000})
            venue_filled = {o["order_id"]: Decimal(str(o.get("filled_quantity", "0"))) for o in native["orders"]}
            oms = {c.order_id: c.filled_quantity for plan in self.session.oms.plans.values() for c in plan.children if c.venue == venue and c.order_id in venue_filled and not c.replaces_order_id}
            out[venue] = {"orders_compared": len(oms), "mismatches": sum(1 for oid, q in oms.items() if q != venue_filled[oid])}
        audit = real_order_audit(self.session.ledger, self.session.oms.plans, self.now())
        out["journal_audit"] = {k: audit[k] for k in ("two_live_orders", "duplicate_fills_booked_twice", "lineage_overfill", "amend_requests", "amends_confirmed", "amends_rejected", "amend_timeouts",
                                                      "amend_owed_queries", "amend_owed_queries_answered", "amends_ended_by_crossing", "alarm")}
        return out

    def record_fixtures(self, fixture_dir: Path) -> dict:
        """F07 fixtures (owner item 7, read-only calls only): the account / position / leverage-bracket responses, REDACTED to the fields F07 parses (prices rounded to whole USDT, times to the hour,
        no account or order id, no balance) plus the list of fields the venue sent (the shape). Written under tests/fixtures; nothing of it goes into a report."""
        fixture_dir.mkdir(parents=True, exist_ok=True)
        hour = lambda ms: int(int(ms) // 3_600_000 * 3_600_000) if str(ms).strip() not in ("", "None") else None
        rnd = lambda x: str(round(float(x))) if str(x).strip() not in ("", "None") else x
        out = {}
        for venue, adapter in self.adapters.items():
            row = adapter.account_rules(self.inst, record_raw=True)
            raw = row["raw"]
            if venue == "BYBIT":
                pos_rows = [r for r in (raw["position_list"].get("result") or {}).get("list", []) if r.get("symbol") == "SOLUSDT"]
                keep = ("symbol", "riskId", "riskLimitValue", "leverage", "tradeMode", "autoAddMargin", "positionIdx", "markPrice")
                red = {"position_list": {"retCode": raw["position_list"].get("retCode"), "time": hour(raw["position_list"].get("time", "")), "result": {"category": "linear", "list": [
                           {k: (rnd(r[k]) if k == "markPrice" else r[k]) for k in keep if k in r} for r in pos_rows]}, "fields_seen": sorted({k for r in pos_rows for k in r})},
                       "account_info": {"retCode": raw["account_info"].get("retCode"), "result": {"marginMode": (raw["account_info"].get("result") or {}).get("marginMode")},
                                        "fields_seen": sorted((raw["account_info"].get("result") or {}).keys())},
                       "risk_limit": {"retCode": raw["risk_limit"].get("retCode"), "result": {"category": "linear", "list": [
                           {k: r.get(k) for k in ("id", "symbol", "riskLimitValue", "maintenanceMargin", "initialMargin", "isLowestRisk", "maxLeverage", "mmDeduction")} for r in (raw["risk_limit"].get("result") or {}).get("list", [])[:8]]}}}
            else:
                items = raw["leverage_bracket"] if isinstance(raw["leverage_bracket"], list) else [raw["leverage_bracket"]]
                entry = next((x for x in items if x.get("symbol") == "SOLUSDT"), {})
                prow = [r for r in raw["position_risk"] if r.get("symbol") == "SOLUSDT"]
                keep = ("symbol", "leverage", "marginType", "isAutoAddMargin", "maxNotionalValue", "positionSide", "markPrice", "updateTime")
                red = {"leverage_bracket": [{"symbol": "SOLUSDT", "brackets": [{k: b.get(k) for k in ("bracket", "initialLeverage", "notionalCap", "notionalFloor", "maintMarginRatio", "cum")} for b in entry.get("brackets", [])]}],
                       "position_risk": [{k: (rnd(r[k]) if k == "markPrice" else hour(r[k]) if k == "updateTime" else r[k]) for k in keep if k in r} for r in prow],
                       "fields_seen": sorted({k for r in prow for k in r})}
            red["label"] = f"RECORDED testnet response, {venue}, {time.strftime('%Y-%m-%d', time.gmtime())}, REDACTED (F07 fields only; prices rounded; times to the hour; no ids, no balances)"
            (fixture_dir / f"{venue.lower()}.json").write_text(json.dumps(red, indent=1, sort_keys=True))
            parsed = row["rules"]
            out[venue] = {"unknown": parsed.get("unknown"), "risk_id_known": parsed.get("risk_id") != "UNKNOWN", "fixture": f"{venue.lower()}.json"}
        return out

    def step_t1(self, venue):
        """Option (iii) T1: rest one quote, withdraw it through the arb's own path, confirm both at the venue. Round trips timed (wall clock around the synchronous REST calls, OMS work included)."""
        book = self.refresh(venue)
        price = Decimal(str(book.best_bid)) - 20 * TICK
        started = time.perf_counter()
        plan = self.quote(venue, price)
        submit_ms = (time.perf_counter() - started) * 1000
        head = plan.children[0]
        out = {"placed_state": head.state.value, "submit_round_trip_ms": round(submit_ms, 1), **({"placed_reject_reason": str(head.reject_reason)[:160]} if head.reject_reason else {})}
        out["venue_open_before"] = self.snapshot(venue)["open_drill_orders"]
        started = time.perf_counter()
        out["withdraw_returned"] = self.session.oms.withdraw_quote(head.order_id, self.now(), "drill_t1_withdraw", None)
        out["cancel_round_trip_ms"] = round((time.perf_counter() - started) * 1000, 1)
        self.settle(1.5)
        out["oms_state_after"] = head.state.value
        out["venue_open_after"] = self.snapshot(venue)["open_drill_orders"]
        out["result"] = "PASS" if (head.state == OrderState.CANCELLED and out["venue_open_before"] == 1 and out["withdraw_returned"] and out["venue_open_after"] == 0) else "FAIL"
        if self.live(plan):
            self.cancel_all(plan)
        return out

    def step_race(self, venue, n=5):
        """Option (iii) R: place and withdraw at once, n times, with the owed-cancel resend on; nothing may stay open at the venue."""
        oms = self.session.oms
        before = oms.cancel_owed_resends
        oms.cancel_owed_resends = 2                              # the drill sets the OMS switch directly (testnet only); no profile is changed
        heads, rounds = [], []
        try:
            for _ in range(n):
                book = self.refresh(venue)
                price = Decimal(str(book.best_bid)) - 20 * TICK
                started = time.perf_counter()
                plan = self.quote(venue, price)
                head = plan.children[0]
                heads.append(head)
                placed = head.state.value                                   # what the venue's create reply left, before the immediate withdrawal
                ok = oms.withdraw_quote(head.order_id, self.now(), "drill_race_withdraw", None)
                rounds.append({"placed": placed, "withdraw_returned": ok, "place_then_cancel_ms": round((time.perf_counter() - started) * 1000, 1)})
                self.settle(2.0)
        finally:
            oms.cancel_owed_resends = before
        ids = {h.order_id for h in heads}
        count = lambda kind: sum(1 for e in self.session.ledger.events if e["event_type"] == kind and e.get("order_id") in ids)
        out = {"orders": len(heads), "cancels_rejected_not_open": count("CANCEL_REJECTED_ORDER_REQUERIED"), "owed_cancels": count("CANCEL_OWED"), "resends": count("CANCEL_OWED_RESENT"),
               "unresolved_alarms": count("CANCEL_OWED_UNRESOLVED"), "oms_end_states": sorted({h.state.value for h in heads}), "venue_open_after": self.snapshot(venue)["open_drill_orders"],
               "place_then_cancel_ms": sorted(r["place_then_cancel_ms"] for r in rounds), "withdrawals_returned_true": sum(1 for r in rounds if r["withdraw_returned"]),
               "placed_states": sorted({r["placed"] for r in rounds})}
        out["race_seen"] = out["cancels_rejected_not_open"] > 0
        out["result"] = "PASS" if (out["venue_open_after"] == 0 and out["unresolved_alarms"] == 0 and out["oms_end_states"] == ["CANCELLED"]) else "FAIL"
        return out

    def flatten(self):
        out = {}
        for venue in self.adapters:
            pos = Decimal(self.snapshot(venue)["position"])
            if pos:
                self.raw(venue, "SELL" if pos > 0 else "BUY", abs(pos), reduce_only=True, tag="flat")
            snap = self.snapshot(venue)
            out[venue] = {"position_after": snap["position"], "open_drill_orders": snap["open_drill_orders"]}
        return out


T2_STATE = "t2_child_state.json"                           # local working file of the T2 child (holds the plan's ids; never copied into a report)


def t2_place(store_dir: Path, profile_name: str, keys: str) -> None:
    """T2 child (owner 23 Nov): the killed session. One ARB package (the maker bid rests on Bybit, 20 ticks below the bid, the venue minimum; the hedge would sell on Binance), its plan saved in the
    plan store, the venue asked that it rests, then the process KILLS ITSELF with SIGKILL: no handler, no cleanup, the quote stays at the venue."""
    import os
    import signal
    from crypto_stat_arb.models import Opportunity
    app, session, adapters = build(store_dir / "child_tmp", profile_name, keys, plan_store_path=store_dir / "plan_store.sqlite")
    from crypto_stat_arb.oms import DispatchPolicy
    if session.oms.dispatch_policy != DispatchPolicy.FILL_TRIGGERED:      # never a package whose hedge goes out before the maker fills
        raise SystemExit(f"T2 refuses: the OMS dispatch policy is {session.oms.dispatch_policy}, not FILL_TRIGGERED")
    drill = Drill(app, session, adapters)
    for venue in ("BYBIT", "BINANCE"):
        drill.refresh(venue)
    books, inst, now = session.books, app.instrument_id, drill.now()
    bid = Decimal(str(books[("BYBIT", inst)].best_bid)) - 20 * TICK
    hedge = Decimal(str(books[("BINANCE", inst)].best_bid))
    fingerprint = session.oms.eligibility_policy.evaluate(books, now).fingerprint if session.oms.eligibility_policy is not None else ""
    opportunity = Opportunity(opportunity_id=f"t2-{int(time.time())}", strategy_id="t2_drill", instrument_id=inst, observed_ts_ns=now, buy_venue="BYBIT", sell_venue="BINANCE",
                              eligibility_fingerprint=fingerprint, buy_price=bid, sell_price=hedge, quantity=SIZE["BYBIT"], gross_edge_bps=Decimal("10"), estimated_net_edge_bps=Decimal("2"),
                              source_event_ids=tuple(books[(v, inst)].last_event_id for v in ("BYBIT", "BINANCE")))
    plan = session.oms.execute(opportunity, books, maker_venue="BYBIT")
    maker = plan.children[0]
    drill.drill_orders["BYBIT"].append(maker.order_id)
    drill.settle(1.5)
    state = {"parent_id": plan.parent_id, "maker_order_id": maker.order_id, "maker_state": maker.state.value, "plan_state": plan.state.value,
             "venue_open": drill.snapshot("BYBIT")["open_drill_orders"], "reject_reason": str(maker.reject_reason or "")[:160]}
    (store_dir / T2_STATE).write_text(json.dumps(state))
    sys.stdout.flush()
    os.kill(os.getpid(), signal.SIGKILL)                     # the crash: nothing after this runs


def step_t2(out_dir: Path, profile_name: str, keys: str) -> dict:
    """Owner 23 Nov, A3 T2 at the OMS level (the strategy does not quote on the thin testnet books, and a real-order session needs a clock source this Mac lacks): a child process places a quote and
    is SIGKILLed; a fresh process rebuilds the session from the same plan store, holds new risk, and runs OMS.reconcile_account_after_restart against the REAL testnet accounts (the call the live
    session makes once its books are valid). Case 1 "adopt": the quote still rests: it must be adopted with no second order, then withdrawn. Case 2 "ended_while_down": the quote is cancelled at the
    venue before the restart (the order ended while the session was down: on Bybit only /v5/order/realtime openOnly=1 shows it): the plan must be settled and the gate open, nothing resent.
    Counts only in the report; the child's ids stay in a temporary folder."""
    import os
    out: dict = {}
    for case in ("adopt", "ended_while_down"):
        with tempfile.TemporaryDirectory() as tmp:
            store_dir = Path(tmp)
            child = subprocess.run([sys.executable, __file__, str(out_dir), "--t2-child", str(store_dir), "--profile", profile_name, "--keys", keys], capture_output=True, text=True, timeout=180)
            row: dict = {"child_returncode": child.returncode, "child_killed_by_sigkill": child.returncode == -9}
            if not (store_dir / T2_STATE).exists():
                row.update(result="ERROR", error=f"the child left no state (rc {child.returncode}): {child.stderr[-300:]}")
                out[case] = row
                continue
            st = json.loads((store_dir / T2_STATE).read_text())
            row.update(child_maker_state=st["maker_state"], child_venue_open=st["venue_open"], **({"child_reject": st["reject_reason"]} if st["reject_reason"] else {}))
            app, session, adapters = build(store_dir / "restart_tmp", profile_name, keys, plan_store_path=store_dir / "plan_store.sqlite")
            drill = Drill(app, session, adapters)
            drill.drill_orders["BYBIT"].append(st["maker_order_id"])
            oms = session.oms
            try:
                if case == "ended_while_down":                   # the order ends while the session is down: cancelled at the venue directly, not through the restarted OMS
                    adapters["BYBIT"].transport({"action": "CANCEL", "instrument_id": app.instrument_id, "order_id": st["maker_order_id"]})
                    time.sleep(2.0)
                    row["venue_open_after_cancel_while_down"] = drill.snapshot("BYBIT")["open_drill_orders"]
                row["plan_reloaded"] = st["parent_id"] in oms.plans
                row["plan_unreconciled_at_start"] = st["parent_id"] in oms._restart_unreconciled
                oms.hold_new_risk_until_restart_reconciled()        # as paper_live: closed before anything else
                for venue in ("BYBIT", "BINANCE"):
                    drill.refresh(venue)
                submits_before = sum(1 for e in session.ledger.events if e["event_type"] == "ORDER_LIFECYCLE" and e.get("lifecycle_event") == "SUBMIT")
                report = oms.reconcile_account_after_restart(adapters, drill.now(), books=session.books)
                plan = oms.plans.get(st["parent_id"])
                child_order = next((c for c in plan.children if c.order_id == st["maker_order_id"]), None) if plan else None
                row.update(gate_open=report["gate_open"], problem_counts={k: len(v) for k, v in report["problems"].items()}, problem_kinds=sorted({p.split(":", 1)[0] for v in report["problems"].values() for p in v}),
                           unknown_closed_unfilled_reported=report.get("unknown_closed_unfilled_reported"), plan_adopted_or_settled=st["parent_id"] not in oms._restart_unreconciled,
                           order_state_after=child_order.state.value if child_order else None, plan_state_after=plan.state.value if plan else None,
                           orders_sent_by_restart=sum(1 for e in session.ledger.events if e["event_type"] == "ORDER_LIFECYCLE" and e.get("lifecycle_event") == "SUBMIT") - submits_before,
                           venue_open_after_reconcile=drill.snapshot("BYBIT")["open_drill_orders"])
                if case == "adopt" and child_order is not None:
                    row["withdraw_returned"] = oms.withdraw_quote(child_order.order_id, drill.now(), "t2_withdraw_after_adopt", None)
                    drill.settle(2.0)
                    row["order_state_after_withdraw"] = child_order.state.value
                    row["venue_open_after_withdraw"] = drill.snapshot("BYBIT")["open_drill_orders"]
                row["positions_end"] = {v: drill.snapshot(v)["position"] for v in ("BYBIT", "BINANCE")}
                ok = (row["child_killed_by_sigkill"] and st["venue_open"] == 1 and row["plan_reloaded"] and row["plan_unreconciled_at_start"] and row["gate_open"]
                      and row["plan_adopted_or_settled"] and row["orders_sent_by_restart"] == 0 and all(p == "0" for p in row["positions_end"].values()))
                if case == "adopt":
                    ok = ok and row["order_state_after"] == "ACKNOWLEDGED" and row["venue_open_after_reconcile"] == 1 and row.get("withdraw_returned") and row["venue_open_after_withdraw"] == 0
                else:
                    ok = ok and row["venue_open_after_cancel_while_down"] == 0 and row["order_state_after"] == "CANCELLED" and row["venue_open_after_reconcile"] == 0
                row["result"] = "PASS" if ok else "FAIL"
            except Exception as exc:                                 # reported, never hidden
                row.update(result="ERROR", error=f"{type(exc).__name__}: {str(exc)[:200]}")
            finally:
                if drill.snapshot("BYBIT")["open_drill_orders"]:        # never leave the drill's quote resting
                    adapters["BYBIT"].transport({"action": "CANCEL", "instrument_id": app.instrument_id, "order_id": st["maker_order_id"]})
                    row["cleanup_cancel_sent"] = True
        out[case] = row
    return out


# ---- A3 T3, T6, T8 (owner 23 Nov: "Testnet drills T3-T8"): one real maker fill on Bybit, the arb's own FILL_TRIGGERED hedge on Binance, a fault injected at the drill's transport wrapper ----
# Faults are injected ONLY at the boundary between the platform and the venue (the drill wraps the native transport): the venue answers for real. Nothing in the core is changed for the drill.

class DrillTransport:
    """Wraps one venue's native testnet transport (testnet.py, below the credential broker). Counts every SUBMIT and REFUSES (raises, nothing sent) past the step's budget; optional fault hooks:
    `mutate(request) -> request` before the send (T8: the hedge price moved outside the venue's band, so the VENUE rejects it), `after(request, events)` after the reply (T3: the kill point)."""

    def __init__(self, inner, venue: str, budget: dict):
        self.inner, self.venue, self.budget = inner, venue, budget
        self.mutate = None
        self.after = None
        self.armed = False                                       # the faults act only while armed (never on the drill's own cleanup orders)

    def __call__(self, request, secret):
        if str(request.get("action")) == "SUBMIT":
            self.budget["sent"] += 1
            if self.budget["sent"] > self.budget["max"]:
                self.budget["refused"] += 1
                raise RuntimeError(f"drill submit budget {self.budget['max']} spent: refused, nothing sent")
            if self.armed and self.mutate is not None:
                request = self.mutate(request)
        events = tuple(self.inner(request, secret))
        if self.armed and self.after is not None and str(request.get("action")) == "SUBMIT":
            self.after(request, events)
        return events


def wrap_transports(adapters, max_submits: int) -> tuple[dict, dict]:
    budget = {"max": max_submits, "sent": 0, "refused": 0}
    wraps = {}
    for venue, adapter in adapters.items():
        credentialed = adapter.transport                       # CredentialedTestnetTransport; its .transport is the native one
        wraps[venue] = DrillTransport(credentialed.transport, venue, budget)
        credentialed.transport = wraps[venue]
    return wraps, budget


def preflight(drill, session) -> dict:
    """Shared by T3, T6, T8 (lesson of T2's accidental trades): the live session's FILL_TRIGGERED dispatch, the testnet hosts (asserted at import), the account check (build_testnet_adapters ran
    VERIFY_ACCOUNT on both venues or raised), and a FLAT start by venue query: no position and no open SOLUSDT order on either venue. Any failure: refuse, nothing sent."""
    from crypto_stat_arb.oms import DispatchPolicy
    if session.oms.dispatch_policy != DispatchPolicy.FILL_TRIGGERED:
        raise SystemExit(f"refused: the OMS dispatch policy is {session.oms.dispatch_policy}, not FILL_TRIGGERED")
    out = {"dispatch_policy": "FILL_TRIGGERED", "accounts_verified": True}
    for venue in drill.adapters:
        (native,) = drill.adapters[venue].transport({"action": "ACCOUNT_SNAPSHOT", "instrument_id": drill.inst, "since_ns": drill.now() - 3_600_000_000_000})
        open_any = sum(1 for o in native["orders"] if o["state"] in ("NEW", "PARTIAL"))
        pos = str(native["positions"].get(drill.inst, "0"))
        out[venue] = {"position": pos, "open_orders": open_any}
        if Decimal(pos) != 0 or open_any:
            raise SystemExit(f"refused: {venue} is not flat at the start (position {pos}, open orders {open_any})")
    return out


VENUE_READ_TRIES, VENUE_READ_WAIT_S = 5, 15.0      # proof 5b rerun (4 Dec): Bybit testnet answered /v5/order/history "System error. Please try again later." on and off for minutes


def venue_state(drill) -> dict:
    """Read-only. A venue read that fails with a ConnectionError (a transient venue error) is tried again up to VENUE_READ_TRIES times, VENUE_READ_WAIT_S apart; then it raises."""
    out = {}
    for venue in drill.adapters:
        for attempt in range(VENUE_READ_TRIES):
            try:
                (native,) = drill.adapters[venue].transport({"action": "ACCOUNT_SNAPSHOT", "instrument_id": drill.inst, "since_ns": drill.now() - 3_600_000_000_000})
                break
            except ConnectionError:
                if attempt + 1 == VENUE_READ_TRIES:
                    raise
                time.sleep(VENUE_READ_WAIT_S)
        out[venue] = {"position": str(native["positions"].get(drill.inst, "0")), "open_orders": sum(1 for o in native["orders"] if o["state"] in ("NEW", "PARTIAL"))}
    out["net"] = str(sum(Decimal(out[v]["position"]) for v in drill.adapters))
    return out


def place_package(drill, session, tag: str):
    """The arb package as the candidate trades it: a post-only maker BUY on Bybit JOINING the best bid (so a real seller can fill it), the hedge a capped IOC SELL on Binance after the fill."""
    from crypto_stat_arb.models import Opportunity
    for venue in ("BYBIT", "BINANCE"):
        drill.refresh(venue)
    books, inst, now = session.books, drill.inst, drill.now()
    bid = Decimal(str(books[("BYBIT", inst)].best_bid))
    hedge = Decimal(str(books[("BINANCE", inst)].best_bid))
    fingerprint = session.oms.eligibility_policy.evaluate(books, now).fingerprint if session.oms.eligibility_policy is not None else ""
    opportunity = Opportunity(opportunity_id=f"{tag}-{int(time.time())}", strategy_id=f"{tag}_drill", instrument_id=inst, observed_ts_ns=now, buy_venue="BYBIT", sell_venue="BINANCE",
                              eligibility_fingerprint=fingerprint, buy_price=bid, sell_price=hedge, quantity=SIZE["BYBIT"], gross_edge_bps=Decimal("10"), estimated_net_edge_bps=Decimal("2"),
                              source_event_ids=tuple(books[(v, inst)].last_event_id for v in ("BYBIT", "BINANCE")))
    plan = session.oms.execute(opportunity, books, maker_venue="BYBIT")
    drill.drill_orders["BYBIT"] += [c.order_id for c in plan.children]
    return plan


def drive(drill, session, plan, seconds: float, *, refresh_hedge_book=True, breaker=False, stop=None, poll_maker=True) -> None:
    """The live session's work for this plan: fresh books, the maker's status from the venue (`poll_maker`: a DRILL-ONLY query every 0.5 s; a live session does not poll a resting quote, see
    FOLLOWUP_ITEMS_1_2_23NOV.md item 2), then `session.tick(now)`, the live session's own timer path (owner 24 Nov, item 1d fix: until then the drill called only check_order_deadlines and a hand-run
    breaker step, so the residual clock and the held-hedge retry never ran: T6 run 2's 40 s with no action). Ends at `stop()` or after `seconds`."""
    oms, inst = session.oms, drill.inst
    end = time.time() + seconds
    while time.time() < end:
        drill.refresh("BYBIT")
        if refresh_hedge_book:
            drill.refresh("BINANCE")
        for child in (list(plan.children) if poll_maker else []):
            if child.order_role == "PRIMARY" and child.state in (OrderState.ACKNOWLEDGED, OrderState.PARTIAL, OrderState.SENT):      # the resting leg, on whichever venue it rests (D3)
                status = session.router.query_order(child.venue, child.order_id, drill.now())
                if status is not None and status.state is not None:
                    oms._apply_venue_status(plan, child, status, drill.now())
        if breaker:                                              # the live session feeds the breaker's venue heartbeats from every message; here the REST round trips are the messages
            for mon in session.breaker.connectivity.values():     # (both connections answer; T6's Binance BOOK is deliberately not updated, the connection is alive)
                mon.record_heartbeat(drill.now() / 1e9)
        session.tick(drill.now())                                # OMS timers (deadlines, residual clock, held-hedge retry) and the breaker step, as the live session's 50 ms ticker
        if stop is not None and stop():
            return
        time.sleep(0.5)


def maker_filled(plan) -> bool:
    return any(c.order_role == "PRIMARY" and c.filled_quantity > 0 for c in plan.children)


def chain_path(session, plan) -> list[str]:
    return [f"{e['from_state']}->{e['to_state']}" for e in session.ledger.events if e["event_type"] == "HEDGE_STATE" and e.get("parent_id") == plan.parent_id]


def plan_summary(session, plan) -> dict:
    hedges = [c for c in plan.children if c.order_role == "HEDGE"]
    others = [c for c in plan.children if c.order_role not in ("HEDGE", "PRIMARY")]
    rej = [r for r in session.oms.reject_records if r["order_id"] in {c.order_id for c in plan.children}]
    return {"plan_state": plan.state.value, "residual_base": str(plan.residual_base), "maker_filled": str(sum((c.filled_quantity for c in plan.children if c.order_role == "PRIMARY"), Decimal("0"))),
            "hedge_children": len(hedges), "hedge_states": [c.state.value for c in hedges], "hedge_filled": str(sum((c.filled_quantity for c in hedges), Decimal("0"))),
            "other_children": [f"{c.order_role}:{c.venue}:{c.state.value}:{c.filled_quantity}" for c in others],
            "unwind_children": [{"venue": c.venue, "reduce_only": bool(c.reduce_only), "state": c.state.value, "filled": str(c.filled_quantity)} for c in others if c.order_role == "UNWIND"],
            "reject_records": [{"label": r.get("label"), "retry_permitted": r.get("retry_permitted"), "reason": str(r.get("reason", ""))[:120]} for r in rej],
            "chain_path": chain_path(session, plan), "live_children_left": sum(1 for c in plan.children if c.state in (OrderState.ACKNOWLEDGED, OrderState.PARTIAL, OrderState.SENT, OrderState.AMEND_PENDING))}


def cleanup(drill, session, plan) -> dict:
    if plan is not None:
        for c in drill.live(plan):
            session.oms.urgent_cancel(c.order_id, drill.now(), "drill_cleanup")
        drill.settle(1.0)
    flat = {}
    for venue in drill.adapters:                               # the drill's own reduce-only close, AFTER the result was recorded (a needed cleanup is reported)
        pos = Decimal(venue_state(drill)[venue]["position"])
        if pos:
            drill.raw(venue, "SELL" if pos > 0 else "BUY", abs(pos), reduce_only=True, tag="flat")
            flat[venue] = str(pos)
    return {"closed_by_drill_cleanup": flat, "after": venue_state(drill)}


def fill_wait_or_not_run(drill, session, plan, wait_s: float, **kw) -> dict | None:
    drive(drill, session, plan, wait_s, stop=lambda: maker_filled(plan), **kw)
    if maker_filled(plan):
        return None
    for c in drill.live(plan):
        session.oms.withdraw_quote(c.order_id, drill.now(), "drill_no_fill", None)
    drill.settle(1.5)
    return {"result": "NOT RUN", "why": f"no real maker fill on Bybit testnet within {wait_s:.0f} s (joined the best bid at 0.1 SOL); no synthetic fill is used", "venue_after": venue_state(drill)}


def step_t8(out_dir: Path, profile_name: str, keys: str, wait_s: float) -> dict:
    """T8: an order the VENUE rejects on the hedge path. After a real Bybit maker fill, the OMS's first Binance hedge (capped IOC SELL) is sent with its price replaced at the drill's transport by half the
    bid, outside Binance's price band, so Binance itself rejects it. Pass: the reject is mapped by the venue code table, a retry only if that row permits it, else the unwind path; no child left live
    (no ghost); the net of both venues 0 at the end without the drill's cleanup (or the persistent alarm); orders within the budget."""
    with tempfile.TemporaryDirectory() as tmp:
        app, session, adapters = build(Path(tmp), profile_name, keys, plan_store_path=Path(tmp) / "plan_store.sqlite")
        drill = Drill(app, session, adapters)
        row: dict = {"preflight": preflight(drill, session)}
        wraps, budget = wrap_transports(adapters, max_submits=10)
        mutated = {"n": 0}

        def outside_band(request):
            if mutated["n"] == 0 and request.get("time_in_force") == "IOC" and str(request.get("side")) == "SELL":
                mutated["n"] += 1
                return {**request, "price": str((Decimal(str(drill.session.books[("BINANCE", drill.inst)].best_bid)) / 2).quantize(TICK))}
            return request
        wraps["BINANCE"].mutate = outside_band
        plan = None
        try:
            wraps["BINANCE"].armed = True
            plan = place_package(drill, session, "t8")
            not_run = fill_wait_or_not_run(drill, session, plan, wait_s)
            if not_run:
                row.update(not_run)
                return row
            drive(drill, session, plan, 45.0, stop=lambda: plan.state.value == "CLOSED" and not drill.live(plan))
            wraps["BINANCE"].armed = False
            row.update(plan=plan_summary(session, plan), hedge_prices_mutated=mutated["n"], venue_before_cleanup=venue_state(drill), submits=dict(budget))
            p, v = row["plan"], row["venue_before_cleanup"]
            first = p["reject_records"][0] if p["reject_records"] else {}
            retried = p["hedge_children"] > 1
            row["checks"] = {"venue_rejected_the_hedge": mutated["n"] == 1 and "REJECTED" in p["hedge_states"][:1],
                             "mapped_by_code_table": bool(first) and first.get("label") not in (None, "unclassified", "UNCLASSIFIED"),
                             "retry_only_if_permitted": retried == bool(first.get("retry_permitted")) if first else False,
                             "no_ghost_child": p["live_children_left"] == 0 and all(v[x]["open_orders"] == 0 for x in ("BYBIT", "BINANCE")),
                             "net_zero_without_cleanup": Decimal(v["net"]) == 0, "within_budget": budget["refused"] == 0}
            row["result"] = "PASS" if all(row["checks"].values()) else "FAIL"
        except Exception as exc:
            row.update(result="ERROR", error=f"{type(exc).__name__}: {str(exc)[:240]}")
        finally:
            for w in wraps.values():
                w.armed = False
            row["cleanup"] = cleanup(drill, session, plan)
            row["submits_total"] = dict(budget)
        return row


T3_STATE = "t3_child_state.json"


def t3_child(store_dir: Path, profile_name: str, keys: str, wait_s: float) -> None:
    """T3 child: the package; after a real maker fill the OMS sends the hedge; the KILL POINT is the drill's transport right after the hedge's SUBMIT returned (the venue has it, the OMS has not
    confirmed it): SIGKILL, no handler. No fill in time: the quote is withdrawn and the child exits normally (T3 NOT RUN)."""
    import os
    import signal
    app, session, adapters = build(store_dir / "child_tmp", profile_name, keys, plan_store_path=store_dir / "plan_store.sqlite")
    drill = Drill(app, session, adapters)
    state: dict = {"preflight": preflight(drill, session)}
    wraps, budget = wrap_transports(adapters, max_submits=3)

    def kill_after_hedge(request, events):
        if request.get("time_in_force") == "IOC":
            state.update(killed_after="hedge SUBMIT reply", hedge_reply=[e.get("event_type") for e in events], submits=dict(budget))
            (store_dir / T3_STATE).write_text(json.dumps(state, default=str))
            sys.stdout.flush()
            os.kill(os.getpid(), signal.SIGKILL)
    wraps["BINANCE"].after = kill_after_hedge
    wraps["BINANCE"].armed = True
    plan = place_package(drill, session, "t3")
    state.update(parent_id=plan.parent_id, maker_order_id=plan.children[0].order_id)
    not_run = fill_wait_or_not_run(drill, session, plan, wait_s)
    state.update(not_run or {"error": "the maker filled but no hedge was sent before the drive ended"}, submits=dict(budget))
    if not not_run:
        drive(drill, session, plan, 10.0)
    (store_dir / T3_STATE).write_text(json.dumps(state, default=str))


def step_t3(out_dir: Path, profile_name: str, keys: str, wait_s: float) -> dict:
    """T3: restart with a position and a hedge in flight. The child is killed right after the hedge's send; a fresh process rebuilds the session from the plan store, holds new risk, reconciles against
    the real accounts, then runs the OMS's timers for 30 s. Pass: the exposure is found from the venue positions; the hedge is confirmed (query) or re-sent at most once as a capped IOC; never sent twice;
    the net of both venues 0 at the end without the drill's cleanup, or the persistent alarm latched."""
    row: dict = {}
    with tempfile.TemporaryDirectory() as tmp:
        store_dir = Path(tmp)
        child = subprocess.run([sys.executable, __file__, str(out_dir), "--t3-child", str(store_dir), "--profile", profile_name, "--keys", keys, "--fill-wait-s", str(wait_s)],
                               capture_output=True, text=True, timeout=wait_s + 240)
        row.update(child_returncode=child.returncode, child_killed_by_sigkill=child.returncode == -9)
        if not (store_dir / T3_STATE).exists():
            row.update(result="ERROR", error=f"the child left no state (rc {child.returncode}): {child.stderr[-400:]}")
            return row
        st = json.loads((store_dir / T3_STATE).read_text())
        row["child"] = {k: v for k, v in st.items() if k not in ("parent_id", "maker_order_id")}
        app, session, adapters = build(store_dir / "restart_tmp", profile_name, keys, plan_store_path=store_dir / "plan_store.sqlite")
        drill = Drill(app, session, adapters)
        if st.get("result") == "NOT RUN" or "killed_after" not in st:
            row.update(result=st.get("result", "ERROR"), why=st.get("why") or st.get("error"), venue_after=venue_state(drill))
            if Decimal(row["venue_after"]["net"]) != 0 or any(row["venue_after"][v]["position"] != "0" for v in ("BYBIT", "BINANCE")):
                row["cleanup"] = cleanup(drill, session, None)
            return row
        wraps, budget = wrap_transports(adapters, max_submits=4)
        oms = session.oms
        plan = None
        try:
            row["venue_at_restart"] = venue_state(drill)
            row["plan_reloaded"] = st["parent_id"] in oms.plans
            row["plan_unreconciled_at_start"] = st["parent_id"] in oms._restart_unreconciled
            oms.hold_new_risk_until_restart_reconciled()
            for venue in ("BYBIT", "BINANCE"):
                drill.refresh(venue)
            report = oms.reconcile_account_after_restart(adapters, drill.now(), books=session.books)
            row.update(gate_open=report["gate_open"], problem_counts={k: len(v) for k, v in report["problems"].items()},
                       problem_kinds=sorted({p.split(":", 1)[0] for v in report["problems"].values() for p in v}))
            plan = oms.plans.get(st["parent_id"])
            sent_before = budget["sent"]
            if plan is not None:
                drive(drill, session, plan, 30.0, stop=lambda: plan.state.value == "CLOSED" and not drill.live(plan))
            row.update(orders_sent_after_restart=budget["sent"] - sent_before, plan=plan_summary(session, plan) if plan else None,
                       alarms={"unwind_exhausted": len(oms.unwind_exhausted_alarms), "kill_switch": bool(oms.risk.kill_switch)}, venue_before_cleanup=venue_state(drill))
            v = row["venue_before_cleanup"]
            hedge_twice = Decimal(v["BINANCE"]["position"]) < -SIZE["BYBIT"]
            row["checks"] = {"child_killed_after_the_hedge_send": row["child_killed_by_sigkill"], "plan_reloaded": row["plan_reloaded"],
                             "exposure_found_at_restart": Decimal(row["venue_at_restart"]["BYBIT"]["position"]) != 0,
                             "hedge_not_sent_twice": not hedge_twice and row["orders_sent_after_restart"] <= 1,
                             "net_zero_or_alarm": Decimal(v["net"]) == 0 or bool(oms.unwind_exhausted_alarms) or bool(oms.risk.kill_switch)}
            row["result"] = "PASS" if all(row["checks"].values()) else "FAIL"
        except Exception as exc:
            row.update(result="ERROR", error=f"{type(exc).__name__}: {str(exc)[:240]}")
        finally:
            row["cleanup"] = cleanup(drill, session, plan)
            row["submits_after_restart"] = dict(budget)
    return row


def step_t6(out_dir: Path, profile_name: str, keys: str, wait_s: float) -> dict:
    """T6 (check reworded by the owner, 24 Nov: the exposure closed within the bound, by the residual clock or the breaker; which one acted is reported): the kill path on purpose. Drill override (recorded): hedge_policy.max_book_age_ns = 2 s (v1_18: none) and the Binance view book is NOT refreshed after the quote is placed, so after a real
    maker fill the OMS HOLDS the hedge (hedge_book_stale): a held residual of one lot. The session's own breaker (v1_18: net_exposure_s 5) must trip; then: new risk refused, open chains escalated, the
    exposure closed by the breaker/unwind path (capped, banded IOC), the breaker latched until a manual reset. Pass: tripped, a new quote refused while tripped, net 0 at the end without the drill's
    cleanup (or the persistent alarm), the latch held until reset_breaker. The OMS kill switch (risk.kill_switch, reset only with a reconciliation id) is RECORDED, not required: the breaker is the
    session's trip path."""
    with tempfile.TemporaryDirectory() as tmp:
        app, session, adapters = build(Path(tmp), profile_name, keys, plan_store_path=Path(tmp) / "plan_store.sqlite", breaker=True)
        drill = Drill(app, session, adapters)
        row: dict = {"preflight": preflight(drill, session), "breaker": None if session.breaker is None else {"net_exposure_s": session.breaker.config.net_exposure_s}}
        if session.breaker is None:
            row.update(result="ERROR", error="no breaker in the drill session")
            return row
        wraps, budget = wrap_transports(adapters, max_submits=10)
        session.oms.hedge_policy = __import__("dataclasses").replace(session.oms.hedge_policy, max_book_age_ns=2_000_000_000)
        row["override"] = "hedge_policy.max_book_age_ns 2 s (drill only); the Binance view book is not refreshed after the quote is placed"
        plan = None
        try:
            plan = place_package(drill, session, "t6")
            not_run = fill_wait_or_not_run(drill, session, plan, wait_s, refresh_hedge_book=False, breaker=True)
            if not_run:
                row.update(not_run)
                return row
            drive(drill, session, plan, 20.0, refresh_hedge_book=False, breaker=True, stop=lambda: session.breaker.state() == "TRIPPED")
            row["breaker_state_after_hold"] = session.breaker.state()
            row["trip_after_the_fill"] = any(e["event_type"] == "BREAKER_TRIP" for e in session.ledger.events) and maker_filled(plan)
            row["hedge_held_reasons"] = sorted({e.get("reason") for e in session.ledger.events if e["event_type"] == "HEDGE_DISPATCH_HELD"})
            # the live session's own new-risk block (session.py, before every strategy's signal): breaker.allow_signal; asked, nothing sent
            row["new_quote_while_tripped"] = {"allowed": bool(session.breaker.allow_signal(drill.now() / 1e9, session._net_abs())), "asked": "breaker.allow_signal (the session's per-signal check)"}
            drive(drill, session, plan, 40.0, refresh_hedge_book=False, breaker=True,
                  stop=lambda: Decimal(venue_state(drill)["net"]) == 0 and plan.state.value == "CLOSED")
            row.update(plan=plan_summary(session, plan), breaker_state_before_reset=session.breaker.state(), oms_kill_switch=bool(session.oms.risk.kill_switch),
                       breaker_events=[e["event_type"] for e in session.ledger.events if e["event_type"].startswith("BREAKER")][:12], venue_before_cleanup=venue_state(drill),
                       breaker_trips=[{"cause": e.get("cause"), "chains_escalated": e.get("chains_escalated"), "net_base": e.get("net_base")} for e in session.ledger.events if e["event_type"] == "BREAKER_TRIP"],
                       flatten_children=[f"{c.order_role}:{c.venue}:{c.side.value}:{c.state.value}" for p in session.oms.plans.values() if p.inherited_base for c in p.children])
            session.reset_breaker(drill.now(), operator_id="t6-drill")
            row["breaker_state_after_reset"] = session.breaker.state()
            nq = row["new_quote_while_tripped"]
            # Owner 24 Nov ("apply all four", item 1): T6 asks "the held exposure is closed within the bound, by the residual clock OR the breaker", and reports which one acted. The breaker's own checks
            # (latch, new risk refused) apply only when it was the one that acted.
            fill_ts = next((e["ts_ns"] for e in session.ledger.events if e["event_type"] == "HEDGE_STATE" and e.get("parent_id") == plan.parent_id and e.get("reason") == "maker fill"), None)
            esc = next((e for e in session.ledger.events if e["event_type"] == "HEDGE_STATE" and e.get("parent_id") == plan.parent_id and e.get("to_state") == "ESCALATED"), None)
            tripped = bool(row["breaker_trips"])
            acted = "breaker" if tripped and (esc is None or "breaker" in str(esc.get("reason"))) else "residual_clock" if esc is not None else "none"
            bound_s = session.oms.residual_policy.max_residual_age_ns / 1e9
            row["closed_by"] = acted
            row["escalated_after_fill_s"] = round((esc["ts_ns"] - fill_ts) / 1e9, 3) if esc is not None and fill_ts is not None else None
            row["residual_bound_s"] = bound_s
            checks = {"exposure_closed": Decimal(row["venue_before_cleanup"]["net"]) == 0 and plan.state.value == "CLOSED",
                      "acted_within_bound": row["escalated_after_fill_s"] is not None and row["escalated_after_fill_s"] <= bound_s + 1.0,     # + one drive step (the drill ticks every ~0.5-1 s)
                      "net_zero_or_alarm": Decimal(row["venue_before_cleanup"]["net"]) == 0 or bool(session.breaker_alarms), "within_budget": budget["refused"] == 0}
            if acted == "breaker":
                checks.update(latched_until_reset=row["breaker_state_before_reset"] == "TRIPPED" and row["breaker_state_after_reset"] == "OK", new_risk_refused=not nq["allowed"])
            row["checks"] = checks
            row["result"] = "PASS" if all(row["checks"].values()) else "FAIL"
        except Exception as exc:
            row.update(result="ERROR", error=f"{type(exc).__name__}: {str(exc)[:240]}")
        finally:
            row["cleanup"] = cleanup(drill, session, plan)
            row["submits_total"] = dict(budget)
        return row


def step_stream(out_dir: Path, profile_name: str, keys: str, wait_s: float) -> dict:
    """STREAM + T5 (owner 24 Nov: one testnet run of the private streams, keys from the environment, run on the Tokyo VM). The live session's FILL_TRIGGERED rules with the private streams attached
    (private_stream.py). The maker fill is NOT polled: only the stream (or the OMS's own lifetime/queries) can tell the OMS. Records, aggregates only: the hosts that answered, the field names seen,
    Bybit order-vs-execution topic order, stream-vs-REST order for the hedge, the client id across an amend, the fill-to-hedge times, and T5 (a cut stream: DOWN, new risk blocked, reconnect, gap
    closed). Ends flat (the drill's cleanup is reported when it is needed)."""
    import asyncio
    return asyncio.run(_stream_async(out_dir, profile_name, keys, wait_s))


async def _stream_async(out_dir: Path, profile_name: str, keys: str, wait_s: float) -> dict:
    import asyncio
    from contextlib import asynccontextmanager
    from crypto_stat_arb.private_stream import (BINANCE_FUTURES_TESTNET_WS, BYBIT_TESTNET_PRIVATE_WS, BinancePrivateStream, BybitPrivateStream, PrivateStreamRouter, _default_connector)
    if keys == "env":
        from crypto_stat_arb.testnet import EnvironmentTestnetSecretManager
        manager = EnvironmentTestnetSecretManager()
        creds = {v: (lambda v=v: bytes(manager.read(v, 1))) for v in ("BYBIT", "BINANCE")}
    else:
        creds = {v: (lambda v=v: bytes(read_secret(v, 1))) for v in ("BYBIT", "BINANCE")}
    with tempfile.TemporaryDirectory() as tmp:
        app, session, adapters = build(Path(tmp), profile_name, keys, plan_store_path=Path(tmp) / "plan_store.sqlite")
        drill = Drill(app, session, adapters)
        row: dict = {"preflight": preflight(drill, session), "fill_detection": "private stream only (the drill does not poll the maker)"}
        wraps, budget = wrap_transports(adapters, max_submits=12)
        router = PrivateStreamRouter(session.oms, ("BYBIT", "BINANCE"))
        session.attach_private_stream(router)
        # ---- recorder: field NAMES, counts and local arrival times per message kind; never values, ids or raw messages in the report
        obs: dict = {"counts": {}, "fields": {}, "per_order": {}}
        orig = session.on_private_stream_message

        def record(venue, raw, now):
            kind = f"{venue}:{raw.get('topic') or raw.get('e') or raw.get('op') or '?'}"
            obs["counts"][kind] = obs["counts"].get(kind, 0) + 1
            obs["fields"].setdefault(kind, set()).update(raw.keys())
            items = raw.get("data") if isinstance(raw.get("data"), list) else ([raw["o"]] if isinstance(raw.get("o"), dict) else [])
            for d in items:
                if isinstance(d, dict):
                    obs["fields"].setdefault(kind + ":row", set()).update(d.keys())
                    cid = d.get("orderLinkId") or d.get("c")
                    if cid:
                        obs["per_order"].setdefault(cid, []).append({"t": now, "kind": kind, "status": d.get("orderStatus") or d.get("X"), "cum": d.get("cumExecQty") or d.get("z"),
                                                                     "venue_ms": d.get("updatedTime") or d.get("execTime") or d.get("T")})
            return orig(venue, raw, now)
        session.on_private_stream_message = record
        sockets: dict = {}

        def connector(venue, url):
            @asynccontextmanager
            async def wrapped():
                async with _default_connector(venue, url) as ws:
                    sockets[venue] = ws
                    yield ws
            return wrapped()

        stop = asyncio.Event()
        tasks = {}

        async def start(venue, client):
            tasks[venue] = asyncio.create_task(client.run(stop, session))
            for _ in range(60):
                if router.state[venue] == "UP":
                    return True
                await asyncio.sleep(0.25)
            return False

        async def books():
            for venue in ("BYBIT", "BINANCE"):
                drill.seq += 1
                ev = await asyncio.to_thread(public_book, venue, drill.inst, drill.seq)
                session.books[(venue, drill.inst)].apply(ev)

        async def adrive(seconds, until):
            end = time.time() + seconds
            while time.time() < end:
                await books()
                session.tick(drill.now())
                if until():
                    return True
                await asyncio.sleep(0.2)
            return False

        hosts = {}
        plan = None
        try:
            hosts["BYBIT"] = {"url_host": "stream-testnet.bybit.com", "up": await start("BYBIT", BybitPrivateStream(credentials=creds["BYBIT"], connector=connector))}
            for url in (BINANCE_FUTURES_TESTNET_WS, "wss://fstream.binancefuture.com/ws"):
                ok = await start("BINANCE", BinancePrivateStream(url=url, credentials=creds["BINANCE"], connector=connector))
                hosts.setdefault("BINANCE", []).append({"url_host": url.split("/")[2], "up": ok})
                if ok:
                    break
                tasks["BINANCE"].cancel()
            row["hosts"] = hosts
            if not (hosts["BYBIT"]["up"] and any(h["up"] for h in hosts["BINANCE"])):
                row.update(result="NOT RUN", why="a private stream did not come UP", router=router.report())
                return row
            await adrive(2.0, lambda: False)
            # ---- 1. amend: does the venue keep the client id in the stream across an amend? (a package placed at the bid, moved 50 ticks down, then withdrawn)
            amend = {}
            p1 = place_package(drill, session, "stream_amend")
            await adrive(3.0, lambda: False)
            maker1 = p1.children[0]
            bid = Decimal(str(session.books[("BYBIT", drill.inst)].best_bid))
            before = len(obs["per_order"].get(maker1.order_id, []))
            amend["request"] = session.oms.request_amend(maker1.order_id, bid - 50 * TICK, drill.now(), reason="drill_amend_client_id")
            await adrive(4.0, lambda: False)
            rows_after = obs["per_order"].get(maker1.order_id, [])[before:]
            ids_after = {c for c, r in obs["per_order"].items() if c != maker1.order_id and any(x["t"] > (rows_after[0]["t"] if rows_after else 0) for x in r)}
            amend.update(stream_rows_under_the_root_id_after_amend=len(rows_after), statuses=sorted({str(r["status"]) for r in rows_after}),
                         rows_under_other_ids_meanwhile=len(ids_after), doorbell_queries=router.counters.get("query_owed_amend_lineage", 0))
            for c in drill.live(p1):
                session.oms.withdraw_quote(c.order_id, drill.now(), "drill_amend_done", None)
            await adrive(3.0, lambda: p1.state.value == "CLOSED")
            amend["plan_state"] = p1.state.value
            row["amend_client_id"] = amend
            # ---- 2. fill to hedge: a package joining the bid; only the stream can report its fill
            p2 = place_package(drill, session, "stream_fill")
            filled = await adrive(wait_s, lambda: maker_filled(p2))
            latency = {"maker_filled": filled}
            if filled:
                await adrive(10.0, lambda: p2.state.value == "CLOSED")
                maker = p2.children[0]
                first_fill_source = next((u["source"] for u in maker.state_updates if Decimal(str(u["cumulative_filled_quantity"])) > 0), None)
                rows_m = obs["per_order"].get(maker.order_id, [])
                fill_rows = [r for r in rows_m if r["cum"] not in (None, "", "0") and Decimal(str(r["cum"])) > 0]
                hedge = next((c for c in p2.children if c.order_role == "HEDGE"), None)
                hedge_t = next((t for t in adapters["BINANCE"].timings if hedge is not None and t["order_id"] == hedge.order_id), None)
                seen = router.first_fill_seen_ns.get(maker.order_id)
                latency.update(first_fill_source=first_fill_source)
                if fill_rows and hedge_t and seen:
                    venue_ms = int(fill_rows[0]["venue_ms"]) if fill_rows[0]["venue_ms"] else None
                    latency.update(stream_arrival_to_hedge_send_ms=round((hedge_t["order_send_ts_ns"] - fill_rows[0]["t"]) / 1e6, 1),
                                   venue_fill_to_stream_arrival_ms=(round((fill_rows[0]["t"] - venue_ms * 1_000_000) / 1e6, 1) if venue_ms else None),
                                   venue_fill_to_hedge_send_ms=(round((hedge_t["order_send_ts_ns"] - venue_ms * 1_000_000) / 1e6, 1) if venue_ms else None),
                                   clock_note="venue_fill_* use the venue's own stamp against this host's clock (offset not removed)")
                kinds = [r["kind"] for r in fill_rows]
                latency["bybit_fill_topic_order"] = kinds[:4]
                if hedge is not None and hedge_t:
                    h_rows = obs["per_order"].get(hedge.order_id, [])
                    h_fill = next((r for r in h_rows if r["cum"] not in (None, "", "0") and Decimal(str(r["cum"])) > 0), None)
                    latency["hedge_stream_vs_rest_ms"] = round((h_fill["t"] - hedge_t["response_ts_ns"]) / 1e6, 1) if h_fill else "no stream fill row for the hedge"
                latency["plan"] = plan_summary(session, p2)
            else:
                for c in drill.live(p2):
                    session.oms.withdraw_quote(c.order_id, drill.now(), "drill_no_fill", None)
                await adrive(3.0, lambda: p2.state.value == "CLOSED")
                latency["why"] = f"no real maker fill within {wait_s:.0f} s (joined the best bid); no synthetic fill"
            row["fill_to_hedge"] = latency
            # ---- 3. T5: cut the Bybit stream with a quote resting, then reconnect and close the gap
            t5 = {}
            p3 = place_package(drill, session, "stream_t5")
            await adrive(3.0, lambda: False)
            await sockets["BYBIT"].close()
            down = await adrive(5.0, lambda: router.state["BYBIT"] != "UP")
            t5["went_down"] = down
            t5["new_risk_blocked_while_down"] = router.blocks_new_risk("BYBIT")
            t5["dispatch_held_records"] = sum(1 for e in session.ledger.events if e["event_type"] == "NEW_RISK_HELD_PRIVATE_STREAM")
            up = await adrive(40.0, lambda: router.state["BYBIT"] == "UP")
            t5.update(back_up_and_gap_closed=up, router=router.report())
            for c in drill.live(p3):
                session.oms.withdraw_quote(c.order_id, drill.now(), "drill_t5_done", None)
            await adrive(10.0, lambda: p3.state.value == "CLOSED")
            t5["plan"] = plan_summary(session, p3)
            row["T5"] = t5
            row["fields_seen"] = {k: sorted(v) for k, v in obs["fields"].items()}
            row["message_counts"] = obs["counts"]
            row["router"] = router.report()
            row["checks"] = {"both_streams_up": True, "maker_fill_seen_on_stream": latency.get("first_fill_source") == "PRIVATE_STREAM" if filled else None,
                             "fill_to_hedge_under_1s": (latency.get("stream_arrival_to_hedge_send_ms", 1e9) < 1000) if filled else None,
                             "t5_down_blocked_up_gap_closed": bool(t5["went_down"] and t5["back_up_and_gap_closed"]), "unknown_orders": router.counters.get("unknown_order", 0),
                             "within_budget": budget["refused"] == 0}
            row["result"] = "PASS" if all(v not in (False,) for k, v in row["checks"].items() if k != "unknown_orders") else "FAIL"
        except Exception as exc:
            row.update(result="ERROR", error=f"{type(exc).__name__}: {str(exc)[:240]}")
        finally:
            stop.set()
            for t in tasks.values():
                t.cancel()
            for t in tasks.values():
                try:
                    await t
                except BaseException:
                    pass
            open_plans = [p for p in session.oms.plans.values() if p.state.value != "CLOSED"]
            row["cleanup"] = cleanup(drill, session, open_plans[0] if open_plans else None)
            row["submits_total"] = dict(budget)
        return row


DYNAMIC = {"mode": "dynamic_role", "maker_model_label": "ASSUMED_SPOT_FIT_NOT_PERP_CALIBRATED"}


class PricedStrategy:
    """The drill's stand-in for the strategy's priced roles: it names the maker venue of every opportunity it builds (ArbSessionStrategy.maker_venue_of)."""
    strategy_id = "d1d2_drill"

    def __init__(self):
        self.maker: dict[str, str] = {}

    def maker_venue_of(self, opportunity_id):
        return self.maker.get(opportunity_id)


def dynamic_package(drill, session, strat: PricedStrategy, maker: str, tag: str):
    """An arb package whose resting leg is on `maker`: the bid JOINS the maker venue's best bid (a real seller can fill it), the hedge sells on the other venue (capped IOC after the fill). The buy venue
    rests, so the maker side is BUY on either venue. Sent through the session's own _dispatch (the dynamic_role step, D1 reservations, D2 fallback). Returns the plan or None (no route: on record)."""
    from crypto_stat_arb.models import Opportunity
    other = "BINANCE" if maker == "BYBIT" else "BYBIT"
    for venue in ("BYBIT", "BINANCE"):
        drill.refresh(venue)
    books, inst, now = session.books, drill.inst, drill.now()
    bid = Decimal(str(books[(maker, inst)].best_bid))
    hedge = Decimal(str(books[(other, inst)].best_bid))
    qty = max(SIZE["BYBIT"], drill.size("BINANCE", bid if maker == "BINANCE" else hedge))          # both venues' minimums (Bybit 0.1 SOL, Binance 5 USDT with a margin)
    fingerprint = session.oms.eligibility_policy.evaluate(books, now).fingerprint if session.oms.eligibility_policy is not None else ""
    opp = Opportunity(opportunity_id=f"{tag}-{int(time.time() * 1000)}", strategy_id=strat.strategy_id, instrument_id=inst, observed_ts_ns=now, buy_venue=maker, sell_venue=other,
                      eligibility_fingerprint=fingerprint, buy_price=bid, sell_price=hedge, quantity=qty, gross_edge_bps=Decimal("10"), estimated_net_edge_bps=Decimal("2"),
                      source_event_ids=tuple(books[(v, inst)].last_event_id for v in (maker, other)))
    strat.maker[opp.opportunity_id] = maker
    plan = session._dispatch(strat, opp, now, now)
    if plan is not None:
        drill.drill_orders[maker] += [c.order_id for c in plan.children]
    return plan


def step_d1d2(out_dir: Path, profile_name: str, keys: str, wait_s: float) -> dict:
    """D1/D2 (+ the D3 route step) on the real testnets (owner 25 Nov: "D1/D2 on testnet"). The v1_18 session rules (FILL_TRIGGERED, layer ENFORCE, close_reservation) with ONE drill override:
    execution.routing.mode dynamic_role with the maker model label. Cases: (1) Binance rests, Bybit hedges: route, candidate reservations on both venues, the first fill keeps the chosen and releases
    the other, the hedge passes its per-order checks (or, no fill: every candidate released); (2) Bybit rests (the fixed pair through the dynamic step) and ends unfilled: candidates released;
    (3) the fallback: Binance's quote budget forced used up (a drill override, no order): SKIP, the fixed pair healthy but the signal priced for the other direction; (4) Binance's book forced stale
    (drill override): NO_ROUTE; (5) all or none: the layer's venue cap forced below Bybit's candidate (drill override): the package is refused, nothing sent. Testnet CANNOT show a split (two venues)
    or whether the cost score picks Binance by itself (the roles here are named by the drill)."""
    from crypto_stat_arb.orderbook import BookState
    with tempfile.TemporaryDirectory() as tmp:
        app, session, adapters = build(Path(tmp), profile_name, keys, plan_store_path=Path(tmp) / "plan_store.sqlite", routing=DYNAMIC)
        drill = Drill(app, session, adapters)
        layer = session.intent_observer.layer
        row: dict = {"preflight": preflight(drill, session), "rules_applied": session.drill_rules_applied, "fill_detection": "drill polls the resting leg (REST, every 0.5 s); drill-only"}
        wraps, budget = wrap_transports(adapters, max_submits=12)
        strat = PricedStrategy()

        def decision():
            d = [e for e in session.ledger.events if e["event_type"] == "DYNAMIC_ROUTE_DECISION"][-1]
            return {k: d.get(k) for k in ("action", "reason", "chosen_rest", "chosen_hedge", "failure", "fixed_reasons", "best", "maker_model")}

        def candidates(plan):
            it = session.intent_observer._by_order.get(plan.children[0].order_id) if plan is not None and plan.children else None
            return [] if it is None else layer.reservations.candidates_of(it.intent_id)
        plan = None
        try:
            # (1) Binance rests
            plan = dynamic_package(drill, session, strat, "BINANCE", "d1d2_bin")
            c1 = {"decision": decision(), "maker_venue": plan.children[0].venue if plan else None, "maker_side": plan.children[0].side.value if plan else None,
                  "candidates_while_resting": candidates(plan)}
            if plan is not None:
                drive(drill, session, plan, wait_s, stop=lambda: maker_filled(plan))
                c1["maker_filled"] = maker_filled(plan)
                if c1["maker_filled"]:
                    drive(drill, session, plan, 15.0, stop=lambda: plan.state.value == "CLOSED")
                else:
                    for c in drill.live(plan):
                        session.oms.withdraw_quote(c.order_id, drill.now(), "drill_no_fill", None)
                    drill.settle(2.0)
                    drive(drill, session, plan, 5.0, stop=lambda: plan.state.value == "CLOSED")
                c1.update(candidates_after=candidates(plan), plan=plan_summary(session, plan), hedge_venues=sorted({c.venue for c in plan.children if c.order_role == "HEDGE"}))
            c1["layer_counts"] = {k: v for k, v in layer.counts.items() if k.startswith(("candidate", "hedge_order"))}
            row["case1_binance_rests"] = c1
            # (2) Bybit rests through the dynamic step, ends unfilled
            p2 = dynamic_package(drill, session, strat, "BYBIT", "d1d2_byb")
            c2 = {"decision": decision(), "candidates_while_resting": candidates(p2)}
            if p2 is not None:
                drive(drill, session, p2, 3.0, stop=lambda: False)
                if not maker_filled(p2):
                    for c in drill.live(p2):
                        session.oms.withdraw_quote(c.order_id, drill.now(), "drill_end", None)
                    drill.settle(2.0)
                    drive(drill, session, p2, 5.0, stop=lambda: p2.state.value == "CLOSED")
                else:
                    drive(drill, session, p2, 15.0, stop=lambda: p2.state.value == "CLOSED")
                c2.update(candidates_after=candidates(p2), plan=plan_summary(session, p2))
            row["case2_bybit_rests"] = c2
            # (3) fallback SKIP: Binance's quote budget forced used up (drill override; nothing is sent)
            real_room = session.oms.router.quote_has_room
            session.oms.router.quote_has_room = lambda venue, instrument, now: venue != "BINANCE" and real_room(venue, instrument, now)
            sent_before = budget["sent"]
            p3 = dynamic_package(drill, session, strat, "BINANCE", "d1d2_skip")
            session.oms.router.quote_has_room = real_room
            row["case3_fallback_skip"] = {"override": "router.quote_has_room False for BINANCE (drill only)", "decision": decision(), "plan": p3 is not None, "orders_sent": budget["sent"] - sent_before}
            # (4) NO_ROUTE: Binance's book forced stale (drill override)
            sent_before = budget["sent"]
            drill.refresh("BYBIT"); drill.refresh("BINANCE")
            book = session.books[("BINANCE", drill.inst)]
            real_state = book.state
            from crypto_stat_arb.models import Opportunity
            other_bid = Decimal(str(session.books[("BYBIT", drill.inst)].best_bid))
            opp = Opportunity(opportunity_id=f"d1d2_stale-{int(time.time() * 1000)}", strategy_id=strat.strategy_id, instrument_id=drill.inst, observed_ts_ns=drill.now(), buy_venue="BINANCE",
                              sell_venue="BYBIT", buy_price=Decimal(str(book.best_bid)), sell_price=other_bid, quantity=SIZE["BYBIT"], gross_edge_bps=Decimal("10"), estimated_net_edge_bps=Decimal("2"),
                              source_event_ids=tuple(session.books[(v, drill.inst)].last_event_id for v in ("BINANCE", "BYBIT")))
            strat.maker[opp.opportunity_id] = "BINANCE"
            book.state = BookState.STALE
            p4 = session._dispatch(strat, opp, drill.now(), drill.now())
            book.state = real_state
            row["case4_no_route"] = {"override": "Binance book state STALE for one decision (drill only)", "decision": decision(), "plan": p4 is not None, "orders_sent": budget["sent"] - sent_before}
            # (5) all or none: the layer's venue cap forced below the Bybit candidate (drill override)
            sent_before = budget["sent"]
            real_limits, real_base = layer._limits_fn, layer._base_fn
            from crypto_stat_arb.ems.risk import RiskLimits
            layer.set_risk(lambda: RiskLimits(venue_cap=0.15, net_ceiling=10.0), lambda: {"BYBIT": -0.06, "BINANCE": 0.0})      # the chosen Binance bid fits (0.1 <= 0.15); Bybit's candidate ask does not (0.16)
            p5 = dynamic_package(drill, session, strat, "BINANCE", "d1d2_aon")
            layer.set_risk(real_limits, real_base)
            row["case5_all_or_none"] = {"override": "layer venue cap 0.15 SOL and a Bybit base of -0.06 SOL seen by the layer only (drill only): the chosen Binance bid fits, the Bybit candidate does not", "plan_state": None if p5 is None else p5.state.value,
                                        "refusals": layer.counts.get("candidate_reservation_refusals", 0), "reservations_held_after": len(layer.reservations.held), "orders_sent": budget["sent"] - sent_before}
            c = row
            row["checks"] = {
                "binance_rested_and_reserved_both": c["case1_binance_rests"]["maker_venue"] == "BINANCE" and sorted(c["case1_binance_rests"]["candidates_while_resting"]) == ["BINANCE", "BYBIT"],
                "candidates_released_at_the_end": c["case1_binance_rests"].get("candidates_after") == [] and c["case2_bybit_rests"].get("candidates_after") == [],
                "hedge_on_the_other_venue_or_no_fill": (not c["case1_binance_rests"].get("maker_filled")) or c["case1_binance_rests"].get("hedge_venues") == ["BYBIT"],
                "fallback_skip_sent_nothing": c["case3_fallback_skip"]["decision"]["action"] == "SKIP" and c["case3_fallback_skip"]["orders_sent"] == 0,
                "no_route_sent_nothing": c["case4_no_route"]["decision"]["action"] == "NO_ROUTE" and c["case4_no_route"]["orders_sent"] == 0,
                "all_or_none_refused_sent_nothing": c["case5_all_or_none"]["refusals"] >= 1 and c["case5_all_or_none"]["orders_sent"] == 0,
                "within_budget": budget["refused"] == 0}
            row["result"] = "PASS" if all(row["checks"].values()) else "FAIL"
            row["cannot_show"] = ["a split (two venues: a hedge may never go to the resting venue)", "whether the cost score picks Binance by itself (roles named by the drill)", "a hedge refused by its per-order checks (unit test only)"]
        except Exception as exc:
            row.update(result="ERROR", error=f"{type(exc).__name__}: {str(exc)[:240]}")
        finally:
            open_plans = [p for p in session.oms.plans.values() if p.state.value != "CLOSED"]
            row["cleanup"] = cleanup(drill, session, open_plans[0] if open_plans else None)
            row["submits_total"] = dict(budget)
        return row


# ---- K3B phase 1 (owner 28 Nov): the OKX DEMO drill (OKX's testnet), transport level ----------------------------------------------------------------------------------------------------
# OKX is not a session venue yet (K3B phase 2), so this step drives OkxV5SwapDemoTransport directly (and the OKX private stream beside it), not a TradingSession. Demo only: every request goes
# to the demo REST host with x-simulated-trading: 1 (the transport refuses anything else); keys from OKX_DEMO_API_KEY / _SECRET / _PASSPHRASE in the environment, read per request, wiped.
# Steps: S1 account check and fee rate; S2 one IOC buy at the minimum size and its reduce-only IOC close; S3 a post-only rest far below the bid, an amend one tick up, a cancel; S4 a post-only
# at the ask (the venue should cancel it: its cancelSource is recorded); S5 a post-only amended to a crossing price. At most OKX_PLACE_BUDGET places. The report: aggregates only (no order ids,
# no raw responses): event types, reasons, venue states, cancelSource values, filled base.
OKX_INST, OKX_CORE = "SOL-USDT-SWAP", "SOL-USDT-PERP"
OKX_PLACE_BUDGET = 8


OKX_REST_KINDS = {("POST", "/api/v5/trade/order"): "place", ("POST", "/api/v5/trade/amend-order"): "amend", ("POST", "/api/v5/trade/cancel-order"): "cancel", ("GET", "/api/v5/trade/order"): "query"}


def _ms_summary(values_ns) -> dict:
    """Owner 2 Dec: aggregates only. count, min, median and max in milliseconds (3 decimals); {"count": 0} for no sample."""
    v = sorted(x / 1e6 for x in values_ns)
    if not v:
        return {"count": 0}
    n = len(v)
    med = v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2
    return {"count": n, "min_ms": round(v[0], 3), "median_ms": round(med, 3), "max_ms": round(v[-1], 3)}


class _OkxDrillSink:
    """The private stream's messages, parsed (parse_okx), kept per core order id in memory; the report keeps only the states per step. `first_seen_ns`: the host clock at each order's first stream
    message (owner 2 Dec: the stream ack latency after a place)."""

    def __init__(self, contract_values, clock_ns=time.perf_counter_ns):
        self.ct, self.rows, self.ups, self.downs = contract_values, [], 0, []
        self.clock_ns, self.first_seen_ns = clock_ns, {}

    def on_private_stream_message(self, venue, raw, now_ns):
        from crypto_stat_arb.private_stream import parse_okx
        sources = [str(d.get("cancelSource") or "") for d in (raw.get("data") or [])] if isinstance(raw, dict) else []
        for i, row in enumerate(parse_okx(raw, self.ct)):
            if row[0] == "order":
                m = row[1]
                if m.client_id not in self.first_seen_ns:
                    self.first_seen_ns[m.client_id] = self.clock_ns()
                self.rows.append({"order_id": m.client_id, "state": m.status, "ord_type": m.tif, "cum_base": str(m.cum_qty), "liquidity": m.liquidity,
                                  "cancel_source": sources[i] if i < len(sources) else ""})
        return 0

    def private_stream_up(self, venue, now_ns):
        self.ups += 1

    def private_stream_down(self, venue, now_ns, why):
        self.downs.append(str(why)[:80])


def _okx_events(events) -> list[dict]:
    keep = ("event_type", "reason", "cumulative_filled_quantity", "native_status")
    return [{k: e[k] for k in keep if k in e} for e in events]


def step_okx(out_dir: Path, *, environ=None, http=None, sleep=time.sleep, stream: bool = True, connector=None, stream_wait_s: float = 3.0, clock_ns=time.perf_counter_ns) -> dict:
    import asyncio
    import threading
    import uuid
    from crypto_stat_arb.testnet import OKX_DEMO_HEADER, OKX_DEMO_REST_HOSTS, OKX_DEMO_REST_URL, OKX_USER_AGENT, EnvironmentTestnetSecretManager, OkxV5SwapDemoTransport, urllib_http
    manager = EnvironmentTestnetSecretManager(environ=environ)
    missing = manager.missing(["OKX"])
    if missing:
        raise SystemExit(f"OKX demo keys missing from the environment (names only): {missing}")
    if urlparse(OKX_DEMO_REST_URL).hostname not in OKX_DEMO_REST_HOSTS:
        raise SystemExit("refusing: the OKX REST URL is not the demo host")
    inner = http or urllib_http
    budget = {"places": 0, "refused": 0}
    rest_ns: dict[str, list[int]] = {}                 # owner 2 Dec: per call type, request send to the HTTP response (host clock), aggregated in the report
    sent_ns: dict[str, int] = {}                       # each placed order: the host clock just before its place request (the stream ack latency)

    def guarded(method, url, headers, body, timeout):
        if headers.get(OKX_DEMO_HEADER[0]) != OKX_DEMO_HEADER[1] or urlparse(url).hostname not in OKX_DEMO_REST_HOSTS:
            raise ValueError("refusing an OKX request that is not a demo request")
        if method == "POST" and urlparse(url).path == "/api/v5/trade/order":
            if budget["places"] >= OKX_PLACE_BUDGET:
                budget["refused"] += 1
                raise RuntimeError("the drill's place budget is spent: refused, nothing sent")
            budget["places"] += 1
        kind = OKX_REST_KINDS.get((method, urlparse(url).path))
        start = clock_ns()
        try:
            return inner(method, url, headers, body, timeout)
        finally:
            if kind is not None:
                rest_ns.setdefault(kind, []).append(clock_ns() - start)

    def public(path):
        status, text = guarded("GET", OKX_DEMO_REST_URL + path, {OKX_DEMO_HEADER[0]: OKX_DEMO_HEADER[1], OKX_USER_AGENT[0]: OKX_USER_AGENT[1]}, None, 10.0)
        payload = json.loads(text)
        if status != 200 or str(payload.get("code")) != "0":
            raise ConnectionError(f"okx public {path.split('?')[0]} failed: {payload.get('code')}")
        return payload["data"]

    report: dict = {"label": "OKX DEMO drill (OKX's testnet; owner 28 Nov), transport level, not a session drill; counts and states only, no order ids", "instrument": OKX_INST, "steps": {}}
    (ins,) = public(f"/api/v5/public/instruments?instType=SWAP&instId={OKX_INST}")
    rules = {"ct_val": ins["ctVal"], "lot_size": ins["lotSz"], "min_size": ins["minSz"], "tick_size": ins["tickSz"]}
    report["instrument_rules"] = {**rules, "ct_val_ccy": ins.get("ctValCcy"), "state": ins.get("state"), "basis": "observed: demo public instruments"}
    t = OkxV5SwapDemoTransport(symbols={OKX_CORE: OKX_INST}, instruments={OKX_CORE: rules}, http=guarded, sleep=sleep, settle_queries=5)
    tick, ct = Decimal(rules["tick_size"]), Decimal(rules["ct_val"])
    qty = Decimal(rules["min_size"]) * ct                                                   # the smallest order, in base units

    def call(request):
        raw = manager.read("OKX", 1)
        view = memoryview(raw)
        try:
            return t(request, view)
        finally:
            view.release()
            raw[:] = b"\0" * len(raw)

    def signed_get(path, params):
        raw = manager.read("OKX", 1)
        view = memoryview(raw)
        try:
            key, secret = t._split(view)
            _status, payload = t._request("GET", path, key, secret, params=params)
            return t._data(payload, path)
        finally:
            view.release()
            raw[:] = b"\0" * len(raw)

    def position() -> Decimal:
        rows = signed_get("/api/v5/account/positions", {"instType": "SWAP", "instId": OKX_INST})
        return sum((Decimal(str(r.get("pos") or "0")) for r in rows), Decimal("0")) * ct     # signed, base units (net mode)

    def touch():
        (b,) = public(f"/api/v5/market/books?instId={OKX_INST}&sz=5")
        return Decimal(b["bids"][0][0]), Decimal(b["asks"][0][0])

    def order(side, price, *, tif="GTC", post_only=False, reduce_only=False, order_type="LIMIT", qty_=None):
        oid = str(uuid.uuid4())
        sent_ns[oid] = clock_ns()
        req = {"action": "SUBMIT", "instrument_id": OKX_CORE, "order_id": oid, "side": side, "quantity": str(qty_ or qty), "price": None if price is None else str(price),
               "order_type": order_type, "time_in_force": tif, "post_only": post_only, "reduce_only": reduce_only}
        return oid, req, call(req)

    sink = _OkxDrillSink({OKX_INST: ct}, clock_ns=clock_ns)
    labels: dict[str, str] = {}
    loop_box: dict = {}
    thread = None
    if stream:
        from crypto_stat_arb.private_stream import OkxPrivateStream
        client = OkxPrivateStream("OKX", inst_id=OKX_INST, credentials=lambda: manager.read("OKX", 1), connector=connector)

        def run_stream():
            async def go():
                loop_box["loop"], loop_box["stop"] = asyncio.get_running_loop(), asyncio.Event()
                await client.run(loop_box["stop"], sink)
            asyncio.run(go())

        thread = threading.Thread(target=run_stream, daemon=True)
        thread.start()
        for _ in range(100):
            if sink.ups or sink.downs:
                break
            sleep(0.1)
    steps = report["steps"]
    open_ids: list[str] = []
    try:
        try:
            (facts,) = call({"action": "VERIFY_ACCOUNT", "instrument_id": OKX_CORE, "expected_margin_mode": "cross"})
            fee = call({"action": "ACCOUNT_FEE_RATE", "instrument_id": OKX_CORE})[0]
            before = position()
            steps["S1_account"] = {"result": "PASS", "facts": {k: v for k, v in facts.items() if k != "event_type"}, "fee": {k: v for k, v in fee.items() if k != "event_type"},
                                   "position_before_base": str(before)}
            try:                                      # owner 2 Dec: READ the leverage for the instrument and the transport's margin mode; the drill never sets it (names and values only)
                rows = signed_get("/api/v5/account/leverage-info", {"instId": OKX_INST, "mgnMode": t.td_mode})
                steps["S1_account"]["leverage"] = [{"mgn_mode": r.get("mgnMode"), "lever": r.get("lever"), "pos_side": r.get("posSide")} for r in rows if str(r.get("instId", OKX_INST)) == OKX_INST]
            except Exception as exc:
                steps["S1_account"]["leverage"] = {"error": f"{type(exc).__name__}: {str(exc)[:120]}"}
            if before != 0:                       # the drill closes only what it opened: an account that already holds the instrument is not touched
                steps["S1_account"]["result"] = "REFUSED"
                report["stopped"] = f"the demo account already holds {before} base of {OKX_INST}: no order was sent (close it by hand, then rerun)"
                report["refused_preexisting_position"] = True
                return report
        except Exception as exc:
            steps["S1_account"] = {"result": "FAIL", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            report["stopped"] = "the account check failed: no order was sent"
            return report
        # S2: one IOC buy at the minimum, then its reduce-only IOC close
        row = steps["S2_ioc"] = {"result": "ERROR"}
        try:
            bid, ask = touch()
            oid, _req, ev = order("BUY", ask + 5 * tick, tif="IOC")
            labels[oid] = "S2_ioc_open"
            row["open"] = _okx_events(ev)
            sleep(stream_wait_s)
            held = position()
            row["position_after_open_base"] = str(held)
            if held > 0:
                bid, ask = touch()
                oid2, _req, ev2 = order("SELL", bid - 5 * tick, tif="IOC", reduce_only=True, qty_=held)
                labels[oid2] = "S2_ioc_close"
                row["close"] = _okx_events(ev2)
                sleep(stream_wait_s)
            row["position_after_close_base"] = str(position())
            row["result"] = "PASS" if any(e["event_type"] == "FILLED" for e in ev) and Decimal(row["position_after_close_base"]) == 0 else "CHECK"
        except Exception as exc:
            row["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        # S3: post-only rest, amend one tick up, cancel
        row = steps["S3_rest_amend_cancel"] = {"result": "ERROR"}
        try:
            bid, ask = touch()
            oid, req, ev = order("BUY", bid - 20 * tick, post_only=True)
            labels[oid] = "S3_rest"
            open_ids.append(oid)
            row["place"] = _okx_events(ev)
            row["query_after_place"] = _okx_events(call({**req, "action": "QUERY"}))
            new_id = str(uuid.uuid4())
            labels[new_id] = "S3_rest"
            amend = call({**req, "action": "REPLACE", "order_id": new_id, "target_order_id": oid, "price": str(bid - 19 * tick)})
            row["amend"] = _okx_events(amend)
            row["query_after_amend"] = _okx_events(call({**req, "action": "QUERY", "order_id": new_id}))
            target = new_id if any(e["event_type"] == "REPLACED" for e in amend) else oid
            row["cancel"] = _okx_events(call({**req, "action": "CANCEL", "order_id": target, "target_order_id": target}))
            row["query_after_cancel"] = _okx_events(call({**req, "action": "QUERY", "order_id": target}))
            open_ids.remove(oid)
            sleep(stream_wait_s)
            row["result"] = "PASS" if ([e["event_type"] for e in amend][:1] == ["REPLACED"] and row["query_after_cancel"][-1]["event_type"] == "CANCELLED") else "CHECK"
        except Exception as exc:
            row["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        # S4: a post-only at the ask (would take liquidity)
        row = steps["S4_post_only_cross"] = {"result": "ERROR"}
        try:
            bid, ask = touch()
            oid, req, ev = order("BUY", ask, post_only=True)
            labels[oid] = "S4_post_only_cross"
            open_ids.append(oid)
            row["place"] = _okx_events(ev)
            if len(ev) == 1 and ev[0]["event_type"] == "REJECTED":          # refused on the place request (an sCode): no order exists, nothing to query
                open_ids.remove(oid)
                row.update(outcome="refused at the place request (no order created)", result="PASS")
            else:
                sleep(stream_wait_s)
                try:
                    last = call({**req, "action": "QUERY"})
                    row["query"] = _okx_events(last)
                    if last[-1]["event_type"] in ("CANCELLED", "REJECTED", "FILLED"):
                        open_ids.remove(oid)
                except ConnectionError as exc:
                    row["query"] = f"not visible: {str(exc)[:80]}"
                row["outcome"] = "cancelled by the venue after it was accepted" if ev[-1]["event_type"] == "REJECTED" else "not ended at the submit"
                row["result"] = "PASS" if ev[-1]["event_type"] == "REJECTED" else "CHECK"
        except Exception as exc:
            row["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        # S5: a post-only amended to a crossing price
        row = steps["S5_amend_cross"] = {"result": "ERROR"}
        try:
            bid, ask = touch()
            oid, req, ev = order("BUY", bid - 20 * tick, post_only=True)
            labels[oid] = "S5_amend_cross"
            open_ids.append(oid)
            row["place"] = _okx_events(ev)
            new_id = str(uuid.uuid4())
            labels[new_id] = "S5_amend_cross"
            amend = call({**req, "action": "REPLACE", "order_id": new_id, "target_order_id": oid, "price": str(ask + tick)})
            row["amend"] = _okx_events(amend)
            sleep(stream_wait_s)
            last = call({**req, "action": "QUERY"})
            row["query"] = _okx_events(last)
            if last[-1]["event_type"] in ("CANCELLED", "REJECTED", "FILLED"):
                open_ids.remove(oid)
            row["result"] = "RECORDED"
        except Exception as exc:
            row["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
    finally:
        cleanup = {"cancelled": 0, "cancel_errors": 0}
        for oid in list(open_ids):
            try:
                call({"action": "CANCEL", "instrument_id": OKX_CORE, "order_id": oid, "target_order_id": oid})
                cleanup["cancelled"] += 1
            except Exception:
                cleanup["cancel_errors"] += 1
        try:
            pending = signed_get("/api/v5/trade/orders-pending", {"instType": "SWAP", "instId": OKX_INST})
            ours = {okx_cl for okx_cl in (str(r.get("clOrdId") or "") for r in pending)} & {uuid.UUID(i).hex for i in labels}
            cleanup["drill_orders_still_open"] = len(ours)
            held = position()
            drill_owns_it = budget["places"] > 0 and not report.get("refused_preexisting_position")   # the account was flat at S1 and the drill placed orders: any position is the drill's
            if held != 0 and not drill_owns_it:
                cleanup["position_not_ours_left_untouched"] = True
            if held != 0 and drill_owns_it:
                oid, _req, ev = order("SELL" if held > 0 else "BUY", None, tif="IOC", reduce_only=True, order_type="MARKET", qty_=abs(held))
                cleanup["flatten"] = _okx_events(ev)
                held = position()
            cleanup["position_after_base"] = str(held)
        except Exception as exc:
            cleanup["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        report["cleanup"] = cleanup
        if stream and loop_box.get("loop") is not None:
            sleep(stream_wait_s)
            loop_box["loop"].call_soon_threadsafe(loop_box["stop"].set)
            thread.join(timeout=15)
        by_step: dict[str, list] = {}
        for r in sink.rows:
            by_step.setdefault(labels.get(r["order_id"], "not_ours"), []).append({k: v for k, v in r.items() if k != "order_id"})
        report["stream"] = {"enabled": stream, "logins": sink.ups, "downs": sink.downs, "states_by_step": by_step}
        report["budget"] = dict(budget)
        report["latency"] = {
            "label": "SMALL SAMPLE: at most 8 demo orders from this host, OKX demo (not production); aggregates only",
            "host_clock": "time.perf_counter_ns on the host that ran the drill",
            "rest_ms": {kind: _ms_summary(values) for kind, values in sorted(rest_ns.items())},
            "rest_definition": "request send to the HTTP response, timed around the HTTP call (signing excluded, connection setup included); query = the transport's order queries",
            "stream_first_message_after_place_ms": _ms_summary([sink.first_seen_ns[o] - sent_ns[o] for o in sent_ns if o in sink.first_seen_ns]),
            "stream_definition": "host clock just before the place request to the order's first private-stream message (live, filled or canceled); may precede the REST response"}
    return report


# ---- EMS and routing order 4 Dec, step 12 (owner: "Yes, use the keys"): the THREE-VENUE testnet start with operations.testnet_three_venues ON ----------------------------------------------------
# Bybit testnet, Binance futures testnet and OKX DEMO (OKX's testnet) as session venues of ONE TradingSession built by the testnet command's own factory (environment_testnet_adapters), from the
# candidate (v1_20) with three venues by drill overrides. Per venue pair (maker -> hedge), its own session with the map {maker: hedge}: (a) a forced post-only quote 20 ticks below the bid, rested
# and cancelled through the OMS; (b) a forced maker quote JOINING the best bid and, only after a REAL fill, the arb's own FILL_TRIGGERED hedge on the paired venue (no fill in time: NOT RUN, no
# synthetic fill). Faults: none. Aggregates only (no order ids, no raw responses). The drill does not edit the profile; v1_20's file is unchanged.
V3_PAIRS = (("BYBIT", "BINANCE"), ("BYBIT", "OKX"), ("BINANCE", "OKX"))
V3_VENUES = ("BYBIT", "BINANCE", "OKX")
V3_SIZE = {"BYBIT": Decimal("0.1"), "BINANCE": Decimal("0.1"), "OKX": Decimal("0.1")}


def okx_public_book(instrument_id: str, seq: int) -> MarketEvent:
    from crypto_stat_arb.testnet import OKX_DEMO_HEADER, OKX_DEMO_REST_URL, OKX_USER_AGENT, verified_ssl_context
    from urllib.request import Request
    req = Request(OKX_DEMO_REST_URL + "/api/v5/market/books?instId=SOL-USDT-SWAP&sz=50", headers={OKX_DEMO_HEADER[0]: OKX_DEMO_HEADER[1], OKX_USER_AGENT[0]: OKX_USER_AGENT[1]})
    with urlopen(req, timeout=10, context=verified_ssl_context()) as response:
        (doc,) = json.loads(response.read())["data"]
    ts_ns = time.time_ns()
    return MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": "OKX", "instrument_id": instrument_id, "exchange_ts_ns": ts_ns, "source_ts_ns": ts_ns, "receive_ts_ns": ts_ns, "sequence": seq,
                                  "bids": [{"price": r[0], "quantity": r[1]} for r in doc["bids"]], "asks": [{"price": r[0], "quantity": r[1]} for r in doc["asks"]]})


def build_three(tmp: Path, profile_name: str, maker: str, hedge: str, plan_store_path: Path | None = None, *, extra_overrides: tuple = (), http=None, environ=None,
                verify_accounts: bool = True):
    """One three-venue testnet session for the pair maker -> hedge, through the testnet command's factory with operations.testnet_three_venues ON; the session's own start rules apply.
    `plan_store_path` (proof 5b restart): a plan store shared by a killed child and the restarted session; default <tmp>/plan_store.sqlite (step 12 unchanged).
    User 7 Dec (item 1, STP as v1_20 + sor.stp): `extra_overrides` are appended to the drill's overrides (the profile NAME, so the session's send check, is unchanged); `http` / `environ` /
    `verify_accounts` go to the adapter factory only when given (the STP dry start: refusing HTTP, placeholder keys, no account check). Defaults: exactly as before."""
    import copy
    from dataclasses import replace
    from new_backtest.profiles import apply_overrides, apply_profile, load_profile
    from new_backtest.session_replay import SessionReplay, dated_ticks, live_paper_setup
    from crypto_stat_arb.config import config_from_raw
    from crypto_stat_arb.plan_store import ParentPlanStore
    from crypto_stat_arb.testnet import environment_testnet_adapters
    route = {"mode": "fixed", "hedge_venue_of": {maker: hedge}}
    profile = apply_overrides(copy.deepcopy(load_profile(profile_name)), [
        'venues=["bybit","binance","okx"]', "fee_presets.okx=okx_perp_regular", "oms.book_gate_rule=valid_pair", "execution.routing=" + json.dumps(route),
        f'arb.maker_venues=["{maker.lower()}"]', "operations.testnet_three_venues=true", *extra_overrides],
        "step 12 drill: three venues, testnet_three_venues ON" + (f"; drill overrides {list(extra_overrides)}" if extra_overrides else ""))
    cfg = apply_profile(profile, dataset=None, data_root="", pair="SOLUSDT", start_date="2026-12-03", end_date="2026-12-03", output_dir=str(tmp))
    raw = SessionReplay(cfg, profile, ticks=dated_ticks("2026-12-03"), recorded=True).raw_config
    app, _ = config_from_raw(raw)
    factory = {k: v for k, v in (("http", http), ("environ", environ)) if v is not None}
    adapters = environment_testnet_adapters(app, tmp, **factory, **({} if verify_accounts else {"verify_accounts": False}))
    rules = live_paper_setup(profile_name)["session_kwargs"]
    session = TradingSession(app, execution_mode=ExecutionMode.VENUE_TESTNET, live_data=True, adapters=adapters, strategies=[], intent_journal=True, layer_risk_mode=rules["layer_risk_mode"],
                             execution_config=replace(rules["execution_config"], routing=route), plan_store=ParentPlanStore(plan_store_path or tmp / "plan_store.sqlite"),
                             dispatch_policy=rules["dispatch_policy"], hedge_policy=rules["hedge_policy"], maker_venues=(maker,), layer_route_mode=rules["layer_route_mode"],
                             book_gate_rule="valid_pair")      # step 7's N-venue gate, as the replay sets it from the profile (live_paper_setup refuses valid_pair for paper in this build: a gap, reported)
    session.drill_rules_applied = {"close_reservation": apply_close_reservation(session, cfg)}   # proof 5b open item (owner 4 Dec "fix these"): the candidate's rule; until then the three-venue drill left it off
    return app, session, adapters


class DrillV3(Drill):
    def refresh(self, venue: str):
        self.seq += 1
        ev = okx_public_book(self.inst, self.seq) if venue == "OKX" else public_book(venue, self.inst, self.seq)
        self.session.books[(venue, self.inst)].apply(ev)
        return self.session.books[(venue, self.inst)]

    def size(self, venue: str, price: Decimal) -> Decimal:
        if venue != "BINANCE" or price <= 0:
            return V3_SIZE[venue]
        return max(V3_SIZE[venue], (Decimal("5.5") / price / Decimal("0.01")).to_integral_value(rounding="ROUND_CEILING") * Decimal("0.01"))


def v3_package(drill, session, maker: str, hedge: str, below_ticks: int = 0):
    from crypto_stat_arb.models import Opportunity
    for venue in V3_VENUES:            # every session venue: the eligibility policy requires all three valid books unless the gate has hidden one (it has not run before this direct call)
        drill.refresh(venue)
    books, inst, now = session.books, drill.inst, drill.now()
    bid = Decimal(str(books[(maker, inst)].best_bid)) - below_ticks * TICK
    fingerprint = session.oms.eligibility_policy.evaluate(books, now).fingerprint if session.oms.eligibility_policy is not None else ""
    opportunity = Opportunity(opportunity_id=f"v3-{maker.lower()}-{hedge.lower()}-{below_ticks}-{int(time.time())}", strategy_id="v3_drill", instrument_id=inst, observed_ts_ns=now, buy_venue=maker,
                              sell_venue=hedge, eligibility_fingerprint=fingerprint, buy_price=bid, sell_price=Decimal(str(books[(hedge, inst)].best_bid)), quantity=drill.size(maker, bid),
                              gross_edge_bps=Decimal("10"), estimated_net_edge_bps=Decimal("2"), source_event_ids=tuple(books[(v, inst)].last_event_id for v in (maker, hedge)))
    plan = session.oms.execute(opportunity, books, maker_venue=maker)
    drill.drill_orders[maker] += [c.order_id for c in plan.children]
    return plan


def v3_drive(drill, session, plan, maker: str, hedge: str, seconds: float, stop, skip: tuple = ()) -> None:
    """`skip`: venues whose view book is NOT refreshed (proof 5b case 8: the hedge book ages from the quote on, as T6 does, so a real maker fill finds it stale)."""
    end = time.time() + seconds
    while time.time() < end:
        for venue in V3_VENUES:
            if venue not in skip:
                drill.refresh(venue)
        for child in list(plan.children):
            if child.order_role == "PRIMARY" and child.state in (OrderState.ACKNOWLEDGED, OrderState.PARTIAL, OrderState.SENT):
                status = session.router.query_order(child.venue, child.order_id, drill.now())
                if status is not None and status.state is not None:
                    session.oms._apply_venue_status(plan, child, status, drill.now())
        session.tick(drill.now())
        if stop():
            return
        time.sleep(0.5)


def step_v3_flat(out_dir: Path, profile_name: str) -> dict:
    """Close what an earlier V3 run's cleanup left open (reduce-only market orders, drill positions only), on all three venues, through the same three-venue session factory."""
    with tempfile.TemporaryDirectory() as tmp:
        app, session, adapters = build_three(Path(tmp), profile_name, "BYBIT", "BINANCE")
        drill = DrillV3(app, session, adapters)
        drill.drill_orders = {v: [] for v in adapters}
        before = venue_state(drill)
        flat = drill.flatten()
        drill.settle(2.0)
        return {"label": "TESTNET V3 flatten (reduce-only, drill leftovers); aggregates only", "before": before, "closed": {v: r["position_after"] for v, r in flat.items()}, "after": venue_state(drill)}


def step_v3(out_dir: Path, profile_name: str, keys: str, wait_s: float, pairs=None) -> dict:
    if keys != "env":
        raise SystemExit("V3 reads the testnet and OKX demo keys from the environment only (--keys env)")
    report: dict = {"label": "TESTNET three-venue drill (EMS and routing order step 12, owner 4 Dec): Bybit testnet, Binance futures testnet, OKX demo in ONE session per pair, operations.testnet_three_venues ON; "
                             "aggregates only, no order ids", "profile": profile_name, "fill_wait_s": wait_s, "pairs": {}}
    for maker, hedge in (pairs or V3_PAIRS):
        row: dict = {}
        with tempfile.TemporaryDirectory() as tmp:
            plan = None
            try:
                app, session, adapters = build_three(Path(tmp), profile_name, maker, hedge)
                row["start"] = {"venues": sorted(adapters), "three_venue_session_started": len(adapters) == 3}
                drill = DrillV3(app, session, adapters)
                drill.drill_orders = {v: [] for v in adapters}
                row["preflight"] = preflight(drill, session)
                wraps, budget = wrap_transports(adapters, max_submits=6)
                # (a) forced quote far from the touch, rested and cancelled
                q = v3_package(drill, session, maker, hedge, below_ticks=20)      # the arb package itself (pairing maker_taker), its maker leg 20 ticks below the bid
                drill.settle(2.0)
                rested = drill.snapshot(maker)["open_drill_orders"]
                for c in drill.live(q):
                    session.oms.withdraw_quote(c.order_id, drill.now(), "v3_drill_cancel", None)
                drill.settle(2.0)
                gone = drill.snapshot(maker)["open_drill_orders"]
                row["quote_and_cancel"] = {"rested_at_venue": rested, "open_after_cancel": gone, "plan_state": q.state.value, "close_reason": str(getattr(q, "close_reason", "") or "")[:160],
                                           "children": [f"{c.order_role}:{c.venue}:{c.state.value}" for c in q.children], "submits_so_far": budget["sent"],
                                           "result": "PASS" if rested == 1 and gone == 0 else "FAIL"}
                row["refusal_events"] = {k: n for k, n in __import__("collections").Counter(e["event_type"] for e in session.ledger.events).items()
                                         if any(w in k for w in ("REJECT", "REFUS", "HELD", "BLOCK", "GATE", "NOT_", "DENIED", "STALE"))}
                row["ledger_event_types"] = dict(__import__("collections").Counter(e["event_type"] for e in session.ledger.events))
                row["plan_state_reasons"] = [str(e.get("reason", ""))[:120] for e in session.ledger.events if e.get("parent_id") == q.parent_id and e["event_type"] == "PLAN_STATE_TRANSITION" and e.get("reason")]
                row["refusal_samples"] = [{k: str(v)[:120] for k, v in e.items() if k not in ("order_id", "client_order_id", "venue_order_id", "parent_id", "opportunity_id")}
                                          for e in session.ledger.events if any(w in e["event_type"] for w in ("REJECT", "REFUS", "HELD", "BLOCK", "GATE", "DENIED"))][:4]
                # (b) forced maker quote at the best bid; the hedge only after a real fill
                plan = v3_package(drill, session, maker, hedge)
                v3_drive(drill, session, plan, maker, hedge, wait_s, stop=lambda: maker_filled(plan))
                if not maker_filled(plan):
                    for c in drill.live(plan):
                        session.oms.withdraw_quote(c.order_id, drill.now(), "v3_drill_no_fill", None)
                    drill.settle(2.0)
                    row["hedge"] = {"result": "NOT RUN", "why": f"no real maker fill on {maker} within {wait_s:.0f} s (joined the best bid); no synthetic fill is used",
                                    "quote_cancelled": drill.snapshot(maker)["open_drill_orders"] == 0}
                else:
                    v3_drive(drill, session, plan, maker, hedge, 30.0, stop=lambda: plan.state.value == "CLOSED" and not drill.live(plan))
                    summary = plan_summary(session, plan)
                    after = venue_state(drill)
                    net = Decimal(after[maker]["position"]) + Decimal(after[hedge]["position"])
                    row["hedge"] = {"plan": summary, "hedge_venue": hedge, "venue_after": after,
                                    "result": "PASS" if Decimal(summary["hedge_filled"]) == Decimal(summary["maker_filled"]) > 0 and net == 0 and summary["live_children_left"] == 0 else "FAIL"}
                row["submits"] = dict(budget)
                row["route_not_mapped"] = sum(1 for e in session.ledger.events if str(e["event_type"]).startswith("ROUTE_NOT_MAPPED"))
                row["cleanup"] = cleanup(drill, session, plan)
            except BaseException as exc:                 # SystemExit from preflight included: reported, never hidden
                row.update(result="ERROR", error=f"{type(exc).__name__}: {str(exc)[:300]}")
        report["pairs"][f"{maker}->{hedge}"] = row
        (out_dir / "testnet_three_venue_drill.json").write_text(json.dumps(report, indent=1, default=str))
        after = (row.get("cleanup") or {}).get("after") or {}
        if any(after.get(v, {}).get("position", "0") != "0" or after.get(v, {}).get("open_orders", 0) for v in ("BYBIT", "BINANCE", "OKX")):
            report["stopped"] = f"after {maker}->{hedge}: not flat; the remaining pairs were not run"
            break
    (out_dir / "testnet_three_venue_drill.json").write_text(json.dumps(report, indent=1, default=str))
    return report



# User 7 Dec (item 1): the response fields kept from each venue's ORDER responses during the STP drill (status, the STP mode echoed, cancel / reject reasons). Allowlist only: no id, no price, no
# quantity, no raw response; a field name with "id" in it is never kept. Read at the transport's HTTP call, because the normalised events carry only native_status / stp_expired / reason.
STP_RESPONSE_FIELDS = {"BINANCE": ("status", "selfTradePreventionMode", "timeInForce", "code", "msg"),
                       "BYBIT": ("orderStatus", "smpType", "smpGroup", "rejectReason", "cancelType", "timeInForce", "retCode", "retMsg"),
                       "OKX": ("state", "stpMode", "cancelSource", "cancelSourceReason", "code", "msg", "sCode", "sMsg")}
STP_ORDER_PATHS = ("/fapi/v1/order", "/v5/order/", "/api/v5/trade/")


def _stp_venue_of(url: str) -> str | None:
    host = urlparse(url).hostname or ""
    return "BINANCE" if "binance" in host else "BYBIT" if "bybit" in host else "OKX" if "okx" in host else None


def stp_field_recorder(base_http, sink: dict):
    """User 7 Dec (item 1): an HTTP callable for the testnet adapters that forwards every request to `base_http` unchanged and, for an ORDER endpoint (STP_ORDER_PATHS), keeps only the allowlisted
    response fields of that venue (STP_RESPONSE_FIELDS) in sink[venue]: method, path (no query: it carries the signature), HTTP status, and each JSON object's allowlisted fields. Nothing else."""
    def call(method, url, headers, body, timeout):
        status, text = base_http(method, url, headers, body, timeout)
        venue, path = _stp_venue_of(url), urlparse(url).path
        if venue and any(path.startswith(x) for x in STP_ORDER_PATHS):
            keep = [k for k in STP_RESPONSE_FIELDS[venue] if "id" not in k.lower()]
            found: list[dict] = []

            def walk(node):
                if isinstance(node, dict):
                    row = {k: str(node[k])[:120] for k in keep if k in node and node[k] not in (None, "")}
                    if row:
                        found.append(row)
                    for value in node.values():
                        walk(value)
                elif isinstance(node, list):
                    for value in node:
                        walk(value)
            try:
                walk(json.loads(text))
            except ValueError:
                found.append({"unparsed_response": True})
            sink.setdefault(venue, []).append({"method": method, "path": path, "http_status": status, "fields": found})
        return status, text
    return call


def _venue_transport(adapter):
    """The venue transport under the adapter's credential wrapper (credentials.CredentialedTestnetTransport.transport), where build_testnet_adapters sets stp_by_purpose."""
    return getattr(adapter.transport, "transport", adapter.transport)


def stp_size(venue: str, price: Decimal) -> Decimal:
    """User 7 Dec (item 1): the smallest valid order size per venue. Bybit 0.1 SOL (qtyStep and minimum); OKX 0.01 (lotSz = minSz, ctVal 1: the 3 Dec recording's OKX units); Binance the smallest
    0.01 multiple with price x qty >= 5 USDT (the minimum notional, contract master 6 Dec; the order's own limit price is what Binance checks)."""
    if venue == "BYBIT":
        return Decimal("0.1")
    if venue == "OKX":
        return Decimal("0.01")
    return max(Decimal("0.01"), (Decimal("5") / price / Decimal("0.01")).to_integral_value(rounding="ROUND_CEILING") * Decimal("0.01"))


OKX_DRY_UNITS = {"ctVal": "1", "lotSz": "0.01", "minSz": "0.01", "tickSz": "0.01"}     # the 3 Dec three-venue recording's OKX units (rec3v_sg_summary.json okx_units); STP dry start only


def step_stp_dry(out_dir: Path, profile_name: str, extra_overrides: tuple) -> dict:
    """User 7 Dec (item 1): the STP drill's start with NO key and NO request. The session is built exactly as the real drill builds it (build_three: the profile + the V3 overrides + `extra_overrides`,
    the testnet adapter factory, TradingSession in VENUE_TESTNET, so the session's send check runs), but with placeholder key values (never real ones, never written), an HTTP callable that counts
    and refuses every request, and no account check. Reports what each venue's order would carry per purpose. Controls: the profile without the overrides (no STP field), and v1_22 (still refused)."""
    from crypto_stat_arb.ems.intent import PURPOSE_REDUCES_RISK
    from crypto_stat_arb.testnet import TESTNET_KEY_ENV
    from crypto_stat_arb.testnet import OKX_DEMO_REST_HOSTS, urllib_http
    calls = {"n": 0, "public": 0}
    okx_rules: list = []
    okx_source: dict = {}

    def refuse_http(method, url, headers, body, timeout):
        # One exception, read-only and keyless: the adapter factory's OKX demo PUBLIC instruments read (ctVal, lotSz, minSz; GET, no key header). Everything else is refused and counted.
        u = urlparse(url)
        if method == "GET" and u.hostname in OKX_DEMO_REST_HOSTS and u.path == "/api/v5/public/instruments" and body is None and not any("KEY" in h.upper() or "SIGN" in h.upper() for h in headers):
            calls["public"] += 1
            try:
                status, text = urllib_http(method, url, headers, body, timeout)
                okx_source["source"] = "READ from the OKX demo public instruments"
            except ConnectionError as exc:      # www.okx.com times out from the Mac (7 Dec; my.okx.com answers): the dry start builds on the 3 Dec recording's OKX units, labelled CANNED
                inst = (urlparse(url).query.split("instId=") + [""])[1].split("&")[0]
                status, text = 200, json.dumps({"code": "0", "data": [{"instId": inst, **OKX_DRY_UNITS}]})
                okx_source["source"] = f"CANNED (the demo host was not reachable: {str(exc)[:80]}); the 3 Dec recording's OKX units; dry start only, the real run reads the venue"
            try:
                okx_rules.extend({k: r.get(k) for k in ("instId", "ctVal", "lotSz", "minSz", "tickSz")} for r in json.loads(text).get("data") or [])
            except ValueError:
                pass
            return status, text
        calls["n"] += 1
        raise ConnectionError("STP dry start: no request is sent")
    placeholder = {name: "placeholder-not-a-key" for names in TESTNET_KEY_ENV.values() for name in names}
    report: dict = {"label": "TESTNET STP drill DRY START (user 7 Dec, item 1): no key, no order; placeholder key values, every request refused except the factory's keyless OKX demo "
                             "public instruments read; no account check",
                    "cases": {}}
    cases = (("profile_with_overrides", profile_name, tuple(extra_overrides)), ("control_profile_without_overrides", profile_name, ()),
             ("control_v1_22", "perp_perp_maker_taker_v1_22", ()))
    for name, prof, extra in cases:
        row: dict = {"profile": prof, "extra_overrides": list(extra)}
        before = calls["n"]
        with tempfile.TemporaryDirectory() as tmp:
            try:
                app, session, adapters = build_three(Path(tmp), prof, "BYBIT", "BINANCE", extra_overrides=extra, http=refuse_http, environ=placeholder, verify_accounts=False)
                row.update(built=True, origin=str(app.origin), execution_mode=session.execution_mode.value, sor_stp=(getattr(app, "sor", None) or {}).get("stp", "ABSENT"),
                           venues=sorted(adapters),
                           stp_by_purpose={v: getattr(_venue_transport(a), "stp_by_purpose", None) for v, a in adapters.items()},
                           field_by_purpose={v: {p: _venue_transport(a)._stp_fields({"purpose": p}, "PERP") for p in sorted(PURPOSE_REDUCES_RISK)} for v, a in adapters.items()})
            except BaseException as exc:
                row.update(built=False, refused=f"{type(exc).__name__}: {str(exc)[:400]}")
        row["http_requests_attempted"] = calls["n"] - before
        report["cases"][name] = row
    report["http_requests_attempted"] = calls["n"]
    report["public_okx_instrument_reads"] = calls["public"]
    report["okx_demo_instrument_rules"] = okx_rules[:1]
    report["okx_instrument_rules_source"] = okx_source.get("source", "not requested")
    report["orders_sent"] = 0
    main_row = report["cases"]["profile_with_overrides"]
    report["checks"] = {
        "override_accepted_session_built_in_testnet_mode": bool(main_row.get("built")) and main_row.get("execution_mode") == ExecutionMode.VENUE_TESTNET.value,
        "origin_is_the_profile_name": main_row.get("origin") == f"profile:{profile_name}",
        "stp_on_every_transport": bool(main_row.get("built")) and all(v is not None for v in main_row.get("stp_by_purpose", {}).values()),
        "without_override_no_stp_field": report["cases"]["control_profile_without_overrides"].get("built") is True
            and all(v is None for v in report["cases"]["control_profile_without_overrides"].get("stp_by_purpose", {}).values()),
        "v1_22_still_refused": report["cases"]["control_v1_22"].get("built") is False and "is TEST" in str(report["cases"]["control_v1_22"].get("refused", "")),
        "no_request_sent": calls["n"] == 0}
    report["result"] = "PASS" if all(report["checks"].values()) else "FAIL"
    (out_dir / "testnet_stp_dry_start.json").write_text(json.dumps(report, indent=1, default=str))
    return report


def stp_case_result(maker_resting_before: int, maker_resting_after: int, taker_events: list, position_changed: bool) -> tuple[str, str]:
    """Step 10 (7 Dec; the label bug of the 7 Dec Tokyo drill, DECISIONS.md finding 2): the result of one STP case and why. A case is only exercised when our post-only bid was resting
    alone before the IOC; a maker the venue rejected (e.g. -5022, it would have crossed) or that was gone is NOT RUN, never SELF_TRADED. SELF_TRADED needs a fill: the IOC filled, our bid
    is gone and the position did not move (the two legs met each other). PREVENTED: the IOC did not fill and our bid still rests. Anything else is UNCLEAR."""
    filled = "FILLED" in taker_events or "PARTIALLY_FILLED" in taker_events
    if maker_resting_before != 1:
        return "NOT RUN", "our post-only bid was not resting before the IOC (rejected by the venue or already gone): no self-trade case"
    if not filled and maker_resting_after == 1 and not position_changed:
        return "PREVENTED", "the IOC met only our own bid and did not trade; the bid still rests"
    if filled and maker_resting_after == 0 and not position_changed:
        return "SELF_TRADED", "the IOC filled, our bid is gone and the position did not move: the two orders traded with each other"
    return "UNCLEAR", "neither rule matched (e.g. a fill against another order, or our bid cancelled without a fill)"


def step_stp(out_dir: Path, profile_name: str, keys: str, *, extra_overrides: tuple = (), plan_store: Path | None = None,
             attempts: int = 1, wait_s: float = 0.0) -> dict:
    """SOR AND DESK ORDER part 9 (owner 5 Dec: "Yes, use the keys"): ONE three-venue testnet session from the testnet factory (build_three: operations.testnet_three_venues ON; the profile's
    sor.stp reaches each transport as stp_by_purpose), then ONE self-trade-prevention case per venue: a post-only BUY one tick inside the spread (alone at the best bid), then an IOC SELL at that
    price for that quantity, both with purpose "entry" (new risk: the venue's cancel-TAKER mode; Binance USD-M carries the field on the IOC only, GTX is sent without it). PREVENTED = the IOC did
    not fill and our resting bid is still open (without STP the two would have traded with each other). Flat start (preflight) and flat end (cancel, reduce-only flatten). Aggregates only."""
    if keys != "env":
        raise SystemExit("STP reads the testnet and OKX demo keys from the environment only (--keys env)")
    import uuid
    report: dict = {"label": "TESTNET self-trade prevention + three-venue session start (SOR AND DESK ORDER part 9, owner 5 Dec); Bybit testnet, Binance futures testnet, OKX demo; "
                             "aggregates only, no order ids", "profile": profile_name, "venues": {}}
    from crypto_stat_arb.testnet import urllib_http
    returned: dict = {}                    # user 7 Dec (item 1): allowlisted order-response fields per venue (stp_field_recorder)
    report.update(extra_overrides=list(extra_overrides), plan_store=str(plan_store) if plan_store else "temporary (deleted at the end)",
                  account_events="NOT CAPTURED: sor.private_account_events is not in the override given (user 7 Dec: v1_20 + sor.stp only)")
    with tempfile.TemporaryDirectory() as tmp:
        try:
            app, session, adapters = build_three(Path(tmp), profile_name, "BYBIT", "BINANCE", plan_store_path=plan_store, extra_overrides=tuple(extra_overrides),
                                                 http=stp_field_recorder(urllib_http, returned))
            report["start"] = {"venues": sorted(adapters), "three_venue_session_started": len(adapters) == 3, "origin": str(app.origin),
                               "stp_by_purpose_on_transport": {v: getattr(_venue_transport(a), "stp_by_purpose", None) is not None for v, a in adapters.items()}}   # 7 Dec: under the credential wrapper (read a.transport before: always False)
            drill = DrillV3(app, session, adapters)
            drill.drill_orders = {v: [] for v in adapters}
            report["preflight"] = preflight(drill, session)
        except BaseException as exc:
            report.update(result="ERROR", error=f"{type(exc).__name__}: {str(exc)[:300]}")
            (out_dir / "testnet_stp_drill.json").write_text(json.dumps(report, indent=1, default=str))
            return report

        def oid(venue: str, tag: str) -> str:
            drill.n += 1
            return str(uuid.uuid4()) if venue == "OKX" else f"drill-stp-{tag}-{drill.n}-{int(time.time())}"

        report["stp_attempts"], report["stp_wait_s"] = attempts, wait_s        # Step 10 (7 Dec): testnet books are often one tick wide; each venue may wait for two ticks and retry a NOT RUN
        for venue in V3_VENUES:
          tries: list = []
          for attempt in range(max(1, int(attempts))):
            row: dict = {"attempt": attempt + 1}
            try:
                deadline = time.time() + float(wait_s)
                while True:
                    for v in V3_VENUES:
                        drill.refresh(v)
                    book = session.books[(venue, drill.inst)]
                    bid, ask = Decimal(str(book.best_bid)), Decimal(str(book.best_ask))
                    if ask - bid >= 2 * TICK or time.time() >= deadline:
                        break
                    time.sleep(2.0)
                row["spread_ticks"] = int((ask - bid) / TICK)
                if ask - bid < 2 * TICK:
                    row.update(result="NOT RUN", why="spread is one tick: our bid cannot be alone at the best price")
                    tries.append(row)
                    continue
                price = bid + TICK
                qty = stp_size(venue, price)                 # user 7 Dec: the smallest valid size (was drill.size: the V3 sizes)
                pos0 = Decimal(drill.snapshot(venue)["position"])
                seen = len(returned.get(venue, []))
                maker = oid(venue, "mk")
                drill.drill_orders[venue].append(maker)
                mk = drill.adapters[venue].transport({"action": "SUBMIT", "order_id": maker, "instrument_id": drill.inst, "side": "BUY", "order_type": "LIMIT", "time_in_force": "GTC",
                                                      "quantity": str(qty), "price": str(price), "reduce_only": False, "post_only": True, "purpose": "entry"})
                row["maker_events"] = [n.get("event_type") for n in mk]
                drill.settle(1.0)
                row["maker_resting_before"] = drill.snapshot(venue)["open_drill_orders"]
                taker = oid(venue, "tk")
                drill.drill_orders[venue].append(taker)
                tk = drill.adapters[venue].transport({"action": "SUBMIT", "order_id": taker, "instrument_id": drill.inst, "side": "SELL", "order_type": "LIMIT", "time_in_force": "IOC",
                                                      "quantity": str(qty), "price": str(price), "reduce_only": False, "post_only": False, "purpose": "entry"})
                row["taker_events"] = [n.get("event_type") for n in tk]
                row["taker_reasons"] = [str(n.get("reason", ""))[:100] for n in tk if n.get("reason")]
                drill.settle(1.5)
                snap = drill.snapshot(venue)
                row.update(maker_resting_after=snap["open_drill_orders"], position_change=str(Decimal(snap["position"]) - pos0), quantity=str(qty))
                row["result"], row["why"] = stp_case_result(row["maker_resting_before"], snap["open_drill_orders"], row["taker_events"], Decimal(snap["position"]) != pos0)
                drill.adapters[venue].transport({"action": "CANCEL", "order_id": maker, "instrument_id": drill.inst})
                drill.settle(1.0)
                row["stp_fields_returned"] = returned.get(venue, [])[seen:]      # the venue's own order-response fields for this case (allowlist, no ids)
                row["stp_expired_events"] = sum(1 for n in [*mk, *tk] if n.get("stp_expired") or "self_trade_expired" in str(n.get("reason", "")))
            except BaseException as exc:
                row.update(result="ERROR", error=f"{type(exc).__name__}: {str(exc)[:300]}")
            tries.append(row)
            if row.get("result") != "NOT RUN":
                break
          report["venues"][venue] = {**tries[-1], "attempts": len(tries), "earlier_attempts": [{k: t.get(k) for k in ("attempt", "result", "why", "spread_ticks", "maker_events")} for t in tries[:-1]]}
          (out_dir / "testnet_stp_drill.json").write_text(json.dumps(report, indent=1, default=str))
        report["cleanup"] = drill.flatten()
        report["end"] = venue_state(drill)
    (out_dir / "testnet_stp_drill.json").write_text(json.dumps(report, indent=1, default=str))
    return report

# Proof 5b (client proof order, owner 4 Dec: "yes, go ahead with your recommendations", "start it here"): forced cases, one each, on all three venues. Each venue is the maker once and the hedge once.
# Plan and pass rules, written before any run: out/integration/client_proof/proof_5b/PROOF_5B_PLAN.md. Aggregates only; no order ids, no raw responses in the report.
P5B_PAIRS = (("BYBIT", "BINANCE"), ("BINANCE", "OKX"), ("OKX", "BYBIT"))
P5B_STATE = "p5b_child_state.json"
P5B_COD_WINDOW_S = 10.0          # cancel on disconnect: the shortest window all three venues document (OKX 10-120 s ASSUMED, Bybit 3-300 s, Binance any ms)


P5B_UNWIND_MAKER_FIRST = False          # REMAINING ORDER 4 Dec, Part 1.4: --unwind-maker-first turns residual_policy.unwind_maker_venue_first ON in the drill's session (drill override)


def _p5b_session(tmp: Path, profile_name: str, maker: str, hedge: str, max_submits: int = 20):
    app, session, adapters = build_three(tmp, profile_name, maker, hedge)
    if P5B_UNWIND_MAKER_FIRST:
        session.oms.residual_policy = __import__("dataclasses").replace(session.oms.residual_policy, unwind_maker_venue_first=True)
        session.drill_rules_applied = {**dict(getattr(session, "drill_rules_applied", {}) or {}), "unwind_maker_venue_first": True}
    drill = DrillV3(app, session, adapters)
    drill.drill_orders = {v: [] for v in adapters}
    wraps, budget = wrap_transports(adapters, max_submits=max_submits)
    return drill, session, adapters, wraps, budget


def _p5b_sync(drill, session, plan) -> None:
    """Ask the venue for each resting child (the venue may have ended it on its own, e.g. cancel on disconnect) and apply the answer, as the live session's query path does."""
    for child in list(plan.children):
        if child.state in (OrderState.ACKNOWLEDGED, OrderState.PARTIAL, OrderState.SENT):
            status = session.router.query_order(child.venue, child.order_id, drill.now())
            if status is not None and status.state is not None:
                session.oms._apply_venue_status(plan, child, status, drill.now())


def _p5b_quiet(drill, session, plan, venue: str) -> int:
    for c in drill.live(plan):
        session.oms.withdraw_quote(c.order_id, drill.now(), "p5b_drill_cancel", None)
    drill.settle(2.0)
    return drill.snapshot(venue)["open_drill_orders"]


def _p5b_cleanup(drill, session, plan) -> dict:
    """The drill's cleanup for a proof 5b case; a cleanup that fails is RECORDED (the row is still written) and counts as not flat, so the chain stops."""
    try:
        return cleanup(drill, session, plan)
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {str(exc)[:200]}", "after": None}


def _p5b_flat(row: dict) -> bool:
    after = (row.get("cleanup") or {}).get("after") or {}
    return bool(after) and all(after.get(v, {}).get("position", "0") == "0" and not after.get(v, {}).get("open_orders", 0) for v in V3_VENUES)


def p5b_basic(profile_name: str, maker: str, hedge: str) -> dict:
    """Cases 1 place, 2 cancel, 4 rate limit, 5 cancel on disconnect, 3 kill switch (last: it ends the session), all on `maker`, no fill needed."""
    row: dict = {}
    with tempfile.TemporaryDirectory() as tmp:
        drill = session = plan = None
        try:
            drill, session, adapters, wraps, budget = _p5b_session(Path(tmp), profile_name, maker, hedge)
            row["preflight"] = preflight(drill, session)
            inst = drill.inst
            # 1 place, 2 cancel
            q = v3_package(drill, session, maker, hedge, below_ticks=20)
            drill.settle(2.0)
            rested = drill.snapshot(maker)["open_drill_orders"]
            gone = _p5b_quiet(drill, session, q, maker)
            row["place"] = {"rested_at_venue": rested, "result": "PASS" if rested == 1 else "FAIL"}
            row["cancel"] = {"open_after_cancel": gone, "plan_state": q.state.value, "result": "PASS" if rested == 1 and gone == 0 else "FAIL"}
            # 4 rate limit: the router's OWN scoped buckets for this venue charged to their limit (drill override, no request sent); the next quote must not reach the venue
            limiter = session.oms.router.scoped_limits
            if limiter is None:
                row["rate_limit"] = {"result": "BLOCKED", "why": "this session has no scoped rate limiter (router.scoped_limits None): nothing to force"}
            else:
                now = drill.now()
                product = session.oms.router._product(maker, inst, now)
                touched = limiter._touched(maker, product, "SUBMIT")
                for bucket, _cost in touched:
                    bucket._expire(now)
                    bucket.charge(now, max(0, bucket.limit - bucket.used))
                sent_before, trace_before = budget["sent"], len(session.oms.router.trace)
                p = v3_package(drill, session, maker, hedge, below_ticks=20)
                drill.settle(1.0)
                limited = [r.get("record_type") for r in session.oms.router.trace[trace_before:] if "RATE_LIMIT" in str(r.get("record_type", ""))]
                sent = budget["sent"] - sent_before
                open_now = drill.snapshot(maker)["open_drill_orders"]
                for bucket, _cost in touched:                         # restored by the drill (recorded), so the later cases start with the real windows
                    bucket._spent.clear()
                    bucket.used = 0
                left = _p5b_quiet(drill, session, p, maker)
                row["rate_limit"] = {"override": f"router scoped buckets for {maker} SUBMIT charged to their limit (no request sent), then cleared", "buckets": len(touched),
                                     "limiter_records": dict(__import__("collections").Counter(limited)), "submits_to_venue": sent, "venue_open": open_now, "plan_state": p.state.value,
                                     "open_after": left, "result": "PASS" if touched and sent == 0 and open_now == 0 and limited else ("BLOCKED" if not touched else "FAIL")}
            # 5 cancel on disconnect: armed with a quote resting, never re-armed: the VENUE must cancel it within the window (+5 s)
            q = v3_package(drill, session, maker, hedge, below_ticks=20)
            drill.settle(2.0)
            rested = drill.snapshot(maker)["open_drill_orders"]
            cod: dict = {"window_s": P5B_COD_WINDOW_S, "rested_at_venue": rested}
            try:
                armed = adapters[maker].arm_cancel_on_disconnect(inst, P5B_COD_WINDOW_S)
                cod["armed"] = {k: v for k, v in armed.items() if k in ("scope", "label", "venue_countdown_ms")}
                t0, cancelled_after = time.time(), None
                while time.time() - t0 < P5B_COD_WINDOW_S + 10:
                    time.sleep(1.0)
                    if drill.snapshot(maker)["open_drill_orders"] == 0:
                        cancelled_after = round(time.time() - t0, 1)
                        break
                cod["venue_cancelled_after_s"] = cancelled_after
                _p5b_sync(drill, session, q)
                cod["oms_state_after_query"] = [c.state.value for c in q.children if c.order_role == "PRIMARY"]
                if maker == "BYBIT":
                    cod["result"] = "PASS" if cancelled_after is not None and cancelled_after <= P5B_COD_WINDOW_S + 5 else "NOT PROVEN"
                    cod["note"] = "Bybit DCP triggers on a private-websocket disconnect with the dcp topic subscribed; this build does not subscribe it"
                else:
                    cod["result"] = "PASS" if rested == 1 and cancelled_after is not None and cancelled_after <= P5B_COD_WINDOW_S + 5 else "FAIL"
            except Exception as exc:                                   # the venue refused the feature itself: BLOCKED with its reason
                cod.update(result="BLOCKED", why=f"{type(exc).__name__}: {str(exc)[:200]}")
            finally:
                if maker in ("BINANCE", "OKX"):
                    try:
                        adapters[maker].arm_cancel_on_disconnect(inst, 0)        # 0 stops the countdown
                        cod["disarmed"] = True
                    except Exception as exc:
                        cod["disarm_error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
            cod["open_after"] = _p5b_quiet(drill, session, q, maker)
            row["cancel_on_disconnect"] = cod
            # 3 kill switch: a quote resting, the OMS kill switch (operator), the venue must show it gone and the next package must not be sent
            q = v3_package(drill, session, maker, hedge, below_ticks=20)
            drill.settle(2.0)
            rested = drill.snapshot(maker)["open_drill_orders"]
            snap = session.oms.activate_kill_switch(reason="p5b_drill_kill_switch", now_ns=drill.now(), operator_id="p5b-drill", keep_risk_reducing=True)
            drill.settle(2.0)
            _p5b_sync(drill, session, q)
            gone = drill.snapshot(maker)["open_drill_orders"]
            sent_before = budget["sent"]
            p = v3_package(drill, session, maker, hedge, below_ticks=20)
            drill.settle(1.0)
            sent = budget["sent"] - sent_before
            row["kill_switch"] = {"rested_at_venue": rested, "open_after_kill": gone, "kill_switch_on": bool(session.oms.risk.kill_switch), "next_package_submits": sent,
                                  "next_plan_state": p.state.value, "snapshot_keys": sorted(snap)[:8],
                                  "result": "PASS" if rested == 1 and gone == 0 and bool(session.oms.risk.kill_switch) and sent == 0 else "FAIL"}
            row["submits"] = dict(budget)
        except BaseException as exc:
            row.update(result="ERROR", error=f"{type(exc).__name__}: {str(exc)[:300]}")
        finally:
            if drill is not None:
                row["cleanup"] = _p5b_cleanup(drill, session, None)
    return row


def unwind_rule_checks(summary: dict, maker: str, close_reservation: bool) -> dict:
    """Proof 5b open item (owner 4 Dec "fix these"): the candidate's close_reservation rule on a case's unwinds. In cases 7 and 8 the hedge never fills, so only the maker venue holds a position: with
    the rule on, an unwind on the maker venue is reduce-only and one on the flat hedge venue is not (with it off, every unwind is reduce-only). No venue may refuse an unwind as reduce_only_reject.
    `closed_on`: the venues whose unwind filled (a fill on the hedge venue is a late hedge: the pair is left open on both venues, net zero, for the strategy's pair close)."""
    unwinds = summary.get("unwind_children", [])
    expected = (lambda u: u["venue"] == maker) if close_reservation else (lambda u: True)
    return {"close_reservation_applied": bool(close_reservation),
            "reduce_only_follows_the_position": bool(unwinds) and Decimal(summary["hedge_filled"]) == 0 and all(u["reduce_only"] == expected(u) for u in unwinds),
            "no_reduce_only_refusal": not any(r.get("label") == "reduce_only_reject" for r in summary["reject_records"]),
            "closed_on": sorted({u["venue"] for u in unwinds if Decimal(u["filled"]) > 0})}


P5B_HOLD_AGE_NS = 1_000_000


def case8_result(checks: dict, rule: dict) -> str:
    """Case 8 verdict. The hedge NOT held = the forcing did not apply (NOT RUN, not FAIL: nothing was tested). Rule on (the candidate): the residual may close on either venue; net 0, no ghost,
    flags by the rule, no reduce_only_reject. Rule off: closed on the maker venue, net 0, no ghost."""
    if not checks["hedge_held"]:
        return "NOT RUN"
    if rule["close_reservation_applied"]:
        ok = checks["net_zero_without_cleanup"] and checks["no_ghost_child"] and rule["reduce_only_follows_the_position"] and rule["no_reduce_only_refusal"]
    else:
        ok = checks["closed_on_the_maker_venue"] and checks["net_zero_without_cleanup"] and checks["no_ghost_child"]
    return "PASS" if ok else "FAIL"


def p5b_fill(profile_name: str, maker: str, hedge: str, wait_s: float, *, mode: str) -> dict:
    """mode "hedge_ioc_retry": cases 6 + 7 on `hedge`: a real maker fill on `maker`; the FIRST hedge IOC on `hedge` is sent with its price replaced by half (sell) or double (buy) the touch, outside the
    venue's band, so the VENUE rejects it; then the OMS's own retry or unwind follows. mode "residual_unwind": case 8 on `maker`: hedge held (max_book_age_ns 2 s, the hedge book never refreshed after
    the quote): the residual must be closed on the maker venue by the session's own residual clock / breaker / unwind path. mode "ioc_retry" (case 7b): the first hedge IOC priced on the passive
    side of the touch, inside the band: the venue accepts it, it ends unfilled (retryable), and the OMS's own retry must hedge it. A real fill only; none within wait_s: NOT RUN."""
    row: dict = {"mode": mode}
    with tempfile.TemporaryDirectory() as tmp:
        drill = session = plan = None
        wraps = {}
        try:
            drill, session, adapters, wraps, budget = _p5b_session(Path(tmp), profile_name, maker, hedge)
            row["rules"] = dict(getattr(session, "drill_rules_applied", {}))
            row["preflight"] = preflight(drill, session)
            inst = drill.inst
            mutated = {"n": 0}
            if mode == "hedge_ioc_retry":
                def outside_band(request):
                    if mutated["n"] == 0 and request.get("time_in_force") == "IOC":
                        mutated["n"] += 1
                        touch = Decimal(str(drill.session.books[(hedge, inst)].best_bid))
                        price = touch / 2 if str(request.get("side")).upper().endswith("SELL") else touch * 2
                        return {**request, "price": str(price.quantize(TICK))}
                    return request
                wraps[hedge].mutate = outside_band
                wraps[hedge].armed = True
                row["override"] = f"the first hedge IOC on {hedge} priced outside the venue band at the drill transport"
            elif mode == "ioc_retry":
                # Case 7b (rerun 4 Dec): a reject the table PERMITS a retry for. The first hedge IOC is priced 2 ticks on the passive side of the touch (a sell above the best ask, a buy below the
                # best bid): inside the band, so the venue accepts it, and it ends unfilled (the engine's ioc_expired_unfilled, label ioc_unfilled, retryable). The retry is the OMS's own, unmutated.
                def passive_inside_band(request):
                    if mutated["n"] == 0 and request.get("time_in_force") == "IOC":
                        mutated["n"] += 1
                        book = drill.session.books[(hedge, inst)]
                        sell = str(request.get("side")).upper().endswith("SELL")
                        price = Decimal(str(book.best_ask)) + 2 * TICK if sell else Decimal(str(book.best_bid)) - 2 * TICK
                        return {**request, "price": str(price.quantize(TICK))}
                    return request
                wraps[hedge].mutate = passive_inside_band
                wraps[hedge].armed = True
                row["override"] = f"the first hedge IOC on {hedge} priced 2 ticks on the passive side of the touch (inside the band, not marketable) at the drill transport"
            else:
                # rerun 2 (4 Dec): at 2 s a maker fill seen within 2 s of the quote found the hedge book still fresh, so the hedge was sent (Binance and OKX makers); 1 ms makes any real fill find it stale
                session.oms.hedge_policy = __import__("dataclasses").replace(session.oms.hedge_policy, max_book_age_ns=P5B_HOLD_AGE_NS)
                row["override"] = f"hedge_policy.max_book_age_ns {P5B_HOLD_AGE_NS / 1e6:g} ms (drill only); the {hedge} book is not refreshed after the quote is placed"
            plan = v3_package(drill, session, maker, hedge)                      # joins the best bid: a real seller can fill it
            hold = (hedge,) if mode == "residual_unwind" else ()                 # case 8: the hedge book is not refreshed from the quote on (run 1 refreshed it, so the hedge was never held)
            v3_drive(drill, session, plan, maker, hedge, wait_s, stop=lambda: maker_filled(plan), skip=hold)
            if not maker_filled(plan):
                row.update(result="NOT RUN", why=f"no real maker fill on {maker} within {wait_s:.0f} s (joined the best bid); no synthetic fill is used",
                           open_after=_p5b_quiet(drill, session, plan, maker))
                return row
            if mode in ("hedge_ioc_retry", "ioc_retry"):
                v3_drive(drill, session, plan, maker, hedge, 45.0, stop=lambda: plan.state.value == "CLOSED" and not drill.live(plan))
            else:
                end = time.time() + 60.0
                while time.time() < end and not (plan.state.value == "CLOSED" and not drill.live(plan)):
                    drill.refresh(maker)                                         # the maker book only: the hedge book ages past 2 s
                    _p5b_sync(drill, session, plan)
                    if getattr(session, "breaker", None) is not None:
                        for mon in session.breaker.connectivity.values():
                            mon.record_heartbeat(drill.now() / 1e9)
                    session.tick(drill.now())
                    time.sleep(0.5)
            for w in wraps.values():
                w.armed = False
            summary = plan_summary(session, plan)
            after = venue_state(drill)
            row.update(plan=summary, hedge_prices_mutated=mutated["n"], venue_before_cleanup=after, submits=dict(budget),
                       oms_kill_switch=bool(session.oms.risk.kill_switch), unwind_alarms=len(session.oms.unwind_exhausted_alarms))
            net = Decimal(after["net"])
            ghosts = summary["live_children_left"] == 0 and all(after[v]["open_orders"] == 0 for v in V3_VENUES)
            if mode == "hedge_ioc_retry":
                first = summary["reject_records"][0] if summary["reject_records"] else {}
                row["checks"] = {"venue_rejected_the_first_hedge": mutated["n"] == 1 and bool(summary["hedge_states"]) and summary["hedge_states"][0] == "REJECTED",
                                 "classified_by_code_table": bool(first) and first.get("label") not in (None, "unclassified", "UNCLASSIFIED"),
                                 "retry_only_if_permitted": (summary["hedge_children"] > 1) == bool(first.get("retry_permitted")) if first else False,
                                 "hedged_on_this_venue": Decimal(summary["hedge_filled"]) == Decimal(summary["maker_filled"]) > 0,
                                 "no_ghost_child": ghosts, "net_zero_without_cleanup": net == 0, "within_budget": budget["refused"] == 0}
                row["hedge_result"] = "PASS" if row["checks"]["hedged_on_this_venue"] and ghosts and net == 0 else "FAIL"
                ioc_ok = all(row["checks"][k] for k in ("venue_rejected_the_first_hedge", "classified_by_code_table", "retry_only_if_permitted", "no_ghost_child", "net_zero_without_cleanup", "within_budget"))
                if first and not first.get("retry_permitted"):                 # no retry: the residual is unwound, under the candidate's close_reservation rule
                    row["close_rule"] = unwind_rule_checks(summary, maker, bool(session.oms.close_reservation))
                    ioc_ok = ioc_ok and row["close_rule"]["reduce_only_follows_the_position"] and row["close_rule"]["no_reduce_only_refusal"]
                row["ioc_retry_result"] = "PASS" if ioc_ok else "FAIL"
            elif mode == "ioc_retry":
                first = summary["reject_records"][0] if summary["reject_records"] else {}
                row["checks"] = {"first_hedge_ended_unfilled": mutated["n"] == 1 and first.get("label") == "ioc_unfilled",
                                 "table_permits_a_retry": first.get("retry_permitted") is True,
                                 "retry_sent": summary["hedge_children"] >= 2,
                                 "retry_hedged_on_this_venue": Decimal(summary["hedge_filled"]) == Decimal(summary["maker_filled"]) > 0,
                                 "no_unwind_needed": not summary["other_children"],
                                 "no_ghost_child": ghosts, "net_zero_without_cleanup": net == 0, "within_budget": budget["refused"] == 0}
                row["result"] = "PASS" if all(row["checks"].values()) else "FAIL"
            else:
                unwinds = [c for c in summary["other_children"] if c.split(":")[1] == maker]
                row["checks"] = {"hedge_held": not row["plan"]["hedge_children"] or "hedge_book_stale" in json.dumps([e.get("reason") for e in session.ledger.events if e.get("parent_id") == plan.parent_id], default=str),
                                 "closed_on_the_maker_venue": bool(unwinds), "net_zero_without_cleanup": net == 0, "no_ghost_child": ghosts}
                row["close_rule"] = rule = unwind_rule_checks(summary, maker, bool(session.oms.close_reservation))
                row["result"] = case8_result(row["checks"], rule)
                if row["result"] == "NOT RUN":
                    row["why"] = "the forcing did not apply: the hedge was sent (the hedge book was still fresh at the fill), so no residual unwind was exercised"
            if P5B_UNWIND_MAKER_FIRST and mode in ("hedge_ioc_retry", "residual_unwind"):     # Part 1.4 pass rule (written before the run): the residual closes on the maker venue, no unwind to the hedge venue
                alarms = [e for e in session.ledger.events if e.get("event_type") == "UNWIND_ON_FLAT_VENUE_ALARM" and e.get("parent_id") == plan.parent_id]
                uw = summary["unwind_children"]
                mf = {"no_unwind_on_the_hedge_venue": all(u["venue"] != hedge for u in uw), "closed_on_the_maker_venue": any(u["venue"] == maker and Decimal(u["filled"]) > 0 for u in uw),
                      "no_flat_venue_alarm": not alarms, "net_zero_without_cleanup": net == 0, "no_ghost_child": ghosts}
                row["maker_first"] = {"checks": mf, "alarm_why": [str(a.get("why"))[:160] for a in alarms]}
                row["maker_first_result"] = ("NOT RUN" if not uw and not alarms else "PASS" if all(mf.values()) else "FAIL")   # no unwind at all (hedged, or the forcing did not apply): nothing to judge
        except BaseException as exc:
            row.update(result="ERROR", error=f"{type(exc).__name__}: {str(exc)[:300]}")
        finally:
            for w in wraps.values():
                w.armed = False
            if drill is not None:
                row["cleanup"] = _p5b_cleanup(drill, session, plan)
    return row


def p5b_child(store_dir: Path, profile_name: str, maker: str, hedge: str) -> None:
    """Case 9 child: one arb package whose maker quote rests on `maker` (20 ticks below the bid), its plan in the plan store; then SIGKILL: no cleanup, the quote stays at the venue."""
    import os
    import signal
    app, session, adapters = build_three(store_dir / "child_tmp", profile_name, maker, hedge, plan_store_path=store_dir / "plan_store.sqlite")
    drill = DrillV3(app, session, adapters)
    drill.drill_orders = {v: [] for v in adapters}
    plan = v3_package(drill, session, maker, hedge, below_ticks=20)
    maker_order = plan.children[0]
    drill.settle(1.5)
    (store_dir / P5B_STATE).write_text(json.dumps({"parent_id": plan.parent_id, "maker_order_id": maker_order.order_id, "maker_state": maker_order.state.value,
                                                   "venue_open": drill.snapshot(maker)["open_drill_orders"], "reject_reason": str(maker_order.reject_reason or "")[:160]}))
    sys.stdout.flush()
    os.kill(os.getpid(), signal.SIGKILL)


def p5b_restart(out_dir: Path, profile_name: str, maker: str, hedge: str) -> dict:
    """Cases 9 restart and 10 reconcile on `maker`: the child places and is killed; a fresh session rebuilds from the same plan store, holds new risk, and reconciles against the venues' own accounts
    (orders, executions, positions). PASS 9: the plan reloaded and unreconciled at start, the resting quote adopted with no second order, then withdrawn. PASS 10: the reconciliation compared every
    venue's position with the ledger and the gate opened with no problem (no venue_position_differs, no unknown order)."""
    row: dict = {}
    with tempfile.TemporaryDirectory() as tmp:
        store_dir = Path(tmp)
        child = subprocess.run([sys.executable, __file__, str(out_dir), "--p5b-child", str(store_dir), "--profile", profile_name, "--p5b-pair", f"{maker}-{hedge}"],
                               capture_output=True, text=True, timeout=240)
        row.update(child_returncode=child.returncode, child_killed_by_sigkill=child.returncode == -9)
        if not (store_dir / P5B_STATE).exists():
            row.update(result="ERROR", error=f"the child left no state (rc {child.returncode}): {child.stderr[-300:]}")
            return row
        st = json.loads((store_dir / P5B_STATE).read_text())
        row.update(child_maker_state=st["maker_state"], child_venue_open=st["venue_open"], **({"child_reject": st["reject_reason"]} if st["reject_reason"] else {}))
        drill = session = plan = None
        try:
            app, session, adapters = build_three(store_dir / "restart_tmp", profile_name, maker, hedge, plan_store_path=store_dir / "plan_store.sqlite")
            drill = DrillV3(app, session, adapters)
            drill.drill_orders = {v: [] for v in adapters}
            drill.drill_orders[maker].append(st["maker_order_id"])
            wraps, budget = wrap_transports(adapters, max_submits=4)
            oms = session.oms
            row["plan_reloaded"] = st["parent_id"] in oms.plans
            row["plan_unreconciled_at_start"] = st["parent_id"] in oms._restart_unreconciled
            oms.hold_new_risk_until_restart_reconciled()                 # as paper_live: closed before anything else
            for venue in V3_VENUES:
                drill.refresh(venue)
            sent_before = budget["sent"]
            report = oms.reconcile_account_after_restart(adapters, drill.now(), books=session.books)
            plan = oms.plans.get(st["parent_id"])
            child_order = next((c for c in plan.children if c.order_id == st["maker_order_id"]), None) if plan else None
            kinds = sorted({p.split(":", 1)[0] for v in report["problems"].values() for p in v})
            row.update(gate_open=report["gate_open"], venues_fetched=report.get("venues_fetched"), since_basis=report.get("since_basis"), problem_kinds=kinds,
                       unknown_closed_unfilled_reported=report.get("unknown_closed_unfilled_reported"), plan_adopted=st["parent_id"] not in oms._restart_unreconciled,
                       order_state_after=child_order.state.value if child_order else None, submits_by_reconciliation=budget["sent"] - sent_before,
                       venue_open_before_withdraw=drill.snapshot(maker)["open_drill_orders"], venue_positions={v: s["position"] for v, s in venue_state(drill).items() if v != "net"})
            row["restart_result"] = "PASS" if (row["plan_reloaded"] and row["plan_unreconciled_at_start"] and row["plan_adopted"] and row["order_state_after"] == "ACKNOWLEDGED"
                                               and row["submits_by_reconciliation"] == 0 and row["venue_open_before_withdraw"] == 1) else "FAIL"
            row["reconcile_result"] = "PASS" if (report["gate_open"] and not kinds and set(report.get("venues_fetched") or ()) == set(V3_VENUES)) else "FAIL"
            if plan is not None:
                row["open_after_withdraw"] = _p5b_quiet(drill, session, plan, maker)
        except BaseException as exc:
            row.update(result="ERROR", error=f"{type(exc).__name__}: {str(exc)[:300]}")
        finally:
            if drill is not None:
                row["cleanup"] = _p5b_cleanup(drill, session, plan)
    return row


P5B_CASES = ("restart_reconcile", "basic", "hedge_ioc_retry", "ioc_retry", "residual_unwind")


def parse_p5b_pairs(text: str) -> tuple:
    """--p5b-pairs MAKER-HEDGE,...: any ordered pair of two different venues (owner 4 Dec "fix these": e.g. BYBIT-OKX when the Binance maker gets no fill)."""
    pairs = tuple(tuple(p.split("-")) for p in text.split(","))
    if not pairs or any(len(p) != 2 or p[0] == p[1] or not set(p) <= set(V3_VENUES) for p in pairs):
        raise SystemExit(f"--p5b-pairs: MAKER-HEDGE pairs of two different venues from {list(V3_VENUES)}")
    return pairs


def step_p5b(out_dir: Path, profile_name: str, keys: str, wait_s: float, venues=None, cases=None, pairs=None) -> dict:
    """`venues` picks the pairs by their MAKER venue; `cases` (default: all) picks the cases, for a rerun of only the open ones; `pairs` (default P5B_PAIRS) replaces the pair list."""
    if keys != "env":
        raise SystemExit("P5B reads the testnet and OKX demo keys from the environment only (--keys env)")
    report: dict = {"label": "TESTNET proof 5b (client proof order, owner 4 Dec): forced cases on Bybit testnet, Binance futures testnet, OKX demo; operations.testnet_three_venues ON; aggregates only, no order ids",
                    "profile": profile_name, "fill_wait_s": wait_s, "plan": "out/integration/client_proof/proof_5b/PROOF_5B_PLAN.md", "pairs": {}}
    path = out_dir / "proof_5b_drill.json"
    for maker, hedge in (pairs or P5B_PAIRS):
        if venues and maker not in venues:
            continue
        key = f"{maker}->{hedge}"
        report["pairs"][key] = rows = {}
        for name, fn in (("restart_reconcile", lambda: p5b_restart(out_dir, profile_name, maker, hedge)),      # first: its reconciliation window then holds no other drill order
                         ("basic", lambda: p5b_basic(profile_name, maker, hedge)),
                         ("hedge_ioc_retry", lambda: p5b_fill(profile_name, maker, hedge, wait_s, mode="hedge_ioc_retry")),
                         ("ioc_retry", lambda: p5b_fill(profile_name, maker, hedge, wait_s, mode="ioc_retry")),
                         ("residual_unwind", lambda: p5b_fill(profile_name, maker, hedge, wait_s, mode="residual_unwind"))):
            if cases and name not in cases:
                continue
            rows[name] = fn()
            path.write_text(json.dumps(report, indent=1, default=str))
            if "cleanup" in rows[name] and not _p5b_flat(rows[name]):
                report["stopped"] = f"after {key} {name}: not flat; the remaining cases were not run"
                path.write_text(json.dumps(report, indent=1, default=str))
                return report
    path.write_text(json.dumps(report, indent=1, default=str))
    return report


def main() -> int:
    out_dir = Path(sys.argv[1])
    if "--steps" in sys.argv and sys.argv[sys.argv.index("--steps") + 1] == "OKX":         # K3B (owner 28 Nov): the OKX demo drill, its own path (OKX is not a session venue yet)
        out_dir.mkdir(parents=True, exist_ok=True)
        report = step_okx(out_dir)
        (out_dir / "okx_demo_drill.json").write_text(json.dumps(report, indent=1, default=str))
        print(json.dumps({k: v.get("result") for k, v in report["steps"].items()}, indent=1))
        return 0
    if "--t2-child" in sys.argv:                                  # the T2 child process (killed by itself)
        t2_place(Path(sys.argv[sys.argv.index("--t2-child") + 1]), sys.argv[sys.argv.index("--profile") + 1], sys.argv[sys.argv.index("--keys") + 1])
        return 1
    if "--p5b-child" in sys.argv:                                 # proof 5b case 9 child (killed by itself)
        maker, hedge = sys.argv[sys.argv.index("--p5b-pair") + 1].split("-")
        p5b_child(Path(sys.argv[sys.argv.index("--p5b-child") + 1]), sys.argv[sys.argv.index("--profile") + 1], maker, hedge)
        return 1
    if "--t3-child" in sys.argv:                                  # the T3 child process (killed at the drill's kill point after the hedge send)
        t3_child(Path(sys.argv[sys.argv.index("--t3-child") + 1]), sys.argv[sys.argv.index("--profile") + 1], sys.argv[sys.argv.index("--keys") + 1],
                 float(sys.argv[sys.argv.index("--fill-wait-s") + 1]))
        return 1
    wait_s = float(sys.argv[sys.argv.index("--fill-wait-s") + 1]) if "--fill-wait-s" in sys.argv else 60.0
    out_dir.mkdir(parents=True, exist_ok=True)
    profile_name = sys.argv[sys.argv.index("--profile") + 1] if "--profile" in sys.argv else "perp_perp_maker_taker_v1_15"
    keys = sys.argv[sys.argv.index("--keys") + 1] if "--keys" in sys.argv else "keychain"
    if "--steps" in sys.argv and sys.argv[sys.argv.index("--steps") + 1] == "P5B":        # proof 5b (owner 4 Dec): forced cases on all three venues, its own path
        global P5B_UNWIND_MAKER_FIRST
        P5B_UNWIND_MAKER_FIRST = "--unwind-maker-first" in sys.argv                 # REMAINING ORDER 4 Dec, Part 1.4 (drill override; the profile is not changed)
        venues = tuple(sys.argv[sys.argv.index("--venues") + 1].split(",")) if "--venues" in sys.argv else None
        if venues is not None and not set(venues) <= set(V3_VENUES):
            raise SystemExit(f"--venues from {list(V3_VENUES)}")
        cases = tuple(sys.argv[sys.argv.index("--p5b-cases") + 1].split(",")) if "--p5b-cases" in sys.argv else None
        if cases is not None and not set(cases) <= set(P5B_CASES):
            raise SystemExit(f"--p5b-cases from {list(P5B_CASES)}")
        pairs = parse_p5b_pairs(sys.argv[sys.argv.index("--p5b-pairs") + 1]) if "--p5b-pairs" in sys.argv else None
        report = step_p5b(out_dir, profile_name, keys, wait_s, venues, cases, pairs)
        print(json.dumps({k: {n: {x: r.get(x) for x in r if x.endswith("result") or x == "error"} for n, r in rows.items()} for k, rows in report["pairs"].items()}, indent=1, default=str))
        return 0
    if "--steps" in sys.argv and sys.argv[sys.argv.index("--steps") + 1] == "STP":        # SOR AND DESK ORDER part 9 (owner 5 Dec): self-trade prevention per venue + the three-venue start
        # User 7 Dec (item 1): --stp-override runs the profile + sor.stp={} (v1_20 + the override, as the 4 Dec V3 drill: the send check unchanged); --stp-dry builds it with no key and no request;
        # --plan-store PATH gives the drill its own plan store.
        extra = ("sor.stp={}",) if "--stp-override" in sys.argv else ()
        extra += tuple(sys.argv[i + 1] for i, a in enumerate(sys.argv) if a == "--stp-set")          # Step 10 (7 Dec): more per-run overrides on top of sor.stp (e.g. oms.order_purpose=true)
        if "--stp-dry" in sys.argv:
            out_dir.mkdir(parents=True, exist_ok=True)
            report = step_stp_dry(out_dir, profile_name, extra)
            print(json.dumps({"result": report["result"], "checks": report["checks"], "http_requests_attempted": report["http_requests_attempted"]}, indent=1))
            return 0 if report["result"] == "PASS" else 1
        plan_store = Path(sys.argv[sys.argv.index("--plan-store") + 1]) if "--plan-store" in sys.argv else None
        attempts = int(sys.argv[sys.argv.index("--stp-attempts") + 1]) if "--stp-attempts" in sys.argv else 1
        stp_wait = float(sys.argv[sys.argv.index("--stp-wait-s") + 1]) if "--stp-wait-s" in sys.argv else 0.0
        report = step_stp(out_dir, profile_name, keys, extra_overrides=extra, plan_store=plan_store, attempts=attempts, wait_s=stp_wait)
        print(json.dumps({"start": report.get("start"), **{v: r.get("result") for v, r in report.get("venues", {}).items()}, "error": report.get("error")}, indent=1, default=str))
        return 0
    if "--steps" in sys.argv and sys.argv[sys.argv.index("--steps") + 1] == "V3":         # EMS and routing order 4 Dec, step 12: the three-venue testnet drill, its own path
        pairs = tuple(tuple(p.split("-")) for p in sys.argv[sys.argv.index("--v3-pairs") + 1].split(",")) if "--v3-pairs" in sys.argv else None   # e.g. BINANCE-OKX
        if pairs is not None and not set(pairs) <= set(V3_PAIRS):
            raise SystemExit(f"--v3-pairs from {['-'.join(p) for p in V3_PAIRS]}")
        if "--v3-flatten-first" in sys.argv:
            if keys != "env":
                raise SystemExit("V3 reads keys from the environment only (--keys env)")
            (out_dir / "testnet_three_venue_flatten.json").write_text(json.dumps(step_v3_flat(out_dir, profile_name), indent=1, default=str))
        report = step_v3(out_dir, profile_name, keys, wait_s, pairs)
        print(json.dumps({k: {x: (v.get(x) or {}).get("result") if isinstance(v.get(x), dict) else v.get(x) for x in ("quote_and_cancel", "hedge", "result", "error")} for k, v in report["pairs"].items()}, indent=1))
        return 0
    chosen = set((sys.argv[sys.argv.index("--steps") + 1] if "--steps" in sys.argv else "A,B,B2,C,D,F07").split(","))
    race_n = int(sys.argv[sys.argv.index("--race-n") + 1]) if "--race-n" in sys.argv else 5
    unknown = chosen - {"A", "B", "B2", "C", "D", "F07", "T1", "R", "T2", "T3", "T6", "T8", "STREAM", "D1D2"}
    venues_run = tuple((sys.argv[sys.argv.index("--venues") + 1] if "--venues" in sys.argv else "BYBIT,BINANCE").split(","))
    unknown |= set(venues_run) - {"BYBIT", "BINANCE"}
    if keys not in ("keychain", "env") or unknown:
        raise SystemExit(f"--keys keychain|env and --steps from A,B,B2,C,D,F07,T1,R,T2 (unknown: {sorted(unknown)})")
    if chosen == {"T2"}:                                          # T2 runs its own processes and sessions
        report = {"label": "TESTNET T2 restart drill at the OMS level (owner 23 Nov); counts only, no order ids", "profile": profile_name,
                  "key_source": "environment variables (testnet only)" if keys == "env" else "macOS Keychain", "T2": step_t2(out_dir, profile_name, keys)}
        (out_dir / "testnet_t2_restart_drill.json").write_text(json.dumps(report, indent=1, default=str))
        print(json.dumps({k: v.get("result") for k, v in report["T2"].items()}, indent=1))
        return 0
    if chosen <= {"T3", "T6", "T8", "STREAM", "D1D2"}:                              # owner 23 Nov: one real maker fill each; run in the order given, the chain stops when a step does not end flat
        report = {"label": "TESTNET A3 drills at the OMS level from the Mac (parts level, not a session drill; owner 23 Nov); counts only, no order ids", "profile": profile_name,
                  "key_source": "environment variables (testnet only)" if keys == "env" else "macOS Keychain", "fill_wait_s": wait_s, "steps": {}}
        order = [s for s in sys.argv[sys.argv.index("--steps") + 1].split(",")]
        for name in order:
            fn = {"T8": step_t8, "T3": step_t3, "T6": step_t6, "STREAM": step_stream, "D1D2": step_d1d2}[name]
            report["steps"][name] = fn(out_dir, profile_name, keys, wait_s)
            (out_dir / ("testnet_d1d2_drill.json" if "D1D2" in chosen else "testnet_stream_drill.json" if "STREAM" in chosen else "testnet_t3_t6_t8_drill.json")).write_text(json.dumps(report, indent=1, default=str))
            after = (report["steps"][name].get("cleanup") or {}).get("after") or report["steps"][name].get("venue_after") or {}
            if any(after.get(v, {}).get("position", "0") != "0" or after.get(v, {}).get("open_orders", 0) for v in ("BYBIT", "BINANCE")):
                report["stopped"] = f"after {name}: not flat ({after}); the remaining steps were not run"
                break
        (out_dir / ("testnet_d1d2_drill.json" if "D1D2" in chosen else "testnet_stream_drill.json" if "STREAM" in chosen else "testnet_t3_t6_t8_drill.json")).write_text(json.dumps(report, indent=1, default=str))
        print(json.dumps({k: v.get("result") for k, v in report["steps"].items()}, indent=1))
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        app, session, adapters = build(Path(tmp), profile_name, keys)
        drill = Drill(app, session, adapters)
        steps = drill.report["steps"]
        try:
            for venue in venues_run:
                for key, name, fn in (("A", "A_amend_moves_the_same_order", drill.step_a), ("B", "B_amend_to_a_crossing_price", drill.step_b), ("B2", "B2_amend_refused_out_of_band", drill.step_b2),
                                      ("C", "C_amend_after_a_fill", lambda v: drill.step_c(v, wait_s)), ("D", "D_reduce_only_at_the_minimum", drill.step_d),
                                      ("T1", "T1_rest_and_cancel", drill.step_t1), ("R", "R_cancel_race", lambda v: drill.step_race(v, race_n))):
                    if key not in chosen:
                        continue
                    try:
                        steps[f"{venue}:{name}"] = fn(venue)
                    except Exception as exc:          # a step that cannot run is reported, never hidden
                        steps[f"{venue}:{name}"] = {"result": "ERROR", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            if "F07" in chosen:
                try:
                    drill.report["f07_fixtures"] = drill.record_fixtures(ROOT / "tests/fixtures/f07_account_rules")
                except Exception as exc:
                    drill.report["f07_fixtures"] = {"result": "ERROR", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        finally:
            drill.report["cleanup"] = drill.flatten()
            try:
                drill.report["booked_once"] = drill.booked_once()
            except Exception as exc:
                drill.report["booked_once"] = {"result": "ERROR", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            drill.report["profile"] = profile_name
            drill.report["key_source"] = "environment variables (testnet only)" if keys == "env" else "macOS Keychain"
            drill.report["steps_run"] = sorted(chosen)
            drill.report["venues_run"] = list(venues_run)
            drill.report["flags"] = "testnet_amend_drill_passed and case2i_passed bypassed for the drill (oms.amend_enabled set directly, testnet only); they stay false in every profile"
            drill.report["counts"] = {"ledger_event_types": {k: sum(1 for e in session.ledger.events if e["event_type"] == k) for k in
                                                             ("AMEND_REQUESTED", "AMEND_CONFIRMED", "AMEND_REJECTED", "AMEND_TIMEOUT", "VENUE_ORDER_QUERY", "FILL")},
                                      "transport_errors": {v: len(a.transport_errors) for v, a in adapters.items()}}
            (out_dir / "testnet_amend_drill.json").write_text(json.dumps(drill.report, indent=1, default=str))
    print(json.dumps({k: v.get("result") for k, v in drill.report["steps"].items()}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
