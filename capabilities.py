"""Venue / product / adapter capability matrix (requirement REF05).

For each venue and product the platform trades, this records what the **venue**
supports (order types, time in force, post-only, reduce-only, amend, self-trade
prevention, rate-limit budgets and their scope) and what **our adapter** for it
actually implements. The router is configured from the intersection, so an
instruction the route cannot carry out is refused before it is sent instead of being
silently mistranslated.

Every venue fact carries where it came from:

* ``DOCUMENTED``: checked against the venue's public API documentation (URL in ``sources``);
* ``ASSUMED``: believed correct but not confirmed from a primary source. Verify before
  relying on it (e.g. rate-limit numbers before sizing a quoting strategy).

Notable consequences:

* **Reduce-only on spot is platform-only.** Spot venues have no reduce-only flag; the
  OMS sizes unwinds to the residual, but the venue does not enforce it.
* **Testnet amend.** The perpetual testnet transports amend in place (Bybit /v5/order/amend, Binance PUT
  /fapi/v1/order; 17 Nov drill, table below); the spot transports still refuse a ``REPLACE`` (it would have placed
  a second order and left the first live).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from .execution import OrderType, TimeInForce, VenueRouteStatus

AS_OF = "2026-10-25"
BYBIT_DOCS = ("https://bybit-exchange.github.io/docs/v5/order/create-order",
              "https://bybit-exchange.github.io/docs/v5/order/amend-order",
              "https://bybit-exchange.github.io/docs/v5/rate-limit")
BINANCE_DOCS = ("https://developers.binance.com/docs/binance-spot-api-docs/faqs/stp_faq",
                "https://developers.binance.com/docs/derivatives/usds-margined-futures/faq/stp-faq",
                "https://developers.binance.com/docs/derivatives/change-log")


@dataclass(frozen=True)
class RateLimit:
    scope: str              # IP | ACCOUNT | UID_ENDPOINT
    name: str
    limit: int
    interval_seconds: float
    unit: str               # requests | weight | orders
    status: str             # DOCUMENTED | ASSUMED


@dataclass(frozen=True)
class VenueCapabilities:
    venue: str
    product: str                                    # SPOT | PERP
    order_types: tuple[str, ...]
    time_in_force: tuple[str, ...]
    post_only: str                                  # how it is expressed
    reduce_only: str                                # VENUE | NONE (platform-only)
    amend: str                                      # SUPPORTED | NOT_SUPPORTED
    self_trade_prevention: tuple[str, ...]
    rate_limits: tuple[RateLimit, ...]
    sources: tuple[str, ...]
    assumed: tuple[str, ...] = ()                    # fields not confirmed from a primary source
    notes: str = ""
    # 15 Oct gap order A3 (REF05, 3 Dec), additive: how a private request is authenticated, and the private endpoints the platform's transport uses to RECOVER after a
    # disconnect or restart (open orders, one order by client id, fills, position). "DOCUMENTED" / "ASSUMED" status is in the text; see `assumed` too.
    authentication: str = ""
    recovery_api: tuple[str, ...] = ()
    # B3 (15 Oct gap order, OMS04, 3 Dec): does replacing (amending) a resting order lose its queue priority, per the venue's docs? KEEPS / LOSES / NOT_STATED, with the source.
    # The platform's rule where the docs are silent: assume LOSES (the conservative reading for a maker quote: a repriced quote joins the back of its level).
    replace_queue_priority: str = "NOT_STATED: assumed LOSES"
    # B2 (15 Oct gap order, REF02, 3 Dec): how the venue defines its mark and index prices (perpetuals; "" for spot), with the source read. Reference data only: nothing computes from it.
    mark_price_definition: str = ""
    index_price_definition: str = ""


@dataclass(frozen=True)
class AdapterCapabilities:
    name: str
    order_types: tuple[str, ...]
    time_in_force: tuple[str, ...]
    post_only: bool
    reduce_only_sent: bool
    replace: bool
    self_trade_prevention: bool = False


VENUES: dict[tuple[str, str], VenueCapabilities] = {
    ("BINANCE", "SPOT"): VenueCapabilities(
        "BINANCE", "SPOT",
        order_types=("LIMIT", "MARKET", "LIMIT_MAKER", "STOP_LOSS", "STOP_LOSS_LIMIT", "TAKE_PROFIT",
                     "TAKE_PROFIT_LIMIT"),
        time_in_force=("GTC", "IOC", "FOK"),
        post_only="order type LIMIT_MAKER",
        reduce_only="NONE",
        amend="SUPPORTED",
        self_trade_prevention=("NONE", "EXPIRE_TAKER", "EXPIRE_MAKER", "EXPIRE_BOTH"),
        # A3 (3 Dec): the venue's own published limits, GET https://api.binance.com/api/v3/exchangeInfo `rateLimits` (read 3 Dec 2026): REQUEST_WEIGHT 6000 / 1 MINUTE,
        # ORDERS 100 / 10 SECOND, ORDERS 200000 / 1 DAY, RAW_REQUESTS 300000 / 5 MINUTE. Weight is per IP and orders per account ("The limits on the API are based on the IPs,
        # not the API keys"; unfilled orders are "tracked for each account": developers.binance.com spot General API Information, read 3 Dec).
        rate_limits=(RateLimit("IP", "REQUEST_WEIGHT", 6_000, 60, "weight", "DOCUMENTED"),
                     RateLimit("ACCOUNT", "ORDERS", 100, 10, "orders", "DOCUMENTED"),
                     RateLimit("ACCOUNT", "ORDERS", 200_000, 86_400, "orders", "DOCUMENTED"),
                     RateLimit("IP", "RAW_REQUESTS", 300_000, 300, "requests", "DOCUMENTED")),
        sources=BINANCE_DOCS[:1] + ("GET https://api.binance.com/api/v3/exchangeInfo rateLimits (read 3 Dec 2026)",
                                    "https://developers.binance.com/docs/binance-spot-api-docs/rest-api/general-api-information (read 3 Dec 2026)"),
        assumed=("order_types", "amend", "recovery_api"),
        notes="amend = order amend keep-priority (quantity decrease only) and cancel-replace",
        authentication="DOCUMENTED (spot General API Information, 3 Dec): HMAC, RSA (PKCS#8) or Ed25519 signature; key in header X-MBX-APIKEY; `timestamp` (ms or us) "
                       "and `recvWindow` (default 5000 ms, max 60000 ms). The spot transport signs HMAC SHA256 with recvWindow 5000",
        recovery_api=("GET /api/v3/order (one order, by origClientOrderId)",),
        replace_queue_priority="KEEPS for a quantity decrease through 'order amend keep-priority' (named in the notes; the docs page did not render 3 Dec: ASSUMED); LOSES for cancel-replace",
    ),
    ("BINANCE", "PERP"): VenueCapabilities(
        "BINANCE", "PERP",
        order_types=("LIMIT", "MARKET", "STOP", "STOP_MARKET", "TAKE_PROFIT", "TAKE_PROFIT_MARKET",
                     "TRAILING_STOP_MARKET"),
        time_in_force=("GTC", "IOC", "FOK", "GTX", "GTD"),
        post_only="time in force GTX",
        reduce_only="VENUE",
        amend="SUPPORTED",
        self_trade_prevention=("EXPIRE_TAKER", "EXPIRE_MAKER", "EXPIRE_BOTH"),
        # A3 (3 Dec): the venue's own published limits, GET https://fapi.binance.com/fapi/v1/exchangeInfo `rateLimits` (read 3 Dec 2026): REQUEST_WEIGHT 2400 / 1 MINUTE,
        # ORDERS 1200 / 1 MINUTE, ORDERS 300 / 10 SECOND. Weight per IP, orders per account (USD-M General Info, read 3 Dec: "The order rate limit is counted against each account").
        rate_limits=(RateLimit("IP", "REQUEST_WEIGHT", 2_400, 60, "weight", "DOCUMENTED"),
                     RateLimit("ACCOUNT", "ORDERS", 300, 10, "orders", "DOCUMENTED"),
                     RateLimit("ACCOUNT", "ORDERS", 1_200, 60, "orders", "DOCUMENTED")),
        sources=BINANCE_DOCS[1:] + ("GET https://fapi.binance.com/fapi/v1/exchangeInfo rateLimits (read 3 Dec 2026)",
                                    "https://developers.binance.com/docs/derivatives/usds-margined-futures/general-info (read 3 Dec 2026)"),
        assumed=("order_types", "recovery_api"),
        authentication="DOCUMENTED (USD-M General Info, 3 Dec): HMAC SHA256 or RSA (PKCS#8) signature; key in header X-MBX-APIKEY; `timestamp` and `recvWindow` (default 5000; "
                       "the maximum is not stated there). The transport signs HMAC SHA256 with recvWindow 5000",
        recovery_api=("GET /fapi/v1/openOrders", "GET /fapi/v1/order (by origClientOrderId)", "GET /fapi/v1/allOrders", "GET /fapi/v1/userTrades",
                      "GET /fapi/v2/positionRisk"),
        replace_queue_priority="NOT_STATED: the USD-M modify-order page did not render (3 Dec); assumed LOSES",
        mark_price_definition="Mark Price = Median(Price 1, Price 2, Contract Price); Price 1 = the Price Index adjusted by the last funding rate and the time to the next funding; "
                              "Price 2 = Price Index + Moving Average (30 seconds basis), the basis sampled every second as the bid/ask average minus the Price Index. Source: "
                              "https://www.binance.com/en/support/faq/how-to-calculate-mark-price-in-binance-futures-360033525071 (read 3 Dec 2026)",
        index_price_definition="Weighted average spot price across several exchanges (e.g. Binance, KuCoin, OKX, Bybit, Coinbase, Kraken): sum of weight x the symbol's spot price "
                               "on each; an exchange with no data for 5 minutes gets weight zero. Source: the same FAQ, Price Index section (read 3 Dec 2026)",
        notes="amend = PUT /fapi/v1/order (price/quantity), keeps selfTradePreventionMode; "
              "STP only applies with IOC, GTC or GTD",
    ),
    ("BYBIT", "SPOT"): VenueCapabilities(
        "BYBIT", "SPOT",
        order_types=("Limit", "Market"),
        time_in_force=("GTC", "IOC", "FOK", "PostOnly"),
        post_only="time in force PostOnly",
        reduce_only="NONE",
        amend="SUPPORTED",
        self_trade_prevention=("CancelMaker", "CancelTaker", "CancelBoth"),
        rate_limits=(RateLimit("IP", "HTTP", 600, 5, "requests", "DOCUMENTED"),
                     RateLimit("UID_ENDPOINT", "/v5/order/create", 20, 1, "requests", "ASSUMED"),
                     RateLimit("UID_ENDPOINT", "/v5/order/amend", 10, 1, "requests", "ASSUMED"),
                     RateLimit("UID_ENDPOINT", "/v5/order/cancel", 20, 1, "requests", "ASSUMED")),
        sources=BYBIT_DOCS,
        assumed=("self_trade_prevention", "rate_limits:UID_ENDPOINT", "authentication", "recovery_api"),
        notes="reduceOnly is not valid for spot; per-UID limits are per endpoint (spot/linear mapping "
              "of the documented 10/s and 20/s values not confirmed)",
        authentication="ASSUMED (from the transport, not re-read 3 Dec): HMAC SHA256 of timestamp + key + recv_window + payload; headers X-BAPI-API-KEY, X-BAPI-TIMESTAMP, "
                       "X-BAPI-RECV-WINDOW (5000), X-BAPI-SIGN, X-BAPI-SIGN-TYPE 2",
        recovery_api=("GET /v5/order/realtime (by orderLinkId)",),
        replace_queue_priority="NOT_STATED in https://bybit-exchange.github.io/docs/v5/order/amend-order (read 3 Dec); assumed LOSES",
    ),
    ("BYBIT", "PERP"): VenueCapabilities(
        "BYBIT", "PERP",
        order_types=("Limit", "Market"),
        time_in_force=("GTC", "IOC", "FOK", "PostOnly"),
        post_only="time in force PostOnly",
        reduce_only="VENUE",
        amend="SUPPORTED",
        self_trade_prevention=("CancelMaker", "CancelTaker", "CancelBoth"),
        rate_limits=(RateLimit("IP", "HTTP", 600, 5, "requests", "DOCUMENTED"),
                     RateLimit("UID_ENDPOINT", "/v5/order/create", 10, 1, "requests", "ASSUMED"),
                     RateLimit("UID_ENDPOINT", "/v5/order/amend", 10, 1, "requests", "ASSUMED"),
                     RateLimit("UID_ENDPOINT", "/v5/order/cancel", 10, 1, "requests", "ASSUMED")),
        sources=BYBIT_DOCS,
        assumed=("self_trade_prevention", "rate_limits:UID_ENDPOINT", "authentication", "recovery_api"),
        notes="category=linear; positionIdx 0 = one-way mode (the adapter requires one-way)",
        authentication="ASSUMED (from the transport, not re-read 3 Dec): HMAC SHA256 of timestamp + key + recv_window + payload; headers X-BAPI-API-KEY, X-BAPI-TIMESTAMP, "
                       "X-BAPI-RECV-WINDOW (5000), X-BAPI-SIGN, X-BAPI-SIGN-TYPE 2",
        recovery_api=("GET /v5/order/realtime (open orders; one order by orderLinkId)", "GET /v5/order/history", "GET /v5/execution/list", "GET /v5/position/list"),
        replace_queue_priority="NOT_STATED in https://bybit-exchange.github.io/docs/v5/order/amend-order (read 3 Dec); assumed LOSES",
        mark_price_definition="Mark Price = Median(Price 1, Price 2, Last Traded Price); Price 1 = Index Price x [1 + Last Funding Rate x (Time Until Funding / 8)]; "
                              "Price 2 = Index Price + Moving Average (2.5-minute Basis). Source: https://www.bybit.com/en/help-center/article/Mark-Price-Calculation-Perpetual-Contracts "
                              "(read 3 Dec 2026)",
        index_price_definition="The top six spot pairs on major spot exchanges by trading volume, weighted by 24-hour volume (weights updated hourly); a component more than 5% "
                               "from the median is excluded. Source: https://www.bybit.com/en/help-center/article/Index-Price-Calculation (read 3 Dec 2026)",
    ),
    # K3 (owner 27 Nov) / K3B phase 1 (owner 28 Nov): OKX v5 SWAP, demo trading (OKX's testnet), a full venue: post-only maker, amend, IOC hedge. Limits from OKX's v5 docs (EEA copy, read
    # 27 Nov): place, amend, cancel and order details each 60 per 2 s per (user, instrument), shared by REST and websocket. Present only for a session that lists OKX as a trading venue (scoped_rate_limiter builds buckets for the session's venues only).
    ("OKX", "PERP"): VenueCapabilities(
        "OKX", "PERP",
        order_types=("limit", "market", "ioc", "fok", "post_only"),
        time_in_force=("GTC", "IOC", "FOK"),
        post_only="order type post_only (a crossing one is cancelled by the venue with cancelSource 31: v5 docs read 3 Dec, demo drill 2 Dec S4)",
        reduce_only="VENUE",
        amend="SUPPORTED",
        self_trade_prevention=("cancel_maker", "cancel_taker", "cancel_both"),
        rate_limits=(RateLimit("UID_ENDPOINT", "/api/v5/trade/order", 60, 2, "requests", "DOCUMENTED"),
                     RateLimit("UID_ENDPOINT", "/api/v5/trade/amend-order", 60, 2, "requests", "DOCUMENTED"),
                     RateLimit("UID_ENDPOINT", "/api/v5/trade/cancel-order", 60, 2, "requests", "DOCUMENTED"),
                     RateLimit("UID_ENDPOINT", "GET /api/v5/trade/order", 60, 2, "requests", "DOCUMENTED")),
        sources=("https://www.okx.com/docs-v5/en/ (EEA copy my.okx.com/docs-v5/en/ read 27 Nov; the global copy could not be read from this host)",),
        assumed=("self_trade_prevention", "rate_limits: per (user, instrument) kept as per user: the platform trades one instrument per venue"),
        notes="instType SWAP, net position mode (posSide omitted), tdMode cross; sz in contracts (ctVal); demo requests carry x-simulated-trading: 1",
        authentication="From OKX's v5 docs as the transport implements them (K3, 27 Nov; not re-read 3 Dec): OK-ACCESS-SIGN = base64(HMAC SHA256(timestamp + method + path + body)); "
                       "headers OK-ACCESS-KEY, OK-ACCESS-SIGN, OK-ACCESS-TIMESTAMP (ISO), OK-ACCESS-PASSPHRASE; demo adds x-simulated-trading: 1",
        recovery_api=("GET /api/v5/trade/orders-pending", "GET /api/v5/trade/order (by clOrdId)", "GET /api/v5/trade/orders-history", "GET /api/v5/trade/fills (3 days)",
                      "GET /api/v5/account/positions"),
        replace_queue_priority="NOT_STATED in POST /api/v5/trade/amend-order (v5 docs, EEA copy, read 3 Dec); assumed LOSES. Demo drill 2 Dec S5: amending a resting post-only to a "
                               "crossing price was ACCEPTED and the order stayed live, unfilled, until our own cancel (cancelSource 1); its price after the amend was not recorded",
        mark_price_definition="NOT RECORDED: OKX's mark-price article could not be read from this host (3 Dec); the v5 API docs only name the field (markPx). Owner: read it on the VM",
        index_price_definition="NOT RECORDED: the v5 API docs name idxPx (index-tickers) but not its composition; the help article could not be read (3 Dec)",
    ),
}

# SOR AND DESK ORDER (owner 5 Dec) part 5: the self-trade prevention mode of an order, chosen by its PURPOSE (ems.intent.PURPOSE_REDUCES_RISK). Rule (ASSUMED, the owner may change it per purpose
# in the profile's sor.stp): a risk-reducing order (hedge, exit, residual, client hedge) expires OUR resting order it would trade with (the maker side), so the reducing order goes through; a new-risk
# order (entry, rebalance, triangle) is itself expired (the taker side), so the resting order keeps its queue place. The venue's own name for each side, and the payload field that carries it:
STP_NATIVE = {"BINANCE": {"maker": "EXPIRE_MAKER", "taker": "EXPIRE_TAKER", "both": "EXPIRE_BOTH"},
              "BYBIT": {"maker": "CancelMaker", "taker": "CancelTaker", "both": "CancelBoth"},
              "OKX": {"maker": "cancel_maker", "taker": "cancel_taker", "both": "cancel_both"}}
STP_FIELD = {"BINANCE": "selfTradePreventionMode", "BYBIT": "smpType", "OKX": "stpMode"}


def stp_mode(venue: str, product: str, purpose: str, by_purpose: dict | None = None) -> str | None:
    """The venue-native STP mode for an order of `purpose` (None: no purpose, no mode). `by_purpose` {purpose: maker | taker | both} overrides the rule. The mode must be one the venue
    lists (VenueCapabilities.self_trade_prevention), else ValueError (never sent unknown)."""
    if not purpose:
        return None
    from .ems.intent import purpose_reduces_risk
    side = (by_purpose or {}).get(purpose) or ("maker" if purpose_reduces_risk(purpose, False) else "taker")
    native = STP_NATIVE[venue][side]
    if native not in VENUES[(venue, product)].self_trade_prevention:
        raise ValueError(f"{venue} {product} does not list self-trade prevention mode {native!r}")
    return native


# What each of our adapters implements (from crypto_stat_arb.testnet / execution). (e), owner 17 Nov: the two perpetual transports amend IN PLACE (Bybit amend-order, Binance modify-order):
# replace True; the spot transports refuse an amend: replace False.
INTERNAL = AdapterCapabilities("internal simulation / paper", ("LIMIT", "MARKET"), ("GTC", "IOC", "FOK"),
                               post_only=True, reduce_only_sent=True, replace=True)
ADAPTERS: dict[tuple[str, str], AdapterCapabilities] = {
    ("BINANCE", "SPOT"): AdapterCapabilities("BinanceSpotTestnetTransport", ("LIMIT", "MARKET"),
                                             ("GTC", "IOC", "FOK"), post_only=True,
                                             reduce_only_sent=False, replace=False),
    ("BINANCE", "PERP"): AdapterCapabilities("BinanceFuturesTestnetTransport", ("LIMIT", "MARKET"),
                                             ("GTC", "IOC", "FOK"), post_only=True,
                                             reduce_only_sent=True, replace=True),
    ("BYBIT", "SPOT"): AdapterCapabilities("BybitV5TestnetTransport", ("LIMIT", "MARKET"),
                                           ("GTC", "IOC", "FOK"), post_only=True,
                                           reduce_only_sent=False, replace=False),
    ("BYBIT", "PERP"): AdapterCapabilities("BybitV5LinearTestnetTransport", ("LIMIT", "MARKET"),
                                           ("GTC", "IOC", "FOK"), post_only=True,
                                           reduce_only_sent=True, replace=True),
    ("OKX", "PERP"): AdapterCapabilities("OkxV5SwapDemoTransport", ("LIMIT", "MARKET"),       # K3B (28 Nov): a full venue: post-only, GTC/IOC/FOK, reduce-only, amend in place
                                         ("GTC", "IOC", "FOK"), post_only=True,
                                         reduce_only_sent=True, replace=True),
}

_VENUE_ORDER_TYPE = {"Limit": "LIMIT", "Market": "MARKET", "LIMIT_MAKER": "LIMIT",
                     "limit": "LIMIT", "market": "MARKET"}      # OKX ordType names (three-venue replay, owner 3 Dec): without them every OKX route had no order type and the router refused every OKX order
                                                                # (order_type_unsupported); OKX's ioc / fok / post_only ordTypes are time-in-force or post-only here, not order types


def product_of(product_type: str) -> str:
    from .funding import is_perpetual

    return "PERP" if is_perpetual(product_type) else "SPOT"


def capabilities(venue: str, product_type: str) -> VenueCapabilities:
    key = (venue, product_of(product_type))
    if key not in VENUES:
        raise ValueError(f"no capability entry for {venue} {key[1]}: add it to crypto_stat_arb.capabilities")
    return VENUES[key]


def effective(venue: str, product_type: str, *, testnet: bool) -> dict[str, Any]:
    """What the platform can actually use on this route: venue ∩ adapter."""
    venue_caps = capabilities(venue, product_type)
    adapter = ADAPTERS[(venue, venue_caps.product)] if testnet else INTERNAL
    venue_types = {_VENUE_ORDER_TYPE.get(t, t) for t in venue_caps.order_types}
    return {
        "venue": venue, "product": venue_caps.product, "adapter": adapter.name,
        "order_types": sorted(venue_types & set(adapter.order_types)),
        "time_in_force": sorted(set(venue_caps.time_in_force) & set(adapter.time_in_force)),
        "post_only": adapter.post_only and bool(venue_caps.post_only),
        # Reduce-only stays accepted on spot (the OMS sizes unwinds to the residual), but it
        # is platform-enforced only: the venue cannot reject an order that would flip the position.
        "reduce_only": ("VENUE" if venue_caps.reduce_only == "VENUE" and (adapter.reduce_only_sent or not testnet)
                        else "PLATFORM_ONLY"),
        "replace": adapter.replace and venue_caps.amend == "SUPPORTED",
        "self_trade_prevention": adapter.self_trade_prevention and bool(venue_caps.self_trade_prevention),
    }


def configure_route(status: VenueRouteStatus, venue: str, product_type: str, *, testnet: bool) -> VenueRouteStatus:
    caps = effective(venue, product_type, testnet=testnet)
    status.supported_order_types = frozenset(OrderType(t) for t in caps["order_types"])
    status.supported_time_in_force = frozenset(TimeInForce(t) for t in caps["time_in_force"])
    status.supports_post_only = caps["post_only"]
    status.supports_reduce_only = True                       # VENUE or PLATFORM_ONLY: both accepted
    status.supports_replace = caps["replace"]
    return status


def scoped_rate_limiter(routes: dict[str, str], *, quote_share: float = 0.8, quote_min_free: int = 2, poll_share: float = 0.5, poll_min_free: int = 4):
    """EMS02: a ScopedRateLimiter for ``{venue: product_type}`` from the matrix's rate limits."""
    from .rate_limits import ScopedRateLimiter

    limits = {}
    for venue, product_type in routes.items():
        caps = capabilities(venue, product_type)
        limits[(venue, caps.product)] = caps.rate_limits
    return ScopedRateLimiter(limits, quote_share=quote_share, quote_min_free=quote_min_free, poll_share=poll_share, poll_min_free=poll_min_free)


def report(venues: tuple[str, ...] | None = None) -> list[dict[str, Any]]:
    rows = []
    for (venue, product), caps in sorted(VENUES.items()):
        if venues and venue not in venues:
            continue
        rows.append({"venue_capabilities": asdict(caps),
                     "adapter_testnet": asdict(ADAPTERS[(venue, product)]),
                     "effective_internal": effective(venue, product, testnet=False),
                     "effective_testnet": effective(venue, product, testnet=True),
                     "as_of": AS_OF})
    return rows
