"""Runs agent sessions: turns of one session in order, different sessions side by side."""

from __future__ import annotations

import json
import queue
import sqlite3
import threading
import uuid
from collections.abc import Callable
from contextlib import closing
from typing import Any

from iag.agent.events import EventLog
from iag.agent.session import AgentSession
from iag.core.conversation_store import now_iso


class _Worker:
    def __init__(self) -> None:
        self.inputs: queue.Queue[dict[str, Any]] = queue.Queue()
        self.interrupt = threading.Event()
        self.thread: threading.Thread | None = None
        self.started_at = None
        self.running: dict[str, Any] | None = None


class AgentRuntime:
    """Inputs sent to a busy session wait their turn; they are kept on disk until they start,
    so a restart resumes them. ``session`` builds (or returns) the AgentSession for an id."""

    def __init__(self, events: EventLog, session: Callable[[str], AgentSession]) -> None:
        self.events = events
        self._session = session
        self._lock = threading.Lock()
        self._workers: dict[str, _Worker] = {}
        self._threads: set[threading.Thread] = set()
        self._closing = False
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS pending_inputs (position INTEGER PRIMARY KEY AUTOINCREMENT,"
                " input_id TEXT NOT NULL UNIQUE, session_id TEXT NOT NULL, created_at TEXT NOT NULL,"
                " input_json TEXT NOT NULL)")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.events.path, timeout=15)

    def resume(self) -> int:
        """Queue again the inputs a previous process accepted but never started."""
        with closing(self._connect()) as connection:
            rows = connection.execute("SELECT input_json FROM pending_inputs ORDER BY position").fetchall()
        for (raw,) in rows:
            self._enqueue(json.loads(raw))
        return len(rows)

    def submit(self, session_id: str, text: str, *, kind: str = "user",
               metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        entry = {"input_id": uuid.uuid4().hex[:16], "session_id": session_id, "text": text,
                 "kind": kind, "metadata": metadata or {}, "at": now_iso()}
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "INSERT INTO pending_inputs (input_id, session_id, created_at, input_json) VALUES (?, ?, ?, ?)",
                (entry["input_id"], session_id, entry["at"], json.dumps(entry, ensure_ascii=False)))
        self.events.emit(session_id, "input.queued", {key: entry[key] for key in ("input_id", "text", "kind")})
        self._enqueue(entry)
        return entry

    def _enqueue(self, entry: dict[str, Any]) -> None:
        with self._lock:
            if self._closing:
                return  # The persisted input will resume on the next launch.
            worker = self._workers.setdefault(entry["session_id"], _Worker())
            worker.inputs.put(entry)
            if worker.thread is None or not worker.thread.is_alive():
                worker.thread = threading.Thread(
                    target=self._run, args=(entry["session_id"], worker), daemon=True,
                    name=f"agent-{entry['session_id'][:24]}")
                worker.thread.start()
                self._threads.add(worker.thread)

    def close(self) -> None:
        """Finish active callbacks before the platform closes their stores."""
        with self._lock:
            self._closing = True
            for worker in self._workers.values():
                worker.interrupt.set()
            threads = tuple(self._threads)
        for thread in threads:
            thread.join()

    def _run(self, session_id: str, worker: _Worker) -> None:
        while True:
            with self._lock:
                if self._closing or worker.inputs.empty():
                    worker.thread = None
                    self._threads.remove(threading.current_thread())
                    return
                entry = worker.inputs.get_nowait()
                worker.started_at = now_iso()
                worker.running = entry
                worker.interrupt.clear()
            try:
                with closing(self._connect()) as connection, connection:
                    connection.execute("DELETE FROM pending_inputs WHERE input_id = ?", (entry["input_id"],))
                self._session(session_id).run_turn(
                    entry["text"], kind=entry["kind"],
                    metadata={**entry["metadata"], "input_id": entry["input_id"]},
                    interrupted=worker.interrupt.is_set)
            except Exception as error:  # building the session failed; say so on the timeline
                self.events.emit(session_id, "turn.failed", {
                    "input_id": entry["input_id"], "error": f"{type(error).__name__}: {error}"})
            finally:
                worker.running = None

    def interrupt(self, session_id: str) -> bool:
        """Stop the running turn of a session. Inputs still waiting stay queued."""
        with self._lock:
            worker = self._workers.get(session_id)
            if worker is None or worker.running is None:
                return False
            worker.interrupt.set()
            return True

    def send_now(self, session_id: str, input_id: str) -> bool:
        """Run a waiting input next, stopping the turn that is running."""
        with self._lock:
            worker = self._workers.get(session_id)
            waiting = worker.inputs.queue if worker else ()
            chosen = next((entry for entry in waiting if entry["input_id"] == input_id), None)
            if chosen is None:
                return False
            waiting.remove(chosen)
            waiting.appendleft(chosen)
            if worker.running is not None:
                worker.interrupt.set()
            return True

    def retire(self, suffix: str):
        """Retire workers of a branch, including inputs not yet picked up."""
        with self._lock:
            for key, worker in tuple(self._workers.items()):
                if not key.endswith(suffix):
                    continue
                worker.interrupt.set()
                while not worker.inputs.empty():
                    worker.inputs.get_nowait()
                del self._workers[key]
        with closing(self._connect()) as connection, connection:
            connection.execute("DELETE FROM pending_inputs WHERE session_id LIKE ?", ("%" + suffix,))

    def started_at(self, session_id: str) -> str | None:
        with self._lock:
            worker = self._workers.get(session_id)
            return worker.started_at if worker and worker.running else None

    def busy(self, session_id: str) -> bool:
        with self._lock:
            worker = self._workers.get(session_id)
            return worker is not None and (worker.running is not None or not worker.inputs.empty())

    def state(self, session_id: str) -> dict[str, Any]:
        with closing(self._connect()) as connection, self._lock:
            rows = connection.execute(
                "SELECT input_json FROM pending_inputs WHERE session_id = ? ORDER BY position",
                (session_id,)).fetchall()
            worker = self._workers.get(session_id)
            running = worker.running if worker else None
        queued = [{key: entry[key] for key in ("input_id", "text", "kind", "at")}
                  for entry in (json.loads(raw) for (raw,) in rows)
                  if not running or entry["input_id"] != running["input_id"]]
        return {"running": running["input_id"] if running else None, "queued": queued}

    def idle(self, timeout: float = 30.0) -> bool:
        """Wait until no session has a turn running or waiting."""
        deadline = threading.Event()
        timer = threading.Timer(timeout, deadline.set)
        timer.start()
        try:
            while not deadline.is_set():
                with self._lock:
                    busy = any(w.thread is not None and w.thread.is_alive() for w in self._workers.values())
                if not busy:
                    return True
                deadline.wait(0.02)
            return False
        finally:
            timer.cancel()
