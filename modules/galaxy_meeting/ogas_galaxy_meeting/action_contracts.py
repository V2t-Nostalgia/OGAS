"""Discoverable contracts for the existing country-scoped business operations."""
from typing import Annotated, Literal, Union
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, create_model

from .context import CommitmentState, RelationState, SourceRef
from .system.agreementExecution import ExecutionTerms
from .mail.diplomacy.DiplomaticNote import (
    DeclarationNote,
    DeclarationPayload,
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
from .mail.meeting.MeetingRequest import MeetingRequestUrgencyLevel
from .system.gameDate import GameDate


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


def model(name, **fields):
    return create_model(name, __base__=Payload, **fields)


Parties = Annotated[list[str], Field(min_length=1, description="Game country_id strings from $POLITICAL_ACTORS.")]
Text = Annotated[str, Field(min_length=1)]
MAIL_PAYLOADS = {"message": MessagePayload, "proposal": ProposalPayload,
                 "response": ResponsePayload, "declaration": DeclarationPayload,
                 "ultimatum": UltimatumPayload}
MailVariants = tuple(model(
    f"{kind.title()}Action", msg_type=(Literal[kind], kind), recipients=(Parties, ...),
    content=(str, ""), visibility=(VisibilityRange, VisibilityRange.PRIVATE),
    reply_to=((UUID, Field(description="ID of the delivered note being answered")) if kind == "response" else (UUID | None, None)), payload=(payload, Field(default_factory=payload))
) for kind, payload in MAIL_PAYLOADS.items())
# Use the actual note subtype models; required payload fields are not guessed.
MailAdapter = TypeAdapter(Annotated[Union[MailVariants], Field(discriminator="msg_type")])  # noqa: UP007 - dynamically constructed union
TypedNote = Annotated[MessageNote | ProposalNote | ResponseNote | DeclarationNote | UltimatumNote,
                      Field(discriminator="msgType")]

CONTRACTS = {
    "mail_send": (MailAdapter, "Send a message, proposal, response, declaration or ultimatum. Private notes require exactly one recipient; public notes may address multiple recipients. Sender is authenticated; reply_to references a received note. Formal war notes follow the existing dispute/declaration protocol, never automatic war on expiry."),
    "mail_submit": (model("SubmitNote", mail=(TypedNote, ...)), "Submit a complete typed note including msgType and subtype payload; the service verifies full sender/recipient identities. mail_send builds those identities from country IDs."),
    "send_text": (model("SendText", room_id=(str, ...), content=(Text, ...)), "Communicate in an authorized room. Casual text is not a formal commitment or game rule."),
    "mail_retry": (model("ReconcileMail", mail_id=(UUID, ...)), "Reconcile uncertain delivery; this is not a blind resend."),
    "meeting_request": (model("RequestMeeting", recipients=(Parties, ...), content=(str, ""), urgency=(MeetingRequestUrgencyLevel, MeetingRequestUrgencyLevel.Normal)), "Request a meeting with named participants; emergency status does not authorize HIMA experts."),
    "meeting_invite_response": (model("InvitationResponse", meeting_session_id=(UUID, ...), accept=(bool, ...)), "Independently accept or decline an invitation."),
    "meeting_refresh": (model("RefreshMeeting", meeting_session_id=(UUID, ...)), "Refresh membership of a meeting in which this country participates."),
    "meeting_speech_limit": (model("SpeechLimit", meeting_session_id=(UUID, ...), limit=(int, ...)), "Set the meeting speech limit subject to existing meeting authority."),
    "meeting_complete": (model("CompleteMeeting", meeting_session_id=(UUID, ...)), "Complete and archive a meeting subject to participant authority."),
    "joint_draft_create": (model("CreateDraft", publication_type=(JointPublicationType, ...), title=(Text, ...), body=(Text, ...), signatories=(Parties, ...), meeting_session_id=(UUID | None, None), room_id=(str | None, None)), "Propose a joint document. Each signatory must independently approve the exact revision before publication."),
    "ad_hoc_communique": (model("AdHocCommunique", room_id=(str, ...), signatories=(Annotated[list[str], Field(min_length=2, max_length=2, description="Exactly two country_id strings from $POLITICAL_ACTORS")], ...), title=(Text, ...), body=(Text, ...)), "Propose a communique in an existing two-party private room."),
    "joint_draft_revise": (model("ReviseDraft", draft_id=(UUID, ...), title=(Text, ...), body=(Text, ...)), "Revise a document; previous revision approvals become invalid."),
    "joint_draft_approve": (model("ApproveDraft", draft_id=(UUID, ...), revision=(Annotated[int, Field(ge=1)], ...), document_hash=(str, ...)), "Independently approve a reviewed revision. Copy approval_ref from the current joint-document query; the runtime checks the exact revision and approved content."),
    "commitment_record": (model("RecordCommitment", counterparty_ids=(Parties, ...), text=(Text, ...), due_game_date=(GameDate | None, None), provenance=(SourceRef, ...), execution=(ExecutionTerms | None, None)), "Record a political commitment with a real source and optional structured execution terms. Terms never authorize a write. An enabled platform must separately authorize, quote, submit through Broker and confirm a saved effect before fulfillment."),
    "commitment_update": (model("UpdateCommitment", commitment_id=(UUID, ...), state=(CommitmentState, ...), evidence=(SourceRef, ...)), "Record fulfillment/breach/cancellation with evidence, not an inferred Native effect."),
    "relation_set": (model("SetRelation", to_country_id=(str, ...), state=(RelationState, ...), score=(Annotated[int, Field(ge=-100, le=100)], 0), provenance=(SourceRef, ...)), "Record OGAS political relations; separate from Stellaris relations and treaties."),
}
for action in ("joint_draft_reject", "joint_draft_cancel", "joint_draft_publish"):
    CONTRACTS[action] = (model(action, draft_id=(UUID, ...)), "Operate on an existing document subject to signatory, revision and publication checks.")


def describe(action=None):
    if action is None:
        return {"actions": {name: desc for name, (_, desc) in CONTRACTS.items()},
                "execution": "PlanTask action_type=diplomacy_action, arguments={action,payload}. No read tool executes these operations."}
    payload, description = CONTRACTS[action]
    schema = payload.json_schema() if isinstance(payload, TypeAdapter) else payload.model_json_schema()
    if action == "joint_draft_approve":
        schema["properties"]["approval_ref"] = schema["properties"].pop("document_hash")
        schema["required"] = ["approval_ref" if key == "document_hash" else key for key in schema["required"]]
    result = {"action": action, "description": description, "payload_schema": schema}
    if action in {"mail_send", "mail_submit"}:
        from .system.systemAction import ENFORCE_DEMANDS_WAR_GOAL_ID

        result["formal_war_protocol"] = {
            "ultimatum": {"msg_type": "ultimatum", "payload": {"demands": ["<demand>"],
                "deadline": {"year": 2300, "month": 2, "day": 1}, "consequenceSequence": ["<stated consequence>"]}},
            "response": {"reply_to": "<existing ultimatum UUID>", "payload": {"decision": "accept|reject"}},
            "war_declaration": {"payload": {"declarationType": "war", "parameters": {
                "ultimatum_id": "<existing ultimatum UUID>", "war_goal_id": ENFORCE_DEMANDS_WAR_GOAL_ID}}},
            "rules": ["Use one authenticated sender and one recipient; reference an actually delivered ultimatum.",
                      "Deadline is the last timely response day; acceptance on that date prevents escalation.",
                      "Rejection or a later game date permits the dispute casus belli, subject to authorized game execution.",
                      "Expiry never declares war automatically; a separate war declaration is required.",
                      "Other declarations and political agreements do not automatically execute Native commands."]}
    return result


def describe_dialogue_mail():
    result = describe("mail_send")
    result.pop("formal_war_protocol")
    schema = result["payload_schema"]
    declaration = schema["discriminator"]["mapping"].pop("declaration")
    schema["oneOf"] = [row for row in schema["oneOf"] if row["$ref"] != declaration]
    result["description"] = "Send a message, proposal, response or ultimatum within Galaxy Meeting only. No Stellaris effects."
    return result


def validate(action, payload):
    contract = CONTRACTS[action][0]
    if action == "joint_draft_approve" and "approval_ref" in payload:
        payload = dict(payload)
        if "document_hash" in payload:
            raise ValueError("Provide only one approval reference")
        payload["document_hash"] = payload.pop("approval_ref")
    if action == "mail_send":
        payload = {"msg_type": "message", **payload}
    value = contract.validate_python(payload) if isinstance(contract, TypeAdapter) else contract.model_validate(payload)
    return value.model_dump(mode="json", exclude_unset=True)
