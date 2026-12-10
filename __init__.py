"""Research-grade multi-venue stat-arb platform core."""

__version__ = "0.1.0"

from .sdk import (  # noqa: E402,F401
    STRATEGY_SDK_VERSION,
    CrossVenueSDKStrategy,
    RuntimeMode,
    StrategyContext,
    StrategyProtocol,
    StrategyRunResult,
    StrategyRuntime,
)


def __getattr__(name: str):
    """NEW SDK BUILD T13a: TestnetVenueAdapter now lives in crypto_stat_arb.testnet. Loaded lazily so that importing the package
    (every replay) does not import the testnet transports."""
    if name == "TestnetVenueAdapter":
        from .testnet import TestnetVenueAdapter

        return TestnetVenueAdapter
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
