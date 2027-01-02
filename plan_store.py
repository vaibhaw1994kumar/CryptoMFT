from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass
from decimal import Decimal
import json
import os
from pathlib import Path
import shutil
import sqlite3
from typing import Any

from .models import (
    ChildOrder,
    Opportunity,
    OrderState,
    ParentPlan,
    PlanState,
    Side,
    json_default,
)


PLAN_STORE_SCHEMA_VERSION = "1.2.0"
TERMINAL_PLAN_STATES = (PlanState.CLOSED.value,)


@dataclass(frozen=True, slots=True)
class VenueOrderSnapshot:
    order_id: str
    venue: str
    instrument_id: str
    state: OrderState
    filled_quantity: Decimal
    average_price: Decimal
    fee: Decimal = Decimal("0")
    venue_order_id: str = ""
    observed_ts_ns: int = 0


@dataclass(frozen=True)
class VenueExecution:
    """One execution (trade) the venue reports for an account order. `execution_id` is the venue's own, so a repeated or overlapping page of executions is counted once."""
    execution_id: str
    order_id: str                       # the client order id
    venue: str
    instrument_id: str
    quantity: Decimal
    price: Decimal
    ts_ns: int
    fee: Decimal = Decimal("0")


@dataclass(frozen=True)
class VenueAccountSnapshot:
    """What one venue's account says after a restart (owner 13 Nov): its orders since the cutoff (open AND closed, so a missed fill and a cancel while down are both visible), its executions since the cutoff,
    and its positions by instrument. Fetched by the live adapter (`account_snapshot(since_ns)`); scripted in tests."""
    venue: str
    orders: tuple[VenueOrderSnapshot, ...]
    executions: tuple[VenueExecution, ...]
    positions: dict[str, Decimal]
    fetched_ts_ns: int = 0


def _plan_json(plan: ParentPlan) -> str:
    return json.dumps(
        asdict(plan), default=json_default, sort_keys=True, separators=(",", ":")
    )


def restore_child(child: dict[str, Any]) -> ChildOrder:
    """A ``ChildOrder`` from its JSON form (plan snapshots, financing journal)."""
    return ChildOrder(
        order_id=child["order_id"],
        parent_id=child["parent_id"],
        opportunity_id=child["opportunity_id"],
        venue=child["venue"],
        instrument_id=child["instrument_id"],
        side=Side(child["side"]),
        quantity=Decimal(child["quantity"]),
        limit_price=Decimal(child["limit_price"]),
        state=OrderState(child["state"]),
        filled_quantity=Decimal(child["filled_quantity"]),
        average_price=Decimal(child["average_price"]),
        fee=Decimal(child["fee"]),
        reject_reason=child.get("reject_reason"),
        state_updates=list(child.get("state_updates", [])),
        order_role=child.get("order_role", "PRIMARY"),
        reduce_only=bool(child.get("reduce_only", False)),
        unwind_attempt=int(child.get("unwind_attempt", 0)),
        order_type=str(child.get("order_type", "LIMIT")),
        time_in_force=str(child.get("time_in_force", "IOC")),
        post_only=bool(child.get("post_only", False)),
        fee_asset=str(child.get("fee_asset", "")),
        fee_quantity=Decimal(str(child.get("fee_quantity", "0"))),
        fee_rate_bps=(
            Decimal(str(child["fee_rate_bps"])) if child.get("fee_rate_bps") is not None else None
        ),
        liquidity=str(child.get("liquidity", "")),
        fee_source=str(child.get("fee_source", "")),
        intent_id=str(child.get("intent_id", "") or ""),                                     # N1 (owner 20 Nov): the amend lineage and its layer intent survive a restart (were dropped)
        replaces_order_id=str(child.get("replaces_order_id", "") or ""),
        amend_to_price=(Decimal(str(child["amend_to_price"])) if child.get("amend_to_price") is not None else None),
    )


def _restore_plan(payload: str) -> ParentPlan:
    row = json.loads(payload)
    opportunity_row = row["opportunity"]
    opportunity = Opportunity(
        opportunity_id=opportunity_row["opportunity_id"],
        strategy_id=opportunity_row["strategy_id"],
        instrument_id=opportunity_row["instrument_id"],
        observed_ts_ns=int(opportunity_row["observed_ts_ns"]),
        buy_venue=opportunity_row["buy_venue"],
        sell_venue=opportunity_row["sell_venue"],
        buy_price=Decimal(opportunity_row["buy_price"]),
        sell_price=Decimal(opportunity_row["sell_price"]),
        quantity=Decimal(opportunity_row["quantity"]),
        gross_edge_bps=Decimal(opportunity_row["gross_edge_bps"]),
        estimated_net_edge_bps=Decimal(opportunity_row["estimated_net_edge_bps"]),
        source_event_ids=tuple(opportunity_row["source_event_ids"]),
        eligibility_fingerprint=opportunity_row.get("eligibility_fingerprint", ""),
    )
    children = [restore_child(child) for child in row["children"]]
    return ParentPlan(
        parent_id=row["parent_id"],
        opportunity=opportunity,
        children=children,
        state=PlanState(row["state"]),
        residual_base=Decimal(row["residual_base"]),
        gross_pnl=Decimal(row["gross_pnl"]),
        fees=Decimal(row["fees"]),
        unwind_cost=Decimal(row["unwind_cost"]),
        net_pnl=Decimal(row["net_pnl"]),
        terminal_outcome=row.get("terminal_outcome", ""),
        transitions=list(row.get("transitions", [])),
        residual_since_ts_ns=(
            int(row["residual_since_ts_ns"])
            if row.get("residual_since_ts_ns") is not None else None
        ),
        unwind_attempts=int(row.get("unwind_attempts", 0)),
        inherited_base=Decimal(str(row.get("inherited_base", "0"))),
    )


class ParentPlanStore:
    """SQLite WAL store for atomic parent snapshots and append-only plan events."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.connection = sqlite3.connect(path)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=FULL")
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS parent_plans (
                parent_id TEXT PRIMARY KEY,
                opportunity_id TEXT NOT NULL UNIQUE,
                state TEXT NOT NULL,
                version INTEGER NOT NULL,
                updated_ts_ns INTEGER NOT NULL,
                snapshot_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS session_stops (
                name TEXT PRIMARY KEY,
                active INTEGER NOT NULL,
                ts_ns INTEGER NOT NULL,
                payload_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS plan_events (
                event_ordinal INTEGER PRIMARY KEY AUTOINCREMENT,
                parent_id TEXT NOT NULL,
                version INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                ts_ns INTEGER NOT NULL,
                payload_json TEXT NOT NULL,
                UNIQUE(parent_id, version)
            );
        """)
        self.connection.commit()
        self._held: list[tuple[ParentPlan, int, str, str]] = []      # 16 Dec (oms.fill_one_save): rows made and not yet written; empty with the switch off
        self._holding = 0
        self._flush_failed = False
        self._held_stops: dict[str, tuple[bool, int, dict[str, Any]]] = {}      # 18 Dec: a stop whose save failed, the last one per name
        self.save_timer: Any = None                                # 31 Dec (F17d; set by a paper or order session only): a context manager around each step to the disk
        self.waiting = False                                       # 18 Dec: the caller knows that saves fail and tries again by calling flush: a save only adds its row meanwhile (one try can block for seconds)

    @contextmanager
    def together(self) -> Iterator[None]:
        """16 Dec (oms.fill_one_save): hold back the rows saved inside this block; `flush` writes them in one step, and the outermost block flushes at its end, after an error too (today those rows are on disk
        by then). When the error is the flush itself, the rows stay held: the next save or flush writes them first, and `flush` comes before every send, so no order leaves ahead of them."""
        self._holding += 1
        try:
            yield
        except BaseException:
            self._holding -= 1
            if not self._holding and not self._flush_failed and not self.waiting:
                self.flush()
            raise
        self._holding -= 1
        if not self._holding and not self.waiting:
            self.flush()

    # 31 Dec (order F17): a file of real bytes beside the store, made at the start of a paper or order session and given back when a save finds the disk full, so that open fills can still be hedged and saved
    @property
    def reserve_path(self) -> Path:
        return self.path.with_name(self.path.name + ".reserve")

    def make_reserve(self, megabytes: float) -> bool:
        """False when the disk has no room for it. One left by a killed session is used again."""
        size = int(megabytes * 1e6)
        try:
            if self.reserve_path.exists() and self.reserve_path.stat().st_size == size:
                return True
            with self.reserve_path.open("wb") as handle:
                for at in range(0, size, 1 << 20):
                    handle.write(os.urandom(min(1 << 20, size - at)))      # not zeros: some file systems store those as a hole or compressed
                handle.flush()
                os.fsync(handle.fileno())
            return True
        except OSError:
            self.free_reserve()
            return False

    def free_reserve(self) -> bool:
        """Give the space back. False: there was none."""
        try:
            self.reserve_path.unlink()
            return True
        except OSError:
            return False

    def free_bytes(self) -> int:
        """Free space on the volume this store is on."""
        return shutil.disk_usage(self.path.parent).free

    @property
    def holding(self) -> bool:
        return self._holding > 0

    def flush(self) -> None:
        """Write every held row in one database step (nothing held: nothing done). A failed step changes nothing in the database and keeps the rows."""
        if self._held:
            self._flush_failed = True
            self._write(self._held)
            self._held, self._flush_failed = [], False
        for name, (active, ts_ns, payload) in list(self._held_stops.items()):
            self.save_stop(name, active, ts_ns, payload)

    def save(
        self,
        plan: ParentPlan,
        ts_ns: int,
        event_type: str,
        **payload: Any,
    ) -> int:
        """One event of a plan and the plan's text. Returns the plan's version, or 0 for a row that is held back (its version is given when it is written)."""
        payload_json = json.dumps(
            payload, default=json_default, sort_keys=True, separators=(",", ":")
        )                                                             # fixed here, also for a held row: the payload can carry live objects
        row = (plan, ts_ns, event_type, payload_json)
        if self._holding or self._held:
            self._held.append(row)
            if not self._holding and not self.waiting:
                self.flush()                                          # rows a failed flush left behind go first
            return 0
        try:
            return self._write([row])
        except sqlite3.Error:                                         # 18 Dec: the row is kept and goes first, as after a failed flush
            self._held.append(row)
            self._flush_failed = True
            raise

    def _write(self, rows: list[tuple[ParentPlan, int, str, str]]) -> int:
        """The rows, in order, and each plan's text once, in one database step."""
        last = {plan.parent_id: (plan, ts_ns) for plan, ts_ns, _, _ in rows}
        snapshots = {parent_id: _plan_json(plan) for parent_id, (plan, _) in last.items()}
        version = 0
        with self.save_timer("order journal") if self.save_timer is not None else nullcontext(), self.connection:
            versions = {}
            for parent_id in last:
                current = self.connection.execute(
                    "SELECT version FROM parent_plans WHERE parent_id = ?",
                    (parent_id,),
                ).fetchone()
                versions[parent_id] = int(current[0]) if current else 0
            for plan, ts_ns, event_type, payload_json in rows:
                version = versions[plan.parent_id] = versions[plan.parent_id] + 1
                self.connection.execute("""
                    INSERT INTO plan_events(
                        parent_id, version, event_type, ts_ns, payload_json
                    ) VALUES (?, ?, ?, ?, ?)
                """, (plan.parent_id, version, event_type, ts_ns, payload_json))
            self.connection.executemany("""
                INSERT INTO parent_plans(
                    parent_id, opportunity_id, state, version, updated_ts_ns,
                    snapshot_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(parent_id) DO UPDATE SET
                    state=excluded.state,
                    version=excluded.version,
                    updated_ts_ns=excluded.updated_ts_ns,
                    snapshot_json=excluded.snapshot_json
            """, [(
                parent_id,
                plan.opportunity.opportunity_id,
                plan.state.value,
                versions[parent_id],
                ts_ns,
                snapshots[parent_id],
            ) for parent_id, (plan, ts_ns) in last.items()])
        return version

    def get(self, parent_id: str) -> ParentPlan | None:
        self.flush()
        row = self.connection.execute(
            "SELECT snapshot_json FROM parent_plans WHERE parent_id = ?",
            (parent_id,),
        ).fetchone()
        return _restore_plan(row[0]) if row else None

    def load_nonterminal(self) -> dict[str, ParentPlan]:
        self.flush()
        placeholders = ",".join("?" for _ in TERMINAL_PLAN_STATES)
        rows = self.connection.execute(f"""
            SELECT parent_id, snapshot_json
            FROM parent_plans
            WHERE state NOT IN ({placeholders})
            ORDER BY parent_id
        """, TERMINAL_PLAN_STATES).fetchall()
        return {parent_id: _restore_plan(snapshot) for parent_id, snapshot in rows}

    def load_all(self) -> dict[str, ParentPlan]:
        """Load the latest durable snapshot for complete account reconstruction."""
        self.flush()
        rows = self.connection.execute("""
            SELECT parent_id, snapshot_json
            FROM parent_plans
            ORDER BY parent_id
        """).fetchall()
        return {parent_id: _restore_plan(snapshot) for parent_id, snapshot in rows}

    def events(self, parent_id: str) -> list[dict[str, Any]]:
        self.flush()
        rows = self.connection.execute("""
            SELECT version, event_type, ts_ns, payload_json
            FROM plan_events WHERE parent_id = ? ORDER BY version
        """, (parent_id,)).fetchall()
        return [
            {
                "version": version,
                "event_type": event_type,
                "ts_ns": ts_ns,
                "payload": json.loads(payload),
            }
            for version, event_type, ts_ns, payload in rows
        ]

    def save_stop(self, name: str, active: bool, ts_ns: int, payload: dict[str, Any]) -> None:
        """P10 fix 3 (owner 3 Dec, persist_stops): the latest state of a session-level stop (kill_switch, breaker), one row per name. 18 Dec: one that fails is kept for the next flush."""
        payload_json = json.dumps(payload, default=json_default, sort_keys=True)
        self._held_stops[name] = (active, ts_ns, payload)
        with self.connection:
            self.connection.execute("INSERT INTO session_stops(name, active, ts_ns, payload_json) VALUES (?, ?, ?, ?) ON CONFLICT(name) DO UPDATE SET "
                                    "active=excluded.active, ts_ns=excluded.ts_ns, payload_json=excluded.payload_json",
                                    (name, int(bool(active)), int(ts_ns), payload_json))
        del self._held_stops[name]

    def load_stops(self) -> dict[str, dict[str, Any]]:
        rows = self.connection.execute("SELECT name, active, ts_ns, payload_json FROM session_stops").fetchall()
        return {name: {"active": bool(active), "ts_ns": int(ts), "payload": json.loads(payload)} for name, active, ts, payload in rows}

    def stats_snapshot(self) -> dict[str, int | str]:
        self.flush()
        total = self.connection.execute(
            "SELECT COUNT(*) FROM parent_plans"
        ).fetchone()[0]
        placeholders = ",".join("?" for _ in TERMINAL_PLAN_STATES)
        active = self.connection.execute(f"""
            SELECT COUNT(*) FROM parent_plans WHERE state NOT IN ({placeholders})
        """, TERMINAL_PLAN_STATES).fetchone()[0]
        events = self.connection.execute(
            "SELECT COUNT(*) FROM plan_events"
        ).fetchone()[0]
        return {
            "schema_version": PLAN_STORE_SCHEMA_VERSION,
            "plans": int(total),
            "nonterminal_plans": int(active),
            "plan_events": int(events),
        }

    def close(self) -> None:
        try:
            self.flush()
        finally:
            self.connection.close()
