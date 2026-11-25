"""Run wrapper: build the C1 table from the measured samples (c1_moves.json) with the platform's own fitting procedure (copied verbatim from ems/layer.py fit_dynamic_cap_table)."""
import json, sys
from decimal import Decimal
def fit_dynamic_cap_table(moves_bps_by_size: dict, quantile: float, *, status: str, source: str, delay_basis: str) -> dict:
    """Phase 3 C1 (owner 25 Nov: "fit it only from timings you really have"): the fitting procedure. `moves_bps_by_size` {size_max_base: [adverse moves of the hedge touch over the measured delay,
    in bps, one per sample]}; each row's cap_bps is the `quantile` of its samples (nearest-rank, no interpolation). `status` says what the table is fitted from: only a table fitted from production
    send-to-fill timings may be called FITTED (the loader refuses any other status, so a table fitted from testnet timings never turns the cap on). Returns the table document (JSON-ready). Pure."""
    import math
    if not 0.0 < float(quantile) < 1.0:
        raise ValueError("quantile must be in (0, 1)")
    rows = []
    for size in sorted(moves_bps_by_size, key=lambda x: Decimal(str(x))):
        xs = sorted(float(x) for x in moves_bps_by_size[size])
        if not xs:
            raise ValueError(f"no samples for size {size}: no value is invented")
        k = max(0, min(len(xs) - 1, math.ceil(float(quantile) * len(xs)) - 1))
        rows.append({"regime": "all", "size_max_base": str(size), "cap_bps": round(max(xs[k], 0.0), 4), "samples": len(xs)})
    return {"status": status, "source": source, "delay_basis": delay_basis, "quantile": float(quantile), "rows": rows}



m = json.load(open("c1_moves.json"))
out = {}
for D in m["by_delay"]:
    moves = {s: r["moves"] for s, r in m["by_delay"][D].items()}
    for q in (0.95, 0.99, 0.999):
        doc = fit_dynamic_cap_table(moves, q, status="FITTED_FROM_PRODUCTION_HOST_MARKET_DATA_AND_TESTNET_TIMINGS",
                                    source="production host (Tokyo VM, owner-named 25 Nov); mainnet PUBLIC Binance USD-M bbo 22-23 Nov 2026 (24 h); touch only, depth walk not included",
                                    delay_basis=f"{D} ms: clean feed p50 5.9 ms (production host) + fill-to-hedge-send 4.4 ms (TESTNET, Tokyo VM) + Binance REST round trip p99 12.9 ms (production host, hostmeasure 24 h); not mainnet send-to-fill")
        out[f"{D}ms_q{q}"] = doc
json.dump(out, open("c1_tables.json", "w"), indent=1)
for k, d in out.items():
    print(k, [(r["size_max_base"], r["cap_bps"], r["samples"]) for r in d["rows"]])
