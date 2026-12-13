"""Meeting state and joint diplomatic publication approval.

Pure state machine. Callers must authenticate actors and verify transport room
membership before passing actor_mxid or opening an ad-hoc meeting.
SystemRuntime persists snapshots together with delivery and scheduling state.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from enum import Enum
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, model_validator

from ..mail.base import PoliticalEntityRef, RoomSession, entity_refs
from ..mail.diplomacy.DiplomaticNote import (
    JointPublicationNote,
    JointPublicationPayload,
    JointPublicationType,
    VisibilityRange,
)
from ..mail.meeting.MeetingRequest import MeetingRequest
from ..meeting.base import Meeting, MeetingMode, MeetingStatus
from ..events.base import Event
from ..events.chain import EventChain


class DraftStatus(str, Enum):
    DRAFT = "draft"
    APPROVED = "approved"
    PUBLISHING = "publishing"
    PUBLISHED = "published"
    CANCELLED = "cancelled"


class JointPublicationDraft(BaseModel):
    draft_id: UUID = Field(default_factory=uuid4)
    publication_note_id: UUID = Field(default_factory=uuid4)
    meeting_session_id: UUID | None = None
    publication_type: JointPublicationType
    title: str = Field(min_length=1)
    body: str = Field(min_length=1)
    signatories: list[PoliticalEntityRef] = Field(min_length=2)
    publication_room: RoomSession
    revision: int = Field(default=1, ge=1)
    approvals: dict[str, str] = Field(default_factory=dict)
    rejections: set[str] = Field(default_factory=set)
    status: DraftStatus = DraftStatus.DRAFT
    history: list[dict] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_signatories(self):
        ids = [entity.mxid for entity in self.signatories]
        if len(ids) != len(set(ids)):
            raise ValueError("joint publication signatories must be distinct")
        if self.publication_type == JointPublicationType.COMMUNIQUE and not self.meeting_session_id:
            raise ValueError("joint communiques must reference a Meeting")
        return self

    @property
    def document_hash(self) -> str:
        """Bind each approval to the full publication, not just its body."""
        canonical = json.dumps(
            {
                "draft": str(self.draft_id),
                "meeting": str(self.meeting_session_id) if self.meeting_session_id else None,
                "type": self.publication_type.value,
                "title": self.title,
                "body": self.body,
                "signatories": sorted(
                    (str(entity.uuid), entity.mxid, entity.name)
                    for entity in self.signatories
                ),
                "destination": self.publication_room.room,
                "revision": self.revision,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class MeetingService:
    """A deterministic workflow; performs no transport or external service operations."""

    def __init__(self):
        self.meetings: dict[UUID, Meeting] = {}
        self.meetings_by_request: dict[UUID, UUID] = {}
        self.ad_hoc_by_room: dict[str, UUID] = {}
        self.drafts: dict[UUID, JointPublicationDraft] = {}
        self.publications: dict[UUID, JointPublicationNote] = {}
        self.chains: dict[UUID, EventChain] = {}
        self.game_date = None
        self.sources_ref: list = []

    def snapshot(self) -> dict:
        return {name: {str(key): obj.model_dump(mode="json") for key, obj in getattr(self, name).items()}
                for name in ("meetings", "drafts", "publications", "chains")}

    def restore(self, data: dict) -> None:
        for name, model in (("meetings", Meeting), ("drafts", JointPublicationDraft),
                            ("publications", JointPublicationNote), ("chains", EventChain)):
            setattr(self, name, {UUID(key): model.model_validate(value)
                                for key, value in data.get(name, {}).items()})
        self.meetings_by_request = {m.request_id: key for key, m in self.meetings.items() if m.request_id}
        self.ad_hoc_by_room = {m.room_id: key for key, m in self.meetings.items()
                               if m.mode == MeetingMode.AD_HOC and m.meeting_status != MeetingStatus.COMPLETED}

    def record_event(self, session_id: UUID, subject: str, content: str = "", sources=()) -> None:
        chain = self.chains.setdefault(session_id, EventChain(beginning_gamedate=self.game_date))
        chain.event_chain.append(Event(subject=subject, content=content, gamedate=self.game_date,
                                       sources_ref=[*self.sources_ref, *sources]))

    def _draft_event(self, draft: JointPublicationDraft, action: str, actor: str) -> None:
        draft.history.append({"action": action, "actor": actor, "revision": draft.revision,
                              "document_hash": draft.document_hash, "title": draft.title,
                              "body": draft.body, "at": datetime.now(timezone.utc).isoformat(),
                              "sources_ref": list(self.sources_ref)})
        if draft.meeting_session_id is not None:
            self.record_event(draft.meeting_session_id, action, actor,
                              [f"draft:{draft.draft_id}"])

    def _check_open_draft(self, draft: JointPublicationDraft) -> None:
        if draft.status not in {DraftStatus.DRAFT, DraftStatus.APPROVED}:
            raise ValueError("草案已冻结或终结，不能继续操作")
        if draft.meeting_session_id is not None:
            if self.meetings[draft.meeting_session_id].meeting_status != MeetingStatus.ACTIVE:
                raise ValueError("关联会议未在进行中")

    def get_meeting(self, session_id: UUID) -> Meeting:
        return self.meetings[session_id].model_copy(deep=True)

    def get_draft(self, draft_id: UUID) -> JointPublicationDraft:
        return self.drafts[draft_id].model_copy(deep=True)

    def register_formal_request(self, request: MeetingRequest) -> Meeting:
        existing_id = self.meetings_by_request.get(request.id)
        if existing_id is not None:
            return self.get_meeting(existing_id)

        issuers = entity_refs(request.fromPoliticalEntityRef)
        recipients = entity_refs(request.toPoliticalEntityRef)
        if len(issuers) != 1:
            raise ValueError("formal meeting requires one requesting entity")
        participants = issuers + recipients
        ids = [entity.mxid for entity in participants]
        if len(ids) < 2 or len(ids) != len(set(ids)):
            raise ValueError("meeting participants must be distinct")

        meeting = Meeting(
            request_id=request.id,
            mode=MeetingMode.FORMAL,
            participants=participants,
            chairman_mxid=issuers[0].mxid,
            invitation_approvals={issuers[0].mxid},
            topic=request.content,
            urgency=request.urgency.value,
        )
        self.meetings[meeting.meeting_session_id] = meeting
        self.meetings_by_request[request.id] = meeting.meeting_session_id
        self.record_event(meeting.meeting_session_id, "MEETING_REQUESTED", request.content,
                          [f"mail:{request.id}"])
        return meeting.model_copy(deep=True)

    def respond_to_invitation(self, session_id: UUID, actor_mxid: str, accept: bool) -> Meeting:
        meeting = self.meetings[session_id]
        ids = {entity.mxid for entity in meeting.participants}
        if actor_mxid not in ids:
            raise PermissionError("only invited participants can respond")
        if actor_mxid == meeting.chairman_mxid:
            raise ValueError("the requester already accepted")
        if accept and actor_mxid in meeting.invitation_approvals:
            return meeting.model_copy(deep=True)
        if meeting.mode != MeetingMode.FORMAL or meeting.meeting_status != MeetingStatus.REQUESTED:
            raise ValueError("meeting is not awaiting invitations")

        if not accept:
            meeting.meeting_status = MeetingStatus.REJECTED
        else:
            if actor_mxid in meeting.invitation_approvals:
                return meeting.model_copy(deep=True)
            meeting.invitation_approvals.add(actor_mxid)
            if meeting.invitation_approvals == ids:
                meeting.meeting_status = MeetingStatus.ACCEPTED
                meeting.wait_stage = None
        self.record_event(session_id, "INVITATION_ACCEPTED" if accept else "INVITATION_REJECTED", actor_mxid)
        return meeting.model_copy(deep=True)

    def activate_formal_meeting(self, session_id: UUID, room_id: str) -> Meeting:
        meeting = self.meetings[session_id]
        if meeting.mode != MeetingMode.FORMAL or meeting.meeting_status != MeetingStatus.CONVENING:
            raise ValueError("formal meeting must first be convened")
        if not {p.mxid for p in meeting.participants}.issubset(meeting.joined_mxids):
            raise ValueError("必须全部参与者实际加入会议房间")
        if meeting.room_id != room_id:
            raise ValueError("会议房间不匹配")
        if not room_id:
            raise ValueError("room_id cannot be empty")
        meeting.room_id = room_id
        meeting.meeting_status = MeetingStatus.ACTIVE
        meeting.wait_stage = None
        self.record_event(session_id, "MEETING_STARTED")
        return meeting.model_copy(deep=True)

    def record_speech(self, session_id: UUID, actor_mxid: str, turn_id: str) -> bool:
        meeting = self.meetings[session_id]
        if meeting.meeting_status != MeetingStatus.ACTIVE:
            raise ValueError("会议尚未开始或已结束")
        if actor_mxid not in {p.mxid for p in meeting.participants}:
            raise PermissionError("只有参与者可以发言")
        if meeting.mode == MeetingMode.AD_HOC:
            return True
        key = f"{actor_mxid}|{turn_id}"
        if key in meeting.speech_turns:
            return True
        if meeting.speech_count >= meeting.speech_limit:
            return False
        meeting.speech_turns.add(key)
        meeting.speech_count += 1
        return True

    def set_speech_limit(self, session_id: UUID, actor_mxid: str, limit: int) -> Meeting:
        meeting = self.meetings[session_id]
        if meeting.mode != MeetingMode.FORMAL or actor_mxid != meeting.chairman_mxid:
            raise PermissionError("正式会议主席可调整发言额度")
        if meeting.meeting_status not in {MeetingStatus.REQUESTED, MeetingStatus.ACCEPTED,
                                          MeetingStatus.SCHEDULED, MeetingStatus.CONVENING, MeetingStatus.ACTIVE}:
            raise ValueError("会议已结束")
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise ValueError("发言额度必须为正整数")
        meeting.speech_limit = limit
        return meeting.model_copy(deep=True)

    def create_ad_hoc_meeting(
        self, participants: list[PoliticalEntityRef], room_id: str
    ) -> Meeting:
        """Only call after the transport confirms a private room with these two members."""
        if not room_id:
            raise ValueError("room_id cannot be empty")
        existing_id = self.ad_hoc_by_room.get(room_id)
        if existing_id is not None:
            existing = self.meetings[existing_id]
            if existing.meeting_status == MeetingStatus.ACTIVE:
                if {p.mxid for p in existing.participants} != {p.mxid for p in participants}:
                    raise ValueError("ad-hoc participant mismatch for existing room")
                return existing.model_copy(deep=True)

        meeting = Meeting(
            mode=MeetingMode.AD_HOC,
            meeting_status=MeetingStatus.ACTIVE,
            room_id=room_id,
            participants=participants,
        )
        self.meetings[meeting.meeting_session_id] = meeting
        self.ad_hoc_by_room[room_id] = meeting.meeting_session_id
        self.record_event(meeting.meeting_session_id, "AD_HOC_STARTED")
        return meeting.model_copy(deep=True)

    def begin_close(self, session_id: UUID, actor_mxid: str) -> Meeting:
        meeting = self.meetings[session_id]
        if meeting.meeting_status not in {MeetingStatus.ACTIVE, MeetingStatus.CLOSING}:
            raise ValueError("only active meetings can be completed")
        ids = {p.mxid for p in meeting.participants}
        if actor_mxid not in ids:
            raise PermissionError("only meeting participants can complete it")
        if meeting.mode == MeetingMode.FORMAL and actor_mxid != meeting.chairman_mxid:
            raise PermissionError("the formal chairman closes the meeting")
        if any(d.meeting_session_id == session_id and d.status not in {DraftStatus.PUBLISHED, DraftStatus.CANCELLED}
               for d in self.drafts.values()):
            raise ValueError("请先发表或撤销会议中的全部草案")
        if meeting.meeting_status != MeetingStatus.CLOSING:
            meeting.meeting_status = MeetingStatus.CLOSING
            meeting.closing_by = actor_mxid
            self.record_event(session_id, "MEETING_CLOSING", actor_mxid)
            self.chains[session_id].terminal_date = self.game_date
        return meeting.model_copy(deep=True)

    def complete_meeting(self, session_id: UUID, actor_mxid: str) -> Meeting:
        self.begin_close(session_id, actor_mxid)
        meeting = self.meetings[session_id]
        if not meeting.archive_ref:
            raise ValueError("必须先完成原始对话与事件链归档")
        meeting.meeting_status = MeetingStatus.COMPLETED
        return meeting.model_copy(deep=True)

    def create_draft(
        self,
        *,
        actor_mxid: str,
        publication_type: JointPublicationType,
        title: str,
        body: str,
        signatories: list[PoliticalEntityRef],
        publication_room: RoomSession,
        meeting_session_id: UUID | None = None,
        draft_id: UUID | None = None,
    ) -> JointPublicationDraft:
        if publication_type == JointPublicationType.COMMUNIQUE and meeting_session_id is None:
            raise ValueError("a joint communique requires a Meeting")

        ids = {p.mxid for p in signatories}
        if actor_mxid not in ids and meeting_session_id is None:
            raise PermissionError("only signatories may propose a meetingless statement")
        if meeting_session_id is not None:
            meeting = self.meetings[meeting_session_id]
            if meeting.meeting_status != MeetingStatus.ACTIVE:
                raise ValueError("drafts require an active meeting")
            participants_by_mxid = {p.mxid: p for p in meeting.participants}
            if not ids.issubset(participants_by_mxid):
                raise ValueError("signatories must be meeting participants")
            if any(p != participants_by_mxid[p.mxid] for p in signatories):
                raise ValueError("signatory references must match the meeting roster")
            if actor_mxid not in {p.mxid for p in meeting.participants}:
                raise PermissionError("only participants may create meeting drafts")
            if meeting.mode == MeetingMode.FORMAL and actor_mxid != meeting.chairman_mxid:
                raise PermissionError("formal meeting drafts are coordinated by the chairman")
            if meeting.mode == MeetingMode.AD_HOC and ids != {
                p.mxid for p in meeting.participants
            }:
                raise ValueError("ad-hoc communiques must be signed by both participants")

        if draft_id is not None and draft_id in self.drafts:
            existing = self.get_draft(draft_id)
            if (existing.meeting_session_id, existing.publication_type, existing.title, existing.body,
                existing.signatories, existing.publication_room) != (
                meeting_session_id, publication_type, title, body, signatories, publication_room):
                raise ValueError("同一草案创建编号不能用于不同文书")
            return existing
        draft = JointPublicationDraft(
            draft_id=draft_id or uuid4(),
            meeting_session_id=meeting_session_id,
            publication_type=publication_type,
            title=title,
            body=body,
            signatories=signatories,
            publication_room=publication_room,
        )
        self.drafts[draft.draft_id] = draft
        self._draft_event(draft, "DRAFT_CREATED", actor_mxid)
        return draft.model_copy(deep=True)

    def revise_draft(
        self, draft_id: UUID, actor_mxid: str, *, title: str, body: str
    ) -> JointPublicationDraft:
        draft = self.drafts[draft_id]
        self._check_open_draft(draft)
        if draft.meeting_session_id is not None:
            meeting = self.meetings[draft.meeting_session_id]
            if meeting.meeting_status != MeetingStatus.ACTIVE:
                raise ValueError("closed meetings cannot revise drafts")
            if meeting.mode == MeetingMode.FORMAL and actor_mxid != meeting.chairman_mxid:
                raise PermissionError("only the chairman may revise a formal draft")
        if draft.meeting_session_id is None or self.meetings[draft.meeting_session_id].mode == MeetingMode.AD_HOC:
            if actor_mxid not in {p.mxid for p in draft.signatories}:
                raise PermissionError("only signatories may revise a peer draft")
        if not title.strip() or not body.strip():
            raise ValueError("title and body must not be blank")
        if (title, body) != (draft.title, draft.body):
            draft.title = title
            draft.body = body
            draft.revision += 1
            draft.approvals.clear()
            draft.rejections.clear()
            draft.status = DraftStatus.DRAFT
            self._draft_event(draft, "DRAFT_REVISED", actor_mxid)
        return draft.model_copy(deep=True)

    def approve_draft(
        self, draft_id: UUID, actor_mxid: str, *, revision: int, document_hash: str
    ) -> JointPublicationDraft:
        draft = self.drafts[draft_id]
        self._check_open_draft(draft)
        if actor_mxid not in {p.mxid for p in draft.signatories}:
            raise PermissionError("only signatories may approve")
        if draft.revision != revision or draft.document_hash != document_hash:
            raise ValueError("stale or modified draft; approve the current revision")
        if actor_mxid in draft.rejections:
            raise ValueError("a rejected draft needs a new revision")
        if draft.approvals.get(actor_mxid) == document_hash:
            return draft.model_copy(deep=True)
        draft.approvals[actor_mxid] = document_hash
        if len(draft.approvals) == len(draft.signatories) and not draft.rejections:
            draft.status = DraftStatus.APPROVED
        self._draft_event(draft, "DRAFT_APPROVED", actor_mxid)
        return draft.model_copy(deep=True)

    def reject_draft(self, draft_id: UUID, actor_mxid: str) -> JointPublicationDraft:
        draft = self.drafts[draft_id]
        self._check_open_draft(draft)
        if actor_mxid not in {p.mxid for p in draft.signatories}:
            raise PermissionError("only signatories may reject")
        draft.rejections.add(actor_mxid)
        draft.approvals.pop(actor_mxid, None)
        draft.status = DraftStatus.DRAFT
        self._draft_event(draft, "DRAFT_REJECTED", actor_mxid)
        return draft.model_copy(deep=True)

    def cancel_draft(self, draft_id: UUID, actor_mxid: str, reason: str = "SIGNATURE_WITHDRAWN") -> JointPublicationDraft:
        draft = self.drafts[draft_id]
        if actor_mxid not in {p.mxid for p in draft.signatories}:
            raise PermissionError("只有署名者可以撤签")
        if draft.status == DraftStatus.CANCELLED:
            return draft.model_copy(deep=True)
        self._check_open_draft(draft)
        draft.status = DraftStatus.CANCELLED
        self._draft_event(draft, reason, actor_mxid)
        return draft.model_copy(deep=True)

    def prepare_publication(self, draft_id: UUID) -> JointPublicationNote:
        draft = self.drafts[draft_id]
        if draft.status != DraftStatus.APPROVED:
            raise ValueError("all signatories must approve the same revision")
        if set(draft.approvals) != {p.mxid for p in draft.signatories}:
            raise ValueError("missing signatory approvals")
        if any(value != draft.document_hash for value in draft.approvals.values()):
            raise ValueError("approval hash mismatch")
        if draft.meeting_session_id is not None:
            meeting = self.meetings[draft.meeting_session_id]
            if meeting.meeting_status != MeetingStatus.ACTIVE:
                raise ValueError("the linked meeting is not eligible for publication")

        note = self._build_publication_note(draft)
        # Freeze the document while the async transport delivery is in progress.
        draft.status = DraftStatus.PUBLISHING
        return note

    @staticmethod
    def _build_publication_note(draft: JointPublicationDraft) -> JointPublicationNote:
        return JointPublicationNote(
            id=draft.publication_note_id,
            visibility=VisibilityRange.PUBLIC,
            fromPoliticalEntityRef=draft.signatories,
            toPoliticalEntityRef=[],
            selectedRoom=draft.publication_room,
            content=draft.body,
            payload=JointPublicationPayload(
                publicationType=draft.publication_type,
                title=draft.title,
                body=draft.body,
                meetingSessionId=draft.meeting_session_id,
                draftId=draft.draft_id,
                revision=draft.revision,
                documentHash=draft.document_hash,
            ),
        )

    def mark_published(self, draft_id: UUID, note: JointPublicationNote) -> None:
        draft = self.drafts[draft_id]
        if draft.status != DraftStatus.PUBLISHING:
            raise ValueError("draft is not awaiting publication completion")
        canonical = self._build_publication_note(draft)
        if note.model_dump() != canonical.model_dump():
            raise ValueError("the published document differs from the approved version")
        self.publications[draft_id] = note.model_copy(deep=True)
        draft.status = DraftStatus.PUBLISHED
        self._draft_event(draft, "PUBLICATION_PUBLISHED", "")

    def publication_failed(self, draft_id: UUID, *, definitely_not_sent: bool = False) -> None:
        draft = self.drafts[draft_id]
        # A timeout is not evidence that the transport did not accept the event.
        if draft.status == DraftStatus.PUBLISHING and definitely_not_sent:
            draft.status = DraftStatus.APPROVED
