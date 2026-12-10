"""CryptoMFT SDK: one stable import path over the whole platform, in pipeline order (NEW SDK BUILD, owner 10 Dec 2026).

    recording -> reference -> normalize -> quality -> books -> features -> strategy -> oms -> risk -> ledger -> economics -> funding
    -> accounting -> simulation -> backtest (backtest.legacy) -> forward -> ems -> sor -> costs -> reports -> ops -> config -> cli -> research

Every name in a module is the core's own object (`crypto_stat_arb`, `new_backtest`) under a stable path, or a small SDK function that only
calls the core: the SDK holds no trading logic, and no SDK name sends an order around the session's risk checks. Importing this package
imports nothing else: `from cryptomft_sdk import backtest` loads the core modules that module exposes, no sooner.

Layers: STABLE (signature kept within a minor version), RESEARCH (EXPLORATORY, may change), LEGACY (reference profiles and migration only).
Queue model v2 is a calibrated L2 queue model, never an L3 reconstruction. Surface, capabilities and data flow: docs/sdk_surface.md,
docs/sdk_capabilities.md, docs/sdk_dataflow.md (generated from the code). Guide: docs/sdk_guide.md.
"""
from __future__ import annotations

import importlib
from typing import Any

from ._version import __version__

MODULES = ("recording", "reference", "normalize", "quality", "books", "features", "strategy", "oms", "risk", "ledger", "economics",
           "funding", "accounting", "simulation", "backtest", "forward", "ems", "sor", "costs", "reports", "ops", "config", "cli", "research")

__all__ = ["__version__", *MODULES]


def __getattr__(name: str) -> Any:          # lazy: a module is imported on first use, so `import cryptomft_sdk` has no side effects
    if name in MODULES:
        mod = importlib.import_module(f"{__name__}.{name}")
        globals()[name] = mod
        return mod
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(MODULES))
