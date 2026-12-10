"""Source inventory, read from the code (AST only: nothing here imports the modules it reads).

- `source_root()`: the directory that holds `crypto_stat_arb/` and `new_backtest/` (the checkout's src/, or site-packages).
- `modules()`: dotted name -> file, for the two shipped trees (stale copies, tests, scripts, examples and run folders left out).
- `import_graph()`: module-level AND in-function imports between them (U15a); `reach(entries)` follows it.
- `public_defs(module)`: the public classes and functions a module DEFINES (not the names it imports).
- `classify_files()`: every .py file under src/crypto_stat_arb and src/new_backtest with one class (U4).
"""
from __future__ import annotations

import ast
import fnmatch
from functools import lru_cache
from pathlib import Path

TREES = ("crypto_stat_arb", "new_backtest")
OLD_TREES = ("hft_platform_kit", "trading_platform_poc")
_SKIP_DIRS = {"__pycache__", "crypto_MFT_arb_platform", "tests", "scripts", "examples", "docs", "build", "runs", "data", "reports", "src", ".github", "cpp", "config"}

# The session entry points (NEW SDK BUILD U15a): replay, paper and testnet.
ENTRIES: dict[str, tuple[str, ...]] = {
    "replay": ("new_backtest.batch_backtest", "new_backtest.session_replay"),
    "paper": ("crypto_stat_arb.paper_live",),
    "testnet": ("crypto_stat_arb.testnet", "crypto_stat_arb.session"),
}


def source_root() -> Path:
    import importlib.util
    spec = importlib.util.find_spec("crypto_stat_arb")
    if spec is None or not spec.submodule_search_locations:
        raise RuntimeError("crypto_stat_arb is not importable")
    return Path(next(iter(spec.submodule_search_locations))).resolve().parent


@lru_cache(maxsize=None)
def modules(trees: tuple[str, ...] = TREES + OLD_TREES) -> dict[str, Path]:
    root = source_root()
    out: dict[str, Path] = {}
    for tree in trees:
        base = root / tree
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*.py")):
            rel = p.relative_to(root)
            if any(part in _SKIP_DIRS for part in rel.parts[1:-1]):
                continue
            parts = list(rel.with_suffix("").parts)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            out[".".join(parts)] = p
    return out


def _resolve(current: str, level: int, module: str | None, mods: dict[str, Path]) -> str:
    if level == 0:
        return module or ""
    base = current.split(".")
    if mods[current].name != "__init__.py":
        base = base[:-1]
    if level > 1:
        base = base[: len(base) - (level - 1)]
    return ".".join(base + ([module] if module else []))


@lru_cache(maxsize=None)
def import_graph() -> dict[str, dict[str, str]]:
    """module -> {imported module: 'top' | 'lazy'} (lazy = inside a function). Parent packages count as imported."""
    mods = modules()
    known_tops = set(TREES + OLD_TREES)
    graph: dict[str, dict[str, str]] = {}
    for name, path in mods.items():
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        lazy = {id(sub) for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                for sub in ast.walk(node) if isinstance(sub, (ast.Import, ast.ImportFrom))}
        edges: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                targets = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = _resolve(name, node.level, node.module, mods)
                targets = [base] + [f"{base}.{a.name}" for a in node.names if f"{base}.{a.name}" in mods]
            else:
                continue
            kind = "lazy" if id(node) in lazy else "top"
            for target in targets:
                if not target or target.split(".")[0] not in known_tops:
                    continue
                while target and target not in mods:
                    target = target.rpartition(".")[0]
                chain = target.split(".") if target else []
                for i in range(1, len(chain) + 1):
                    pre = ".".join(chain[:i])
                    if pre in mods and pre != name and (edges.get(pre) in (None, "lazy")):
                        edges[pre] = "top" if kind == "top" else edges.get(pre, "lazy")
        chain = name.split(".")
        for i in range(1, len(chain)):
            edges.setdefault(".".join(chain[:i]), "top")
        graph[name] = edges
    return graph


def reach(entries: tuple[str, ...], include_lazy: bool = True) -> frozenset[str]:
    graph = import_graph()
    seen: set[str] = set()
    todo = list(entries)
    while todo:
        m = todo.pop()
        if m in seen or m not in graph:
            continue
        seen.add(m)
        todo.extend(t for t, k in graph[m].items() if include_lazy or k == "top")
    return frozenset(seen)


@lru_cache(maxsize=None)
def modes_of() -> dict[str, tuple[str, ...]]:
    """core module -> the session modes whose entry points reach it (static graph, every edge)."""
    sets = {mode: reach(entries) for mode, entries in ENTRIES.items()}
    return {m: tuple(mode for mode in ENTRIES if m in sets[mode]) for m in modules()}


def public_defs(module: str) -> list[tuple[str, str]]:
    """(name, 'class' | 'function') for every public top-level class and function DEFINED in the module, in file order."""
    path = modules()[module]
    tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    out = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and not node.name.startswith("_"):
            out.append((node.name, "class" if isinstance(node, ast.ClassDef) else "function"))
    return out


def _all_py_files() -> list[str]:
    root = source_root()
    out = []
    for tree in TREES:
        for p in sorted((root / tree).rglob("*.py")):
            if "__pycache__" in p.parts:
                continue
            out.append(p.relative_to(root).as_posix())
    return out


def classify_files() -> dict[str, tuple[str, str]]:
    """rel path -> (class, detail) for every .py file under src/crypto_stat_arb and src/new_backtest. Class 'UNCLASSIFIED' is a defect (U4)."""
    from . import _layout as L
    root = source_root()
    mods = modules()
    path_of = {m: p.relative_to(root).as_posix() for m, p in mods.items()}
    exposed: dict[str, list[str]] = {}
    for sdk, core, _layer, _names in L.EXPOSE:
        rel = path_of.get(core)
        if rel is not None and sdk not in exposed.setdefault(rel, []):
            exposed[rel].append(sdk)
    out: dict[str, tuple[str, str]] = {}
    for rel in _all_py_files():
        if rel in L.RETIRE_AT_T13:
            out[rel] = (L.RETIRED, f"exposed in {', '.join('cryptomft_sdk.' + s for s in exposed.get(rel, []))}; T13a (10 Dec) moved the testnet adapter into testnet.py; the strategy runtime that remains is logic (U1) and on the import path: its fate is the owner's decision")
            continue
        if rel in exposed:
            out[rel] = ("exposed", ", ".join("cryptomft_sdk." + s for s in exposed[rel]))
            continue
        try:
            head = (root / rel).read_text(encoding="utf-8", errors="replace")[:400]
        except OSError:
            head = ""
        if L.REEXPORT_MARKER in head:
            out[rel] = (L.REEXPORT, "Temporary re-export of a core module (removed in Phase F; not in this build)")
            continue
        for pattern, cls, detail in L.FILE_RULES:
            if fnmatch.fnmatch(rel, pattern):
                out[rel] = (cls, detail)
                break
        else:
            out[rel] = ("UNCLASSIFIED", "no rule in cryptomft_sdk._layout and not exposed")
    return out
