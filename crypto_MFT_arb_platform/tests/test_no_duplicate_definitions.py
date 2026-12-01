"""Guard (owner 29 Nov, "Yes, clear them"): no class body defines the same method name twice and no module defines the same top-level function twice, in the core
(src/crypto_stat_arb) and the backtester (src/new_backtest). Python keeps the LAST definition silently, so a stale copy above it reads as live code (SessionReplay had eight such names,
seven identical and `_book` different; the dead copies were removed 29 Nov).

Not scanned: the stale nested copy (crypto_stat_arb/crypto_MFT_arb_platform), the older backtester (advanced_backtest), frozen snapshots (snap*), backups (_backups) and __pycache__.
Not counted as a duplicate (language patterns that reuse a name on purpose): a property's .setter/.getter/.deleter, typing.overload stubs, and functools.singledispatch .register."""
from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
ROOTS = (SRC / "crypto_stat_arb", SRC / "new_backtest")
SKIP_PARTS = {"crypto_MFT_arb_platform", "advanced_backtest", "_backups", "__pycache__"}


def _skipped(path: Path, root: Path) -> bool:
    parts = path.relative_to(root).parts
    return any(p in SKIP_PARTS or p.startswith("snap") for p in parts[:-1])


def _reuses_name_on_purpose(node: ast.AST) -> bool:
    for d in getattr(node, "decorator_list", ()):
        if isinstance(d, ast.Attribute) and d.attr in ("setter", "getter", "deleter", "register"):
            return True
        if isinstance(d, ast.Name) and d.id == "overload" or isinstance(d, ast.Attribute) and d.attr == "overload":
            return True
    return False


def duplicate_definitions(source: str, label: str) -> list[str]:
    found = []

    def scan(body, owner):
        seen: dict[str, int] = {}
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not _reuses_name_on_purpose(node):
                if node.name in seen:
                    found.append(f"{label}: {owner}.{node.name} defined at lines {seen[node.name]} and {node.lineno}")
                seen[node.name] = node.lineno
            elif isinstance(node, ast.ClassDef):
                scan(node.body, node.name)

    scan(ast.parse(source, filename=label).body, "<module>")
    return found


def test_no_method_or_function_is_defined_twice():
    scanned, found = 0, []
    for root in ROOTS:
        for path in sorted(root.rglob("*.py")):
            if _skipped(path, root):
                continue
            scanned += 1
            found += duplicate_definitions(path.read_text(), str(path.relative_to(SRC)))
    assert scanned > 100, f"only {scanned} files scanned: the roots moved?"
    assert not found, "defined twice (Python keeps the last one; delete the dead copy):\n" + "\n".join(found)


def test_the_guard_sees_a_duplicate_method_and_not_a_property_setter():
    code = "class A:\n    def f(self):\n        return 1\n\n    @property\n    def p(self):\n        return 1\n\n    @p.setter\n    def p(self, v):\n        pass\n\n    def f(self):\n        return 2\n\ndef g():\n    pass\n\ndef g():\n    pass\n"
    assert duplicate_definitions(code, "sample.py") == ["sample.py: A.f defined at lines 2 and 13", "sample.py: <module>.g defined at lines 16 and 19"]
