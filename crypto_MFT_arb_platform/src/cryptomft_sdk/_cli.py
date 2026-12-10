"""`cryptomft-sdk`: one command, one subcommand per SDK module (NEW SDK BUILD T9d, U19). Every action calls an SDK name, which calls the core;
nothing here decides anything about trading.

    cryptomft-sdk version
    cryptomft-sdk <module> names                       # the module's public names, layer and source (every module has this)
    cryptomft-sdk recording identity SESSION_DIR
    cryptomft-sdk quality verify SESSION_DIR [--deep] [--max-parts N]
    cryptomft-sdk normalize part CONFIG PART_DIR OUTPUT [--waiver TEXT]
    cryptomft-sdk backtest session PROFILE OUT [options of `batch_backtest session`] [--recording-waiver TEXT]
    cryptomft-sdk backtest load OUT
    cryptomft-sdk backtest.legacy run [options of the old batch runner]      # REFERENCE profiles only
    cryptomft-sdk forward paper [options of `crypto-stat-arb live-paper`]
    cryptomft-sdk forward core SUBCOMMAND [...]        # any `crypto-stat-arb` subcommand, unchanged
    cryptomft-sdk ops operator-request RUN_DIR ACTION --operator-id ID --reason TEXT [--parent-id P]
    cryptomft-sdk config capabilities | override PROFILE KEY=VALUE... --case LABEL
    cryptomft-sdk reports evidence RUN_DIR
    cryptomft-sdk economics gate RUN_DIR               # the run's economics-gate verdicts as written by the run
    cryptomft-sdk cli core SUBCOMMAND [...]            # same as `forward core`

Exit codes are the called command's own. Output is JSON on stdout.
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
from typing import Any

from . import _layout as L
from ._version import __version__


def _module(sdk: str):
    return importlib.import_module("cryptomft_sdk." + sdk)


def _print(obj: Any) -> None:
    print(json.dumps(obj, indent=2, sort_keys=True, default=str))


def _names(sdk: str) -> int:
    from ._generate import exports
    _print({"module": f"cryptomft_sdk.{sdk}", "covers": L.COVERS[sdk],
            "names": [{"name": r["name"], "layer": r["layer"], "source": r["source"]} for r in exports(sdk)]})
    return 0


def _value(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="cryptomft-sdk", description="CryptoMFT SDK: one subcommand per SDK module.")
    sub = ap.add_subparsers(dest="module", required=True)
    sub.add_parser("version", help="the SDK version and the core's version_info")
    mods: dict[str, Any] = {}
    for sdk in L.SDK_MODULES:
        p = sub.add_parser(sdk, help=L.COVERS[sdk])
        mods[sdk] = p.add_subparsers(dest="action", required=True)
        mods[sdk].add_parser("names", help="the module's public names, layer and source")
    p = mods["recording"].add_parser("identity", help="parts, manifest hashes and one sha256 over them")
    p.add_argument("session_dir")
    p = mods["quality"].add_parser("verify", help="refuse a recording whose hashes are missing or do not recompute")
    p.add_argument("session_dir")
    p.add_argument("--deep", action="store_true")
    p.add_argument("--max-parts", type=int)
    p = mods["normalize"].add_parser("part", help="raw -> canonical for one part, after the raw hash check")
    p.add_argument("config")
    p.add_argument("part_dir")
    p.add_argument("output")
    p.add_argument("--waiver")
    p = mods["backtest"].add_parser("session", help="exactly `batch_backtest session`, plus the SDK's recording check and run record")
    p.add_argument("profile")
    p.add_argument("output_dir")
    p.add_argument("--recording-waiver", help="run although the recording check refuses (the reason is recorded); give it before PROFILE")
    p.add_argument("options", nargs=argparse.REMAINDER, help="the options of `batch_backtest session`, unchanged")
    p = mods["backtest"].add_parser("load", help="read a finished run folder")
    p.add_argument("output_dir")
    for sdk, action, text in (("backtest.legacy", "run", "the old two-pass batch runner (REFERENCE profiles only)"),
                              ("forward", "paper", "exactly `crypto-stat-arb live-paper`"), ("forward", "core", "any `crypto-stat-arb` subcommand"),
                              ("cli", "core", "any `crypto-stat-arb` subcommand")):
        mods[sdk].add_parser(action, help=text).add_argument("options", nargs=argparse.REMAINDER)
    p = mods["ops"].add_parser("operator-request", help="write an operator request (kill, reset) for a running session")
    p.add_argument("run_dir")
    p.add_argument("action")
    p.add_argument("--operator-id", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--parent-id")
    mods["config"].add_parser("capabilities", help="the switch and key catalogue")
    p = mods["config"].add_parser("override", help="check settings against PROFILE (the session command's own check) and print the --set/--case arguments")
    p.add_argument("profile")
    p.add_argument("settings", nargs="+", metavar="KEY=VALUE")
    p.add_argument("--case", required=True)
    p = mods["reports"].add_parser("evidence", help="the 18 Nov review's five evidence items from one run folder")
    p.add_argument("run_dir")
    p = mods["economics"].add_parser("gate", help="the economics-gate verdicts the run wrote")
    p.add_argument("run_dir")
    return ap


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = build_parser()
    args = ap.parse_args(argv)
    rest = list(getattr(args, "options", None) or [])
    m, a = args.module, getattr(args, "action", None)
    if m == "version":
        from crypto_stat_arb.release import version_info
        _print({"cryptomft_sdk": __version__, "core": version_info()})
        return 0
    if a == "names":
        return _names(m)
    from . import _entry as E
    if (m, a) == ("recording", "identity"):
        _print(E.recording_identity(args.session_dir))
        return 0
    if (m, a) == ("quality", "verify"):
        res = E.verify_recording(args.session_dir, deep=args.deep, max_parts=args.max_parts)
        _print(res)
        return 1 if res.get("refused") else 0
    if (m, a) == ("normalize", "part"):
        _print(E.normalize_part(args.config, args.part_dir, args.output, waiver=args.waiver))
        return 0
    if (m, a) == ("backtest", "session"):
        try:
            res = E.run_session(args.profile, args.output_dir, *rest, recording_waiver=args.recording_waiver)
        except E.RecordingRefused as exc:
            print(f"REFUSED: {exc}", file=sys.stderr)
            return 2
        _print({"output_dir": str(res.output_dir), "exit_code": res.exit_code, "decision_sha256": res.decision_sha256,
                "accounting_sha256": res.accounting_sha256, "gate_verdicts": res.gate_verdicts})
        return int(res.exit_code or 0)
    if (m, a) == ("backtest", "load"):
        res = E.load_run(args.output_dir)
        _print({"output_dir": str(res.output_dir), "decision_sha256": res.decision_sha256, "accounting_sha256": res.accounting_sha256,
                "gate_verdicts": res.gate_verdicts})
        return 0
    if (m, a) == ("backtest.legacy", "run"):
        from new_backtest.batch_backtest import main as batch_main
        return int(batch_main(rest) or 0)
    if (m, a) == ("forward", "paper"):
        return E.start_paper(*rest)
    if a == "core":
        return E.core_cli(*rest)
    if (m, a) == ("ops", "operator-request"):
        _print({"written": str(E.operator_request(args.run_dir, args.action, operator_id=args.operator_id, reason=args.reason, parent_id=args.parent_id))})
        return 0
    if (m, a) == ("config", "capabilities"):
        _print(E.list_capabilities())
        return 0
    if (m, a) == ("config", "override"):
        settings = {}
        for kv in args.settings:
            if "=" not in kv:
                ap.error(f"not KEY=VALUE: {kv}")
            k, v = kv.split("=", 1)
            settings[k] = _value(v)
        _print(E.build_override(args.profile, settings, case=args.case))
        return 0
    if (m, a) == ("reports", "evidence"):
        _print(E.release_evidence(args.run_dir))
        return 0
    if (m, a) == ("economics", "gate"):
        _print(E.load_run(args.run_dir).gate_verdicts)
        return 0
    ap.error(f"{m} {a}: no such action")
    return 2


if __name__ == "__main__":
    sys.exit(main())
