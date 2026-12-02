"""VM copy (owner 2 Dec: the study ran on the Tokyo VM; compare the two VM runs only with each other, so the i_20k identity step is not run). Step 4 study: a one-off READ-ONLY summary of the two 29 Oct 20k-rung runs (2b off = off_20k, 2b on = on_20k), and the identity check of off_20k against the 20 Nov i_20k.
MECHANICS ONLY: the 29 Oct capture is REJECTED / CRITICAL for economics; the pair result is reported and used for no decision. usage: python3.12 -I analyse_study.py  (writes study_summary.json)."""
import collections, json, statistics, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
I20K = Path("/Users/vaibhav/Documents/Newproject/out/integration/phase2/f02/ladder/i_20k")
SRC = sys.argv[1] if len(sys.argv) > 1 else "/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/src"


def rows(p):
    return [json.loads(l) for l in open(p) if l.strip()]


def run_summary(d: Path) -> dict:
    sig = rows(d / "session_signals.jsonl")
    man = json.loads((d / "session_manifest.json").read_text())
    cov = json.loads((d / "session_ems_path_coverage.json").read_text())["paths"]
    pe = json.loads((d / "session_pair_economics.json").read_text())["summary"]
    sz = [s["sizing"] for s in sig if "sizing" in s]
    binding = collections.Counter("+".join(z["binding"]) for z in sz)
    single = collections.Counter(z["binding"][0] for z in sz if len(z["binding"]) == 1)
    edge_base = [z["edge_size_base"] for z in sz if z.get("edge_size_base") is not None]
    qty = [z["qty"] for z in sz]
    cut = sum(1 for z in sz if z.get("edge_size_base") is not None and z["qty"] < z["edge_size_base"] - 1e-12)
    ce = [s["estimate"]["conditional_edge_bps"] for s in sig if isinstance(s.get("estimate"), dict) and isinstance(s["estimate"].get("conditional_edge_bps"), (int, float))]
    walk = [s["estimate"]["hedge_walk_bps"] for s in sig if isinstance(s.get("estimate"), dict) and isinstance(s["estimate"].get("hedge_walk_bps"), (int, float))]
    mean = lambda xs: statistics.fmean(xs) if xs else None
    return {"signals": len(sig), "with_sizing_record": len(sz), "binding_limit_per_quote": dict(binding), "binding_single": dict(single),
            "ties": sum(1 for z in sz if len(z["binding"]) > 1),
            "edge_size_base_mean": mean(edge_base), "qty_mean": mean(qty), "quotes_cut_by_participation_after_the_edge_size": cut,
            "conditional_edge_bps_mean": mean(ce), "hedge_walk_bps_mean": mean(walk),
            "coverage": {k: cov[k] for k in cov if k.startswith(("maker", "hedge_ioc", "unwind"))},
            "fills": sum(1 for _ in open(d / "session_fills.jsonl")),
            "pair_net_bps": pe.get("pair_net_bps"), "pair_gross_bps": pe.get("pair_gross_bps"),
            "equity_at_book_mids": man.get("equity_at_book_mids"), "positions_at_end": man.get("positions"),
            "label": "MECHANICS ONLY: 29 Oct capture REJECTED / CRITICAL; EXPLORATORY; v1_17, 204.1 SOL, singapore latency, profile fees; participation_max 0.10 ASSUMED"}


def identity_vs_i20k(d: Path) -> dict:
    """off_20k against i_20k: equal except what arb.sizing_record adds (the signal's `sizing` key, the coverage table's maker sizing counts) and the manifest's run settings?"""
    sys.path.insert(0, SRC)
    from new_backtest.session_replay import compare_sessions
    r = compare_sessions(str(I20K), str(d))
    diff = list(r.get("different") or [])
    strip = {}
    a = [{k: v for k, v in s.items() if k != "sizing"} for s in rows(d / "session_signals.jsonl")]
    b = rows(I20K / "session_signals.jsonl")
    strip["session_signals.jsonl (sizing key removed)"] = a == b
    ca = json.loads((d / "session_ems_path_coverage.json").read_text())["paths"]
    cb = json.loads((I20K / "session_ems_path_coverage.json").read_text())["paths"]
    drop = ("maker_clipped_by_hedge_depth", "maker_sized_by_inventory", "maker_sized_by_clip", "maker_sized_by_participation")
    strip["session_ems_path_coverage.json paths (maker sizing counts removed)"] = {k: v for k, v in ca.items() if k not in drop} == {k: v for k, v in cb.items() if k not in drop}
    return {"compare_sessions_equal": r.get("equal"), "files_compared": r.get("files_compared"), "different": diff, "after_removing_the_sizing_record": strip,
            "identity_holds": all(f in ("session_signals.jsonl", "session_ems_path_coverage.json") for f in diff) and all(strip.values())}


out = {"off_20k (2b off)": run_summary(HERE / "off_20k"), "on_20k (2b on: arb.edge_size final)": run_summary(HERE / "on_20k"),
       "run_on": "Tokyo VM (ec2 ap-northeast-1), ~/cmft_step4_20261202_1522, VM venv; code core dade37b / outer 071973b, code tree hash " + (HERE / "code_tree.sha256").read_text().strip(),
       "identity_vs_i20k": "not run: the VM's packages differ from the Mac's, so the two VM runs are compared only with each other (owner 2 Dec)"}
(HERE / "study_summary.json").write_text(json.dumps(out, indent=1, default=str))
print(json.dumps(out, indent=1, default=str)[:6000])
