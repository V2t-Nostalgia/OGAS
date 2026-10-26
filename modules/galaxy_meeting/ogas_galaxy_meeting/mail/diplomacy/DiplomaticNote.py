from enum import Enum
from typing import Literal
from ...mail.base import PoliticalEntityRef, Mail, entity_refs
from pydantic import BaseModel, ConfigDict, Field, model_validator
from uuid import UUID,uuid4
from ...system.gameDate import GameDate


class DiplomaticMessageType(str, Enum):
    MESSAGE = "message"
    PROPOSAL = "proposal"
    RESPONSE = "response"
    DECLARATION = "declaration"
    ULTIMATUM = "ultimatum"

# class CountryRef(PoliticalEntityRef):
#     entityType: Literal[PoliticalEntityType.COUNTRY] = (
#         PoliticalEntityType.COUNTRY
#     )
#
#     stellarisCountryId: int | None = None
#
# class FederationRef(PoliticalEntityRef):
#     entityType: Literal[PoliticalEntityType.FEDERATION] = (
#         PoliticalEntityType.FEDERATION
#     )
#
#     stellarisFederationId : int | None = None
#
# class InstitutionRef(PoliticalEntityRef):
#     entityType: Literal[PoliticalEntityType.INSTITUTION] = (
#         PoliticalEntityType.INSTITUTION
#     )
#
#     stellarisInstitutionId : int | None = None

class VisibilityRange(str,Enum):
    PRIVATE = "private"
    PUBLIC = "public"

class DiplomaticNote(Mail):
    visibility: VisibilityRange
    mailType: Literal["Diplomatic_note"] = "Diplomatic_note"

    @model_validator(mode="after")
    def validate_countries(self):
        issuers = [entity.mxid for entity in entity_refs(self.fromPoliticalEntityRef)]
        recipients = [entity.mxid for entity in entity_refs(self.toPoliticalEntityRef)]
        if not issuers or len(issuers) != len(set(issuers)):
            raise ValueError("diplomatic senders must be distinct and nonempty")
        if len(recipients) != len(set(recipients)):
            raise ValueError("diplomatic recipients must be distinct")
        if set(issuers) & set(recipients):
            raise ValueError("sender cannot also be a recipient")
        return self

class MessagePayload(BaseModel):
    subject:str | None = None
    topic:str | None = None

class MessageNote(DiplomaticNote):
    msgType:Literal[DiplomaticMessageType.MESSAGE] = (
        DiplomaticMessageType.MESSAGE
    )
    payload:MessagePayload

class ProposalType(str, Enum):
    NON_AGGRESSION = "non_aggression"
    ALLIANCE = "alliance"
    TRADE = "trade"
    CEASEFIRE = "ceasefire"
    OPEN_BORDERS = "open_borders"
    CUSTOM = "custom"

class ProposalPayload(BaseModel):
    proposalType:ProposalType
    terms:dict
    expiresAfter:GameDate

class ProposalNote(DiplomaticNote):
    msgType: Literal[DiplomaticMessageType.PROPOSAL] = (
        DiplomaticMessageType.PROPOSAL
    )
    payload: ProposalPayload

# ============================================================
# Experimental protocol definitions below.
# Semantics have NOT been reviewed/finalized.
# ============================================================

class ResponseDecision(str, Enum):
    ACCEPT = "accept"
    REJECT = "reject"
    COUNTER = "counter"
    ACKNOWLEDGE = "acknowledge"


class ResponsePayload(BaseModel):
    decision: ResponseDecision

    reason: str | None = None
    counterTerms: dict | None = None


class ResponseNote(DiplomaticNote):
    msgType: Literal[DiplomaticMessageType.RESPONSE] = (
        DiplomaticMessageType.RESPONSE
    )

    payload: ResponsePayload

class DeclarationType(str, Enum):
    WAR = "war"
    CLOSE_BORDERS = "close_borders"
    OPEN_BORDERS = "open_borders"
    BREAK_RELATIONS = "break_relations"
    GUARANTEE = "guarantee"
    NEUTRALITY = "neutrality"
    CUSTOM = "custom"


class DeclarationPayload(BaseModel):
    declarationType: DeclarationType

    effectiveAt: GameDate | None = None
    parameters: dict = Field(default_factory=dict)


class DeclarationNote(DiplomaticNote):
    msgType: Literal[DiplomaticMessageType.DECLARATION] = (
        DiplomaticMessageType.DECLARATION
    )

    payload: DeclarationPayload

class UltimatumPayload(BaseModel):
    demands: list[str]

    deadline: GameDate

    consequenceSequence: list[str] #



class UltimatumNote(DiplomaticNote):
    msgType: Literal[DiplomaticMessageType.ULTIMATUM] = (
        DiplomaticMessageType.ULTIMATUM
    )

    payload: UltimatumPayload

class JointPublicationType(str,Enum):
    STATEMENT = "joint_statement"
    COMMUNIQUE = "joint_communique"

class JointPublicationPayload(BaseModel):
    publicationType: JointPublicationType
    title: str = Field(min_length=1)
    body: str = Field(min_length=1)
    meetingSessionId: UUID | None = None
    draftId: UUID
    revision: int = Field(ge=1)
    documentHash: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def require_meeting_for_communique(self):
        if self.publicationType == JointPublicationType.COMMUNIQUE and self.meetingSessionId is None:
            raise ValueError("a joint communique must reference a Meeting")
        return self


class JointPublicationNote(DiplomaticNote):
    msgType: Literal["joint_publication"] = "joint_publication"
    fromPoliticalEntityRef: list[PoliticalEntityRef]
    payload: JointPublicationPayload

    @model_validator(mode="after")
    def validate_joint_publication(self):
        if len(self.fromPoliticalEntityRef) < 2:
            raise ValueError("joint publications require at least two signatories")
        if self.visibility != VisibilityRange.PUBLIC:
            raise ValueError("joint publications must be publicly released")
        if self.content != self.payload.body:
            raise ValueError("publication body and mail content must match")
        return self
