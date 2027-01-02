from __future__ import annotations

import logging

from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any, Iterable


class AlertType(StrEnum):
    FAILED_INGESTION = "FAILED_INGESTION"
    INVALID_BOOK = "INVALID_BOOK"
    REPLAY_FAILURE = "REPLAY_FAILURE"
    RISK_BREACH = "RISK_BREACH"
    PIPELINE_THRESHOLD = "PIPELINE_THRESHOLD"
    EXECUTION_THRESHOLD = "EXECUTION_THRESHOLD"


class AlertSeverity(StrEnum):
    WARNING = "WARNING"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


@dataclass(frozen=True, slots=True)
class AlertPolicy:
    alert_type: AlertType
    owner: str
    severity: AlertSeverity
    response_target_minutes: int
    response_expectation: str
    coverage: str = "RESEARCH_HOURS"

    def to_dict(self) -> dict[str, Any]:
        row = asdict(self)
        row["alert_type"] = self.alert_type.value
        row["severity"] = self.severity.value
        return row


DEFAULT_ALERT_POLICIES = (
    AlertPolicy(
        AlertType.FAILED_INGESTION, "market-data-owner", AlertSeverity.CRITICAL, 30,
        "Stop dependent paper strategies, preserve the failed partition and restart or backfill after diagnosis.",
    ),
    AlertPolicy(
        AlertType.INVALID_BOOK, "market-data-owner", AlertSeverity.CRITICAL, 15,
        "Confirm automatic strategy gating, cancel ordinary orders on the venue and force a clean snapshot resync.",
    ),
    AlertPolicy(
        AlertType.REPLAY_FAILURE, "research-infrastructure-owner", AlertSeverity.HIGH, 240,
        "Quarantine the run, retain its checkpoint and raw lineage, then resume only after a deterministic replay check.",
    ),
    AlertPolicy(
        AlertType.RISK_BREACH, "paper-risk-owner", AlertSeverity.CRITICAL, 15,
        "Confirm the kill state, cancel new-risk orders, permit only approved risk reduction and reconcile before resume.",
    ),
    AlertPolicy(
        AlertType.PIPELINE_THRESHOLD, "research-infrastructure-owner", AlertSeverity.WARNING, 240,
        "Inspect the breached pipeline threshold and record disposition before the next paper session.",
    ),
    AlertPolicy(
        AlertType.EXECUTION_THRESHOLD, "paper-trading-owner", AlertSeverity.HIGH, 30,
        "Inspect the execution threshold, residual and connector state; suspend new risk if safety is uncertain.",
    ),
)


class AlertOwnership:
    """Classify operational signals and attach accountable response policy."""

    _INVALID_BOOK_CODES = {
        "INVALID_BOOKS", "SEQUENCE_GAPS", "DATA_AGE_NS", "STALE_DISCONNECTS",
    }
    _RISK_BREACH_CODES = {
        "ACTIVE_KILL_SWITCHES", "OPEN_RESIDUAL_BASE",
    }

    def __init__(self, policies: Iterable[AlertPolicy] = DEFAULT_ALERT_POLICIES):
        self._policies = {row.alert_type: row for row in policies}
        missing = set(AlertType) - set(self._policies)
        if missing:
            raise ValueError(f"missing alert ownership policies: {sorted(x.value for x in missing)}")

    def matrix(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0.0",
            "coverage_statement": (
                "Research-hours coverage; 24/7 staffing is not required. Every paper alert "
                "has a named owner and response target."
            ),
            "policies": [
                self._policies[key].to_dict() for key in AlertType
            ],
        }

    @staticmethod
    def _classify(code: str, scope: str) -> AlertType:
        if code in AlertOwnership._INVALID_BOOK_CODES:
            return AlertType.INVALID_BOOK
        if code in AlertOwnership._RISK_BREACH_CODES:
            return AlertType.RISK_BREACH
        if scope == "STRATEGY_EXECUTION":
            return AlertType.EXECUTION_THRESHOLD
        return AlertType.PIPELINE_THRESHOLD

    def owned_alert(
        self, row: dict[str, Any], *, alert_type: AlertType | None = None,
        forced: bool = False,
    ) -> dict[str, Any]:
        resolved_type = alert_type or self._classify(
            str(row["code"]), str(row.get("scope", "PIPELINE"))
        )
        policy = self._policies[resolved_type]
        return {
            **row,
            "alert_type": resolved_type.value,
            "owner": policy.owner,
            "severity": policy.severity.value,
            "response_target_minutes": policy.response_target_minutes,
            "response_expectation": policy.response_expectation,
            "coverage": policy.coverage,
            "forced_test": forced,
        }

    def explicit_alerts(
        self, *, mode: str, job: dict[str, Any],
        strategy_execution: dict[str, Any], forced_alert_types: Iterable[str],
    ) -> list[dict[str, Any]]:
        rows: list[tuple[AlertType, bool, str]] = []
        if str(job.get("state", "")).upper() == "FAILED":
            incident = (
                AlertType.REPLAY_FAILURE if mode == "REPLAY"
                else AlertType.FAILED_INGESTION
            )
            rows.append((incident, False, str(job.get("error", "job failed"))))
        kill_state = str(strategy_execution.get("kill_switch", {}).get("state", ""))
        if kill_state == "ACTIVE":
            rows.append((AlertType.RISK_BREACH, False, "risk control is active"))
        for raw_type in forced_alert_types:
            try:
                incident = AlertType(str(raw_type))
            except ValueError as exc:
                raise ValueError(f"unknown forced alert type: {raw_type}") from exc
            rows.append((incident, True, "forced alert control test"))

        result = []
        seen: set[tuple[AlertType, bool]] = set()
        for incident, forced, detail in rows:
            if (incident, forced) in seen:
                continue
            seen.add((incident, forced))
            result.append(self.owned_alert({
                "code": incident.value,
                "health": "CRITICAL",
                "observed": 1,
                "comparator": "<=",
                "threshold": 0,
                "scope": "CONTROL_TEST" if forced else "INCIDENT",
                "detail": detail,
            }, alert_type=incident, forced=forced))
        return result


# ---- P10 fix 1 (owner 3 Dec: "fix all the P10 alarm issues"; destination: "Telegram"): alarms leave the process ---------------------------------------------------------------------
# Profile `operations.alerts_outbound`: absent/false (every profile today: nothing is built) | "file" (<run_dir>/alerts.jsonl) | "telegram" (the file plus the Telegram Bot API).
# The bot token and chat id come ONLY from the environment (CMFT_TELEGRAM_BOT_TOKEN, CMFT_TELEGRAM_CHAT_ID), are never logged, printed or reported, and only api.telegram.org is
# called. A message carries the event, venue, UTC time and a short reason: no order, parent or account ids, no raw venue response. A failed send is counted and never raised (it must
# not stop trading); repeats of one alarm name within ALERT_REPEAT_S are kept in the file and counted, not re-sent. A real send needs the owner's token in the environment.
ALARM_EVENT_TYPES = frozenset({
    "UNWIND_EXHAUSTED_ALARM", "UNWIND_EXHAUSTED_ALARM_RESET", "UNWIND_NO_VENUE_ALARM", "RESIDUAL_LIMIT_BREACH", "RESIDUAL_BREACH_KILL_ESCALATION", "EXPOSURE_OPEN_NOT_FLATTENED",
    "HEDGE_ALARM", "HEDGE_CHAINS_ESCALATED", "HEDGE_LOT_RESIDUAL_ALARM", "HEDGE_LOT_RESIDUAL_ALARM_CLEARED", "HEDGE_DUST_ALARM", "DUST_BOUND_REACHED", "DUST_AGE_REACHED",
    "CLOSE_PAIR_BEYOND_FLAT", "REJECT_AFTER_FILL_ALARM", "CANCEL_OWED_UNRESOLVED", "KILL_SWITCH_STATE_TRANSITION", "BREAKER_TRIP", "BREAKER_ALARM", "BREAKER_FLATTEN_DUST",
    "BREAKER_RESET", "MARGIN_BUFFER_ALERT", "MARGIN_PRICE_PAUSE", "FEED_CONTROL_STATE_TRANSITION", "CLOCK_CROSS_CHECK_DISAGREE", "WALL_CLOCK_STEP", "PRIVATE_STREAM_DOWN",
    "RECONCILIATION_DISAGREEMENT", "RESTART_GAP_EXCEEDS_LOOKBACK", "RECOVERY_RISK_RESERVATION_FAILED", "ORPHAN_ORDER_UPDATE_REJECTED", "LATE_REPORT_FOR_CLOSED_PLAN",
    "REAL_ORDER_AUDIT_ALARM", "OPERATOR_ACTION", "STOP_RESTORED_AFTER_RESTART", "JOURNAL_SAVE_FAILED", "JOURNAL_SAVE_RECOVERED", "JOURNAL_OUTAGE_ALARM",
    "DISK_SPACE_LOW", "DISK_SPACE_RECOVERED",
    "LEDGER_FILE_FAILED", "LEDGER_FILE_RECOVERED", "FINANCING_JOURNAL_FAILED", "FINANCING_JOURNAL_RECOVERED", "DISK_RESERVE_USED", "DISK_RESERVE_MISSING", "RECORDING_FAILED", "SAVE_BLOCKED",      # 31 Dec (order F17)
    "END_OF_SESSION_INCOMPLETE",      # 2 Jan (F20 repairs)
})
ALERT_REASON_FIELDS = ("reason", "cause", "source", "alarm", "state", "action", "result", "why", "raised_by")
ALERT_REPEAT_S = 60.0                     # ASSUMED (owner order: one message per alarm name per 60 s)
TELEGRAM_HOST = "api.telegram.org"
TELEGRAM_ENV = ("CMFT_TELEGRAM_BOT_TOKEN", "CMFT_TELEGRAM_CHAT_ID")


def alert_record(event: dict[str, Any]) -> dict[str, Any] | None:
    """The outbound form of one ledger row, or None when it is not an alarm-type event: event, venue, UTC time, a short reason. Ids and raw payloads never leave."""
    name = str(event.get("event_type", ""))
    if name not in ALARM_EVENT_TYPES:
        return None
    import datetime as _dt
    ts = event.get("ts_ns")
    when = _dt.datetime.fromtimestamp(int(ts) / 1e9, _dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z" if isinstance(ts, int) else "unknown"
    parts = [str(event["reason"])] if event.get("reason") not in (None, "") else []
    parts += [f"{k}={event[k]}" for k in ALERT_REASON_FIELDS[1:] if event.get(k) not in (None, "")]
    reason = "; ".join(parts)
    venue = event.get("venue") or (",".join(sorted(event["venues"])) if isinstance(event.get("venues"), dict) else "")
    return {"event": name, "venue": str(venue or ""), "ts_utc": when, "reason": reason[:300]}


class FileAlertSink:
    name = "file"

    def __init__(self, path) -> None:
        from pathlib import Path
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.written = 0

    def send(self, rec: dict[str, Any]) -> bool:
        import json as _json
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(_json.dumps(rec, sort_keys=True) + "\n")
        self.written += 1
        return True

    def stats(self) -> dict[str, Any]:
        return {"written": self.written, "path": str(self.path)}


def _urllib_post(url: str, body: bytes, timeout: float) -> int:
    import urllib.request
    from .testnet import verified_ssl_context
    req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json", "User-Agent": "cmft-alerts/1"})
    with urllib.request.urlopen(req, timeout=timeout, context=verified_ssl_context()) as resp:
        return int(resp.status)


class TelegramAlertSink:
    """POST https://api.telegram.org/bot<token>/sendMessage {chat_id, text}. Token and chat id from the environment only; refused at start when either is missing."""
    name = "telegram"

    def __init__(self, *, environ=None, http=None, clock=None, min_interval_s: float = ALERT_REPEAT_S, base_url: str = "https://api.telegram.org/bot", timeout_s: float = 5.0) -> None:
        import os
        import time
        from urllib.parse import urlparse
        env = os.environ if environ is None else environ
        missing = [k for k in TELEGRAM_ENV if not str(env.get(k) or "").strip()]
        if missing:
            raise ValueError(f"operations.alerts_outbound telegram needs the environment variables {missing} (set by the owner; never in a file)")
        if urlparse(base_url).hostname != TELEGRAM_HOST or not base_url.startswith("https://"):
            raise ValueError(f"the Telegram sink calls only https://{TELEGRAM_HOST}")
        self._url = f"{base_url}{env[TELEGRAM_ENV[0]].strip()}/sendMessage"
        self._chat = env[TELEGRAM_ENV[1]].strip()
        self._http, self._clock, self.min_interval_s, self.timeout_s = http or _urllib_post, clock or time.time, float(min_interval_s), float(timeout_s)
        self._last: dict[str, float] = {}
        self.counts = {"sent": 0, "failed": 0, "suppressed": 0}

    def send(self, rec: dict[str, Any]) -> bool:
        import json as _json
        now = float(self._clock())
        last = self._last.get(rec["event"])
        if last is not None and now - last < self.min_interval_s:
            self.counts["suppressed"] += 1
            return False
        self._last[rec["event"]] = now
        text = f"{rec['event']} {rec.get('venue') or '-'} {rec.get('ts_utc')}\n{rec.get('reason') or ''}"[:1000]
        try:
            status = self._http(self._url, _json.dumps({"chat_id": self._chat, "text": text}).encode(), self.timeout_s)
            ok = 200 <= int(status) < 300
        except Exception:                                          # noqa: BLE001  a failed alert never stops trading
            ok = False
        self.counts["sent" if ok else "failed"] += 1
        return ok

    def stats(self) -> dict[str, Any]:
        return {**self.counts, "host": TELEGRAM_HOST, "min_interval_s": self.min_interval_s}       # never the token or the chat id


class OutboundAlerts:
    """A ledger listener (Ledger.extra_event_listeners): every alarm-type event to every sink. A sink error is counted, never raised."""

    def __init__(self, sinks) -> None:
        self.sinks = list(sinks)
        self.alarms_seen = 0
        self.sink_errors = 0

    def on_ledger_event(self, event: dict[str, Any]) -> None:
        rec = alert_record(event)
        if rec is None:
            return
        self.alarms_seen += 1
        for sink in self.sinks:
            try:
                sink.send(rec)
            except Exception as exc:                               # noqa: BLE001
                self.sink_errors += 1
                logging.getLogger(__name__).critical("ALARM not delivered by the %s sink (%s): %s %s %s", sink.name, type(exc).__name__, rec["event"], rec["ts_utc"], rec["reason"])      # 31 Dec (F17): a full disk refuses the alert file too

    def stats(self) -> dict[str, Any]:
        return {"sinks": [s.name for s in self.sinks], "alarms_seen": self.alarms_seen, "sink_errors": self.sink_errors, **{s.name: s.stats() for s in self.sinks}}


def outbound_alerts(operations: dict[str, Any] | None, run_dir, *, environ=None, http=None, clock=None) -> OutboundAlerts | None:
    """The profile's operations.alerts_outbound: None (absent or false), "file" or "telegram"; anything else is refused."""
    mode = (operations or {}).get("alerts_outbound")
    if not mode:
        return None
    if mode not in ("file", "telegram"):
        raise ValueError(f"operations.alerts_outbound must be false, file or telegram, got {mode!r}")
    from pathlib import Path
    sinks: list[Any] = [FileAlertSink(Path(run_dir) / "alerts.jsonl")]
    if mode == "telegram":
        sinks.append(TelegramAlertSink(environ=environ, http=http, clock=clock))
    return OutboundAlerts(sinks)
