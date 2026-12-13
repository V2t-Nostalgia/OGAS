"""Versioned route and discovery metadata shared by the BYOA HTTP and stdio surfaces."""

API = "/api/byoa/v1/"
DELEGATE_API = "/api/byoa/delegate/v1/"
SECTIONS = ("overview", "economy", "research", "military", "diplomacy", "systems", "countries", "pending")
MAX_BODY_BYTES = 16_384
MAX_RESPONSE_BYTES = 524_288
REQUEST_ID = r"^[A-Za-z0-9_.-]{1,80}$"
ACTION_TYPE = r"^[a-z][a-z_0-9]+$"


def _input(properties=None, required=()):
    return {"type": "object", "properties": properties or {},
            "required": list(required), "additionalProperties": False}


# Path entries are relative to API. GET inputs map to query parameters, except
# request_id (the receipt path parameter).
TOOLS = {
    "identity": ("GET", "identity", "Read the bound empire identity and permissions.", _input()),
    "observation": ("GET", "observation",
                    "Read an empire observation. Pending is the bound live managed-governor inbox; other sections are save-backed. Paginate systems and countries with next_offset.",
                    _input({"section": {"type": "string", "enum": list(SECTIONS)},
                            "country_id": {"type": "integer", "minimum": 0,
                                           "description": "An omniscient token can select another country."},
                            "offset": {"type": "integer", "minimum": 0},
                            "limit": {"type": "integer", "minimum": 1, "maximum": 100}})),
    "tools": ("GET", "tools", "Read the HTTP tool directory and exact action target schemas.", _input()),
    "quote": ("POST", "quote", "Read one current exact Native quote. Does not authorize or submit.",
              _input({"action_type": {"type": "string", "minLength": 2, "maxLength": 120,
                                      "pattern": ACTION_TYPE},
                      "target": {"type": "object", "maxProperties": 24}}, ("action_type", "target"))),
    "submit_action": ("POST", "actions", "Submit one current quoted action during a paused window. "
                      "Use the exact instance_id from quote and keep request_id for the receipt. "
                      "An indeterminate result must be polled, never submitted under a new request ID.",
                      _input({"request_id": {"type": "string", "pattern": REQUEST_ID},
                              "action_type": {"type": "string", "minLength": 2, "maxLength": 120,
                                              "pattern": ACTION_TYPE},
                              "instance_id": {"type": "string", "minLength": 1, "maxLength": 96}},
                             ("request_id", "action_type", "instance_id"))),
    "window": ("GET", "window", "Read the current paused decision-window state and sequence.", _input()),
    "receipt": ("GET", "receipts/{request_id}", "Read a receipt for your original external request ID.",
                _input({"request_id": {"type": "string", "pattern": REQUEST_ID}}, ("request_id",))),
    "events": ("GET", "events", "Read window and receipt events after the supplied sequence.",
               _input({"after": {"type": "integer", "minimum": 0},
                       "limit": {"type": "integer", "minimum": 1, "maximum": 100}})),
}

REVIEW_ID = {"type": "string", "pattern": "^[a-f0-9]{32}$"}
PARTICIPANT_TOOLS = {
    "review_offers": ("GET", DELEGATE_API + "reviews", "List open offers for your registered department.", _input()),
    "review_status": ("GET", DELEGATE_API + "reviews/{review_id}", "Read the state of your department review.",
                      _input({"review_id": REVIEW_ID}, ("review_id",))),
    "review_targets": ("GET", DELEGATE_API + "reviews/{review_id}/targets",
                       "Read exact saved targets scoped to this offered review. They are revalidated at execution.",
                       _input({"review_id": REVIEW_ID, "action_type": {"type": "string"}},
                              ("review_id", "action_type"))),
    "review_result": ("POST", DELEGATE_API + "reviews/{review_id}/result",
                      "Return a plan or no_change for your review. Plan tasks use one saved target instance_id "
                      "in action.arguments; omit role, ownership, and execution state. This schedules review, not direct Post.",
                      _input({"review_id": REVIEW_ID, "request_id": {"type": "string", "pattern": REQUEST_ID},
                              "snapshot_id": {"type": "string"},
                              "outcome": {"type": "string", "enum": ["plan", "no_change"]},
                              "plan": {"type": "object", "properties": {
                                  "title": {"type": "string"}, "objective": {"type": "string"},
                                  "strategy_summary": {"type": "string"},
                                  "tasks": {"type": "array", "items": {"type": "object", "properties": {
                                      "node_id": {"type": "string"}, "title": {"type": "string"},
                                      "objective": {"type": "string"}, "due": {"type": "string"},
                                      "action": {"type": "object", "properties": {
                                          "action_type": {"type": "string"}, "arguments": {"type": "object",
                                              "properties": {"instance_id": {"type": "string"}}, "required": ["instance_id"]}},
                                          "required": ["action_type", "arguments"]}},
                                      "required": ["node_id", "title", "action"]}}},
                                  "required": ["title", "objective", "tasks"]},
                              "evidence_refs": {"type": "array", "items": {"type": "object",
                                  "properties": {"kind": {"type": "string"}, "value": {}}, "required": ["kind", "value"]}}},
                             ("review_id", "request_id", "snapshot_id", "outcome"))),
    "window_complete": ("POST", API + "windows/{window_seq}/complete",
                        "Mark your registered governor as complete for this window; it does not resume the game.",
                        _input({"window_seq": {"type": "integer", "minimum": 1}}, ("window_seq",))),
}
