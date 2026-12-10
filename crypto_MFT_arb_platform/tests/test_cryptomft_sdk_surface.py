"""NEW SDK BUILD (owner 10 Dec 2026): the SDK's surface is generated from the code and stays in step with it (T1, T2, U4, U11, U12, U13).

A change to the core that adds, removes or renames a public name, a switch or a schema key makes `--check` fail until
`python -m cryptomft_sdk._generate` is run and the change is reviewed in docs/sdk_surface.md / sdk_capabilities.md (the surface-change test)."""
from __future__ import annotations

import ast
import glob
import importlib
import importlib.util
import inspect
import re
import unittest
from pathlib import Path

import cryptomft_sdk
from cryptomft_sdk import _generate as G
from cryptomft_sdk import _inventory as inv
from cryptomft_sdk import _layout as L
from cryptomft_sdk import _requirements as R

PLATFORM = Path(__file__).resolve().parents[1]
BASELINE_RUN = PLATFORM.parent / "out" / "integration" / "identity_baselines_3dec" / "v118_off_3h"


class GeneratedFilesMatchTheCode(unittest.TestCase):
    def test_generated_modules_and_documents_are_current(self):
        self.assertEqual(G.main(["--check"]), 0, "run: PYTHONPATH=src python3.12 -m cryptomft_sdk._generate, then review the diff")

    def test_package_lists_every_top_level_module(self):
        top = tuple(m for m in L.SDK_MODULES if "." not in m)
        self.assertEqual(cryptomft_sdk.MODULES, top)
        self.assertEqual(set(cryptomft_sdk.__all__), {"__version__", *top})

    def test_one_version_source(self):
        from cryptomft_sdk._version import __version__
        self.assertEqual(cryptomft_sdk.__version__, __version__)
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")

    def test_the_wheel_metadata_reads_the_one_version_source(self):
        """Owner 10 Dec ("Yes, fix it"): the wheel is `cryptomft-sdk` and its version IS _version.py; fails if the packaging diverges."""
        import tomllib
        root = Path(cryptomft_sdk.__file__).resolve().parents[2]
        project_file = root / "pyproject.toml"
        if not project_file.exists():
            self.skipTest("no pyproject.toml beside the package (installed wheel)")
        doc = tomllib.loads(project_file.read_text(encoding="utf-8"))
        self.assertEqual(doc["project"]["name"], "cryptomft-sdk")
        self.assertNotIn("version", doc["project"])                       # no second, static number
        self.assertIn("version", doc["project"]["dynamic"])
        meta = doc["tool"]["scikit-build"]["metadata"]["version"]
        self.assertEqual(meta["provider"], "scikit_build_core.metadata.regex")
        self.assertEqual((root / meta["input"]).resolve(), (Path(cryptomft_sdk.__file__).parent / "_version.py").resolve())
        spec = importlib.util.spec_from_file_location("sbom", root / "scripts" / "sbom.py")
        sbom = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sbom)
        self.assertEqual(sbom._dynamic_version(doc, root), cryptomft_sdk.__version__)


class EveryNameIsTheCoresOwnObject(unittest.TestCase):
    """Design rule 1: the SDK exposes the core, it never copies logic."""

    def test_every_exported_name_resolves_to_the_core_object(self):
        for sdk in L.SDK_MODULES:
            mod = importlib.import_module("cryptomft_sdk." + sdk)
            for row in G.exports(sdk):
                with self.subTest(module=sdk, name=row["name"]):
                    self.assertIn(row["name"], mod.__all__)
                    core = importlib.import_module(row["source"])
                    self.assertIs(getattr(mod, row["name"]), getattr(core, row["attr"]))

    def test_sdk_modules_define_nothing(self):
        """Generated SDK modules hold imports and __all__ only: no def, no class, no assignment but __all__."""
        for sdk in L.SDK_MODULES:
            path = G._module_file(sdk)
            tree = ast.parse(path.read_text())
            for node in tree.body:
                with self.subTest(file=path.name, line=getattr(node, "lineno", 0)):
                    ok = isinstance(node, (ast.Import, ast.ImportFrom, ast.Expr)) or (
                        isinstance(node, ast.Assign) and [t.id for t in node.targets if isinstance(t, ast.Name)] == ["__all__"])
                    self.assertTrue(ok, ast.dump(node)[:120])

    def test_layers_are_known(self):
        for _sdk, _core, layer, _names in L.EXPOSE:
            self.assertIn(layer, (L.STABLE, L.RESEARCH, L.LEGACY))

    def test_research_and_legacy_are_labelled(self):
        self.assertIn("EXPLORATORY", importlib.import_module("cryptomft_sdk.research").__doc__)
        self.assertIn("LEGACY", importlib.import_module("cryptomft_sdk.backtest.legacy").__doc__)


class QueueModelV2Wording(unittest.TestCase):
    """T6: queue model v2 is a calibrated L2 queue model, never an L3 reconstruction; never call it L3-aware."""

    def test_simulation_says_calibrated_l2(self):
        doc = importlib.import_module("cryptomft_sdk.simulation").__doc__
        self.assertIn("calibrated L2 queue model, never an L3 reconstruction", doc)

    def test_no_sdk_text_calls_it_l3_aware(self):
        pkg = Path(cryptomft_sdk.__file__).parent
        texts = [p.read_text() for p in pkg.rglob("*.py")]
        texts += [(PLATFORM / "docs" / n).read_text() for n in ("sdk_surface.md", "sdk_capabilities.md", "sdk_dataflow.md", "sdk_guide.md")
                  if (PLATFORM / "docs" / n).exists()]
        for t in texts:
            self.assertIsNone(re.search(r"L3[- ]aware", t, re.I))

    def test_the_queue_v2_acceptance_tests_exercise_sdk_objects(self):
        """Every class or function the queue model v2 tests import is reachable, as the same object, through an SDK module."""
        sdk_ids = set()
        for sdk in L.SDK_MODULES:
            mod = importlib.import_module("cryptomft_sdk." + sdk)
            sdk_ids.update(id(getattr(mod, n)) for n in mod.__all__)
        checked = 0
        for f in sorted(glob.glob(str(PLATFORM / "tests" / "test_queue_v2_*.py"))):
            for node in ast.walk(ast.parse(Path(f).read_text())):
                if not (isinstance(node, ast.ImportFrom) and node.module and "queue_v2" in node.module):
                    continue
                mod = importlib.import_module(node.module)
                for alias in node.names:
                    obj = getattr(mod, alias.name, None)
                    if obj is None or not (inspect.isclass(obj) or inspect.isfunction(obj)):
                        continue
                    checked += 1
                    with self.subTest(test=Path(f).name, name=alias.name):
                        self.assertIn(id(obj), sdk_ids)
        self.assertGreater(checked, 0)


class EveryFileIsClassified(unittest.TestCase):
    """U4: every .py file under src/crypto_stat_arb and src/new_backtest is in the SDK, internal, legacy, a re-export, retired, a tool or run output."""

    def test_no_unclassified_file(self):
        rows = inv.classify_files()
        self.assertGreater(len(rows), 200)
        bad = sorted(p for p, (cls, _d) in rows.items() if cls == "UNCLASSIFIED")
        self.assertEqual(bad, [], "classify these in cryptomft_sdk/_layout.py (EXPOSE or FILE_RULES)")


class CapabilityCatalogue(unittest.TestCase):
    """U11: the catalogue lists every switch and every schema key, generated from the code."""

    def test_every_switch_and_schema_key_has_a_row(self):
        from crypto_stat_arb.config_schema import SCHEMA
        from new_backtest.profiles import SWITCHES
        keys = {r["key"] for r in G.capability_rows()}
        for s in SWITCHES:
            self.assertIn(s.key, keys)
        for k in G._flatten_schema(SCHEMA):
            self.assertIn(k, keys)


class CoverageMatrix(unittest.TestCase):
    """U12, U17: every requirement ID has a row; no ID twice."""

    REQUIRED = (
        [f"GAP{i:02d}" for i in range(1, 5)] + [f"REF{i:02d}" for i in range(1, 6)] + [f"DAT{i:02d}" for i in range(1, 8)]
        + [f"ECO{i:02d}" for i in range(1, 7)] + [f"SDK{i:02d}" for i in range(1, 8)] + [f"OMS{i:02d}" for i in range(1, 5)]
        + [f"EMS{i:02d}" for i in range(1, 4)] + [f"STR{i:02d}" for i in range(1, 7)] + [f"CLK{i:02d}" for i in range(1, 8)]
        + [f"SIM{i:02d}" for i in range(1, 8)] + [f"F{i:02d}" for i in range(1, 18)] + [f"N18-S{i:02d}" for i in range(1, 19)]
        + [f"N18-E{i}" for i in range(1, 6)] + [f"MR-{i:02d}" for i in range(1, 15)] + [f"AT-{i:02d}" for i in range(1, 15)]
        + [f"D29-{i}" for i in range(1, 6)] + [f"MD-{i} " for i in range(1, 6)])

    def ids(self):
        return [r[0] for r in R.ROWS]

    def test_no_duplicate_ids(self):
        ids = self.ids()
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_required_id_has_a_row(self):
        ids = self.ids()
        for req in self.REQUIRED:
            with self.subTest(req=req):
                self.assertTrue(any(i == req or i.startswith(req) for i in ids))

    def test_every_id_in_the_traceability_document_has_a_row(self):
        doc = PLATFORM / "docs" / "requirements_traceability.md"
        if not doc.exists():
            self.skipTest("docs/requirements_traceability.md not present")
        found = set(re.findall(r"\b((?:GAP|REF|DAT|ECO|SDK|OMS|EMS|STR|CLK|SIM)\d\d)\b", doc.read_text()))
        self.assertTrue(found)
        missing = sorted(found - set(self.ids()))
        self.assertEqual(missing, [])

    def test_every_row_has_a_class(self):
        for r in R.ROWS:
            self.assertIn(R.state_class(r[5]), R.CLASSES, r[0])

    def test_rows_are_complete(self):
        for r in R.ROWS:
            self.assertEqual(len(r), 7, r[0])
            self.assertTrue(all(isinstance(x, str) and x for x in r), r[0])


class DataFlowDocument(unittest.TestCase):
    """U13: the run files the data-flow document lists are the files a real session replay writes."""

    def test_run_files_match_a_real_v1_18_run(self):
        if not BASELINE_RUN.exists():
            self.skipTest(f"{BASELINE_RUN} not present")
        written = {p.name for p in BASELINE_RUN.iterdir() if p.is_file()}
        listed = {f for f in G.RUN_FILES if "/" not in f}      # sdk/sdk_run_record.json is written by the SDK, not the command
        self.assertEqual(sorted(listed - written), [], "listed in the data-flow document but not written by the run")
        self.assertEqual(sorted(written - listed), [], "written by the run but missing from the data-flow document")


if __name__ == "__main__":
    unittest.main()
