"""Scheduler scope for Galaxy Meeting turns of connected desktop AI empires."""

from contextvars import ContextVar

CURRENT_DIALOGUE = ContextVar("current_galaxy_meeting_dialogue", default=None)
WRITE_DENIED = "In-game execution is not supported yet."
PARTICIPANT_REQUIRED = "This empire is not connected to Galaxy Meeting."
READ_TOOLS = frozenset({"inspect_diplomacy_actions", "observe_empire", "political_context"})

ACTIONS = frozenset({
    "mail_send", "send_text",
    "meeting_request", "meeting_invite_response", "meeting_refresh",
    "meeting_speech_limit", "meeting_complete",
    "ad_hoc_communique", "joint_draft_create", "joint_draft_revise",
    "joint_draft_approve", "joint_draft_reject", "joint_draft_cancel",
    "joint_draft_publish",
    "commitment_record", "commitment_update", "relation_set",
})


def allows(action_type, arguments):
    if action_type != "diplomacy_action" or arguments.get("action") not in ACTIONS:
        return False
    return arguments["action"] != "mail_send" or arguments.get("payload", {}).get(
        "msg_type", "message"
    ) in {"message", "proposal", "response", "ultimatum"}
