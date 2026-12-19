"""Durable platform configuration and UI history, partitioned by game and empire."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def verification_tier(result):
    native = (result.get("evidence") or {}).get("native_result") or {}
    backend = (native.get("evidence") or {}).get("backend_evidence") or {}
    if backend.get("raw_state") == "confirmed_by_live_read":
        return "live_read"
    return backend.get("verification_tier")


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
            CREATE INDEX IF NOT EXISTS agent_receipt_state
              ON executions(session_id,country_id,state,created_at)
              WHERE state IN ('provisional_pending_save','confirmed_by_save','failed');
            CREATE TABLE IF NOT EXISTS events (
              id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, country_id INTEGER,
              kind TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS event_state (
              event_id INTEGER PRIMARY KEY, read_at TEXT, acknowledged_at TEXT);
            CREATE TABLE IF NOT EXISTS byoa_window_events (
              session_id TEXT NOT NULL, country_id INTEGER NOT NULL, galaxy_uuid TEXT NOT NULL,
              seq INTEGER NOT NULL, type TEXT NOT NULL, window_seq INTEGER NOT NULL,
              game_date TEXT NOT NULL, source TEXT,
              PRIMARY KEY(session_id, country_id, galaxy_uuid, seq));
            CREATE TABLE IF NOT EXISTS byoa_action_events (
              session_id TEXT NOT NULL, country_id INTEGER NOT NULL, galaxy_uuid TEXT NOT NULL,
              seq INTEGER NOT NULL, token_id TEXT NOT NULL, request_id TEXT NOT NULL, state TEXT NOT NULL,
              PRIMARY KEY(session_id, country_id, galaxy_uuid, seq),
              UNIQUE(session_id, country_id, galaxy_uuid, request_id, state));
        """)
        self.db.commit()

    def get(self, namespace: str, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self.db.execute(
                "SELECT value FROM settings WHERE namespace=? AND key=?",
                (namespace, key),
            ).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, namespace: str, key: str, value: Any) -> None:
        self.put_many(((namespace, key, value),))

    def put_many(self, entries) -> None:
        values = [(namespace, key, json.dumps(value, ensure_ascii=False, allow_nan=False))
                  for namespace, key, value in entries]
        with self._lock, self.db:
            self.db.executemany(
                "INSERT INTO settings VALUES(?,?,?) ON CONFLICT(namespace,key) DO UPDATE SET value=excluded.value",
                values,
            )

    def items(self, namespace: str) -> dict[str, Any]:
        with self._lock:
            rows = self.db.execute(
                "SELECT key,value FROM settings WHERE namespace=? ORDER BY key", (namespace,)
            ).fetchall()
        return {r["key"]: json.loads(r["value"]) for r in rows}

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

    def record_agent_receipt(self, session, country, role, request, result, *, timeline=None):
        """Index a Native receipt once, including orders issued inside a Python routine."""
        run = result["run_id"]
        key = f"agent-{session}-{country}-{run}"
        payload = dict(origin="agent", role=role, action_type=request.action_type,
                       arguments=request.arguments, application_id=request.application_id,
                       plan_id=request.plan_id, node_id=request.node_id, timeline=timeline)
        state = ("confirmed_by_packet" if result["verified"] else
                 "provisional_pending_save" if result["accepted"] else
                 result["evidence"]["outcome_tier"])
        with self._lock, self.db:
            inserted = self.db.execute(
                "INSERT INTO executions VALUES(?,?,?,?,?,?,?) ON CONFLICT(request_id) DO NOTHING",
                (key, session, country, json.dumps(payload, allow_nan=False),
                 json.dumps(result, ensure_ascii=False, allow_nan=False), state, datetime.now(UTC).isoformat()),
            ).rowcount
        if inserted:
            self.event(session, country, "execution_finished",
                       dict(request_id=key, state=state, action_type=request.action_type,
                            verification_tier=verification_tier(result), error=result.get("error")))

    def agent_orders(self, session, country, timeline, role, *, pending=False):
        states = "('provisional_pending_save')" if pending else "('confirmed_by_save','failed')"
        with self._lock:
            rows = self.db.execute(f"""
                SELECT coalesce(json_extract(result,'$.evidence.save_state'), state) AS order_state,
                       json_extract(payload,'$.action_type') AS action,
                       json_extract(result,'$.run_id') AS run,
                       json_extract(result,'$.evidence.offered_parameters') AS target
                FROM executions WHERE session_id=? AND country_id=?
                AND state IN ('provisional_pending_save','confirmed_by_save','failed')
                AND order_state IN {states} AND json_extract(payload,'$.timeline')=?
                AND json_extract(payload,'$.role')=? AND json_extract(payload,'$.origin')='agent'
                ORDER BY created_at DESC LIMIT ?""", (session, country, timeline, role, -1 if pending else 5)).fetchall()
        return [dict(action=r["action"], target=json.loads(r["target"]) if r["target"] else {},
                     state=r["order_state"], run_id=r["run"]) for r in rows]

    def retire_idle_order(self, key, timeline, date):
        """Retain the original Post evidence. A later idle fleet no longer reserves a target."""
        with self._lock, self.db:
            return self.db.execute(
                "UPDATE executions SET state='superseded', result=json_set(result,'$.evidence.idle_observed',?) "
                "WHERE request_id=? AND state='provisional_pending_save' AND json_extract(result,'$.evidence.save_state') IS NULL AND json_extract(payload,'$.timeline')=?",
                (date, key, timeline)).rowcount == 1

    def settle_agent_save(self, session, country, run, confirmed):
        key = f"agent-{session}-{country}-{run}"
        # Keep the submitted receipt intact for the desktop's Native save join.
        # Agent reservations use the first final observation of this run.
        with self._lock, self.db:
            self.db.execute(
                """UPDATE executions SET result=json_set(result,'$.evidence.save_state',?),
                       state=CASE WHEN state='superseded' THEN ? ELSE state END
                   WHERE request_id=? AND state IN ('provisional_pending_save','superseded')
                     AND json_extract(result,'$.evidence.save_state') IS NULL""",
                ("confirmed_by_save" if confirmed else "failed", "confirmed_by_save" if confirmed else "failed", key))

    def settle_agent_live(self, session, country, timeline, outcome):
        """A later inspect_native_receipt can be the first witness of an order."""
        run = outcome["run_id"]
        key = f"agent-{session}-{country}-{run}"
        proof = outcome["evidence"]["backend_evidence"]
        with self._lock:
            row = self.execution(key)
            if not row or row["state"] != "provisional_pending_save":
                return None
            order, result = row["payload"], row["result"]
            evidence = result["evidence"]
            if (order["timeline"] != timeline or order["application_id"] != outcome["application_id"]
                    or evidence.get("save_state") or result["run_id"] != run):
                return None
            native = proof["native_runtime_result"]
            if (native["country_id"] != country or native["action"] != order["action_type"]
                    or native["request_id"] != run or proof["request_id"] != run):
                return None
            result.update(verified=True, accepted=True)
            evidence.update(outcome_tier="effect_verified", native_result=outcome)
            self.finish_execution(key, result, "confirmed_by_packet")
            return order, result

    def settle_agent_event(self, session, country, run, tier):
        key = f"agent-{session}-{country}-{run}"
        row = self.execution(key)
        if not row or row["state"] in ("confirmed_by_packet", "confirmed_by_save", "failed", "rejected_before_post"):
            return
        result = row["result"]
        if result["evidence"].get("save_state"):
            return
        confirmed = tier == "effect_verified"
        result.update(accepted=confirmed, verified=confirmed)
        result["evidence"]["outcome_tier"] = tier
        self.finish_execution(key, result, "confirmed_by_packet" if confirmed else tier)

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
                    "verification_tier": verification_tier(result),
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
        self, session_id: str, country_id: int | None = None, limit: int = 200,
        *, byoa_galaxy_uuid: str | None = None,
    ) -> list[dict]:
        sql = "SELECT * FROM executions WHERE session_id=?"
        args: list = [session_id]
        if country_id is not None:
            sql += " AND country_id=?"
            args.append(country_id)
        if byoa_galaxy_uuid is not None:
            sql += " AND request_id LIKE 'byoa-%' AND json_extract(payload,'$.galaxy_uuid')=?"
            args.append(byoa_galaxy_uuid)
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
        encoded = json.dumps(payload, ensure_ascii=False)
        with self._lock, self.db:
            if kind == "diplomacy_inbound" and self.db.execute(
                """SELECT 1 FROM events WHERE session_id=? AND country_id=? AND kind=?
                   AND json_extract(payload,'$.mail_id')=? LIMIT 1""",
                (session_id, country_id, kind, payload["mail_id"]),
            ).fetchone():
                return
            self.db.execute(
                "INSERT INTO events(session_id,country_id,kind,payload,created_at) VALUES(?,?,?,?,?)",
                (
                    session_id,
                    country_id,
                    kind,
                    encoded,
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

    def last_window_event(self, scope):
        with self._lock:
            row = self.db.execute(
                """SELECT seq,type,window_seq,game_date,source FROM byoa_window_events
                   WHERE session_id=? AND country_id=? AND galaxy_uuid=?
                     AND type IN ('window_opened','window_closed') ORDER BY seq DESC LIMIT 1""",
                scope,
            ).fetchone()
            return dict(row) if row else None

    def window_event(self, scope, kind, game_date, window_seq=None, *, source=None):
        with self._lock, self.db:
            row = self.db.execute(
                """INSERT INTO byoa_window_events
                   SELECT ?,?,?,COALESCE(MAX(seq),0)+1,?,COALESCE(?,MAX(seq)+1,1),?,?
                   FROM byoa_window_events WHERE session_id=? AND country_id=? AND galaxy_uuid=?
                   RETURNING seq,type,window_seq,game_date,source""",
                (*scope, kind, window_seq, game_date, source, *scope),
            ).fetchone()
            return dict(row)

    def action_event(self, scope, token_id, request_id, state, game_date):
        with self._lock, self.db:
            if self.db.execute("""SELECT 1 FROM byoa_action_events WHERE session_id=? AND country_id=?
                               AND galaxy_uuid=? AND request_id=? AND state=?""",
                               (*scope, request_id, state)).fetchone():
                return
            event = self.db.execute("""INSERT INTO byoa_window_events
                SELECT ?,?,?,COALESCE(MAX(seq),0)+1,'action_receipt',0,?,NULL
                FROM byoa_window_events WHERE session_id=? AND country_id=? AND galaxy_uuid=?
                RETURNING seq""", (*scope, game_date, *scope)).fetchone()
            self.db.execute("INSERT INTO byoa_action_events VALUES(?,?,?,?,?,?,?)",
                            (*scope, event["seq"], token_id, request_id, state))

    def byoa_execution_keys(self, native_id, ledger):
        with self._lock:
            return [row[0] for row in self.db.execute(
                """SELECT request_id FROM executions WHERE request_id LIKE 'byoa-%'
                   AND json_extract(payload,'$.native_id')=? AND json_extract(payload,'$.ledger')=?""",
                (native_id, str(ledger)),
            )]

    def window_events_after(self, scope, after, limit, *, token_id=None):
        with self._lock:
            latest = self.db.execute("""SELECT COALESCE(MAX(w.seq),0)
                   FROM byoa_window_events w LEFT JOIN byoa_action_events a
                     USING (session_id,country_id,galaxy_uuid,seq)
                   WHERE w.session_id=? AND w.country_id=? AND w.galaxy_uuid=?
                     AND (a.seq IS NULL OR a.token_id=?)""", (*scope, token_id)).fetchone()[0]
            rows = self.db.execute(
                """SELECT w.seq,w.type,w.window_seq,w.game_date,w.source,a.request_id,a.state
                   FROM byoa_window_events w LEFT JOIN byoa_action_events a
                     USING (session_id,country_id,galaxy_uuid,seq)
                   WHERE w.session_id=? AND w.country_id=? AND w.galaxy_uuid=? AND w.seq>?
                     AND (a.seq IS NULL OR a.token_id=?)
                   ORDER BY w.seq LIMIT ?""",
                (*scope, after, token_id, limit),
            ).fetchall()
        events = [{key: row[key] for key in ("seq", "type", "game_date", "request_id", "state")}
                  if row["type"] == "action_receipt"
                  else {key: row[key] for key in ("seq", "type", "game_date", "window_seq", "source")}
                  for row in rows]
        return {"events": events, "latest_seq": latest,
                "scanned_through": rows[-1]["seq"] if len(rows) == limit else max(after, latest)}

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
