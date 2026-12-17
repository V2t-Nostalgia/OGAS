"""Embedded diplomacy service with durable meetings, notes, and triggers."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from .context import (
    Commitment,
    CommitmentState,
    CountryIdentity,
    IdentityControl,
    MeetingSettings,
    PolicyDocument,
    PoliticalRelation,
    RelationState,
    SourceRef,
)
from .system.agreementExecution import ConfirmedAgreementEffect, ExecutionTerms
from .mail.base import PoliticalEntityRef, RoomSession, entity_refs
from .mail.diplomacy.DiplomaticNote import (
    DeclarationNote,
    DeclarationPayload,
    DeclarationType,
    DiplomaticNote,
    JointPublicationNote,
    JointPublicationType,
    MessageNote,
    MessagePayload,
    ProposalNote,
    ProposalPayload,
    ResponseNote,
    ResponsePayload,
    UltimatumNote,
    UltimatumPayload,
    VisibilityRange,
)
from .mail.meeting.MeetingRequest import MeetingRequest, MeetingRequestUrgencyLevel
from .mail.types import mail_adaptor
from .meeting.base import Meeting, MeetingMode, MeetingStatus
from .meeting.service import DraftStatus, MeetingService
from .system.gameDate import GameDate
from .system.systemAction import (
    NoteDeliveryState,
    WarActionOutbox,
)
from .transport import (
    RoomTransport,
    TransportError,
    TransportUnsupported,
)


class DiplomacyError(ValueError):
    pass


class DiplomacyPermissionError(PermissionError):
    pass


class ProcessWriteDenied(DiplomacyPermissionError):
    """Current process admission failed, rather than a political permission."""


class SessionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    start_date: GameDate
    countries: list[CountryIdentity] = Field(min_length=2)
    claimable_countries: list[dict] = Field(default_factory=list)
    settings: MeetingSettings = Field(default_factory=MeetingSettings)
    policies: dict[str, str] = Field(default_factory=dict)


class GalaxyMeetingService:
    """Deterministic business owner; model inference remains outside this module."""

    def __init__(
        self,
        storage_path: str | Path | None = None,
        transport: RoomTransport | None = None,
        write_allowed=None,
        participant_allowed=None,
        game_effects=True,
    ):
        self._write_allowed = write_allowed
        self._participant_allowed = participant_allowed
        self.game_effects = game_effects
        self.storage_path = str(storage_path) if storage_path else ":memory:"
        self.transport = transport
        self.db = sqlite3.connect(self.storage_path, check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, state TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS messages (
                seq INTEGER PRIMARY KEY, session_id TEXT NOT NULL, room_id TEXT NOT NULL,
                event_id TEXT NOT NULL, content TEXT NOT NULL,
                UNIQUE(session_id, room_id, event_id));
            CREATE TABLE IF NOT EXISTS archives (
                id TEXT PRIMARY KEY, session_id TEXT NOT NULL, content TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS commitments (
                id TEXT PRIMARY KEY, session_id TEXT NOT NULL, country_id TEXT NOT NULL,
                data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS agreement_acceptances (
                id TEXT PRIMARY KEY, session_id TEXT NOT NULL, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS relations (
                id TEXT PRIMARY KEY, session_id TEXT NOT NULL, from_country_id TEXT NOT NULL,
                to_country_id TEXT NOT NULL, data TEXT NOT NULL);
            """
        )
        self.meeting_service = MeetingService()
        self.game_actions = WarActionOutbox(self.db)
        self.session_id: str | None = None
        self.start_date: GameDate | None = None
        self.current_date: GameDate | None = None
        self.paused = False
        self.status = "unconfigured"
        self.identities: dict[str, CountryIdentity] = {}
        self.settings = MeetingSettings()
        self.policies: list[PolicyDocument] = []
        self.room_records: dict[str, dict] = {}
        self.notes: list[dict] = []
        self.signed_documents: list[dict] = []
        self.outbox: dict[str, dict] = {}
        self.triggers: dict[str, dict] = {}
        self.read_cursors: dict[str, int] = {}
        self.annual_cursor = 0
        self.chat_batches: dict[str, dict] = {}
        self.window_cursors = {"1": 0, "2": 0}
        self.emergency_uses: dict[str, dict] = {}
        self.lobby_room_id: str | None = None
        self.sync_cursor: str | None = None
        self.poll_error: str | None = None
        self._poll_task: asyncio.Task | None = None
        self._poll_lock = asyncio.Lock()
        self._lock = asyncio.Lock()
        self._load_current()

    @property
    def mode(self) -> str:
        if getattr(self.transport, "identity", None) == "ogas-local":
            return "local"
        if self.transport is None:
            return "local-offline"
        return "local-memory"

    def _load_current(self) -> None:
        row = self.db.execute("SELECT value FROM meta WHERE key='current_session'").fetchone()
        if row:
            self._load_session(row["value"])

    def _load_session(self, session_id: str) -> None:
        row = self.db.execute("SELECT state FROM sessions WHERE id=?", (session_id,)).fetchone()
        if row is None:
            raise DiplomacyError("saved diplomacy session is missing")
        state = json.loads(row["state"])
        self.session_id = session_id
        self.start_date = GameDate.model_validate(state["start_date"])
        self.current_date = GameDate.model_validate(state["current_date"])
        self.paused = state["paused"]
        self.status = state["status"]
        self.identities = {
            item.country_id: item for item in map(CountryIdentity.model_validate, state["identities"])
        }
        self.settings = MeetingSettings.model_validate(state["settings"])
        self.policies = [PolicyDocument.model_validate(item) for item in state.get("policies", [])]
        self.meeting_service.restore(state["meeting_service"])
        self.meeting_service.game_date = self.current_date
        for name in (
            "room_records",
            "notes",
            "signed_documents",
            "outbox",
            "triggers",
            "read_cursors",
            "chat_batches",
            "window_cursors",
            "emergency_uses",
            "sync_cursor",
        ):
            setattr(self, name, state.get(name, getattr(self, name)))
        self.annual_cursor = state.get("annual_cursor", 0)
        self.lobby_room_id = state.get("lobby_room_id")

    def configure_session(self, config: SessionConfig) -> dict:
        """Trusted coordinator input. A desktop request cannot call this method."""
        self._check_write()
        ids = [country.country_id for country in config.countries]
        mxids = [country.mxid for country in config.countries if country.mxid]
        if len(ids) != len(set(ids)) or len(mxids) != len(set(mxids)):
            raise DiplomacyError("country and identity handles must be unique")
        if self.session_id and self.session_id != config.session_id:
            if self.status != "ended":
                raise DiplomacyError("end the current Game Session before configuring another")
            raise DiplomacyError("open a new service for a new Game Session")
        if self.start_date and self.start_date != config.start_date:
            raise DiplomacyError("the opening GameDate cannot change within a session")
        if self.status in {"ending", "ended"}:
            return self.session_summary()
        self.session_id = config.session_id
        self.start_date = config.start_date
        self.current_date = self.current_date or config.start_date
        self.identities = {country.country_id: country.model_copy(deep=True) for country in config.countries}
        self.settings = config.settings.model_copy(deep=True)
        self.status = "active"
        self.meeting_service.game_date = self.current_date
        for country_id, text in config.policies.items():
            self._identity(str(country_id))
            if not any(
                policy.country_id == str(country_id)
                and policy.text == text
                and policy.effective_from <= self.current_date
                and (policy.effective_to is None or self.current_date <= policy.effective_to)
                for policy in self.policies
            ):
                self.set_policy(
                    str(country_id),
                    text,
                    effective_from=self.current_date,
                    effective_to=None,
                    provenance=SourceRef(kind="session_config", reference=str(country_id)),
                )
        self.save()
        return self.session_summary()

    def add_countries(self, countries: list[CountryIdentity]) -> None:
        new = [row for row in countries if row.country_id not in self.identities]
        if new:
            self._require_active()
            self._check_write()
            self.identities.update((row.country_id, row) for row in new)
            self.save()

    def save(self) -> None:
        if not self.session_id or not self.start_date or not self.current_date:
            return
        state = {
            "start_date": self.start_date.model_dump(mode="json"),
            "current_date": self.current_date.model_dump(mode="json"),
            "paused": self.paused,
            "status": self.status,
            "identities": [item.model_dump(mode="json") for item in self.identities.values()],
            "settings": self.settings.model_dump(mode="json"),
            "policies": [item.model_dump(mode="json") for item in self.policies],
            "meeting_service": self.meeting_service.snapshot(),
            "room_records": self.room_records,
            "notes": self.notes,
            "signed_documents": self.signed_documents,
            "outbox": self.outbox,
            "triggers": self.triggers,
            "read_cursors": self.read_cursors,
            "annual_cursor": self.annual_cursor,
            "chat_batches": self.chat_batches,
            "window_cursors": self.window_cursors,
            "emergency_uses": self.emergency_uses,
            "lobby_room_id": self.lobby_room_id,
            "sync_cursor": self.sync_cursor,
        }
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO sessions VALUES (?,?)",
                (self.session_id, json.dumps(state, ensure_ascii=False)),
            )
            self.db.execute(
                "INSERT OR REPLACE INTO meta VALUES ('current_session',?)", (self.session_id,)
            )

    def close(self) -> None:
        if self._poll_task is not None:
            self._poll_task.cancel()
            self._poll_task = None
        self.save()
        self.db.close()

    def session_summary(self) -> dict:
        return {
            "session_id": self.session_id,
            "lobby_room_id": self.lobby_room_id,
            "status": self.status,
            "mode": self.mode,
            "game_date": self.current_date.model_dump() if self.current_date else None,
            "paused": self.paused,
            "identities": [item.model_dump(mode="json") for item in self.identities.values()],
        }

    def _require_active(self) -> None:
        if self.status != "active":
            raise DiplomacyError("diplomacy is not active for this Game Session")

    def _check_write(self) -> None:
        # The platform supplies a fresh native check. Standalone users retain
        # their own policy.
        if self._write_allowed is not None:
            try:
                allowed = self._write_allowed()
            except Exception as exc:
                raise ProcessWriteDenied("Current process guard unavailable") from exc
            if not allowed:
                raise ProcessWriteDenied("Process guard denied diplomacy mutation")

    def _identity(self, country_id: str) -> CountryIdentity:
        try:
            return self.identities[country_id]
        except KeyError:
            raise DiplomacyPermissionError("unknown country identity") from None

    def _identity_by_mxid(self, mxid: str) -> CountryIdentity:
        for identity in self.identities.values():
            if identity.mxid == mxid:
                return identity
        raise DiplomacyPermissionError("identity handle is not bound to a country")

    def _require_transport(self) -> RoomTransport:
        self._check_write()
        if self.transport is None:
            raise TransportError("no diplomacy transport is configured")
        return self.transport

    async def ensure_lobby(self, name: str = "Galaxy Hall") -> str:
        self._require_active()
        self._check_write()
        transport = self._require_transport()
        members = sorted(item.mxid for item in self.identities.values() if item.mxid and self._participating(item))
        room_id = await transport.ensure_lobby(self.session_id or "", name, members)
        self._check_write()
        self.lobby_room_id = room_id
        self.room_records[room_id] = {
            "game_session_id": self.session_id,
            "kind": "lobby",
            "name": name,
            "members": members,
        }
        self.save()
        return room_id

    def set_settings(self, **changes) -> MeetingSettings:
        self._check_write()
        self.settings = MeetingSettings.model_validate({**self.settings.model_dump(), **changes})
        self.save()
        return self.settings.model_copy(deep=True)

    async def end_session(self) -> dict:
        """Trusted operator entrypoint; never exposed to country model actions."""
        async with self._lock:
            self._check_write()
            if self.status == "ended":
                return self.session_summary()
            if not self.session_id:
                raise DiplomacyError("no configured session")
            self.status = "ending"
            self.save()
            for key, entry in self.outbox.items():
                if entry["status"] in {"sending", "uncertain"}:
                    note = mail_adaptor.validate_python(entry["mail"])
                    sender = entity_refs(note.fromPoliticalEntityRef)[0]
                    country = self._identity_by_mxid(sender.mxid).country_id
                    result = await self.reconcile_delivery(country, key)
                    if result["status"] != "sent":
                        raise DiplomacyError("session ending waits for uncertain delivery reconciliation")
                elif entry["status"] == "pending":
                    entry["status"] = "cancelled"
            for draft in self.meeting_service.drafts.values():
                if draft.status in {DraftStatus.DRAFT, DraftStatus.APPROVED, DraftStatus.PUBLISHING}:
                    draft.status = DraftStatus.CANCELLED
                    self.meeting_service._draft_event(draft, "GAME_SESSION_ENDED", "operator")
            self.save()
            for meeting in self.meeting_service.meetings.values():
                if meeting.meeting_status in {MeetingStatus.COMPLETED, MeetingStatus.CANCELLED}:
                    continue
                if meeting.room_id:
                    meeting.meeting_status = MeetingStatus.CLOSING
                    self.save()
                    await self._archive_meeting(meeting.meeting_session_id)
                    if meeting.mode == MeetingMode.FORMAL:
                        await self._require_transport().dissolve_room(meeting.room_id)
                    self._check_write()
                    meeting.meeting_status = MeetingStatus.COMPLETED
                else:
                    meeting.meeting_status = MeetingStatus.CANCELLED
                self.save()
            for room_id, record in self.room_records.items():
                archive_id = f"room:{self.session_id}:{room_id}"
                if self.db.execute("SELECT 1 FROM archives WHERE id=?", (archive_id,)).fetchone():
                    continue
                raw = await self._require_transport().archive_messages(room_id, record.get("archive_start"), None)
                self._check_write()
                with self.db:
                    self.db.execute("INSERT INTO archives VALUES (?,?,?)", (
                        archive_id, self.session_id,
                        json.dumps({"room": {"room_id": room_id, **record}, "room_events": raw}, ensure_ascii=False),
                    ))
            self.status = "ended"
            self.save()
            return self.session_summary()

    def set_policy(
        self,
        country_id: str,
        text: str,
        *,
        effective_from: GameDate,
        effective_to: GameDate | None,
        provenance: SourceRef,
        revision: int = 1,
    ) -> PolicyDocument:
        self._check_write()
        self._identity(country_id)
        document = PolicyDocument(
            country_id=country_id,
            text=text,
            effective_from=effective_from,
            effective_to=effective_to,
            provenance=provenance,
            revision=revision,
        )
        self.policies.append(document)
        self.save()
        return document.model_copy(deep=True)

    def active_policy(self, country_id: str) -> PolicyDocument | None:
        self._identity(country_id)
        if self.current_date is None:
            return None
        active = [
            policy
            for policy in self.policies
            if policy.country_id == country_id
            and policy.effective_from <= self.current_date
            and (policy.effective_to is None or self.current_date <= policy.effective_to)
        ]
        return max(active, key=lambda item: (item.effective_from, item.revision), default=None)

    async def update_game_date(self, current_date: GameDate, *, paused: bool = False) -> None:
        async with self._lock:
            self._check_write()
            self._require_active()
            if self.start_date is None or current_date < self.start_date:
                raise DiplomacyError("GameDate precedes the session start")
            self.current_date = current_date
            self.paused = paused
            self.meeting_service.game_date = current_date
            if self.session_id and self.game_effects:
                self.game_actions.sync_due(self.session_id, current_date)
            await self.schedule_meetings()
            self.schedule_annual_reviews()
            self.save()

    def _emergency_keys(self, meeting: Meeting) -> list[str]:
        if self.settings.emergency_scope == "session":
            return ["session"]
        if self.settings.emergency_scope == "requester":
            return [meeting.chairman_mxid or ""]
        if self.settings.emergency_scope == "participants":
            return sorted(item.mxid for item in meeting.participants)
        return []

    def _emergency_allowed(self, meeting: Meeting) -> bool:
        keys = self._emergency_keys(meeting)
        if not keys or self.settings.emergency_start is None or self.current_date is None:
            return False
        chain = self.meeting_service.chains.get(meeting.meeting_session_id)
        if self.settings.emergency_start == "request" and chain and chain.beginning_gamedate is None:
            return False
        day = self.current_date.ordinal()
        return all(
            key not in self.emergency_uses
            or self.emergency_uses[key]["meeting"] == str(meeting.meeting_session_id)
            or day - self.emergency_uses[key]["day"] >= 1080
            for key in keys
        )

    def _record_emergency(self, meeting: Meeting) -> None:
        chain = self.meeting_service.chains.get(meeting.meeting_session_id)
        date = (
            chain.beginning_gamedate
            if self.settings.emergency_start == "request" and chain
            else self.current_date
        )
        for key in self._emergency_keys(meeting):
            self.emergency_uses[key] = {"day": date.ordinal(), "meeting": str(meeting.meeting_session_id)}

    async def schedule_meetings(self) -> None:
        self._check_write()
        if self.status != "active" or self.current_date is None:
            return
        allocated: list[UUID] = []
        elapsed = self.current_date.days_since(self.start_date)
        for urgency, period, divisor in ((1, 60, 6), (2, 120, 4)):
            capacity = max(1, (len(self.identities) + divisor - 1) // divisor)
            for window in range(self.window_cursors[str(urgency)] + 1, elapsed // period + 1):
                boundary = self.start_date.ordinal() + window * period
                eligible = [
                    meeting
                    for meeting in self.meeting_service.meetings.values()
                    if meeting.urgency == urgency
                    and meeting.meeting_status == MeetingStatus.SCHEDULED
                    and meeting.accepted_game_day is not None
                    and meeting.accepted_game_day <= boundary
                ]
                eligible.sort(key=lambda item: item.accepted_game_day or 0)
                for meeting in eligible[:capacity]:
                    meeting.scheduled_window = window
                    meeting.meeting_status = MeetingStatus.CONVENING
                    allocated.append(meeting.meeting_session_id)
                self.window_cursors[str(urgency)] = window
        allocated.extend(
            meeting.meeting_session_id
            for meeting in self.meeting_service.meetings.values()
            if meeting.urgency == 0
            and meeting.meeting_status == MeetingStatus.ACCEPTED
            and self._emergency_allowed(meeting)
        )
        for meeting_id in allocated:
            await self.open_formal_meeting(meeting_id)
        self.save()

    async def open_formal_meeting(self, meeting_id: UUID) -> Meeting:
        self._check_write()
        meeting = self.meeting_service.meetings[meeting_id]
        if meeting.meeting_status == MeetingStatus.ACTIVE:
            return meeting.model_copy(deep=True)
        if meeting.meeting_status not in {MeetingStatus.ACCEPTED, MeetingStatus.CONVENING}:
            raise DiplomacyError("meeting is not eligible to convene")
        transport = self._require_transport()
        participants = sorted(item.mxid for item in meeting.participants)
        room_id = await transport.ensure_room(
            session_id=self.session_id or "",
            kind="formal",
            operation=f"formal:{meeting_id}",
            name=f"Diplomatic meeting: {meeting.topic[:60]}",
            members=participants,
        )
        self._check_write()
        meeting.room_id = room_id
        meeting.meeting_status = MeetingStatus.CONVENING
        self.room_records[room_id] = {
            "game_session_id": self.session_id,
            "kind": "formal",
            "meeting_session_id": str(meeting_id),
            "members": participants,
            "archive_start": self.room_records.get(room_id, {}).get("archive_start"),
        }
        await self.refresh_meeting_members(meeting_id)
        self.save()
        return meeting.model_copy(deep=True)

    async def refresh_meeting_members(self, meeting_id: UUID) -> Meeting:
        self._check_write()
        meeting = self.meeting_service.meetings[meeting_id]
        if not meeting.room_id or meeting.meeting_status != MeetingStatus.CONVENING:
            return meeting.model_copy(deep=True)
        joined = await self._require_transport().room_members(meeting.room_id)
        self._check_write()
        meeting.joined_mxids = joined
        participants = {item.mxid for item in meeting.participants}
        if participants.issubset(joined):
            token = await self._require_transport().timeline_token(meeting.room_id)
            self._check_write()
            meeting = self.meeting_service.activate_formal_meeting(meeting_id, meeting.room_id)
            self.room_records[meeting.room_id]["archive_start"] = token
        self.save()
        return meeting.model_copy(deep=True)

    def schedule_annual_reviews(self) -> None:
        self._check_write()
        if self.current_date is None:
            return
        year = self.current_date.days_since(self.start_date) // 360
        for window in range(self.annual_cursor + 1, year + 1):
            for country in sorted(self.identities.values(), key=lambda item: item.country_id):
                if country.control != IdentityControl.LLM:
                    continue
                context = self.political_context(country.country_id)
                context["year_window"] = window
                context["through_seq"] = self._max_seq()
                self._add_trigger(
                    f"annual:{window}:{country.country_id}", country.country_id, "annual_review", context
                )
            self.annual_cursor = window

    def _max_seq(self) -> int:
        row = self.db.execute(
            "SELECT COALESCE(MAX(seq),0) FROM messages WHERE session_id=?", (self.session_id,)
        ).fetchone()
        return int(row[0])

    def _add_trigger(self, key: str, country_id: str, kind: str, context: dict) -> None:
        if not self._participating(self._identity(country_id)):
            return
        if key in self.triggers:
            return
        self.triggers[key] = {
            "id": key,
            "country_id": country_id,
            "kind": kind,
            "context": json.loads(json.dumps(context, ensure_ascii=False)),
            "status": "pending",
            "results": {},
            "created_at": datetime.now(UTC).isoformat(),
        }

    def pending_triggers(self, country_id: str) -> list[dict]:
        self._require_active()
        identity = self._identity(country_id)
        if not self._participating(identity):
            return []
        pending: list[dict] = []
        for trigger in self.triggers.values():
            if trigger["country_id"] != country_id or trigger["status"] != "pending":
                continue
            if trigger["kind"] == "meeting_discussion":
                meeting = self.meeting_service.meetings[UUID(trigger["context"]["meeting_session_id"])]
                if meeting.meeting_status != MeetingStatus.ACTIVE:
                    continue
            item = json.loads(json.dumps(trigger, ensure_ascii=False))
            policy = self.active_policy(country_id)
            item["country"] = identity.model_dump(mode="json")
            item["policy"] = policy.model_dump(mode="json") if policy else None
            pending.append(item)
        return pending

    async def finish_trigger(self, trigger_id: str, country_id: str, actions: list[dict]) -> dict:
        self._require_active()
        self._check_write()
        trigger = self.triggers.get(trigger_id)
        if trigger is None or trigger["country_id"] != country_id:
            raise DiplomacyPermissionError("trigger does not belong to this country")
        identity = self._identity(country_id)
        if identity.control != IdentityControl.LLM:
            raise DiplomacyPermissionError("model triggers are not assigned to this country")
        if trigger["status"] == "complete":
            return json.loads(json.dumps(trigger["results"]))
        if trigger["kind"] == "meeting_discussion":
            meeting = self.meeting_service.meetings[UUID(trigger["context"]["meeting_session_id"])]
            if meeting.meeting_status != MeetingStatus.ACTIVE:
                raise DiplomacyError("meeting discussion has ended")
        if not isinstance(actions, list):
            raise DiplomacyError("trigger actions must be a list")
        if "actions" in trigger and trigger["actions"] != actions:
            raise DiplomacyError("a delivered trigger result cannot be replaced")
        async with self._lock:
            self._check_write()
            trigger["actions"] = json.loads(json.dumps(actions, ensure_ascii=False))
            self.save()
            for index, action in enumerate(actions):
                self._check_write()
                key = str(index)
                if key in trigger["results"]:
                    continue
                payload = dict(action)
                payload.pop("country_id", None)
                payload.pop("actor_mxid", None)
                payload["request_id"] = str(
                    uuid5(NAMESPACE_URL, f"{self.session_id}|{trigger_id}|{index}")
                )
                try:
                    payload["trigger_id"] = trigger_id
                    result = await self._execute_action(country_id, payload)
                    trigger["results"][key] = {"ok": True, **result}
                except ProcessWriteDenied:
                    raise
                except Exception as exc:  # noqa: BLE001 - each trigger action reports independently.
                    trigger["results"][key] = {"ok": False, "error": str(exc)}
                self.save()
            self._check_write()
            trigger["status"] = "complete"
            prefix = "annual" if trigger["kind"] == "annual_review" else trigger["context"].get("room_id", "batch")
            cursor = f"{prefix}:{country_id}"
            self.read_cursors[cursor] = max(
                self.read_cursors.get(cursor, 0), int(trigger["context"].get("through_seq", 0))
            )
            self.save()
        return json.loads(json.dumps(trigger["results"]))

    async def execute_action(self, country_id: str, payload: dict) -> dict:
        self._require_active()
        async with self._lock:
            self._check_write()
            result = await self._execute_action(country_id, payload)
        if payload.get("action") == "send_text" and result.get("status") == "sent":
            await self.record_room_event({
                "type": "message", "room_id": payload["room_id"],
                "event_id": result["event_id"], "sender": self._identity(country_id).mxid,
                "content": {"msgtype": "text", "body": payload["content"]},
            })
        elif result.get("status") == "sent" and result.get("mail_id") in self.outbox:
            entry = self.outbox[result["mail_id"]]
            note = mail_adaptor.validate_python(entry["mail"])
            await self.record_room_event({
                "type": "message", "room_id": entry["room_id"],
                "event_id": entry["event_id"], "sender": entity_refs(note.fromPoliticalEntityRef)[0].mxid,
                "content": entry["content"],
            })
        return result

    def _participating(self, identity: CountryIdentity) -> bool:
        return self._participant_allowed is None or self._participant_allowed(identity.country_id)

    def _require_participant(self, identity: CountryIdentity) -> None:
        if not self._participating(identity):
            raise DiplomacyPermissionError("This empire is not connected to Galaxy Meeting.")

    async def _execute_action(self, country_id: str, payload: dict) -> dict:
        self._check_write()
        identity = self._identity(country_id)
        self._require_participant(identity)
        action = payload.get("action")
        if not action:
            raise DiplomacyError("action is required")
        if action in {"game_action_result", "game_actions.result", "game_actions.pending"}:
            raise DiplomacyPermissionError(
                "game action acknowledgement is a trusted bridge operation"
            )
        if action == "mail_submit":
            mail = mail_adaptor.validate_python(payload["mail"])
            return await self._submit_mail(mail, identity)
        if action == "mail_send":
            mail = self._build_mail(payload, identity)
            return await self._submit_mail(mail, identity)
        if action == "send_text":
            return await self._send_text(payload, identity)
        if action == "mail_retry":
            # Reconcile first; an uncertain transport result is never a resend instruction.
            return await self.reconcile_delivery(country_id, str(payload["mail_id"]))
        if action == "meeting_speech_limit":
            meeting = self.meeting_service.set_speech_limit(
                UUID(payload["meeting_session_id"]), identity.mxid, payload["limit"]
            )
            self.save()
            return meeting.model_dump(mode="json")
        if action == "ad_hoc_communique":
            room_id = payload["room_id"]
            for item in payload["signatories"]:
                self._require_participant(self._identity(item))
            members = {self._identity(item).mxid for item in payload["signatories"]}
            record = self.room_records.get(room_id, {})
            if (identity.mxid not in members or len(members) != 2
                    or members != set(record.get("members", []))
                    or record.get("kind") == "lobby" or record.get("dissolved")):
                raise DiplomacyPermissionError("an ad-hoc communique requires its two-party private room")
            meeting = self.meeting_service.create_ad_hoc_meeting(
                [self._identity(item).political_ref() for item in payload["signatories"]], room_id
            )
            return await self._meeting_action(country_id, "joint_draft_create", {
                **payload, "meeting_session_id": str(meeting.meeting_session_id),
                "publication_type": "joint_communique",
            })
        if action == "meeting_request":
            mail = self._build_meeting_request(payload, identity)
            return await self._submit_mail(mail, identity)
        if action == "meeting_invite_response":
            if not isinstance(payload.get("accept"), bool):
                raise DiplomacyError("accept must be boolean")
            return await self.respond_to_invitation(
                UUID(payload["meeting_session_id"]), country_id, payload["accept"]
            )
        if action == "meeting_refresh":
            meeting = self.meeting_service.meetings[UUID(payload["meeting_session_id"])]
            if identity.mxid not in {item.mxid for item in meeting.participants}:
                raise DiplomacyPermissionError("not a meeting participant")
            return (await self.refresh_meeting_members(meeting.meeting_session_id)).model_dump(mode="json")
        if action in {"joint_draft_create", "joint_draft_revise", "joint_draft_approve", "joint_draft_reject", "joint_draft_cancel", "joint_draft_publish", "meeting_complete"}:
            return await self._meeting_action(country_id, action, payload)
        if action == "commitment_record":
            return self.record_commitment(country_id, payload)
        if action == "commitment_update":
            return self.update_commitment(country_id, payload)
        if action == "relation_set":
            return self.set_relation(country_id, payload)
        raise DiplomacyError(f"unknown diplomacy action: {action}")

    def _request_uuid(self, payload: dict) -> UUID:
        value = payload.get("request_id") or payload.get("requestId")
        return UUID(value) if value else uuid4()

    def _build_mail(self, payload: dict, identity: CountryIdentity) -> DiplomaticNote:
        recipient_ids = payload.get("recipients") or payload.get("recipient_country_ids")
        if not recipient_ids:
            raise DiplomacyError("at least one recipient is required")
        recipients = [self._identity(item).political_ref() for item in recipient_ids]
        visibility = VisibilityRange(payload.get("visibility", "private"))
        common = {
            "id": self._request_uuid(payload),
            "fromPoliticalEntityRef": [identity.political_ref()],
            "toPoliticalEntityRef": recipients,
            "selectedRoom": RoomSession(room="pending"),
            "content": payload.get("content", ""),
            "visibility": visibility,
            "replyTo": UUID(payload["reply_to"]) if payload.get("reply_to") else None,
        }
        message_type = payload.get("msg_type", "message")
        details = payload.get("payload", {})
        if message_type == "message":
            return MessageNote(**common, payload=MessagePayload.model_validate(details))
        if message_type == "proposal":
            return ProposalNote(**common, payload=ProposalPayload.model_validate(details))
        if message_type == "response":
            return ResponseNote(**common, payload=ResponsePayload.model_validate(details))
        if message_type == "declaration":
            return DeclarationNote(**common, payload=DeclarationPayload.model_validate(details))
        if message_type == "ultimatum":
            return UltimatumNote(**common, payload=UltimatumPayload.model_validate(details))
        raise DiplomacyError(f"unsupported diplomatic note type: {message_type}")

    def _build_meeting_request(self, payload: dict, identity: CountryIdentity) -> MeetingRequest:
        recipient_ids = payload.get("recipients")
        if not recipient_ids:
            raise DiplomacyError("at least one meeting participant is required")
        recipients = [self._identity(item).political_ref() for item in recipient_ids]
        return MeetingRequest(
            id=self._request_uuid(payload),
            fromPoliticalEntityRef=[identity.political_ref()],
            toPoliticalEntityRef=recipients,
            selectedRoom=RoomSession(room="pending"),
            content=payload.get("content", ""),
            urgency=MeetingRequestUrgencyLevel(int(payload.get("urgency", 2))),
        )

    def validate_mail(self, mail: DiplomaticNote | MeetingRequest, actor: CountryIdentity) -> None:
        issuers = entity_refs(mail.fromPoliticalEntityRef)
        if len(issuers) != 1 or issuers[0] != actor.political_ref():
            raise DiplomacyPermissionError("sender does not match the authorized country")
        if isinstance(mail, JointPublicationNote):
            raise DiplomacyPermissionError("joint publications use the signature workflow")
        recipients = entity_refs(mail.toPoliticalEntityRef)
        self._require_participant(actor)
        if not self.game_effects and isinstance(mail, DeclarationNote):
            raise DiplomacyPermissionError("In-game execution is not supported yet.")
        if any(recipient not in [item.political_ref() for item in self.identities.values()] for recipient in recipients):
            raise DiplomacyPermissionError("recipient is not a configured diplomacy identity")
        for recipient in recipients:
            self._require_participant(self._identity_by_mxid(recipient.mxid))
        if getattr(mail, "visibility", None) == VisibilityRange.PRIVATE and len(recipients) != 1:
            raise DiplomacyError("private notes require exactly one bilateral recipient; public notes can address multiple recipients")
        if isinstance(mail, ResponseNote):
            target = self.response_target(mail)
            if (isinstance(target, ProposalNote) and self._agreement_terms(target) is not None
                    and mail.payload.decision.value == 'accept' and mail.payload.counterTerms is not None):
                raise DiplomacyError('acceptance cannot replace the original execution terms')
        if isinstance(mail, ProposalNote):
            self._agreement_terms(mail)

    async def _submit_mail(self, mail: DiplomaticNote | MeetingRequest, actor: CountryIdentity) -> dict:
        self._check_write()
        self.validate_mail(mail, actor)
        recipients = entity_refs(mail.toPoliticalEntityRef)
        key = str(mail.id)
        if key in self.outbox:
            existing = self.outbox[key].get("mail")
            existing_note = mail_adaptor.validate_python(existing)
            candidate = mail.model_copy(deep=True)
            # Retries are rebuilt with the placeholder room.  Normalize only
            # this transport-assigned field and keep the note content immutable.
            candidate.selectedRoom = existing_note.selectedRoom
            if existing != candidate.model_dump(mode="json"):
                raise DiplomacyError("a delivery id cannot identify different content")
            return {"mail_id": key, "status": self.outbox[key]["status"]}
        if isinstance(mail, MeetingRequest):
            meeting = self._meeting_request_analyze(mail)
        else:
            meeting = None
        room_id = await self._destination_room(mail, actor, recipients)
        self._check_write()
        self.validate_mail(mail, actor)
        mail.selectedRoom = RoomSession(room=room_id)
        content = self._mail_content(mail)
        game_action = None
        if isinstance(mail, DiplomaticNote):
            outcome = self._ingest_game_note(
                mail,
                delivery_state=(
                    NoteDeliveryState.UNCERTAIN
                    if self.transport is not None
                    else NoteDeliveryState.LOCAL
                ),
                strict=True,
            )
            if outcome and outcome.get("status") in {"rejected", "contradictory"}:
                raise DiplomacyError(
                    outcome.get("reason") or "formal note is outside the war protocol"
                )
            if isinstance(mail, (UltimatumNote, ResponseNote)) or (
                isinstance(mail, DeclarationNote)
                and mail.payload.declarationType == DeclarationType.WAR
            ):
                game_action = outcome
        self.outbox[key] = {
            "mail": mail.model_dump(mode="json"),
            "room_id": room_id,
            "content": content,
            "status": "pending",
            "txn_id": f"ogas-diplomacy-{mail.id}",
            "event_id": None,
            "transport": getattr(self.transport, "identity", "none"),
            "error": None,
        }
        self.save()
        result = await self._deliver_mail(key)
        if meeting:
            result["meeting_session_id"] = str(meeting.meeting_session_id)
        if result.get("game_action") is None and game_action is not None:
            result["game_action"] = game_action
        return result

    async def _destination_room(
        self,
        mail: DiplomaticNote | MeetingRequest,
        actor: CountryIdentity,
        recipients: list[PoliticalEntityRef],
    ) -> str:
        self._check_write()
        transport = self.transport
        if transport is None:
            if getattr(mail, "visibility", None) == VisibilityRange.PUBLIC or isinstance(mail, MeetingRequest):
                room_id = f"offline:{self.session_id}:lobby"
                kind = "lobby"
                members = sorted(item.mxid for item in self.identities.values() if item.mxid)
            else:
                if len(recipients) != 1:
                    raise DiplomacyError("private notes require exactly one bilateral recipient")
                participants = sorted([actor.political_ref().mxid, recipients[0].mxid])
                operation = hashlib.sha256("|".join(participants).encode()).hexdigest()
                room_id = f"offline:{self.session_id}:private:{operation}"
                kind = "private"
                members = participants
            self.room_records[room_id] = {
                "game_session_id": self.session_id,
                "kind": kind,
                "members": members,
                "offline": True,
            }
            return room_id
        if getattr(mail, "visibility", None) == VisibilityRange.PUBLIC or isinstance(mail, MeetingRequest):
            if self.lobby_room_id is None:
                await self.ensure_lobby()
            return self.lobby_room_id or ""
        if len(recipients) != 1:
            raise DiplomacyError("private notes require exactly one bilateral recipient")
        participants = sorted([actor.political_ref().mxid, recipients[0].mxid])
        room_id = await transport.ensure_room(
            session_id=self.session_id or "",
            kind="private",
            operation="private:" + hashlib.sha256("|".join(participants).encode()).hexdigest(),
            name=f"{actor.display_name} / {recipients[0].name}",
            members=participants,
        )
        self._check_write()
        self.room_records[room_id] = {
            "game_session_id": self.session_id,
            "kind": "private",
            "members": participants,
            "archive_start": self.room_records.get(room_id, {}).get("archive_start"),
        }
        return room_id

    def _mail_content(self, mail: DiplomaticNote | MeetingRequest) -> dict:
        body = mail.content
        if isinstance(mail, JointPublicationNote):
            body = f"{mail.payload.title}\n\n{mail.content}"
        return {
            "msgtype": "notice",
            "body": body,
            "org.galaxymeeting.mail": mail.model_dump(mode="json"),
            "org.galaxymeeting.delivery_id": str(mail.id),
        }

    @staticmethod
    def _mail_visible(mail, identity: CountryIdentity) -> bool:
        actor = identity.political_ref()
        related = any(ref.uuid == actor.uuid and ref.mxid == actor.mxid for ref in
                      entity_refs(mail.fromPoliticalEntityRef) + entity_refs(mail.toPoliticalEntityRef))
        return related or getattr(mail, "visibility", None) == VisibilityRange.PUBLIC

    async def _deliver_mail(self, key: str) -> dict:
        self._check_write()
        entry = self.outbox[key]
        if entry["status"] == "sent":
            return {"mail_id": key, "status": "sent", "event_id": entry["event_id"]}
        if self.transport is None:
            entry["status"] = "local"
            entry["error"] = None
            self._record_accepted_agreement(mail_adaptor.validate_python(entry["mail"]))
            self.save()
            return {"mail_id": key, "status": "local", "event_id": None}
        entry["status"] = "sending"
        self.save()
        try:
            event_id = await self._require_transport().send_message(
                entry["room_id"], entry["content"], entry["txn_id"]
            )
        except TransportUnsupported as exc:
            entry["status"] = "failed"
            entry["error"] = str(exc)
            if self.game_effects and self.session_id:
                self.game_actions.mark_uncertain(self.session_id, key)
            self.save()
            return {"mail_id": key, "status": "failed", "error": str(exc)}
        except Exception as exc:  # noqa: BLE001 - an uncertain send must stop here.
            entry["status"] = "uncertain"
            entry["error"] = str(exc)
            if self.game_effects and self.session_id:
                self.game_actions.mark_uncertain(self.session_id, key)
            self.save()
            return {"mail_id": key, "status": "uncertain", "error": str(exc)}
        try:
            self._check_write()
        except ProcessWriteDenied as exc:
            # The send may already be accepted. Preserve its identity for later
            # reconciliation, without publishing or scheduling another effect.
            entry.update(status="uncertain", event_id=event_id, error=str(exc))
            self.save()
            return {"mail_id": key, "status": "uncertain", "event_id": event_id, "error": str(exc)}
        entry.update(status="sent", event_id=event_id, error=None)
        mail = mail_adaptor.validate_python(entry["mail"])
        self._record_accepted_agreement(mail)
        delivered_action = None
        if self.game_effects and self.session_id and self.current_date is not None:
            delivered_action = self.game_actions.mark_delivered(
                self.session_id, str(mail.id), self.current_date
            )
        if isinstance(mail, JointPublicationNote):
            self.meeting_service.mark_published(mail.payload.draftId, mail)
        self.save()
        result = {"mail_id": key, "status": "sent", "event_id": event_id}
        if delivered_action is not None:
            result["game_action"] = delivered_action
        return result

    async def reconcile_delivery(self, country_id: str, mail_id: str) -> dict:
        self._check_write()
        identity = self._identity(country_id)
        entry = self.outbox.get(mail_id)
        if entry is None:
            raise DiplomacyError("delivery does not exist")
        sender = entity_refs(mail_adaptor.validate_python(entry["mail"]).fromPoliticalEntityRef)
        if identity.political_ref() not in sender:
            raise DiplomacyPermissionError("only the sender may reconcile this delivery")
        event_id = await self._require_transport().find_delivery(entry["room_id"], mail_id)
        self._check_write()
        if event_id:
            entry.update(status="sent", event_id=event_id, error=None)
            mail = mail_adaptor.validate_python(entry["mail"])
            self._record_accepted_agreement(mail)
            if self.game_effects and self.session_id and self.current_date is not None:
                self.game_actions.mark_delivered(
                    self.session_id, str(mail.id), self.current_date
                )
            if isinstance(mail, JointPublicationNote):
                self.meeting_service.mark_published(mail.payload.draftId, mail)
            self.save()
            return {"mail_id": mail_id, "status": "sent", "event_id": event_id}
        return {"mail_id": mail_id, "status": entry["status"], "error": entry.get("error")}

    async def _send_text(self, payload: dict, actor: CountryIdentity) -> dict:
        self._check_write()
        room_id = payload.get("room_id")
        if not room_id or room_id not in self.room_records:
            raise DiplomacyPermissionError("text send requires an authorized session room")
        record = self.room_records[room_id]
        if actor.mxid not in record.get("members", []):
            raise DiplomacyPermissionError("sender is not a member of this diplomacy room")
        if self._participant_allowed is not None and record["kind"] in {"private", "formal"}:
            for member in record.get("members", []):
                self._require_participant(self._identity_by_mxid(member))
        text = payload.get("content", "").strip()
        if not text:
            raise DiplomacyError("message content is empty")
        request_id = str(self._request_uuid(payload))
        content = {"msgtype": "text", "body": text, "org.galaxymeeting.delivery_id": request_id}
        try:
            event_id = await self._require_transport().send_message(
                room_id, content, f"ogas-text-{request_id}"
            )
        except Exception as exc:  # noqa: BLE001 - an uncertain send must stop here.
            return {"status": "uncertain", "delivery_id": request_id, "error": str(exc)}
        try:
            self._check_write()
        except ProcessWriteDenied as exc:
            return {"status": "uncertain", "delivery_id": request_id, "event_id": event_id, "error": str(exc)}
        return {"status": "sent", "delivery_id": request_id, "event_id": event_id}

    def _meeting_request_analyze(self, mail: MeetingRequest) -> Meeting:
        if mail.id in self.meeting_service.meetings_by_request:
            meeting_id = self.meeting_service.meetings_by_request[mail.id]
            return self.meeting_service.get_meeting(meeting_id)
        meeting = self.meeting_service.register_formal_request(mail)
        if meeting.urgency == 0 and self.settings.emergency_start == "request":
            if not self._emergency_allowed(meeting):
                raise DiplomacyError("emergency meeting policy does not allow this request")
            self._record_emergency(meeting)
        for participant in meeting.participants:
            identity = self._identity_by_mxid(participant.mxid)
            if identity.control == IdentityControl.LLM and participant.mxid != meeting.chairman_mxid:
                self._add_trigger(
                    f"invitation:{mail.id}:{identity.country_id}",
                    identity.country_id,
                    "meeting_invitation",
                    {"meeting": meeting.model_dump(mode="json")},
                )
        self.save()
        return meeting

    async def respond_to_invitation(self, meeting_id: UUID, country_id: str, accept: bool) -> dict:
        self._check_write()
        identity = self._identity(country_id)
        meeting = self.meeting_service.respond_to_invitation(meeting_id, identity.political_ref().mxid, accept)
        stored = self.meeting_service.meetings[meeting_id]
        if meeting.meeting_status == MeetingStatus.ACCEPTED and stored.accepted_game_day is None:
            stored.accepted_game_day = self.current_date.ordinal()
            if stored.urgency != 0:
                stored.meeting_status = MeetingStatus.SCHEDULED
        if stored.meeting_status == MeetingStatus.ACCEPTED and stored.urgency == 0 and self._emergency_allowed(stored):
            await self.open_formal_meeting(meeting_id)
        self.save()
        return self.meeting_service.get_meeting(meeting_id).model_dump(mode="json")

    async def _meeting_action(self, country_id: str, action: str, payload: dict) -> dict:
        self._check_write()
        identity = self._identity(country_id)
        if action == "joint_draft_create":
            meeting_id = UUID(payload["meeting_session_id"]) if payload.get("meeting_session_id") else None
            if meeting_id is not None:
                meeting = self.meeting_service.get_meeting(meeting_id)
                if meeting.room_id != payload.get("room_id"):
                    raise DiplomacyPermissionError("draft must be created in the meeting room")
            signatory_ids = payload.get("signatories") or [country_id]
            for item in signatory_ids:
                self._require_participant(self._identity(item))
            signatories = [self._identity(item).political_ref() for item in signatory_ids]
            if self.lobby_room_id is None:
                await self.ensure_lobby()
            self._check_write()
            room_id = self.lobby_room_id
            draft = self.meeting_service.create_draft(
                actor_mxid=identity.mxid,
                publication_type=JointPublicationType(payload["publication_type"]),
                title=payload["title"],
                body=payload["body"],
                signatories=signatories,
                publication_room=RoomSession(room=room_id),
                meeting_session_id=meeting_id,
                draft_id=self._request_uuid(payload),
            )
        elif action == "joint_draft_revise":
            draft = self.meeting_service.revise_draft(
                UUID(payload["draft_id"]), identity.mxid, title=payload["title"], body=payload["body"]
            )
        elif action == "joint_draft_approve":
            draft = self.meeting_service.approve_draft(
                UUID(payload["draft_id"]),
                identity.mxid,
                revision=int(payload["revision"]),
                document_hash=payload["document_hash"],
            )
        elif action == "joint_draft_reject":
            draft = self.meeting_service.reject_draft(UUID(payload["draft_id"]), identity.mxid)
        elif action == "joint_draft_cancel":
            draft = self.meeting_service.cancel_draft(UUID(payload["draft_id"]), identity.mxid)
        elif action == "joint_draft_publish":
            draft = self.meeting_service.get_draft(UUID(payload["draft_id"]))
            if identity.mxid not in {party.mxid for party in draft.signatories}:
                raise DiplomacyPermissionError("only signatories may publish a joint draft")
            note = self.meeting_service.prepare_publication(UUID(payload["draft_id"]))
            if self.lobby_room_id is None:
                await self.ensure_lobby()
            self._check_write()
            note.selectedRoom = RoomSession(room=self.lobby_room_id or "")
            key = str(note.id)
            self.outbox[key] = {
                "mail": note.model_dump(mode="json"),
                "room_id": self.lobby_room_id,
                "content": self._mail_content(note),
                "status": "pending",
                "txn_id": f"ogas-diplomacy-{note.id}",
                "event_id": None,
                "transport": getattr(self.transport, "identity", "none"),
                "error": None,
            }
            self.save()
            delivery = await self._deliver_mail(key)
            return {"draft_id": str(note.payload.draftId), **delivery}
        elif action == "meeting_complete":
            meeting = await self.complete_meeting(UUID(payload["meeting_session_id"]), identity)
            return meeting.model_dump(mode="json")
        else:
            raise DiplomacyError(f"unknown meeting action: {action}")
        self.save()
        return {
            "draft_id": str(draft.draft_id),
            "meeting_session_id": str(draft.meeting_session_id) if draft.meeting_session_id else None,
            "revision": draft.revision,
            "document_hash": draft.document_hash,
            "status": draft.status.value,
            "approvals": sorted(draft.approvals),
        }

    async def complete_meeting(self, meeting_id: UUID, actor: CountryIdentity) -> Meeting:
        self._check_write()
        self.meeting_service.begin_close(meeting_id, actor.mxid)
        await self._archive_meeting(meeting_id)
        self._check_write()
        stored = self.meeting_service.complete_meeting(meeting_id, actor.mxid)
        if stored.mode == MeetingMode.FORMAL and stored.room_id:
            try:
                await self._require_transport().dissolve_room(stored.room_id)
                self.room_records[stored.room_id]["dissolved"] = True
            except Exception as exc:  # noqa: BLE001 - retain CLOSING for recovery.
                self.room_records[stored.room_id]["closing"] = True
                self.room_records[stored.room_id]["close_error"] = str(exc)
        self.save()
        return stored

    async def _archive_meeting(self, meeting_id: UUID) -> str:
        self._check_write()
        meeting = self.meeting_service.meetings[meeting_id]
        if meeting.archive_ref:
            return meeting.archive_ref
        if not meeting.room_id:
            raise DiplomacyError("meeting has no room to archive")
        transport = self._require_transport()
        record = self.room_records[meeting.room_id]
        start = record.get("archive_start")
        end = await transport.timeline_token(meeting.room_id)
        raw = await transport.archive_messages(meeting.room_id, start, end)
        self._check_write()
        archive_id = str(uuid4())
        document = {
            "meeting": meeting.model_dump(mode="json"),
            "room_events": raw,
            "chain": self.meeting_service.chains[meeting_id].model_dump(mode="json"),
            "drafts": [
                draft.model_dump(mode="json")
                for draft in self.meeting_service.drafts.values()
                if draft.meeting_session_id == meeting_id
            ],
        }
        with self.db:
            self.db.execute(
                "INSERT INTO archives VALUES (?,?,?)",
                (archive_id, self.session_id, json.dumps(document, ensure_ascii=False)),
            )
        meeting.archive_ref = archive_id
        record["archive_end"] = end
        self.save()
        return archive_id

    async def poll_transport_once(self, *, timeout_ms: int = 0) -> dict:
        """Consume one persisted transport sync batch without sending anything."""
        self._require_active()
        transport = self._require_transport()
        async with self._poll_lock:
            self._check_write()
            batch = await transport.sync(self.sync_cursor, timeout_ms=timeout_ms)
            self._check_write()
            processed = 0
            for event in batch.get("events", []):
                await self.record_room_event(event, text=event.get("plaintext"))
                processed += 1
            next_batch = batch.get("next_batch")
            self._check_write()
            if next_batch:
                self.sync_cursor = str(next_batch)
            self.poll_error = None
            self.save()
            return {
                "processed": processed,
                "next_batch": self.sync_cursor,
                "rooms": list(batch.get("rooms", [])),
            }

    async def start_polling(self, *, interval_seconds: float = 2.0, timeout_ms: int = 0) -> None:
        if self._poll_task is not None and not self._poll_task.done():
            return
        if interval_seconds <= 0:
            raise ValueError("poll interval must be positive")
        self._check_write()

        async def loop():
            while self.status == "active":
                try:
                    await self.poll_transport_once(timeout_ms=timeout_ms)
                except asyncio.CancelledError:
                    raise
                except ProcessWriteDenied as exc:
                    self.poll_error = str(exc)
                    return
                except Exception as exc:  # noqa: BLE001 - retain errors for the next UI tick.
                    self.poll_error = str(exc)
                await asyncio.sleep(interval_seconds)

        self._poll_task = asyncio.create_task(loop())

    async def stop_polling(self) -> None:
        task = self._poll_task
        self._poll_task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    async def record_room_event(self, event: dict, *, text: str | None = None) -> None:
        self._require_active()
        async with self._lock:
            self._check_write()
            room_id = event.get("room_id")
            event_id = event.get("event_id")
            sender = event.get("sender")
            record = self.room_records.get(room_id or "")
            if not record or record.get("game_session_id") != self.session_id:
                return
            if event.get("type") == "membership":
                member = event.get("state_key")
                membership = event.get("content", {}).get("membership")
                members = set(record.get("members", []))
                if member in self.identities or member in members:
                    if membership == "join":
                        members.add(member)
                    elif membership in {"leave", "ban"}:
                        members.discard(member)
                    record["members"] = sorted(members)
                meeting_id = record.get("meeting_session_id")
                if meeting_id:
                    try:
                        await self.refresh_meeting_members(UUID(meeting_id))
                    except TransportError:
                        pass
                self.save()
                return
            raw = dict(event)
            if text is not None:
                raw["plaintext"] = text
            inserted = self.db.execute(
                "INSERT OR IGNORE INTO messages(session_id,room_id,event_id,content) VALUES (?,?,?,?)",
                (self.session_id, room_id, event_id, json.dumps(raw, ensure_ascii=False)),
            )
            if not inserted.rowcount:
                self.db.commit()
                return
            seq = int(inserted.lastrowid)
            content = event.get("content", {})
            body = text if text is not None else content.get("body", "")
            if sender not in {item.mxid for item in self.identities.values()} or not body:
                self.db.commit()
                return
            if sender not in record.get("members", []):
                self.db.commit()
                return
            identity = self._identity_by_mxid(sender)
            embedded = content.get("org.galaxymeeting.mail")
            if embedded:
                mail = mail_adaptor.validate_python(embedded)
                issuers = entity_refs(mail.fromPoliticalEntityRef)
                if identity.political_ref() not in issuers:
                    raise DiplomacyPermissionError("embedded diplomacy sender does not match transport sender")
                if not any(note.get("mail", {}).get("id") == str(mail.id) for note in self.notes):
                    self.notes.append(
                        {
                            "mail": mail.model_dump(mode="json"),
                            "received_event_id": event_id,
                            "received_at": datetime.now(UTC).isoformat(),
                        }
                    )
                if isinstance(mail, MeetingRequest):
                    self._meeting_request_analyze(mail)
                self._ingest_game_note(
                    mail, delivery_state=NoteDeliveryState.DELIVERED, strict=False
                )
                self._record_accepted_agreement(mail)
                for recipient in entity_refs(mail.toPoliticalEntityRef):
                    target = self._identity_by_mxid(recipient.mxid)
                    if (target.control == IdentityControl.LLM and self._participating(target)
                            and not isinstance(mail, MeetingRequest)):
                        self._add_trigger(
                            f"mail:{mail.id}:{target.country_id}",
                            target.country_id,
                            "diplomatic_mail",
                            {"mail": mail.model_dump(mode="json"), "room_id": room_id, "through_seq": seq},
                        )
                self.save()
                return
            kind = record.get("kind")
            now = time.time()
            if kind == "formal":
                meeting = self.meeting_service.meetings[UUID(record["meeting_session_id"])]
                if meeting.meeting_status != MeetingStatus.ACTIVE:
                    self.save()
                    return
                key = f"formal:{meeting.meeting_session_id}:{sender}"
                previous = self.chat_batches.get(key)
                if previous and now - previous["last_at"] >= self.settings.speech_merge_seconds:
                    self._flush_batch(key)
                batch = self.chat_batches.setdefault(
                    key,
                    {
                        "kind": "formal",
                        "room_id": room_id,
                        "meeting_session_id": str(meeting.meeting_session_id),
                        "country_id": identity.country_id,
                        "mxid": sender,
                        "messages": [],
                        "characters": 0,
                        "last_at": now,
                    },
                )
                batch["messages"].append(raw)
                batch["characters"] += len(body)
                batch["last_at"] = now
                batch["through_seq"] = seq
                if identity.control == IdentityControl.LLM:
                    self._flush_batch(key)
                self.save()
                return
            if kind not in {"lobby", "private"}:
                self.save()
                return
            if kind == "lobby" and identity.control == IdentityControl.LLM:
                self.save()
                return
            targets = [
                item
                for item in self.identities.values()
                if item.control == IdentityControl.LLM and item.country_id != identity.country_id
            ]
            if kind == "private":
                targets = [item for item in targets if item.mxid in record.get("members", [])]
            for target in targets:
                key = f"{room_id}:{target.country_id}"
                batch = self.chat_batches.setdefault(
                    key,
                    {
                        "room_id": room_id,
                        "country_id": target.country_id,
                        "kind": kind,
                        "messages": [],
                        "characters": 0,
                        "last_at": now,
                    },
                )
                batch["messages"].append(raw)
                batch["characters"] += len(body)
                batch["last_at"] = now
                batch["through_seq"] = seq
                prefix = "hall" if kind == "lobby" else "private"
                count_limit = getattr(self.settings, f"{prefix}_messages")
                char_limit = getattr(self.settings, f"{prefix}_characters")
                if (count_limit is not None and len(batch["messages"]) >= count_limit) or (
                    char_limit is not None and batch["characters"] >= char_limit
                ):
                    self._flush_batch(key)
            self.save()

    def _flush_batch(self, key: str) -> None:
        self._check_write()
        batch = self.chat_batches.pop(key)
        if batch["kind"] == "formal":
            meeting_id = UUID(batch["meeting_session_id"])
            meeting = self.meeting_service.meetings[meeting_id]
            if meeting.meeting_status != MeetingStatus.ACTIVE:
                return
            turn_id = batch["messages"][0]["event_id"]
            if not self.meeting_service.record_speech(meeting_id, batch["mxid"], turn_id):
                return
            targets = [
                item
                for item in self.identities.values()
                if item.control == IdentityControl.LLM
                and item.mxid in {participant.mxid for participant in meeting.participants}
                and item.country_id != batch["country_id"]
            ]
            for target in targets:
                self._add_trigger(
                    f"meeting:{meeting_id}:{turn_id}:{target.country_id}",
                    target.country_id,
                    "meeting_discussion",
                    {
                        "meeting_session_id": str(meeting_id),
                        "room_id": batch["room_id"],
                        "topic": meeting.topic,
                        "messages": batch["messages"],
                        "through_seq": batch["through_seq"],
                    },
                )
            return
        kind = "hall_observation" if batch["kind"] == "lobby" else "private_reply"
        self._add_trigger(
            f"batch:{key}:{batch['through_seq']}",
            batch["country_id"],
            kind,
            {
                "room_id": batch["room_id"],
                "messages": batch["messages"],
                "through_seq": batch["through_seq"],
            },
        )

    def flush_batches(self, now: float | None = None) -> None:
        if self.status != "active":
            return
        now = time.time() if now is None else now
        for key, batch in list(self.chat_batches.items()):
            delay = (
                self.settings.speech_merge_seconds
                if batch["kind"] == "formal"
                else self.settings.private_idle_seconds
            )
            if delay is not None and now - batch["last_at"] >= delay:
                self._flush_batch(key)
        self.save()

    def political_context(self, country_id: str, *, after_seq: int = 0) -> dict:
        identity = self._identity(country_id)
        meetings = [
            meeting
            for meeting in self.meeting_service.meetings.values()
            if identity.political_ref() in meeting.participants
        ]
        visible_rooms = {
            room_id
            for room_id, record in self.room_records.items()
            if record.get("game_session_id") == self.session_id
            and (record.get("kind") == "lobby" or identity.mxid in record.get("members", []))
        }
        messages = []
        for row in self.db.execute(
            "SELECT seq,content FROM messages WHERE session_id=? AND seq>? ORDER BY seq",
            (self.session_id, after_seq),
        ):
            raw = json.loads(row["content"])
            if raw.get("room_id") in visible_rooms:
                messages.append({**raw, "seq": row["seq"]})
        notes = []
        for entry in self.outbox.values():
            note = mail_adaptor.validate_python(entry["mail"])
            # A public draft is private to its sender until delivered.
            if self._mail_visible(note, identity) and (
                entry["status"] == "sent" or identity.political_ref() in note.fromPoliticalEntityRef
            ):
                notes.append({"mail": entry["mail"], "delivery_status": entry["status"]})
        notes.extend(
            item
            for item in self.notes
            if item["mail"]["id"] not in self.outbox
            and self._mail_visible(mail_adaptor.validate_python(item["mail"]), identity)
        )
        policy = self.active_policy(country_id)
        return {
            "game_session_id": self.session_id,
            "game_date": self.current_date.model_dump() if self.current_date else None,
            "country": identity.model_dump(mode="json"),
            "policy": policy.model_dump(mode="json") if policy else None,
            "identities": [item.model_dump(mode="json") for item in self.identities.values()
                           if self._participating(item)],
            "rooms": [{"room_id": key, **self.room_records[key]} for key in sorted(visible_rooms)],
            "drafts": [
                {**draft.model_dump(mode="json"), "document_hash": draft.document_hash}
                for draft in self.meeting_service.drafts.values()
                if identity.mxid in {party.mxid for party in draft.signatories}
            ],
            "game_actions": self.game_actions.list_actions(self.session_id, country_id, include_terminal=True),
            "mail": notes,
            "messages": messages,
            "meetings": [meeting.model_dump(mode="json") for meeting in meetings],
            "chains": [
                self.meeting_service.chains[meeting.meeting_session_id].model_dump(mode="json")
                for meeting in meetings
                if meeting.meeting_session_id in self.meeting_service.chains
            ],
            "commitments": self.list_commitments(country_id, include_counterparties=True),
            "relations": self.list_relations(country_id),
            "signed_documents": self.visible_signed_documents(country_id),
        }

    def record_commitment(self, country_id: str, payload: dict) -> dict:
        self._check_write()
        self._identity(country_id)
        counterparties = payload.get("counterparty_ids") or []
        for counterparty in counterparties:
            self._identity(counterparty)
        provenance = SourceRef.model_validate(payload.get("provenance") or {})
        if provenance.kind == "casual_chat":
            raise DiplomacyError("casual chat is not a political commitment")
        commitment = Commitment(
            commitment_id=UUID(payload["request_id"]) if payload.get("request_id") else uuid4(),
            country_id=country_id,
            counterparty_ids=counterparties,
            text=payload["text"],
            due_game_date=GameDate.model_validate(payload["due_game_date"]) if payload.get("due_game_date") else None,
            provenance=provenance,
            created_game_date=self.current_date,
            execution=payload.get('execution'),
        )
        existing = self.db.execute(
            "SELECT session_id,data FROM commitments WHERE id=?", (str(commitment.commitment_id),)
        ).fetchone()
        if existing:
            stored = Commitment.model_validate_json(existing['data'])
            def content(value):
                row = value.model_dump(mode='json')
                return {k: row.get(k) for k in ('country_id','counterparty_ids','text','due_game_date','execution')} | {
                    'provenance': {k: row['provenance'].get(k) for k in ('kind','reference','detail')}}
            if existing['session_id'] != self.session_id or content(stored) != content(commitment):
                raise DiplomacyError('commitment request ID already belongs to different immutable content')
            return stored.model_dump(mode='json')
        with self.db:
            self.db.execute(
                "INSERT INTO commitments VALUES (?,?,?,?)",
                (
                    str(commitment.commitment_id),
                    self.session_id,
                    country_id,
                    json.dumps(commitment.model_dump(mode="json"), ensure_ascii=False),
                ),
            )
        return commitment.model_dump(mode="json")

    def update_commitment(self, country_id: str, payload: dict) -> dict:
        self._check_write()
        commitment = self._commitment(country_id, payload["commitment_id"])
        state = CommitmentState(payload["state"])
        if commitment.execution is not None and state == CommitmentState.FULFILLED:
            raise DiplomacyError('executable commitments require a platform save-confirmed effect')
        if commitment.state != CommitmentState.ACTIVE:
            raise DiplomacyError("only active commitments can change state")
        commitment.state = state
        evidence = SourceRef.model_validate(payload.get("evidence") or {})
        if evidence.kind == "casual_chat":
            raise DiplomacyError("casual chat is not fulfillment evidence")
        commitment.fulfillment.append(evidence)
        commitment.updated_at = datetime.now(UTC)
        with self.db:
            self.db.execute(
                "UPDATE commitments SET data=? WHERE id=?",
                (json.dumps(commitment.model_dump(mode="json"), ensure_ascii=False), str(commitment.commitment_id)),
            )
        return commitment.model_dump(mode="json")

    def _confirm_commitment_effect(self, confirmation: ConfirmedAgreementEffect) -> dict:
        """Only called by the platform after its Broker/save verifier succeeds."""
        self._check_write()
        effect = ConfirmedAgreementEffect.model_validate(confirmation)
        if effect.session_id != self.session_id:
            raise DiplomacyPermissionError('execution receipt belongs to another session')
        commitment = self._commitment(str(effect.execution.actor_country_id), str(effect.commitment_id))
        if commitment.execution != effect.execution:
            raise DiplomacyPermissionError('execution receipt does not match the immutable commitment terms')
        evidence = SourceRef(kind='native_state' if effect.status == 'confirmed_by_live_read' else 'game_save',
                             reference=effect.observation_sha256, detail=effect.request_id)
        if commitment.state == CommitmentState.FULFILLED:
            if any(r.kind == evidence.kind and r.reference == evidence.reference and r.detail == evidence.detail
                   for r in commitment.fulfillment):
                return commitment.model_dump(mode='json')
            raise DiplomacyError('commitment already has a different fulfillment receipt')
        if commitment.state != CommitmentState.ACTIVE:
            raise DiplomacyError('only active commitments can be fulfilled')
        commitment.state = CommitmentState.FULFILLED
        commitment.fulfillment.append(evidence)
        commitment.updated_at = datetime.now(UTC)
        with self.db:
            self.db.execute('UPDATE commitments SET data=? WHERE id=?',
                            (commitment.model_dump_json(), str(commitment.commitment_id)))
        return commitment.model_dump(mode='json')

    def _commitment(self, country_id: str, commitment_id: str) -> Commitment:
        row = self.db.execute(
            "SELECT data FROM commitments WHERE id=? AND session_id=?", (commitment_id, self.session_id)
        ).fetchone()
        if row is None:
            raise DiplomacyError("commitment does not exist")
        commitment = Commitment.model_validate_json(row["data"])
        if country_id != commitment.country_id and country_id not in commitment.counterparty_ids:
            raise DiplomacyPermissionError("commitment is outside this country's political context")
        return commitment

    def list_commitments(self, country_id: str, *, include_counterparties: bool = False) -> list[dict]:
        rows = self.db.execute(
            "SELECT data FROM commitments WHERE session_id=? ORDER BY rowid", (self.session_id,)
        )
        result = []
        for row in rows:
            commitment = Commitment.model_validate_json(row["data"])
            visible = commitment.country_id == country_id or (
                include_counterparties and country_id in commitment.counterparty_ids
            )
            if visible:
                result.append(commitment.model_dump(mode="json"))
        return result

    def set_relation(self, country_id: str, payload: dict) -> dict:
        self._check_write()
        self._identity(country_id)
        other = payload["to_country_id"]
        self._identity(other)
        relation = PoliticalRelation(
            from_country_id=country_id,
            to_country_id=other,
            state=RelationState(payload["state"]),
            score=int(payload.get("score", 0)),
            provenance=SourceRef.model_validate(payload.get("provenance") or {}),
        )
        old = self.db.execute(
            "SELECT id FROM relations WHERE session_id=? AND from_country_id=? AND to_country_id=?",
            (self.session_id, country_id, other),
        ).fetchone()
        if old:
            relation.relation_id = UUID(old["id"])
        values = (self.session_id, country_id, other, json.dumps(relation.model_dump(mode="json"), ensure_ascii=False))
        with self.db:
            if old:
                self.db.execute(
                    "UPDATE relations SET data=? WHERE id=?", (values[3], old["id"])
                )
            else:
                self.db.execute(
                    "INSERT INTO relations VALUES (?,?,?,?,?)",
                    (str(relation.relation_id), *values),
                )
        return relation.model_dump(mode="json")

    def list_relations(self, country_id: str) -> list[dict]:
        self._identity(country_id)
        rows = self.db.execute(
            "SELECT data FROM relations WHERE session_id=? AND (from_country_id=? OR to_country_id=?) ORDER BY rowid",
            (self.session_id, country_id, country_id),
        )
        return [json.loads(row["data"]) for row in rows]

    def view(self, country_id: str) -> dict:
        identity = self._identity(country_id)
        meetings = [
            meeting.model_dump(mode="json")
            for meeting in self.meeting_service.meetings.values()
            if identity.political_ref() in meeting.participants
        ]
        visible_notes = []
        for entry in self.outbox.values():
            note = mail_adaptor.validate_python(entry["mail"])
            if self._mail_visible(note, identity) and (
                entry["status"] == "sent" or identity.political_ref() in entity_refs(note.fromPoliticalEntityRef)
            ):
                visible_notes.append({"mail": entry["mail"], "status": entry["status"], "event_id": entry.get("event_id")})
        delivered = {item["mail"]["id"]: item for item in visible_notes}
        for item in self.notes:
            if self._mail_visible(mail_adaptor.validate_python(item["mail"]), identity):
                delivered.setdefault(item["mail"]["id"], item)
        visible_notes = list(delivered.values())
        return {
            "mode": self.mode,
            "status": self.status,
            "session_id": self.session_id,
            "settings": self.settings.model_dump(mode="json"),
            "lobby_room_id": self.lobby_room_id,
            "game_date": self.current_date.model_dump() if self.current_date else None,
            "paused": self.paused,
            "country": identity.model_dump(mode="json"),
            "identities": [item.model_dump(mode="json") for item in self.identities.values()],
            "meetings": meetings,
            "drafts": [
                {**draft.model_dump(mode="json"), "document_hash": draft.document_hash}
                for draft in self.meeting_service.drafts.values()
                if identity.mxid in {party.mxid for party in draft.signatories}
            ],
            "rooms": [
                {"room_id": room_id, **record}
                for room_id, record in self.room_records.items()
                if identity.mxid in record.get("members", [])
                or room_id == self.lobby_room_id
            ],
            "archives": [
                json.loads(row["content"])
                for meeting in self.meeting_service.meetings.values()
                if identity.political_ref() in meeting.participants and meeting.archive_ref
                for row in self.db.execute(
                    "SELECT content FROM archives WHERE id=? AND session_id=?",
                    (meeting.archive_ref, self.session_id),
                )
            ],
            "room_archives": [document for row in self.db.execute(
                "SELECT content FROM archives WHERE session_id=? AND id LIKE 'room:%'", (self.session_id,),
            ) if identity.mxid in (document := json.loads(row["content"])).get("room", {}).get("members", [])],
            "notes": visible_notes,
            "messages": [json.loads(row["content"]) for row in self.db.execute(
                "SELECT room_id,content FROM messages WHERE session_id=? ORDER BY seq DESC LIMIT 500",
                (self.session_id,),
            ) if identity.mxid in self.room_records.get(row["room_id"], {}).get("members", [])],
            "commitments": self.list_commitments(country_id, include_counterparties=True),
            "relations": self.list_relations(country_id),
            "signed_documents": self.visible_signed_documents(country_id),
            "policy": self.active_policy(country_id).model_dump(mode="json") if self.active_policy(country_id) else None,
            "political_context": self.political_context(country_id),
        }

    def _game_action_identities(self) -> dict[str, CountryIdentity]:
        return {
            identity.mxid: identity
            for identity in self.identities.values()
            if identity.mxid
        }

    def response_target(self, mail):
        """Resolve delivered or explicitly offline-local mail without changing state."""
        if mail.replyTo is None:
            raise DiplomacyError("a response must name its reply target")
        target = self.outbox.get(str(mail.replyTo))
        if target is not None and target["status"] not in {"sent", "local"}:
            raise DiplomacyError("response target has not been delivered")
        if target is None:
            target = next((item for item in self.notes if item["mail"]["id"] == str(mail.replyTo)), None)
        if target is None:
            raise DiplomacyError("response target is not a known delivered note")
        note = mail_adaptor.validate_python(target["mail"])
        if any(p not in [i.political_ref() for i in self.identities.values()]
               for p in entity_refs(mail.fromPoliticalEntityRef) + entity_refs(mail.toPoliticalEntityRef)):
            raise DiplomacyPermissionError("response includes an unrecognized full political identity")
        if (not all(p in entity_refs(note.toPoliticalEntityRef) for p in entity_refs(mail.fromPoliticalEntityRef))
                or entity_refs(mail.toPoliticalEntityRef) != entity_refs(note.fromPoliticalEntityRef)):
            raise DiplomacyError("response parties do not match the referenced note")
        return note

    def _agreement_terms(self, proposal: ProposalNote):
        """Interpret only the fixed schema, never prose or arbitrary effect names."""
        raw = proposal.payload.terms.get('ogas_execution')
        if raw is None:
            return None
        terms = TypeAdapter(ExecutionTerms).validate_python(raw)
        parties = [self._identity(str(country)).political_ref() for country in
                   (terms.actor_country_id, terms.target_country_id)]
        if (entity_refs(proposal.fromPoliticalEntityRef) != parties[:1]
                or entity_refs(proposal.toPoliticalEntityRef) != parties[1:]):
            raise DiplomacyPermissionError('execution proposal must name its exact bilateral countries')
        return terms

    def _record_accepted_agreement(self, response):
        """Trusted delivery hook. Political consent creates no game authority."""
        if not isinstance(response, ResponseNote) or response.payload.decision.value != 'accept':
            return None
        proposal = self.response_target(response)
        if not isinstance(proposal, ProposalNote):
            return None
        terms = self._agreement_terms(proposal)
        if terms is None:
            return None
        commitment_id = str(uuid5(NAMESPACE_URL,
            f'ogas-accepted-agreement:{self.session_id}:{proposal.id}'))
        # A later delivery reconciliation must recover the same accepted record,
        # even after the offer's expiry. An unaccepted expired offer cannot enter.
        proof = self.db.execute('SELECT data FROM agreement_acceptances WHERE id=? AND session_id=?',
                                (commitment_id, self.session_id)).fetchone()
        if proof:
            return self._commitment(str(terms.actor_country_id), commitment_id).model_dump(mode='json')
        if self.current_date is None or self.current_date > proposal.payload.expiresAfter:
            return None
        if response.payload.counterTerms is not None:
            raise DiplomacyError('acceptance cannot replace the original execution terms')
        for country in (terms.actor_country_id, terms.target_country_id):
            self._require_participant(self._identity(str(country)))
        record = self.record_commitment(str(terms.actor_country_id), {
            'request_id': commitment_id, 'counterparty_ids': [str(terms.target_country_id)],
            'text': proposal.content, 'execution': terms.model_dump(mode='json'),
            'provenance': {'kind': 'accepted_formal_proposal', 'reference': str(proposal.id),
                           'detail': f'acceptance:{response.id}'},
        })
        with self.db:
            self.db.execute('INSERT INTO agreement_acceptances VALUES (?,?,?)',
                (commitment_id, self.session_id, json.dumps({
                    'proposal_id': str(proposal.id), 'acceptance_id': str(response.id),
                    'execution_digest': terms.digest(),
                    'accepted_game_date': self.current_date.model_dump(mode='json')})))
        return record

    def _accepted_execution_commitments(self, country_id: str) -> list[dict]:
        """Platform-only intents with delivery-proven bilateral acceptance."""
        self._identity(country_id)
        result = []
        visible = {item['commitment_id']: item for item in
                   self.list_commitments(country_id, include_counterparties=True)}
        for row in self.db.execute('SELECT id,data FROM agreement_acceptances WHERE session_id=?',
                                   (self.session_id,)):
            commitment = Commitment.model_validate(visible[row['id']]) if row['id'] in visible else None
            if commitment is None or commitment.state != CommitmentState.ACTIVE:
                continue
            proof = json.loads(row['data'])
            if commitment.execution is None or commitment.execution.digest() != proof['execution_digest']:
                raise DiplomacyError('accepted execution terms no longer match their delivery proof')
            result.append({'commitment': commitment.model_dump(mode='json'), 'acceptance': proof})
        return result

    def _ingest_game_note(
        self,
        mail: DiplomaticNote,
        *,
        delivery_state: NoteDeliveryState,
        strict: bool,
    ) -> dict | None:
        if not self.game_effects or not self.session_id or self.current_date is None:
            return None
        if isinstance(mail, ProposalNote):
            self._agreement_terms(mail)
        if isinstance(mail, ResponseNote):
            try:
                target = self.response_target(mail)
            except (DiplomacyError, DiplomacyPermissionError) as error:
                if strict:
                    raise
                return {"status": "rejected", "reason": str(error)}
            if not isinstance(target, UltimatumNote):
                return {"status": "ignored", "reason": "political response outside the war protocol"}
        return self.game_actions.ingest_note(
            self.session_id,
            mail,
            self._game_action_identities(),
            delivery_state=delivery_state,
            current_date=self.current_date,
            strict=strict,
        )

    def pending_game_actions(self, country_id: str) -> list[dict]:
        self._require_active()
        self._identity(country_id)
        if self.game_effects and self.session_id and self.current_date is not None:
            self._check_write()
            self.game_actions.sync_due(self.session_id, self.current_date)
        if not self.session_id:
            return []
        return self.game_actions.list_actions(self.session_id, country_id)

    def record_game_action_result(
        self, country_id: str, action_id: str, result: dict
    ) -> dict:
        self._require_active()
        self._identity(country_id)
        if not self.session_id:
            raise DiplomacyError("no active diplomacy session")
        return self.game_actions.record_result(
            self.session_id, country_id, action_id, result
        )

    def visible_signed_documents(self, country_id: str) -> list[dict]:
        identity = self._identity(country_id)
        result = [item for item in self.signed_documents
                  if country_id in item["signed_by_country_ids"]
                  or country_id in item.get("recipient_country_ids", [])]
        # Project the canonical, already validated publications; never promote drafts.
        for draft_id, note in self.meeting_service.publications.items():
            if not self._mail_visible(note, identity):
                continue
            draft = self.meeting_service.drafts[draft_id]
            result.append({"document_id": str(note.id), "document": note.model_dump(mode="json"),
                           "signed_by_country_ids": [self._identity_by_mxid(p.mxid).country_id for p in draft.signatories],
                           "revision": draft.revision, "signature_verified": True,
                           "verification_kind": "authenticated_independent_revision_approvals",
                           "signature": draft.document_hash, "native_effect_verified": False,
                           "provenance": {"kind": "galaxy_meeting_publication", "reference": str(draft_id)}})
        return result

    def ingest_signed_documents(self, country_id: str, documents: list[dict]) -> dict:
        """Import verified-form metadata from the trusted harness without inferring policy."""
        self._check_write()
        self._identity(country_id)
        imported: list[str] = []
        for raw in documents:
            document_id = str(raw["document_id"])
            signers = [str(item) for item in raw.get("signed_by_country_ids", [])]
            recipients = [str(item) for item in raw.get("recipient_country_ids", [])]
            if not signers:
                raise DiplomacyError("signed document metadata requires at least one signer")
            for item in [*signers, *recipients]:
                self._identity(item)
            if country_id not in signers and country_id not in recipients:
                raise DiplomacyPermissionError("document metadata is outside this country's context")
            if not raw.get("signature"):
                raise DiplomacyError("signed document metadata requires a signature reference")
            provenance = SourceRef.model_validate(raw.get("provenance") or {})
            if provenance.kind == "casual_chat":
                raise DiplomacyError("casual chat is not a signed document")
            document = raw["document"]
            encoded = json.dumps(
                {
                    "document": document,
                    "signers": sorted(signers),
                    "recipients": sorted(recipients),
                    "signature": str(raw["signature"]),
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
            existing = next(
                (item for item in self.signed_documents if item["document_id"] == document_id), None
            )
            if existing:
                if existing["document_sha256"] != digest:
                    raise DiplomacyError("document id already names different signed content")
                continue
            self.signed_documents.append(
                {
                    "document_id": document_id,
                    "document_sha256": digest,
                    "document": document,
                    "signed_by_country_ids": signers,
                    "recipient_country_ids": recipients,
                    "signature": str(raw["signature"]),
                    "signature_verified": bool(raw.get("signature_verified", False)),
                    "provenance": provenance.model_dump(mode="json"),
                    "imported_at": datetime.now(UTC).isoformat(),
                }
            )
            imported.append(document_id)
        self.save()
        return {"imported": imported, "count": len(imported)}

    async def recover(self) -> dict:
        self._check_write()
        if self.status == "unconfigured":
            return {"recovered": 0, "pending_triggers": 0}
        self._require_active()
        recovered = 0
        if self.transport is not None:
            for meeting in list(self.meeting_service.meetings.values()):
                if meeting.meeting_status == MeetingStatus.CONVENING:
                    await self.open_formal_meeting(meeting.meeting_session_id)
                    recovered += 1
                elif meeting.meeting_status == MeetingStatus.CLOSING:
                    if meeting.closing_by:
                        actor = self._identity_by_mxid(meeting.closing_by)
                        await self.complete_meeting(meeting.meeting_session_id, actor)
                        recovered += 1
            for key, entry in self.outbox.items():
                if entry["status"] not in {"sent", "uncertain"}:
                    found = await self.transport.find_delivery(entry["room_id"], key)
                    self._check_write()
                    if found:
                        entry.update(status="sent", event_id=found, error=None)
                        recovered += 1
        self.save()
        return {"recovered": recovered, "pending_triggers": sum(1 for item in self.triggers.values() if item["status"] == "pending")}


def create_service(
    storage_path: str | Path | None = None,
    *,
    transport: RoomTransport | None = None,
    write_allowed=None,
    participant_allowed=None,
    game_effects=True,
) -> GalaxyMeetingService:
    return GalaxyMeetingService(storage_path=storage_path, transport=transport,
                                write_allowed=write_allowed, participant_allowed=participant_allowed,
                                game_effects=game_effects)
