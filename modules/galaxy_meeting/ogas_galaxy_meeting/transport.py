"""Transport boundary for OGAS-owned diplomacy and optional direct Matrix delivery."""

from __future__ import annotations

import asyncio
import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol

ROOM_OWNERSHIP_EVENT = "org.ogas.galaxy_meeting.room"


class TransportError(RuntimeError):
    pass


class TransportAuthError(TransportError):
    pass


class TransportUnavailable(TransportError):
    pass


class TransportUnsupported(TransportError):
    pass


class MatrixTransport(Protocol):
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


class MemoryMatrixTransport:
    """Deterministic local transport used by offline tests and previews."""

    identity = "memory-local"

    def __init__(self, bot_mxid: str = "@ogas:local"):
        self.bot_mxid = bot_mxid
        self.rooms: dict[str, MemoryRoom] = {}
        self.deliveries: dict[tuple[str, str], str] = {}
        self.sent: list[dict] = []
        self.created: list[dict] = []
        self.dissolved: list[str] = []
        self.encrypted: set[str] = set()
        self.accept_all_invites = True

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
            "sender": self.bot_mxid,
        }
        interactive = set(members) | {self.bot_mxid}
        room = MemoryRoom(
            room_id=room_id,
            name=name,
            ownership=ownership,
            members=interactive if kind == "lobby" else {self.bot_mxid},
            invited=set() if kind == "lobby" else interactive - {self.bot_mxid},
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
                "sender": self.bot_mxid,
                "type": "m.room.message",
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
        self.rooms[room_id].members = {self.bot_mxid}
        self.dissolved.append(room_id)

    async def sync(self, since: str | None, *, timeout_ms: int = 0) -> dict:
        return {"next_batch": since or "memory-0", "events": [], "rooms": []}

    def join(self, room_id: str, actor_mxid: str) -> None:
        self.rooms[room_id].members.add(actor_mxid)
        self.rooms[room_id].invited.discard(actor_mxid)


HttpJson = Callable[[str, str, dict | None], Awaitable[dict]]


class DirectMatrixTransport:
    """Small Client-Server API transport; no AstrBot or matrix-nio dependency.

    Encrypted rooms are intentionally refused: retry-safe transaction semantics
    are not supplied by this transport. The outgoing event is never sent twice by
    the runtime when a response is uncertain.
    """

    def __init__(
        self,
        homeserver: str,
        access_token: str,
        user_id: str,
        *,
        http_json: HttpJson | None = None,
        timeout: float = 20,
    ):
        if not homeserver.startswith(("https://", "http://")):
            raise ValueError("Matrix homeserver must be an HTTP(S) URL")
        if not access_token or not user_id.startswith("@"):
            raise ValueError("Matrix access token and full MXID are required")
        self.homeserver = homeserver.rstrip("/")
        self.access_token = access_token
        self.user_id = user_id
        self.timeout = timeout
        self._http_json = http_json
        self.identity = hashlib.sha256(
            f"{self.homeserver}|{self.access_token}".encode()
        ).hexdigest()

    async def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        if self._http_json is not None:
            return await self._http_json(method, path, body)

        def call() -> dict:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
            request = urllib.request.Request(
                self.homeserver + path,
                data=data,
                method=method,
                headers={
                    "Authorization": f"Bearer {self.access_token}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    payload = response.read()
                    return json.loads(payload) if payload else {}
            except urllib.error.HTTPError as exc:
                if exc.code in {401, 403}:
                    raise TransportAuthError("Matrix identity is not authorized") from None
                detail = exc.read().decode("utf-8", errors="replace")[:300]
                raise TransportError(f"Matrix HTTP {exc.code}: {detail}") from None
            except (urllib.error.URLError, TimeoutError) as exc:
                raise TransportUnavailable(str(exc)) from None

        return await asyncio.to_thread(call)

    @staticmethod
    def _room_path(room_id: str, suffix: str = "") -> str:
        return f"/_matrix/client/v3/rooms/{urllib.parse.quote(room_id, safe='')}{suffix}"

    async def _ownership(self, room_id: str) -> dict | None:
        try:
            content = await self._request(
                "GET",
                self._room_path(room_id, f"/state/{ROOM_OWNERSHIP_EVENT}/"),
            )
        except TransportError:
            return None
        return content

    async def ensure_lobby(self, session_id: str, name: str, members: list[str]) -> str:
        joined = await self._request("GET", "/_matrix/client/v3/joined_rooms")
        for room_id in joined.get("joined_rooms", []):
            owner = await self._ownership(room_id)
            if owner and owner.get("session_id") == session_id and owner.get("kind") == "lobby":
                return room_id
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
        ownership = {"session_id": session_id, "kind": kind, "operation": operation}
        body = {
            "name": name,
            "invite": [mxid for mxid in members if mxid != self.user_id],
            "preset": "private_chat",
            "initial_state": [
                {"type": ROOM_OWNERSHIP_EVENT, "state_key": "", "content": ownership}
            ],
        }
        try:
            result = await self._request("POST", "/_matrix/client/v3/createRoom", body)
        except TransportError:
            joined = await self._request("GET", "/_matrix/client/v3/joined_rooms")
            for room_id in joined.get("joined_rooms", []):
                owner = await self._ownership(room_id)
                if owner and all(owner.get(key) == value for key, value in ownership.items()):
                    return room_id
            raise
        room_id = result.get("room_id")
        if not room_id:
            raise TransportError("Matrix createRoom returned no room_id")
        return room_id

    async def room_members(self, room_id: str) -> set[str]:
        result = await self._request("GET", self._room_path(room_id, "/members"))
        return {
            event.get("state_key")
            for event in result.get("chunk", [])
            if event.get("content", {}).get("membership") == "join"
        }

    async def room_ownership(self, room_id: str) -> dict | None:
        owner = await self._ownership(room_id)
        return owner if owner and owner.get("sender", self.user_id) == self.user_id else None

    async def send_message(self, room_id: str, content: dict, txn_id: str) -> str:
        try:
            encrypted = await self._request(
                "GET", self._room_path(room_id, "/state/m.room.encryption/")
            )
        except TransportError:
            encrypted = {}
        if encrypted.get("algorithm"):
            raise TransportUnsupported(
                "encrypted Matrix sending is unsupported by the lightweight transport"
            )
        path = self._room_path(
            room_id,
            f"/send/m.room.message/{urllib.parse.quote(txn_id, safe='')}",
        )
        result = await self._request("PUT", path, content)
        event_id = result.get("event_id")
        if not event_id:
            raise TransportError("Matrix send returned no event_id")
        return event_id

    async def find_delivery(self, room_id: str, delivery_id: str) -> str | None:
        for event in await self.archive_messages(room_id, None, None):
            if (
                event.get("sender") == self.user_id
                and event.get("content", {}).get("org.galaxymeeting.delivery_id") == delivery_id
            ):
                return event.get("event_id")
        return None

    async def timeline_token(self, room_id: str) -> str:
        result = await self._request(
            "GET", self._room_path(room_id, "/messages?dir=b&limit=1")
        )
        return result.get("start", "")

    async def archive_messages(
        self, room_id: str, start: str | None, end: str | None
    ) -> list[dict]:
        cursor = end or await self.timeline_token(room_id)
        events: list[dict] = []
        while cursor and cursor != start:
            query = urllib.parse.urlencode(
                {"from": cursor, "to": start or "", "dir": "b", "limit": 100}
            )
            page = await self._request("GET", self._room_path(room_id, "/messages?") + query)
            events.extend(page.get("chunk", []))
            following = page.get("end")
            if not following or following == cursor:
                break
            cursor = following
        return list(reversed(events))

    async def dissolve_room(self, room_id: str) -> None:
        await self._request("POST", self._room_path(room_id, "/leave"), {})

    async def sync(self, since: str | None, *, timeout_ms: int = 0) -> dict:
        event_filter = json.dumps(
            {
                "room": {
                    "timeline": {
                        "limit": 100,
                        "types": ["m.room.message", "m.room.member"],
                    },
                    "state": {"types": ["m.room.member"]},
                }
            },
            separators=(",", ":"),
        )
        query = {
            "timeout": str(max(0, min(int(timeout_ms), 30000))),
            "filter": event_filter,
        }
        if since:
            query["since"] = since
        result = await self._request(
            "GET", "/_matrix/client/v3/sync?" + urllib.parse.urlencode(query)
        )
        events = []
        room_ids = []
        for room_id, section in result.get("rooms", {}).get("join", {}).items():
            room_ids.append(room_id)
            for event in [
                *section.get("state", {}).get("events", []),
                *section.get("timeline", {}).get("events", []),
            ]:
                if event.get("event_id") and event.get("type") in {
                    "m.room.message",
                    "m.room.member",
                }:
                    events.append({**event, "room_id": room_id})
        return {
            "next_batch": result.get("next_batch"),
            "events": events,
            "rooms": room_ids,
        }
