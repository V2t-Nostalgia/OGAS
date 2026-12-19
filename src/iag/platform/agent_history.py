"""A save owns a cut through the append-only conversations of one galaxy."""
import hashlib
import json
import sqlite3
import sys
import threading
from contextlib import closing
from datetime import datetime

from iag.core.conversation_store import ConversationStore
from .campaign_binding import read_save_galaxy_uuid


# A checkpoint compares message times with the save file's UTC write time.
# Windows Python before 3.13 reads the system time in 15.6 ms steps.
if sys.platform == "win32" and sys.version_info < (3, 13):
    import ctypes

    _precise_time = ctypes.windll.kernel32.GetSystemTimePreciseAsFileTime
    _precise_time.argtypes = [ctypes.POINTER(ctypes.c_uint64)]
    _precise_time.restype = None

    def recorded_ns():
        ticks = ctypes.c_uint64()
        _precise_time(ctypes.byref(ticks))
        return (ticks.value - 116_444_736_000_000_000) * 100
else:
    from time import time_ns as recorded_ns


def branch(session, timeline):
    return f"{session}/branch/{timeline}" if timeline else session


def suffix(session):
    return hashlib.sha256(session.encode()).hexdigest()[:20]


def date_key(date):
    return tuple(map(int, date.split(".")))


class History:
    def __init__(self, service):
        self.service = service
        self.path = service.data_dir / "agent-conversations.sqlite3"
        self.lock = threading.RLock()
        self.store = service.store
        self.session = service.session_id
        self.head = self.store.get("agent_head", self.session, {})
        self.timeline = self.head.get("timeline", 0)

    @property
    def scope(self):
        return branch(self.session, self.timeline)

    def receipt_cut(self):
        """Only the save at a fork can pass outstanding orders to a child."""
        with self.lock:
            if getattr(self, "_receipt_branch", None) != self.timeline:
                limits = {}
                key = self.head.get("checkpoint_id")
                while key and self.timeline:
                    point = self.store.get("agent_checkpoint/" + self.session, key)
                    if not point:
                        break
                    if point["timeline"] != self.timeline:
                        limits.setdefault(point["timeline"], point["written_ns"])
                    key = point["parent"]
                self._receipt_branch, self._receipt_limits = self.timeline, limits
            return self.timeline, self._receipt_limits

    def mail_ancestors(self):
        """Last reachable save in each parent branch, oldest first (also for v0.6.0 saves)."""
        with self.lock:
            timeline = self.timeline
            checkpoint = self.head.get("checkpoint_id")
            sources = []
            while timeline and checkpoint:
                point = self.store.get("agent_checkpoint/" + self.session, checkpoint)
                if point["timeline"] != timeline:
                    timeline = point["timeline"]
                    folder = self.service.data_dir / "diplomacy" / suffix(branch(self.session, timeline))
                    sources.append((folder / "galaxy_meeting.sqlite3", point["written_ns"]))
                checkpoint = point["parent"]
            return sources[::-1]

    def _cut(self, date, written):
        # Files can arrive several ticks late. Walk only the tail since the previous save.
        from .agents import ROLE_OF, session_key
        cursors = dict(self.head.get("inherited", {}))
        for country in self.store.items("empires/" + self.session):
            for role in ROLE_OF:
                cursors[session_key(self.scope, int(country), role)] = 0
        if not self.path.is_file():
            return cursors
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.execute("BEGIN")
            keys = db.execute("SELECT conversation_id FROM conversations WHERE conversation_id LIKE ?",
                              ("%-" + suffix(self.scope),))
            for (key,) in keys:
                rows = db.execute("SELECT id, metadata_json, created_at FROM messages WHERE conversation_id=? ORDER BY id DESC",
                                  (key,))
                cursors[key] = 0
                for seq, raw, created in rows:
                    info = json.loads(raw)
                    recorded = info.get("recorded_ns") or datetime.fromisoformat(created).timestamp() * 1e9
                    if recorded > written:
                        continue
                    if info.get("game_date") and date_key(info["game_date"]) > date_key(date):
                        continue
                    cursors[key] = seq
                    break
        return cursors

    def confirm(self, save, source, written, *, reload, timeline, world):
        """A load follows a known save's parents. Never guess a parent from a game date."""
        digest, date = save.identity.sha256, save.game_date
        galaxy = read_save_galaxy_uuid(save.identity.path)
        file_id = hashlib.sha256(f"{source.resolve()}:{written}:{digest}".encode()).hexdigest()
        checkpoints = "agent_checkpoint/" + self.session
        files = "agent_save/" + self.session
        with self.lock:
            head = self.head
            same = head.get("file_id") == file_id
            if same and not reload:
                return self.timeline
            known = self.store.get(files, file_id)
            other_world = galaxy and head.get("galaxy_uuid") and head["galaxy_uuid"] != galaxy
            fork = reload or known or other_world
            if fork:
                # A renamed copy can be recovered by content when its origin is unambiguous.
                if not known:
                    matches = self.store.get(files, digest, [])
                    if len(matches) == 1:
                        known = matches[0]
                origin = self.store.get(checkpoints, known) if known else None
                self.timeline = max(timeline, self.timeline + 1)
                inherited = {k: v for k, v in origin["cursors"].items() if v} if origin else {}
                head = {"timeline": self.timeline, "inherited": inherited,
                        "checkpoint_id": known, "game_date": date, "file_id": file_id,
                        "galaxy_uuid": galaxy}
                if origin:
                    self.store.put_many([("agent_head", self.session, head), (files, file_id, known)])
                    self.head = head
                    return self.timeline
            ident = hashlib.sha256(f"{self.scope}:{file_id}".encode()).hexdigest()
            cursors = {} if fork else self._cut(date, written)
            point = {"checkpoint_id": ident, "parent": head.get("checkpoint_id"), "timeline": self.timeline,
                     "session_id": self.session, "galaxy_uuid": galaxy, "sha256": digest,
                     "world": world, "game_date": date, "written_ns": written, "file_id": file_id, "cursors": cursors}
            head = {"timeline": self.timeline, "checkpoint_id": ident, "game_date": date,
                    "galaxy_uuid": galaxy, "file_id": file_id, "inherited": head.get("inherited", {})}
            matches = self.store.get(files, digest, [])
            self.store.put_many([(checkpoints, ident, point), (files, file_id, ident),
                                 (files, digest, [*matches, ident]), ("agent_head", self.session, head)])
            self.head = head
            return self.timeline

    def unbound(self, timeline):
        """The running world rewound without an identified load. It has no proven ancestors."""
        with self.lock:
            self.timeline = timeline
            self.head = {"timeline": timeline, "file_id": self.head.get("file_id")}
            self.store.put("agent_head", self.session, self.head)


class Chat(ConversationStore):
    """Only the current branch can grow. Inherited ranges never include later parent writes."""
    def __init__(self, history, key):
        self.history = history
        self.scope = history.scope
        prefix = key.rsplit("-", 1)[0] + "-"
        self.parents = {k: v for k, v in history.head.get("inherited", {}).items() if k.startswith(prefix) and v}
        super().__init__(history.path, conversation_id=key)

    def _rows(self, *, after_id=0, application_id=None):
        if not self.parents:
            return super()._rows(after_id=after_id, application_id=application_id)
        ranges = {**self.parents, self.conversation_id: 2**63-1}
        with self._connect() as db:
            rows = db.execute("""SELECT m.* FROM json_each(?) AS r CROSS JOIN messages AS m
                                 WHERE m.conversation_id=r.key AND m.id>? AND m.id<=r.value ORDER BY m.id""",
                              (json.dumps(ranges), after_id))
            return [row for row in rows if self._row_matches_application(row, application_id)]

    def append(self, *args, metadata=None, **kwargs):
        history = self.history
        live = history.service.live_clock()
        with history.lock:
            if self.scope != history.scope or history is not history.service.agent_history:
                raise InterruptedError("The game loaded another timeline")
            head = history.head
            date = (live or {}).get("game_date") or history.service.observations.game_date
            floor = head.get("game_date")
            if floor and (not date or date_key(date) < date_key(floor)):
                date = floor
            stamp = {"timeline": history.timeline, "checkpoint_id": head.get("checkpoint_id"),
                     "game_date": date, "recorded_ns": recorded_ns()}
            return super().append(*args, metadata={**(metadata or {}), **stamp}, **kwargs)
