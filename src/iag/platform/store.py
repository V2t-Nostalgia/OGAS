"""Durable platform configuration and UI history, partitioned by game and empire."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


class PlatformStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS settings (
              namespace TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
              PRIMARY KEY(namespace,key));
            CREATE TABLE IF NOT EXISTS messages (
              id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, country_id INTEGER NOT NULL,
              role TEXT NOT NULL, speaker TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS executions (
              request_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, country_id INTEGER NOT NULL,
              payload TEXT NOT NULL, result TEXT, state TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events (
              id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, country_id INTEGER,
              kind TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS event_state (
              event_id INTEGER PRIMARY KEY, read_at TEXT, acknowledged_at TEXT);
        """)
        self.db.commit()
        from iag.core.research_ownership import require_current_database

        try:
            require_current_database(self.db)
        except ValueError:
            self.db.close()
            raise

    def get(self, namespace: str, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self.db.execute(
                "SELECT value FROM settings WHERE namespace=? AND key=?",
                (namespace, key),
            ).fetchone()
            return json.loads(row[0]) if row else default

    def put(self, namespace: str, key: str, value: Any) -> None:
        with self._lock, self.db:
            self.db.execute(
                "INSERT INTO settings VALUES(?,?,?) ON CONFLICT(namespace,key) DO UPDATE SET value=excluded.value",
                (
                    namespace,
                    key,
                    json.dumps(value, ensure_ascii=False, allow_nan=False),
                ),
            )

    def items(self, namespace: str) -> dict[str, Any]:
        with self._lock:
            return {
                r["key"]: json.loads(r["value"])
                for r in self.db.execute(
                    "SELECT key,value FROM settings WHERE namespace=? ORDER BY key",
                    (namespace,),
                )
            }

    def message(
        self, session_id: str, country_id: int, role: str, speaker: str, text: str
    ) -> dict:
        now = datetime.now(UTC).isoformat()
        with self._lock, self.db:
            cur = self.db.execute(
                "INSERT INTO messages(session_id,country_id,role,speaker,text,created_at) VALUES(?,?,?,?,?,?)",
                (session_id, country_id, role, speaker, text, now),
            )
        return {
            "id": cur.lastrowid,
            "role": role,
            "speaker": speaker,
            "text": text,
            "created_at": now,
        }

    def messages(
        self,
        session_id: str,
        country_id: int,
        role: str | None = None,
        limit: int = 200,
    ) -> list[dict]:
        query = "SELECT * FROM messages WHERE session_id=? AND country_id=?"
        args: list = [session_id, country_id]
        if role is not None:
            query += " AND role=?"
            args.append(role)
        query += " ORDER BY id DESC LIMIT ?"
        args.append(min(max(limit, 1), 1000))
        with self._lock:
            return [dict(r) for r in reversed(self.db.execute(query, args).fetchall())]

    def claim_execution(
        self, request_id: str, session_id: str, country_id: int, payload: dict
    ) -> tuple[bool, dict]:
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        with self._lock, self.db:
            row = self.db.execute(
                "SELECT * FROM executions WHERE request_id=?", (request_id,)
            ).fetchone()
            if row:
                if (
                    row["session_id"] != session_id
                    or row["country_id"] != country_id
                    or row["payload"] != encoded
                ):
                    raise ValueError(
                        "Request ID already belongs to a different action or empire."
                    )
                return False, dict(row)
            self.db.execute(
                "INSERT INTO executions VALUES(?,?,?,?,?,?,?)",
                (
                    request_id,
                    session_id,
                    country_id,
                    encoded,
                    None,
                    "dispatching",
                    datetime.now(UTC).isoformat(),
                ),
            )
            return True, {}

    def finish_execution(self, request_id: str, result: dict, state: str) -> None:
        with self._lock, self.db:
            self.db.execute(
                "UPDATE executions SET result=?,state=? WHERE request_id=?",
                (
                    json.dumps(result, ensure_ascii=False, allow_nan=False),
                    state,
                    request_id,
                ),
            )
            row = self.db.execute(
                "SELECT session_id,country_id,payload FROM executions WHERE request_id=?",
                (request_id,),
            ).fetchone()
        if row:
            # Every ledger outcome is also an event, so the bridge sees uncertain
            # and verified results without re-reading the whole ledger.
            payload = json.loads(row["payload"])
            action = payload.get("action", payload) if isinstance(payload, dict) else {}
            self.event(
                row["session_id"],
                row["country_id"],
                "execution_finished",
                {
                    "request_id": request_id,
                    "state": state,
                    "action_type": action.get("action_type"),
                    "error": result.get("error"),
                },
            )

    def execution(self, request_id: str) -> dict | None:
        with self._lock:
            row = self.db.execute(
                "SELECT * FROM executions WHERE request_id=?", (request_id,)
            ).fetchone()
            return (
                {
                    **dict(row),
                    "payload": json.loads(row["payload"]),
                    "result": json.loads(row["result"]) if row["result"] else None,
                }
                if row
                else None
            )

    def executions(
        self, session_id: str, country_id: int | None = None, limit: int = 200
    ) -> list[dict]:
        sql = "SELECT * FROM executions WHERE session_id=?"
        args: list = [session_id]
        if country_id is not None:
            sql += " AND country_id=?"
            args.append(country_id)
        with self._lock:
            rows = self.db.execute(
                sql + " ORDER BY created_at DESC LIMIT ?", args + [limit]
            ).fetchall()
            return [
                {
                    **dict(r),
                    "payload": json.loads(r["payload"]),
                    "result": json.loads(r["result"]) if r["result"] else None,
                }
                for r in rows
            ]

    def event(
        self, session_id: str, country_id: int | None, kind: str, payload: dict
    ) -> None:
        with self._lock, self.db:
            self.db.execute(
                "INSERT INTO events(session_id,country_id,kind,payload,created_at) VALUES(?,?,?,?,?)",
                (
                    session_id,
                    country_id,
                    kind,
                    json.dumps(payload, ensure_ascii=False),
                    datetime.now(UTC).isoformat(),
                ),
            )

    def events_after(
        self,
        session_id: str,
        country_ids: tuple[int, ...],
        after: int = 0,
        limit: int = 100,
    ) -> list[dict]:
        """Events for the given countries plus session-wide (country-less) events."""
        marks = ",".join("?" for _ in country_ids) or "NULL"
        with self._lock:
            rows = self.db.execute(
                f"""SELECT e.*, s.read_at, s.acknowledged_at FROM events e
                    LEFT JOIN event_state s ON s.event_id = e.id
                    WHERE e.session_id=? AND e.id>?
                      AND (e.country_id IS NULL OR e.country_id IN ({marks}))
                    ORDER BY e.id LIMIT ?""",
                [session_id, int(after), *country_ids, min(max(int(limit), 1), 500)],
            ).fetchall()
        return [
            {**dict(r), "payload": json.loads(r["payload"])} for r in rows
        ]

    def latest_event_id(self) -> int:
        with self._lock:
            return int(self.db.execute("SELECT COALESCE(MAX(id),0) FROM events").fetchone()[0])

    def mark_events(self, event_ids: list[int], column: str) -> int:
        if column not in {"read_at", "acknowledged_at"}:
            raise ValueError("Unknown event state.")
        now = datetime.now(UTC).isoformat()
        with self._lock, self.db:
            for event_id in event_ids:
                self.db.execute(
                    f"""INSERT INTO event_state(event_id,{column}) VALUES(?,?)
                        ON CONFLICT(event_id) DO UPDATE SET {column}=COALESCE({column},excluded.{column})""",
                    (int(event_id), now),
                )
        return len(event_ids)

    def close(self) -> None:
        with self._lock:
            self.db.close()
