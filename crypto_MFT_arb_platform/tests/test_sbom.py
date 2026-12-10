"""SDK04: a CycloneDX SBOM per wheel, from uv.lock and the wheel's own contents."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("sbom", ROOT / "scripts/sbom.py")
sbom = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sbom)


class SbomTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.wheel = Path(self.tmp.name) / "cryptomft_sdk-0.4.0-cp312-cp312-manylinux_2_28_x86_64.whl"
        with zipfile.ZipFile(self.wheel, "w") as archive:
            archive.writestr("hft_platform_kit/_ems.cpython-312-x86_64-linux-gnu.so", b"ems binary")
            archive.writestr("crypto_stat_arb/sim_engine/mm_matching_engine.cpython-312-x86_64-linux-gnu.so", b"mm")
            archive.writestr("crypto_stat_arb/__init__.py", b"")
        self.doc = sbom.build_sbom(self.wheel)
        self.lock = tomllib.loads((ROOT / "uv.lock").read_text())

    def tearDown(self):
        self.tmp.cleanup()

    def component(self, name):
        return next(c for c in self.doc["components"] if c["name"] == name)

    def test_it_is_cyclonedx_and_names_the_wheel_it_describes(self):
        self.assertEqual((self.doc["bomFormat"], self.doc["specVersion"]), ("CycloneDX", "1.5"))
        meta = self.doc["metadata"]["component"]
        self.assertEqual(meta["hashes"][0]["content"], hashlib.sha256(self.wheel.read_bytes()).hexdigest())
        self.assertEqual(meta["purl"], "pkg:pypi/cryptomft-sdk@0.4.0")   # owner 10 Dec: the SDK's own name and version

    def test_native_extensions_are_listed_with_the_hash_of_the_shipped_file(self):
        native = {c["properties"][0]["value"]: c["hashes"][0]["content"] for c in self.doc["components"]
                  if c.get("description") == "native extension compiled into this wheel"}
        self.assertEqual(native, {
            "hft_platform_kit/_ems.cpython-312-x86_64-linux-gnu.so": hashlib.sha256(b"ems binary").hexdigest(),
            "crypto_stat_arb/sim_engine/mm_matching_engine.cpython-312-x86_64-linux-gnu.so":
                hashlib.sha256(b"mm").hexdigest(),
        })

    def test_runtime_dependencies_come_from_the_lock_and_dev_tools_do_not(self):
        numpy = self.component("numpy")
        locked = next(p for p in self.lock["package"] if p["name"] == "numpy")
        self.assertEqual(numpy["version"], locked["version"])
        self.assertEqual(numpy["hashes"][0]["content"], locked["sdist"]["hash"].split(":", 1)[1])
        names = {c["name"] for c in self.doc["components"]}
        self.assertNotIn("pytest", names)                      # dev group only
        self.assertIn("websockets", names)

    def test_platform_specific_dependencies_keep_their_marker(self):
        markers = {p["value"] for p in self.component("winloop")["properties"] if p["name"] == "environment-marker"}
        self.assertEqual(markers, {"sys_platform == 'win32'"})

    def test_build_tools_are_listed_as_unpinned_and_not_shipped(self):
        pybind = self.component("pybind11")
        self.assertEqual(pybind["scope"], "excluded")
        self.assertIn({"name": "pinned", "value": "false: resolved at build time"}, pybind["properties"])

    def test_gaps_are_stated_not_invented(self):
        props = {p["name"]: p["value"] for p in self.doc["metadata"]["properties"]}
        self.assertIn("gap:licenses", props)                                   # C1 (3 Dec): names the components WITHOUT licence metadata
        self.assertIn("licenses:source", props)

    def test_the_dynamic_root_version_is_filled_in(self):
        """The version is dynamic, so uv.lock records the root without one; the SBOM takes it from the one version source."""
        root = next(p for p in self.lock["package"] if p["name"] == "cryptomft-sdk")
        self.assertEqual(root.get("source"), {"editable": "."})
        filled = sbom._lock_with_root(self.lock, "cryptomft-sdk", "0.4.0")
        self.assertEqual(next(p for p in filled["package"] if p["name"] == "cryptomft-sdk")["version"], "0.4.0")
        self.assertIn("pkg:pypi/cryptomft-sdk@0.4.0", {d["ref"] for d in self.doc["dependencies"]})
        with self.assertRaises(KeyError):
            sbom._lock_with_root(self.lock, "not-in-the-lock", "0.4.0")

    def test_licences_come_from_the_installed_metadata(self):
        """C1 (SDK03, 3 Dec): a component carries a licence only from its installed distribution's metadata; one without any is named in gap:licenses."""
        with mock.patch.object(sbom, "_licence", side_effect=lambda name: None if name == self.doc["components"][0]["name"] else [{"license": {"name": "MIT"}}]):
            doc = sbom.build_sbom(self.wheel)
        first = doc["components"][0]
        self.assertNotIn("licenses", first)
        self.assertIn(first["name"], {p["name"]: p["value"] for p in doc["metadata"]["properties"]}["gap:licenses"])
        self.assertTrue(any(c.get("licenses") == [{"license": {"name": "MIT"}}] for c in doc["components"][1:] if c.get("type") == "library" and "scope" not in c))

    def test_output_is_deterministic(self):
        with mock.patch.dict(os.environ, {"SOURCE_DATE_EPOCH": "1700000000"}):
            first, second = sbom.build_sbom(self.wheel), sbom.build_sbom(self.wheel)
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))
        self.assertEqual(first["metadata"]["timestamp"], "2023-11-14T22:13:20Z")


if __name__ == "__main__":
    unittest.main()
