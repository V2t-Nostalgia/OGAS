"""SQLite persistence and crash-safe claims for the Agent Harness."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from iag.harness.calendar import GameDate
from iag.harness.contracts import (
    APPLICATION_BY_ROLE,
    AgentRole,
    Correction,
    IntentState,
    PlanNodeState,
    StructuredPlan,
    SubmissionReceipt,
)


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


# A concurrent desktop reader can see the new SQLite file before its intents table exists.
_SCHEMA_LOCK = threading.Lock()


class HarnessStoreError(RuntimeError):
    """Durable state could not be read or transitioned safely."""


class HarnessStore:
    """One isolated SQLite database shared safely by empire workers."""

    def __init__(self, path: str | Path, *, read_only=False) -> None:
        self.path = Path(path).resolve()
        self._reader = threading.local()
        self._read_only = read_only
        if read_only:
            return  # Only read_snapshot() may open this file. No creation or migration.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _SCHEMA_LOCK:
            self._initialize()

    @contextmanager
    def connect(self, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        snapshot = getattr(self._reader, "connection", None)
        if snapshot is not None:
            if immediate:
                raise HarnessStoreError("Cannot write during a read-only inspection")
            yield snapshot
            return
        if self._read_only:
            raise HarnessStoreError("Inspection requires a read-only snapshot")
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA busy_timeout = 30000")
            connection.execute("PRAGMA foreign_keys = ON")
            if immediate:
                connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @contextmanager
    def read_snapshot(self):
        """Inspect one committed WAL snapshot without waiting for model work."""
        if getattr(self._reader, "connection", None) is not None:
            raise HarnessStoreError("Nested inspection is not supported")
        connection = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=30)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA query_only = ON")
            connection.execute("BEGIN")
            self._reader.connection = connection
            yield
        finally:
            self._reader.connection = None
            connection.close()

    def _initialize(self) -> None:
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS empires (
                    session_id TEXT NOT NULL,
                    country_id TEXT NOT NULL,
                    directive TEXT NOT NULL DEFAULT '',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (session_id, country_id)
                );

                CREATE TABLE IF NOT EXISTS harness_state (
                    session_id TEXT NOT NULL,
                    country_id TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (session_id, country_id, key)
                );

                CREATE TABLE IF NOT EXISTS baselines (
                    session_id TEXT NOT NULL,
                    country_id TEXT NOT NULL,
                    world_id TEXT NOT NULL,
                    session_epoch TEXT NOT NULL,
                    rules_revision TEXT NOT NULL,
                    source_revision INTEGER NOT NULL,
                    game_date TEXT NOT NULL,
                    snapshot_id TEXT NOT NULL DEFAULT '',
                    state_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (session_id, country_id)
                );

                CREATE TABLE IF NOT EXISTS current_plans (
                    session_id TEXT NOT NULL,
                    country_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    plan_id TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    plan_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (session_id, country_id, role)
                );

                CREATE TABLE IF NOT EXISTS schedule (
                    schedule_key TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    country_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    plan_id TEXT NOT NULL,
                    node_id TEXT NOT NULL,
                    due_date TEXT NOT NULL,
                    priority INTEGER NOT NULL,
                    depends_json TEXT NOT NULL,
                    action_json TEXT NOT NULL,
                    state TEXT NOT NULL,
                    attempt_id TEXT,
                    intent_id TEXT,
                    updated_at TEXT NOT NULL,
                    UNIQUE (session_id, country_id, plan_id, node_id)
                );

                CREATE INDEX IF NOT EXISTS schedule_due
                    ON schedule(session_id, country_id, state, due_date);

                CREATE TABLE IF NOT EXISTS intents (
                    intent_id TEXT PRIMARY KEY,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    session_id TEXT NOT NULL,
                    country_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    plan_id TEXT NOT NULL,
                    node_id TEXT NOT NULL,
                    state TEXT NOT NULL,
                    request_json TEXT NOT NULL,
                    receipt_json TEXT,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS intents_pending
                    ON intents(session_id, country_id, state);

                CREATE TABLE IF NOT EXISTS corrections (
                    correction_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    country_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    plan_id TEXT NOT NULL,
                    node_id TEXT NOT NULL,
                    observed TEXT NOT NULL,
                    expected TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS corrections_pending
                    ON corrections(session_id, country_id, status, created_at);

                CREATE TABLE IF NOT EXISTS events (
                    event_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    country_id TEXT NOT NULL,
                    event_chain_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    requires_leader INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (session_id, country_id, event_id)
                );

                CREATE TABLE IF NOT EXISTS leader_event_chains (
                    session_id TEXT NOT NULL,
                    country_id TEXT NOT NULL,
                    event_chain_id TEXT NOT NULL,
                    first_event_id TEXT NOT NULL,
                    woken_at TEXT NOT NULL,
                    PRIMARY KEY (session_id, country_id, event_chain_id)
                );

                CREATE TABLE IF NOT EXISTS audit (
                    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    country_id TEXT NOT NULL,
                    event TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    @staticmethod
    def _loads(value: str | None, fallback: Any = None) -> Any:
        if value is None:
            return fallback
        return json.loads(value)

    def register_empire(
        self,
        session_id: str,
        country_id: str,
        *,
        directive: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        with self.connect(immediate=True) as connection:
            connection.execute(
                """
                INSERT INTO empires (
                    session_id, country_id, directive, metadata_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, country_id) DO UPDATE SET
                    directive = excluded.directive,
                    metadata_json = excluded.metadata_json,
                    updated_at = excluded.updated_at
                """,
                (
                    session_id,
                    country_id,
                    str(directive),
                    compact_json(metadata or {}),
                    now,
                    now,
                ),
            )
        self.audit(session_id, country_id, "empire_registered", {"directive": directive})
        return self.empire(session_id, country_id) or {}

    def empire(self, session_id: str, country_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT session_id, country_id, directive, metadata_json,
                       created_at, updated_at
                FROM empires WHERE session_id = ? AND country_id = ?
                """,
                (session_id, country_id),
            ).fetchone()
        if row is None:
            return None
        return {
            "session_id": row["session_id"],
            "country_id": row["country_id"],
            "directive": row["directive"],
            "metadata": self._loads(row["metadata_json"], {}),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def configure_empire(
        self,
        session_id: str,
        country_id: str,
        *,
        directive: str | None = None,
        metadata_patch: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        current = self.empire(session_id, country_id)
        if current is None:
            return self.register_empire(
                session_id,
                country_id,
                directive=directive or "",
                metadata=metadata_patch or {},
            )
        metadata = dict(current["metadata"])
        metadata.update(metadata_patch or {})
        return self.register_empire(
            session_id,
            country_id,
            directive=current["directive"] if directive is None else directive,
            metadata=metadata,
        )

    def set_state(self, session_id: str, country_id: str, key: str, value: Any) -> None:
        with self.connect(immediate=True) as connection:
            connection.execute(
                """
                INSERT INTO harness_state(
                    session_id, country_id, key, value_json, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(session_id, country_id, key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (session_id, country_id, key, compact_json(value), utc_now()),
            )

    def get_state(self, session_id: str, country_id: str, key: str, default: Any = None) -> Any:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT value_json FROM harness_state
                WHERE session_id = ? AND country_id = ? AND key = ?
                """,
                (session_id, country_id, key),
            ).fetchone()
        return default if row is None else self._loads(row["value_json"])

    def consume_expert_consultation(self, session_id, country_id, expected):
        """Atomically burn a cycle-scoped leader grant before any expert inference."""
        key = "expert_consultation.v1"
        with self.connect(immediate=True) as connection:
            row = connection.execute(
                "SELECT value_json FROM harness_state WHERE session_id=? AND country_id=? AND key=?",
                (session_id, country_id, key),
            ).fetchone()
            value = self._loads(row[0]) if row else {}
            count = value.get("count")
            if (value.get("status") != "authorized" or value.get("author") != "supreme"
                    or any(value.get(k) != v for k, v in expected.items())
                    or type(count) is not int or not 0 <= count <= 2):
                return 0
            value.update(status="consumed", consumed_at=utc_now())
            connection.execute(
                "UPDATE harness_state SET value_json=?, updated_at=? WHERE session_id=? AND country_id=? AND key=?",
                (compact_json(value), utc_now(), session_id, country_id, key),
            )
            return count

    def save_baseline(self, baseline: dict[str, Any]) -> None:
        with self.connect(immediate=True) as connection:
            connection.execute(
                """
                INSERT INTO baselines (
                    session_id, country_id, world_id, session_epoch,
                    rules_revision, source_revision, game_date, snapshot_id,
                    state_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, country_id) DO UPDATE SET
                    world_id = excluded.world_id,
                    session_epoch = excluded.session_epoch,
                    rules_revision = excluded.rules_revision,
                    source_revision = excluded.source_revision,
                    game_date = excluded.game_date,
                    snapshot_id = excluded.snapshot_id,
                    state_json = excluded.state_json,
                    updated_at = excluded.updated_at
                """,
                (
                    baseline["session_id"],
                    baseline["country_id"],
                    baseline["world_id"],
                    baseline["session_epoch"],
                    baseline["rules_revision"],
                    int(baseline["source_revision"]),
                    baseline["game_date"],
                    baseline.get("snapshot_id", ""),
                    compact_json(baseline["state"]),
                    utc_now(),
                ),
            )

    def baseline(self, session_id: str, country_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM baselines WHERE session_id = ? AND country_id = ?
                """,
                (session_id, country_id),
            ).fetchone()
        if row is None:
            return None
        return {
            "session_id": row["session_id"],
            "country_id": row["country_id"],
            "world_id": row["world_id"],
            "session_epoch": row["session_epoch"],
            "rules_revision": row["rules_revision"],
            "source_revision": int(row["source_revision"]),
            "game_date": row["game_date"],
            "snapshot_id": row["snapshot_id"],
            "state": self._loads(row["state_json"], {}),
            "updated_at": row["updated_at"],
        }

    def replace_plan(
        self,
        session_id: str,
        country_id: str,
        plan: StructuredPlan,
        *,
        current_date: GameDate,
        advisory: bool = False,
        append_tasks: bool = False,
        preserve_current: bool = False,
    ) -> None:
        """Persist a plan and, unless advisory, its due rows atomically."""
        now = utc_now()
        with self.connect(immediate=True) as connection:
            if not append_tasks:
                connection.execute(
                    """
                    UPDATE schedule SET state = ?, updated_at = ?
                    WHERE session_id = ? AND country_id = ? AND role = ?
                      AND state = ?
                      AND json_extract(action_json, '$.arguments.automatic_research_refill') IS NULL
                    """,
                    (
                        PlanNodeState.CANCELLED.value,
                        now,
                        session_id,
                        country_id,
                        plan.role.value,
                        PlanNodeState.PLANNED.value,
                    ),
                )
            if not preserve_current:
                connection.execute(
                    """
                    INSERT INTO current_plans (
                        session_id, country_id, role, plan_id, status,
                        plan_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session_id, country_id, role) DO UPDATE SET
                        plan_id = excluded.plan_id,
                        status = excluded.status,
                        plan_json = excluded.plan_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        session_id,
                        country_id,
                        plan.role.value,
                        plan.plan_id,
                        "advisory" if advisory else "active",
                        compact_json(plan.model_dump(mode="json")),
                        now,
                    ),
                )
            from iag.harness.calendar import DueSpec

            existing = set()
            if append_tasks:
                existing = {row[0] for row in connection.execute(
                    "SELECT node_id FROM schedule WHERE session_id = ? AND country_id = ? AND plan_id = ?",
                    (session_id, country_id, plan.plan_id),
                )}
            for task in (() if advisory else plan.tasks):
                if task.node_id in existing or task.state == PlanNodeState.UNGROUNDED:
                    continue
                due = DueSpec.parse(task.due).resolve(current_date)
                schedule_key = (
                    f"{session_id}:{country_id}:{plan.plan_id}:{task.node_id}"
                )
                connection.execute(
                    """
                    INSERT INTO schedule (
                        schedule_key, session_id, country_id, role, plan_id,
                        node_id, due_date, priority, depends_json, action_json,
                        state, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session_id, country_id, plan_id, node_id) DO UPDATE SET
                        due_date = excluded.due_date,
                        priority = excluded.priority,
                        depends_json = excluded.depends_json,
                        action_json = excluded.action_json,
                        state = CASE
                            WHEN schedule.state IN ('accepted', 'verified', 'consumed', 'uncertain')
                            THEN schedule.state ELSE excluded.state END,
                        updated_at = excluded.updated_at
                    """,
                    (
                        schedule_key,
                        session_id,
                        country_id,
                        plan.role.value,
                        plan.plan_id,
                        task.node_id,
                        str(due),
                        task.action.priority,
                        compact_json(task.depends_on),
                        compact_json(task.action.model_dump(mode="json")),
                        PlanNodeState.PLANNED.value,
                        now,
                    ),
                )
        self.audit(
            session_id,
            country_id,
            "plan_persisted",
            {"plan_id": plan.plan_id, "role": plan.role.value, "revision": plan.revision},
        )

    def invalidate_advisory_plans(self, session_id: str, country_id: str) -> None:
        with self.connect(immediate=True) as connection:
            connection.execute(
                "UPDATE current_plans SET status = 'stale', updated_at = ? "
                "WHERE session_id = ? AND country_id = ? AND status = 'advisory'",
                (utc_now(), session_id, country_id),
            )

    def current_plans(self, session_id: str, country_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT role, plan_id, status, plan_json, updated_at
                FROM current_plans WHERE session_id = ? AND country_id = ?
                ORDER BY role
                """,
                (session_id, country_id),
            ).fetchall()
        return [
            {
                "role": row["role"],
                "plan_id": row["plan_id"],
                "status": row["status"],
                "plan": self._loads(row["plan_json"], {}),
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    def schedule(self, session_id: str, country_id: str, *, refill_plan_id=None) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT s.* FROM schedule s
                LEFT JOIN current_plans p ON p.session_id = s.session_id
                  AND p.country_id = s.country_id AND p.role = s.role
                  AND p.plan_id = s.plan_id AND p.status = 'active'
                WHERE s.session_id = ? AND s.country_id = ?
                  AND ((? IS NULL AND p.plan_id IS NOT NULL) OR
                       (s.plan_id = ? AND json_extract(s.action_json, '$.arguments.automatic_research_refill') = 1))
                ORDER BY s.due_date, s.priority DESC, s.node_id
                """,
                (session_id, country_id, refill_plan_id, refill_plan_id),
            ).fetchall()
        return [self._schedule_row(row) for row in rows]

    @staticmethod
    def _schedule_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "schedule_key": row["schedule_key"],
            "session_id": row["session_id"],
            "country_id": row["country_id"],
            "role": row["role"],
            "plan_id": row["plan_id"],
            "node_id": row["node_id"],
            "due_date": row["due_date"],
            "priority": int(row["priority"]),
            "depends_on": json.loads(row["depends_json"]),
            "action": json.loads(row["action_json"]),
            "state": row["state"],
            "attempt_id": row["attempt_id"],
            "intent_id": row["intent_id"],
            "updated_at": row["updated_at"],
        }

    def next_due_task(
        self,
        session_id: str,
        country_id: str,
        current_date: GameDate,
    ) -> dict[str, Any] | None:
        candidates = self.due_tasks(session_id, country_id, current_date)
        return candidates[0] if candidates else None

    def due_tasks(
        self,
        session_id: str,
        country_id: str,
        current_date: GameDate,
        *,
        refill_plan_id=None,
    ) -> list[dict[str, Any]]:
        rows = self.schedule(session_id, country_id, refill_plan_id=refill_plan_id)
        by_plan = {(row["plan_id"], row["node_id"]): row for row in rows}
        due: list[dict[str, Any]] = []
        for row in rows:
            if row["state"] != PlanNodeState.PLANNED.value:
                continue
            if row["due_date"] > str(current_date):
                continue
            if any(
                not self._dependency_complete(by_plan.get((row["plan_id"], dependency), {}))
                for dependency in row["depends_on"]
            ):
                continue
            due.append(row)
        return due

    @staticmethod
    def _dependency_complete(row: dict[str, Any]) -> bool:
        # A movement reservation/dispatch cannot satisfy a rendezvous dependency.
        if row.get('action', {}).get('action_type') in {'move_fleet', 'native_queue_fleet_order_command'}:
            return row.get('state') == PlanNodeState.VERIFIED.value
        # A consumed command closes its request; dependents proceed on the
        # consumption fact, never on an effect claim, exactly as with acceptance.
        return row.get('state') in {PlanNodeState.ACCEPTED.value, PlanNodeState.VERIFIED.value,
                                    PlanNodeState.CONSUMED.value}

    @staticmethod
    def idempotency_key(
        session_id: str,
        country_id: str,
        plan_id: str,
        node_id: str,
    ) -> str:
        raw = f"{session_id}\0{country_id}\0{plan_id}\0{node_id}"
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        return f"harness:{digest[:40]}"

    def claim_next_task(
        self,
        session_id: str,
        country_id: str,
        current_date: GameDate,
    ) -> dict[str, Any] | None:
        candidates = self.due_tasks(session_id, country_id, current_date)
        if not candidates:
            return None
        return self.claim_task(
            session_id,
            country_id,
            candidates[0]["schedule_key"],
            current_date,
        )

    def claim_task(
        self,
        session_id: str,
        country_id: str,
        schedule_key: str,
        current_date: GameDate,
        *,
        refill_plan_id=None,
    ) -> dict[str, Any] | None:
        """Atomically claim exactly one preflighted due node and persist its intent."""
        with self.connect(immediate=True) as connection:
            selected = connection.execute(
                """
                SELECT s.* FROM schedule s
                LEFT JOIN current_plans p ON p.session_id = s.session_id
                  AND p.country_id = s.country_id AND p.role = s.role
                  AND p.plan_id = s.plan_id AND p.status = 'active'
                WHERE s.session_id = ? AND s.country_id = ?
                  AND s.schedule_key = ? AND s.state = ?
                  AND ((? IS NULL AND p.plan_id IS NOT NULL) OR
                       (s.plan_id = ? AND json_extract(s.action_json, '$.arguments.automatic_research_refill') = 1))
                """,
                (
                    session_id,
                    country_id,
                    schedule_key,
                    PlanNodeState.PLANNED.value,
                    refill_plan_id,
                    refill_plan_id,
                ),
            ).fetchone()
            if selected is None or selected["due_date"] > str(current_date):
                return None
            all_rows = connection.execute(
                """
                SELECT plan_id, node_id, state, action_json FROM schedule
                WHERE session_id = ? AND country_id = ?
                """,
                (session_id, country_id),
            ).fetchall()
            states = {(row["plan_id"], row["node_id"]): {
                'state': row['state'], 'action': json.loads(row['action_json'])} for row in all_rows}
            dependencies = json.loads(selected["depends_json"])
            if any(
                not self._dependency_complete(states.get((selected["plan_id"], dependency), {}))
                for dependency in dependencies
            ):
                return None

            now = utc_now()
            idempotency_key = self.idempotency_key(
                session_id,
                country_id,
                selected["plan_id"],
                selected["node_id"],
            )
            action = json.loads(selected["action_json"])
            existing_intent = connection.execute(
                """
                SELECT intent_id, state FROM intents
                WHERE idempotency_key = ?
                """,
                (idempotency_key,),
            ).fetchone()
            if existing_intent is not None and existing_intent["state"] != IntentState.DEFERRED.value:
                raise HarnessStoreError(
                    "An intent already exists in a non-deferred state for this task"
                )
            attempt_id = uuid.uuid4().hex
            intent_id = (
                existing_intent["intent_id"]
                if existing_intent is not None
                else uuid.uuid4().hex
            )
            request = {
                "intent_id": intent_id,
                "idempotency_key": idempotency_key,
                "session_id": session_id,
                "country_id": country_id,
                "application_id": (
                    action.get("application_id")
                    or APPLICATION_BY_ROLE[AgentRole(selected["role"])]
                ),
                "role": selected["role"],
                "plan_id": selected["plan_id"],
                "node_id": selected["node_id"],
                "action_type": action["action_type"],
                "target_id": action.get("target_id", ""),
                "arguments": action.get("arguments", {}),
                "priority": int(action.get("priority", 50)),
            }
            connection.execute(
                """
                UPDATE schedule
                SET state = ?, attempt_id = ?, intent_id = ?, updated_at = ?
                WHERE schedule_key = ? AND state = ?
                """,
                (
                    PlanNodeState.CLAIMED.value,
                    attempt_id,
                    intent_id,
                    now,
                    selected["schedule_key"],
                    PlanNodeState.PLANNED.value,
                ),
            )
            if existing_intent is None:
                connection.execute(
                    """
                    INSERT INTO intents (
                        intent_id, idempotency_key, session_id, country_id, role,
                        plan_id, node_id, state, request_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        intent_id,
                        idempotency_key,
                        session_id,
                        country_id,
                        selected["role"],
                        selected["plan_id"],
                        selected["node_id"],
                        IntentState.SUBMITTING.value,
                        compact_json(request),
                        now,
                        now,
                    ),
                )
            else:
                connection.execute(
                    """
                    UPDATE intents
                    SET state = ?, request_json = ?, error = NULL, updated_at = ?
                    WHERE intent_id = ?
                    """,
                    (
                        IntentState.SUBMITTING.value,
                        compact_json(request),
                        now,
                        intent_id,
                    ),
                )
        self.audit(
            session_id,
            country_id,
            "intent_claimed",
            {"intent_id": intent_id, "idempotency_key": idempotency_key, "request": request},
        )
        return {
            "attempt_id": attempt_id,
            "intent_id": intent_id,
            "request": request,
            "schedule": self._schedule_row(selected),
        }

    def defer_claim(self, request: dict[str, Any], reason: str) -> None:
        """Release a definitely rejected claim so a gated write can resume."""
        now = utc_now()
        with self.connect(immediate=True) as connection:
            connection.execute(
                "UPDATE intents SET state = ?, error = ?, updated_at = ? WHERE intent_id = ?",
                (
                    IntentState.DEFERRED.value,
                    reason[:4_000],
                    now,
                    request["intent_id"],
                ),
            )
            connection.execute(
                """
                UPDATE schedule
                SET state = ?, attempt_id = NULL, intent_id = NULL, updated_at = ?
                WHERE session_id = ? AND country_id = ? AND plan_id = ? AND node_id = ?
                """,
                (
                    PlanNodeState.PLANNED.value,
                    now,
                    request["session_id"],
                    request["country_id"],
                    request["plan_id"],
                    request["node_id"],
                ),
            )
            self._set_plan_task_state(
                connection,
                request["session_id"],
                request["country_id"],
                request["role"],
                request["plan_id"],
                request["node_id"],
                PlanNodeState.PLANNED,
            )
        self.audit(
            request["session_id"],
            request["country_id"],
            "intent_deferred",
            {"intent_id": request["intent_id"], "reason": reason},
        )

    def _set_plan_task_state(
        self,
        connection: sqlite3.Connection,
        session_id: str,
        country_id: str,
        role: str,
        plan_id: str,
        node_id: str,
        state: PlanNodeState,
        **details: Any,
    ) -> None:
        row = connection.execute(
            """
            SELECT plan_json FROM current_plans
            WHERE session_id = ? AND country_id = ? AND role = ? AND plan_id = ?
            """,
            (session_id, country_id, role, plan_id),
        ).fetchone()
        if row is None:
            return
        document = json.loads(row["plan_json"])
        for task in document.get("tasks", []):
            if task.get("node_id") != node_id:
                continue
            task["state"] = state.value
            task.update({key: value for key, value in details.items() if value is not None})
            break
        connection.execute(
            """
            UPDATE current_plans SET plan_json = ?, updated_at = ?
            WHERE session_id = ? AND country_id = ? AND role = ? AND plan_id = ?
            """,
            (
                compact_json(document),
                utc_now(),
                session_id,
                country_id,
                role,
                plan_id,
            ),
        )

    def finish_accepted(
        self,
        request: dict[str, Any],
        receipt: SubmissionReceipt,
    ) -> dict[str, Any]:
        now = utc_now()
        accepted = bool(receipt.accepted) and not receipt.error
        verified = accepted and bool(receipt.verified)
        intent_state = (
            IntentState.VERIFIED if verified else IntentState.ACCEPTED if accepted else IntentState.REJECTED
        )
        task_state = (
            PlanNodeState.VERIFIED
            if verified
            else PlanNodeState.ACCEPTED
            if accepted
            else PlanNodeState.FAILED
        )
        with self.connect(immediate=True) as connection:
            connection.execute(
                """
                UPDATE intents SET state = ?, receipt_json = ?, error = ?, updated_at = ?
                WHERE intent_id = ?
                """,
                (
                    intent_state.value,
                    compact_json(receipt.model_dump(mode="json")),
                    receipt.error,
                    now,
                    request["intent_id"],
                ),
            )
            connection.execute(
                """
                UPDATE schedule SET state = ?, updated_at = ?
                WHERE session_id = ? AND country_id = ? AND plan_id = ? AND node_id = ?
                """,
                (
                    task_state.value,
                    now,
                    request["session_id"],
                    request["country_id"],
                    request["plan_id"],
                    request["node_id"],
                ),
            )
            self._set_plan_task_state(
                connection,
                request["session_id"],
                request["country_id"],
                request["role"],
                request["plan_id"],
                request["node_id"],
                task_state,
                accepted_at=now if accepted else None,
                verified_at=now if verified else None,
                failure=receipt.error,
            )
        if not accepted:
            self.add_correction(
                request["session_id"],
                request["country_id"],
                AgentRole(request["role"]),
                request["plan_id"],
                request["node_id"],
                observed="broker_explicitly_rejected",
                expected=request["action_type"],
                evidence={"error": receipt.error, **receipt.evidence},
            )
        self.audit(
            request["session_id"],
            request["country_id"],
            "submission_finished",
            {
                "intent_id": request["intent_id"],
                "accepted": accepted,
                "verified": verified,
                "error": receipt.error,
            },
        )
        return {
            "intent_id": request["intent_id"],
            "accepted": accepted,
            "verified": verified,
            "state": task_state.value,
            "error": receipt.error,
        }

    def mark_uncertain(self, request: dict[str, Any], error: str) -> None:
        now = utc_now()
        with self.connect(immediate=True) as connection:
            connection.execute(
                "UPDATE intents SET state = ?, error = ?, updated_at = ? WHERE intent_id = ?",
                (IntentState.UNCERTAIN.value, error[:4_000], now, request["intent_id"]),
            )
            connection.execute(
                """
                UPDATE schedule SET state = ?, updated_at = ?
                WHERE session_id = ? AND country_id = ? AND plan_id = ? AND node_id = ?
                """,
                (
                    PlanNodeState.UNCERTAIN.value,
                    now,
                    request["session_id"],
                    request["country_id"],
                    request["plan_id"],
                    request["node_id"],
                ),
            )
            self._set_plan_task_state(
                connection,
                request["session_id"],
                request["country_id"],
                request["role"],
                request["plan_id"],
                request["node_id"],
                PlanNodeState.UNCERTAIN,
                failure=error,
            )
        self.add_correction(
            request["session_id"],
            request["country_id"],
            AgentRole(request["role"]),
            request["plan_id"],
            request["node_id"],
            observed="submission_outcome_unknown",
            expected=request["action_type"],
            evidence={"error": error},
        )

    def recover_inflight(self) -> list[dict[str, Any]]:
        """Mark interrupted callback work uncertain; never re-submit it."""
        recovered: list[dict[str, Any]] = []
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT request_json FROM intents
                WHERE state IN (?, ?)
                """,
                (IntentState.PREPARED.value, IntentState.SUBMITTING.value),
            ).fetchall()
        for row in rows:
            request = json.loads(row["request_json"])
            self.mark_uncertain(
                request,
                "service interrupted after durable claim; intent not replayed",
            )
            recovered.append(request)
        return recovered

    def uncertain_submissions(self, session_id: str, country_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT request_json FROM intents WHERE session_id=? AND country_id=? AND state=? ORDER BY created_at",
                (session_id, country_id, IntentState.UNCERTAIN.value),
            ).fetchall()
        return [json.loads(row["request_json"]) for row in rows]

    def pending_verification(self, session_id: str, country_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT request_json, receipt_json, created_at
                FROM intents WHERE session_id = ? AND country_id = ? AND state = ?
                ORDER BY created_at
                """,
                (session_id, country_id, IntentState.ACCEPTED.value),
            ).fetchall()
        return [
            {
                "request": json.loads(row["request_json"]),
                "receipt": json.loads(row["receipt_json"] or "{}"),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def record_verification(
        self,
        intent_id: str,
        *,
        verified: bool,
        evidence: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        with self.connect(immediate=True) as connection:
            row = connection.execute(
                "SELECT request_json, state FROM intents WHERE intent_id = ?",
                (intent_id,),
            ).fetchone()
            if row is None:
                raise HarnessStoreError(f"Unknown intent: {intent_id}")
            if row["state"] != IntentState.ACCEPTED.value:
                raise HarnessStoreError(
                    f"Intent {intent_id} is {row['state']}, not waiting for verification"
                )
            request = json.loads(row["request_json"])
            now = utc_now()
            task_state = PlanNodeState.VERIFIED if verified else PlanNodeState.CORRECTION_REQUIRED
            connection.execute(
                """
                UPDATE intents SET state = ?, error = ?, updated_at = ?
                WHERE intent_id = ?
                """,
                (
                    IntentState.VERIFIED.value if verified else IntentState.FAILED.value,
                    error,
                    now,
                    intent_id,
                ),
            )
            connection.execute(
                """
                UPDATE schedule SET state = ?, updated_at = ?
                WHERE session_id = ? AND country_id = ? AND plan_id = ? AND node_id = ?
                """,
                (
                    task_state.value,
                    now,
                    request["session_id"],
                    request["country_id"],
                    request["plan_id"],
                    request["node_id"],
                ),
            )
            self._set_plan_task_state(
                connection,
                request["session_id"],
                request["country_id"],
                request["role"],
                request["plan_id"],
                request["node_id"],
                task_state,
                verified_at=now if verified else None,
                failure=error,
            )
        if not verified:
            self.add_correction(
                request["session_id"],
                request["country_id"],
                AgentRole(request["role"]),
                request["plan_id"],
                request["node_id"],
                observed="accepted_but_postcondition_failed",
                expected=request["action_type"],
                evidence={"error": error, **(evidence or {})},
            )
        self.audit(
            request["session_id"],
            request["country_id"],
            "verification_recorded",
            {"intent_id": intent_id, "role": request['role'], "verified": verified,
             "error": error, "evidence": evidence or {}},
        )
        return {"intent_id": intent_id, "verified": verified, "state": task_state.value}

    def record_consumption(
        self,
        intent_id: str,
        *,
        evidence: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Close an accepted intent whose save shows command consumption only.

        Consumption is terminal for this request: the intent is neither verified
        nor failed, no correction is opened, and the original reservation,
        selected offer handle and evidence stay untouched in the receipt.
        """
        with self.connect(immediate=True) as connection:
            row = connection.execute(
                "SELECT request_json, state FROM intents WHERE intent_id = ?",
                (intent_id,),
            ).fetchone()
            if row is None:
                raise HarnessStoreError(f"Unknown intent: {intent_id}")
            if row["state"] != IntentState.ACCEPTED.value:
                raise HarnessStoreError(
                    f"Intent {intent_id} is {row['state']}, not waiting for verification"
                )
            request = json.loads(row["request_json"])
            now = utc_now()
            connection.execute(
                """
                UPDATE intents SET state = ?, updated_at = ?
                WHERE intent_id = ?
                """,
                (IntentState.CONSUMED.value, now, intent_id),
            )
            connection.execute(
                """
                UPDATE schedule SET state = ?, updated_at = ?
                WHERE session_id = ? AND country_id = ? AND plan_id = ? AND node_id = ?
                """,
                (
                    PlanNodeState.CONSUMED.value,
                    now,
                    request["session_id"],
                    request["country_id"],
                    request["plan_id"],
                    request["node_id"],
                ),
            )
            self._set_plan_task_state(
                connection,
                request["session_id"],
                request["country_id"],
                request["role"],
                request["plan_id"],
                request["node_id"],
                PlanNodeState.CONSUMED,
            )
        self.audit(
            request["session_id"],
            request["country_id"],
            "consumption_recorded",
            {"intent_id": intent_id, "role": request['role'], "verified": False,
             "error": None, "evidence": evidence or {}},
        )
        return {"intent_id": intent_id, "verified": False, "state": PlanNodeState.CONSUMED.value}

    def verification_audit(self, session_id: str, country_id: str, intent_ids):
        if not intent_ids:
            return {}
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT payload_json FROM audit WHERE audit_id IN (
                   SELECT MAX(audit_id) FROM audit WHERE session_id=? AND country_id=?
                   AND event='verification_recorded' AND json_extract(payload_json,'$.intent_id') IN ("""
                + ",".join("?" for _ in intent_ids)
                + ") GROUP BY json_extract(payload_json,'$.intent_id'))",
                (session_id, country_id, *intent_ids),
            ).fetchall()
        return {payload["intent_id"]: payload for payload in (json.loads(row["payload_json"]) for row in rows)}

    def movement_feedback(self, session_id: str, country_id: str) -> dict[str, Any]:
        """Role-scoped semantic projection; original receipts and audit evidence stay intact."""
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT intent_id, node_id, state, request_json, receipt_json, error FROM intents
                   WHERE session_id=? AND country_id=? AND role='military'
                   ORDER BY created_at DESC LIMIT 33""", (session_id, country_id)).fetchall()
        verified = self.verification_audit(session_id, country_id, [row["intent_id"] for row in rows[:32]])
        actions = []
        for row in rows[:32]:
            request, receipt = json.loads(row['request_json']), self._loads(row['receipt_json'], {})
            if request.get('action_type') not in {'move_fleet', 'native_queue_fleet_order_command'}:
                continue
            proof = verified.get(row['intent_id'], {}).get('evidence', {})
            movement = proof.get('movement', {})
            actions.append({'node_id':row['node_id'], 'action_type':request['action_type'],
                'state':row['state'], 'outcome_tier':proof.get('outcome_tier', receipt.get('evidence',{}).get('outcome_tier')),
                'arrival':{key:movement[key] for key in ('fleet_id', 'reason', 'mode', 'actual_system_id',
                    'requested_destination_system_id', 'requested_destination_reached') if key in movement},
                'failure_reason':row['error']})
        return {'source':'durable military intents and execution verification', 'actions':actions,
                'recent_intent_limit':32, 'older_intents_omitted':len(rows)>32,
                'semantics':'Historical execution outcomes, not current location or current legality. '
                    'Accepted/dispatched means arrival remains unverified. Reobserve before a new move.'}

    def add_correction(
        self,
        session_id: str,
        country_id: str,
        role: AgentRole,
        plan_id: str,
        node_id: str,
        *,
        observed: str,
        expected: str,
        evidence: dict[str, Any] | None = None,
    ) -> Correction:
        correction = Correction(
            correction_id=uuid.uuid4().hex,
            session_id=session_id,
            country_id=country_id,
            role=role,
            plan_id=plan_id,
            node_id=node_id,
            observed=observed,
            expected=expected,
            evidence=evidence or {},
            created_at=utc_now(),
        )
        with self.connect(immediate=True) as connection:
            connection.execute(
                """
                INSERT INTO corrections (
                    correction_id, session_id, country_id, role, plan_id,
                    node_id, observed, expected, evidence_json, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    correction.correction_id,
                    session_id,
                    country_id,
                    role.value,
                    plan_id,
                    node_id,
                    observed,
                    expected,
                    compact_json(correction.evidence),
                    correction.status,
                    correction.created_at,
                ),
            )
        return correction

    def corrections(
        self,
        session_id: str,
        country_id: str,
        *,
        pending_only: bool = False,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM corrections WHERE session_id = ? AND country_id = ?"
        args: list[Any] = [session_id, country_id]
        if pending_only:
            query += " AND status = 'pending'"
        query += " ORDER BY created_at"
        with self.connect() as connection:
            rows = connection.execute(query, args).fetchall()
        return [
            {
                "correction_id": row["correction_id"],
                "role": row["role"],
                "plan_id": row["plan_id"],
                "node_id": row["node_id"],
                "observed": row["observed"],
                "expected": row["expected"],
                "evidence": self._loads(row["evidence_json"], {}),
                "status": row["status"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def consume_corrections(self, correction_ids: list[str]) -> None:
        if not correction_ids:
            return
        placeholders = ",".join("?" for _ in correction_ids)
        with self.connect(immediate=True) as connection:
            connection.execute(
                f"UPDATE corrections SET status = 'consumed' WHERE correction_id IN ({placeholders})",
                correction_ids,
            )

    def record_event(
        self,
        session_id: str,
        country_id: str,
        event: dict[str, Any],
    ) -> bool:
        with self.connect(immediate=True) as connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO events (
                    event_id, session_id, country_id, event_chain_id, kind,
                    severity, requires_leader, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event["event_id"],
                    session_id,
                    country_id,
                    event["event_chain_id"],
                    event["kind"],
                    event["severity"],
                    int(bool(event["requires_leader"])),
                    compact_json(event.get("payload", {})),
                    utc_now(),
                ),
            )
            inserted = cursor.rowcount > 0
        return inserted

    def claim_leader_chain(
        self,
        session_id: str,
        country_id: str,
        event_chain_id: str,
        event_id: str,
    ) -> bool:
        with self.connect(immediate=True) as connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO leader_event_chains (
                    session_id, country_id, event_chain_id,
                    first_event_id, woken_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (session_id, country_id, event_chain_id, event_id, utc_now()),
            )
            inserted = cursor.rowcount > 0
        return inserted

    def record_event_with_state(
        self,
        session_id: str,
        country_id: str,
        event: dict[str, Any],
        *,
        state_key: str,
        state_value: Any,
    ) -> bool:
        """Commit a read-only trigger response and its event in one transaction."""
        now = utc_now()
        with self.connect(immediate=True) as connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO events (
                    event_id, session_id, country_id, event_chain_id, kind,
                    severity, requires_leader, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event["event_id"],
                    session_id,
                    country_id,
                    event["event_chain_id"],
                    event["kind"],
                    event["severity"],
                    int(bool(event["requires_leader"])),
                    compact_json(event.get("payload", {})),
                    now,
                ),
            )
            if cursor.rowcount <= 0:
                return False
            connection.execute(
                """
                INSERT INTO harness_state(
                    session_id, country_id, key, value_json, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(session_id, country_id, key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (session_id, country_id, state_key, compact_json(state_value), now),
            )
        return True

    @staticmethod
    def pending_multiplayer_revocation(path: Path, session_id: str) -> str | None:
        """Read the outstanding revocation marked by revoke_session_autonomy, without opening a harness."""
        with _SCHEMA_LOCK:
            if not path.is_file():
                return None
            reader = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        with closing(reader) as db:
            row = db.execute(
                "SELECT error FROM intents WHERE session_id = ? AND state = 'uncertain' "
                "AND error GLOB 'multiplayer_*' ORDER BY updated_at DESC LIMIT 1", (session_id,)
            ).fetchone()
        return row[0] if row else None

    def revoke_session_autonomy(self, session_id: str, *, reason: str) -> None:
        """Cancel every empire's unstarted work; preserve ambiguous claimed work."""
        now = utc_now()
        with self.connect(immediate=True) as connection:
            connection.execute(
                "UPDATE schedule SET state = 'cancelled', updated_at = ? WHERE session_id = ? AND state = 'planned'",
                (now, session_id),
            )
            connection.execute(
                "UPDATE schedule SET state = 'uncertain', updated_at = ? WHERE session_id = ? AND state = 'claimed'",
                (now, session_id),
            )
            connection.execute(
                "UPDATE intents SET state = 'uncertain', error = ?, updated_at = ? WHERE session_id = ? AND state = 'submitting'",
                (reason, now, session_id),
            )
            connection.execute(
                "UPDATE current_plans SET status = 'cancelled', updated_at = ? WHERE session_id = ? AND status = 'active'",
                (now, session_id),
            )

    def cancel_active_schedule(
        self,
        session_id: str,
        country_id: str,
        *,
        reason: str,
    ) -> None:
        now = utc_now()
        with self.connect(immediate=True) as connection:
            connection.execute(
                """
                UPDATE schedule SET state = ?, updated_at = ?
                WHERE session_id = ? AND country_id = ? AND state = ?
                """,
                (
                    PlanNodeState.CANCELLED.value,
                    now,
                    session_id,
                    country_id,
                    PlanNodeState.PLANNED.value,
                ),
            )
            connection.execute(
                """
                UPDATE current_plans SET status = 'cancelled', updated_at = ?
                WHERE session_id = ? AND country_id = ? AND status = 'active'
                """,
                (now, session_id, country_id),
            )
        self.audit(
            session_id,
            country_id,
            "schedule_cancelled",
            {"reason": reason},
        )

    def intents(self, session_id: str, country_id: str, *, plan_id=None) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM intents WHERE session_id = ? AND country_id = ?
                AND (? IS NULL OR plan_id = ?)
                ORDER BY created_at DESC LIMIT 250
                """,
                (session_id, country_id, plan_id, plan_id),
            ).fetchall()
        return [
            {
                "intent_id": row["intent_id"],
                "idempotency_key": row["idempotency_key"],
                "role": row["role"],
                "plan_id": row["plan_id"],
                "node_id": row["node_id"],
                "state": row["state"],
                "request": self._loads(row["request_json"], {}),
                "receipt": self._loads(row["receipt_json"], {}),
                "error": row["error"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    def audit(
        self,
        session_id: str,
        country_id: str,
        event: str,
        payload: dict[str, Any] | None = None,
    ) -> int:
        with self.connect(immediate=True) as connection:
            cursor = connection.execute(
                """
                INSERT INTO audit(session_id, country_id, event, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (session_id, country_id, event, compact_json(payload or {}), utc_now()),
            )
            return int(cursor.lastrowid)

    def recent_audit(self, session_id: str, country_id: str, *, limit: int = 40) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT event, payload_json, created_at FROM audit
                WHERE session_id = ? AND country_id = ?
                ORDER BY audit_id DESC LIMIT ?
                """,
                (session_id, country_id, limit),
            ).fetchall()
        return [
            {
                "event": row["event"],
                "payload": self._loads(row["payload_json"], {}),
                "created_at": row["created_at"],
            }
            for row in rows
        ]
