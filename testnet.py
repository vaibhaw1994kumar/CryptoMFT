"""Venue testnet execution: Binance Spot / USDⓈ-M Futures testnets and Bybit v5 testnet.

Transports implement the ``CredentialedTestnetTransport`` contract
``(canonical_request_dict, secret) -> native events``. The secret is injected
per request by ``CredentialBroker`` and is never stored; strategy code only
ever sees canonical callbacks through ``TestnetVenueAdapter``.

Safety properties:

* only the two public testnet hosts are accepted (no production endpoint can
  be configured by mistake);
* TLS verification uses the default trust store and cannot be disabled here;
* a transport/network failure raises, which the adapter turns into "no
  answer" -> the OMS queries the order later and never resends it;
* Bybit's create response carries no fill, so fills come from order queries.
* perpetuals (Binance USDⓈ-M futures testnet, Bybit ``category=linear``):
  reduce-only is sent, post-only is ``GTX`` / ``PostOnly``, maker/taker and
  the venue commission of each fill come from the venue's trade/execution
  lists (``/fapi/v1/userTrades``, ``/v5/execution/list``), and
  ``verify_account`` refuses to trade unless the account is in one-way
  position mode (and, on Bybit, in the expected margin mode). Account
  settings are only read, never changed.

* ``account_snapshot`` (owner 13 Nov, exchange-side restart reconciliation): the perpetual transports read the
  account's orders (open and closed, keyed by the CLIENT order id this platform sent), executions since a
  timestamp and positions, read-only. Paging and time windows follow the venue documentation (Bybit v5:
  cursor paging, windows of at most 7 days, 50 orders / 100 executions a page; Binance USDⓈ-M: windows of
  less than 7 days, 1000 rows a page); a window older than the venue keeps data, a page that does not end,
  an unmapped status or a hedge-mode position raises, so the caller keeps the restart gate closed.

These transports are verified against recorded/fake HTTP responses in the
test suite only; running them against the real testnets requires testnet
API keys registered in the credential broker.
"""

from __future__ import annotations

from decimal import Decimal
import hashlib
import hmac
import json
import ssl
import threading
import time
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

from .credentials import CredentialBroker, CredentialedTestnetTransport
from .fees import FEE_ASSET_NOT_QUOTE, bybit_order_fee, normalise_venue_fee, normalise_venue_fee_rate
from .execution import (
    ORDER_API_SCHEMA_VERSION,
    CanonicalOrderRequest,
    ExecutionCallback,
    ExecutionEventType,
    VenueOrderStatus,
)
from .models import stable_id
from .orderbook import OrderBook
from .venue_semantics_perp import BYBIT_SMP_CANCEL_TYPE, BYBIT_SMP_REASONS
from typing import Iterable, Protocol


# NEW SDK BUILD T13a (owner 10 Dec): moved unchanged from crypto_stat_arb/sdk.py (the old SDK), so the testnet session path no
# longer imports the old SDK. Exposed by cryptomft_sdk.forward.
class TestnetTransport(Protocol):
    def __call__(
        self, request: dict[str, Any]
    ) -> Iterable[dict[str, Any]]: ...


def _native_liquidity(native: dict[str, Any]) -> str:
    """MAKER/TAKER from a venue fill report, or "" when the venue did not say.

    Accepts a normalized ``liquidity`` field or the venues' own maker flags:
    Binance ``m`` / ``isMaker`` (execution reports and user trades) and Bybit
    ``isMaker``. Without one the OMS infers from post_only and flags the fee
    as LIQUIDITY_INFERRED.
    """
    label = str(native.get("liquidity", "")).upper()
    if label in ("MAKER", "TAKER"):
        return label
    for key in ("isMaker", "is_maker", "m"):
        value = native.get(key)
        if isinstance(value, bool):
            return "MAKER" if value else "TAKER"
        if isinstance(value, str) and value.lower() in ("true", "false"):
            return "MAKER" if value.lower() == "true" else "TAKER"
    return ""


_PER_CALL = threading.local()                           # 12 Dec C3: what one transport call keeps while it runs, per thread


class TestnetVenueAdapter:
    """Synchronous testnet boundary translating native responses to callbacks.

    Network authentication and HTTP/WebSocket I/O remain in the injected
    transport. The SDK and OMS only see the canonical order contract.
    """

    def __init__(
        self, venue: str, transport: TestnetTransport, *,
        clock_ns: Callable[[], int] = time.time_ns,
    ):
        self.venue = venue
        self.transport = transport
        self.clock_ns = clock_ns
        self.requests: list[dict[str, Any]] = []
        self.timings: list[dict[str, Any]] = []
        self.transport_errors: list[dict[str, Any]] = []
        self._submits: dict[str, dict[str, Any]] = {}

    def handle(
        self, request: CanonicalOrderRequest, book: OrderBook | None
    ) -> tuple[ExecutionCallback, ...]:
        payload = self.prepare(request)
        sent_ts = self.clock_ns()
        natives, error = self.call(payload)
        return self.finish(request, natives, error, sent_ts, self.clock_ns())

    # 12 Dec C3 (oms.order_gateway): `handle` in three steps, so a worker can do the middle one. prepare and finish change this adapter's state and run on the event loop; call does only the I/O.
    def prepare(self, request: CanonicalOrderRequest) -> dict[str, Any]:
        if request.venue != self.venue:
            raise ValueError("testnet adapter venue does not match request")
        payload = request.to_dict()
        self.requests.append(payload)
        if request.action.value != "CANCEL":
            self._submits[request.order_id] = payload
        return payload

    def call(self, payload: dict[str, Any]) -> tuple[tuple[dict[str, Any], ...], Exception | None]:
        try:
            return tuple(self.transport(payload)), None
        except Exception as exc:
            return (), exc

    def finish(
        self, request: CanonicalOrderRequest, natives: tuple[dict[str, Any], ...], error: Exception | None, sent_ts: int, response_ts: int,
    ) -> tuple[ExecutionCallback, ...]:
        if error is not None:
            # No answer: the order state is unknown. Returning no callbacks
            # makes the OMS query the venue at the report deadline; the
            # router's idempotency cache guarantees it is never resent.
            self.transport_errors.append({
                "order_id": request.order_id, "action": request.action.value,
                "ts_ns": sent_ts, "error": type(error).__name__,
                "message": str(error)[:200],
            })
            return ()
        self.timings.append({
            "order_id": request.order_id, "venue": self.venue,
            "action": request.action.value, "order_send_ts_ns": sent_ts,
            "response_ts_ns": response_ts,
            "events": [native.get("event_type") for native in natives],
        })
        callbacks = []
        for sequence, native in enumerate(natives):
            if "event_type" not in native:
                raise ValueError("testnet response requires event_type")
            event_type = ExecutionEventType(str(native["event_type"]))
            cumulative = Decimal(str(native.get("cumulative_filled_quantity", "0")))
            last_fill = Decimal(str(native.get("last_fill_quantity", "0")))
            average = Decimal(str(native.get("average_price", "0")))
            event_ts_ns = int(native.get("event_ts_ns", request.created_ts_ns))
            callbacks.append(ExecutionCallback(
                schema_version=ORDER_API_SCHEMA_VERSION,
                callback_id=str(native.get("callback_id") or stable_id(
                    "testnet-callback", request.request_id, sequence, event_type,
                    cumulative, native.get("reason", ""),
                )),
                request_id=request.request_id,
                order_id=str(native.get("for_order_id") or request.order_id),          # F04: an amend that ended the order also reports the targeted order's end
                parent_opportunity_id=request.parent_opportunity_id,
                parent_order_id=request.parent_order_id,
                venue=request.venue,
                instrument_id=request.instrument_id,
                event_type=event_type,
                event_ts_ns=event_ts_ns,
                cumulative_filled_quantity=cumulative,
                last_fill_quantity=last_fill,
                average_price=average,
                reason=str(native.get("reason", "")),
                liquidity=_native_liquidity(native),
                native={"adapter": "strategy-sdk-testnet-v1", "response": dict(native)},
            ))
        return tuple(callbacks)

    def query_order(self, order_id: str) -> VenueOrderStatus | None:
        original = self._submits.get(order_id)
        if original is None:
            return VenueOrderStatus(
                order_id=order_id, venue=self.venue, instrument_id="", state=None,
                reason="order was never sent by this adapter",
            )
        natives = tuple(self.transport({**original, "action": "QUERY"}))
        if not natives:
            return None
        native = natives[-1]
        event_type = native.get("event_type")
        return VenueOrderStatus(
            order_id=order_id, venue=self.venue,
            instrument_id=str(original["instrument_id"]),
            state=ExecutionEventType(str(event_type)) if event_type else None,
            cumulative_filled_quantity=Decimal(
                str(native.get("cumulative_filled_quantity", "0"))
            ),
            average_price=Decimal(str(native.get("average_price", "0"))),
            reason=str(native.get("reason", "")),
            venue_ts_ns=int(native.get("event_ts_ns", 0)),
            venue_order_id=str(native.get("venue_order_id", "")),
            venue_cumulative=Decimal(str(native["venue_cumulative_filled_quantity"])) if "venue_cumulative_filled_quantity" in native else None,
        )

    def account_fee_rates(self, instrument_id: str) -> tuple[Decimal, Decimal]:
        """Owner 13 Nov (edge calibration item 2): the account's own (maker, taker) fee rates for the instrument on this venue, as the venue's fractions (0.0002 = 2 bps), through the credentialed transport. Read-only.
        A transport that cannot answer, or answers another shape, raises (the start-up check then fails closed); a spot transport has none."""
        natives = tuple(self.transport({"action": "ACCOUNT_FEE_RATE", "instrument_id": instrument_id}))
        row = next((n for n in natives if n.get("event_type") == "ACCOUNT_FEE_RATE"), None)
        if row is None:
            raise ConnectionError(f"{self.venue} returned no account fee rate")
        return Decimal(str(row["maker_rate"])), Decimal(str(row["taker_rate"]))

    def account_risk_tiers(self, instrument_id: str) -> tuple[dict[str, str], ...]:
        """Owner 16 Nov (limit A6): this venue's risk tiers for the instrument as rows of text rates (max_notional, maintenance_rate, initial_rate, maintenance_deduction), read through the credentialed transport
        (a read, never a trade). A transport that cannot answer, or answers another shape, raises (the start-up then refuses); a spot transport has none."""
        natives = tuple(self.transport({"action": "ACCOUNT_RISK_TIERS", "instrument_id": instrument_id}))
        row = next((n for n in natives if n.get("event_type") == "ACCOUNT_RISK_TIERS"), None)
        if row is None or not row.get("tiers"):
            raise ConnectionError(f"{self.venue} returned no account risk tiers")
        return tuple(dict(t) for t in row["tiers"])

    def arm_cancel_on_disconnect(self, instrument_id: str, window_s: float) -> dict[str, Any]:
        """15 Oct item 1: arm (or re-arm) the venue's cancel on disconnect for `window_s` through the credentialed transport. Raises when the venue refuses or answers another shape."""
        natives = tuple(self.transport({"action": "CANCEL_ALL_AFTER", "instrument_id": instrument_id, "window_s": float(window_s)}))
        row = next((n for n in natives if n.get("event_type") == "CANCEL_ALL_AFTER_ARMED"), None)
        if row is None:
            raise ConnectionError(f"{self.venue} did not arm cancel on disconnect")
        return dict(row)

    def account_rules(self, instrument_id: str, *, record_raw: bool = False) -> dict[str, Any]:
        """F07 (owner 20 Nov): the account's effective rules for the instrument (risk id, the tier limit, leverage, margin mode, auto-add-margin, maintenance and initial rates, mark price, source and time;
        missing fields UNKNOWN) through the credentialed transport. Read-only. `record_raw` also returns the raw responses (the drill's redacted fixtures only)."""
        natives = tuple(self.transport({"action": "ACCOUNT_RULES", "instrument_id": instrument_id, **({"record_raw": True} if record_raw else {})}))
        row = next((n for n in natives if n.get("event_type") == "ACCOUNT_RULES"), None)
        if row is None or not row.get("rules"):
            raise ConnectionError(f"{self.venue} returned no account rules")
        return dict(row) if record_raw else dict(row["rules"])

    def verify_account(self, instrument_id: str, expected_margin_mode: str | None = None, expected_leverage: int | None = None) -> dict[str, Any]:
        """Owner 16 Nov (limit A8): one-way position mode, the expected margin mode and leverage, and (derived, UNVERIFIED by an order) reduce-only acceptance, read through the credentialed transport. Raises on any
        mismatch or a read that fails; returns the facts it saw. Read-only."""
        request = {"action": "VERIFY_ACCOUNT", "instrument_id": instrument_id}
        if expected_margin_mode is not None:
            request["expected_margin_mode"] = expected_margin_mode
        if expected_leverage is not None:
            request["expected_leverage"] = int(expected_leverage)
        natives = tuple(self.transport(request))
        row = next((n for n in natives if n.get("event_type") == "ACCOUNT_VERIFIED"), None)
        if row is None:
            raise ConnectionError(f"{self.venue} returned no account verification")
        return dict(row)

    def account_snapshot(self, since_ns: int) -> "VenueAccountSnapshot":
        """Owner 13 Nov, exchange-side restart reconciliation: this venue's account (orders open and closed keyed by the client order id, executions since `since_ns`, positions by instrument) through the same
        credentialed transport, read-only. A transport that cannot answer raises (the OMS keeps the restart gate closed); a spot transport has no snapshot and says so."""
        from .models import OrderState
        from .plan_store import VenueAccountSnapshot, VenueExecution, VenueOrderSnapshot

        natives = tuple(self.transport({"action": "ACCOUNT_SNAPSHOT", "since_ns": int(since_ns)}))
        snapshot = next((n for n in natives if n.get("event_type") == "ACCOUNT_SNAPSHOT"), None)
        if snapshot is None:
            raise ConnectionError(f"{self.venue} returned no account snapshot")
        state_of = {"NEW": OrderState.ACKNOWLEDGED, "PARTIAL": OrderState.PARTIAL, "FILLED": OrderState.FILLED, "CANCELLED": OrderState.CANCELLED, "REJECTED": OrderState.REJECTED}
        return VenueAccountSnapshot(
            venue=self.venue,
            orders=tuple(VenueOrderSnapshot(
                order_id=str(o["order_id"]), venue=self.venue, instrument_id=str(o["instrument_id"]), state=state_of[str(o["state"])],
                filled_quantity=Decimal(str(o["filled_quantity"])), average_price=Decimal(str(o["average_price"])), fee=Decimal(str(o.get("fee", "0"))),
                venue_order_id=str(o.get("venue_order_id", "")), observed_ts_ns=int(o.get("observed_ts_ns", 0)),
            ) for o in snapshot.get("orders", ())),
            executions=tuple(VenueExecution(
                execution_id=str(e["execution_id"]), order_id=str(e["order_id"]), venue=self.venue, instrument_id=str(e["instrument_id"]),
                quantity=Decimal(str(e["quantity"])), price=Decimal(str(e["price"])), ts_ns=int(e["ts_ns"]), fee=Decimal(str(e.get("fee", "0"))),
            ) for e in snapshot.get("executions", ())),
            positions={str(k): Decimal(str(v)) for k, v in dict(snapshot.get("positions", {})).items()},
            fetched_ts_ns=int(snapshot.get("fetched_ts_ns", self.clock_ns())),
        )


def immediate_fill_testnet_transport(
    request: dict[str, Any]
) -> tuple[dict[str, Any], ...]:
    """Deterministic test transport for SDK examples and acceptance tests."""
    return (
        {"event_type": "ACKNOWLEDGED", "event_ts_ns": request["created_ts_ns"]},
        {
            "event_type": "FILLED",
            "event_ts_ns": request["created_ts_ns"],
            "cumulative_filled_quantity": request["quantity"],
            "last_fill_quantity": request["quantity"],
            "average_price": request["price"],
        },
    )


BINANCE_SPOT_TESTNET_URL = "https://testnet.binance.vision"
BINANCE_FUTURES_TESTNET_URL = "https://testnet.binancefuture.com"
BYBIT_TESTNET_URL = "https://api-testnet.bybit.com"
TESTNET_HOSTS = frozenset({"testnet.binance.vision", "testnet.binancefuture.com", "api-testnet.bybit.com"})
# K3 (owner 27 Nov, "yes, global"): OKX demo trading. OKX's demo REST runs on the region's PRODUCTION host; only the header `x-simulated-trading: 1` makes a request demo (OKX v5 docs, EEA copy read
# 27 Nov; the global copy could not be read from this host; the official python-okx SDK sends every request to https://www.okx.com and sets the header from its demo flag, read 27 Nov). So this host
# NEVER joins TESTNET_HOSTS (which guards every other transport): it is allowed only to OkxV5SwapDemoTransport, which cannot build a request without the demo header (the two-part rule, owner
# decision 8 as proposed). Global region only (owner 27 Nov): the EEA and US hosts are not listed.
OKX_DEMO_REST_URL = "https://www.okx.com"
OKX_DEMO_REST_HOSTS = frozenset({"www.okx.com"})
OKX_DEMO_HEADER = ("x-simulated-trading", "1")
# 29 Nov (first demo drill): OKX's Cloudflare front refuses Python's default User-Agent (HTTP 403, "error code: 1010", observed on the public instruments call); curl got JSON. Every OKX
# request names a generic client instead (no user or project detail).
OKX_USER_AGENT = ("User-Agent", "cmft-okx-demo/1")

HttpCall = Callable[[str, str, dict[str, str], bytes | None, float], tuple[int, str]]

REDUCE_ONLY_NOTE = ("DERIVED_FROM_ONE_WAY_MODE (both venues accept a reduce-only order in one-way mode; Binance rejects it in hedge mode). UNVERIFIED by an order: the start-up check sends none. "
                    "Minimum notional: a Binance reduce-only order below it was ACCEPTED in the 17 Nov testnet drill; Bybit's exemption is UNTESTED")


def verified_ssl_context() -> ssl.SSLContext:
    """Certificate verification always on. A Python whose default CA store is
    empty (e.g. a python.org macOS build before "Install Certificates") uses
    the certifi bundle instead of failing; verification is never disabled."""
    context = ssl.create_default_context()
    if not context.cert_store_stats().get("x509_ca"):
        try:
            import certifi
        except ImportError:
            return context
        context.load_verify_locations(cafile=certifi.where())
    return context


def urllib_http(
    method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
) -> tuple[int, str]:
    request = Request(url, data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=timeout, context=verified_ssl_context()) as response:
            return response.status, response.read().decode("utf-8")
    except HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except URLError as exc:
        raise ConnectionError(str(exc.reason)) from exc


class PersistentHttp:
    """15 Oct item 2 (oms.persistent_http, OFF): an `HttpCall` that keeps ONE kept-alive connection per (scheme, host, port) instead of a new TLS connection per request (urllib_http).
    Certificate verification as urllib_http (verified_ssl_context). Thread-safe (one lock per host). Failure rule: a request that fails on a REUSED connection before an answer is read is
    retried once on a fresh connection only when it is a GET (idempotent); a POST / DELETE is NEVER resent (the venue may have applied it): ConnectionError, and the caller settles the order
    by a query, as for any lost answer. An HTTP error status is returned with its body, as urllib_http does."""

    def __init__(self) -> None:
        self._conns: dict[tuple[str, str, int, str], Any] = {}
        self._locks: dict[tuple[str, str, int, str], Any] = {}
        self._guard = threading.Lock()
        self._stats = {"connections_opened": 0, "requests": 0, "reused": 0, "get_retries": 0, "post_not_resent": 0}

    def stats(self) -> dict[str, int]:
        return dict(self._stats)

    def close(self) -> None:
        with self._guard:
            for c in self._conns.values():
                c.close()
            self._conns.clear()

    def _open(self, key):
        import http.client
        scheme, host, port, _lane = key
        conn = (http.client.HTTPSConnection(host, port, context=verified_ssl_context()) if scheme == "https" else http.client.HTTPConnection(host, port))
        self._stats["connections_opened"] += 1
        return conn

    def __call__(self, method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float) -> tuple[int, str]:
        import http.client
        parsed = urlparse(url)
        scheme = parsed.scheme or "https"
        lane = threading.current_thread().name
        key = (scheme, parsed.hostname or "", parsed.port or (443 if scheme == "https" else 80), lane if lane.startswith("order-gateway-") else "")      # 12 Dec C3: each lane of the order gateway keeps its own connection; every other caller shares one, as before
        target = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        with self._guard:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            self._stats["requests"] += 1
            for attempt in (0, 1):
                conn = self._conns.get(key)
                reused = conn is not None
                if conn is None:
                    conn = self._conns[key] = self._open(key)
                elif attempt == 0:
                    self._stats["reused"] += 1
                conn.timeout = timeout
                if conn.sock is not None:
                    conn.sock.settimeout(timeout)
                try:
                    conn.request(method, target, body=body, headers=dict(headers))
                    response = conn.getresponse()
                    text = response.read().decode("utf-8", "replace")
                    if response.will_close:
                        conn.close()
                        self._conns.pop(key, None)
                    return response.status, text
                except (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError, http.client.CannotSendRequest, http.client.BadStatusLine) as exc:
                    conn.close()
                    self._conns.pop(key, None)
                    if reused and attempt == 0 and method.upper() == "GET":
                        self._stats["get_retries"] += 1
                        continue
                    if method.upper() != "GET":
                        self._stats["post_not_resent"] += 1
                    raise ConnectionError(f"{method} {key[1]}: connection lost ({type(exc).__name__}); not resent") from exc
                except (OSError, http.client.HTTPException) as exc:
                    conn.close()
                    self._conns.pop(key, None)
                    raise ConnectionError(f"{method} {key[1]}: {type(exc).__name__}: {exc}") from exc
        raise ConnectionError("unreachable")


def split_secret(secret: memoryview) -> tuple[str, bytes]:
    """Secret material is ``api_key:api_secret`` (ASCII)."""
    raw = bytes(secret)
    key, separator, value = raw.partition(b":")
    if not separator or not key or not value:
        raise ValueError("testnet secret must be formatted as api_key:api_secret")
    return key.decode("ascii"), value


def split_secret_okx(secret: memoryview) -> tuple[str, bytes, str]:
    """K3: OKX secret material is ``api_key:api_secret:passphrase`` (ASCII). Split on the FIRST TWO colons only: a passphrase may contain a colon (an OKX key is a UUID and its secret hex, so
    neither holds one). Bybit and Binance keep split_secret unchanged."""
    raw = bytes(secret)
    key, sep1, rest = raw.partition(b":")
    value, sep2, passphrase = rest.partition(b":")
    if not sep1 or not sep2 or not key or not value or not passphrase:
        raise ValueError("OKX demo secret must be formatted as api_key:api_secret:passphrase")
    return key.decode("ascii"), value, passphrase.decode("ascii")


class OkxSecret:
    """The OKX signing secret and passphrase, handed to the transport's methods in place of the bare secret bytes. Never printed: repr shows nothing."""
    __slots__ = ("secret", "passphrase")

    def __init__(self, secret: bytes, passphrase: str) -> None:
        self.secret, self.passphrase = secret, passphrase

    def __repr__(self) -> str:
        return "OkxSecret(<redacted>)"


def decimal_text(value: Any) -> str:
    text = format(Decimal(str(value)).normalize(), "f")
    return text if text != "-0" else "0"


def _fee_keys(venue: str, raw_amount: Any, raw_asset: Any, *, normalise: bool = False) -> dict[str, Any]:
    """15 Oct item 4: a snapshot row's fee through `fees.normalise_venue_fee`. A quote-asset fee gives exactly the old {"fee": ...}; a fee in another asset gives fee "0" (never summed
    as quote) plus fee_asset, fee_in_asset and fee_flags."""
    fee = normalise_venue_fee(venue, raw_amount, raw_asset, normalise=normalise)        # close-out order (owner 3 Dec): off = every fee a quote fee, as before item 4
    keys: dict[str, Any] = {"fee": decimal_text(fee.cost_quote)}
    if fee.flags:
        keys.update({"fee_asset": fee.asset, "fee_in_asset": decimal_text(fee.amount_in_asset), "fee_flags": list(fee.flags)})
    return keys


def _fee_other_keys(other: dict[str, Decimal]) -> dict[str, Any]:
    """An order's fees paid in assets other than the quote (kept per asset, never summed as quote)."""
    return {"fee_other_assets": {asset: decimal_text(amount) for asset, amount in sorted(other.items())}, "fee_flags": [FEE_ASSET_NOT_QUOTE]}


def map_order_state(
    kind: str, executed: Decimal, average: Decimal, common: dict[str, Any], *,
    submit: bool, ioc: bool = False,
) -> tuple[dict[str, Any], ...]:
    """Translate a normalized venue state into canonical native events.

    ``submit=True`` yields the full lifecycle the OMS expects after a submit
    (ACK, fills, explicit remainder cancel; IOC expiry with no fill is a
    reject). ``submit=False`` yields the single current state for a query.
    """
    fill = {
        "cumulative_filled_quantity": decimal_text(executed),
        "last_fill_quantity": decimal_text(executed),
        "average_price": decimal_text(average),
    }
    ack = {"event_type": "ACKNOWLEDGED", **common}
    if kind == "NEW":
        return (ack,)
    if kind == "PARTIAL":
        event = {"event_type": "PARTIAL", **fill, **common}
        return (ack, event) if submit else (event,)
    if kind == "FILLED":
        event = {"event_type": "FILLED", **fill, **common}
        return (ack, event) if submit else (event,)
    if kind == "CANCELLED":
        # SOR AND DESK ORDER (owner 5 Dec, D9 answer): the venue's self-trade expiry is recorded. Binance: native status EXPIRED_IN_MATCH (docs); Bybit: rejectReason EC_BySelfMatch / EC_StopBySelfMatch or cancelType CancelBySmp (docs read 6 Dec,
        # UNCONFIRMED on a live response; the reader sets common["stp_expired"]). The reason carries "self_trade_expired"; the OMS writes SELF_TRADE_EXPIRED once per order. OKX: cancelSource 32 (v5 docs read 5 Dec; UNCONFIRMED live), set by OkxV5SwapDemoTransport._row_state.
        stp = "self_trade_expired: " + str(common.get("native_status") or "") if (common.get("stp_expired") or common.get("native_status") == "EXPIRED_IN_MATCH") else ""
        if executed > 0:
            cancelled = {
                "event_type": "CANCELLED", **fill, **common,
                "reason": "remainder cancelled by venue" + (f" ({stp})" if stp else ""),
            }
            if submit:
                return (ack, {"event_type": "PARTIAL", **fill, **common}, cancelled)
            return (cancelled,)
        if submit:
            # Owner 24 Nov (stream drill finding 1): an IOC/FOK that the venue ended at the submit with nothing filled found no liquidity inside its price: the engine's `ioc_expired_unfilled`
            # (venue_semantics_perp: label ioc_unfilled, retryable), so a hedge is retried within its budget instead of going straight to the unwind. Any other order ended at the submit with no fill (a
            # post-only refused, a GTC expired) keeps the old text: unclassified, not retried.
            return ({"event_type": "REJECTED", "reason": ("ioc_expired_unfilled: expired without fill" if ioc else "expired without fill") + (f" ({stp})" if stp else ""), **common},)
        return ({"event_type": "CANCELLED", **fill, **common, **({"reason": stp} if stp else {})},)
    if kind == "REJECTED":
        return ({
            "event_type": "REJECTED",
            "reason": str(common.get("native_status") or "rejected by venue"),
            **common,
        },)
    raise ConnectionError(f"unmapped venue order state {kind!r}")


class VenueTestnetTransport:
    venue = ""
    stp_by_purpose: dict | None = None   # SOR AND DESK ORDER (owner 5 Dec) part 5: None (OFF, every session today) | {} or {purpose: maker|taker|both}: a request with a purpose carries its STP mode
    fee_normaliser = False          # close-out order (owner 3 Dec): 15 Oct item 4's fee normaliser in the account snapshots, OFF (set by build_testnet_adapters)
    ALLOWED_HOSTS = TESTNET_HOSTS          # K3: the OKX demo transport alone overrides it (OKX_DEMO_REST_HOSTS)

    def _stp_fields(self, request, product: str) -> dict:
        """Part 5: {venue field: mode} for a request with a purpose when the switch is on; {} otherwise (the payload as before)."""
        if self.stp_by_purpose is None or not request.get("purpose"):
            return {}
        from .capabilities import STP_FIELD, stp_mode
        return {STP_FIELD[self.venue]: stp_mode(self.venue, product, request["purpose"], self.stp_by_purpose)}

    def __init__(
        self, *, base_url: str, symbols: dict[str, str], http: HttpCall = urllib_http,
        clock_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        recv_window_ms: int = 5_000, timeout_seconds: float = 10.0,
        settle_queries: int = 5, settle_interval_seconds: float = 0.2,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        parsed = urlparse(base_url)
        if parsed.scheme != "https" or parsed.hostname not in self.ALLOWED_HOSTS:
            raise ValueError(f"refusing non-testnet endpoint {base_url!r}")
        self.base_url = base_url.rstrip("/")
        self.symbols = dict(symbols)
        self.http = http
        self.clock_ms = clock_ms
        self.recv_window_ms = recv_window_ms
        self.timeout_seconds = timeout_seconds
        self.settle_queries = settle_queries
        self.settle_interval_seconds = settle_interval_seconds
        self.sleep = sleep
        self.requests_sent = 0
        # (e), owner 17 Nov: an amend moves the SAME venue order (Bybit amend-order, Binance modify-order). The OMS knows the moved order under the REPLACE's own id; the venue knows it under the
        # original client id. replacement id -> {"root": the venue's client id, "base": the quantity the venue order had filled when the amend took effect, "since_ms": when}: a query or cancel of the
        # replacement goes to the root, and its fills are reported net of `base` (those belong to the old order in the OMS lineage; reporting them again would count them twice).
        self._aliases: dict[str, dict[str, Any]] = {}

    # 12 Dec C3: the two values one call keeps while it runs are kept per thread: two lanes of the order gateway may be inside this transport at once. (`_aliases` is shared on purpose: an entry is
    # written by an amend and read by a later request of the same order id, and the gateway never has two requests of one order id out at once.)
    @property
    def _fill_since_ms(self) -> int | None:
        return getattr(_PER_CALL, f"since_{id(self)}", None)

    @_fill_since_ms.setter
    def _fill_since_ms(self, value: int | None) -> None:
        setattr(_PER_CALL, f"since_{id(self)}", value)

    @property
    def _fills(self) -> dict[str, Any] | None:
        return getattr(_PER_CALL, f"fills_{id(self)}", None)

    @_fills.setter
    def _fills(self, value: dict[str, Any] | None) -> None:
        setattr(_PER_CALL, f"fills_{id(self)}", value)

    def _root(self, order_id: str) -> tuple[str, Decimal, int | None]:
        alias = self._aliases.get(order_id)
        return (order_id, Decimal("0"), None) if alias is None else (alias["root"], alias["base"], alias["since_ms"])

    def _net_of(self, events: tuple[dict[str, Any], ...], base: Decimal) -> tuple[dict[str, Any], ...]:
        out = []
        for event in events:
            if "cumulative_filled_quantity" in event:
                event = {**event, "venue_cumulative_filled_quantity": str(event["cumulative_filled_quantity"])}      # 13 Dec: the venue's own figure beside the net one (read only with oms.stream_amended_fills)
                if base:
                    net = max(Decimal("0"), Decimal(str(event["cumulative_filled_quantity"])) - base)
                    event = {**event, "cumulative_filled_quantity": decimal_text(net), "last_fill_quantity": decimal_text(net)}
            out.append(event)
        return tuple(out)

    def amend(self, request, symbol, key, secret):
        """No amend on this transport (spot): refused, never sent as a second order. The OMS records AMEND_REJECTED and keeps the old order."""
        return ({"event_type": "REJECTED", "reason": f"amend not supported by {type(self).__name__}: refused, nothing sent"},)

    def _split(self, secret: memoryview):
        """The secret material as (key, signing secret). OKX overrides it (three parts: key, secret, passphrase)."""
        return split_secret(secret)

    def __call__(
        self, request: dict[str, Any], secret: memoryview
    ) -> tuple[dict[str, Any], ...]:
        key, secret_bytes = self._split(secret)
        action = str(request["action"])
        try:
            symbol = self.symbols[str(request["instrument_id"])] if action != "ACCOUNT_SNAPSHOT" else ""
        except KeyError as exc:
            raise ValueError(f"no {self.venue} symbol for {request['instrument_id']}") from exc
        if action == "ACCOUNT_SNAPSHOT":
            return (self.account_snapshot(request, key, secret_bytes),)
        if action == "ACCOUNT_FEE_RATE":
            return (self.account_fee_rate(request, symbol, key, secret_bytes),)
        if action == "ACCOUNT_RISK_TIERS":
            return (self.account_risk_tiers(request, symbol, key, secret_bytes),)
        if action == "ACCOUNT_RULES":                 # F07: read-only
            return (self.account_rules(request, symbol, key, secret_bytes),)
        if action == "VERIFY_ACCOUNT":
            return self.verify_account(request, symbol, key, secret_bytes)
        if action == "CANCEL_ALL_AFTER":              # 15 Oct item 1 (OFF unless the profile's oms.cancel_on_disconnect is set): arm / re-arm the venue's cancel on disconnect
            return (self.cancel_all_after(request, symbol, key, secret_bytes),)
        if action == "REPLACE":                     # (e): an amend in place, NEVER a second order (until 17 Nov a REPLACE was sent as a SUBMIT)
            return self.amend(request, symbol, key, secret_bytes)
        if action == "SUBMIT":
            return self.submit(request, symbol, key, secret_bytes)
        if action in ("CANCEL", "QUERY"):
            field = "target_order_id" if action == "CANCEL" and request.get("target_order_id") else "order_id"
            request_id = str(request[field])
            root, base, since_ms = self._root(request_id)
            if root != request[field]:
                request = {**request, field: root, **({"order_id": root} if field == "target_order_id" else {})}
            self._fill_since_ms = since_ms
            try:
                events = self.cancel(request, symbol, key, secret_bytes) if action == "CANCEL" else self.query(request, symbol, key, secret_bytes)
            finally:
                self._fill_since_ms = None
            amended = root != request_id or any(alias["root"] == root for alias in list(self._aliases.values()))
            return self._net_of(events, base) if amended else events
        raise ValueError(f"unsupported testnet action {action}")

    def submit(self, request, symbol, key, secret):  # pragma: no cover - abstract
        raise NotImplementedError

    def cancel(self, request, symbol, key, secret):  # pragma: no cover - abstract
        raise NotImplementedError

    def query(self, request, symbol, key, secret):  # pragma: no cover - abstract
        raise NotImplementedError

    def verify_account(self, request, symbol, key, secret) -> tuple[dict[str, Any], ...]:
        """Spot accounts have no position mode or margin settings to check."""
        return ({"event_type": "ACCOUNT_VERIFIED", "market": "spot"},)

    # ---- account snapshot (owner 13 Nov): the perpetual transports implement it; the venue's data limits are constants here --------------
    SNAPSHOT_WINDOW_MS = 6 * 86_400_000        # one request window: under the 7 days both venues allow
    SNAPSHOT_RETENTION_MS = 90 * 86_400_000    # Binance keeps trades and orders 90 days (the shorter of the two); older than that is refused, not guessed
    SNAPSHOT_MAX_PAGES = 200

    def account_snapshot(self, request, key, secret) -> dict[str, Any]:  # pragma: no cover - spot has none
        raise ValueError(f"account_snapshot is built for the perpetual transports only, not {type(self).__name__}")

    def account_fee_rate(self, request, symbol, key, secret) -> dict[str, Any]:  # pragma: no cover - perpetual transports only
        raise ValueError(f"account_fee_rate is built for the perpetual transports only, not {type(self).__name__}")

    def account_risk_tiers(self, request, symbol, key, secret) -> dict[str, Any]:  # pragma: no cover - perpetual transports only
        raise ValueError(f"account_risk_tiers is built for the perpetual transports only, not {type(self).__name__}")

    def cancel_all_after(self, request, symbol, key, secret) -> dict[str, Any]:  # pragma: no cover - perpetual transports only
        raise ValueError(f"cancel on disconnect is built for the perpetual transports only, not {type(self).__name__}")

    def _snapshot_windows(self, since_ms: int, now_ms: int) -> list[tuple[int, int]]:
        if since_ms > now_ms:
            raise ValueError("account_snapshot since is in the future")
        if now_ms - since_ms > self.SNAPSHOT_RETENTION_MS:
            raise ValueError("account_snapshot since is older than the venue keeps orders and trades: refusing to reconcile from a partial history")
        out, start = [], since_ms
        while start <= now_ms:
            end = min(start + self.SNAPSHOT_WINDOW_MS, now_ms)
            out.append((start, end))
            start = end + 1
        return out

    def _instrument_of(self, symbol: str) -> str:
        for instrument_id, name in self.symbols.items():
            if name == symbol:
                return instrument_id
        raise ConnectionError(f"{self.venue} reported a symbol this platform does not trade: {symbol}")


def _liquidity(maker_flags: list[bool]) -> str:
    """One label per order update: MAKER only if every fill was maker (TAKER otherwise, the dearer)."""
    if not maker_flags:
        return ""
    return "MAKER" if all(maker_flags) else "TAKER"


def risk_tier_rows_binance(payload: Any, symbol: str) -> list[dict[str, str]]:
    """Owner 16 Nov (limit A6): the account's own leverage brackets from Binance USD-M `GET /fapi/v1/leverageBracket?symbol=` (signed; a list with one object per symbol, or the object itself). Each bracket:
    notionalCap (upper bound), maintMarginRatio, cum (the maintenance deduction), initialLeverage (the initial rate is 1 / leverage). SHAPE FROM THE PUBLIC DOCUMENTATION, UNVERIFIED against the live endpoint in
    this build: tested on hand-written recorded messages; confirmed in the testnet drill. Anything else raises (the start-up then refuses)."""
    items = payload if isinstance(payload, list) else [payload]
    row = next((x for x in items if isinstance(x, dict) and str(x.get("symbol")) == symbol), None)
    brackets = None if row is None else row.get("brackets")
    if not brackets:
        raise ConnectionError(f"binance leverageBracket returned no brackets for {symbol}")
    out = []
    for b in sorted(brackets, key=lambda b: Decimal(str(b["notionalCap"]))):
        leverage = Decimal(str(b["initialLeverage"]))
        if leverage <= 0:
            raise ConnectionError("binance leverageBracket: a bracket has no initial leverage")
        out.append({"max_notional": str(b["notionalCap"]), "maintenance_rate": str(b["maintMarginRatio"]), "initial_rate": str(Decimal(1) / leverage),
                    "maintenance_deduction": str(b.get("cum", "0"))})
    return out


def risk_tier_rows_bybit(payload: Any, symbol: str) -> list[dict[str, str]]:
    """Owner 16 Nov (limit A6): the risk-limit tiers of Bybit v5 `GET /v5/market/risk-limit?category=linear&symbol=` (result.list rows: riskLimitValue = the tier's upper bound, maintenanceMargin and initialMargin
    as rates, mmDeduction when present). The endpoint is the symbol's tier ladder, not the account's selected tier; the account's selected risk limit is a separate setting (UNVERIFIED: the drill reads it). SHAPE FROM THE
    PUBLIC DOCUMENTATION, UNVERIFIED against the live endpoint in this build. Anything else raises."""
    if not isinstance(payload, dict) or payload.get("retCode") != 0:
        raise ConnectionError(f"bybit risk-limit failed: {payload.get('retMsg') if isinstance(payload, dict) else payload}")
    rows = [r for r in payload.get("result", {}).get("list", []) if str(r.get("symbol")) == symbol]
    if not rows:
        raise ConnectionError(f"bybit risk-limit returned no tiers for {symbol}")
    out = []
    for r in sorted(rows, key=lambda r: Decimal(str(r["riskLimitValue"]))):
        out.append({"max_notional": str(r["riskLimitValue"]), "maintenance_rate": str(r["maintenanceMargin"]), "initial_rate": str(r["initialMargin"]),
                    "maintenance_deduction": str(r.get("mmDeduction") or "0")})
    return out


OKX_TIERS_LABEL = ("coordinator queue item 6 (owner 3 Dec): OKX position tiers are in CONTRACTS; max_base = maxSz x ctVal, max_notional = max_base x the mark read at start-up "
                   "(MARK_AT_READ, the default under the owner's general yes). Contracts against notional is still an OPEN owner choice. Shape from the public v5 docs, UNVERIFIED live.")


def risk_tier_rows_okx(payload: Any, ct_val: Decimal, mark: Decimal) -> list[dict[str, str]]:
    """Queue item 6: the tier ladder of OKX v5 `GET /api/v5/public/position-tiers` (data rows: maxSz in contracts, mmr and imr as rates). Each row keeps its contract and base limits and gives the
    USDT notional at the mark read at start-up (OKX_TIERS_LABEL). No tier, a missing field or a non-positive mark raises."""
    if not isinstance(payload, dict) or str(payload.get("code")) != "0":
        raise ConnectionError(f"okx position-tiers failed: {payload.get('msg') if isinstance(payload, dict) else payload}")
    rows = payload.get("data") or []
    if not rows:
        raise ConnectionError("okx position-tiers returned no tiers")
    if mark <= 0:
        raise ConnectionError("okx position-tiers: no positive mark price for the notional")
    out = []
    for r in sorted(rows, key=lambda r: Decimal(str(r.get("maxSz") or "0"))):
        if any(r.get(k) in (None, "") for k in ("maxSz", "mmr", "imr")):
            raise ConnectionError(f"okx position-tiers row without maxSz/mmr/imr: tier {r.get('tier')}")
        base = Decimal(str(r["maxSz"])) * ct_val
        out.append({"max_notional": decimal_text(base * mark), "max_base": decimal_text(base), "max_contracts": str(r["maxSz"]), "maintenance_rate": str(r["mmr"]),
                    "initial_rate": str(r["imr"]), "maintenance_deduction": "0", "tier": str(r.get("tier", ""))})
    return out


AMEND_CROSS_ENDED = "post-only amend to a crossing price: order cancelled by venue"      # F04 (owner 20 Nov): the same reason the v1_15 simulator gives (simulation.queue_adapter); a test pins the equality


def amend_ended_events(target_order_id: str, executed: Decimal, average: Decimal, cross_evidence: str | None, end_fields: str) -> tuple[dict[str, Any], ...]:
    """F04 (owner 20 Nov, conditions 1a/2): the amend's settle query shows the order ENDED. Reported at once as the simulator does: REJECTED for the amend, then CANCELLED for the order it targeted, with the
    venue's cumulative fill (booked once by the OMS's cumulative reducer). The reason is AMEND_CROSS_ENDED ONLY when the venue's own response or order record says post-only would take liquidity
    (`cross_evidence`, quoted); otherwise the true end state with reason UNKNOWN and the fields seen."""
    reason = f"{AMEND_CROSS_ENDED}: {cross_evidence}" if cross_evidence else f"amend ended the order: reason UNKNOWN ({end_fields})"
    fill = {"cumulative_filled_quantity": decimal_text(executed), "last_fill_quantity": decimal_text(executed), "average_price": decimal_text(average), "venue_cumulative_filled_quantity": decimal_text(executed)}
    return ({"event_type": "REJECTED", "reason": reason}, {"event_type": "CANCELLED", "for_order_id": target_order_id, "reason": reason, **fill})


def _known(value: Any) -> str:
    """A field the venue gave, as text; "UNKNOWN" when it is missing or empty (never defaulted)."""
    return "UNKNOWN" if value is None or str(value).strip() == "" else str(value)


def account_rules_bybit(positions: Any, account_info: Any, ladder: Any, symbol: str, fetched_ts_ns: int | None) -> dict[str, Any]:
    """F07 (owner 20 Nov): the account's EFFECTIVE rules for `symbol` on Bybit v5 linear, from GET /v5/position/list (riskId, riskLimitValue, leverage, tradeMode, autoAddMargin, markPrice),
    GET /v5/account/info (marginMode) and the symbol ladder GET /v5/market/risk-limit (the row whose `id` is the position's riskId gives its maintenance and initial rates). A missing riskId is UNKNOWN, never
    defaulted; every missing field is listed in `unknown`. No balance or account id is kept. Shapes from the public documentation; confirmed against recorded testnet responses (tests/fixtures)."""
    rows = [r for r in ((positions or {}).get("result") or {}).get("list", []) if str(r.get("symbol")) == symbol] if isinstance(positions, dict) else []
    row = rows[0] if rows else {}
    risk_id = _known(row.get("riskId"))
    tier = None
    if risk_id != "UNKNOWN" and isinstance(ladder, dict):
        tier = next((r for r in (ladder.get("result") or {}).get("list", []) if str(r.get("symbol")) == symbol and str(r.get("id")) == risk_id), None)
    trade_mode = {"0": "CROSS", "1": "ISOLATED"}.get(str(row.get("tradeMode")), "UNKNOWN")
    out = {
        "venue": "BYBIT", "symbol": symbol, "source": "BYBIT /v5/position/list + /v5/account/info + /v5/market/risk-limit", "fetched_ts_ns": fetched_ts_ns,
        "risk_id": risk_id, "max_notional": _known(row.get("riskLimitValue") or (tier or {}).get("riskLimitValue")), "leverage": _known(row.get("leverage")),
        "margin_mode": _known(((account_info or {}).get("result") or {}).get("marginMode") if isinstance(account_info, dict) else None), "position_trade_mode": trade_mode,
        "auto_add_margin": _known(row.get("autoAddMargin")), "maintenance_rate": _known((tier or {}).get("maintenanceMargin")), "initial_rate": _known((tier or {}).get("initialMargin")),
        "mark_price": _known(row.get("markPrice")),
    }
    if out["initial_rate"] != "UNKNOWN" and out["leverage"] != "UNKNOWN" and Decimal(out["leverage"]) > 0:
        out["initial_rate"] = str(max(Decimal(out["initial_rate"]), Decimal(1) / Decimal(out["leverage"])))     # the initial margin is the position value / the ACCOUNT leverage (never below the tier's own rate)
    out["unknown"] = sorted(k for k, v in out.items() if v == "UNKNOWN")
    return out


def account_rules_binance(brackets: Any, position_risk: Any, symbol: str, fetched_ts_ns: int | None) -> dict[str, Any]:
    """F07 (owner 20 Nov): the account's EFFECTIVE rules for `symbol` on Binance USD-M, from GET /fapi/v1/leverageBracket (the account's brackets) and GET /fapi/v2/positionRisk (leverage, marginType,
    isAutoAddMargin, maxNotionalValue = the largest notional the account's leverage allows, markPrice). Binance has no risk id: `risk_id` is the bracket number in force at the account's leverage (the highest
    bracket whose initial leverage still allows it), UNKNOWN when it cannot be found. The maintenance rate is that bracket's; the initial rate is 1 / the ACCOUNT leverage (not the bracket's maximum)."""
    items = brackets if isinstance(brackets, list) else [brackets]
    entry = next((x for x in items if isinstance(x, dict) and str(x.get("symbol")) == symbol), None)
    rows = sorted((entry or {}).get("brackets") or [], key=lambda b: Decimal(str(b.get("notionalCap", "0"))))
    pos = next((r for r in position_risk if isinstance(r, dict) and str(r.get("symbol")) == symbol), {}) if isinstance(position_risk, list) else {}
    leverage = _known(pos.get("leverage"))
    in_force = None
    if leverage != "UNKNOWN" and rows:
        lev = Decimal(leverage)
        allowed = [b for b in rows if Decimal(str(b.get("initialLeverage", "0"))) >= lev]
        in_force = allowed[-1] if allowed else None
    out = {
        "venue": "BINANCE", "symbol": symbol, "source": "BINANCE /fapi/v1/leverageBracket + /fapi/v2/positionRisk", "fetched_ts_ns": fetched_ts_ns,
        "risk_id": _known((in_force or {}).get("bracket")), "max_notional": _known(pos.get("maxNotionalValue") or (in_force or {}).get("notionalCap")), "leverage": leverage,
        "margin_mode": _known(str(pos.get("marginType", "")).upper() or None), "position_trade_mode": _known(str(pos.get("marginType", "")).upper() or None),
        "auto_add_margin": _known(pos.get("isAutoAddMargin")), "maintenance_rate": _known((in_force or {}).get("maintMarginRatio")),
        "initial_rate": "UNKNOWN" if leverage == "UNKNOWN" or Decimal(leverage) <= 0 else str(Decimal(1) / Decimal(leverage)), "mark_price": _known(pos.get("markPrice")),
        # Binance charges maintenance by the position's notional bracket (the leverage only bounds the notional): the ladder is kept so the start-up check reads the bracket at the hard cap
        "maintenance_ladder": [[str(b.get("notionalCap")), str(b.get("maintMarginRatio"))] for b in rows],
    }
    out["unknown"] = sorted(k for k, v in out.items() if v == "UNKNOWN")
    return out


class BinanceSpotTestnetTransport(VenueTestnetTransport):
    venue = "BINANCE"
    STATUS = {
        "NEW": "NEW", "PARTIALLY_FILLED": "PARTIAL", "FILLED": "FILLED",
        "CANCELED": "CANCELLED", "PENDING_CANCEL": "CANCELLED",
        "EXPIRED": "CANCELLED", "EXPIRED_IN_MATCH": "CANCELLED",
        "REJECTED": "REJECTED",
    }

    def __init__(self, *, base_url: str = BINANCE_SPOT_TESTNET_URL, **kwargs: Any) -> None:
        super().__init__(base_url=base_url, **kwargs)

    def _signed(
        self, method: str, path: str, params: dict[str, Any], key: str, secret: bytes
    ) -> tuple[int, dict[str, Any]]:
        query = urlencode({
            **params, "recvWindow": self.recv_window_ms, "timestamp": self.clock_ms(),
        })
        signature = hmac.new(secret, query.encode(), hashlib.sha256).hexdigest()
        status, text = self.http(
            method, f"{self.base_url}{path}?{query}&signature={signature}",
            {"X-MBX-APIKEY": key}, None, self.timeout_seconds,
        )
        self.requests_sent += 1
        if status >= 500:
            raise ConnectionError(f"binance testnet HTTP {status}")
        try:
            payload = json.loads(text) if text else {}
        except json.JSONDecodeError as exc:
            raise ConnectionError("binance testnet returned non-JSON") from exc
        return status, payload

    def _events(self, payload: dict[str, Any], *, submit: bool) -> tuple[dict[str, Any], ...]:
        native_status = str(payload.get("status", ""))
        executed = Decimal(str(payload.get("executedQty", "0")))
        quote = Decimal(str(payload.get("cummulativeQuoteQty", "0")))
        average = quote / executed if executed else Decimal("0")
        common: dict[str, Any] = {
            "venue_order_id": str(payload.get("orderId", "")),
            "native_status": native_status,
        }
        venue_ms = payload.get("transactTime") or payload.get("updateTime")
        if venue_ms:
            common["event_ts_ns"] = int(venue_ms) * 1_000_000
        return map_order_state(
            self.STATUS.get(native_status, native_status), executed, average, common,
            submit=submit, ioc=str(payload.get("timeInForce", "")).upper() in ("IOC", "FOK"),
        )

    def submit(self, request, symbol, key, secret):
        params: dict[str, Any] = {
            "symbol": symbol, "side": request["side"],
            "quantity": decimal_text(request["quantity"]),
            "newClientOrderId": request["order_id"], "newOrderRespType": "FULL",
        }
        if request["order_type"] == "MARKET":
            params["type"] = "MARKET"
        elif request.get("post_only"):
            params.update(type="LIMIT_MAKER", price=decimal_text(request["price"]))
        else:
            params.update(
                type="LIMIT", timeInForce=request["time_in_force"],
                price=decimal_text(request["price"]),
            )
        params.update(self._stp_fields(request, "SPOT"))
        status, payload = self._signed("POST", "/api/v3/order", params, key, secret)
        if status != 200:
            return ({
                "event_type": "REJECTED",
                "reason": f"binance {payload.get('code')}: {payload.get('msg')}",
            },)
        return self._events(payload, submit=True)

    def query(self, request, symbol, key, secret):
        status, payload = self._signed("GET", "/api/v3/order", {
            "symbol": symbol, "origClientOrderId": request["order_id"],
        }, key, secret)
        if status == 400 and payload.get("code") == -2013:
            return ({"event_type": None, "reason": "order does not exist"},)
        if status != 200:
            raise ConnectionError(f"binance order query failed: {payload.get('msg')}")
        return self._events(payload, submit=False)

    def cancel(self, request, symbol, key, secret):
        status, payload = self._signed("DELETE", "/api/v3/order", {
            "symbol": symbol,
            "origClientOrderId": request.get("target_order_id") or request["order_id"],
        }, key, secret)
        if status == 400 and payload.get("code") in {-2011, -2013}:
            return ({"event_type": "REJECTED", "reason": "cancel target is not open"},)
        if status != 200:
            raise ConnectionError(f"binance cancel failed: {payload.get('msg')}")
        return self._events(payload, submit=False)


class BybitV5TestnetTransport(VenueTestnetTransport):
    venue = "BYBIT"
    STATUS = {
        "New": "NEW", "Created": "NEW", "Untriggered": "NEW",
        "PartiallyFilled": "PARTIAL", "Filled": "FILLED",
        "Cancelled": "CANCELLED", "PartiallyFilledCanceled": "CANCELLED",
        "Deactivated": "CANCELLED", "Rejected": "REJECTED",
    }

    def __init__(
        self, *, base_url: str = BYBIT_TESTNET_URL, category: str = "spot", **kwargs: Any
    ) -> None:
        super().__init__(base_url=base_url, **kwargs)
        self.category = category

    def _signed(
        self, method: str, path: str, key: str, secret: bytes, *,
        params: dict[str, Any] | None = None, body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        timestamp = str(self.clock_ms())
        recv_window = str(self.recv_window_ms)
        if method == "GET":
            payload_text = urlencode(params or {})
            url = f"{self.base_url}{path}?{payload_text}"
            data = None
        else:
            payload_text = json.dumps(body or {}, separators=(",", ":"))
            url = f"{self.base_url}{path}"
            data = payload_text.encode()
        signature = hmac.new(
            secret, (timestamp + key + recv_window + payload_text).encode(),
            hashlib.sha256,
        ).hexdigest()
        status, text = self.http(method, url, {
            "X-BAPI-API-KEY": key, "X-BAPI-TIMESTAMP": timestamp,
            "X-BAPI-RECV-WINDOW": recv_window, "X-BAPI-SIGN": signature,
            "X-BAPI-SIGN-TYPE": "2", "Content-Type": "application/json",
        }, data, self.timeout_seconds)
        self.requests_sent += 1
        if status >= 500 or status == 0:
            raise ConnectionError(f"bybit testnet HTTP {status}")
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ConnectionError("bybit testnet returned non-JSON") from exc

    def _state(self, order_link_id: str, symbol: str, key: str, secret: bytes):
        for path in ("/v5/order/realtime", "/v5/order/history"):
            payload = self._signed("GET", path, key, secret, params={
                "category": self.category, "symbol": symbol,
                "orderLinkId": order_link_id,
            })
            if payload.get("retCode") != 0:
                raise ConnectionError(f"bybit order query failed: {payload.get('retMsg')}")
            rows = payload.get("result", {}).get("list", [])
            if rows:
                row = rows[0]
                executed = Decimal(str(row.get("cumExecQty") or "0"))
                average = Decimal(str(row.get("avgPrice") or "0"))
                native_status = str(row.get("orderStatus", ""))
                common: dict[str, Any] = {
                    "venue_order_id": str(row.get("orderId", "")),
                    "native_status": native_status,
                    **({"stp_expired": True} if (row.get("rejectReason") in BYBIT_SMP_REASONS or row.get("cancelType") == BYBIT_SMP_CANCEL_TYPE) else {}),   # D9: Bybit self-match (V5 docs read 6 Dec; UNCONFIRMED live)
                }
                if row.get("updatedTime"):
                    common["event_ts_ns"] = int(row["updatedTime"]) * 1_000_000
                return self.STATUS.get(native_status, native_status), executed, average, common
        return None

    def submit(self, request, symbol, key, secret):
        body: dict[str, Any] = {
            "category": self.category, "symbol": symbol,
            "side": "Buy" if request["side"] == "BUY" else "Sell",
            "orderType": "Market" if request["order_type"] == "MARKET" else "Limit",
            "qty": decimal_text(request["quantity"]),
            "orderLinkId": request["order_id"],
        }
        if request["order_type"] != "MARKET":
            body["price"] = decimal_text(request["price"])
            body["timeInForce"] = "PostOnly" if request.get("post_only") else request["time_in_force"]
        body.update(self._order_extras(request))
        body.update(self._stp_fields(request, "SPOT" if self.category == "spot" else "PERP"))
        payload = self._signed("POST", "/v5/order/create", key, secret, body=body)
        if payload.get("retCode") != 0:
            return ({
                "event_type": "REJECTED",
                "reason": f"bybit {payload.get('retCode')}: {payload.get('retMsg')}",
            },)
        venue_order_id = str(payload.get("result", {}).get("orderId", ""))
        events: list[dict[str, Any]] = [
            {"event_type": "ACKNOWLEDGED", "venue_order_id": venue_order_id}
        ]
        resting = request["time_in_force"] == "GTC"
        for attempt in range(self.settle_queries):
            state = self._state(request["order_id"], symbol, key, secret)
            if state is not None:
                kind, executed, average, common = state
                terminal = kind in {"FILLED", "CANCELLED", "REJECTED"}
                if terminal or (resting and kind in {"NEW", "PARTIAL"}):
                    mapped = map_order_state(kind, executed, average, common, submit=True,
                                             ioc=not request.get("post_only") and str(request.get("time_in_force", "")).upper() in ("IOC", "FOK"))
                    events.extend(item for item in mapped if item["event_type"] != "ACKNOWLEDGED")
                    return tuple(events)
            if attempt + 1 < self.settle_queries:
                self.sleep(self.settle_interval_seconds)
        return tuple(events)

    def _order_extras(self, request: dict[str, Any]) -> dict[str, Any]:
        """Category-specific order fields (none for spot)."""
        return {}

    def _row(self, order_link_id: str, symbol: str, key: str, secret: bytes) -> dict[str, Any] | None:
        payload = self._signed("GET", "/v5/order/realtime", key, secret, params={"category": self.category, "symbol": symbol, "orderLinkId": order_link_id})
        rows = payload.get("result", {}).get("list", []) if payload.get("retCode") == 0 else []
        if not rows:                                   # F04: an order that just ended may already be in the history only
            payload = self._signed("GET", "/v5/order/history", key, secret, params={"category": self.category, "symbol": symbol, "orderLinkId": order_link_id})
            rows = payload.get("result", {}).get("list", []) if payload.get("retCode") == 0 else []
        return rows[0] if rows else None

    def amend(self, request, symbol, key, secret):
        """(e), owner 17 Nov: Bybit amend-order (POST /v5/order/amend) moves the SAME order: `qty` is the order's new TOTAL quantity (the REPLACE carries the quote's total) and `price` the new price; the
        venue keeps the order id and gives up its queue place. Linear perpetuals only (spot refuses, see the base class). The amend counts only when the venue shows the order at the new price:
        then REPLACED and the order live (ACKNOWLEDGED) are reported for the replacement id, which from then on is an alias of the venue order. A refused amend is REJECTED and the order is unchanged.
        An amend the venue accepted but does not show yet gives AMEND_ACCEPTED only (the OMS waits and queries; nothing is assumed)."""
        if self.category != "linear":
            return super().amend(request, symbol, key, secret)
        root, _base, _since = self._root(str(request["target_order_id"]))
        new_price = Decimal(str(request["price"]))
        payload = self._signed("POST", "/v5/order/amend", key, secret, body={
            "category": self.category, "symbol": symbol, "orderLinkId": root,
            "qty": decimal_text(request["quantity"]), "price": decimal_text(new_price),
        })
        code = payload.get("retCode")
        if code in (110001, 110008, 110010):            # order does not exist / already filled or cancelled
            return ({"event_type": "REJECTED", "reason": f"replace target is not open (bybit {code}: {payload.get('retMsg')})"},)
        if code != 0:
            return ({"event_type": "REJECTED", "reason": f"amend rejected, order unchanged: bybit {code}: {payload.get('retMsg')}"},)
        for attempt in range(self.settle_queries):
            row = self._row(root, symbol, key, secret)
            if row is not None and self.STATUS.get(str(row.get("orderStatus", ""))) in ("CANCELLED", "REJECTED"):
                why = str(row.get("rejectReason") or "")
                return amend_ended_events(str(request["target_order_id"]), Decimal(str(row.get("cumExecQty") or "0")), Decimal(str(row.get("avgPrice") or "0")),
                                          f"bybit rejectReason={why}" if "postonly" in why.lower() else None, f"bybit orderStatus={row.get('orderStatus')}, rejectReason={why or 'none'}")
            if row is not None and Decimal(str(row.get("price") or "0")) == new_price:
                executed = Decimal(str(row.get("cumExecQty") or "0"))
                self._aliases[str(request["order_id"])] = {"root": root, "base": executed, "since_ms": self.clock_ms()}
                status = self.STATUS.get(str(row.get("orderStatus", "")), "")
                live = {"event_type": "ACKNOWLEDGED", "venue_order_id": str(row.get("orderId", "")), "native_status": str(row.get("orderStatus", ""))}
                if status in ("NEW", "PARTIAL"):
                    return ({"event_type": "REPLACED"}, live)
                return ({"event_type": "REPLACED"},)    # it filled or ended right after the amend: the next query reports it
            if attempt + 1 < self.settle_queries:
                self.sleep(self.settle_interval_seconds)
        return ({"event_type": "AMEND_ACCEPTED"},)

    def query(self, request, symbol, key, secret):
        state = self._state(request["order_id"], symbol, key, secret)
        if state is None:
            # Bybit order visibility is eventually consistent: absence right
            # after a submit is not proof the venue never received the order.
            raise ConnectionError("order not visible at venue yet")
        kind, executed, average, common = state
        return map_order_state(kind, executed, average, common, submit=False)

    def cancel(self, request, symbol, key, secret):
        target = request.get("target_order_id") or request["order_id"]
        payload = self._signed("POST", "/v5/order/cancel", key, secret, body={
            "category": self.category, "symbol": symbol, "orderLinkId": target,
        })
        if payload.get("retCode") == 110001:
            return ({"event_type": "REJECTED", "reason": "cancel target is not open"},)
        if payload.get("retCode") != 0:
            raise ConnectionError(f"bybit cancel failed: {payload.get('retMsg')}")
        state = self._state(target, symbol, key, secret)
        if state is None:
            return ({"event_type": "CANCELLED"},)
        kind, executed, average, common = state
        return map_order_state(kind, executed, average, common, submit=False)


class BinanceFuturesTestnetTransport(BinanceSpotTestnetTransport):
    """Binance USDⓈ-M futures testnet (one-way position mode only)."""

    ORDER_PATH = "/fapi/v1/order"
    skip_ioc_fee_read = False       # 31 Dec (order F16b, step 1): operations.skip_ioc_fee_read, OFF (set by build_testnet_adapters)

    def __init__(self, *, base_url: str = BINANCE_FUTURES_TESTNET_URL, **kwargs: Any) -> None:
        super().__init__(base_url=base_url, **kwargs)

    def _events(self, payload: dict[str, Any], *, submit: bool) -> tuple[dict[str, Any], ...]:
        native_status = str(payload.get("status", ""))
        executed = Decimal(str(payload.get("executedQty") or "0"))
        average = Decimal(str(payload.get("avgPrice") or "0"))
        if not average and executed and payload.get("cumQuote"):
            average = Decimal(str(payload["cumQuote"])) / executed
        common: dict[str, Any] = {
            "venue_order_id": str(payload.get("orderId", "")),
            "native_status": native_status,
        }
        venue_ms = payload.get("updateTime") or payload.get("time")
        if venue_ms:
            common["event_ts_ns"] = int(venue_ms) * 1_000_000
        if executed and getattr(self, "_fills", None) is not None:
            common.update(self._fills)
        return map_order_state(
            self.STATUS.get(native_status, native_status), executed, average, common, submit=submit, ioc=str(payload.get("timeInForce", "")).upper() in ("IOC", "FOK"),
        )

    def _fill_details(self, symbol: str, order_id: Any, key: str, secret: bytes) -> dict[str, Any]:
        """Maker/taker and venue commission per fill (``/fapi/v1/userTrades``)."""
        status, rows = self._signed("GET", "/fapi/v1/userTrades",
                                    {"symbol": symbol, "orderId": order_id}, key, secret)
        if status != 200 or not isinstance(rows, list):
            return {}
        if self._fill_since_ms is not None:              # (e): an amended order's own fills only (the earlier ones belong to the old order of the lineage)
            rows = [row for row in rows if int(row.get("time") or 0) >= self._fill_since_ms]
        return {
            "liquidity": _liquidity([bool(row.get("maker")) for row in rows]),
            "venue_commission": [
                {"commission": str(row.get("commission")), "asset": str(row.get("commissionAsset")),
                 "qty": str(row.get("qty")), "maker": bool(row.get("maker"))}
                for row in rows
            ],
        }

    def _with_fills(self, payload: dict[str, Any], symbol: str, key: str, secret: bytes, *, submit: bool):
        self._fills = (
            self._fill_details(symbol, payload.get("orderId"), key, secret)
            if Decimal(str(payload.get("executedQty") or "0")) else None
        )
        try:
            return self._events(payload, submit=submit)
        finally:
            self._fills = None

    def submit(self, request, symbol, key, secret):
        params: dict[str, Any] = {
            "symbol": symbol, "side": request["side"],
            "quantity": decimal_text(request["quantity"]),
            "newClientOrderId": request["order_id"], "newOrderRespType": "RESULT",
        }
        if request.get("reduce_only"):
            params["reduceOnly"] = "true"          # one-way mode only (verified at start-up)
        if request["order_type"] == "MARKET":
            params["type"] = "MARKET"
        else:
            params.update(
                type="LIMIT", price=decimal_text(request["price"]),
                timeInForce="GTX" if request.get("post_only") else request["time_in_force"],
            )
        if not request.get("post_only"):                 # part 5: Binance USD-M applies STP with IOC, GTC or GTD only (capabilities note); a GTX order is sent without the field (ASSUMED harmless)
            params.update(self._stp_fields(request, "PERP"))
        status, payload = self._signed("POST", self.ORDER_PATH, params, key, secret)
        if status != 200:
            return ({"event_type": "REJECTED",
                     "reason": f"binance {payload.get('code')}: {payload.get('msg')}"},)
        if self.skip_ioc_fee_read and request["time_in_force"] == "IOC" and not request.get("post_only"):
            return self._events(payload, submit=True)        # no second request: an IOC can only be a taker (the OMS says so itself, LIQUIDITY_FROM_IOC) and nothing reads the commission
        return self._with_fills(payload, symbol, key, secret, submit=True)

    def amend(self, request, symbol, key, secret):
        """(e), owner 17 Nov: Binance USD-M modify-order (PUT /fapi/v1/order) moves the SAME order (LIMIT orders; the venue re-queues it): symbol, side, the order's new TOTAL quantity and price,
        addressed by the original client id. Counted only when the venue's answer shows the new price: then REPLACED and the order live; the replacement id becomes an alias of the venue order.
        A refused modify is REJECTED and the order is unchanged. A GTX (post-only) order CAN be modified (17 Nov drill); a modify to a crossing price ended it (F04: reported at once, see amend_ended_events)."""
        root, _base, _since = self._root(str(request["target_order_id"]))
        new_price = Decimal(str(request["price"]))
        status, payload = self._signed("PUT", self.ORDER_PATH, {
            "symbol": symbol, "origClientOrderId": root, "side": request["side"],
            "quantity": decimal_text(request["quantity"]), "price": decimal_text(new_price),
        }, key, secret)
        if status == 400 and payload.get("code") in (-2011, -2013):
            return ({"event_type": "REJECTED", "reason": f"replace target is not open (binance {payload.get('code')}: {payload.get('msg')})"},)
        cross = f"binance code={payload.get('code')} msg={payload.get('msg')}" if status != 200 and (payload.get("code") == -5022 or "post only" in str(payload.get("msg", "")).lower()) else None
        if status == 200 and self.STATUS.get(str(payload.get("status", ""))) in ("CANCELLED", "REJECTED"):
            return amend_ended_events(str(request["target_order_id"]), Decimal(str(payload.get("executedQty") or "0")), Decimal(str(payload.get("avgPrice") or "0")), None,
                                      f"binance status={payload.get('status')}, timeInForce={payload.get('timeInForce')}")
        if status != 200:
            if cross is not None:                      # F04: the venue says the post-only amend would take liquidity: did it END the order? (Binance UNVERIFIED until the drill) the order's own record answers
                q_status, row = self._signed("GET", self.ORDER_PATH, {"symbol": symbol, "origClientOrderId": root}, key, secret)
                if q_status == 200 and self.STATUS.get(str(row.get("status", ""))) in ("CANCELLED", "REJECTED"):
                    return amend_ended_events(str(request["target_order_id"]), Decimal(str(row.get("executedQty") or "0")), Decimal(str(row.get("avgPrice") or "0")), cross,
                                              f"binance status={row.get('status')}")
            return ({"event_type": "REJECTED", "reason": f"amend rejected, order unchanged: binance {payload.get('code')}: {payload.get('msg')}"},)
        if Decimal(str(payload.get("price") or "0")) != new_price:
            return ({"event_type": "AMEND_ACCEPTED"},)
        executed = Decimal(str(payload.get("executedQty") or "0"))
        self._aliases[str(request["order_id"])] = {"root": root, "base": executed, "since_ms": self.clock_ms()}
        kind = self.STATUS.get(str(payload.get("status", "")), "")
        live = {"event_type": "ACKNOWLEDGED", "venue_order_id": str(payload.get("orderId", "")), "native_status": str(payload.get("status", ""))}
        return ({"event_type": "REPLACED"}, live) if kind in ("NEW", "PARTIAL") else ({"event_type": "REPLACED"},)

    def query(self, request, symbol, key, secret):
        status, payload = self._signed("GET", self.ORDER_PATH, {
            "symbol": symbol, "origClientOrderId": request["order_id"],
        }, key, secret)
        if status == 400 and payload.get("code") == -2013:
            return ({"event_type": None, "reason": "order does not exist"},)
        if status != 200:
            raise ConnectionError(f"binance futures order query failed: {payload.get('msg')}")
        return self._with_fills(payload, symbol, key, secret, submit=False)

    def cancel(self, request, symbol, key, secret):
        status, payload = self._signed("DELETE", self.ORDER_PATH, {
            "symbol": symbol,
            "origClientOrderId": request.get("target_order_id") or request["order_id"],
        }, key, secret)
        if status == 400 and payload.get("code") in {-2011, -2013}:
            return ({"event_type": "REJECTED", "reason": "cancel target is not open"},)
        if status != 200:
            raise ConnectionError(f"binance futures cancel failed: {payload.get('msg')}")
        return self._events(payload, submit=False)

    # ---- account snapshot (owner 13 Nov) --------------------------------------------------------------------------------------------------------
    POSITION_PATH = "/fapi/v2/positionRisk"       # signed positionAmt, positionSide BOTH in one-way mode: from the venue's v2 shape, to be confirmed in the testnet drill (a wrong sign shows as venue_position_differs, never as a silent pass)
    TRADES_PAGE = 1000

    def _list(self, path: str, params: dict[str, Any], key: str, secret: bytes) -> list[dict[str, Any]]:
        status, rows = self._signed("GET", path, params, key, secret)
        if status != 200 or not isinstance(rows, list):
            message = rows.get("msg") if isinstance(rows, dict) else rows
            raise ConnectionError(f"binance futures {path} failed: {message}")
        return rows

    def _trades(self, symbol: str, windows: list[tuple[int, int]], key: str, secret: bytes) -> dict[Any, dict[str, Any]]:
        """Every trade of the symbol in the windows, by the venue's trade id. A window is paged forward by moving its start to the last trade's time (the id de-duplicates the overlap); a full page that adds
        nothing new means more trades share one millisecond than a page holds, which cannot be paged past: raised, not truncated."""
        seen: dict[Any, dict[str, Any]] = {}
        for start, end in windows:
            cursor = start
            for _ in range(self.SNAPSHOT_MAX_PAGES):
                rows = self._list("/fapi/v1/userTrades", {"symbol": symbol, "startTime": cursor, "endTime": end, "limit": self.TRADES_PAGE}, key, secret)
                new = [row for row in rows if row["id"] not in seen]
                seen.update({row["id"]: row for row in rows})
                if len(rows) < self.TRADES_PAGE:
                    break
                if not new:
                    raise ConnectionError("binance futures userTrades page did not advance")
                cursor = max(int(row["time"]) for row in rows)
            else:
                raise ConnectionError("binance futures userTrades paging did not end")
        return seen

    FEE_RATE_PATH = "/fapi/v1/commissionRate"      # UNVERIFIED against the venue's docs in this session (the docs page was truncated before the section); confirmed in the testnet drill. Fails closed on any other shape.

    def account_fee_rate(self, request, symbol, key, secret) -> dict[str, Any]:
        """The account's own maker/taker commission rate for the symbol (a signed GET, read-only): fractions as text (0.0002 = 2 bps). Any status or shape other than the expected one raises."""
        status, row = self._signed("GET", self.FEE_RATE_PATH, {"symbol": symbol}, key, secret)
        if status != 200 or not isinstance(row, dict) or str(row.get("symbol")) != symbol or "makerCommissionRate" not in row or "takerCommissionRate" not in row:
            message = row.get("msg") if isinstance(row, dict) else row
            raise ConnectionError(f"binance futures {self.FEE_RATE_PATH} failed or returned an unexpected shape: {message}")
        return {"event_type": "ACCOUNT_FEE_RATE", "maker_rate": str(row["makerCommissionRate"]), "taker_rate": str(row["takerCommissionRate"])}

    def account_snapshot(self, request, key, secret) -> dict[str, Any]:
        """The account as the venue holds it: orders (open ones, and every order created in the window, closed or not) keyed by the CLIENT order id, executions since `since_ns` keyed by the venue's trade id and
        tied to the client id through the order, and the one-way position per instrument (signed). Read-only. A trade whose order the venue did not list is fetched once by its venue id; if that fails too its
        order id is `venue-order:<id>`, which the OMS flags as an execution for an unknown order (the gate stays closed)."""
        now_ms = self.clock_ms()
        windows = self._snapshot_windows(int(request["since_ns"]) // 1_000_000, now_ms)
        orders: dict[str, dict[str, Any]] = {}
        client_of: dict[Any, str] = {}
        executions: list[dict[str, Any]] = []
        positions: dict[str, str] = {}
        for instrument_id, symbol in sorted(self.symbols.items()):
            rows = list(self._list("/fapi/v1/openOrders", {"symbol": symbol}, key, secret))
            for start, end in windows:
                page = self._list("/fapi/v1/allOrders", {"symbol": symbol, "startTime": start, "endTime": end, "limit": 1000}, key, secret)
                if len(page) >= 1000:                                              # a full page may be a truncated one, and the next page is not asked for: raised, never a partial account
                    raise ConnectionError("binance futures allOrders returned a full page for one window: more orders than a page holds")
                rows += page
            by_venue_id: dict[Any, dict[str, Any]] = {}
            for row in rows:
                if str(row.get("symbol", symbol)) != symbol:
                    raise ConnectionError(f"binance futures returned an order for {row.get('symbol')} on the {symbol} query")
                client_of[row["orderId"]] = str(row["clientOrderId"])
                by_venue_id[row["orderId"]] = row                                  # the same order from openOrders and allOrders is one order
            trades = self._trades(symbol, windows, key, secret)
            fees: dict[Any, Decimal] = {}
            fees_other: dict[Any, dict[str, Decimal]] = {}                         # 15 Oct item 4: a commission in another asset (BNB) is kept in that asset, never summed as USDT
            for trade in trades.values():
                fee = normalise_venue_fee("BINANCE", trade.get("commission") or "0", trade.get("commissionAsset"), normalise=self.fee_normaliser)
                fees[trade["orderId"]] = fees.get(trade["orderId"], Decimal("0")) + fee.cost_quote
                if fee.flags:
                    other = fees_other.setdefault(trade["orderId"], {})
                    other[fee.asset] = other.get(fee.asset, Decimal("0")) + fee.amount_in_asset
            for venue_id, row in by_venue_id.items():
                native = str(row.get("status", ""))
                state = self.STATUS.get(native)
                if state is None:
                    raise ConnectionError(f"unmapped venue order state {native!r}")
                executed = Decimal(str(row.get("executedQty") or "0"))
                average = Decimal(str(row.get("avgPrice") or "0"))
                if not average and executed and row.get("cumQuote"):
                    average = Decimal(str(row["cumQuote"])) / executed
                orders[str(row["clientOrderId"])] = {
                    "order_id": str(row["clientOrderId"]), "venue_order_id": str(venue_id), "instrument_id": instrument_id, "state": state,
                    "filled_quantity": decimal_text(executed), "average_price": decimal_text(average), "fee": decimal_text(fees.get(venue_id, Decimal("0"))),
                    "observed_ts_ns": int(row.get("updateTime") or row.get("time") or now_ms) * 1_000_000,
                }
                if venue_id in fees_other:
                    orders[str(row["clientOrderId"])].update(_fee_other_keys(fees_other[venue_id]))
            for trade in sorted(trades.values(), key=lambda t: (int(t["time"]), int(t["id"]))):
                venue_id = trade["orderId"]
                if venue_id not in client_of:                                      # an order older than the window that this trade belongs to: ask for it by its venue id
                    status, payload = self._signed("GET", self.ORDER_PATH, {"symbol": symbol, "orderId": venue_id}, key, secret)
                    if status == 200 and isinstance(payload, dict) and payload.get("clientOrderId"):
                        client_of[venue_id] = str(payload["clientOrderId"])
                executions.append({
                    "execution_id": str(trade["id"]), "order_id": client_of.get(venue_id, f"venue-order:{venue_id}"), "instrument_id": instrument_id,
                    "quantity": decimal_text(trade["qty"]), "price": decimal_text(trade["price"]), "ts_ns": int(trade["time"]) * 1_000_000,
                    **_fee_keys("BINANCE", trade.get("commission") or "0", trade.get("commissionAsset"), normalise=self.fee_normaliser),
                })
            amount = Decimal("0")
            for row in self._list(self.POSITION_PATH, {"symbol": symbol}, key, secret):
                size = Decimal(str(row.get("positionAmt") or "0"))
                if size and str(row.get("positionSide", "BOTH")) != "BOTH":
                    raise ValueError("binance futures position is in hedge mode (positionSide LONG/SHORT); the platform trades one-way mode only")
                amount += size
            positions[instrument_id] = decimal_text(amount)
        return {"event_type": "ACCOUNT_SNAPSHOT", "orders": list(orders.values()), "executions": executions, "positions": positions, "fetched_ts_ns": now_ms * 1_000_000}

    def account_rules(self, request, symbol, key, secret) -> dict[str, Any]:
        """F07: the account's effective rules (read-only): the account's leverage brackets and the position-risk row. Raw payloads only on `record_raw` (see the Bybit transport)."""
        status, brackets = self._signed("GET", "/fapi/v1/leverageBracket", {"symbol": symbol}, key, secret)
        if status != 200:
            raise ConnectionError(f"binance futures leverageBracket failed: {brackets.get('msg') if isinstance(brackets, dict) else brackets}")
        status, rows = self._signed("GET", "/fapi/v2/positionRisk", {"symbol": symbol}, key, secret)
        if status != 200:
            raise ConnectionError(f"binance futures positionRisk failed: {rows.get('msg') if isinstance(rows, dict) else rows}")
        fetched = max((int(r.get("updateTime", 0)) for r in rows if isinstance(r, dict)), default=0) * 1_000_000 if isinstance(rows, list) else 0
        rules = account_rules_binance(brackets, rows, symbol, fetched or None)
        return {"event_type": "ACCOUNT_RULES", "rules": rules, **({"raw": {"leverage_bracket": brackets, "position_risk": rows}} if request.get("record_raw") else {})}

    def account_risk_tiers(self, request, symbol, key, secret) -> dict[str, Any]:
        status, payload = self._signed("GET", "/fapi/v1/leverageBracket", {"symbol": symbol}, key, secret)
        if status != 200:
            raise ConnectionError(f"binance futures leverageBracket failed: {payload.get('msg') if isinstance(payload, dict) else payload}")
        return {"event_type": "ACCOUNT_RISK_TIERS", "tiers": risk_tier_rows_binance(payload, symbol), "source": "BINANCE /fapi/v1/leverageBracket (account read)"}

    def cancel_all_after(self, request, symbol, key, secret) -> dict[str, Any]:
        """15 Oct item 1: POST /fapi/v1/countdownCancelAll (per symbol; countdownTime in ms; each call replaces the countdown, 0 stops it; docs read 3 Dec). Raises on any refusal."""
        window = float(request["window_s"])
        status, payload = self._signed("POST", "/fapi/v1/countdownCancelAll", {"symbol": symbol, "countdownTime": int(round(window * 1000))}, key, secret)
        if status != 200 or not isinstance(payload, dict) or "code" in payload and int(payload.get("code") or 0) < 0:
            raise ConnectionError(f"binance countdownCancelAll refused: HTTP {status} {str(payload)[:80]}")
        return {"event_type": "CANCEL_ALL_AFTER_ARMED", "venue": self.venue, "window_s": window, "scope": "symbol", "venue_countdown_ms": payload.get("countdownTime"),
                "label": "countdownCancelAll per symbol (docs read 3 Dec)"}

    def verify_account(self, request, symbol, key, secret):
        status, payload = self._signed("GET", "/fapi/v1/positionSide/dual", {}, key, secret)
        if status != 200:
            raise ConnectionError(f"binance futures position-mode query failed: {payload.get('msg')}")
        if payload.get("dualSidePosition") is not False:
            raise ValueError("binance futures account is in hedge mode; the platform trades one-way mode only "
                             "(change it in the account, not from code)")
        event = {"event_type": "ACCOUNT_VERIFIED", "market": "linear", "position_mode": "ONE_WAY",
                 "margin_mode": "NOT_VERIFIED (per-symbol margin type not checked)", "reduce_only_accepted": REDUCE_ONLY_NOTE}
        if request.get("expected_margin_mode") is not None or request.get("expected_leverage") is not None:
            # owner 16 Nov (limit A8): the per-symbol margin type and leverage from GET /fapi/v2/positionRisk (signed; a row per symbol, flat or not)
            status, rows = self._signed("GET", "/fapi/v2/positionRisk", {"symbol": symbol}, key, secret)
            row = next((r for r in rows if str(r.get("symbol")) == symbol), None) if status == 200 and isinstance(rows, list) else None
            if row is None:
                raise ConnectionError("binance futures positionRisk returned no row for the symbol: margin type and leverage cannot be verified")
            margin = str(row.get("marginType", "")).lower()
            leverage = int(Decimal(str(row.get("leverage", "0"))))
            expected_mode, expected_leverage = request.get("expected_margin_mode"), request.get("expected_leverage")
            if expected_mode is not None and margin != str(expected_mode).lower():
                raise ValueError(f"binance futures margin type is {margin or 'unknown'}, the profile expects {expected_mode}; change it in the account, not from code")
            if expected_leverage is not None and leverage != int(expected_leverage):
                raise ValueError(f"binance futures leverage for {symbol} is {leverage}, the profile expects {expected_leverage}; change it in the account, not from code")
            event.update(margin_mode=margin.upper(), leverage=leverage)
        return (event,)


class BybitV5LinearTestnetTransport(BybitV5TestnetTransport):
    """Bybit v5 linear perpetuals on the testnet (one-way position mode only)."""

    MARGIN_MODES = {"CROSS": "REGULAR_MARGIN", "ISOLATED": "ISOLATED_MARGIN"}

    def __init__(self, *, expected_margin_mode: str | None = None, **kwargs: Any) -> None:
        kwargs.setdefault("category", "linear")
        super().__init__(**kwargs)
        self.expected_margin_mode = expected_margin_mode

    def _order_extras(self, request: dict[str, Any]) -> dict[str, Any]:
        extras: dict[str, Any] = {"positionIdx": 0}          # one-way mode (verified at start-up)
        if request.get("reduce_only"):
            extras["reduceOnly"] = True
        return extras

    def submit(self, request, symbol, key, secret):
        events = super().submit(request, symbol, key, secret)
        return self._add_liquidity(events, request["order_id"], key, secret)

    def query(self, request, symbol, key, secret):
        return self._add_liquidity(super().query(request, symbol, key, secret), request["order_id"], key, secret)

    def _add_liquidity(self, events, order_link_id: str, key: str, secret: bytes):
        if not any(Decimal(str(e.get("cumulative_filled_quantity") or "0")) for e in events):
            return events
        payload = self._signed("GET", "/v5/execution/list", key, secret, params={
            "category": self.category, "orderLinkId": order_link_id,
        })
        rows = payload.get("result", {}).get("list", []) if payload.get("retCode") == 0 else []
        if self._fill_since_ms is not None:              # (e): an amended order's own fills only
            rows = [r for r in rows if int(r.get("execTime") or 0) >= self._fill_since_ms]
        if not rows:
            return events
        liquidity = _liquidity([str(r.get("isMaker")).lower() == "true" for r in rows])
        commission = [{"commission": str(r.get("execFee")), "asset": str(r.get("feeCurrency", "")),
                       "qty": str(r.get("execQty")), "maker": str(r.get("isMaker")).lower() == "true"}
                      for r in rows]
        return tuple(
            {**e, "liquidity": liquidity, "venue_commission": commission}
            if Decimal(str(e.get("cumulative_filled_quantity") or "0")) else e
            for e in events
        )

    # ---- account snapshot (owner 13 Nov) --------------------------------------------------------------------------------------------------------
    def _all_pages(self, path: str, key: str, secret: bytes, params: dict[str, Any]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        cursor = ""
        for _ in range(self.SNAPSHOT_MAX_PAGES):
            payload = self._signed("GET", path, key, secret, params={**params, **({"cursor": cursor} if cursor else {})})
            if payload.get("retCode") != 0:
                raise ConnectionError(f"bybit {path} failed: {payload.get('retMsg')}")
            result = payload.get("result", {})
            rows += result.get("list", [])
            cursor = str(result.get("nextPageCursor") or "")
            if not cursor:
                return rows
        raise ConnectionError(f"bybit {path} paging did not end")

    RECENT_CLOSED_MAX = 500          # Bybit v5: /v5/order/realtime with openOnly=1 returns at most the 500 most recent closed orders

    def _recent_closed_orders(self, symbol: str, key: str, secret: bytes, since_ms: int) -> list[dict[str, Any]]:
        """Owner 23 Nov (read-only testnet check, out/integration/tokyo_vm/bybit_history_check/): Bybit's /v5/order/history did not show a Cancelled order with no fill in any window (0 of the drill's 6,
        9 h after), while /v5/order/realtime with openOnly=1 showed all 6. So the snapshot also reads that list (closed orders updated since `since_ms`). The list holds at most the 500 most recent
        closed orders: when it is full and its oldest row is newer than `since_ms`, closed orders may be missing, and the snapshot is REFUSED (ValueError: the restart gate stays closed), never taken as complete."""
        rows = self._all_pages("/v5/order/realtime", key, secret, {"category": self.category, "symbol": symbol, "openOnly": 1, "limit": 50})
        stamp = lambda r: int(r.get("updatedTime") or r.get("createdTime") or 0)
        if len(rows) >= self.RECENT_CLOSED_MAX and min((stamp(r) for r in rows), default=0) > since_ms:
            raise ValueError(f"bybit recent closed orders: the list is full ({len(rows)}) and does not reach back to the snapshot start; closed orders may be missing")
        return [r for r in rows if stamp(r) >= since_ms]

    def account_fee_rate(self, request, symbol, key, secret) -> dict[str, Any]:
        """The account's own maker/taker fee rate for the symbol: GET /v5/account/fee-rate (category, symbol; verified against the venue's docs 14 Nov 2026: result.list rows with symbol, takerFeeRate, makerFeeRate).
        The docs do not state the unit; the rates are read as fractions (0.0002 = 2 bps) and a value that is not a fraction below 1 raises. Read-only."""
        payload = self._signed("GET", "/v5/account/fee-rate", key, secret, params={"category": self.category, "symbol": symbol})
        if payload.get("retCode") != 0:
            raise ConnectionError(f"bybit /v5/account/fee-rate failed: {payload.get('retMsg')}")
        rows = [r for r in payload.get("result", {}).get("list", []) if str(r.get("symbol")) == symbol]
        if len(rows) != 1 or "makerFeeRate" not in rows[0] or "takerFeeRate" not in rows[0]:
            raise ConnectionError(f"bybit /v5/account/fee-rate returned no single row for {symbol}")
        maker, taker = str(rows[0]["makerFeeRate"]), str(rows[0]["takerFeeRate"])
        if abs(Decimal(maker)) >= 1 or abs(Decimal(taker)) >= 1:
            raise ConnectionError("bybit /v5/account/fee-rate returned a rate of 1 or more: not a fraction, the unit is unconfirmed")
        return {"event_type": "ACCOUNT_FEE_RATE", "maker_rate": maker, "taker_rate": taker}

    def account_snapshot(self, request, key, secret) -> dict[str, Any]:
        """The account as the venue holds it (see the Binance transport): orders keyed by `orderLinkId` (the client id this platform sent; an order placed another way has none and is reported as
        `venue-order:<id>`, which the OMS flags), the open orders plus the order history of each window, executions (execType Trade only) since `since_ns` keyed by `execId`, and the one-way position per
        instrument, signed (Buy positive, Sell negative). Limits used: history and executions are asked in windows under 7 days with cursor paging (50 orders / 100 executions a page); Bybit keeps a
        Cancelled, Rejected or Deactivated order with no fill only 24 hours, so a plan whose only order was cancelled with no fill more than a day before the restart cannot be shown by the venue and stays unreconciled.
        Owner 23 Nov: the testnet's /v5/order/history showed no such order at all, so the recent closed orders (/v5/order/realtime openOnly=1) are read too (`_recent_closed_orders`)."""
        now_ms = self.clock_ms()
        windows = self._snapshot_windows(int(request["since_ns"]) // 1_000_000, now_ms)
        orders: dict[str, dict[str, Any]] = {}
        executions: dict[str, dict[str, Any]] = {}
        positions: dict[str, str] = {}
        for instrument_id, symbol in sorted(self.symbols.items()):
            rows = self._all_pages("/v5/order/realtime", key, secret, {"category": self.category, "symbol": symbol, "limit": 50})
            for start, end in windows:
                rows += self._all_pages("/v5/order/history", key, secret, {"category": self.category, "symbol": symbol, "startTime": start, "endTime": end, "limit": 50})
            rows += self._recent_closed_orders(symbol, key, secret, windows[0][0] if windows else now_ms)
            for row in rows:
                native = str(row.get("orderStatus", ""))
                state = self.STATUS.get(native)
                if state is None:
                    raise ConnectionError(f"unmapped venue order state {native!r}")
                client_id = str(row.get("orderLinkId") or f"venue-order:{row.get('orderId')}")
                updated = int(row.get("updatedTime") or row.get("createdTime") or now_ms)
                if client_id in orders and int(orders[client_id]["observed_ts_ns"]) >= updated * 1_000_000:
                    continue                                                      # the same order from the open list and the history: the later report wins
                executed = Decimal(str(row.get("cumExecQty") or "0"))
                fee_amount, fee_asset, fee_other = bybit_order_fee(row)               # 7 Dec (5b): cumFeeDetail first (V5 docs: cumExecFee deprecated for linear), cumExecFee else
                orders[client_id] = {
                    "order_id": client_id, "venue_order_id": str(row.get("orderId", "")), "instrument_id": instrument_id,
                    "state": state,
                    "filled_quantity": decimal_text(executed), "average_price": decimal_text(row.get("avgPrice") or "0"),
                    **_fee_keys("BYBIT", fee_amount or "0", fee_asset, normalise=self.fee_normaliser), "observed_ts_ns": updated * 1_000_000,
                    **(_fee_other_keys(fee_other) if fee_other else {}),            # 7 Dec (5b): cumFeeDetail's non-quote currencies, kept apart
                }
            for start, end in windows:
                for row in self._all_pages("/v5/execution/list", key, secret, {"category": self.category, "symbol": symbol, "startTime": start, "endTime": end, "limit": 100}):
                    if str(row.get("execType", "Trade")) != "Trade":
                        continue                                                  # funding, fee and delivery rows are not fills
                    executions[str(row["execId"])] = {
                        "execution_id": str(row["execId"]), "order_id": str(row.get("orderLinkId") or f"venue-order:{row.get('orderId')}"), "instrument_id": instrument_id,
                        "quantity": decimal_text(row["execQty"]), "price": decimal_text(row["execPrice"]), "ts_ns": int(row["execTime"]) * 1_000_000,
                        **_fee_keys("BYBIT", row.get("execFee") or "0", row.get("feeCurrency"), normalise=self.fee_normaliser),
                    }
            amount = Decimal("0")
            for row in self._all_pages("/v5/position/list", key, secret, {"category": self.category, "symbol": symbol, "limit": 200}):
                size = Decimal(str(row.get("size") or "0"))
                if size and int(row.get("positionIdx", 0)) != 0:
                    raise ValueError("bybit position is in hedge (both-side) mode; the platform trades one-way mode only")
                amount += size if str(row.get("side")) == "Buy" else -size if str(row.get("side")) == "Sell" else Decimal("0")
            positions[instrument_id] = decimal_text(amount)
        return {"event_type": "ACCOUNT_SNAPSHOT", "orders": list(orders.values()),
                "executions": sorted(executions.values(), key=lambda e: (e["ts_ns"], e["execution_id"])), "positions": positions, "fetched_ts_ns": now_ms * 1_000_000}

    def account_rules(self, request, symbol, key, secret) -> dict[str, Any]:
        """F07: the account's effective rules (read-only): position info, the account's margin mode and the symbol ladder. The raw payloads are returned beside the parsed rules ONLY when the request asks
        (`record_raw`, the drill's fixture recording, which redacts them before anything is written); they are never logged."""
        positions = self._signed("GET", "/v5/position/list", key, secret, params={"category": self.category, "symbol": symbol})
        info = self._signed("GET", "/v5/account/info", key, secret, params={})
        ladder = self._signed("GET", "/v5/market/risk-limit", key, secret, params={"category": self.category, "symbol": symbol})
        fetched = int(positions.get("time", 0)) * 1_000_000 if isinstance(positions, dict) and positions.get("time") else None
        rules = account_rules_bybit(positions, info, ladder, symbol, fetched)
        return {"event_type": "ACCOUNT_RULES", "rules": rules, **({"raw": {"position_list": positions, "account_info": info, "risk_limit": ladder}} if request.get("record_raw") else {})}

    def account_risk_tiers(self, request, symbol, key, secret) -> dict[str, Any]:
        payload = self._signed("GET", "/v5/market/risk-limit", key, secret, params={"category": self.category, "symbol": symbol})
        return {"event_type": "ACCOUNT_RISK_TIERS", "tiers": risk_tier_rows_bybit(payload, symbol), "source": "BYBIT /v5/market/risk-limit (symbol tier ladder)"}

    def cancel_all_after(self, request, symbol, key, secret) -> dict[str, Any]:
        """15 Oct item 1: POST /v5/order/disconnected-cancel-all {timeWindow 3-300 s, product DERIVATIVES} (account level; docs read 3 Dec). Institutional accounts only, and it
        triggers on a private-websocket disconnect with the "dcp" topic subscribed, which this build does not subscribe: UNVERIFIED until a drill on an eligible account."""
        window = float(request["window_s"])
        payload = self._signed("POST", "/v5/order/disconnected-cancel-all", key, secret, body={"timeWindow": int(round(window)), "product": "DERIVATIVES"})
        if not isinstance(payload, dict) or int(payload.get("retCode", -1)) != 0:
            raise ConnectionError(f"bybit disconnected-cancel-all refused: {str(payload)[:80]}")
        return {"event_type": "CANCEL_ALL_AFTER_ARMED", "venue": self.venue, "window_s": window, "scope": "account (DERIVATIVES)",
                "label": "DCP (docs read 3 Dec): institutional accounts only; dcp websocket topic not subscribed by this build: UNVERIFIED"}

    def verify_account(self, request, symbol, key, secret):
        info = self._signed("GET", "/v5/account/info", key, secret, params={})
        if info.get("retCode") != 0:
            raise ConnectionError(f"bybit account info failed: {info.get('retMsg')}")
        margin_mode = str(info.get("result", {}).get("marginMode", ""))
        expected = self.MARGIN_MODES.get(str(request.get("expected_margin_mode") or self.expected_margin_mode or "").upper())
        if expected and margin_mode != expected:
            raise ValueError(f"bybit account margin mode {margin_mode} does not match the configured "
                             f"{self.expected_margin_mode} ({expected}); change it in the account, not from code")
        positions = self._signed("GET", "/v5/position/list", key, secret,
                                 params={"category": self.category, "symbol": symbol})
        if positions.get("retCode") != 0:
            raise ConnectionError(f"bybit position list failed: {positions.get('retMsg')}")
        modes = {int(row.get("positionIdx", 0)) for row in positions.get("result", {}).get("list", [])}
        if modes - {0}:
            raise ValueError("bybit position is in hedge (both-side) mode; the platform trades one-way mode only")
        event = {"event_type": "ACCOUNT_VERIFIED", "market": "linear", "position_mode": "ONE_WAY",
                 "margin_mode": margin_mode or "UNKNOWN", "reduce_only_accepted": REDUCE_ONLY_NOTE}
        expected_leverage = request.get("expected_leverage")
        if expected_leverage is not None:                                  # owner 16 Nov (limit A8): the symbol's leverage from the same position list
            rows = [r for r in positions.get("result", {}).get("list", []) if str(r.get("symbol")) == symbol]
            if not rows or not str(rows[0].get("leverage", "")).strip():
                raise ConnectionError("bybit position list returned no leverage for the symbol: it cannot be verified")
            leverage = int(Decimal(str(rows[0]["leverage"])))
            if leverage != int(expected_leverage):
                raise ValueError(f"bybit leverage for {symbol} is {leverage}, the profile expects {expected_leverage}; change it in the account, not from code")
            event["leverage"] = leverage
        return (event,)

def okx_client_order_id(order_id: str) -> str:
    """K3: the OKX `clOrdId` of a core order id. OKX allows at most 32 alphanumeric characters; the core ids are UUIDs (36 with hyphens), so the clOrdId is the UUID's 32 hex digits, a 1:1 map
    (okx_order_id_of is its inverse). A core id that is not a UUID is refused before anything is sent."""
    import uuid
    try:
        return uuid.UUID(str(order_id)).hex
    except ValueError as exc:
        raise ValueError(f"OKX clOrdId needs a UUID order id (32 hex digits); refusing {order_id!r}") from exc


def okx_order_id_of(client_order_id: str) -> str:
    """The core order id of an OKX `clOrdId` (32 hex digits -> the canonical UUID text); anything else is returned unchanged, so it matches no OMS order (counted, never ingested)."""
    import uuid
    text = str(client_order_id or "")
    if len(text) == 32:
        try:
            return str(uuid.UUID(hex=text))
        except ValueError:
            return text
    return text


class OkxV5SwapDemoTransport(VenueTestnetTransport):
    """K3 (owner 27 Nov, "yes, global") and K3B phase 1 (owner 28 Nov: "We are adding Okx as the third exchange... maker on Okx and hedge on Bybit or Binance"): OKX v5 SWAP on the DEMO environment
    (OKX's testnet), a FULL venue: post-only (`ordType post_only`) and GTC limit orders that rest, IOC/FOK limit and market orders, reduce-only, amend in place (REPLACE -> amend-order), cancel,
    query, the account snapshot, the account's fee rate, the account rules and the account check. (Until 28 Nov it was hedge-only: post-only, resting orders and amends were refused.)
    A post-only that would take liquidity is CANCELLED by OKX (not refused on the place request): reported as REJECTED with the order's cancelSource quoted, UNCLASSIFIED until a demo order shows the
    real value (K3B drill). Amend fields (newSz = the new TOTAL size in contracts, newPx) and every amend outcome are from the v5 docs: spec, UNVERIFIED.

    Every request goes to OKX_DEMO_REST_HOSTS with the header `x-simulated-trading: 1` (_send refuses a request without it, before any connection). Signing (OKX v5 docs): OK-ACCESS-SIGN =
    Base64(HMAC-SHA256(secret, timestamp + METHOD + requestPath[?query] + body)), timestamp ISO-8601 UTC with milliseconds; OK-ACCESS-KEY, OK-ACCESS-PASSPHRASE.
    Sizes: OKX `sz` is a number of CONTRACTS. The core trades base units: `adapters.okx_base_to_contracts` converts, and a size that is not a whole number of the instrument's lot, or under its
    minimum, or a price off its tick, is refused here before sending (`instrument_check:`). Every quantity reported back is base units (`adapters.okx_contracts_to_base`).
    Net position mode (posSide omitted), tdMode cross (owner decision 2 as proposed) or isolated; the account is only READ (verify_account), never set.
    A refusal is reported as `okx <sCode>: <sMsg>` (venue_semantics_perp classifies it; only 50011, 50102, 51000 and 60009 have rows). No answer (a transport error, HTTP 5xx, code 50004 "endpoint
    request timeout": the old okx_demo.py's ambiguity rule) raises, so the OMS queries the order and never resends it.
    Fees: neither the order row's `fee` nor a fill's fee is passed on (their sign and scope are UNVERIFIED on demo): the account's rate applies, as for the Binance stream.
    UNVERIFIED (no demo request has been sent): every response shape here is from OKX's v5 docs (EEA copy) and the old okx_demo.py; `51603` as "order does not exist" on a query is from the docs'
    error list as remembered, unverified; the demo listing SOL-USDT-SWAP and its ctVal/lotSz/minSz/tickSz (the instrument rules come from the session config, never fetched here)."""

    venue = "OKX"
    ALLOWED_HOSTS = OKX_DEMO_REST_HOSTS
    STATUS = {"live": "NEW", "partially_filled": "PARTIAL", "filled": "FILLED", "canceled": "CANCELLED", "mmp_canceled": "CANCELLED"}
    AMBIGUOUS_CODES = frozenset({"50004"})                      # endpoint request timeout: the order may exist (old okx_demo.py rule)
    NOT_FOUND_CODES = frozenset({"51603"})                      # order does not exist (UNVERIFIED code)
    SNAPSHOT_RETENTION_MS = 3 * 86_400_000                      # /api/v5/trade/fills keeps 3 days (orders-history 7): a longer restart gap is refused, never guessed
    SNAPSHOT_WINDOW_MS = 3 * 86_400_000
    PAGE = 100
    TD_MODES = ("cross", "isolated")

    def __init__(self, *, instruments: dict[str, dict[str, Any]], base_url: str = OKX_DEMO_REST_URL, td_mode: str = "cross", account_tiers_in_rules: bool = False, **kwargs: Any) -> None:
        super().__init__(base_url=base_url, **kwargs)
        self.account_tiers_in_rules = bool(account_tiers_in_rules)       # owner 3 Dec (coordinator decision 2, OFF): account_rules from the account tier read
        if td_mode not in self.TD_MODES:
            raise ValueError(f"OKX tdMode must be cross or isolated, got {td_mode!r}")
        self.td_mode = td_mode
        self.instruments: dict[str, dict[str, Decimal]] = {}
        for instrument_id in self.symbols:
            row = (instruments or {}).get(instrument_id)
            if row is None:
                raise ValueError(f"OKX needs the instrument rules (ct_val, lot_size, min_size, tick_size) of {instrument_id}: from the venue's instruments, never guessed")
            rules = {k: Decimal(str(row[k])) for k in ("ct_val", "lot_size", "min_size", "tick_size")}
            if any(v <= 0 for v in rules.values()):
                raise ValueError(f"OKX instrument rules of {instrument_id} must all be positive")
            self.instruments[instrument_id] = rules
        self._client_of: dict[str, str] = {}

    # ---- signing and sending ---------------------------------------------------------------------------------------------------------------
    def _split(self, secret: memoryview):
        key, value, passphrase = split_secret_okx(secret)
        return key, OkxSecret(value, passphrase)

    def _timestamp(self) -> str:
        from datetime import datetime, timezone
        ms = int(self.clock_ms())
        return datetime.fromtimestamp(ms // 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + f".{ms % 1000:03d}Z"

    @staticmethod
    def sign(secret: bytes, timestamp: str, method: str, request_path: str, body: str) -> str:
        import base64
        return base64.b64encode(hmac.new(secret, f"{timestamp}{method.upper()}{request_path}{body}".encode(), hashlib.sha256).digest()).decode("ascii")

    def _send(self, method: str, url: str, headers: dict[str, str], data: bytes | None) -> tuple[int, str]:
        """The only way out: refuses a request without the demo header, or to any host but the demo REST host, before any connection."""
        if headers.get(OKX_DEMO_HEADER[0]) != OKX_DEMO_HEADER[1]:
            raise ValueError("refusing an OKX request without the demo header x-simulated-trading: 1")
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in self.ALLOWED_HOSTS:
            raise ValueError(f"refusing OKX endpoint {parsed.scheme}://{parsed.hostname}: only the demo REST host")
        status, text = self.http(method, url, headers, data, self.timeout_seconds)
        self.requests_sent += 1
        return status, text

    def _request(self, method: str, path: str, key: str, secret: OkxSecret, *, params: dict[str, Any] | None = None, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        query = urlencode({k: v for k, v in (params or {}).items() if v is not None})
        request_path = f"{path}?{query}" if query else path
        body_text = json.dumps(body, separators=(",", ":")) if body is not None else ""
        timestamp = self._timestamp()
        headers = {"OK-ACCESS-KEY": key, "OK-ACCESS-SIGN": self.sign(secret.secret, timestamp, method, request_path, body_text), "OK-ACCESS-TIMESTAMP": timestamp,
                   "OK-ACCESS-PASSPHRASE": secret.passphrase, "Content-Type": "application/json", OKX_DEMO_HEADER[0]: OKX_DEMO_HEADER[1],
                   OKX_USER_AGENT[0]: OKX_USER_AGENT[1]}
        status, text = self._send(method, f"{self.base_url}{request_path}", headers, body_text.encode() if body is not None else None)
        if status >= 500 or status == 0:
            raise ConnectionError(f"okx demo HTTP {status}")
        try:
            payload = json.loads(text) if text else {}
        except json.JSONDecodeError as exc:
            raise ConnectionError("okx demo returned non-JSON") from exc
        if not isinstance(payload, dict):
            raise ConnectionError("okx demo returned an unexpected shape")
        if str(payload.get("code")) in self.AMBIGUOUS_CODES:
            raise ConnectionError(f"okx {payload.get('code')}: no answer (the request may have been applied)")
        return status, payload

    def _data(self, payload: dict[str, Any], what: str) -> list[dict[str, Any]]:
        if str(payload.get("code")) != "0":
            raise ConnectionError(f"okx {what} failed: {payload.get('code')}: {str(payload.get('msg') or '')[:80]}")
        data = payload.get("data")
        if not isinstance(data, list):
            raise ConnectionError(f"okx {what} returned no data list")
        return data

    # ---- sizes, ids, states ----------------------------------------------------------------------------------------------------------------
    def _cl(self, order_id: str) -> str:
        cl = okx_client_order_id(order_id)
        self._client_of[cl] = str(order_id)
        return cl

    def _order_id_of(self, cl: str) -> str:
        return self._client_of.get(str(cl), okx_order_id_of(cl))

    def to_contracts(self, instrument_id: str, quantity: Any) -> tuple[str | None, str]:
        """(contracts, "") or (None, why): the order size in contracts when it is a whole number of the lot and at least the minimum."""
        from .adapters import okx_base_to_contracts
        rules = self.instruments[instrument_id]
        size = Decimal(okx_base_to_contracts(decimal_text(quantity), rules["ct_val"]))
        if size <= 0 or size % rules["lot_size"] != 0:
            return None, f"instrument_check: {decimal_text(quantity)} base is {decimal_text(size)} contracts, not a whole number of the lot {decimal_text(rules['lot_size'])}: refused, nothing sent"
        if size < rules["min_size"]:
            return None, f"instrument_check: {decimal_text(size)} contracts is under the minimum {decimal_text(rules['min_size'])}: refused, nothing sent"
        return decimal_text(size), ""

    def to_base(self, instrument_id: str, contracts: Any) -> Decimal:
        from .adapters import okx_contracts_to_base
        return Decimal(okx_contracts_to_base(decimal_text(contracts or "0"), self.instruments[instrument_id]["ct_val"]))

    def _row_state(self, row: dict[str, Any], instrument_id: str):
        native = str(row.get("state", ""))
        executed = self.to_base(instrument_id, row.get("accFillSz") or "0")
        average = Decimal(str(row.get("avgPx") or "0"))
        common: dict[str, Any] = {"venue_order_id": str(row.get("ordId", "")), "native_status": native}
        if row.get("uTime"):
            common["event_ts_ns"] = int(row["uTime"]) * 1_000_000
        if native == "canceled" and str(row.get("cancelSource") or "") == "32":
            common["stp_expired"] = True                  # D9 (owner 5 Dec): OKX cancelSource 32 "Self trade prevention" (v5 docs, read 5 Dec; UNCONFIRMED live)
        return self.STATUS.get(native, native), executed, average, common

    def _order_row(self, cl: str, symbol: str, key: str, secret: OkxSecret) -> dict[str, Any] | None:
        _status, payload = self._request("GET", "/api/v5/trade/order", key, secret, params={"instId": symbol, "clOrdId": cl})
        if str(payload.get("code")) in self.NOT_FOUND_CODES:
            return None
        rows = self._data(payload, "order query")
        return rows[0] if rows else None

    def _state(self, cl: str, symbol: str, instrument_id: str, key: str, secret: OkxSecret):
        row = self._order_row(cl, symbol, key, secret)
        return self._row_state(row, instrument_id) if row is not None else None

    def _tick_check(self, instrument_id: str, price: Decimal) -> str:
        tick = self.instruments[instrument_id]["tick_size"]
        if price <= 0 or price % tick != 0:
            return f"instrument_check: price {decimal_text(price)} is not on the tick {decimal_text(tick)}: refused, nothing sent"
        return ""

    @staticmethod
    def _end_fields(row: dict[str, Any]) -> str:
        """The fields that say why OKX ended an order, quoted as seen (UNKNOWN when absent; never interpreted until a demo order shows them)."""
        return f"okx state={_known(row.get('state'))}, cancelSource={_known(row.get('cancelSource'))}, cancelSourceReason={_known(row.get('cancelSourceReason'))}"

    # ---- orders ----------------------------------------------------------------------------------------------------------------------------
    def submit(self, request, symbol, key, secret):
        instrument_id = str(request["instrument_id"])
        order_type = str(request.get("order_type", "LIMIT")).upper()
        tif = str(request.get("time_in_force", "")).upper()
        post_only = bool(request.get("post_only"))
        if order_type == "MARKET":
            if post_only:
                return ({"event_type": "REJECTED", "reason": "instrument_check: a market order cannot be post-only: refused, nothing sent"},)
            ord_type = "market"
        elif post_only:
            ord_type = "post_only"                       # K3B: rests until filled or cancelled (OKX has no GTD/GTX on this type); a crossing one is cancelled by the venue
        elif tif in ("IOC", "FOK"):
            ord_type = tif.lower()
        elif tif == "GTC":
            ord_type = "limit"
        else:
            return ({"event_type": "REJECTED", "reason": f"instrument_check: time in force {tif or 'none'} is not one OKX takes (GTC, IOC, FOK, post-only): refused, nothing sent"},)
        size, why = self.to_contracts(instrument_id, request["quantity"])
        if size is None:
            return ({"event_type": "REJECTED", "reason": why},)
        body: dict[str, Any] = {"instId": symbol, "tdMode": self.td_mode, "side": "buy" if request["side"] == "BUY" else "sell",
                                "ordType": ord_type, "sz": size, "clOrdId": self._cl(request["order_id"])}
        if order_type != "MARKET":
            price = Decimal(str(request["price"]))
            why = self._tick_check(instrument_id, price)
            if why:
                return ({"event_type": "REJECTED", "reason": why},)
            body["px"] = decimal_text(price)
        if request.get("reduce_only"):
            body["reduceOnly"] = True                   # net mode only (verified at start-up)
        body.update(self._stp_fields(request, "PERP"))  # SOR part 5 (OFF unless sor.stp)
        _status, payload = self._request("POST", "/api/v5/trade/order", key, secret, body=body)
        rows = payload.get("data") if isinstance(payload.get("data"), list) else []
        row = rows[0] if rows else {}
        code, s_code = str(payload.get("code")), str(row.get("sCode", payload.get("code")))
        if code != "0" or s_code != "0":
            shown = s_code if s_code not in ("", "0", "None") else code
            return ({"event_type": "REJECTED", "reason": f"okx {shown}: {str(row.get('sMsg') or payload.get('msg') or '')[:120]}"},)
        events: list[dict[str, Any]] = [{"event_type": "ACKNOWLEDGED", "venue_order_id": str(row.get("ordId", ""))}]
        resting = ord_type in ("post_only", "limit")      # K3B: as Bybit, a resting order settles once the venue shows it live (or ended)
        for attempt in range(self.settle_queries):
            order_row = self._order_row(body["clOrdId"], symbol, key, secret)
            state = self._row_state(order_row, instrument_id) if order_row is not None else None
            if state is not None and (state[0] in {"FILLED", "CANCELLED", "REJECTED"} or (resting and state[0] in {"NEW", "PARTIAL"})):
                kind, executed, average, common = state
                mapped = map_order_state(kind, executed, average, common, submit=True, ioc=ord_type in ("ioc", "fok"))
                if ord_type == "post_only" and kind == "CANCELLED" and executed <= 0 and not common.get("stp_expired"):
                    # K3B: OKX cancels a post-only that would take liquidity (it is not refused on the place request). Which cancelSource says so is UNVERIFIED: quoted, UNCLASSIFIED (fail closed)
                    mapped = tuple({**item, "reason": f"post-only order ended by venue at the submit, no fill: {self._end_fields(order_row)}"} if item["event_type"] == "REJECTED" else item
                                   for item in mapped)
                events.extend(item for item in mapped if item["event_type"] != "ACKNOWLEDGED")
                return tuple(events)
            if attempt + 1 < self.settle_queries:
                self.sleep(self.settle_interval_seconds)
        return tuple(events)

    def amend(self, request, symbol, key, secret):
        """K3B (owner 28 Nov): OKX amend-order (POST /api/v5/trade/amend-order) moves the SAME order, as Bybit's amend: addressed by the ROOT clOrdId (the venue keeps it across amends), `newSz` the
        new TOTAL size in contracts (the REPLACE carries the quote's total; the docs: a partially filled order's newSz includes the filled part), `newPx` the new price. Lot, minimum and tick are checked
        before anything is sent. The amend counts only when the venue shows the order at the new price: REPLACED and the order live for the replacement id, which becomes an alias of the venue order
        (its filled base at that moment is the alias base, in BASE units). Refused (any non-zero code): REJECTED, order unchanged. Ended after the amend: amend_ended_events with the end fields quoted
        (no cross evidence is read: which OKX field says "post-only would take liquidity" is UNVERIFIED). Accepted but not shown yet: AMEND_ACCEPTED (the OMS waits and queries).
        A 50004 / HTTP 5xx raises in _request (ambiguous: the OMS queries, never resends). Every response shape here is from the v5 docs: spec, UNVERIFIED."""
        instrument_id = str(request["instrument_id"])
        root, _base, _since = self._root(str(request["target_order_id"]))
        size, why = self.to_contracts(instrument_id, request["quantity"])
        if size is None:
            return ({"event_type": "REJECTED", "reason": f"amend rejected, order unchanged: {why}"},)
        new_price = Decimal(str(request["price"]))
        why = self._tick_check(instrument_id, new_price)
        if why:
            return ({"event_type": "REJECTED", "reason": f"amend rejected, order unchanged: {why}"},)
        cl = self._cl(root)
        _status, payload = self._request("POST", "/api/v5/trade/amend-order", key, secret,
                                         body={"instId": symbol, "clOrdId": cl, "newSz": size, "newPx": decimal_text(new_price)})
        rows = payload.get("data") if isinstance(payload.get("data"), list) else []
        row = rows[0] if rows else {}
        code, s_code = str(payload.get("code")), str(row.get("sCode", payload.get("code")))
        if code != "0" or s_code != "0":
            shown = s_code if s_code not in ("", "0", "None") else code
            return ({"event_type": "REJECTED", "reason": f"amend rejected, order unchanged: okx {shown}: {str(row.get('sMsg') or payload.get('msg') or '')[:120]}"},)
        for attempt in range(self.settle_queries):
            order_row = self._order_row(cl, symbol, key, secret)
            if order_row is not None:
                kind, executed, average, _common = self._row_state(order_row, instrument_id)
                if kind in ("CANCELLED", "REJECTED"):
                    return amend_ended_events(str(request["target_order_id"]), executed, average, None, self._end_fields(order_row))
                if Decimal(str(order_row.get("px") or "0")) == new_price:
                    self._aliases[str(request["order_id"])] = {"root": root, "base": executed, "since_ms": self.clock_ms()}
                    if kind in ("NEW", "PARTIAL"):
                        return ({"event_type": "REPLACED"}, {"event_type": "ACKNOWLEDGED", "venue_order_id": str(order_row.get("ordId", "")), "native_status": str(order_row.get("state", ""))})
                    return ({"event_type": "REPLACED"},)    # it filled right after the amend: the next query reports it
            if attempt + 1 < self.settle_queries:
                self.sleep(self.settle_interval_seconds)
        return ({"event_type": "AMEND_ACCEPTED"},)

    def query(self, request, symbol, key, secret):
        state = self._state(self._cl(request["order_id"]), symbol, str(request["instrument_id"]), key, secret)
        if state is None:
            raise ConnectionError("order not visible at venue yet")          # as Bybit: absence right after a submit is not proof the venue never received it
        kind, executed, average, common = state
        return map_order_state(kind, executed, average, common, submit=False)

    def cancel(self, request, symbol, key, secret):
        """Cancel by clOrdId, then READ the order: its state answers, whatever the cancel's code (an order that already ended is reported as it ended; a refused cancel of a live order raises,
        so the OMS asks again). No cancel code is interpreted (none is verified on OKX)."""
        target = request.get("target_order_id") or request["order_id"]
        instrument_id = str(request["instrument_id"])
        cl = self._cl(target)
        _status, payload = self._request("POST", "/api/v5/trade/cancel-order", key, secret, body={"instId": symbol, "clOrdId": cl})
        rows = payload.get("data") if isinstance(payload.get("data"), list) else []
        accepted = str(payload.get("code")) == "0" and str((rows[0] if rows else {}).get("sCode", "0")) == "0"
        state = self._state(cl, symbol, instrument_id, key, secret)
        if state is None:
            if accepted:
                return ({"event_type": "CANCELLED"},)
            raise ConnectionError("okx cancel refused and the order is not visible: query later")
        kind, executed, average, common = state
        if not accepted and kind in ("NEW", "PARTIAL"):
            code = (rows[0] if rows else {}).get("sCode") or payload.get("code")
            raise ConnectionError(f"okx cancel refused (okx {code}) and the order is still live: cancel again")
        return map_order_state(kind, executed, average, common, submit=False)

    # ---- account reads (read-only) -----------------------------------------------------------------------------------------------------------
    def account_fee_rate(self, request, symbol, key, secret) -> dict[str, Any]:
        """GET /api/v5/account/trade-fee (instType SWAP, instFamily from the instId). OKX gives a rate as a signed fraction, NEGATIVE = a commission charged, positive = a rebate (docs; UNVERIFIED on
        demo); USDT-margined contracts use makerU/takerU. Returned as the platform's convention, a positive fraction = a cost (0.0002 = 2 bps). A rate of 1 or more, or a missing field, raises."""
        family = symbol.rsplit("-", 1)[0] if symbol.endswith("-SWAP") else symbol
        _status, payload = self._request("GET", "/api/v5/account/trade-fee", key, secret, params={"instType": "SWAP", "instFamily": family})
        rows = self._data(payload, "trade-fee")
        if len(rows) != 1:
            raise ConnectionError(f"okx trade-fee returned {len(rows)} rows for {family}")
        row = rows[0]
        maker, taker = row.get("makerU") or row.get("maker"), row.get("takerU") or row.get("taker")
        if maker in (None, "") or taker in (None, ""):
            raise ConnectionError("okx trade-fee: no maker/taker rate for USDT-margined contracts")
        maker_cost, taker_cost = normalise_venue_fee_rate("OKX", maker), normalise_venue_fee_rate("OKX", taker)
        if abs(maker_cost) >= 1 or abs(taker_cost) >= 1:
            raise ConnectionError("okx trade-fee returned a rate of 1 or more: not a fraction")
        return {"event_type": "ACCOUNT_FEE_RATE", "maker_rate": decimal_text(maker_cost), "taker_rate": decimal_text(taker_cost), "sign_basis": "OKX negative = charged, negated (UNVERIFIED on demo)"}

    def account_risk_tiers(self, request, symbol, key, secret) -> dict[str, Any]:
        """Queue item 6 (owner 3 Dec): the symbol's tier ladder (GET /api/v5/public/position-tiers, instType SWAP, this transport's tdMode, instFamily) in base units and in USDT at the mark read
        now (GET /api/v5/public/mark-price); see OKX_TIERS_LABEL. Read-only."""
        family = symbol.rsplit("-", 1)[0] if symbol.endswith("-SWAP") else symbol
        core = next((c for c, s in self.symbols.items() if s == symbol), None)
        if core is None or core not in self.instruments:
            raise ConnectionError(f"okx position-tiers: no contract value for {symbol} (instrument rules missing)")
        _status, mark_payload = self._request("GET", "/api/v5/public/mark-price", key, secret, params={"instType": "SWAP", "instId": symbol})
        marks = [r for r in (mark_payload.get("data") or []) if str(r.get("instId", symbol)) == symbol and r.get("markPx") not in (None, "")] if isinstance(mark_payload, dict) else []
        if not marks:
            raise ConnectionError(f"okx mark-price returned no mark for {symbol}")
        mark = Decimal(str(marks[0]["markPx"]))
        _status, payload = self._request("GET", "/api/v5/public/position-tiers", key, secret, params={"instType": "SWAP", "tdMode": self.td_mode, "instFamily": family})
        return {"event_type": "ACCOUNT_RISK_TIERS", "tiers": risk_tier_rows_okx(payload, self.instruments[core]["ct_val"], mark), "mark_price": decimal_text(mark),
                "notional_basis": "MARK_AT_READ", "label": OKX_TIERS_LABEL, "source": "OKX /api/v5/public/position-tiers + /api/v5/public/mark-price"}

    def _config(self, key, secret) -> dict[str, Any]:
        _status, payload = self._request("GET", "/api/v5/account/config", key, secret)
        rows = self._data(payload, "account config")
        if len(rows) != 1:
            raise ConnectionError("okx account config returned no single row")
        return rows[0]

    def _leverage(self, symbol: str, key, secret) -> str:
        _status, payload = self._request("GET", "/api/v5/account/leverage-info", key, secret, params={"instId": symbol, "mgnMode": self.td_mode})
        rows = [r for r in self._data(payload, "leverage-info") if str(r.get("instId", symbol)) == symbol]
        return _known(rows[0].get("lever")) if rows else "UNKNOWN"

    def cancel_all_after(self, request, symbol, key, secret) -> dict[str, Any]:
        """15 Oct item 1: POST /api/v5/trade/cancel-all-after {timeOut: seconds as text; 0 stops it}. UNVERIFIED: the docs page could not be read on 3 Dec; a demo drill confirms the
        path, the range (10-120 s ASSUMED) and the response (triggerTime)."""
        window = float(request["window_s"])
        _status, payload = self._request("POST", "/api/v5/trade/cancel-all-after", key, secret, body={"timeOut": str(int(round(window)))})
        row = (self._data(payload, "cancel-all-after") or [{}])[0]
        return {"event_type": "CANCEL_ALL_AFTER_ARMED", "venue": self.venue, "window_s": window, "scope": "account", "venue_trigger_time": row.get("triggerTime"),
                "label": "cancel-all-after: UNVERIFIED (docs not read; demo drill to confirm)"}

    def verify_account(self, request, symbol, key, secret):
        """READ the account (never set it; the owner sets it once in OKX demo): net position mode, an account level that trades SWAP (not 1 = simple/spot), the profile's margin mode equal to the
        tdMode this transport sends, and, when the profile names one, the symbol's leverage (GET /api/v5/account/leverage-info)."""
        config = self._config(key, secret)
        if str(config.get("posMode")) != "net_mode":
            raise ValueError(f"okx account position mode is {config.get('posMode') or 'unknown'}; the platform trades net mode only (change it in the account, not from code)")
        if str(config.get("acctLv")) in ("", "1"):
            raise ValueError("okx account level is simple (spot only) or unknown: it cannot trade SWAP (change it in the account, not from code)")
        expected = str(request.get("expected_margin_mode") or self.td_mode).lower()
        if expected != self.td_mode:
            raise ValueError(f"okx orders are sent with tdMode {self.td_mode}, the profile expects {expected}")
        event = {"event_type": "ACCOUNT_VERIFIED", "market": "linear", "position_mode": "ONE_WAY", "margin_mode": self.td_mode.upper(), "reduce_only_accepted": REDUCE_ONLY_NOTE.replace("both venues", "Bybit and Binance") + "; OKX: reduceOnly in net mode per the docs, UNVERIFIED by an order"}
        expected_leverage = request.get("expected_leverage")
        if expected_leverage is not None:
            leverage = self._leverage(symbol, key, secret)
            if leverage == "UNKNOWN":
                raise ConnectionError("okx leverage-info returned no leverage for the symbol: it cannot be verified")
            if int(Decimal(leverage)) != int(expected_leverage):
                raise ValueError(f"okx leverage for {symbol} is {leverage}, the profile expects {expected_leverage}; change it in the account, not from code")
            event["leverage"] = int(Decimal(leverage))
        return (event,)

    def account_rules(self, request, symbol, key, secret) -> dict[str, Any]:
        """F07 shape, read-only: the position mode, the tdMode and the symbol's leverage. OKX's tier ladder is not read (UNKNOWN, listed), so nothing is defaulted."""
        config = self._config(key, secret)
        leverage = self._leverage(symbol, key, secret)
        rules = {"venue": "OKX", "symbol": symbol, "source": "OKX /api/v5/account/config + /api/v5/account/leverage-info", "fetched_ts_ns": None, "risk_id": "UNKNOWN",
                 "max_notional": "UNKNOWN", "leverage": leverage, "margin_mode": self.td_mode.upper(), "position_trade_mode": _known(config.get("posMode")),
                 "auto_add_margin": "UNKNOWN", "maintenance_rate": "UNKNOWN",
                 "initial_rate": "UNKNOWN" if leverage == "UNKNOWN" or Decimal(leverage) <= 0 else str(Decimal(1) / Decimal(leverage)), "mark_price": "UNKNOWN"}
        if self.account_tiers_in_rules:
            rules.update(self._rules_from_tiers(request, symbol, key, secret))
        rules["unknown"] = sorted(k for k, v in rules.items() if v == "UNKNOWN")
        return {"event_type": "ACCOUNT_RULES", "rules": rules}

    def _rules_from_tiers(self, request, symbol, key, secret) -> dict[str, Any]:
        """Owner 3 Dec (coordinator decision 2, account_tiers_in_rules): the account's effective OKX tier from the ACCOUNT READ: the position tiers (account_risk_tiers: base units kept,
        USDT at the mark read now, MARK_AT_READ) and the current net position; the tier covering the position's notional gives the limit, the maintenance rate and the risk id. A failed
        read raises (the start is refused, never guessed). Contracts against notional stays an OPEN owner choice (OKX_TIERS_LABEL)."""
        read = self.account_risk_tiers(request, symbol, key, secret)
        mark = Decimal(read["mark_price"])
        core = next(c for c, s_ in self.symbols.items() if s_ == symbol)
        _status, payload = self._request("GET", "/api/v5/account/positions", key, secret, params={"instType": "SWAP", "instId": symbol})
        base = sum((abs(self.to_base(core, Decimal(str(r.get("pos") or "0")))) for r in self._data(payload, "positions")), Decimal("0"))
        notional = base * mark
        tier = next((t for t in read["tiers"] if Decimal(t["max_notional"]) >= notional), None)
        if tier is None:
            raise ConnectionError(f"okx position notional {notional} USDT is above the last tier read: refused")
        return {"risk_id": f"OKX_TIER_{tier.get('tier') or read['tiers'].index(tier) + 1}", "max_notional": tier["max_notional"], "max_base": tier["max_base"],
                "maintenance_rate": tier["maintenance_rate"], "mark_price": read["mark_price"], "notional_basis": "MARK_AT_READ", "position_base": decimal_text(base),
                "source": "OKX /api/v5/account/config + leverage-info + public/position-tiers + public/mark-price + account/positions", "tiers_label": OKX_TIERS_LABEL}

    def _pages(self, path: str, params: dict[str, Any], id_field: str, key, secret) -> list[dict[str, Any]]:
        """OKX paging: newest first, `after` = the last row's id gives older rows; a short page ends it. A page that does not end is raised, never truncated."""
        rows: list[dict[str, Any]] = []
        after = None
        for _ in range(self.SNAPSHOT_MAX_PAGES):
            _status, payload = self._request("GET", path, key, secret, params={**params, "limit": str(self.PAGE), **({"after": after} if after else {})})
            page = self._data(payload, path)
            rows += page
            if len(page) < self.PAGE:
                return rows
            after = str(page[-1].get(id_field) or "")
            if not after:
                raise ConnectionError(f"okx {path}: a full page without {id_field} cannot be paged")
        raise ConnectionError(f"okx {path} paging did not end")

    def account_snapshot(self, request, key, secret) -> dict[str, Any]:
        """The account as OKX holds it (see the Binance transport): pending orders, the order history and the fills since `since_ns`, keyed by the client id (clOrdId -> the core id; an order with no
        clOrdId is `venue-order:<ordId>`, which the OMS flags), and the net position per instrument in base units. Read-only. OKX keeps fills 3 days on /trade/fills: an older `since` is refused."""
        now_ms = self.clock_ms()
        since_ms = int(request["since_ns"]) // 1_000_000
        self._snapshot_windows(since_ms, now_ms)                          # raises on a future or too-old start
        orders: dict[str, dict[str, Any]] = {}
        executions: dict[str, dict[str, Any]] = {}
        positions: dict[str, str] = {}
        for instrument_id, symbol in sorted(self.symbols.items()):
            base = {"instType": "SWAP", "instId": symbol}
            rows = self._pages("/api/v5/trade/orders-pending", base, "ordId", key, secret)
            rows += self._pages("/api/v5/trade/orders-history", {**base, "begin": str(since_ms), "end": str(now_ms)}, "ordId", key, secret)
            for row in rows:
                if str(row.get("instId", symbol)) != symbol:
                    raise ConnectionError(f"okx returned an order for {row.get('instId')} on the {symbol} query")
                kind, executed, average, _common = self._row_state(row, instrument_id)
                if kind not in ("NEW", "PARTIAL", "FILLED", "CANCELLED", "REJECTED"):
                    raise ConnectionError(f"unmapped venue order state {kind!r}")
                client_id = self._order_id_of(row["clOrdId"]) if row.get("clOrdId") else f"venue-order:{row.get('ordId')}"
                updated = int(row.get("uTime") or row.get("cTime") or now_ms)
                if client_id in orders and int(orders[client_id]["observed_ts_ns"]) >= updated * 1_000_000:
                    continue
                orders[client_id] = {"order_id": client_id, "venue_order_id": str(row.get("ordId", "")), "instrument_id": instrument_id, "state": kind,
                                     "filled_quantity": decimal_text(executed), "average_price": decimal_text(average),
                                     **_fee_keys("OKX", row.get("fee") or "0", row.get("feeCcy"), normalise=self.fee_normaliser), "observed_ts_ns": updated * 1_000_000}
            for row in self._pages("/api/v5/trade/fills", {**base, "begin": str(since_ms), "end": str(now_ms)}, "billId", key, secret):
                trade_id = str(row.get("tradeId") or row.get("billId"))
                executions[trade_id] = {"execution_id": trade_id, "order_id": self._order_id_of(row["clOrdId"]) if row.get("clOrdId") else f"venue-order:{row.get('ordId')}",
                                        "instrument_id": instrument_id, "quantity": decimal_text(self.to_base(instrument_id, row.get("fillSz"))), "price": decimal_text(row.get("fillPx") or "0"),
                                        "ts_ns": int(row.get("ts") or 0) * 1_000_000, **_fee_keys("OKX", row.get("fee") or "0", row.get("feeCcy"), normalise=self.fee_normaliser)}
            _status, payload = self._request("GET", "/api/v5/account/positions", key, secret, params=base)
            amount = Decimal("0")
            for row in self._data(payload, "positions"):
                size = Decimal(str(row.get("pos") or "0"))
                if size and str(row.get("posSide", "net")) != "net":
                    raise ValueError("okx position is in long/short mode; the platform trades net mode only")
                amount += self.to_base(instrument_id, size)
            positions[instrument_id] = decimal_text(amount)
        return {"event_type": "ACCOUNT_SNAPSHOT", "orders": list(orders.values()), "executions": sorted(executions.values(), key=lambda e: (e["ts_ns"], e["execution_id"])),
                "positions": positions, "fetched_ts_ns": now_ms * 1_000_000}


TRANSPORTS = {
    ("BINANCE", "spot"): BinanceSpotTestnetTransport,
    ("BINANCE", "linear"): BinanceFuturesTestnetTransport,
    ("BYBIT", "spot"): BybitV5TestnetTransport,
    ("BYBIT", "linear"): BybitV5LinearTestnetTransport,
    ("OKX", "linear"): OkxV5SwapDemoTransport,                   # K3/K3B: demo (OKX's testnet) only, a full venue; needs the instrument rules (build_testnet_adapters instrument_rules)
}


def build_testnet_adapters(
    broker: CredentialBroker,
    credential_ids: dict[str, str],
    symbols: dict[str, dict[str, str]],
    *,
    http: HttpCall = urllib_http,
    clock_ns: Callable[[], int] = time.time_ns,
    markets: dict[str, str] | None = None,
    margin_modes: dict[str, str] | None = None,
    verify_accounts: bool = True,
    instrument_rules: dict[str, dict[str, dict[str, Any]]] | None = None,
    okx_account_tiers: bool = False,
    fee_normaliser: bool = False,
    stp_by_purpose: dict | None = None,
    skip_ioc_fee_read: bool = False,
) -> dict[str, TestnetVenueAdapter]:
    """One credentialed testnet adapter per venue (fails closed on gaps).

    ``markets`` (venue -> ``spot`` | ``linear``) selects the transport; take it
    from the instruments' product types with ``markets_for``. A futures
    account is verified (one-way mode; Bybit margin mode) before any order.
    """
    if not isinstance(skip_ioc_fee_read, bool):
        raise ValueError(f"operations.skip_ioc_fee_read must be true or false, got {skip_ioc_fee_read!r}")
    adapters = {}
    for venue, credential_id in sorted(credential_ids.items()):
        market = (markets or {}).get(venue, "spot")
        transport_cls = TRANSPORTS.get((venue, market))
        if transport_cls is None:
            raise ValueError(f"no testnet transport for {venue} {market}")
        kwargs: dict[str, Any] = {"symbols": symbols[venue], "http": http}
        if transport_cls is BybitV5LinearTestnetTransport:
            kwargs["expected_margin_mode"] = (margin_modes or {}).get(venue)
        if transport_cls is OkxV5SwapDemoTransport:                    # K3: contract value, lot, minimum and tick in OKX units, from the venue's instruments (never guessed: missing raises)
            kwargs["instruments"] = (instrument_rules or {}).get(venue) or {}
            if (margin_modes or {}).get(venue):
                kwargs["td_mode"] = str(margin_modes[venue]).lower()
            if okx_account_tiers:
                kwargs["account_tiers_in_rules"] = True                   # owner 3 Dec (coordinator decision 2, OFF)
        transport = transport_cls(**kwargs)
        transport.fee_normaliser = bool(fee_normaliser)               # close-out order (owner 3 Dec): operations.fee_normaliser, OFF
        if transport_cls is BinanceFuturesTestnetTransport:
            transport.skip_ioc_fee_read = skip_ioc_fee_read             # 31 Dec: OFF
        if stp_by_purpose is not None:
            transport.stp_by_purpose = dict(stp_by_purpose)            # SOR part 5: sor.stp, OFF when absent
        credentialed = CredentialedTestnetTransport(broker, credential_id, venue, transport)
        if verify_accounts and market == "linear":
            instrument_id = next(iter(symbols[venue]))
            credentialed({"action": "VERIFY_ACCOUNT", "instrument_id": instrument_id})
        adapters[venue] = TestnetVenueAdapter(venue, credentialed, clock_ns=clock_ns)
    return adapters


def okx_contract_values_of(adapters) -> dict[str, Decimal]:
    """K3B phase 2 step 6 (owner 2 Dec; C13): instId -> contract value of every OKX instrument, from the OKX adapter's own instrument rules (the transport refuses to be built without them: never
    guessed). Empty when no adapter is OKX."""
    out: dict[str, Decimal] = {}
    for adapter in (adapters or {}).values():
        inner = getattr(getattr(adapter, "transport", None), "transport", None)
        if isinstance(inner, OkxV5SwapDemoTransport):
            for core_id, rules in inner.instruments.items():
                out[inner.symbols[core_id]] = rules["ct_val"]
    return out


def private_stream_router_options(adapters, stream_venues, *, okx_postonly_cancel_source: bool = False) -> dict[str, Any]:
    """Step 6 (C13): the PrivateStreamRouter's extra arguments. No OKX stream: none (the router is built as today). An OKX stream: the contract values, or a refusal at start when there are none
    (without them every OKX order message would be dropped silently)."""
    if "OKX" not in tuple(stream_venues):
        return {}
    values = okx_contract_values_of(adapters)
    if not values:
        raise ValueError("an OKX private stream needs the contract value of every OKX instrument (from the OKX adapter's instrument rules): refused at start")
    return {"okx_contract_values": values, **({"okx_postonly_cancel_source": True} if okx_postonly_cancel_source else {})}     # queue item 5 (owner 3 Dec, B3; OFF)


def testnet_adapter_options(venues, symbols: dict[str, dict[str, str]], margin_mode: str | None, *, http: HttpCall = urllib_http, okx_account_tiers: bool = False) -> dict[str, Any]:
    """Step 6 (C16, C13): build_testnet_adapters' margin modes and instrument rules. Without OKX: exactly today's (`{"BYBIT": MODE}` or None, no rules, nothing read). With OKX: OKX's margin mode
    too, and its instrument rules (ctVal, lotSz, minSz, tickSz) READ from the OKX demo public instruments, one request per instrument, refused when not listed (never guessed)."""
    mode = margin_mode.upper() if margin_mode else None
    out: dict[str, Any] = {"margin_modes": {"BYBIT": mode} if mode else None}
    if "OKX" not in tuple(venues):
        return out
    if mode:
        out["margin_modes"] = {"BYBIT": mode, "OKX": mode}
    rules: dict[str, dict[str, str]] = {}
    for core_id, inst in (symbols.get("OKX") or {}).items():
        url = f"{OKX_DEMO_REST_URL}/api/v5/public/instruments?instType=SWAP&instId={inst}"
        if urlparse(url).hostname not in OKX_DEMO_REST_HOSTS:
            raise ValueError("refusing: the OKX instruments request is not to the demo host")
        status, text = http("GET", url, {OKX_DEMO_HEADER[0]: OKX_DEMO_HEADER[1], OKX_USER_AGENT[0]: OKX_USER_AGENT[1]}, None, 10.0)
        try:
            payload = json.loads(text)
        except ValueError:
            payload = {}
        rows = [r for r in (payload.get("data") or []) if str(r.get("instId")) == inst]
        if status != 200 or str(payload.get("code")) != "0" or len(rows) != 1:
            raise ValueError(f"OKX instrument rules of {inst} could not be read from the demo public instruments (status {status}): refused, never guessed")
        r = rows[0]
        rules[core_id] = {"ct_val": str(r["ctVal"]), "lot_size": str(r["lotSz"]), "min_size": str(r["minSz"]), "tick_size": str(r["tickSz"])}
    out["instrument_rules"] = {"OKX": rules}
    if okx_account_tiers:                                              # owner 3 Dec (coordinator decision 2, OFF): OKX account rules from the account tier read
        out["okx_account_tiers"] = True
    return out


def markets_for(cfg) -> dict[str, str]:
    """venue -> ``linear`` for perpetual instruments, ``spot`` otherwise."""
    from .funding import is_perpetual

    return {
        venue: "linear" if is_perpetual(cfg.instruments.get(venue, cfg.instrument_id).product_type) else "spot"
        for venue in cfg.venues
    }


class AccountVerificationError(RuntimeError):
    """Owner 16 Nov (limit A8): the account is not as the profile expects (hedge mode, another margin mode or leverage, no reader, a read that failed): a paper or live session then refuses to start."""


def verify_accounts_for_start(readers: dict[str, Any], venues: tuple[str, ...], instrument_id: str, *, margin_mode: str | None, leverage: int | None) -> list[dict[str, Any]]:
    """Run `verify_account` on every venue's reader at session start-up. Collects every problem (no reader, a failed read, a mismatch) and raises once; returns one facts row per venue. Read-only: it sends no order, so
    reduce-only acceptance is DERIVED from one-way mode and labelled UNVERIFIED in the facts (REDUCE_ONLY_NOTE)."""
    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    for venue in venues:
        reader = readers.get(venue)
        if reader is None or not hasattr(reader, "verify_account"):
            problems.append(f"{venue}: no account verifier (the account's settings are not checked)")
            continue
        try:
            facts = reader.verify_account(instrument_id, margin_mode, leverage)
            rows.append({"venue": venue, **{k: v for k, v in facts.items() if k != "event_type"}})
        except Exception as exc:
            problems.append(f"{venue}: {type(exc).__name__}: {exc}")
    if problems:
        raise AccountVerificationError("account settings differ from the profile or could not be verified: " + "; ".join(problems))
    return rows


# Owner 21 Nov (item 6 a): the testnet command's secret source is ENVIRONMENT VARIABLES (the project rule: keys come only from environment variables). The names are the Keychain account names the
# drill uses, so one key pair serves both. Labelled for what it is: a non-production, testnet-only source (CredentialBroker production=False); the core's production guard against an "environment"
# backend is not bypassed. A variable is read at the moment of each request and never stored here; the broker wipes the bytes after the request. Values are never printed or logged.
TESTNET_KEY_ENV = {"BYBIT": ("BYBIT_TESTNET_KEY", "BYBIT_TESTNET_SECRET"), "BINANCE": ("BINANCE_FUT_TESTNET_KEY", "BINANCE_FUT_TESTNET_SECRET"),
                   # K3 (owner 27 Nov): OKX DEMO keys, three parts (the old okx_demo.py's names, so one key set serves both stacks). Read as key:secret:passphrase (split_secret_okx).
                   "OKX": ("OKX_DEMO_API_KEY", "OKX_DEMO_API_SECRET", "OKX_DEMO_PASSPHRASE")}


class EnvironmentTestnetSecretManager:
    """Testnet keys from environment variables (reference = venue). Read-only: create stores nothing, rotate and revoke are refused (rotate the keys at the venue and in the environment)."""

    backend_name = "process-environment-testnet-only"
    production_ready = False

    def __init__(self, names: dict[str, tuple[str, ...]] | None = None, environ: dict[str, str] | None = None) -> None:
        import os
        self.names = dict(names or TESTNET_KEY_ENV)
        self.environ = os.environ if environ is None else environ

    def missing(self, venues) -> list[str]:
        """The variable NAMES (never values) that are absent or empty for these venues."""
        out = []
        for venue in venues:
            if venue not in self.names:
                out.append(f"{venue}: no environment variable names known")
                continue
            out += [name for name in self.names[venue] if not self.environ.get(name, "").strip()]
        return out

    def create(self, reference: str, version: int, secret) -> None:
        return None                                   # the secret lives in the environment; nothing is stored

    def read(self, reference: str, version: int) -> bytearray:
        names = tuple(self.names[reference])                              # two names (key, secret) or, K3, three for OKX (key, secret, passphrase): joined with ':' in that order
        values = [self.environ.get(name, "").strip() for name in names]
        if not all(values):
            raise RuntimeError(f"testnet key for {reference} missing from the environment ({', '.join(names)})")
        return bytearray(":".join(values).encode("ascii"))

    def rotate(self, *args) -> None:
        raise RuntimeError("the environment secret source is read-only: rotate the keys at the venue and in the environment")

    def revoke(self, *args) -> None:
        raise RuntimeError("the environment secret source is read-only: revoke the keys at the venue")


def environment_testnet_adapters(cfg, run_dir, *, environ: dict[str, str] | None = None, http: HttpCall = urllib_http, clock_ns: Callable[[], int] = time.time_ns,
                                 margin_mode: str | None = None, verify_accounts: bool = True) -> dict[str, TestnetVenueAdapter]:
    """The testnet command's adapter factory: one credentialed TESTNET adapter per venue from environment variables. Refuses before any request when a variable is missing (names only in the message).
    The broker's metadata and its access audit (no secret in either) go to `run_dir`. Testnet hosts only (the transports refuse any other); accounts are verified before any order."""
    from pathlib import Path
    from .credentials import CredentialEnvironment, CredentialPermission
    venues = tuple(cfg.venues)
    # Client proof order step 5b (owner 3 Dec): operations.testnet_three_venues (OFF) lifts this factory's own two refusals below. The session's start rules (step 8: valid_pair, explicit
    # strategies, hedge_venue_of for every maker venue) and the key check still apply. Absent or false: refused as before.
    three_venues = bool((getattr(cfg, "operations", None) or {}).get("testnet_three_venues"))
    if len(venues) > 2 and not three_venues:                                   # K3B phase 2 step 0 (owner 2 Dec): the same refusal as the session's, before any request
        from .session import PHASE2_NOT_COMPLETE
        raise ValueError(PHASE2_NOT_COMPLETE + f" (venues: {list(venues)})")
    if "OKX" in venues and not three_venues:
        raise ValueError("OKX is not wired as a session venue yet (K3B phase 2: the start checks, books, breaker and flatten cover two venues): the testnet command refuses it")
    manager = EnvironmentTestnetSecretManager(environ=environ)
    missing = manager.missing(venues)
    if missing:
        raise ValueError(f"testnet keys missing from the environment: {missing}")
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    broker = CredentialBroker(manager, run_dir / "credentials.json", run_dir / "credential_audit.jsonl", production=False)
    for venue in venues:
        broker.register(credential_id=f"testnet-{venue.lower()}", venue=venue, environment=CredentialEnvironment.TESTNET,
                        permissions=(CredentialPermission.READ_MARKET, CredentialPermission.READ_ACCOUNT, CredentialPermission.TRADE, CredentialPermission.CANCEL),
                        secret_reference=venue, secret=b"environment-reference", actor="testnet-command")
    symbols = {v: {cfg.instrument_id: cfg.instruments.get(v, cfg.instrument_id).symbol} for v in venues}
    return build_testnet_adapters(broker, {v: f"testnet-{v.lower()}" for v in venues}, symbols, http=http, clock_ns=clock_ns, markets=markets_for(cfg),
                                  verify_accounts=verify_accounts, **testnet_adapter_options(venues, symbols, margin_mode, http=http,
                                                                                                   okx_account_tiers=bool((getattr(cfg, "operations", {}) or {}).get("okx_account_tiers"))),
                                  fee_normaliser=bool((getattr(cfg, "operations", {}) or {}).get("fee_normaliser")),
                                  skip_ioc_fee_read=(getattr(cfg, "operations", {}) or {}).get("skip_ioc_fee_read", False),
                                  stp_by_purpose=(None if "stp" not in (getattr(cfg, "sor", None) or {}) else dict(cfg.sor["stp"] or {})))       # SOR part 5 (OFF when absent)     # step 6: without OKX exactly today's margin_modes
