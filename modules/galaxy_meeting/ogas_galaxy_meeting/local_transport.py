"""Durable in-process communication for an OGAS-owned diplomacy session."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict

from .transport import MemoryMatrixTransport, MemoryRoom


class LocalTransport(MemoryMatrixTransport):
    """Persist room effects before acknowledging them to the domain outbox."""

    identity = "ogas-local"

    def __init__(self, path):
        super().__init__()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS transport (id INTEGER PRIMARY KEY, state TEXT)")
        row = self.db.execute("SELECT state FROM transport WHERE id=1").fetchone()
        if row:
            state = json.loads(row[0])
            for value in state["rooms"]:
                value["members"] = set(value["members"])
                value["invited"] = set(value["invited"])
                room = MemoryRoom(**value)
                self.rooms[room.room_id] = room
            self.deliveries = {(r, d): e for r, d, e in state["deliveries"]}
            self.dissolved = state["dissolved"]

    def _persist(self):
        rooms = []
        for room in self.rooms.values():
            value = asdict(room)
            value["members"] = sorted(room.members)
            value["invited"] = sorted(room.invited)
            rooms.append(value)
        state = {"rooms": rooms, "deliveries": [
            [r, d, e] for (r, d), e in self.deliveries.items()
        ], "dissolved": self.dissolved}
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO transport VALUES (1,?)",
                            (json.dumps(state, ensure_ascii=False),))

    async def ensure_room(self, **kwargs):
        room_id = await super().ensure_room(**kwargs)
        # The service has already checked formal invitations before convening.
        # Local identities do not need an external chat account to join.
        self.rooms[room_id].members.update(kwargs["members"])
        self.rooms[room_id].invited.clear()
        self._persist()
        return room_id

    async def ensure_lobby(self, session_id, name, members):
        room_id = await super().ensure_lobby(session_id, name, members)
        self._persist()
        return room_id

    async def send_message(self, room_id, content, txn_id):
        result = await super().send_message(room_id, content, txn_id)
        self._persist()
        return result

    async def dissolve_room(self, room_id):
        await super().dissolve_room(room_id)
        self._persist()

    def close(self):
        self.db.close()
