"""NEW SDK BUILD T2: importing the SDK (the package and every module) opens no socket, writes no file, starts no process and reads no
credential from the environment. Run in a fresh interpreter (-I, bytecode writes off) with an audit hook and a traced os.environ."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"

PROBE = r"""
import json, os, sys
sys.dont_write_bytecode = True
sys.path.insert(0, SRC)
events = {"socket": [], "write": [], "process": [], "env": []}

def hook(name, args):
    if name.startswith("socket."):
        events["socket"].append(name)
    elif name == "open" and len(args) > 1 and isinstance(args[1], str) and any(c in args[1] for c in "wax+"):
        events["write"].append(str(args[0]))
    elif name in ("subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn"):
        events["process"].append(name)
sys.addaudithook(hook)

class TracedEnviron(type(os.environ)):
    def __getitem__(self, key):
        events["env"].append(self.decodekey(self.encodekey(key)) if not isinstance(key, str) else key)
        return super().__getitem__(key)
os.environ.__class__ = TracedEnviron

import cryptomft_sdk
assert not [m for m in sys.modules if m.startswith(("crypto_stat_arb", "new_backtest"))], "import cryptomft_sdk loaded the core eagerly"
from cryptomft_sdk import _layout
import importlib
for m in _layout.SDK_MODULES:
    importlib.import_module("cryptomft_sdk." + m)
print("RESULT " + json.dumps(events))
"""

SECRET_WORDS = ("KEY", "SECRET", "TOKEN", "PASSWORD", "PASSPHRASE", "CREDENTIAL", "API")


class ImportHasNoSideEffects(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "TMPDIR")}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc = subprocess.run([sys.executable, "-I", "-B", "-c", f"SRC = {str(SRC)!r}\n" + PROBE], capture_output=True, text=True, env=env, timeout=600)
        if proc.returncode != 0:
            raise AssertionError(proc.stderr[-3000:])
        line = [x for x in proc.stdout.splitlines() if x.startswith("RESULT ")][-1]
        cls.events = json.loads(line[len("RESULT "):])

    def test_no_socket(self):
        self.assertEqual(self.events["socket"], [])

    def test_no_file_write(self):
        self.assertEqual(self.events["write"], [])

    def test_no_process(self):
        self.assertEqual(self.events["process"], [])

    def test_no_credential_read(self):
        from crypto_stat_arb import credentials
        names = {v for k, v in vars(credentials).items() if k.isupper() and isinstance(v, str)}
        read = set(self.events["env"])
        self.assertEqual(sorted(read & names), [])
        self.assertEqual(sorted(n for n in read if any(w in n.upper() for w in SECRET_WORDS)), [])


if __name__ == "__main__":
    unittest.main()
