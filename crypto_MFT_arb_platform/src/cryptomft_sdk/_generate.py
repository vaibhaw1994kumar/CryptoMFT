"""Generate the SDK's module files and its documents FROM THE CODE, and check them.

    python -m cryptomft_sdk._generate            # write src/cryptomft_sdk/<module>.py and docs/sdk_surface.md, sdk_capabilities.md, sdk_dataflow.md
    python -m cryptomft_sdk._generate --check    # exit 1 if any of them differs from what the code gives today (the tests run this)

Nothing here is trading logic. Inputs: `_layout` (the map), `_inventory` (AST of the core), the switch table (`new_backtest.profiles.SWITCHES`),
the config schema (`crypto_stat_arb.config_schema.SCHEMA`), the profiles under profiles/, and `_requirements` (the coverage matrix rows).
"""
from __future__ import annotations

import argparse
import inspect
import re
import sys
from pathlib import Path
from typing import Any

from . import _inventory as inv
from . import _layout as L

PKG_DIR = Path(__file__).resolve().parent

# Names the SDK itself adds (from _entry / _cli), per module: these win a name collision.
OWN: dict[str, tuple[tuple[str, str], ...]] = {
    "recording": (("recording_identity", "_entry"),),
    "quality": (("verify_recording", "_entry"), ("recording_identity", "_entry"), ("RecordingRefused", "_entry")),
    "normalize": (("normalize_part", "_entry"),),
    "backtest": (("run_session", "_entry"), ("load_run", "_entry"), ("RunResult", "_entry"), ("RecordingRefused", "_entry")),
    "forward": (("start_paper", "_entry"), ("operator_request", "_entry"), ("core_cli", "_entry")),
    "config": (("list_capabilities", "_entry"), ("build_override", "_entry")),
    "reports": (("release_evidence", "_entry"),),
    "cli": (("main", "_cli"),),
}
OWN_MODES: dict[str, tuple[str, ...]] = {
    "recording_identity": ("replay", "paper", "testnet"), "verify_recording": ("replay",), "RecordingRefused": ("replay",), "normalize_part": ("replay",),
    "run_session": ("replay",), "load_run": ("replay",), "RunResult": ("replay",), "start_paper": ("paper", "testnet"), "operator_request": ("paper", "testnet"),
    "core_cli": ("replay", "paper", "testnet"), "list_capabilities": ("replay", "paper", "testnet"), "build_override": ("replay",), "release_evidence": ("replay", "paper", "testnet"),
    "main": ("replay", "paper", "testnet"),
}

EXAMPLES: dict[str, str] = {
    "recording": 'from cryptomft_sdk import recording\nident = recording.recording_identity("data/live_sessions/.../SESSION_ID")   # parts, manifest hashes, one sha256 over them\nreport = recording.verify_wire_file(Path("part-000001/wire.jsonl"))        # the hash chain of one wire file',
    "reference": 'from cryptomft_sdk import reference\nrows = reference.report(("BYBIT", "BINANCE"))            # the venue capability matrix (REF05)\nschedule = reference.FeeSchedule                          # effective-dated maker/taker fees',
    "normalize": 'from cryptomft_sdk import normalize\nnormalize.normalize_part("config.yaml", "SESSION/part-000001", "out/canonical.jsonl")   # refused if the raw hash does not recompute',
    "quality": 'from cryptomft_sdk import quality\ncheck = quality.verify_recording("data/live_sessions/.../SESSION_ID")\nassert not check["refused"], check["reasons"]',
    "books": 'from cryptomft_sdk import books\nbook = books.OrderBook("BYBIT", "SOLUSDT")               # the core L2 book: snapshot + deltas, resync on a gap',
    "features": 'from cryptomft_sdk import features\napi = features.FeatureAPI(...)                           # as-of reads; a read after the clock raises features.LookaheadError',
    "strategy": 'from cryptomft_sdk import strategy\nedge = strategy.maker_taker_expected_edge_bps             # the one place an edge is computed (strategies/edge.py)',
    "oms": 'from cryptomft_sdk import oms\noms.State                                                  # the one order lifecycle; orders are created through the session, never around risk',
    "risk": 'from cryptomft_sdk import risk\nrisk.RiskEngine                                            # pre-trade checks; the session constructs it from the profile',
    "ledger": 'from cryptomft_sdk import ledger\nledger.Ledger                                              # positions and cash, every fill booked once',
    "economics": 'from cryptomft_sdk import economics\nverdict = economics.economics_gate(Path("out/run"), replay=True)   # PASS only when the run\'s economics reconcile',
    "funding": 'from cryptomft_sdk import funding\nfunding.FundingRateBook                                    # settled rates (the profile key rates_path); FundingEngine settles them',
    "accounting": 'from cryptomft_sdk import accounting\naccounting.LiquidationEngine                               # tiers, haircuts, liquidation; borrow and transfers beside it',
    "simulation": 'from cryptomft_sdk import simulation\nsimulation.QueueAwareVenueAdapter                          # the simulated venue: queue model v2, a calibrated L2 queue model (never an L3 reconstruction)',
    "backtest": 'from cryptomft_sdk import backtest\nres = backtest.run_session("perp_perp_maker_taker_v1_18", "out/v118_3h", "180", "--recording", SESSION,\n                           "--date", "2026-10-29", "--dataset", "mar2024", "--size", "1")\nprint(res.decision_sha256, res.gate_verdicts)',
    "backtest.legacy": 'from cryptomft_sdk.backtest import legacy\nlegacy.CrossVenueArbBacktester                              # the OLD engine, for the REFERENCE profiles only',
    "forward": 'from cryptomft_sdk import forward\nforward.start_paper("--config", "config.yaml", "--profile", "perp_perp_maker_taker_v1_20", "--duration-seconds", "600")',
    "ems": 'from cryptomft_sdk import ems\nems.ExecutionLayer                                         # intents in, child orders out, through the tactics',
    "sor": 'from cryptomft_sdk import sor\nsor.split_taker                                            # the cost calculator over every venue\'s hedge-side levels',
    "costs": 'from cryptomft_sdk import costs\ncosts.WalkCost                                             # book walk with own-take accounting (impact levels 1-2; level 3 refused in profiles)',
    "reports": 'from cryptomft_sdk import reports\nev = reports.release_evidence("out/v118_3h")              # the 18 Nov review\'s five evidence items from one run folder',
    "ops": 'from cryptomft_sdk import ops\nops.StructuredLogStore                                     # the queryable structured log',
    "config": 'from cryptomft_sdk import config\nopts = config.build_override("perp_perp_maker_taker_v1_18", {"arb.net_ceiling_multiple": 1.0}, case="ceiling_1x")   # never edits a profile',
    "cli": '$ cryptomft-sdk backtest session perp_perp_maker_taker_v1_18 out/x 180 --recording SESSION --date 2026-10-29 --dataset mar2024',
    "research": 'from cryptomft_sdk import research\nresearch.EmpiricalFillModel                                # EXPLORATORY: fitted on public prints, never on the simulator\'s own fills',
}


def _module_file(sdk: str) -> Path:
    if sdk == "backtest":
        return PKG_DIR / "backtest" / "__init__.py"
    if sdk == "backtest.legacy":
        return PKG_DIR / "backtest" / "legacy.py"
    return PKG_DIR / f"{sdk}.py"


def exports(sdk: str) -> list[dict[str, Any]]:
    """The public names of one SDK module, in order: the SDK's own first, then each exposed core module's public definitions."""
    rows: list[dict[str, Any]] = []
    taken: set[str] = set()
    for name, src in OWN.get(sdk, ()):
        rows.append({"name": name, "source": f"cryptomft_sdk.{src}", "attr": name, "layer": L.STABLE, "own": True})
        taken.add(name)
    for s, core, layer, names in L.EXPOSE:
        if s != sdk:
            continue
        if names is None:
            wanted = [n for n, _ in inv.public_defs(core)] + list(L.CONSTANTS.get(core, ()))
        else:
            wanted = list(names)
        for n in wanted:
            public = n if n not in taken else f"{core.rsplit('.', 1)[-1]}_{n}"
            if public in taken:
                continue
            taken.add(public)
            rows.append({"name": public, "source": core, "attr": n, "layer": layer, "own": False})
    return rows


def module_source(sdk: str) -> str:
    rows = exports(sdk)
    layers = sorted({r["layer"] for r in rows})
    cores = []
    for s, core, layer, _ in L.EXPOSE:
        if s == sdk and core not in cores:
            cores.append(core)
    doc = [f'"""cryptomft_sdk.{sdk}: {L.COVERS[sdk]}.', "",
           f"Layer: {', '.join(layers)}. Exposes: {', '.join(cores) if cores else 'the SDK own functions only'}.",
           "Every name below is the core's own object under a stable path; the SDK holds no trading logic (NEW SDK BUILD, design rule 1).",
           "STABLE names keep their signatures within a minor version; RESEARCH names may change; LEGACY names exist for the reference profiles and migration.", "",
           "Example::", ""]
    doc += ["    " + line for line in EXAMPLES[sdk].splitlines()]
    doc += ["", "GENERATED by `python -m cryptomft_sdk._generate` from `cryptomft_sdk._layout`; do not edit by hand.", '"""']
    lines = doc + ["from __future__ import annotations", ""]
    if sdk == "backtest":
        lines.append("from . import legacy  # noqa: F401  (cryptomft_sdk.backtest.legacy: the old engine, LEGACY)")
    by_source: dict[str, list[dict]] = {}
    for r in rows:
        by_source.setdefault(r["source"], []).append(r)
    for source, items in by_source.items():
        mod = source
        if source.startswith("cryptomft_sdk."):
            mod = (".." if sdk.startswith("backtest") else ".") + source.split(".", 1)[1]
        names = [r["attr"] if r["attr"] == r["name"] else f"{r['attr']} as {r['name']}" for r in items]
        lines.append(f"from {mod} import (  # noqa: F401")
        for n in names:
            lines.append(f"    {n},")
        lines.append(")")
    all_names = [r["name"] for r in rows] + (["legacy"] if sdk == "backtest" else [])
    lines.append("")
    lines.append("__all__ = [")
    for n in all_names:
        lines.append(f'    "{n}",')
    lines.append("]")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------- the surface document

def _signature(obj: Any) -> str:
    try:
        if inspect.isclass(obj):
            return "class" + str(inspect.signature(obj))
        if callable(obj):
            return str(inspect.signature(obj))
    except (TypeError, ValueError):
        return "(signature not introspectable)"
    return f"constant: {type(obj).__name__}"


def _clean(text: str) -> str:
    text = re.sub(r"0x[0-9a-f]+", "0x…", text)          # object reprs in defaults carry addresses
    text = re.sub(r"<(function|class) ([\w.]+)[^>]*>", r"\2", text)
    text = re.sub(r"PosixPath\('[^']*'\)", "Path(…)", text)
    return text.replace("|", "\\|").replace("\n", " ")


def surface_markdown() -> str:
    import importlib
    from ._version import __version__
    modes = inv.modes_of()
    out = [f"# cryptomft_sdk {__version__}: the public surface", "",
           "GENERATED by `python -m cryptomft_sdk._generate` from the code; `tests/test_cryptomft_sdk_surface.py` fails when a public name is added, removed or",
           "changes its signature without this file changing. Modes = the session entry points (replay, paper, testnet) whose import graph reaches the core module.",
           "", "Layers: STABLE (signatures kept within a minor version), RESEARCH (fits and studies, EXPLORATORY, may change), LEGACY (reference profiles and migration only).", ""]
    total = 0
    for sdk in L.SDK_MODULES:
        mod = importlib.import_module(f"cryptomft_sdk.{sdk}")
        rows = exports(sdk)
        total += len(rows)
        out += [f"## cryptomft_sdk.{sdk}", "", L.COVERS[sdk] + ".", "", "| Name | Signature | Core object | Layer | Modes |", "|---|---|---|---|---|"]
        for r in rows:
            obj = getattr(mod, r["name"])
            m = OWN_MODES.get(r["name"], ()) if r["own"] else modes.get(r["source"], ())
            out.append(f"| `{r['name']}` | `{_clean(_signature(obj))}` | `{r['source']}.{r['attr']}` | {r['layer']} | {', '.join(m) or 'none (not on a session path)'} |")
        out.append("")
    out += [f"Total public names: {total}.", "", "## Every source file of src/crypto_stat_arb and src/new_backtest (U4)", "",
            "| File | Class | Detail |", "|---|---|---|"]
    classes = inv.classify_files()
    for rel, (cls, detail) in sorted(classes.items()):
        out.append(f"| `{rel}` | {cls} | {_clean(detail)} |")
    counts: dict[str, int] = {}
    for cls, _ in classes.values():
        counts[cls] = counts.get(cls, 0) + 1
    out += ["", "Counts: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) + ".", ""]
    from . import _requirements as R
    out += R.markdown()
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- the capability catalogue (U11)

def _flatten_schema(node: Any, prefix: str = "") -> list[str]:
    keys = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "*":
                keys.append(prefix + "*")
                continue
            path = f"{prefix}{k}"
            if isinstance(v, dict) and v:
                keys.extend(_flatten_schema(v, path + "."))
            else:
                keys.append(path)
    return keys


def _profile_doc(name: str) -> dict:
    import yaml
    from new_backtest.profiles import PROFILES_DIR
    p = PROFILES_DIR / f"{name}.yaml"
    return yaml.safe_load(p.read_text()) if p.exists() else {}


def _get(doc: Any, dotted: str) -> Any:
    node = doc
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return _MISSING
        node = node[part]
    return node


_MISSING = object()
CATALOGUE_PROFILES = ("perp_perp_maker_taker_v1_18", "perp_perp_maker_taker_v1_20", "perp_perp_maker_taker_v1_21", "perp_perp_maker_taker_v1_22",
                      "perp_perp_test_routing_split", "perp_perp_test_routing_dynamic_role")


def capability_rows() -> list[dict[str, Any]]:
    """One row per switch (switch table) and per config-schema key, with where it is read on the session path (static text search of the key's
    last segment in the session-path modules), its tests and its status label."""
    from crypto_stat_arb.config_schema import SCHEMA
    from new_backtest.profiles import SWITCHES
    root = inv.source_root()
    platform = root.parent
    session_mods = set().union(*(inv.reach(e) for e in inv.ENTRIES.values()))
    mods = inv.modules()
    texts = {m: mods[m].read_text(encoding="utf-8", errors="replace") for m in session_mods if m in mods}
    test_dir = platform / "tests"
    test_texts = {p.name: p.read_text(encoding="utf-8", errors="replace") for p in sorted(test_dir.glob("test_*.py"))} if test_dir.is_dir() else {}
    profiles = {n: _profile_doc(n) for n in CATALOGUE_PROFILES}
    sdk_of = {core: sdk for sdk, core, _l, names in L.EXPOSE if names is None}
    switch_keys = {s.key: s for s in SWITCHES}
    schema_keys = _flatten_schema(SCHEMA)
    keys = list(switch_keys) + [k for k in schema_keys if k not in switch_keys]
    rows = []
    for key in keys:
        leaf = key.rsplit(".", 1)[-1]
        if leaf == "*":
            leaf = key.rsplit(".", 2)[-2]
        pat = re.compile(r"[\"']" + re.escape(leaf) + r"[\"']")
        readers = sorted(m for m, t in texts.items() if pat.search(t))
        tests = sorted(n for n, t in test_texts.items() if pat.search(t))[:6]
        sw = switch_keys.get(key)
        set_in = [n.replace("perp_perp_maker_taker_", "") for n, d in profiles.items() if _get(d, key) is not _MISSING]
        v20 = _get(profiles["perp_perp_maker_taker_v1_20"], key)
        if sw is not None and sw.cls == "MANDATORY":
            status = "in force (mandatory)"
        elif not readers:
            status = "NO READER FOUND (static search of the session path; may be read through a config object: confirm before calling it NOT WIRED)"
        elif v20 is _MISSING:
            status = "built, off in v1_20 (absent = default)"
        elif v20 in (False, "off", None, "none", 0):
            status = "built, off in v1_20"
        elif isinstance(v20, str) and v20 in ("record", "shadow", "observe"):
            status = f"record only in v1_20 ({v20})"
        else:
            status = "in force in v1_20"
        rows.append({"key": key, "source": "switch table" if sw is not None else "config schema", "class": sw.cls if sw else "",
                     "note": (sw.note if sw else ""), "set_in": set_in, "readers": readers, "tests": tests,
                     "sdk_module": sorted({sdk_of.get(m, "internal") for m in readers}), "status": status})
    return rows


def capabilities_markdown() -> str:
    rows = capability_rows()
    nw = [r for r in rows if r["status"].startswith("NO READER FOUND")]
    out = ["# cryptomft_sdk: capability catalogue (U11)", "",
           "GENERATED by `python -m cryptomft_sdk._generate` from the switch table (`new_backtest.profiles.SWITCHES`), the config schema",
           "(`crypto_stat_arb.config_schema.SCHEMA`), the committed profiles and a static search of the session-path modules (replay, paper, testnet entries).",
           "`readers` = session-path modules whose source names the key's last segment as a string: a wiring indication, not a proof of use.",
           "`set in` = which of v1_18, v1_20, v1_21, v1_22 and the two test routing profiles set the key. Status for v1_20 is read from the profile on disk.",
           f"Rows: {len(rows)} ({sum(r['source'] == 'switch table' for r in rows)} switches, {sum(r['source'] == 'config schema' for r in rows)} further schema keys); NO READER FOUND by the static search: {len(nw)}.", "",
           "Known unwired capabilities to confirm (U11b): `resilience.py` (SDK05: imported only lazily by paper_live, no session calls it, A1 report), `ems/risk_gate.py`",
           "(off in every run), `execution.tactic_choice`, the Cont-Kukanov split `split_single_venue`, the old IOC policy callers (only the old backtester).", "",
           "| Key | From | Class | Set in | Read on the session path by | Tests | SDK module | Status | Note |", "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        out.append(f"| `{r['key']}` | {r['source']} | {r['class']} | {', '.join(r['set_in'])} | {', '.join(r['readers'][:4])}{' …' if len(r['readers']) > 4 else ''} | "
                   f"{', '.join(r['tests'][:3])} | {', '.join(r['sdk_module'])} | {r['status']} | {_clean(r['note'])[:160]} |")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- the data-flow document (U13)

STAGES: tuple[tuple[str, str, str, str, str], ...] = (
    ("1 Record", "recording: live_feed.LiveRecorder / raw_capture.capture_envelopes", "venue websocket frames (public)", "part-NNNNNN/{raw,wire,canonical,trades,bbo,derivatives,trace}.jsonl, live_part_manifest.json, raw_manifest.json, live_manifest.json", "2 Verify, 3 Normalise"),
    ("2 Verify", "quality.verify_recording, raw_capture.verify_raw_file, live_feed.verify_wire_file", "raw/wire files, part manifests", "verification dicts; catalog.json (recorder quality decision)", "4 Quality gate"),
    ("3 Normalise", "normalize.normalize_part -> pipeline.normalize_raw_file; orchestration.PipelineOrchestrator", "raw.jsonl", "canonical events (MarketEvent rows)", "5 Books, replay driver"),
    ("4 Quality gate", "quality: dataset_manifest, quality_preflight, time_integrity, feed_health, book_gate", "canonical events, catalog.json", "dataset manifest; accept / reject with reasons; manifest.feed, manifest.coverage", "replay preflight, reports"),
    ("5 Books", "books: orderbook.OrderBook, simulation.order_book, simulation.venue_state", "canonical book and trade events", "L2 book per venue, venue state", "6-7 Strategy"),
    ("6 Market state / features", "features.FeatureAPI (as-of, look-ahead guard); venue_state", "books, trades", "feature values with as-of time", "7 Strategy"),
    ("7 Strategy", "strategy: strategies.arb_strategy, strategies.edge", "books, venue state, fitted tables (config/)", "OPPORTUNITY ledger events, session_signals.jsonl; intents (never orders)", "8 Execution layer"),
    ("8 Execution layer and router", "ems.ExecutionLayer, sor (ems.venue_selector)", "intents", "session_route_decisions.jsonl (hash-chained), ROUTE_ELIGIBILITY, child orders", "9 Risk and OMS"),
    ("9 Risk and OMS", "risk.RiskEngine, ems.risk, oms.OMS, order_state_machine, hedge_lifecycle", "child orders", "PRE_TRADE_VALIDATION, PACKAGE_RISK_RESERVED, ORDER_LIFECYCLE, PLAN_STATE_TRANSITION; session_orders.jsonl, session_intent_journal.jsonl", "10 Venue"),
    ("10 Venue", "replay/paper: simulation.QueueAwareVenueAdapter (queue model v2); testnet: forward.TestnetVenueAdapter", "orders", "fills: session_fills.jsonl, session_intent_fills.jsonl, maker_observations.jsonl", "11 Books of record"),
    ("11 Books of record", "ledger.Ledger, economics, funding, accounting (margin, borrow, transfers)", "fills, funding rates, marks", "economic_events.jsonl, economic_reconciliation.json, funding_report.json, borrow_report.json, transfers_report.json", "12 Reports and gates"),
    ("12 Reports and gates", "reports: metrics (cost chain, markouts), tca, session_audit, release; economics.economics_gate", "run folder", "session_manifest.json, session_lifecycle_report.json, session_pair_economics.json(l), economics_gate.json, latency_report.json, causal_intervals.json, session_run_record.json (input/output hashes, decision and accounting hashes)", "owner, client reports"),
)

RUN_FILES: dict[str, str] = {
    "session_manifest.json": "the run's manifest: profile, fees, events, positions, residual, ledger event counts, strategy counters, execution layer, markouts, the requirement scope, release identity",
    "session_run_record.json": "inputs (path, bytes, sha256, recorder_sha256, recorder_match), outputs and their hashes, replay_hashes (decision_sha256, accounting_sha256), seeds, resolved switches",
    "session_decision_events.jsonl": "one row per decision event of the session (decision hash input)",
    "session_signals.jsonl": "one row per strategy signal (decision hash input)",
    "session_orders.jsonl": "one row per order state change (decision hash input)",
    "session_fills.jsonl": "one row per fill (decision hash input)",
    "session_intent_journal.jsonl": "the execution layer's intent journal (decision hash input)",
    "session_intent_fills.jsonl": "fills attributed to intents",
    "session_route_decisions.jsonl": "the hash-chained route record (decision hash input)",
    "session_safety_events.jsonl": "kill switch, breaker, stops, alarms (decision hash input)",
    "session_dislocation_episodes.jsonl": "dislocation episodes (notify only)",
    "session_lifecycle_report.json": "hedge chains by final state, by regime",
    "session_pair_economics.json": "pair economics summary", "session_pair_economics.jsonl": "one row per pair",
    "session_participation_audit.json": "participation cap audit", "session_limits_and_stops.json": "limits and stops in force",
    "session_ems_path_coverage.json": "which execution-layer paths ran", "session_s0_audit.json": "quote repricing (S0) audit",
    "economic_events.jsonl": "every value-changing event as asset postings (the economic ledger)", "economic_reconciliation.json": "ledger vs economic events",
    "economics_gate.json": "the economics gate's decision (PASS / FAIL / INCOMPLETE) and reasons",
    "funding_report.json": "funding settlements and coverage", "borrow_report.json": "borrow accruals (spot)", "transfers_report.json": "inter-venue transfers",
    "latency_report.json": "latency model and measured stages", "causal_intervals.json": "receipt, processing, send, acknowledgement, execution intervals",
    "maker_observations.jsonl": "observation rows of the maker leg",
    "sdk/sdk_run_record.json": "written by cryptomft_sdk.backtest.run_session only: recording identity, the U10 checks, any waiver",
}


def dataflow_markdown() -> str:
    out = ["# cryptomft_sdk: data flow and wiring (U13)", "",
           "GENERATED by `python -m cryptomft_sdk._generate`. Evidence: the files a session replay writes (the list below is checked against a real v1_18 3-hour run",
           "by tests/test_cryptomft_sdk_surface.py when that run folder exists) and the ledger event types in its manifest.", "",
           "| Stage | Entry function | Reads | Writes | Consumed by |", "|---|---|---|---|---|"]
    for row in STAGES:
        out.append("| " + " | ".join(_clean(x) for x in row) + " |")
    out += ["", "## Every file a session replay writes", "", "| File | Rows / content |", "|---|---|"]
    for name, what in RUN_FILES.items():
        out.append(f"| `{name}` | {_clean(what)} |")
    out += ["", "Paper and testnet sessions write the same session files plus the recorder's parts (the paper session records its own public feeds) and, with",
            "operations.persist_stops / operator_control, the stop and operator request files in the run folder.", ""]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- write / check

def targets() -> dict[Path, str]:
    platform = inv.source_root().parent
    out = {_module_file(sdk): module_source(sdk) for sdk in L.SDK_MODULES}
    return out


def doc_targets() -> dict[Path, Any]:
    platform = inv.source_root().parent
    return {platform / "docs" / "sdk_surface.md": surface_markdown, platform / "docs" / "sdk_capabilities.md": capabilities_markdown,
            platform / "docs" / "sdk_dataflow.md": dataflow_markdown}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cryptomft_sdk._generate")
    ap.add_argument("--check", action="store_true", help="exit 1 when a generated file differs from the code")
    ap.add_argument("--modules-only", action="store_true")
    args = ap.parse_args(argv)
    bad = []
    for path, text in targets().items():
        if args.check:
            if not path.exists() or path.read_text() != text:
                bad.append(str(path))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
    if not args.modules_only:
        for path, render in doc_targets().items():
            text = render()
            if args.check:
                if not path.exists() or path.read_text() != text:
                    bad.append(str(path))
            else:
                path.write_text(text)
    if bad:
        print("OUT OF DATE (run python -m cryptomft_sdk._generate):\n  " + "\n  ".join(bad))
        return 1
    print("checked" if args.check else "written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
