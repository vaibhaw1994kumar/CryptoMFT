"""Effective-dated maker/taker/rebate fee schedule (MR-09, ECO01).

A rule applies from ``effective_from_ns`` until the next rule for the same
venue and instrument scope. Positive bps are costs; negative bps are rebates.
``instrument_id="*"`` is a venue-wide rule; an instrument-specific rule always
wins over the venue-wide rule effective at the same time.

``fee_asset`` is the asset the venue charges in: ``QUOTE`` (default), ``BASE``
or an explicit token symbol (e.g. ``BNB``). ``source`` says whether the rate is
``VERIFIED`` for this account or ``ASSUMED`` (e.g. a default tier). With
``conservative_unverified`` an assumed *negative* rate is not credited (booked
at 0 bps) until the tier is verified. That covers maker rebates and any
negative taker rate alike; assumed costs are kept as configured.

There is one rate path: ``FeeRule.effective_bps`` / ``FeeSchedule.rate_bps``
/ ``InstrumentMaster.fee_bps`` all return the rate that is booked, so edge
filters, simulators and the ledger cannot disagree. ``raw_rate_bps`` exposes
the configured number for reporting only.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal
from enum import StrEnum
from typing import Any, Iterable, Mapping


class Liquidity(StrEnum):
    MAKER = "MAKER"
    TAKER = "TAKER"


class FeeSource(StrEnum):
    VERIFIED = "VERIFIED"
    ASSUMED = "ASSUMED"
    # B2 (owner 7 Nov): a public schedule for the account's tier, not yet read from the account. Treated as unverified everywhere (conservative_unverified applies); the label survives on every booked fee.
    PUBLIC_SCHEDULE_UNVERIFIED = "PUBLIC_SCHEDULE_UNVERIFIED"


def parse_effective_ns(value: Any) -> int:
    """Accept integer nanoseconds or an ISO-8601 timestamp (UTC if naive)."""
    if value is None or value == "":
        return 0
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if text.lstrip("-").isdigit():
        return int(text)
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp()) * 1_000_000_000 + parsed.microsecond * 1_000


@dataclass(frozen=True, slots=True)
class FeeRule:
    venue: str
    maker_bps: Decimal
    taker_bps: Decimal
    effective_from_ns: int = 0
    instrument_id: str = "*"
    tier: str = ""
    fee_asset: str = "QUOTE"
    source: FeeSource = FeeSource.ASSUMED
    conservative_unverified: bool = False

    def to_dict(self) -> dict[str, Any]:
        row = asdict(self)
        row["maker_bps"] = str(self.maker_bps)
        row["taker_bps"] = str(self.taker_bps)
        row["source"] = self.source.value
        return row

    def effective_bps(self, liquidity: "Liquidity") -> tuple[Decimal, str]:
        """Rate actually booked for ``liquidity`` and the label for its source."""
        bps = self.maker_bps if liquidity == Liquidity.MAKER else self.taker_bps
        if self.source == FeeSource.VERIFIED:
            return bps, FeeSource.VERIFIED.value
        if self.conservative_unverified and bps < 0:
            return Decimal("0"), "CONSERVATIVE_ASSUMED"
        if self.source == FeeSource.PUBLIC_SCHEDULE_UNVERIFIED:
            return bps, "ASSUMED_" + FeeSource.PUBLIC_SCHEDULE_UNVERIFIED.value      # still an ASSUMED fee for the ledger, with its own label
        return bps, FeeSource.ASSUMED.value


class FeeSchedule:
    schema_version = "1.0.0"

    def __init__(self, rules: Iterable[FeeRule] = ()) -> None:
        self._rules: dict[tuple[str, str], list[FeeRule]] = {}
        for rule in rules:
            self.add(rule)

    def add(self, rule: FeeRule) -> None:
        versions = self._rules.setdefault((rule.venue, rule.instrument_id), [])
        if any(item.effective_from_ns == rule.effective_from_ns for item in versions):
            raise ValueError(
                f"duplicate fee rule for {rule.venue}/{rule.instrument_id} "
                f"at {rule.effective_from_ns}"
            )
        versions.append(rule)
        versions.sort(key=lambda item: item.effective_from_ns)

    def __bool__(self) -> bool:
        return bool(self._rules)

    @staticmethod
    def _effective(versions: list[FeeRule], at_ns: int | None) -> FeeRule | None:
        if not versions:
            return None
        if at_ns is None:
            return versions[-1]
        found = None
        for rule in versions:
            if rule.effective_from_ns <= at_ns:
                found = rule
            else:
                break
        return found

    def rule(
        self, venue: str, instrument_id: str, at_ns: int | None = None
    ) -> FeeRule | None:
        specific = self._effective(self._rules.get((venue, instrument_id), []), at_ns)
        if specific is not None:
            return specific
        return self._effective(self._rules.get((venue, "*"), []), at_ns)

    def rate_bps(
        self, venue: str, instrument_id: str, liquidity: Liquidity,
        at_ns: int | None = None,
    ) -> Decimal | None:
        """The rate actually booked (conservative policy applied); None without a rule."""
        rule = self.rule(venue, instrument_id, at_ns)
        if rule is None:
            return None
        return rule.effective_bps(liquidity)[0]

    def raw_rate_bps(
        self, venue: str, instrument_id: str, liquidity: Liquidity,
        at_ns: int | None = None,
    ) -> Decimal | None:
        """The configured rate before the conservative policy. For reporting only."""
        rule = self.rule(venue, instrument_id, at_ns)
        if rule is None:
            return None
        return rule.maker_bps if liquidity == Liquidity.MAKER else rule.taker_bps

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "rules": [
                rule.to_dict()
                for _, versions in sorted(self._rules.items()) for rule in versions
            ],
        }

    @classmethod
    def from_config(cls, rows: Iterable[dict[str, Any]]) -> "FeeSchedule":
        return cls(
            FeeRule(
                venue=str(row["venue"]),
                instrument_id=str(row.get("instrument_id", "*")),
                maker_bps=Decimal(str(row["maker_fee_bps"])),
                taker_bps=Decimal(str(row["taker_fee_bps"])),
                effective_from_ns=parse_effective_ns(row.get("effective_from")),
                tier=str(row.get("tier", "")),
                fee_asset=str(row.get("fee_asset", "QUOTE")).upper(),
                source=FeeSource(str(row.get("fee_source", "ASSUMED")).upper()),
                conservative_unverified=bool(row.get("conservative_unverified", False)),
            )
            for row in rows
        )


# Named fee tiers for the backtester's profiles (B2 step 4). One place for every number a perp-perp run books: a profile names a tier per venue, the run builds its schedule from these rows.
# Rates are per instrument class (a linear USDT perp, SOLUSDT); the instrument id is filled in when the rows are built. They are NOT the live/paper config (config/perp_research.json).
FEE_TIERS: dict[str, dict[str, Any]] = {
    "bybit_perp_mm": {"venue": "BYBIT", "maker_fee_bps": "-0.5", "taker_fee_bps": "5.5", "fee_source": "ASSUMED", "conservative_unverified": False,
                      "tier": "bybit_perp_mm: SCENARIO (maker rebate unconfirmed: needs the market maker program; the rebate is credited here on purpose)"},
    "binance_perp_vip0": {"venue": "BINANCE", "maker_fee_bps": "2.0", "taker_fee_bps": "5.0", "fee_source": "ASSUMED", "conservative_unverified": False,
                          "tier": "binance_perp_vip0: ASSUMED default tier"},
    "bybit_perp_vip5": {"venue": "BYBIT", "maker_fee_bps": "1.0", "taker_fee_bps": "3.2", "fee_source": "PUBLIC_SCHEDULE_UNVERIFIED", "conservative_unverified": True,
                        "tier": "bybit_perp_vip5: linear VIP 5 (owner-confirmed tier), public schedule as given by the owner 7 Nov 2026, account SOLUSDT rates not read"},
    "binance_perp_vip9": {"venue": "BINANCE", "maker_fee_bps": "0.0", "taker_fee_bps": "1.7", "fee_source": "PUBLIC_SCHEDULE_UNVERIFIED", "conservative_unverified": True,
                          "tier": "binance_perp_vip9: USD-M VIP 9 (owner-confirmed tier), public schedule as given by the owner 7 Nov 2026, account SOLUSDT rates not read; "
                                  "with BNB the taker is 1.53 (recorded, not built: a BNB fee needs a BNB price)"},
}


# Three-venue replay (owner 3 Dec, client proof order step 3): OKX's regular-user USDT-margined swap rates (maker 2.0 / taker 5.0 bps), ASSUMED: no OKX account rate has been read (the demo fee
# reader exists, testnet.py, but no reading is on record). Replay only; a live session with OKX reads and checks the account's rates as for every venue.
FEE_TIERS["okx_perp_regular"] = {"venue": "OKX", "maker_fee_bps": "2.0", "taker_fee_bps": "5.0", "fee_source": "ASSUMED", "conservative_unverified": False,
                                 "tier": "okx_perp_regular: ASSUMED regular-user swap rates (no account rate read); three-venue replay only"}


# EMS 4 Dec (owner: the capital-plan tiers Bybit Supreme VIP, Binance VIP 9, OKX VIP 9). Public schedules, NOT read from an account (conservative: OKX VIP 9's -0.5 maker rebate is never credited, it
# books 0; raw_rate_bps keeps -0.5 for reports). A live session with these tiers still reads and checks the account's own rates at start-up (oms.account_fee_check).
FEE_TIERS.update({
    "bybit_perp_supreme_vip": {"venue": "BYBIT", "maker_fee_bps": "0.0", "taker_fee_bps": "3.0", "fee_source": "PUBLIC_SCHEDULE_UNVERIFIED", "conservative_unverified": True,
                               "tier": "bybit_perp_supreme_vip: Supreme VIP perpetuals, bybit.com Help Center Trading-Fee-Structure (updated 2026-11-20; base rates, may vary by region; "
                                       "its VIP 5 row matches bybit_perp_vip5), account SOLUSDT rates not read"},
    "okx_perp_vip9": {"venue": "OKX", "maker_fee_bps": "-0.5", "taker_fee_bps": "1.5", "fee_source": "PUBLIC_SCHEDULE_UNVERIFIED", "conservative_unverified": True,
                      "tier": "okx_perp_vip9: VIP 9 USDT-margined swaps from a third-party guide (coingree.com OKX fees, Nov 2026; secondhand, not OKX's own page; OKX entity not decided), "
                              "account rates not read; the maker rebate is not credited (conservative)"},
})


# Owner 22 Nov (A3 T1): the testnet accounts' own SOLUSDT rates as the start-up fee check read them on 22 Nov 2026 (Bybit testnet 2.0 / 5.5 bps, Binance USD-M testnet 2.0 / 4.0 bps). TESTNET ONLY: the
# testnet command accepts a fee_presets override only to these tiers (cli.TESTNET_FEE_TIERS), in a labelled case; no profile names them. A mainnet account on these rates would still be read and checked.
FEE_TIERS.update({
    "bybit_perp_testnet": {"venue": "BYBIT", "maker_fee_bps": "2.0", "taker_fee_bps": "5.5", "fee_source": "VERIFIED", "conservative_unverified": False,
                           "tier": "bybit_perp_testnet: the Bybit TESTNET account's SOLUSDT rates read by the start-up fee check, 22 Nov 2026; testnet drills only"},
    "binance_perp_testnet": {"venue": "BINANCE", "maker_fee_bps": "2.0", "taker_fee_bps": "4.0", "fee_source": "VERIFIED", "conservative_unverified": False,
                             "tier": "binance_perp_testnet: the Binance USD-M TESTNET account's SOLUSDT rates read by the start-up fee check, 22 Nov 2026; testnet drills only"},
})
TESTNET_FEE_TIERS = frozenset(("bybit_perp_testnet", "binance_perp_testnet"))


def tier_rows(tiers: dict[str, str], instrument_id: str) -> list[dict[str, Any]]:
    """Config rows (the format FeeSchedule.from_config reads) for {venue name: tier name}; the venue is the tier's own, so a tier cannot be applied to the wrong venue."""
    rows = []
    for venue_name, tier_name in tiers.items():
        if tier_name not in FEE_TIERS:
            raise ValueError(f"unknown fee tier {tier_name!r}; known: {sorted(FEE_TIERS)}")
        row = dict(FEE_TIERS[tier_name])
        if row["venue"].lower() != venue_name.lower():
            raise ValueError(f"fee tier {tier_name!r} belongs to {row['venue']}, not {venue_name}")
        rows.append({"instrument_id": instrument_id, "effective_from": "1970-01-01T00:00:00Z", **row})
    return rows


def schedule_for(tiers: dict[str, str], instrument_id: str) -> "FeeSchedule":
    return FeeSchedule.from_config(tier_rows(tiers, instrument_id))


class AccountFeeMismatch(RuntimeError):
    """The account's own maker/taker rate differs from the rate the profile books, or could not be read (owner 13 Nov: a live or paper session then refuses to start)."""


def verify_account_fee_rates(schedule: "FeeSchedule", instrument_id: str, readers: dict[str, Any], *, at_ns: int | None = None) -> list[dict[str, Any]]:
    """Owner 13 Nov (edge calibration item 2): at live/paper start-up read the account's actual maker/taker rates for the instrument on every venue the schedule covers and compare them, exactly, with the rates the
    profile books (`raw_rate_bps`, before the conservative policy). `readers` maps a venue name of the schedule to an object with `account_fee_rates(instrument_id) -> (maker_fraction, taker_fraction)`, the venue's own
    fractions (0.0002 = 2 bps); the comparison is in Decimal bps, never float. Returns one row per venue/side; raises `AccountFeeMismatch` listing every difference, every venue with no reader, and every read that failed
    (fail closed: a rate that cannot be read is not a rate that matches). Read-only; the rates are the account's own, so they go to the start-up error and the report, never into a request."""
    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    venues = sorted({venue for (venue, _inst) in schedule._rules})
    for venue in venues:
        want_maker = schedule.raw_rate_bps(venue, instrument_id, Liquidity.MAKER, at_ns)
        want_taker = schedule.raw_rate_bps(venue, instrument_id, Liquidity.TAKER, at_ns)
        if want_maker is None or want_taker is None:
            continue
        reader = readers.get(venue)
        if reader is None:
            problems.append(f"{venue}: no account fee reader (the account's rates are not read, so they are not verified)")
            continue
        try:
            maker_fraction, taker_fraction = reader.account_fee_rates(instrument_id)
            got_maker, got_taker = Decimal(str(maker_fraction)) * 10_000, Decimal(str(taker_fraction)) * 10_000
        except Exception as exc:           # any failure to read or parse: the check fails closed
            problems.append(f"{venue}: the account's fee rates could not be read ({type(exc).__name__}: {exc})")
            continue
        for liquidity, want, got in (("MAKER", want_maker, got_maker), ("TAKER", want_taker, got_taker)):
            ok = want == got
            rows.append({"venue": venue, "instrument_id": instrument_id, "liquidity": liquidity, "profile_bps": str(want), "account_bps": str(got), "equal": ok})
            if not ok:
                problems.append(f"{venue} {liquidity}: profile books {want} bps, the account's rate is {got} bps")
    if not venues:
        problems.append("the fee schedule has no venue to verify")
    if problems:
        raise AccountFeeMismatch("account fee rates differ from the profile's fee_presets or are unverified: " + "; ".join(problems))
    return rows


# --- 15 Oct item 4 (owner 3 Dec: "build the fee normaliser as proposed"): the one place for each venue's fee sign and fee asset -----------------------------------------
# The platform's convention: a positive amount is a COST, a rebate negative, in the instrument's QUOTE asset. Venues report differently:
#   BINANCE  userTrades `commission` (+ `commissionAsset`): positive = charged, negative = a rebate.
#   BYBIT    execution `execFee` / order `cumExecFee` (+ `feeCurrency`): positive = charged, negative = a rebate.
#   OKX      order / fill `fee` (+ `feeCcy`) and trade-fee `makerU`/`takerU`: NEGATIVE = charged, positive = a rebate (docs; UNVERIFIED on demo): negated here.
# A fee in an asset other than the quote (BNB fee burn, OKB, MNT...) is never summed as quote: its quote cost is 0, the amount is kept in its own asset and flagged
# FEE_ASSET_NOT_QUOTE (converting it needs that asset's price at the fill, which the snapshot does not have). A missing asset is taken as the quote, as every caller did before.
FEE_ASSET_NOT_QUOTE = "FEE_ASSET_NOT_QUOTE"
VENUE_FEE_SIGN = {"BINANCE": Decimal("1"), "BYBIT": Decimal("1"), "OKX": Decimal("-1")}


@dataclass(frozen=True)
class VenueFee:
    cost_quote: Decimal          # the cost in the quote asset (positive = cost, negative = rebate); 0 when the fee is in another asset
    amount_in_asset: Decimal     # the same convention, in the asset the venue charged in
    asset: str                   # that asset, upper case ("" given = the quote asset)
    flags: tuple[str, ...] = ()  # (FEE_ASSET_NOT_QUOTE,) when the asset is not the quote


def _venue_sign(venue: str) -> Decimal:
    sign = VENUE_FEE_SIGN.get(str(venue).upper())
    if sign is None:
        raise ValueError(f"no fee sign rule for venue {venue!r}")
    return sign


def normalise_venue_fee(venue: str, raw_amount: Any, raw_asset: Any = "", *, quote_asset: str = "USDT", normalise: bool = True) -> VenueFee:
    """One venue-reported fee amount -> the platform's convention (see above). `raw_amount` None or "" is zero. `normalise` False (close-out order, owner 3 Dec: the testnet
    transports' default while operations.fee_normaliser is off): the amount is taken as a quote fee whatever its asset, unflagged, as before 15 Oct item 4."""
    amount = _venue_sign(venue) * (Decimal(str(raw_amount)) if raw_amount not in (None, "") else Decimal("0"))
    asset = str(raw_asset or "").upper() or quote_asset.upper()
    if asset != quote_asset.upper() and normalise:
        return VenueFee(Decimal("0"), amount, asset, (FEE_ASSET_NOT_QUOTE,))
    return VenueFee(amount, amount, asset)


def bybit_order_fee(row: Mapping[str, Any], quote_asset: str = "USDT") -> tuple[Any, str, dict[str, Decimal]]:
    """User 7 Dec (item 5b): a Bybit order's CUMULATIVE fee as (amount, asset, other_assets), for `normalise_venue_fee`. Bybit V5 (docs read 7 Dec, REST open orders and the private order topic):
    `cumFeeDetail` ("linear, spot: Cumulative trading fee details instead of cumExecFee", a currency -> fee map, e.g. {"MNT": "0.00242968"}) wins when it is a non-empty map; `cumExecFee`
    ("linear, spot: Deprecated") + `feeCurrency` otherwise, exactly as before. One currency: its amount and asset. Several: the quote entry is the fee, the others come back apart, never summed.
    Sign: not stated by the docs; taken as cumExecFee's (positive = charged), ASSUMED."""
    detail = row.get("cumFeeDetail")
    if isinstance(detail, Mapping) and detail:
        amounts = {str(asset).upper(): Decimal(str(value)) if value not in (None, "") else Decimal("0") for asset, value in detail.items()}
        if len(amounts) == 1:
            (asset, amount), = amounts.items()
            return amount, asset, {}
        quote = amounts.pop(quote_asset.upper(), Decimal("0"))
        return quote, quote_asset.upper(), amounts
    return row.get("cumExecFee"), str(row.get("feeCurrency") or ""), {}


def normalise_venue_fee_rate(venue: str, raw_rate: Any) -> Decimal:
    """A venue-reported maker/taker fee rate (a fraction) -> the platform's convention, a positive fraction = a cost."""
    return _venue_sign(venue) * Decimal(str(raw_rate))
