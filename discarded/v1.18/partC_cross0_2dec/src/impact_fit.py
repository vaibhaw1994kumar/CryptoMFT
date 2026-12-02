"""Impact-curve calibration: aggressor runs from public prints, the two curve forms, decay, cross-venue moves, block bootstraps, and the Part C integrity rules (order 30 Nov, C1-C4).

Moved on 1 Dec 2026 (owner-approved) from out/integration/cost/{impact_lib, impact_fit, impact_fit_follow, cross_venue}.py; the originals are kept unchanged in
discarded/v1.18/out_integration_cost/. Research tool, next to fill_model*.py and fill_label.py: nothing in the replay or the core imports it.

Every number it produces is EXPLORATORY and a PROXY (observational: public prints, no trader ids; the runs are a metaorder PROXY, not anyone's parent orders).

Entry points (paths are arguments; nothing is written into data/ or over an existing file):
  first_fit(npz_dir, out_path)      the 14 Nov step-C fit (was impact_fit.py), byte for byte on the same inputs
  follow(npz_dir, out_dir)          the 14 Nov follow-up (was impact_fit_follow.py); its settings go to out_dir under new names, never over the sweep's settings
  cross_venue(npz_dir, out_path, shortfall_rows, e3_dir)   step D (was cross_venue.py)
  partc(npz_dir, out_dir, ...)      Part C: inputs pinned by sha256, D recorded, the validity filter, block-bootstrap intervals for a, b, delta, a < 0 rejected, leak-free settings
Each entry point starts its own random generator at SEED, as the separate 14 Nov processes did, so its intervals do not depend on what ran before it."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

LABEL = "EXPLORATORY; PROXY (observational: public prints, no trader ids)"
KS, KIDX = (2.0, 5.0, 10.0), {2.0: 0, 5.0: 1, 10.0: 2}
DELTAS = np.round(np.arange(0.2, 1.5001, 0.01), 2)
HORIZONS = (1.0, 10.0, 60.0)
ISO_W, ISO_FRAC, BLOCK_S, REPS = 60.0, 0.75, 600.0, 2000
MIN_SIZE = 1.0
SEED = 1
CORE_BITS = 1 | 2 | 4 | 8           # impact_prep: one-sided, crossed, stale, recovering (the book-state bits); the depth band (16) matters only where D is used
TRAIN, SELECT, HOLD = ["2024-03-01"], ["2024-03-08", "2024-03-11"], "capture_2026-10-29"


# ---------------------------------------------------------------------------------------------------------------------------------------------------
# Shared functions (was impact_lib.py; the random generator is now an argument)
# ---------------------------------------------------------------------------------------------------------------------------------------------------

def load(npz_dir, name):
    z = np.load(Path(npz_dir) / f"data_{name}.npz")
    out = {}
    for v in ("bybit", "binance"):
        out[v] = {k: z[f"{v}_{k}"] for k in ("t", "mid", "dbid", "dask", "tr_t", "tr_p", "tr_v", "tr_s")}
        out[v]["tr_xt"] = z[f"{v}_tr_xt"] if f"{v}_tr_xt" in z.files else out[v]["tr_t"]          # the exchange time of each print (the March files carry only that clock)
        if f"{v}_vcode" in z.files:                                                                 # Part C (C2): the grid's book-validity code (0 = valid); absent in the 14 Nov files
            out[v]["vcode"] = z[f"{v}_vcode"]
            out[v]["valid"] = z[f"{v}_vcode"] == 0
            for k in ("age", "reach_bid", "reach_ask", "reach_held_bid", "reach_held_ask", "dbid_held", "dask_held"):
                if f"{v}_{k}" in z.files:
                    out[v][k] = z[f"{v}_{k}"]
    hours = (max(out["bybit"]["t"][-1], out["binance"]["t"][-1]) - min(out["bybit"]["t"][0], out["binance"]["t"][0])) / 3600
    return out, hours


def gi(t_grid, t):
    return np.clip(np.searchsorted(t_grid, t, side="right") - 1, 0, len(t_grid) - 1)


def runs_of(win, hours, venue, other, dt, name, mode="run", min_size=None, require_valid=False):
    """mode run: consecutive same-side prints less than dt apart; mode order: consecutive same-side prints with the SAME exchange timestamp (one taker order sweeping levels: Binance aggTrades / Bybit prints of one order).
    require_valid (Part C, C2): drop a run whose start grid point (mid before, D_k) or end grid point (mid after the last print) is not a valid book on the run's OWN venue grid (the other
    venue's grid, read only for the cross move, is not checked); the count is returned as dropped_invalid. True = every validity bit; an int = only those bits of impact_prep's code (CORE_BITS:
    the book-state bits, without the depth band, for anything that does not use D). Refused when the grid carries no validity flags (the 14 Nov files).
    With the C2 diagnostics in the grid, each run also carries depth_complete[k] (the levels D was read from, on the consumed side, reach past k bps at the start) and depth_held[k] (D_k over every level held)."""
    d, o = win[venue], win[other]
    if require_valid and "valid" not in d:
        raise ValueError(f"{name} {venue}: require_valid needs the grid's validity flags (prepare the window again with impact_prep --validity)")
    if require_valid is True or "vcode" not in d:
        valid = d.get("valid")
    elif require_valid:
        valid = (d["vcode"] & int(require_valid)) == 0
    t, v, s, p = d["tr_t"], d["tr_v"], d["tr_s"], d["tr_p"]
    if len(t) < 2:
        return None
    xt = d["tr_xt"]
    brk = np.r_[True, (np.diff(t) >= dt) | (s[1:] != s[:-1])] if mode == "run" else np.r_[True, (xt[1:] != xt[:-1]) | (s[1:] != s[:-1])]
    first = np.flatnonzero(brk)
    last = np.r_[first[1:] - 1, len(t) - 1]
    vol = np.add.reduceat(v, first)
    keep = vol >= (MIN_SIZE if min_size is None else min_size)
    dropped = 0
    if require_valid:
        g = d["t"]
        i_start, i_end = gi(g, t[first]), np.minimum(gi(g, t[last]) + 1, len(g) - 1)
        ok = valid[i_start] & valid[i_end]
        dropped = int((keep & ~ok).sum())
        keep = keep & ok
    first, last, vol = first[keep], last[keep], vol[keep]
    sign = s[first].astype(float)
    ts, te = t[first], t[last]
    g, gm = d["t"], d["mid"]
    i0 = gi(g, ts)
    m0 = gm[i0]

    def mid_after(tt):
        return gm[np.minimum(gi(g, tt) + 1, len(g) - 1)]
    m_end = mid_after(te)
    peak = sign * (m_end - m0) / m0 * 1e4
    res = {h: sign * (mid_after(te + h) - m0) / m0 * 1e4 for h in HORIZONS}
    # other venue over the same intervals
    og, om = o["t"], o["mid"]
    o0 = om[gi(og, ts)]
    oend = om[np.minimum(gi(og, te) + 1, len(og) - 1)]
    cross = {0.0: sign * (oend - o0) / o0 * 1e4}
    for h in HORIZONS:
        cross[h] = sign * (om[np.minimum(gi(og, te + h) + 1, len(og) - 1)] - o0) / o0 * 1e4
    # depth at start on the side the run consumes (buy aggressor consumes asks)
    dep = {k: np.where(sign > 0, d["dask"][i0, KIDX[k]], d["dbid"][i0, KIDX[k]]) for k in KS}
    # isolation: net signed volume of the venue's prints in [ts - W, te + W]
    cs = np.r_[0.0, np.cumsum(v * s)]
    a, b = np.searchsorted(t, ts - ISO_W, "left"), np.searchsorted(t, te + ISO_W, "right")
    net = cs[b] - cs[a]
    iso = (net * sign > 0) & (vol >= ISO_FRAC * np.abs(net))
    # path: mid when the cumulative run volume first reaches r of the run
    cv = np.cumsum(v)
    base = np.r_[0.0, cv][first]
    path = {}
    for r in (0.25, 0.5, 0.75):
        idx = np.searchsorted(cv, base + r * vol, side="left")
        idx = np.minimum(idx, len(t) - 1)
        path[r] = sign * (gm[np.minimum(gi(g, t[idx]) + 1, len(g) - 1)] - m0) / m0 * 1e4
    one_min = gm[::600]
    sigma = float(np.std(np.diff(np.log(one_min[one_min > 0]))) * np.sqrt(1440) * 1e4)
    vday = float(v.sum() * 24.0 / hours)
    out = dict(name=name, venue=venue, dt=dt, mode=mode, ts=ts, te=te, Q=vol, sign=sign, peak=peak, res=res, cross=cross, depth=dep, iso=iso, path=path, sigma=sigma, vday=vday, n=len(vol))
    if require_valid:
        out["dropped_invalid"] = dropped
    if "reach_ask" in d:
        reach = np.where(sign > 0, d["reach_ask"][i0], d["reach_bid"][i0])
        out["reach_bps"] = reach
        out["reach_held_bps"] = np.where(sign > 0, d["reach_held_ask"][i0], d["reach_held_bid"][i0])
        out["depth_complete"] = {k: reach > k for k in KS}
        out["depth_held"] = {k: np.where(sign > 0, d["dask_held"][i0, KIDX[k]], d["dbid_held"][i0, KIDX[k]]) for k in KS}
    return out


def cat(rs, key, sub=None):
    parts = []
    for r in rs:
        x = r[key] if sub is None else r[key][sub]
        parts.append(np.asarray(x))
    return np.concatenate(parts) if parts else np.array([])


def fit_a(Q, D, y):
    ok = np.isfinite(D) & (D > 0)
    Q, D, y = Q[ok], D[ok], y[ok]
    best = None
    for dl in DELTAS:
        x = (Q / D) ** dl
        A = np.c_[np.ones_like(x), x]
        coef, *_ = np.linalg.lstsq(A, y, rcond=None)
        if coef[1] < 0:
            coef = np.array([y.mean(), 0.0])
        sse = float(((A @ coef - y) ** 2).sum())
        if best is None or sse < best[0]:
            best = (sse, float(coef[0]), float(coef[1]), float(dl))
    return {"a": best[1], "b": best[2], "delta": best[3], "n": int(ok.sum())}


def pred_a(f, Q, D):
    return f["a"] + f["b"] * (Q / D) ** f["delta"]


def fit_b(Q, sig, V, y):
    best = None
    for dl in DELTAS:
        z = sig * (Q / V) ** dl
        Y = float((z * y).sum() / (z * z).sum())
        sse = float(((Y * z - y) ** 2).sum())
        if best is None or sse < best[0]:
            best = (sse, Y, float(dl))
    return {"Y": best[1], "delta": best[2]}


def pred_b(f, Q, sig, V):
    return f["Y"] * sig * (Q / V) ** f["delta"]


def boot_mean_diff(blocks, e1, e2, rng, reps=REPS):
    """95% interval of mean(e1) - mean(e2) over blocks (resampled together)."""
    ub = np.unique(blocks)
    idx = {b: np.flatnonzero(blocks == b) for b in ub}
    s1 = np.array([e1[idx[b]].sum() for b in ub]); s2 = np.array([e2[idx[b]].sum() for b in ub]); n = np.array([len(idx[b]) for b in ub])
    out = []
    for _ in range(reps):
        pick = rng.integers(0, len(ub), len(ub))
        out.append((s1[pick].sum() - s2[pick].sum()) / max(1, n[pick].sum()))
    return [float(np.percentile(out, 2.5)), float(np.percentile(out, 97.5))]


def boot_ratio(blocks, num, den, rng, reps=REPS):
    ub = np.unique(blocks)
    idx = {b: np.flatnonzero(blocks == b) for b in ub}
    sn = np.array([num[idx[b]].sum() for b in ub]); sd = np.array([den[idx[b]].sum() for b in ub])
    out = []
    for _ in range(reps):
        pick = rng.integers(0, len(ub), len(ub))
        if sd[pick].sum() != 0:
            out.append(sn[pick].sum() / sd[pick].sum())
    return [float(np.percentile(out, 2.5)), float(np.percentile(out, 97.5))] if out else [None, None]


def per_run(rs, key):
    return np.repeat([r[key] for r in rs], [r["n"] for r in rs])


def sub(r, mask):
    """A run dict restricted to a boolean mask."""
    out = dict(r)
    for k in ("ts", "te", "Q", "sign", "peak", "iso"):
        out[k] = r[k][mask]
    out["res"] = {h: v[mask] for h, v in r["res"].items()}
    out["cross"] = {h: v[mask] for h, v in r["cross"].items()}
    out["depth"] = {k: v[mask] for k, v in r["depth"].items()}
    out["path"] = {k: v[mask] for k, v in r["path"].items()}
    if "reach_bps" in r:                                                       # Part C diagnostics, present only on grids prepared with --validity
        out["reach_bps"] = r["reach_bps"][mask]
        out["reach_held_bps"] = r["reach_held_bps"][mask]
        out["depth_complete"] = {k: v[mask] for k, v in r["depth_complete"].items()}
        out["depth_held"] = {k: v[mask] for k, v in r["depth_held"].items()}
    out["n"] = int(mask.sum())
    return out


def decay_fit(peak, res):
    """phi = sum res(60) / sum peak, and the grid fits of tau (exp, 0.5..200 s) and beta (power, 0.05..2) to the mean residual ratio at 1 and 10 s (the 14 Nov rule: 2 horizons only)."""
    phi = float(res[60.0].sum() / peak.sum())
    ratio = {h: float(res[h].sum() / peak.sum()) for h in HORIZONS}
    tau = min((float(np.sum([(phi + (1 - phi) * np.exp(-h / t) - ratio[h]) ** 2 for h in (1.0, 10.0)])), float(t)) for t in np.arange(0.5, 200.01, 0.5))[1]
    beta = min((float(np.sum([(phi + (1 - phi) * (1 + h) ** (-b) - ratio[h]) ** 2 for h in (1.0, 10.0)])), float(b)) for b in np.arange(0.05, 2.0001, 0.05))[1]
    return phi, ratio, tau, beta


# ---------------------------------------------------------------------------------------------------------------------------------------------------
# first_fit: the 14 Nov step-C fit (was impact_fit.py; rules out/integration/cost/IMPACT_FIT_RULES.md)
# ---------------------------------------------------------------------------------------------------------------------------------------------------

def first_fit(npz_dir, out_path=None, no_holdout=False):
    rng = np.random.default_rng(SEED)
    DTS = (0.1, 0.5, 1.0)
    W = {n: load(npz_dir, n) for n in TRAIN + SELECT}
    if not no_holdout and (Path(npz_dir) / f"data_{HOLD}.npz").exists():
        W[HOLD] = load(npz_dir, HOLD)
    report = {"label": "PROXY (public prints, no trader ids), EXPLORATORY, 3 March windows of 2 h + one out-of-period day", "rules": "IMPACT_FIT_RULES.md", "windows": {n: round(h, 2) for n, (_, h) in W.items()}}
    # ---- selection of dt and k on SELECT (form a, Bybit) ----
    sel = []
    for dt in DTS:
        tr = [runs_of(W[n][0], W[n][1], "bybit", "binance", dt, n) for n in TRAIN]
        se = [runs_of(W[n][0], W[n][1], "bybit", "binance", dt, n) for n in SELECT]
        for k in KS:
            f = fit_a(cat(tr, "Q"), cat(tr, "depth", k), cat(tr, "peak"))
            Qs, Ds, ys = cat(se, "Q"), cat(se, "depth", k), cat(se, "peak")
            ok = np.isfinite(Ds) & (Ds > 0)
            mae = float(np.abs(pred_a(f, Qs[ok], Ds[ok]) - ys[ok]).mean())
            null = float(np.abs(ys[ok] - cat(tr, "peak").mean()).mean())
            sel.append({"dt": dt, "k": k, "select_mae": mae, "select_null_mae": null, "fit": f, "n_select": int(ok.sum()), "n_train": f["n"]})
    sel.sort(key=lambda r: (r["select_mae"], r["dt"], r["k"]))
    best = sel[0]
    DT, K = best["dt"], best["k"]
    report["selection"] = {"grid": sel, "chosen": {"dt": DT, "k": K}}
    # ---- the runs with the chosen dt, all windows ----
    R = {(n, v): runs_of(W[n][0], W[n][1], v, "binance" if v == "bybit" else "bybit", DT, n) for n in W for v in ("bybit", "binance")}
    tr = [R[(n, "bybit")] for n in TRAIN]
    se = [R[(n, "bybit")] for n in SELECT]
    fa = fit_a(cat(tr, "Q"), cat(tr, "depth", K), cat(tr, "peak"))
    fb = fit_b(cat(tr, "Q"), per_run(tr, "sigma"), per_run(tr, "vday"), cat(tr, "peak"))
    report["train_fit"] = {"form_a": fa, "form_b": fb, "train_mean_peak_bps": float(cat(tr, "peak").mean()), "runs_train": int(sum(r["n"] for r in tr)), "isolated_share": float(cat(tr, "iso").mean())}
    Qt, Dt = cat(tr, "Q"), cat(tr, "depth", K)
    ok = np.isfinite(Dt) & (Dt > 0)
    med = float(np.median(Qt[ok] / Dt[ok]))
    bands = {}
    for nm, m in (("small", ok & (Qt / np.where(Dt > 0, Dt, np.nan) <= med)), ("large", ok & (Qt / np.where(Dt > 0, Dt, np.nan) > med))):
        bands[nm] = fit_a(Qt[m], Dt[m], cat(tr, "peak")[m])
    report["train_fit"]["size_band_median_Q_over_D"] = med
    report["train_fit"]["form_a_by_size_band"] = bands
    yw = {}
    for n in W:
        r = R[(n, "bybit")]
        z = r["sigma"] * (r["Q"] / r["vday"]) ** fb["delta"]
        yw[n] = float((z * r["peak"]).sum() / (z * z).sum())
    report["Y_per_window"] = {"values": yw, "mean": float(np.mean(list(yw.values()))), "sd": float(np.std(list(yw.values()), ddof=1)) if len(yw) > 1 else None, "n_windows": len(yw)}

    def evaluate(rs, label):
        Q, Dk, y = cat(rs, "Q"), cat(rs, "depth", K), cat(rs, "peak")
        sig = per_run(rs, "sigma"); V = per_run(rs, "vday")
        blocks = np.floor((cat(rs, "ts") - min(r["ts"].min() for r in rs)) / BLOCK_S).astype(int)
        ok = np.isfinite(Dk) & (Dk > 0)
        ea = np.abs(pred_a(fa, Q[ok], Dk[ok]) - y[ok]); eb = np.abs(pred_b(fb, Q[ok], sig[ok], V[ok]) - y[ok]); en = np.abs(y[ok] - report["train_fit"]["train_mean_peak_bps"])
        bl = blocks[ok]
        return {"label": label, "n": int(ok.sum()), "mae_form_a": float(ea.mean()), "mae_form_b": float(eb.mean()), "mae_null": float(en.mean()),
                "a_minus_b_ci95": boot_mean_diff(bl, ea, eb, rng), "a_minus_null_ci95": boot_mean_diff(bl, ea, en, rng), "b_minus_null_ci95": boot_mean_diff(bl, eb, en, rng),
                "better": "form_a" if ea.mean() < eb.mean() else "form_b"}

    report["select_eval"] = evaluate(se, "SELECT (03-08 + 03-11), Bybit, parameters from TRAIN")
    # ---- path, permanent fraction, tau / beta, cross impact (TRAIN + SELECT pooled, both venues) ----
    pool = [R[(n, v)] for n in TRAIN + SELECT for v in ("bybit", "binance")]

    def decay(rs, iso_only):
        out = {}
        for v in ("bybit", "binance"):
            sb = [r for r in rs if r["venue"] == v]
            m = [r["iso"] if iso_only else np.ones(r["n"], bool) for r in sb]
            peak = np.concatenate([r["peak"][mm] for r, mm in zip(sb, m)])
            res = {h: np.concatenate([r["res"][h][mm] for r, mm in zip(sb, m)]) for h in HORIZONS}
            blocks = np.concatenate([np.floor((r["ts"][mm] - r["ts"].min()) / BLOCK_S).astype(int) + 1000 * i for i, (r, mm) in enumerate(zip(sb, m))])
            phi = float(res[60.0].sum() / peak.sum())
            phi_ci = boot_ratio(blocks, res[60.0], peak, rng)
            ratio = {h: float(res[h].sum() / peak.sum()) for h in HORIZONS}
            best_t = min(((float(np.sum([(phi + (1 - phi) * np.exp(-h / tau) - ratio[h]) ** 2 for h in (1.0, 10.0)])), float(tau)) for tau in np.arange(0.5, 200.01, 0.5)))[1]
            best_b = min(((float(np.sum([(phi + (1 - phi) * (1 + h) ** (-be) - ratio[h]) ** 2 for h in (1.0, 10.0)])), float(be)) for be in np.arange(0.05, 2.0001, 0.05)))[1]
            out[v] = {"n_runs": int(len(peak)), "mean_peak_bps": float(peak.mean()), "residual_over_peak": ratio, "permanent_fraction": phi, "permanent_fraction_ci95": phi_ci, "tau_s_exp": best_t, "beta_power_tau1s": best_b}
        return out
    report["decay_all"], report["decay_isolated"] = decay(pool, False), decay(pool, True)
    cross = {}
    for v, o in (("bybit", "binance"), ("binance", "bybit")):
        sb = [r for r in pool if r["venue"] == v]
        peak = np.concatenate([r["peak"] for r in sb])
        blocks = np.concatenate([np.floor((r["ts"] - r["ts"].min()) / BLOCK_S).astype(int) + 1000 * i for i, r in enumerate(sb)])
        row = {}
        for h in (0.0,) + HORIZONS:
            oth = np.concatenate([r["cross"][h] for r in sb])
            own = peak if h == 0.0 else np.concatenate([r["res"][h] for r in sb])
            row[str(h)] = {"coefficient": float((own * oth).sum() / (own * own).sum()), "ci95": boot_ratio(blocks, own * oth, own * own, rng)}
        cross[f"{v}->{o}"] = row
    report["cross_impact"] = cross
    paths = {}
    for v in ("bybit", "binance"):
        sb = [r for r in pool if r["venue"] == v]
        Q, pk = np.concatenate([r["Q"] for r in sb]), np.concatenate([r["peak"] for r in sb])
        rows = {}
        for rfrac in (0.25, 0.5, 0.75):
            pr = np.concatenate([r["path"][rfrac] for r in sb])
            sizes = rfrac * Q
            agree = []
            for q, pv in zip(sizes, pr):
                m = (Q >= 0.8 * q) & (Q <= 1.2 * q)
                if m.sum() >= 5:
                    agree.append((pv, float(pk[m].mean())))
            a = np.array(agree)
            rows[str(rfrac)] = {"n": int(len(a)), "mean_path_impact_at_fraction_bps": float(a[:, 0].mean()) if len(a) else None, "mean_peak_of_a_run_of_that_size_bps": float(a[:, 1].mean()) if len(a) else None}
        paths[v] = rows
    report["path"] = paths
    # ---- one look at the HOLDOUT (the capture is DEBUGGING data only since 30 Nov: C1) ----
    if HOLD in W:
        ho = [R[(HOLD, "bybit")]]
        report["holdout_eval_bybit"] = evaluate(ho, "HOLDOUT = 2026-10-29 capture (OUT-OF-PERIOD), Bybit, parameters from TRAIN")
        rb = R[(HOLD, "binance")]
        Dk = rb["depth"][K]
        report["capture_binance_in_sample_form_a"] = fit_a(rb["Q"], Dk, rb["peak"])
        sg, vd = np.full(rb["n"], rb["sigma"]), np.full(rb["n"], rb["vday"])
        report["capture_binance_in_sample_form_b"] = fit_b(rb["Q"], sg, vd, rb["peak"])
        tick_bps = lambda mid: 0.01 / mid * 1e4
        mid_c = float(np.nanmedian(W[HOLD][0]["bybit"]["mid"]))
        Dmed = float(np.nanmedian(R[(HOLD, "bybit")]["depth"][K]))
        one = {}
        for nm, tb in (("one_tick", tick_bps(mid_c)), ("half_tick", tick_bps(mid_c) / 2)):
            qa = Dmed * ((tb - fa["a"]) / fa["b"]) ** (1 / fa["delta"]) if fa["b"] > 0 and tb > fa["a"] else None
            sig, Vd = R[(HOLD, "bybit")]["sigma"], R[(HOLD, "bybit")]["vday"]
            qb = Vd * (tb / (fb["Y"] * sig)) ** (1 / fb["delta"]) if fb["Y"] > 0 else None
            one[nm] = {"tick_bps": tb, "form_a_size_SOL_at_median_depth": qa, "form_b_size_SOL": qb}
        report["tick_threshold"] = {"mid": mid_c, "median_D_k_capture_bybit": Dmed, "sizes": one}
    report["selection"]["grid"] = report["selection"]["grid"][:6]
    if out_path is not None:
        write_new_text(out_path, json.dumps(report, indent=1, default=float))
    return report


# ---------------------------------------------------------------------------------------------------------------------------------------------------
# follow: the 14 Nov follow-up (was impact_fit_follow.py). NOTE (14 Nov): the capture is looked at for a SECOND time there.
# ---------------------------------------------------------------------------------------------------------------------------------------------------

def follow(npz_dir, out_dir=None):
    """Returns (report, settings). With out_dir: impact_fit_follow.json and the two settings files are written there under NEW names (never over the sweep's settings, audit P-1)."""
    rng = np.random.default_rng(SEED)
    DT, K = 0.1, 10.0
    W = {n: load(npz_dir, n) for n in TRAIN + SELECT + [HOLD]}
    report = {"label": "PROXY (public prints), EXPLORATORY; the capture is a SECOND look (out-of-period)", "windows": {n: round(h, 2) for n, (_, h) in W.items()}}

    def R(name, venue, mode, min_size=None):
        return runs_of(W[name][0], W[name][1], venue, "binance" if venue == "bybit" else "bybit", DT, name, mode=mode, min_size=min_size)

    def fit_pair(rs):
        Q, Dk, y = cat(rs, "Q"), cat(rs, "depth", K), cat(rs, "peak")
        fa = fit_a(Q, Dk, y) if np.isfinite(Dk).any() else None
        fb = fit_b(Q, per_run(rs, "sigma"), per_run(rs, "vday"), y)
        return {"n": int(len(y)), "mean_peak_bps": float(y.mean()), "form_a": fa, "form_b": fb}

    def mae_eval(rs, fa, fb, null_mean):
        Q, Dk, y = cat(rs, "Q"), cat(rs, "depth", K), cat(rs, "peak")
        sg, V = per_run(rs, "sigma"), per_run(rs, "vday")
        blocks = np.floor((cat(rs, "ts") - min(r["ts"].min() for r in rs)) / BLOCK_S).astype(int)
        out = {"n": int(len(y)), "mae_null": float(np.abs(y - null_mean).mean())}
        eb = np.abs(pred_b(fb, Q, sg, V) - y)
        out["mae_form_b"] = float(eb.mean())
        out["b_minus_null_ci95"] = boot_mean_diff(blocks, eb, np.abs(y - null_mean), rng)
        if fa is not None:
            ok = np.isfinite(Dk) & (Dk > 0)
            ea = np.abs(pred_a(fa, Q[ok], Dk[ok]) - y[ok])
            out["mae_form_a"] = float(ea.mean())
            out["a_minus_null_ci95"] = boot_mean_diff(blocks[ok], ea, np.abs(y[ok] - null_mean), rng)
        return out

    # ---- (1) single taker orders ----
    ORD_MIN = 0.1
    orders = {(n, v): R(n, v, "order", ORD_MIN) for n in W for v in ("bybit", "binance")}
    runs = {(n, v): R(n, v, "run") for n in W for v in ("bybit", "binance")}
    bins = [0.1, 0.3, 1, 3, 10, 30, 100, 1e9]
    table = {}
    for v in ("bybit", "binance"):
        rs = [orders[(n, v)] for n in TRAIN + SELECT]
        Q, y = cat(rs, "Q"), cat(rs, "peak")
        rows = []
        for lo, hi in zip(bins[:-1], bins[1:]):
            m = (Q >= lo) & (Q < hi)
            if m.sum() >= 30:
                rows.append({"size_SOL": f"{lo:g}-{hi:g}" if hi < 1e8 else f">={lo:g}", "n": int(m.sum()), "mean_peak_bps": float(y[m].mean()), "se_bps": float(y[m].std() / np.sqrt(m.sum()))})
        table[v] = rows
    report["single_orders_binned_TRAIN_SELECT"] = table
    tr = [orders[(n, "bybit")] for n in TRAIN]
    fo = fit_pair(tr)
    Qt, Dt = cat(tr, "Q"), cat(tr, "depth", K)
    okd = np.isfinite(Dt) & (Dt > 0)
    med = float(np.median(Qt[okd] / Dt[okd]))
    bands = {}
    for nm, m in (("small", okd & (Qt / np.where(Dt > 0, Dt, np.nan) <= med)), ("large", okd & (Qt / np.where(Dt > 0, Dt, np.nan) > med))):
        bands[nm] = fit_a(Qt[m], Dt[m], cat(tr, "peak")[m])
    fo["size_band_median_Q_over_D"] = med
    fo["form_a_by_size_band"] = bands
    bs = {}
    for nm, lo, hi in (("small_Q<3", 0, 3), ("large_Q>=3", 3, 1e9)):
        m = (Qt >= lo) & (Qt < hi)
        bs[nm] = fit_b(Qt[m], per_run(tr, "sigma")[m], per_run(tr, "vday")[m], cat(tr, "peak")[m])
    fo["form_b_by_size_SOL"] = bs
    report["single_orders_fit_TRAIN_bybit"] = fo
    se = [orders[(n, "bybit")] for n in SELECT]
    ho = [orders[(HOLD, "bybit")]]
    report["single_orders_eval"] = {"SELECT": mae_eval(se, fo["form_a"], fo["form_b"], cat(tr, "peak").mean()), "HOLDOUT_capture_second_look": mae_eval(ho, fo["form_a"], fo["form_b"], cat(tr, "peak").mean())}

    # ---- (2) all runs vs isolated runs, side by side ----
    pool_names = TRAIN + SELECT

    def subset(rs, iso):
        return [sub(r, r["iso"]) if iso else r for r in rs]
    side = {}
    for tag, iso in (("all_runs", False), ("isolated_runs", True)):
        rs_b = subset([runs[(n, "bybit")] for n in pool_names], iso)
        fit = fit_pair(rs_b)
        dec, cross = {}, {}
        for v, o in (("bybit", "binance"), ("binance", "bybit")):
            rv = subset([runs[(n, v)] for n in pool_names], iso)
            peak = cat(rv, "peak")
            res = {h: cat(rv, "res", h) for h in HORIZONS}
            blocks = np.concatenate([np.floor((r["ts"] - r["ts"].min()) / BLOCK_S).astype(int) + 1000 * i for i, r in enumerate(rv)])
            phi, _ratio, tau, beta = decay_fit(peak, res)
            dec[v] = {"n_runs": int(len(peak)), "permanent_fraction": phi, "permanent_fraction_ci95": boot_ratio(blocks, res[60.0], peak, rng), "tau_s_exp": tau, "beta_power": beta, "mean_peak_bps": float(peak.mean())}
            own = peak
            oth = cat(rv, "cross", 0.0)
            cross[f"{v}->{o}"] = {"h0_coefficient": float((own * oth).sum() / (own * own).sum()), "h0_ci95": boot_ratio(blocks, own * oth, own * own, rng)}
        fa, fb = fit["form_a"], fit["form_b"]
        hold = [subset([runs[(HOLD, "bybit")]], iso)[0]]
        side[tag] = {"fit_TRAIN_SELECT_bybit": fit, "decay": dec, "cross": cross, "holdout_capture_second_look": mae_eval(hold, fa, fb, fit["mean_peak_bps"]) if hold[0]["n"] > 20 else {"n": hold[0]["n"], "note": "too few runs"}}
    report["all_vs_isolated"] = side

    # ---- overlay settings (14 Nov: sigma and V from the capture = the holdout leak, audit K-1; kept here only to reproduce; Part C's settings come from partc()) ----
    cap = W[HOLD][0]["binance"]
    one = cap["mid"][::600]; sig_b = float(np.std(np.diff(np.log(one[one > 0]))) * np.sqrt(1440) * 1e4)
    hours = (max(W[HOLD][0]["bybit"]["t"][-1], cap["t"][-1]) - min(W[HOLD][0]["bybit"]["t"][0], cap["t"][0])) / 3600
    vday_b = float(cap["tr_v"].sum() * 24 / hours)

    def settings(tag, label):
        s = side[tag]
        fb = s["fit_TRAIN_SELECT_bybit"]["form_b"]
        d = s["decay"]["binance"]
        return {"level": 3, "form": "volume", "y": fb["Y"], "sigma_daily_bps": sig_b, "daily_volume": vday_b, "delta_volume": fb["delta"], "permanent_fraction": min(max(d["permanent_fraction"], 0.0), 1.0), "kernel": "exp",
                "tau_s": max(d["tau_s_exp"], 0.5), "cross_bybit_to_binance": max(s["cross"]["bybit->binance"]["h0_coefficient"], 0.0), "cross_binance_to_bybit": max(s["cross"]["binance->bybit"]["h0_coefficient"], 0.0), "label": label}
    iso_set = settings("isolated_runs", "PROXY, ISOLATED runs of 03-01, 03-08, 03-11 (Y, delta, phi capped at 1, tau, cross at the end of the run); sigma and V from the 2026-10-29 capture (Binance). DEFAULT")
    all_set = settings("all_runs", "PROXY, ALL runs of 03-01, 03-08, 03-11 (phi capped at 1): the UPPER BOUND; sigma and V from the 2026-10-29 capture (Binance)")
    report["overlay_settings"] = {"default_isolated": iso_set, "upper_all_runs": all_set}
    report["own_fills"] = {"status": "NOT POSSIBLE NOW", "why": "no real aggressive fill of ours exists with a book to fit against: the arb never ran live, the testnet runs have no usable depth, the real MM orders were PostOnly spot orders whose books are lost, and the simulated hedges "
                           "(replays, probe) are priced by a walk on displayed depth, so their 'impact' is the model's own and fitting it would only return the model (circular). The probe fills are PASSIVE fills and move nothing. The bias of "
                           "the proxy (Y, delta, permanent fraction) therefore stays UNMEASURED; the procedure is the same run definition applied to our own aggressive fills once they exist."}
    if out_dir is not None:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        write_new_text(out_dir / "follow_settings_default_isolated.json", json.dumps(iso_set, indent=1))
        write_new_text(out_dir / "follow_settings_upper_all_runs.json", json.dumps(all_set, indent=1))
        write_new_text(out_dir / "impact_fit_follow.json", json.dumps(report, indent=1, default=float))
    return report, {"default_isolated": iso_set, "upper_all_runs": all_set}


# ---------------------------------------------------------------------------------------------------------------------------------------------------
# cross_venue: step D (was cross_venue.py), in the spirit of Makarov and Schoar (JFE 2020)
# ---------------------------------------------------------------------------------------------------------------------------------------------------

CV_WINDOWS = ["capture_2026-10-29", "2024-03-01", "2024-03-08", "2024-03-11"]
CV_DELTAS, CV_REPS = (1.0, 5.0, 60.0), 1000


def _cv_load(npz_dir, name):
    z = np.load(Path(npz_dir) / f"data_{name}.npz")
    return {v: {k: z[f"{v}_{k}"] for k in ("t", "mid", "tr_t", "tr_v", "tr_s")} for v in ("bybit", "binance")}


def _cv_bins(win, delta):
    t0 = max(win["bybit"]["t"][0], win["binance"]["t"][0]); t1 = min(win["bybit"]["t"][-1], win["binance"]["t"][-1])
    edges = np.arange(t0, t1, delta)
    out = {"edges": edges[:-1]}
    for v, d in win.items():
        idx = np.clip(np.searchsorted(d["t"], edges, side="right") - 1, 0, len(d["t"]) - 1)
        m = d["mid"][idx]
        out["r_" + v] = (m[1:] - m[:-1]) / m[:-1] * 1e4
        sv = d["tr_s"] * d["tr_v"]
        cs = np.r_[0.0, np.cumsum(sv)]
        k = np.searchsorted(d["tr_t"], edges, side="left")
        out["f_" + v] = cs[k[1:]] - cs[k[:-1]]
        out["mid_" + v] = m[:-1]
    return out


def ols_block(X, y, blocks, rng, reps=CV_REPS):
    """OLS with an intercept; coefficients, R2 and 95% block-bootstrap intervals (resampling whole blocks)."""
    A = np.c_[np.ones(len(y)), X]
    coef = np.linalg.lstsq(A, y, rcond=None)[0]
    r2 = 1 - ((y - A @ coef) ** 2).sum() / ((y - y.mean()) ** 2).sum()
    ub = np.unique(blocks)
    idx = [np.flatnonzero(blocks == b) for b in ub]
    boots = []
    for _ in range(reps):
        pick = np.concatenate([idx[i] for i in rng.integers(0, len(ub), len(ub))])
        boots.append(np.linalg.lstsq(A[pick], y[pick], rcond=None)[0])
    boots = np.array(boots)
    return {"coef": coef[1:].tolist(), "intercept": float(coef[0]), "r2": float(r2), "ci95": [[float(np.percentile(boots[:, j + 1], 2.5)), float(np.percentile(boots[:, j + 1], 97.5))] for j in range(X.shape[1])], "n": int(len(y))}


def cross_venue(npz_dir, out_path=None, shortfall_rows=None, e3_dir=None):
    """Co-movement and flow regressions (contemporaneous OLS: co-movement, not a causal transfer, audit T-4). The arb delay-drift join needs shortfall_rows (jsonl) and e3_dir (the sweep runs)."""
    rng = np.random.default_rng(SEED)
    report = {"label": "PROXY (public prints), EXPLORATORY, SOL only; capture 14 h + three 2 h March windows as a check", "windows": {}}
    for name in CV_WINDOWS:
        win = _cv_load(npz_dir, name)
        w = {}
        for delta in CV_DELTAS:
            b = _cv_bins(win, delta)
            blocks = np.floor((b["edges"] - b["edges"][0]) / BLOCK_S).astype(int)
            ok = np.isfinite(b["r_bybit"]) & np.isfinite(b["r_binance"])
            rY, rB, fY, fB, bl = b["r_bybit"][ok], b["r_binance"][ok], b["f_bybit"][ok], b["f_binance"][ok], blocks[ok]
            rc, fc = (rY + rB) / 2, (fY + fB) / 2
            row = {"bins": int(ok.sum())}
            row["common_lambda_bps_per_SOL"] = ols_block(fc[:, None], rc, bl, rng)
            row["bybit_return_on_own_and_binance_flow"] = ols_block(np.c_[fY, fB], rY, bl, rng)
            row["binance_return_on_own_and_bybit_flow"] = ols_block(np.c_[fB, fY], rB, bl, rng)
            row["return_specific_vs_flow_specific"] = ols_block(((fY - fB) / 2)[:, None], (rY - rB) / 2, bl, rng)
            dev = (b["mid_bybit"] - b["mid_binance"]) / ((b["mid_bybit"] + b["mid_binance"]) / 2) * 1e4
            dv = dev[ok]
            x, y = dv[:-1], dv[1:]
            c = np.cov(x, y)
            rho = float(c[0, 1] / c[0, 0])
            row["deviation"] = {"mean_bps": float(dv.mean()), "sd_bps": float(dv.std()), "ar1_rho": rho, "half_life_s": float(np.log(0.5) / np.log(rho) * delta) if 0 < rho < 1 else None}
            row["deviation_next_change_on_level_and_flow"] = ols_block(np.c_[dv[:-1], ((fY - fB) / 2)[:-1]], dv[1:] - dv[:-1], bl[:-1], rng)
            row["deviation_next_change_on_level_only"] = ols_block(dv[:-1][:, None], dv[1:] - dv[:-1], bl[:-1], rng)
            w[f"{int(delta)}s"] = row
        report["windows"][name] = w
    if shortfall_rows is not None and e3_dir is not None:
        report["arb_delay_drift"] = _arb_delay_drift(npz_dir, report, Path(shortfall_rows), Path(e3_dir))
    if out_path is not None:
        write_new_text(out_path, json.dumps(report, indent=1))
    return report


def _arb_delay_drift(npz_dir, report, shortfall_rows, E):
    rows = [json.loads(line) for line in open(shortfall_rows)]
    sig_ts = {}
    for run in ("fixed_size_1", "fixed_size_5", "size_25c", "fixed_size_100"):
        sigs = {s["opportunity_id"]: s for s in map(json.loads, open(E / run / "session_signals.jsonl"))}
        orders = [json.loads(line) for line in open(E / run / "session_orders.jsonl")]
        fills = [json.loads(line) for line in open(E / run / "session_fills.jsonl")]
        opp = {f["order_id"]: f["opportunity_id"] for f in fills if f.get("opportunity_id")}
        for o in orders:
            if o["intent_id"] in {r["maker_intent_id"] for r in rows if r["run"] == run} and opp.get(o["order_id"]) in sigs:
                sig_ts[(run, o["intent_id"])] = sigs[opp[o["order_id"]]]["ts"]
    bb = _cv_load(npz_dir, "capture_2026-10-29")["bybit"]
    cs = np.r_[0.0, np.cumsum(bb["tr_s"] * bb["tr_v"])]

    def flow(t0, t1):
        a, b = np.searchsorted(bb["tr_t"], t0, "left"), np.searchsorted(bb["tr_t"], t1, "left")
        return cs[b] - cs[a]
    kappa = {k: report["windows"]["capture_2026-10-29"][k]["binance_return_on_own_and_bybit_flow"]["coef"][1] for k in ("1s", "5s", "60s")}
    fit_rows = []
    for r in rows:
        q = sig_ts.get((r["run"], r["maker_intent_id"]))
        if q is None:
            continue
        sgn = 1.0 if r["maker_side"] == "buy" else -1.0
        fit_rows.append({"drift": r["delay_drift_bps"], "pred_during": -sgn * kappa["5s"] * flow(q, r["maker_fill_ts"]), "pred_before": -sgn * kappa["5s"] * flow(q - 5.0, q), "rest_s": r["maker_fill_ts"] - q, "qty": r["qty"]})
    d = np.array([x["drift"] for x in fit_rows]); pd_ = np.array([x["pred_during"] for x in fit_rows]); pb = np.array([x["pred_before"] for x in fit_rows])

    def summary(pred):
        if len(d) < 5 or pred.std() == 0:
            return None
        slope = float(np.cov(pred, d)[0, 1] / pred.var(ddof=1))
        return {"corr": float(np.corrcoef(pred, d)[0, 1]), "r2": float(np.corrcoef(pred, d)[0, 1] ** 2), "slope_realised_on_predicted": slope, "mean_predicted_bps": float(pred.mean()), "mean_realised_bps": float(d.mean()),
                "share_of_mean_drift_explained": float(pred.mean() / d.mean()) if d.mean() else None}
    return {"label": "115 fills from about 27 quotes of the corrected sweep (one capture day): the fills of one quote share its drift, so the effective sample is smaller; no interval is given", "fills_joined": len(fit_rows),
            "median_rest_s": float(np.median([x["rest_s"] for x in fit_rows])), "kappa_binance_bps_per_SOL_of_bybit_flow": kappa, "during_the_rest": summary(pd_), "five_seconds_before_the_quote": summary(pb)}


# ---------------------------------------------------------------------------------------------------------------------------------------------------
# Part C (order 30 Nov): C1 date register, C2 definition of D, C3 parameter uncertainty, B3/B4 settings contract
# ---------------------------------------------------------------------------------------------------------------------------------------------------

# C1. Every window the cost and impact work has already looked at. Owner (30 Nov): March 2024 and the 29 Oct 2026 capture are DEBUGGING data only; no final score is claimed on any
# registered window. A clean test waits for a new recording that no fit, study or replay has read.
DATE_REGISTER = [
    {"windows": "SOLUSDT 2024-03-01..07 (TRAIN), 00:00-02:00 UTC and other hours", "read_by": "impact fit 14 Nov (03-01 only), T1/T5 14 Nov (all 7 days), probe and hedge-move pin (03-01..07, v1_2 to v1_18), replays", "use": "DEBUGGING ONLY"},
    {"windows": "SOLUSDT 2024-03-08..12 (SELECT)", "read_by": "impact fit 14 Nov (03-08, 03-11), T1/T5 14 Nov (all 5 days), probe 03-08..11, large-size gaps 15 Nov, replays", "use": "DEBUGGING ONLY"},
    {"windows": "SOLUSDT 2024-03-13..15 (the declared March HOLDOUT)", "read_by": "T1 and T5 once, 14 Nov (G_RESULTS.md line 3)", "use": "DEBUGGING ONLY (spent)"},
    {"windows": "SOLUSDT 2026-10-29 capture (recording e9b81728...)", "read_by": "impact fit 14 Nov (holdout, first look), follow-up 14 Nov (second look; its sigma and V went into the settings: audit K-1), cross_venue, T1, large-size gaps, impact sweep, identity baselines", "use": "DEBUGGING ONLY (spent)"},
    {"windows": "SOLUSDT 2026-10-30 recording (VM)", "read_by": "C4 economics runs 27-29 Nov (memory: project_c4_30oct_run), Part A B-2 checks", "use": "DEBUGGING ONLY (examined; proposed as a fresh holdout in the audit, no longer fresh)"},
    {"windows": "ADAUSDT and MNTUSDT 2026-04-01..13 (odd days), h00 and h13 (owner's Bybit ob200 archive)", "read_by": "T1 14-15 Nov; spot simulator validation step 0 (Apr-May 2026)", "use": "DEBUGGING ONLY (other coins)"},
    {"windows": "2022-01-05, 2022-01-13 (reference days)", "read_by": "the Jan 2022 audit", "use": "DEBUGGING ONLY"},
    {"windows": "October 2024", "read_by": "earlier work", "use": "NOT USABLE AS A BOOK (Binance 'book' is a copy of the trades)"},
]
_REGISTERED_DAYS = ({f"2024-03-{d:02d}" for d in range(1, 16)} | {"2026-10-29", "2026-10-30", "2022-01-05", "2022-01-13"}
                    | {f"2026-04-{d:02d}" for d in range(1, 14, 2)})


def assert_final_score_allowed(window: str) -> None:
    """C1: refuse to treat a registered (already examined) window as a clean test. `window` is a day 'YYYY-MM-DD' or a prepared window name such as 'capture_2026-10-29'."""
    day = window.split("_")[-1][:10]
    if day in _REGISTERED_DAYS or day.startswith("2024-10"):
        raise ValueError(f"{window}: already examined (DATE_REGISTER): DEBUGGING data only, no final score may be claimed on it")


def check_sigma_v_source(fit_windows, sigma_v_windows) -> None:
    """C1 / audit K-1: sigma_daily_bps and daily_volume in the settings must come from the windows Y was fitted on; any other window (the 29 Oct capture was the holdout) is a leak."""
    extra = [w for w in sigma_v_windows if w not in set(fit_windows)]
    if extra:
        raise ValueError(f"holdout leak: sigma and V taken from {extra}, which Y was not fitted on ({list(fit_windows)})")


def depth_definition(k_bps: float, venue: str, max_age_s: float = 1.0) -> dict:
    """C2: the definition of D, recorded with every fit."""
    names = {"bybit": "Bybit linear perpetual", "binance": "Binance USD-M perpetual"}
    return {
        "exchange": names.get(venue, venue),
        "instrument": "SOLUSDT",
        "symbol_D": f"D_{k_bps:g}",
        "side_consumed": "the side the run's aggressor consumes: the asks for a buy-aggressor run, the bids for a sell-aggressor run",
        "band": f"inclusive, within {k_bps:g} bps of that side's touch (ask <= touch_ask x (1 + {k_bps:g}/1e4); bid >= touch_bid x (1 - {k_bps:g}/1e4)), summed over every level the book holds in March 2024 (its 200-level cap; the 14 Nov March grids, proven 1 Dec) and over the best 80 levels on the 29 Oct capture (0.01 tick: 10 bps is about 10 levels)",
        "reference_price": "the touch of the consumed side (not the mid); the impact itself is measured against the mid before the run's first print",
        "time_of_measurement": "the 100 ms grid point at or before the run's first print: the last book state before the event that crossed that grid time. Clock: exchange time in March 2024, local "
                               "receive time on the 29 Oct capture (audit K-9). The simulator reads its depth AFTER the fill (audit R-5): not the same moment.",
        "book_validity": f"the grid point at the run's start and the one after its last print must both have validity code 0 (impact_prep: not one-sided, not crossed, updated within {max_age_s:g} s, "
                         "band complete on both sides, not recovering); otherwise the run is dropped and counted (C2 filter; the 14 Nov fit had no filter)",
        "units_D": "SOL (base units)",
        "units_Q": "SOL (base units)",
        "one_sided_books": "never sampled (the 14 Nov rule, kept)",
        "stale_books": f"STALE: no book update for more than {max_age_s:g} s at the grid time; dropped by the filter (sensitivity at 5 s reported)",
        "crossed_books": "CROSSED: best bid >= best ask at the grid time; dropped. The March Bybit book repairs a transient cross after each delta (counted as crossed repairs), so a grid "
                         "point normally never sees one",
        "incomplete_books": "DEPTH_INCOMPLETE: the levels read end inside the 10 bps band on either side, so D is only a lower bound; form (a) drops such runs (none in the three March windows: the held book reaches 38 bps or more at its 1st percentile)",
        "sequence_gaps": "not checkable: the March 2024 files carry no update ids, and the sampler does not read the capture's",
        "top_of_book_only": "Binance March 2024 is best bid/ask only: no D, so form (a) is fitted on Bybit only",
        "k_bps": k_bps,
    }


def fit_a_detail(Q, D, y):
    """fit_a (unchanged) plus the flags C3 needs: whether the chosen delta's slope fell back to b = 0 (its least-squares b was negative: the curve is then flat at the mean), and whether
    delta sits on the grid edge (0.2 or 1.5: not identified inside the grid)."""
    f = fit_a(Q, D, y)
    f["b_fallback"] = f["b"] == 0.0
    f["delta_at_grid_edge"] = f["delta"] in (float(DELTAS[0]), float(DELTAS[-1]))
    return f


def admissibility_a(f) -> dict:
    """Owner, B3 (30 Nov): a negative intercept is NOT admissible. Such a fit is REJECTED and reported with its fitted value: never clipped, never set to zero."""
    reasons, warnings = [], []
    if f["a"] < 0:
        reasons.append(f"negative intercept a = {f['a']:.4g} bps (owner B3: not admissible; reported as fitted, never clipped or set to zero)")
    if f.get("b_fallback"):
        warnings.append("b fell back to 0: the least-squares slope was negative at the chosen delta, so the curve is flat at the mean (silent clipping in the 14 Nov fit_a)")
    if f.get("delta_at_grid_edge"):
        warnings.append(f"delta = {f['delta']} sits on the grid edge [{float(DELTAS[0])}, {float(DELTAS[-1])}]: not identified inside the grid")
    return {"status": "REJECTED" if reasons else "ACCEPTED", "reasons": reasons, "warnings": warnings}


def _x_powers(base):
    return base[None, :] ** DELTAS[:, None]                     # (n_deltas, n)


def block_sums_a(Q, D, y, blocks):
    """Per block and per delta of the grid: n, sum x, sum y, sum x^2, sum xy, sum y^2 with x = (Q/D)^delta (rows with D finite and > 0). Shape (n_blocks, n_deltas, 6)."""
    ok = np.isfinite(D) & (D > 0)
    Q, D, y, blocks = Q[ok], D[ok], y[ok], blocks[ok]
    X = _x_powers(Q / D)
    ub = np.unique(blocks)
    out = np.zeros((len(ub), len(DELTAS), 6))
    for i, b in enumerate(ub):
        m = blocks == b
        x, yy = X[:, m], y[m]
        out[i] = np.c_[np.full(len(DELTAS), m.sum()), x.sum(1), np.full(len(DELTAS), yy.sum()), (x * x).sum(1), (x * yy).sum(1), np.full(len(DELTAS), (yy * yy).sum())]
    return out


def _solve_a(s):
    """s: (n_deltas, 6) sums. Least squares a + b x per delta, with fit_a's rule (b < 0 -> a = mean, b = 0); the delta with the least SSE (first on a tie)."""
    n, sx, sy, sxx, sxy, syy = s.T
    det = n * sxx - sx * sx
    with np.errstate(divide="ignore", invalid="ignore"):
        b = np.where(det > 0, (n * sxy - sx * sy) / det, 0.0)
    fallback = b < 0
    b = np.where(fallback, 0.0, b)
    a = np.where(n > 0, (sy - b * sx) / np.maximum(n, 1), 0.0)
    sse = syy - 2 * a * sy - 2 * b * sxy + n * a * a + 2 * a * b * sx + b * b * sxx
    j = int(np.argmin(sse))
    return float(a[j]), float(b[j]), float(DELTAS[j]), bool(fallback[j]), int(n[j])


def fit_a_from_sums(s) -> dict:
    a, b, dl, fb, n = _solve_a(s)
    return {"a": a, "b": b, "delta": dl, "n": n, "b_fallback": fb}


def block_sums_b(Q, sig, V, y, blocks):
    """Per block and per delta: sum z^2, sum zy, sum y^2 with z = sigma x (Q/V)^delta. Shape (n_blocks, n_deltas, 3)."""
    Z = sig[None, :] * _x_powers(Q / V)
    ub = np.unique(blocks)
    out = np.zeros((len(ub), len(DELTAS), 3))
    for i, b in enumerate(ub):
        m = blocks == b
        z, yy = Z[:, m], y[m]
        out[i] = np.c_[(z * z).sum(1), (z * yy).sum(1), np.full(len(DELTAS), (yy * yy).sum())]
    return out


def fit_b_from_sums(s) -> dict:
    szz, szy, syy = s.T
    Y = szy / szz
    sse = syy - 2 * Y * szy + Y * Y * szz
    j = int(np.argmin(sse))
    return {"Y": float(Y[j]), "delta": float(DELTAS[j])}


def _ci(vals):
    vals = np.asarray(vals, float)
    return [float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))]


def bootstrap_a(Q, D, y, blocks, reps=REPS, seed=SEED) -> dict:
    """C3: 95% block-bootstrap intervals of a, b and delta of form (a): whole blocks resampled with replacement, the full delta grid refitted each time (from per-block sums: exact, fast)."""
    sums = block_sums_a(Q, D, y, blocks)
    rng = np.random.default_rng(seed)
    full = fit_a_from_sums(sums.sum(0))
    boots = [fit_a_from_sums(sums[rng.integers(0, len(sums), len(sums))].sum(0)) for _ in range(reps)]
    arr = {p: np.array([bt[p] for bt in boots]) for p in ("a", "b", "delta")}
    edge = (arr["delta"] == DELTAS[0]) | (arr["delta"] == DELTAS[-1])
    return {"value": {p: full[p] for p in ("a", "b", "delta")}, "ci95": {p: _ci(arr[p]) for p in arr}, "n": full["n"], "n_blocks": int(len(sums)), "block_s": BLOCK_S, "reps": reps, "seed": seed,
            "share_delta_at_grid_edge": float(edge.mean()), "share_b_fallback": float(np.mean([bt["b_fallback"] for bt in boots])), "share_a_negative": float((arr["a"] < 0).mean()),
            "value_b_fallback": full["b_fallback"]}


def bootstrap_b(Q, sig, V, y, blocks, reps=REPS, seed=SEED) -> dict:
    """C3: 95% block-bootstrap intervals of Y and delta of form (b). Y's interval is conditional on each window's sigma and V (fixed per window, not resampled)."""
    sums = block_sums_b(Q, sig, V, y, blocks)
    rng = np.random.default_rng(seed)
    full = fit_b_from_sums(sums.sum(0))
    boots = [fit_b_from_sums(sums[rng.integers(0, len(sums), len(sums))].sum(0)) for _ in range(reps)]
    arr = {p: np.array([bt[p] for bt in boots]) for p in ("Y", "delta")}
    edge = (arr["delta"] == DELTAS[0]) | (arr["delta"] == DELTAS[-1])
    return {"value": full, "ci95": {p: _ci(arr[p]) for p in arr}, "n": int(len(y)), "n_blocks": int(len(sums)), "block_s": BLOCK_S, "reps": reps, "seed": seed,
            "share_delta_at_grid_edge": float(edge.mean()), "share_Y_negative": float((arr["Y"] < 0).mean())}


def calibrated_ranges(Q_a, D_a, Q_b, V_b) -> dict:
    """B3/B4 contract (the build session's ImpactConfig reads these keys): the fitted range of each form, [min, max] over the sample that form was fitted on; the largest run size in SOL
    (over the form (b) sample, the form the settings use); out_of_range "warn" by default."""
    ok = np.isfinite(D_a) & (D_a > 0)
    qd = Q_a[ok] / D_a[ok]
    qv = Q_b / V_b
    return {"calibrated_q_over_d_range": [float(qd.min()), float(qd.max())], "calibrated_q_over_v_range": [float(qv.min()), float(qv.max())],
            "calibrated_q_max_base": float(np.max(Q_b)), "out_of_range": "warn"}


def coverage(Q, sign, ratio=None) -> dict:
    """C3: what the sample covers (sizes in SOL, buys and sells, and the dimensionless ratio's percentiles)."""
    out = {"n": int(len(Q)), "buys": int((sign > 0).sum()), "sells": int((sign < 0).sum()), "Q_SOL": {"min": float(Q.min()), "median": float(np.median(Q)), "p99": float(np.percentile(Q, 99)), "max": float(Q.max())}}
    if ratio is not None:
        r = ratio[np.isfinite(ratio)]
        out["ratio_percentiles"] = {str(p): float(np.percentile(r, p)) for p in (0, 1, 25, 50, 75, 99, 100)}
    return out


def window_sigma_v(win, hours, venue):
    """sigma_daily_bps (1-minute mid log returns on the 100 ms grid, scaled by sqrt(1440)) and V_daily (window volume x 24 / hours), exactly as runs_of computes them."""
    gm, v = win[venue]["mid"], win[venue]["tr_v"]
    one_min = gm[::600]
    return float(np.std(np.diff(np.log(one_min[one_min > 0]))) * np.sqrt(1440) * 1e4), float(v.sum() * 24.0 / hours)


def pooled_sigma_v(wins, venue):
    """sigma and V pooled over several windows: the 1-minute returns of every window together; the total volume over the total hours."""
    rets, vol, hrs = [], 0.0, 0.0
    for win, hours in wins:
        gm = win[venue]["mid"][::600]
        rets.append(np.diff(np.log(gm[gm > 0])))
        vol += float(win[venue]["tr_v"].sum()); hrs += hours
    return float(np.std(np.concatenate(rets)) * np.sqrt(1440) * 1e4), vol * 24.0 / hrs


CROSS_RULE = "owner 2 Dec, item 2: until a causal estimate exists, a Level 3 run uses 0 for both cross terms unless the run is a labelled sensitivity case"


def settings_cross(cr) -> dict:
    """The cross keys a settings file carries: 0 for both directions (CROSS_RULE). The measured h0 coefficients are same-moment co-movement, not our causal effect,
    so they stay in partc_fit.json (cross_isolated) as sensitivity values and never enter a settings file. `cr` is taken only to keep the call next to the measurement."""
    return {"cross_bybit_to_binance": 0.0, "cross_binance_to_bybit": 0.0}


def cross_label(cr) -> str:
    obs = ", ".join(f"{d} {cr[d]['h0_coefficient']:.2f}" for d in ("bybit->binance", "binance->bybit"))
    return (f"cross = 0 in both directions ({CROSS_RULE}). The measured values ({obs}) are same-moment co-movement, NOT a causal effect; "
            f"they are in partc_fit.json cross_isolated, for a labelled sensitivity case only.")


def partc(npz_dir, out_dir, windows_train=("2024-03-01",), windows_select=("2024-03-08", "2024-03-11"), dt=0.1, k=10.0, reps=REPS, seed=SEED, sources=None, orig_npz_dir=None):
    """Part C fit (order 30 Nov). The 14 Nov choices are kept (dt 0.1 s and k 10 bps, chosen on SELECT; isolated runs of TRAIN + SELECT for the settings) so that each change shows on its own:
      C2  the validity filter (runs whose start or end grid point is not a valid book are dropped and counted), with the unfiltered fit beside it;
      C3  block-bootstrap intervals of a, b, delta (form a) and Y, delta (form b), sample coverage, boundary and fallback flags; a < 0 REJECTED (owner B3);
      C1  no holdout is read; sigma and V come from the windows Y was fitted on (not the capture); the register says every window here is DEBUGGING data.
    `npz_dir` holds data_<window>.npz WITH validity flags (impact_prep --validity). `sources`: raw files to pin by sha256. `orig_npz_dir`: the 14 Nov npz, to show the re-prepared
    arrays are the same. Writes partc_fit.json and two settings files (new names) into out_dir; nothing is overwritten."""
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    names = list(windows_train) + list(windows_select)
    for n in names:
        try:
            assert_final_score_allowed(n)
            status = "unregistered"
        except ValueError:
            status = "DEBUGGING ONLY"
        if status != "DEBUGGING ONLY":
            raise ValueError(f"{n} is not in the register; register it before fitting on it")
    W = {n: load(npz_dir, n) for n in names}
    report = {"label": LABEL + "; DEBUGGING DATA ONLY (C1): every window here is in the date register, so no number here is a final score",
              "order": "30 Nov, Part C (C1-C3); B3/B4 contract", "windows": {n: round(h, 3) for n, (_, h) in W.items()}, "train": list(windows_train), "select": list(windows_select),
              "choices_kept_from_14_nov": {"dt_s": dt, "k_bps": k, "min_run_SOL": MIN_SIZE, "isolation": {"window_s": ISO_W, "share": ISO_FRAC}, "delta_grid": [float(DELTAS[0]), float(DELTAS[-1]), 0.01]},
              "inputs": {}, "date_register": DATE_REGISTER, "definition_of_D": {v: depth_definition(k, v) for v in ("bybit", "binance")}}
    for n in names:
        p = Path(npz_dir) / f"data_{n}.npz"
        report["inputs"][f"data_{n}.npz"] = {"sha256": sha256_file(p), "bytes": p.stat().st_size}
    for s in sources or []:
        p = Path(s)
        report["inputs"][str(p)] = {"sha256": sha256_file(p), "bytes": p.stat().st_size}

    # ---- C2: the re-prepared arrays against the 14 Nov ones, then the validity counts ----
    if orig_npz_dir is not None:
        same = {}
        for n in names:
            z0, z1 = np.load(Path(orig_npz_dir) / f"data_{n}.npz"), np.load(Path(npz_dir) / f"data_{n}.npz")
            same[n] = {key: bool(z0[key].shape == z1[key].shape and np.array_equal(z0[key], z1[key], equal_nan=True)) for key in z0.files}
        report["reprepared_equals_14_nov"] = {n: all(v.values()) for n, v in same.items()}
        report["reprepared_equals_14_nov_by_array"] = same
    counts = {}
    for n, (win, _h) in W.items():
        for v in ("bybit", "binance"):
            vc, age = win[v]["vcode"], win[v]["age"]
            row = {"grid_points": int(len(vc)), "valid_all_bits": int((vc == 0).sum()), "valid_core_bits": int(((vc & CORE_BITS) == 0).sum()),
                   "by_reason": {nm: int(((vc & bit) > 0).sum()) for nm, bit in (("one_sided", 1), ("crossed", 2), ("stale_over_1s", 4), ("recovering", 8), ("depth_incomplete_10bps_levels_read", 16))},
                   "stale_over_5s": int((age > 5.0).sum()), "age_s_percentiles": {str(p): float(np.percentile(age, p)) for p in (50, 90, 99, 99.9)}}
            if np.isfinite(win[v]["reach_bid"]).any():
                rb, ra, hb, ha = win[v]["reach_bid"], win[v]["reach_ask"], win[v]["reach_held_bid"], win[v]["reach_held_ask"]
                row["reach_bps_of_levels_read_percentiles"] = {side: {str(p): float(np.nanpercentile(x, p)) for p in (1, 10, 50, 90)} for side, x in (("bid", rb), ("ask", ra))}
                row["reach_bps_of_all_levels_held_percentiles"] = {side: {str(p): float(np.nanpercentile(x, p)) for p in (1, 10, 50, 90)} for side, x in (("bid", hb), ("ask", ha))}
                row["share_both_sides_complete_levels_read"] = {f"k{kk:g}": float(((rb > kk) & (ra > kk)).mean()) for kk in KS}
                row["share_both_sides_complete_all_levels_held"] = {f"k{kk:g}": float(((hb > kk) & (ha > kk)).mean()) for kk in KS}
            counts[f"{n}/{v}"] = row
    report["validity_grid_counts"] = counts

    def runs(n, v, require_valid):
        return runs_of(W[n][0], W[n][1], v, "binance" if v == "bybit" else "bybit", dt, n, require_valid=require_valid)
    R = {(n, v, f): runs(n, v, f) for n in names for v in ("bybit", "binance") for f in (False, CORE_BITS)}
    report["validity_runs_dropped_core_bits"] = {f"{n}/{v}": {"runs_unfiltered": R[(n, v, False)]["n"], "runs_kept": R[(n, v, CORE_BITS)]["n"], "runs_dropped": R[(n, v, CORE_BITS)]["dropped_invalid"],
                                                              "isolated_unfiltered": int(R[(n, v, False)]["iso"].sum()), "isolated_kept": int(R[(n, v, CORE_BITS)]["iso"].sum())}
                                                 for n in names for v in ("bybit", "binance")}
    rb = [R[(n, "bybit", CORE_BITS)] for n in names]
    und = {}
    for kk in KS:
        d80, dh = cat(rb, "depth", kk), cat(rb, "depth_held", kk)
        okr = np.isfinite(d80) & (d80 > 0) & np.isfinite(dh)
        und[f"k{kk:g}"] = {"share_runs_D_complete_in_levels_read": float(cat(rb, "depth_complete", kk).mean()), "share_runs_D_complete_all_levels_held": float((cat(rb, "reach_held_bps") > kk).mean()),
                           "D_all_held_over_D_levels_read_percentiles": {str(p): float(np.percentile(dh[okr] / d80[okr], p)) for p in (10, 50, 90)}}
    report["depth_completeness_bybit_runs"] = {"label": "Bybit runs of " + ", ".join(names) + " after the core validity bits, at the run's start on the side it consumes", "by_k": und,
                                               "note": "March D is read over every level the book holds (its 200-level cap), as the 14 Nov March grids were (proven equal, 1 Dec). The 80-level cap of the "
                                                      "surviving 14 Nov prep code (edited 16:54, after the March grids) would truncate D_10 on March (0.001 tick: 10 bps is ~130 ticks): "
                                                      "see partC/attempt_80_levels/"}

    def blocks_of(rs):
        rs = [r for r in rs if r["n"]]
        return np.concatenate([np.floor((r["ts"] - r["ts"].min()) / BLOCK_S).astype(int) + 1000 * i for i, r in enumerate(rs)])

    def form_a(rs, depth_key="depth"):
        """Form (a) with its admissibility (B3), bootstrap and coverage; refused below 30 runs (no interval invented)."""
        rs = [r for r in rs if r["n"]]
        if not rs:
            return {"n": 0, "note": "no run left: not fitted"}, None
        Q, y, sg, Dk = cat(rs, "Q"), cat(rs, "peak"), cat(rs, "sign"), cat(rs, depth_key, k)
        ok = np.isfinite(Dk) & (Dk > 0)
        if ok.sum() < 30:
            return {"n": int(ok.sum()), "note": "fewer than 30 runs: not fitted"}, (Q[ok], Dk[ok])
        fa = fit_a_detail(Q, Dk, y)
        ba = bootstrap_a(Q, Dk, y, blocks_of(rs), reps=reps, seed=seed)
        return ({"D": f"{depth_key}[{k:g}]", "fit": fa, "admissibility": admissibility_a(fa), "bootstrap": ba, "sums_fit_equals_grid_fit": _same_a(fa, ba["value"]),
                 "coverage": coverage(Q[ok], sg[ok], Q[ok] / Dk[ok])}, (Q[ok], Dk[ok]))

    def form_b(rs):
        rs = [r for r in rs if r["n"]]
        Q, y, sg = cat(rs, "Q"), cat(rs, "peak"), cat(rs, "sign")
        sig, V = per_run(rs, "sigma"), per_run(rs, "vday")
        fb = fit_b(Q, sig, V, y)
        return {"fit": fb, "bootstrap": bootstrap_b(Q, sig, V, y, blocks_of(rs), reps=reps, seed=seed), "coverage": coverage(Q, sg, Q / V),
                "Y_per_window_at_this_delta": {r["name"]: _y_at(r, fb["delta"]) for r in rs}}, (Q, V)

    def complete(rs, held=False):
        return [sub(r, (r["reach_held_bps"] > k) if held else r["depth_complete"][k]) for r in rs]

    # ---- C3 / B3: the 14 Nov rule against the C2 rule ----
    fits, samples = {}, {}
    for filt in (False, CORE_BITS):
        tag = "validity_filter_on" if filt else "unfiltered_14_nov_rule"
        f = fits[tag] = {}
        tr = [R[(n, "bybit", filt)] for n in windows_train]
        iso_pool = [sub(R[(n, "bybit", filt)], R[(n, "bybit", filt)]["iso"]) for n in names]
        all_pool = [R[(n, "bybit", filt)] for n in names]
        if not filt:                       # the 14 Nov rule: D over every level held (March), no validity check
            f["form_a_train_bybit_all_runs"], qa = form_a(tr)
            f["form_a_train_select_bybit_isolated"], _ = form_a(iso_pool)
        else:                              # C2: the book-state bits on the grid, and D_k complete (the levels read reach past k bps) on the consumed side at the start
            f["form_a_train_bybit_all_runs"], qa = form_a(complete(tr))
            f["form_a_train_select_bybit_isolated"], _ = form_a(complete(iso_pool))
        f["form_b_train_bybit_all_runs"], _ = form_b(tr)
        f["form_b_train_select_bybit_isolated"], qb = form_b(iso_pool)
        f["form_b_train_select_bybit_all_runs"], _ = form_b(all_pool)
        samples[tag] = (qa, qb)
        # decay and cross (Binance decay, as 14 Nov), with their intervals
        dec, cross = {}, {}
        rng = np.random.default_rng(seed)
        for v, o in (("bybit", "binance"), ("binance", "bybit")):
            rv = [sub(R[(n, v, filt)], R[(n, v, filt)]["iso"]) for n in names]
            peak = cat(rv, "peak"); res = {h: cat(rv, "res", h) for h in HORIZONS}; bl = blocks_of(rv)
            phi, ratio, tau, beta = decay_fit(peak, res)
            dec[v] = {"n_runs": int(len(peak)), "permanent_fraction": phi, "permanent_fraction_ci95": boot_ratio(bl, res[60.0], peak, rng), "residual_over_peak": ratio, "tau_s_exp": tau, "beta_power": beta,
                      "warnings": ([f"phi = {phi:.3g} outside [0, 1]: the settings cap it (clipping)"] if not 0 <= phi <= 1 else [])
                      + ([f"tau = {tau} s on the grid edge [0.5, 200]: not identified (fitted to 2 horizons only)"] if tau in (0.5, 200.0) else [])}
            oth = cat(rv, "cross", 0.0)
            c = float((peak * oth).sum() / (peak * peak).sum())
            cross[f"{v}->{o}"] = {"h0_coefficient": c, "h0_ci95": boot_ratio(bl, peak * oth, peak * peak, rng), "note": "contemporaneous co-movement, not a causal transfer (audit T-4)",
                                  "warnings": ["negative: the settings floor it at 0 (clipping)"] if c < 0 else []}
        f["decay_isolated"] = dec
        f["cross_isolated"] = cross
    # ---- settings (B3/B4 keys), leak-free (C1): sigma and V from the windows Y was fitted on (Bybit, TRAIN + SELECT) ----
    settings = {}
    sig_w = {n: dict(zip(("sigma_daily_bps", "daily_volume"), window_sigma_v(W[n][0], W[n][1], "bybit"))) for n in names}
    sig_p, v_p = pooled_sigma_v([W[n] for n in names], "bybit")
    check_sigma_v_source(names, names)
    report["sigma_v_source"] = {"venue": "bybit (the venue Y was fitted on; 14 Nov took Binance's from the 29 Oct capture: audit K-1 and K-3)", "windows": names, "pooled": {"sigma_daily_bps": sig_p, "daily_volume": v_p},
                                "per_window": sig_w, "rule": "1-minute mid log returns on the 100 ms grid x sqrt(1440); volume x 24 / hours (a 2 h window scaled to a day: ASSUMED)"}
    for tag, fname in (("unfiltered_14_nov_rule", "impact_overlay_settings_partC_unfiltered.json"), ("validity_filter_on", "impact_overlay_settings_partC.json")):
        f = fits[tag]
        fb = f["form_b_train_select_bybit_isolated"]["fit"]
        d, cr = f["decay_isolated"]["binance"], f["cross_isolated"]
        qa = samples["unfiltered_14_nov_rule"][0]          # B4 contract: never null; the SAME form (a) range in both files, from the 14 Nov TRAIN sample
        qb = samples[tag][1]
        s = {"level": 3, "form": "volume", "y": fb["Y"], "sigma_daily_bps": sig_p, "daily_volume": v_p, "delta_volume": fb["delta"],
             "permanent_fraction": min(max(d["permanent_fraction"], 0.0), 1.0), "kernel": "exp", "tau_s": max(d["tau_s_exp"], 0.5),
             **settings_cross(cr)}
        s.update(calibrated_ranges(Q_a=qa[0], D_a=qa[1], Q_b=qb[0], V_b=qb[1]))
        fa_status = fits["unfiltered_14_nov_rule"]["form_a_train_bybit_all_runs"].get("admissibility", {}).get("status", "NOT FITTED")
        s["label"] = (f"EXPLORATORY PROXY (observational), DEBUGGING DATA ONLY. Part C, {'C2 validity filter ON (it drops 0 Bybit runs and 1 Binance run of these windows, so this file equals the unfiltered one but for that run)' if tag == 'validity_filter_on' else 'the 14 Nov rule (no validity filter)'}. "
                      f"Y, delta: ISOLATED Bybit runs of {', '.join(names)} (TRAIN + SELECT pooled, against the written rules: audit K-2). sigma and V: Bybit, the same windows (C1: not the capture). "
                      f"phi capped to [0, 1], tau floored at 0.5 s. {cross_label(cr)} The settings use form 'volume', so calibrated_q_over_v_range is the guard that matters. "
                      f"calibrated_q_over_d_range: the 14 Nov TRAIN form (a) sample (D_10 over every level held, complete at every run), form (a) {fa_status} (a < 0, owner B3): no form (a) curve may use it; recorded to keep the key.")
        settings[fname] = s
        write_new_json(out_dir / fname, s)
    report["settings_written"] = settings
    report["fits"] = fits
    report["weak_identification"] = _weak_flags(fits)
    report["notes"] = ["A change in delta between fits is not, on its own, evidence of a regime change: delta is weakly identified (see the intervals and the grid-edge shares).",
                       "Y is reported per window at the fitted delta with no interval across windows: 3 windows only (no interval invented).",
                       "No HOLDOUT is read: every candidate is spent (DATE_REGISTER); a clean test waits for a new recording (C1)."]
    write_new_json(out_dir / "partc_fit.json", report)
    return report


def _same_a(f, g):
    return bool(f["delta"] == g["delta"] and abs(f["a"] - g["a"]) < 1e-9 * max(1.0, abs(f["a"])) and abs(f["b"] - g["b"]) < 1e-9 * max(1.0, abs(f["b"])))


def _y_at(r, delta):
    z = r["sigma"] * (r["Q"] / r["vday"]) ** delta
    return float((z * r["peak"]).sum() / (z * z).sum()) if r["n"] else None


def _weak_flags(fits):
    """A parameter is flagged WEAKLY IDENTIFIED when its interval crosses 0 or spans more than its own value, when delta lands on the grid edge in more than 5% of the resamples, or when
    fewer than 20 blocks carry the interval."""
    out = {}
    for tag, f in fits.items():
        for name, row in f.items():
            bt = row.get("bootstrap") if isinstance(row, dict) else None
            if not bt:
                continue
            flags = []
            for p, (lo, hi) in bt["ci95"].items():
                v = bt["value"][p]
                if lo <= 0 <= hi and p != "a":
                    flags.append(f"{p}: interval [{lo:.3g}, {hi:.3g}] includes 0")
                if v and (hi - lo) > abs(v):
                    flags.append(f"{p}: interval width {hi - lo:.3g} exceeds |value| {abs(v):.3g}")
            if bt["share_delta_at_grid_edge"] > 0.05:
                flags.append(f"delta on the grid edge in {bt['share_delta_at_grid_edge']:.0%} of resamples")
            if bt["n_blocks"] < 20:
                flags.append(f"only {bt['n_blocks']} blocks of {bt['block_s']:.0f} s")
            out[f"{tag}/{name}"] = {"weakly_identified": bool(flags), "why": flags}
    return out


# ---------------------------------------------------------------------------------------------------------------------------------------------------
# File helpers
# ---------------------------------------------------------------------------------------------------------------------------------------------------

def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_new_text(path, text: str) -> None:
    """Write a NEW file; an existing one is never replaced (audit P-1: the sweep's settings were overwritten after its runs)."""
    path = Path(path)
    with open(path, "x") as f:
        f.write(text)


def write_new_json(path, obj) -> None:
    write_new_text(path, json.dumps(obj, indent=1, default=float))


def json_diff(a, b, path="") -> list:
    """Every leaf where two parsed JSON documents differ: (path, a, b, |a - b| for numbers). Used to show that a moved fit reproduces its original output."""
    if isinstance(a, dict) and isinstance(b, dict):
        out = [(f"{path}/{k}", a.get(k, "<absent>"), b.get(k, "<absent>"), None) for k in sorted(set(a) ^ set(b))]
        for k in a:
            if k in b:
                out += json_diff(a[k], b[k], f"{path}/{k}")
        return out
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [(path, f"len {len(a)}", f"len {len(b)}", None)]
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in json_diff(x, y, f"{path}[{i}]")]
    if a == b:
        return []
    num = isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool)
    return [(path, a, b, abs(a - b) if num else None)]


# ---------------------------------------------------------------------------------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sp = ap.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("first-fit"); a.add_argument("npz_dir"); a.add_argument("out_json"); a.add_argument("--no-holdout", action="store_true")
    b = sp.add_parser("follow"); b.add_argument("npz_dir"); b.add_argument("out_dir")
    c = sp.add_parser("cross-venue"); c.add_argument("npz_dir"); c.add_argument("out_json"); c.add_argument("--shortfall-rows"); c.add_argument("--e3-dir")
    d = sp.add_parser("partc"); d.add_argument("npz_dir"); d.add_argument("out_dir"); d.add_argument("--orig-npz-dir"); d.add_argument("--source", action="append", default=[])
    d.add_argument("--reps", type=int, default=REPS)
    args = ap.parse_args(argv)
    if args.cmd == "partc":
        partc(args.npz_dir, args.out_dir, sources=args.source, orig_npz_dir=args.orig_npz_dir, reps=args.reps)
    if args.cmd == "first-fit":
        first_fit(args.npz_dir, args.out_json, no_holdout=args.no_holdout)
    elif args.cmd == "follow":
        follow(args.npz_dir, args.out_dir)
    elif args.cmd == "cross-venue":
        cross_venue(args.npz_dir, args.out_json, args.shortfall_rows, args.e3_dir)
    print("written", args.cmd)


if __name__ == "__main__":
    main()
