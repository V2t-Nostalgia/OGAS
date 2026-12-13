from enum import Enum
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, model_validator

from ..mail.base import PoliticalEntityRef


class MeetingMode(str, Enum):
    FORMAL = "formal"
    AD_HOC = "ad_hoc"


class MeetingStatus(str, Enum):
    REQUESTED = "requested"
    SCHEDULED = "scheduled"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    ACCEPTED = "accepted"
    CONVENING = "convening"
    ACTIVE = "active"
    CLOSING = "closing"
    COMPLETED = "completed"


class Meeting(BaseModel):
    request_id: UUID | None = None
    meeting_session_id: UUID = Field(default_factory=uuid4)
    mode: MeetingMode = MeetingMode.FORMAL
    meeting_status: MeetingStatus = MeetingStatus.REQUESTED
    participants: list[PoliticalEntityRef] = Field(default_factory=list)
    chairman_mxid: str | None = None
    room_id: str | None = None
    invitation_approvals: set[str] = Field(default_factory=set)
    topic: str = ""
    urgency: int = Field(default=2, ge=0, le=2)
    joined_mxids: set[str] = Field(default_factory=set)
    accepted_game_day: int | None = None
    scheduled_window: int | None = None
    speech_limit: int = Field(default=30, ge=1)
    speech_count: int = Field(default=0, ge=0)
    speech_turns: set[str] = Field(default_factory=set)
    wait_stage: str | None = None
    wait_elapsed: float = 0
    wait_updated_at: float | None = None
    wait_reminded: bool = False
    wait_timed_out: bool = False
    archive_start: str | None = None
    archive_end: str | None = None
    archive_ref: str | None = None
    closing_by: str | None = None

    @model_validator(mode="after")
    def validate_meeting(self):
        ids = [entity.mxid for entity in self.participants]
        if len(ids) < 2 or len(ids) != len(set(ids)):
            raise ValueError("meeting requires at least two distinct participants")
        if not self.invitation_approvals.issubset(set(ids)):
            raise ValueError("meeting approval contains a non-participant")
        if self.chairman_mxid is not None and self.chairman_mxid not in ids:
            raise ValueError("chairman must be a participant")

        if self.mode == MeetingMode.AD_HOC:
            if len(ids) != 2 or self.chairman_mxid is not None:
                raise ValueError("ad-hoc meetings require exactly two peers, without a chairman")
            if self.request_id is not None or self.meeting_status not in {
                MeetingStatus.ACTIVE, MeetingStatus.CLOSING, MeetingStatus.COMPLETED,
                MeetingStatus.CANCELLED,
            }:
                raise ValueError("ad-hoc meetings must be active or completed without a formal request")

        if self.meeting_status in {MeetingStatus.ACTIVE, MeetingStatus.COMPLETED} and not self.room_id:
            raise ValueError("active/completed meetings require a transport room")
        return self
