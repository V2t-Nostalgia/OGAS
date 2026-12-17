"""Numbered events of agent sessions: what a client tails to draw a live timeline."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from iag.core.conversation_store import now_iso

DELTA = "item.delta"
TURN_END = ("turn.completed", "turn.failed", "turn.interrupted")


class EventLog:
    """Every event gets the next sequence number. Text deltas live in memory only; all other
    events are also written to SQLite. A cursor the in-memory window no longer covers, or one
    from an earlier process run, reads as ``reset``: the client reloads the transcript."""

    def __init__(self, path: Path, *, window: int = 20_000) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.epoch = uuid.uuid4().hex[:12]
        self._changed = threading.Condition()
        self._recent: deque[dict[str, Any]] = deque(maxlen=window)
        self._live: dict[str, dict[str, dict[str, Any]]] = {}
        self._turns: dict[str, str] = {}
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, session_id TEXT NOT NULL,"
                " turn_id TEXT, type TEXT NOT NULL, created_at TEXT NOT NULL, payload_json TEXT NOT NULL)")
            connection.execute("CREATE INDEX IF NOT EXISTS events_session ON events (session_id, seq)")
            self._seq = int(connection.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()[0])

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=15)
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def emit(self, session_id: str, type: str, payload: dict[str, Any] | None = None, *,
             turn_id: str | None = None) -> dict[str, Any]:
        payload = payload or {}
        with self._changed:
            self._seq += 1
            event = {"seq": self._seq, "session_id": session_id, "turn_id": turn_id,
                     "type": type, "at": now_iso(), **payload}
            if type != DELTA:
                with self._connect() as connection:
                    connection.execute(
                        "INSERT INTO events (seq, session_id, turn_id, type, created_at, payload_json)"
                        " VALUES (?, ?, ?, ?, ?, ?)",
                        (event["seq"], session_id, turn_id, type, event["at"],
                         json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)))
            self._track(session_id, turn_id, type, payload)
            self._recent.append(event)
            self._changed.notify_all()
        return event

    def _track(self, session_id, turn_id, type, payload) -> None:
        items = self._live.setdefault(session_id, {})
        if type == "turn.started":
            self._turns[session_id] = str(turn_id)
        elif type in TURN_END:
            self._turns.pop(session_id, None)
            items.clear()
        elif type == "item.started":
            items[payload["item_id"]] = {**payload, "text": ""}
        elif type == DELTA and payload["item_id"] in items:
            items[payload["item_id"]]["text"] += payload["delta"]
        elif type == "item.completed":
            items.pop(payload["item"].get("item_id"), None)

    def change_epoch(self):
        with self._changed:
            self.epoch = uuid.uuid4().hex[:12]
            self._changed.notify_all()

    def after(self, seq: int, *, epoch: str | None = None,
              session_ids: frozenset[str] | None = None) -> dict[str, Any]:
        with self._changed:
            covered = seq >= self._seq or (self._recent and self._recent[0]["seq"] <= seq + 1)
            if (epoch is not None and epoch != self.epoch) or not covered:
                return {"epoch": self.epoch, "cursor": self._seq, "reset": True, "events": []}
            events = [event for event in self._recent if event["seq"] > seq
                      and (session_ids is None or event["session_id"] in session_ids)]
            return {"epoch": self.epoch, "cursor": self._seq, "reset": False, "events": events}

    def wait(self, seq: int, timeout: float, **selection) -> dict[str, Any]:
        """Like ``after``, but first waits up to ``timeout`` seconds for anything newer."""
        with self._changed:
            if selection.get("epoch") in (None, self.epoch):
                epoch = self.epoch
                self._changed.wait_for(lambda: self._seq > seq or epoch != self.epoch, timeout)
        return self.after(seq, **selection)

    def live(self, session_id: str) -> dict[str, Any]:
        """The turn in progress and the text streamed so far for its open items."""
        with self._changed:
            return {"epoch": self.epoch, "cursor": self._seq, "turn_id": self._turns.get(session_id),
                    "items": [dict(item) for item in self._live.get(session_id, {}).values()]}

    def history(self, session_id: str, types: tuple[str, ...] = TURN_END, *,
                limit: int = 500) -> list[dict[str, Any]]:
        marks = ",".join("?" for _ in types)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT seq, turn_id, type, created_at, payload_json FROM events"
                f" WHERE session_id = ? AND type IN ({marks}) ORDER BY seq DESC LIMIT ?",
                (session_id, *types, limit)).fetchall()
        return [{"seq": seq, "session_id": session_id, "turn_id": turn_id, "type": type, "at": at,
                 **json.loads(payload)} for seq, turn_id, type, at, payload in reversed(rows)]
