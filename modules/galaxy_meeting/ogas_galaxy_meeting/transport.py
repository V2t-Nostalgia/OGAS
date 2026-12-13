"""Transport boundary for OGAS-owned embedded diplomacy delivery."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Protocol


class TransportError(RuntimeError):
    pass


class TransportUnsupported(TransportError):
    pass


class RoomTransport(Protocol):
    """Only room and delivery effects cross this boundary; business state stays local."""

    identity: str

    async def ensure_lobby(self, session_id: str, name: str, members: list[str]) -> str: ...

    async def ensure_room(
        self,
        *,
        session_id: str,
        kind: str,
        operation: str,
        name: str,
        members: list[str],
    ) -> str: ...

    async def room_members(self, room_id: str) -> set[str]: ...

    async def room_ownership(self, room_id: str) -> dict | None: ...

    async def send_message(self, room_id: str, content: dict, txn_id: str) -> str: ...

    async def find_delivery(self, room_id: str, delivery_id: str) -> str | None: ...

    async def timeline_token(self, room_id: str) -> str: ...

    async def archive_messages(
        self, room_id: str, start: str | None, end: str | None
    ) -> list[dict]: ...

    async def dissolve_room(self, room_id: str) -> None: ...

    async def sync(self, since: str | None, *, timeout_ms: int = 0) -> dict: ...


@dataclass
class MemoryRoom:
    room_id: str
    name: str
    ownership: dict
    members: set[str]
    invited: set[str] = field(default_factory=set)
    events: list[dict] = field(default_factory=list)


class MemoryRoomTransport:
    """Deterministic local transport used by offline tests and previews."""

    identity = "memory-local"

    def __init__(self, service_handle: str = "@ogas:local"):
        self.service_handle = service_handle
        self.rooms: dict[str, MemoryRoom] = {}
        self.deliveries: dict[tuple[str, str], str] = {}
        self.sent: list[dict] = []
        self.created: list[dict] = []
        self.dissolved: list[str] = []

    def _next_room_id(self) -> str:
        return f"!local-{len(self.rooms) + 1}:local"

    async def ensure_lobby(self, session_id: str, name: str, members: list[str]) -> str:
        for room in self.rooms.values():
            if room.ownership.get("session_id") == session_id and room.ownership.get("kind") == "lobby":
                room.members.update(members)
                return room.room_id
        return await self.ensure_room(
            session_id=session_id,
            kind="lobby",
            operation="lobby",
            name=name,
            members=members,
        )

    async def ensure_room(
        self,
        *,
        session_id: str,
        kind: str,
        operation: str,
        name: str,
        members: list[str],
    ) -> str:
        for room in self.rooms.values():
            if room.ownership.get("session_id") == session_id and room.ownership.get("operation") == operation:
                room.members.update(members)
                return room.room_id
        room_id = self._next_room_id()
        ownership = {
            "session_id": session_id,
            "kind": kind,
            "operation": operation,
            "sender": self.service_handle,
        }
        interactive = set(members) | {self.service_handle}
        room = MemoryRoom(
            room_id=room_id,
            name=name,
            ownership=ownership,
            members=interactive if kind == "lobby" else {self.service_handle},
            invited=set() if kind == "lobby" else interactive - {self.service_handle},
        )
        self.rooms[room_id] = room
        self.created.append(dict(ownership, room_id=room_id, name=name, members=sorted(room.members)))
        return room_id

    async def room_members(self, room_id: str) -> set[str]:
        return set(self.rooms[room_id].members)

    async def room_ownership(self, room_id: str) -> dict | None:
        return dict(self.rooms[room_id].ownership)

    async def send_message(self, room_id: str, content: dict, txn_id: str) -> str:
        room = self.rooms[room_id]
        delivery_id = content.get("org.galaxymeeting.delivery_id")
        if delivery_id and (room_id, delivery_id) in self.deliveries:
            return self.deliveries[(room_id, delivery_id)]
        event_id = f"$local-{sum(len(item.events) for item in self.rooms.values()) + 1}"
        room.events.append(
            {
                "event_id": event_id,
                "room_id": room_id,
                "sender": self.service_handle,
                "type": "message",
                "content": json.loads(json.dumps(content)),
            }
        )
        self.sent.append({"room_id": room_id, "content": json.loads(json.dumps(content)), "txn_id": txn_id})
        if delivery_id:
            self.deliveries[(room_id, delivery_id)] = event_id
        return event_id

    async def find_delivery(self, room_id: str, delivery_id: str) -> str | None:
        return self.deliveries.get((room_id, delivery_id))

    async def timeline_token(self, room_id: str) -> str:
        return str(len(self.rooms[room_id].events))

    async def archive_messages(
        self, room_id: str, start: str | None, end: str | None
    ) -> list[dict]:
        room = self.rooms[room_id]
        lower = int(start or 0)
        upper = int(end) if end is not None else len(room.events)
        return [json.loads(json.dumps(event)) for event in room.events[lower:upper]]

    async def dissolve_room(self, room_id: str) -> None:
        self.rooms[room_id].members = {self.service_handle}
        self.dissolved.append(room_id)

    async def sync(self, since: str | None, *, timeout_ms: int = 0) -> dict:
        return {"next_batch": since or "memory-0", "events": [], "rooms": []}

    def join(self, room_id: str, actor_mxid: str) -> None:
        self.rooms[room_id].members.add(actor_mxid)
        self.rooms[room_id].invited.discard(actor_mxid)
