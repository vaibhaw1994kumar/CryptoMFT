"""The SDK's own entry functions. Each one CALLS existing core functions; none holds trading logic.

They give one callable per pipeline stage where the core's callable is a command-line handler, and they make the U10 rule
(raw files with their sha and identity) part of every normalize and replay that goes through the SDK. Imported by the public
modules (`quality`, `normalize`, `backtest`, `forward`, `config`, `reports`); nothing here runs at import time.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

PART_MANIFEST = "live_part_manifest.json"
SESSION_MANIFEST = "live_manifest.json"
RAW_MANIFEST = "raw_manifest.json"
SDK_RECORD_DIR = "sdk"                       # a SUBFOLDER of a run folder: compare_sessions compares files only, so the replay's own files stay byte-identical
SDK_RECORD = "sdk_run_record.json"


class RecordingRefused(RuntimeError):
    """A recording (or a replay's inputs) failed the identity rule of U10 and no waiver was given."""


# ---------------------------------------------------------------- recording identity (U10 b, c)

def recording_identity(session_dir: str | Path) -> dict[str, Any]:
    """The identity of one recorder session: its id, every part's manifest (file sha256 values, start and close times) and one sha256 over the
    ordered part manifests. Where the recorder closed the session cleanly its own `live_manifest.json` `session_sha256` is reported too.
    Read only; nothing is hashed except the manifest files themselves."""
    root = Path(session_dir)
    parts = sorted(p for p in root.glob("part-*") if p.is_dir())
    rows = []
    h = hashlib.sha256()
    for part in parts:
        mp = part / PART_MANIFEST
        if not mp.exists():
            rows.append({"part": part.name, "manifest": None})
            continue
        raw = mp.read_bytes()
        h.update(part.name.encode() + b"\0" + hashlib.sha256(raw).hexdigest().encode() + b"\n")
        doc = json.loads(raw)
        files = doc.get("files", {}) or {}
        rows.append({"part": part.name, "manifest_sha256": hashlib.sha256(raw).hexdigest(),
                     "started_ts_ns": doc.get("started_ts_ns"), "closed_ts_ns": doc.get("closed_ts_ns"),
                     "files": {k: (v or {}).get("sha256") for k, v in sorted(files.items())},
                     "files_present": sorted(k for k in files if any(part.glob(f"{k}.jsonl*")))})
    session_manifest = root / SESSION_MANIFEST
    recorder_session_sha = None
    if session_manifest.exists():
        recorder_session_sha = json.loads(session_manifest.read_text()).get("session_sha256")
    return {"session_id": root.name, "session_dir": str(root), "parts": len(parts), "part_rows": rows,
            "parts_manifest_sha256": h.hexdigest(),
            "recorder_session_sha256": recorder_session_sha,
            "session_hash_source": "recorder live_manifest.json" if recorder_session_sha else "none: the session has no live_manifest.json (not closed by the recorder, or not copied); parts_manifest_sha256 identifies it"}


def verify_recording(session_dir: str | Path, *, deep: bool = False, max_parts: int | None = None) -> dict[str, Any]:
    """U10c, before a run. Structural check of every part: a part without `live_part_manifest.json` is REFUSED; a raw manifest whose
    `raw_file_sha256` is None (a deferred close that never finished) is REFUSED. With `deep`, every file present is hashed against its
    manifest through `new_backtest.session_replay.input_file_rows` (the replay's own check), and raw / wire files present are verified
    with `raw_capture.verify_raw_file` / `live_feed.verify_wire_file`. Returns {"refused", "reasons", ...}; raises nothing."""
    root = Path(session_dir)
    parts = sorted(p for p in root.glob("part-*") if p.is_dir())
    if max_parts is not None:
        parts = parts[:max_parts]
    reasons: list[str] = []
    missing_manifest = [p.name for p in parts if not (p / PART_MANIFEST).exists()]
    if not parts:
        reasons.append("NO_PARTS")
    if missing_manifest:
        reasons.append(f"PART_WITHOUT_MANIFEST x{len(missing_manifest)}")
    raw_none = []
    for p in parts:
        rm = p / RAW_MANIFEST
        if rm.exists():
            try:
                if json.loads(rm.read_text()).get("raw_file_sha256", "") is None:
                    raw_none.append(p.name)
            except ValueError:
                raw_none.append(p.name)
    if raw_none:
        reasons.append(f"RAW_SHA256_NONE x{len(raw_none)}")
    absent: dict[str, int] = {}
    for p in parts:
        mp = p / PART_MANIFEST
        if mp.exists():
            for key in (json.loads(mp.read_text()).get("files", {}) or {}):
                if not any(p.glob(f"{key}.jsonl*")):
                    absent[key] = absent.get(key, 0) + 1
    out: dict[str, Any] = {"session_dir": str(root), "parts_checked": len(parts), "missing_manifest": missing_manifest[:20],
                           "raw_sha256_none": raw_none[:20], "files_listed_but_absent": absent, "deep": deep}
    if deep:
        from new_backtest.session_replay import input_file_rows
        files = [f for p in parts for f in sorted(p.glob("*.jsonl*")) if f.name.split(".")[0] not in ("raw", "wire")]
        rows = input_file_rows(files)
        mism = [r["path"] for r in rows if r.get("recorder_match") is False]
        out["files_hashed"] = len(rows)
        out["recorder_mismatch"] = mism[:20]
        if mism:
            reasons.append(f"HASH_DOES_NOT_RECOMPUTE x{len(mism)}")
        bad = []
        for p in parts:
            for f in p.glob("raw.jsonl"):
                from crypto_stat_arb.raw_capture import verify_raw_file
                try:
                    verify_raw_file(f)
                except (ValueError, OSError) as e:
                    bad.append(f"{f}: {e}")
            for f in p.glob("wire.jsonl"):
                from crypto_stat_arb.live_feed import verify_wire_file
                try:
                    verify_wire_file(f)
                except (ValueError, OSError) as e:
                    bad.append(f"{f}: {e}")
        out["raw_wire_failures"] = bad[:20]
        if bad:
            reasons.append(f"RAW_OR_WIRE_CHAIN_BROKEN x{len(bad)}")
    out["refused"] = bool(reasons)
    out["reasons"] = reasons
    return out


# ---------------------------------------------------------------- normalize (U10c: a part is refused unless its raw hash recomputes)

def normalize_part(config: str | Path, part_dir: str | Path, output: str | Path, *, waiver: str | None = None) -> dict[str, Any]:
    """Raw records of one recorder part to canonical events with `crypto_stat_arb.pipeline.normalize_raw_file` (the `normalize` command),
    after the U10 check: the part's raw file must verify (`raw_capture.verify_raw_file`) and its sha256 must equal the part's raw manifest.
    Refused (RecordingRefused) otherwise, unless `waiver` (a reason) is given; the waiver is returned in the result."""
    from crypto_stat_arb.pipeline import normalize_raw_file
    from crypto_stat_arb.raw_capture import verify_raw_file
    part = Path(part_dir)
    raw = part / "raw.jsonl"
    problems = []
    manifest = part / RAW_MANIFEST
    recorded = json.loads(manifest.read_text()).get("raw_file_sha256") if manifest.exists() else None
    if not manifest.exists():
        problems.append("RAW_MANIFEST_MISSING")
    try:
        check = verify_raw_file(raw)
        if recorded is not None and check["raw_file_sha256"] != recorded:
            problems.append("RAW_SHA256_DOES_NOT_RECOMPUTE")
        if manifest.exists() and recorded is None:
            problems.append("RAW_SHA256_NONE")
    except (ValueError, OSError) as e:
        problems.append(f"RAW_VERIFY_FAILED: {e}")
    if problems and not waiver:
        raise RecordingRefused(f"{part}: {', '.join(problems)}; pass waiver=REASON to normalize anyway")
    result = normalize_raw_file(Path(config), raw, Path(output))
    return {"normalize": result, "identity_problems": problems, "waiver": waiver}


# ---------------------------------------------------------------- backtest: session replay through the SDK (T7a, T7c)

@dataclass
class RunResult:
    """A finished session-replay folder, read back: the manifest, the decision and accounting hashes, the orders and fills files, the cost
    chain and gate verdicts, and the SDK's own record (recording identity, waiver). Paths, not copies, for the large files."""
    output_dir: Path
    exit_code: int | None
    manifest: dict = field(default_factory=dict)
    run_record: dict = field(default_factory=dict)
    replay_hashes: dict = field(default_factory=dict)
    economics_gate: dict = field(default_factory=dict)
    sdk_record: dict = field(default_factory=dict)

    @property
    def orders_path(self) -> Path:
        return self.output_dir / "session_orders.jsonl"

    @property
    def fills_path(self) -> Path:
        return self.output_dir / "session_fills.jsonl"

    @property
    def decision_sha256(self) -> str | None:
        return self.replay_hashes.get("decision_sha256")

    @property
    def accounting_sha256(self) -> str | None:
        return self.replay_hashes.get("accounting_sha256")

    @property
    def cost_chain(self) -> Any:
        return (self.manifest.get("execution_layer") or {}).get("cost_chain") or self.manifest.get("cost_chain")

    @property
    def gate_verdicts(self) -> dict[str, Any]:
        return {"economics_gate": self.economics_gate.get("decision"), "inputs_recorder_mismatch": self.run_record.get("inputs_recorder_mismatch"),
                "inputs_missing": self.run_record.get("inputs_missing"), "recording_check": (self.sdk_record.get("recording_check") or {}).get("refused")}


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def load_run(output_dir: str | Path, exit_code: int | None = None) -> RunResult:
    """Read a session-replay output folder (any run: the command line's or the SDK's)."""
    out = Path(output_dir)
    record = _read_json(out / "session_run_record.json")
    return RunResult(out, exit_code, _read_json(out / "session_manifest.json"), record, record.get("replay_hashes", {}) or {},
                     _read_json(out / "economics_gate.json"), _read_json(out / SDK_RECORD_DIR / SDK_RECORD))


def _option(options: Sequence[str], name: str) -> str | None:
    opts = list(options)
    for i, o in enumerate(opts):
        if o == name and i + 1 < len(opts):
            return opts[i + 1]
        if o.startswith(name + "="):
            return o.split("=", 1)[1]
    return None


def run_session(profile: str, output_dir: str | Path, *options: str, recording_waiver: str | None = None) -> RunResult:
    """Session replay of one recording with one profile: exactly `python -m new_backtest.batch_backtest session PROFILE OUTPUT_DIR [OPTIONS]`
    (same arguments, same refusals: TEST profiles, pinned hashes, `--set` needs `--case`, overrides recorded in the manifest), called
    in-process through `new_backtest.batch_backtest.main`. `options` are the command's own (e.g. "180", "--recording", DIR, "--date", ...).

    U10c: before the run the recording must pass `verify_recording` (every part has a manifest; no unfinished raw hash); after it, the
    replay's own input rows must show no recorder hash mismatch and no missing input. Either failure raises RecordingRefused unless
    `recording_waiver` (a reason) is given; the check and the waiver are written to OUTPUT_DIR/sdk/sdk_run_record.json (a subfolder, so the
    replay's files stay byte-identical to the command line's)."""
    from new_backtest.batch_backtest import main as batch_main
    recording = _option(options, "--recording")
    pre = verify_recording(recording) if recording else {"refused": True, "reasons": ["NO_RECORDING_OPTION"]}
    if pre["refused"] and not recording_waiver:
        raise RecordingRefused(f"recording refused before the run: {pre['reasons']}; pass recording_waiver=REASON to run anyway")
    code = batch_main(["session", profile, str(output_dir), *options])
    out = Path(output_dir)
    result = load_run(out, code)
    post_reasons = []
    if result.run_record.get("inputs_recorder_mismatch"):
        post_reasons.append(f"INPUT_HASH_MISMATCH x{result.run_record['inputs_recorder_mismatch']}")
    if result.run_record.get("inputs_missing"):
        post_reasons.append(f"INPUT_MISSING x{result.run_record['inputs_missing']}")
    from ._version import __version__
    sdk_record = {"sdk_version": __version__, "profile": profile, "options": list(options), "exit_code": code,
                  "recording_identity": recording_identity(recording) if recording else None,
                  "recording_check": pre, "post_run_input_check": {"refused": bool(post_reasons), "reasons": post_reasons},
                  "recording_waiver": recording_waiver,
                  "run_record_sha256": hashlib.sha256((out / "session_run_record.json").read_bytes()).hexdigest() if (out / "session_run_record.json").exists() else None,
                  "decision_sha256": result.decision_sha256, "accounting_sha256": result.accounting_sha256,
                  "capability": "SIMULATED (replay of a recording: fills from queue model v2, not the venue)"}
    (out / SDK_RECORD_DIR).mkdir(parents=True, exist_ok=True)
    (out / SDK_RECORD_DIR / SDK_RECORD).write_text(json.dumps(sdk_record, indent=1, sort_keys=True, default=str))
    result.sdk_record = sdk_record
    if post_reasons and not recording_waiver:
        raise RecordingRefused(f"replay inputs failed the identity check: {post_reasons} (results kept in {out}, marked in sdk/{SDK_RECORD})")
    return result


# ---------------------------------------------------------------- forward: the core command line, in-process (refactor R3 not applied)

@contextlib.contextmanager
def _argv(argv: Sequence[str]):
    saved = sys.argv
    sys.argv = ["crypto-stat-arb", *argv]
    try:
        yield
    finally:
        sys.argv = saved


def core_cli(*argv: str) -> int:
    """Run one `crypto-stat-arb` subcommand in-process, unchanged (`crypto_stat_arb.cli.main` reads sys.argv; refactor R3, a `main(argv)`
    parameter, is listed, not applied). Returns the exit code."""
    from crypto_stat_arb.cli import main as core_main
    with _argv(argv):
        try:
            core_main()
        except SystemExit as e:              # the command's own exit
            return int(e.code or 0) if not isinstance(e.code, str) else 1
    return 0


def start_paper(*options: str) -> int:
    """A paper (or, with the command's own testnet options and the owner's yes, a testnet/demo) forward session: exactly
    `crypto-stat-arb live-paper OPTIONS`. Orders go only through the existing transports and their host allow-list; keys only from the
    environment, never printed. There is no mainnet adapter. Capability: paper = SIMULATED fills on live public books."""
    return core_cli("live-paper", *options)


def operator_request(run_dir: str | Path, action: str, *, operator_id: str, reason: str, parent_id: str | None = None) -> Path:
    """Operator control of a running session (kill, reset, ...): `paper_live.write_operator_request`, the `operator-reset` command."""
    from crypto_stat_arb.paper_live import write_operator_request
    return write_operator_request(Path(run_dir), action, operator_id=operator_id, reason=reason, parent_id=parent_id)


# ---------------------------------------------------------------- config: capabilities and run overrides (U11d)

def list_capabilities() -> list[dict[str, Any]]:
    """Every switch of the switch table (`new_backtest.profiles.SWITCHES`) with its class and note; the full catalogue with wiring and
    status is docs/sdk_capabilities.md (`cryptomft_sdk._generate`)."""
    from new_backtest.profiles import SWITCHES
    return [{"key": s.key, "class": s.cls, "note": s.note, "forbidden": list(s.forbidden)} for s in SWITCHES]


def build_override(profile: str, settings: Mapping[str, Any], *, case: str, dataset: str = "mar2024") -> list[str]:
    """Run options for a per-run override of PROFILE: ["--set", "a.b=VALUE", ..., "--case", CASE] for `run_session`. Never edits a profile.
    Checked by the session command's own path, before any run: `profiles.load_profile` -> `profiles.apply_overrides` (a case label is
    required) -> `profiles.apply_profile` (an unknown block or field is a ProfileError; impact level 3 in a profile is refused). Raises what
    the core raises."""
    from new_backtest.batch_backtest import session_dataset
    from new_backtest.profiles import apply_overrides, apply_profile, load_profile
    items = [f"{key}={json.dumps(value) if not isinstance(value, str) else value}" for key, value in settings.items()]
    doc = apply_overrides(load_profile(profile), items, case)
    apply_profile(doc, dataset=session_dataset(doc, dataset), data_root="", pair="SOLUSDT", output_dir="")
    return [x for item in items for x in ("--set", item)] + ["--case", case]


# ---------------------------------------------------------------- reports: the 18 November review, section 18, over one run folder (U14)

def release_evidence(run_dir: str | Path) -> dict[str, Any]:
    """The five evidence items of the 18 Nov review, section 18, collected from the files a session run already writes (no new arithmetic):
    (1) per-parent lifecycle, (2) latency intervals, (3) pre-trade vs realised cost, (4) active flags, metadata and thresholds, (5) pass/fail per
    stage. Each item names its source file and says MISSING when the run did not write it."""
    out_dir = Path(run_dir)
    manifest = _read_json(out_dir / "session_manifest.json")

    def item(name: str, files: Iterable[str], pick=None) -> dict[str, Any]:
        found = [f for f in files if (out_dir / f).exists()]
        row: dict[str, Any] = {"item": name, "sources": found, "state": "PRESENT" if found else "MISSING"}
        if pick and found:
            row["summary"] = pick()
        return row

    return {"run_dir": str(out_dir), "items": [
        item("1 per-parent lifecycle", ["session_lifecycle_report.json", "session_intent_journal.jsonl", "session_pair_economics.jsonl"]),
        item("2 latency intervals (receipt, processing, send, ack, execution)", ["latency_report.json", "causal_intervals.json"]),
        item("3 pre-trade against realised cost", ["session_route_decisions.jsonl", "session_pair_economics.json"],
             lambda: {"cost_chain_in_manifest": bool(manifest.get("cost_chain") or (manifest.get("execution_layer") or {}).get("cost_chain"))}),
        item("4 active flags, metadata, thresholds", ["session_manifest.json", "session_run_record.json"],
             lambda: {"switch_block": "manifest.release_identity / run_record.resolved_switches", "profile": (manifest.get("run") or {}).get("profile")}),
        item("5 pass or fail per stage", ["economics_gate.json", "economic_reconciliation.json", "session_limits_and_stops.json"],
             lambda: {"economics_gate": _read_json(out_dir / "economics_gate.json").get("decision")}),
    ], "note": "Missing joins (a per-parent table across quotes, fills, hedge children and reservations in ONE row) are listed in docs/sdk_surface.md, not built."}
