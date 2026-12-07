"""Economics acceptance gate: a run's P&L is not accepted unless its economics reconcile.

Reads a run directory's ``economic_reconciliation.json`` (plus
``funding_report.json`` and ``borrow_report.json`` when present) and returns
PASS or FAIL:

* reconciliation ``FAIL`` (an identity or cross-check broke), a missing
  reconciliation, borrow ``FAIL`` (an unfinanced short) -> FAIL, always;
* ``INCOMPLETE`` -> FAIL, unless *every* reason is in ``allow_incomplete``
  with a written justification, which the result lists. Reasons:

  ``MISSING_PRICE``      a balance could not be valued at the opening/closing mark
  ``FEE_ASSET_UNPRICED`` a fee in a third token had no price
  ``FEE_RULE_FALLBACK``  a fill was priced from the instrument default (no dated
                         schedule rule) or its maker/taker status was inferred
  ``FUNDING_DATA``       a settlement with a position had no rate / stale rate / no mark,
                         or a perpetual has no funding schedule
  ``BORROW_DATA``        borrow interest could not be valued, or a buy-in had no price
  ``TRANSFER_DATA``      a transfer fee could not be valued

Funding's ``economic_status`` is what counts. Data gaps while flat are
reported, not gated (see funding.py).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

REASONS = ("MISSING_PRICE", "FEE_ASSET_UNPRICED", "FEE_RULE_FALLBACK", "FUNDING_DATA", "BORROW_DATA",
           "TRANSFER_DATA", "DATA_QUALITY")


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def incomplete_reasons(report: dict[str, Any], funding: dict[str, Any] | None) -> dict[str, list[str]]:
    reasons: dict[str, list[str]] = {}
    for venue, row in report.get("venues", {}).items():
        for item in row.get("missing_prices", []):
            reasons.setdefault("MISSING_PRICE", []).append(item)
        for item in row.get("unvalued_fee_events", []):
            reasons.setdefault("FEE_ASSET_UNPRICED", []).append(f"{venue}:{item}")
        for marker, count in (row.get("fee_fallbacks") or {}).items():
            reasons.setdefault("FEE_RULE_FALLBACK", []).append(f"{venue}:{marker} x{count}")
        for item in row.get("funding_flags", []):
            reasons.setdefault("FUNDING_DATA", []).append(f"{venue}:{item}")
        for item in row.get("unvalued_borrow_accruals", []):
            reasons.setdefault("BORROW_DATA", []).append(f"{venue}:unvalued accrual {item}")
        for item in row.get("unvalued_transfer_fees", []):
            reasons.setdefault("TRANSFER_DATA", []).append(f"{venue}:unvalued transfer fee {item}")
        for item in row.get("borrow_flags", []):
            if not item.startswith("UNFINANCED_SHORT"):
                reasons.setdefault("BORROW_DATA", []).append(f"{venue}:{item}")
    for item in report.get("mark_missing", []):
        reasons.setdefault("MISSING_PRICE", []).append(f"MARK_MISSING:{item}")
    if funding and funding.get("economic_status", funding.get("status")) == "INCOMPLETE":
        reasons.setdefault("FUNDING_DATA", [])
    if funding and funding.get("configuration") == "INVALID":
        reasons.setdefault("FUNDING_DATA", []).extend(
            f"no funding schedule: {item}" for item in funding.get("unscheduled_instruments", [])
        )
    return reasons


def economics_gate(run_dir: Path, *, allow_incomplete: Mapping[str, str] | None = None, replay: bool = False) -> dict[str, Any]:
    """PASS or FAIL for one run folder (module docstring). `replay` (build instructions of 7 Dec, Step 9c and 9d; default False: the answer is exactly as before):
      accounting_replay  `economic_events.jsonl` booked again from an empty EconomicLedger, event by event, and compared with the recorded balances (start plus every execution, fee, funding and
                         transfer); `accounting_sha256` is the hash of the replayed balances and the event count. A balance that does not follow from the events fails the gate.
      accounting_views   by venue (the RECORDED balances less the opening balances), by order (the events summed by order; events with no order are named rows, by event type) and by pair (the
                         run's pair ledger total, with its own named lines). `differences`: order plus named rows less venue, exact, per venue and asset (only what is not zero is listed), and
                         the pair total less the venue view's equity P&L (the pair ledger is float arithmetic: tolerance 1e-6). Anything else fails the gate."""
    allow = dict(allow_incomplete or {})
    unknown = sorted(set(allow) - set(REASONS))
    if unknown:
        raise ValueError(f"unknown allow_incomplete reason(s) {unknown}; use {list(REASONS)}")
    if any(not str(why).strip() for why in allow.values()):
        raise ValueError("every allowed INCOMPLETE reason needs a written justification")
    report = _read(run_dir / "economic_reconciliation.json")
    funding = _read(run_dir / "funding_report.json")
    borrow = _read(run_dir / "borrow_report.json")
    result: dict[str, Any] = {
        "run_dir": str(run_dir),
        "reconciliation": None if report is None else report["status"],
        "funding": None if funding is None else funding.get("economic_status", funding.get("status")),
        "funding_data_coverage": None if funding is None else funding.get("data_coverage"),
        "borrow": None if borrow is None else borrow.get("status"),
        "failures": [],
        # Reconciled but valued from approximations: reported, not failed.
        "estimated": [] if report is None else report.get("estimated", []),
        # What the result rests on that is assumed or missing: reported, not failed.
        "warnings": [] if report is None else report.get("warnings", []),
        "incomplete_reasons": {},
        "allowed_incomplete": {},
    }
    if report is None:
        result["failures"].append("economic_reconciliation.json missing: economics were not reconciled")
    else:
        result["failures"] += [
            f"{check['check']}: {check['detail']}" for check in report.get("checks", []) if not check["passed"]
        ]
        if report["status"] == "FAIL" and not result["failures"]:
            result["failures"].append("reconciliation status FAIL")
        reasons = incomplete_reasons(report, funding)
        if report["status"] == "INCOMPLETE" and not reasons:
            reasons = {"UNCLASSIFIED": ["reconciliation INCOMPLETE without a classified reason"]}
        result["incomplete_reasons"] = reasons
        for reason, items in reasons.items():
            if reason in allow:
                result["allowed_incomplete"][reason] = {"justification": allow[reason], "items": items}
            else:
                result["failures"].append(f"INCOMPLETE {reason}: {'; '.join(items)[:500] or 'see report'}")
    # Economics computed on a dataset the data-quality gate REJECTED are not usable
    # unless a written justification exists (backtest --allow-rejected-data, or here).
    quality = _read(run_dir / "data_quality_report.json")
    result["data_quality"] = None if quality is None else quality.get("decision")
    if quality is not None and quality.get("decision") == "REJECTED":
        codes = [flag.get("code", "") for flag in quality.get("active_flags", [])]
        override = _read(run_dir / "data_quality_override.json")
        why = allow.get("DATA_QUALITY") or (override or {}).get("justification")
        if why:
            result["allowed_incomplete"]["DATA_QUALITY"] = {"justification": why, "items": codes}
        else:
            result["failures"].append("DATA_QUALITY REJECTED: " + (", ".join(codes) or "see data_quality_report.json"))
    if borrow is not None and borrow.get("status") == "FAIL":
        result["failures"].append("borrow FAIL: " + "; ".join(
            f"{f['code']}@{f['ts_ns']}" for f in borrow.get("flags", []))[:500])
    if replay:
        import hashlib
        from decimal import Decimal
        from .economics import EconomicLedger, event_from_dict
        zero, path = Decimal("0"), run_dir / "economic_events.jsonl"
        recorded = ((report or {}).get("ledger") or {}).get("balances") or {}
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.exists() else None
        if rows is None:
            result["accounting_replay"] = result["accounting_views"] = {"status": "NO_EVENTS_FILE"}
            result["failures"].append("accounting replay: economic_events.jsonl is missing, nothing to book again")
        else:
            try:
                book = EconomicLedger((report or {}).get("reporting_currency", "USDT"))
                for row in rows:
                    book.apply(event_from_dict(row))
                balances = book.summary()["balances"]
            except (ValueError, KeyError) as exc:
                balances = None
                result["accounting_replay"] = {"status": "REPLAY_ERROR", "error": f"{type(exc).__name__}: {exc}"[:300]}
                result["failures"].append("accounting replay: the event file could not be booked again (" + type(exc).__name__ + ")")
            if balances is not None:
                differences = {k: {"replayed": balances.get(k), "recorded": recorded.get(k)} for k in sorted(set(balances) | set(recorded))
                               if Decimal(balances.get(k, "0")) != Decimal(recorded.get(k, "0"))}
                body = {"events": len(rows), "balances": balances}
                result["accounting_replay"] = {**body, "balances_equal": not differences, "differences": differences,
                                               "accounting_sha256": hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()}
                if differences:
                    result["failures"].append(("accounting replay: balances that do not follow from the events: " + ", ".join(differences))[:500])
            venue: dict[str, Decimal] = {}
            for key, quantity in recorded.items():                 # by venue: what the run RECORDED, less what it started with
                v, _, asset = key.split(":", 2)
                venue[f"{v}:{asset}"] = venue.get(f"{v}:{asset}", zero) + Decimal(quantity)
            order: dict[str, Decimal] = {}
            named: dict[str, dict[str, Decimal]] = {}
            orders: set[str] = set()
            for row in rows:
                for p in row["postings"]:
                    key, quantity = f"{p['venue']}:{p['asset']}", Decimal(p["quantity"])
                    if row["event_type"] == "OPENING_BALANCE":
                        venue[key] = venue.get(key, zero) - quantity
                    elif row.get("order_id"):
                        orders.add(row["order_id"])
                        order[key] = order.get(key, zero) + quantity
                    else:
                        named.setdefault(row["event_type"], {})[key] = named.setdefault(row["event_type"], {}).get(key, zero) + quantity
            text = lambda rows_: {k: str(q) for k, q in sorted(rows_.items()) if q != zero}
            gap = text({k: order.get(k, zero) + sum((n.get(k, zero) for n in named.values()), zero) - venue.get(k, zero) for k in set(venue) | set(order) | {k for n in named.values() for k in n}})
            equity = ((report or {}).get("consolidated") or {}).get("strategy_equity_pnl")
            pairs = (_read(run_dir / "session_manifest.json") or {}).get("pair_ledger") or {}
            total = (pairs.get("reconciliation") or {}).get("total_usdt")
            by_pair = ({"status": "NOT_AVAILABLE: this run wrote no pair ledger"} if total is None else
                       {"pairs": len(pairs["pairs"]) if isinstance(pairs.get("pairs"), list) else pairs.get("pairs"), "total_usdt": total, "lines": pairs.get("lines", []),
                        "own_difference_to_the_bridge_usdt": pairs["reconciliation"].get("difference_to_bridge_usdt")})
            off, tolerance = (None if total is None or equity is None else float(total) - float(equity)), 1e-6
            agree = not gap and (off is None or abs(off) <= tolerance)
            result["accounting_views"] = {"by_venue": {"change": text(venue), "equity_pnl_usdt": equity},
                                          "by_order": {"orders": len(orders), "total": text(order), "rows_without_an_order": {kind: text(n) for kind, n in sorted(named.items())}},
                                          "by_pair": by_pair, "differences": {"order_and_named_rows_minus_venue": gap, "pair_minus_venue_usdt": off, "pair_tolerance_usdt": tolerance},
                                          "status": "RECONCILED" if agree else "DIFFERENT"}
            if not agree:
                result["failures"].append("accounting views differ: " + (("order view against venue view on " + ", ".join(gap)) if gap else f"pair total less venue equity P&L {off} USDT")[:300])
    result["decision"] = "FAIL" if result["failures"] else "PASS"
    return result
