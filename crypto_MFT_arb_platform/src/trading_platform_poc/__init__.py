"""Trading platform proof-of-concept package."""

from importlib.metadata import PackageNotFoundError, version

# The wheel's distribution is `cryptomft-sdk` since 10 Dec (owner); an older install is `hft-platform-kit`.
__version__ = "0.2.0"
for _distribution in ("cryptomft-sdk", "hft-platform-kit"):
    try:
        __version__ = version(_distribution)
        break
    except PackageNotFoundError:  # pragma: no cover - source checkout fallback
        continue
