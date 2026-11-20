"""v1_18 candidate order (owner 20 Nov), run C (a run wrapper, no logic; READ-ONLY on the recording): the 8 Nov live-paper recording (out/integration/paper_live/run2/d7d-run2) replayed on
perp_perp_maker_taker_v1_18 with the rehearsal settings (1 SOL clip, singapore latency from the profile, hedge minimum 5 USDT). Before the replay every part's files are checked against its
live_part_manifest.json (the manifest hashes the UNCOMPRESSED .jsonl; the .jsonl.gz on disk is hashed through gzip), and the recording directory's listing (size, mtime) is recorded before and after:
every output is written under out/integration/v118/, never inside the recording. Reported: exchange_mark ticks against MARK_FROM_MID ticks, the funding-term counters, the predicted funding the
session holds. No funding settlement falls inside the recording; none is injected. EXPLORATORY: mechanics only, no P&L headline.
usage: run_c.py OUT_DIR"""
import gzip
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path("/Users/vaibhav/Documents/Newproject")
sys.path.insert(0, str(ROOT / "crypto_MFT_arb_platform/src"))
from new_backtest.profiles import apply_profile, load_profile  # noqa: E402
from new_backtest.session_replay import SessionReplay, dated_ticks, iter_recorded_events, profile_safety_default, write_evidence, write_result, write_run_record  # noqa: E402

SOURCE = ROOT / "out/integration/paper_live/run2/d7d-run2"
REC_ROOT = SOURCE.parent.parent          # the manifests' paths are relative to out/integration/paper_live
PROFILE = "perp_perp_maker_taker_v1_18"
out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)


def listing():
    return {str(p.relative_to(SOURCE)): [p.stat().st_size, p.stat().st_mtime_ns] for p in sorted(SOURCE.rglob("*")) if p.is_file()}


def sha_of(path: Path) -> str:
    h = hashlib.sha256()
    gz = path.with_name(path.name + ".gz")
    fh = path.open("rb") if path.exists() else gzip.open(gz, "rb")
    with fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


before = listing()
checks = []
for man in sorted(SOURCE.glob("part-*/live_part_manifest.json")):
    m = json.loads(man.read_text())
    for kind, f in m["files"].items():
        p = REC_ROOT / f["path"]
        present = p.exists() or p.with_name(p.name + ".gz").exists()
        got = sha_of(p) if present else None
        checks.append({"part": man.parent.name, "file": kind, "present": present, "match": got == f["sha256"] if present else None})
bad = [c for c in checks if c["present"] and not c["match"]]
(out / "recording_hash_check.json").write_text(json.dumps({"checks": checks, "mismatches": bad, "files_checked": sum(c["present"] for c in checks),
                                                           "absent_in_manifest_only": [c for c in checks if not c["present"]]}, indent=1))
if bad:
    raise SystemExit(f"recording hash mismatch: {bad}")

profile = load_profile(PROFILE)
cfg = apply_profile(profile, dataset="mar2024", data_root="", pair="SOLUSDT", start_date="2026-11-08", end_date="2026-11-08", output_dir=str(out))
cfg.arb.max_position_base = 1.0
cfg.arb.max_venue_imbalance_base = cfg.arb.max_venue_imbalance_base or 5.0
replay = SessionReplay(cfg, profile, ticks=dated_ticks("2026-10-29"), recorded=True, mark_from_mid=True, profile_safety=profile_safety_default(profile), hedge_min_notional=5.0)
traded = {}


def _tally(it):
    for e in it:
        if hasattr(e, "trade_id") and hasattr(e, "aggressor_side"):
            traded[(e.venue, str(e.price))] = traded.get((e.venue, str(e.price)), 0.0) + float(e.quantity)
        yield e


t = time.time()
result = replay.run_recorded(_tally(iter_recorded_events(SOURCE)))
result["run"] = {"profile": PROFILE, "recording": "out/integration/paper_live/run2/d7d-run2 (8 Nov 2026 live-paper recording)", "wall_s": round(time.time() - t, 1), "hedge_min_notional": 5.0,
                 "labels": ["EXPLORATORY: mechanics only, no P&L headline", "recorder quality REJECTED; host clock UNKNOWN", "no own orders on the venues: simulated fills",
                            "1 SOL clip, singapore latency (ASSUMED, pre-migration), hedge minimum 5 USDT", "no funding settlement falls inside the recording; none injected"]}
write_result(result, out)
write_evidence(replay, result, out, traded)
write_run_record(out, replay)
strat = replay.strategy
funding_counters = {k: v for k, v in (getattr(strat, "rejects", {}) or {}).items() if "funding" in k}
fund = getattr(replay.session, "funding", None)
summary = {"profile": PROFILE, "mark_ticks": replay.mark_ticks, "exchange_mark_venues": sorted(replay._exchange_mark_venues),
           "funding_term_counters": funding_counters, "next_funding_seen": {k: v for k, v in (getattr(strat, "_next_funding", {}) or {}).items()},
           "funding_report": fund.report() if fund is not None and hasattr(fund, "report") else None,
           "signals": len(result["signals"]), "orders": len(result["orders"]), "fills": len(result["fills"]), "events": result["events"], "wall_s": result["run"]["wall_s"]}
after = listing()
summary["recording_unchanged"] = before == after
summary["recording_files"] = len(before)
(out / "run_c_summary.json").write_text(json.dumps(summary, indent=1, default=str))
print(json.dumps(summary, indent=1, default=str))
if before != after:
    raise SystemExit("the recording directory changed during the run")
