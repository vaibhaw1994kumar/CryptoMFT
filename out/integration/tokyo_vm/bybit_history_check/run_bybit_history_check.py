"""READ-ONLY Bybit TESTNET check (owner 23 Nov: "run the Bybit openOnly=1 check on testnet"). No order is sent. Keys from the macOS Keychain (service cryptomft-testnet), never printed.
Why the 22 Nov drill's ACCOUNT_SNAPSHOT returned 0 of the 6 orders it had just cancelled on Bybit: ask /v5/order/realtime (default and openOnly=1), /v5/order/history (the adapter's windows and
no window) and the adapter's own account_snapshot for the drill window, and report COUNTS only (no order ids, no raw responses). Usage: python3.12 bybit_history_check.py OUT.json"""
import json
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, "/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/src")
from crypto_stat_arb.testnet import BYBIT_TESTNET_URL, TESTNET_HOSTS, BybitV5LinearTestnetTransport  # noqa: E402
from urllib.parse import urlparse  # noqa: E402

assert urlparse(BYBIT_TESTNET_URL).hostname in TESTNET_HOSTS, "not a testnet host"


def keychain(account: str) -> str:
    out = subprocess.run(["security", "find-generic-password", "-s", "cryptomft-testnet", "-a", account, "-w"], capture_output=True, text=True)
    if out.returncode != 0 or not out.stdout.strip():
        raise SystemExit(f"Keychain item missing: {account}")
    return out.stdout.strip()


DRILL_FROM_MS = 1795385100000      # 22 Nov 2026 22:05:00 UTC (the drill ran 22:06-22:08 UTC)
DRILL_TO_MS = 1795385400000        # 22 Nov 2026 22:10:00 UTC
SINCE_MS = DRILL_FROM_MS - 30 * 60 * 1000


def summary(rows):
    in_drill = [r for r in rows if DRILL_FROM_MS <= int(r.get("createdTime") or 0) <= DRILL_TO_MS]
    return {"rows": len(rows), "by_status": dict(Counter(str(r.get("orderStatus")) for r in rows)),
            "created_in_drill_window": len(in_drill), "drill_window_by_status": dict(Counter(str(r.get("orderStatus")) for r in in_drill)),
            "drill_window_zero_fill": sum(1 for r in in_drill if float(r.get("cumExecQty") or 0) == 0.0),
            "drill_window_qty": sorted({str(r.get("qty")) for r in in_drill}),
            "drill_window_post_only": sum(1 for r in in_drill if str(r.get("timeInForce")) == "PostOnly"),
            "drill_window_with_client_id": sum(1 for r in in_drill if r.get("orderLinkId"))}


def main() -> int:
    out = Path(sys.argv[1])
    key, secret = keychain("BYBIT_TESTNET_KEY"), keychain("BYBIT_TESTNET_SECRET").encode()
    t = BybitV5LinearTestnetTransport(symbols={"SOL-USDT-PERP": "SOLUSDT"})
    now = t.clock_ms()
    base = {"category": "linear", "symbol": "SOLUSDT", "limit": 50}
    report = {"label": "READ-ONLY Bybit testnet check, counts only (no order ids, no raw responses); keys from the macOS Keychain", "host": urlparse(BYBIT_TESTNET_URL).hostname,
              "asked_at_utc": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(now / 1000)), "drill_window_utc": "2026-11-22 22:05:00 to 22:10:00",
              "hours_since_drill": round((now - DRILL_TO_MS) / 3.6e6, 2), "queries": {}}
    q = report["queries"]
    q["realtime_default (open orders)"] = summary(t._all_pages("/v5/order/realtime", key, secret, base))
    q["realtime_openOnly_1 (recent closed orders)"] = summary(t._all_pages("/v5/order/realtime", key, secret, {**base, "openOnly": 1}))
    windows = t._snapshot_windows(SINCE_MS, now)
    rows = []
    for start, end in windows:
        rows += t._all_pages("/v5/order/history", key, secret, {**base, "startTime": start, "endTime": end})
    q["history_adapter_windows"] = {**summary(rows), "windows": len(windows)}
    q["history_no_window (venue default: last 7 days)"] = summary(t._all_pages("/v5/order/history", key, secret, base))
    q["history_drill_window_only"] = summary(t._all_pages("/v5/order/history", key, secret, {**base, "startTime": DRILL_FROM_MS, "endTime": DRILL_TO_MS}))
    snap = t.account_snapshot({"since_ns": SINCE_MS * 1_000_000}, key, secret)
    orders = list((snap.get("orders") or {}).values()) if isinstance(snap.get("orders"), dict) else list(snap.get("orders") or [])
    report["adapter_account_snapshot"] = {"orders": len(orders), "by_state": dict(Counter(str(o.get("state")) for o in orders)),
                                          "in_drill_window": sum(1 for o in orders if DRILL_FROM_MS * 1_000_000 <= int(o.get("observed_ts_ns") or 0) <= (DRILL_TO_MS + 600_000) * 1_000_000),
                                          "executions": len(snap.get("executions") or {}), "positions": snap.get("positions")}
    report["requests_sent"] = t.requests_sent
    del key, secret
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1, default=str))
    print(json.dumps(report, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
