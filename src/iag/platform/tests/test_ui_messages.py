"""Presentation-only metadata retains machine states and original diagnostics."""

from iag.platform.ui_messages import (
    attention_messages,
    error_message,
    event_messages,
    identity_messages,
    setup_message,
    startup_messages,
    tagged,
)


def test_known_errors_have_catalog_keys_without_rewriting_unknown_diagnostics():
    assert error_message("Choose an existing Stellaris .sav file.")["key"] == "platform.error.save_file"
    assert error_message("Unknown setting: debug")["params"] == {"name": "debug"}
    assert error_message("unknown_provider_error: details") is None
    assert setup_message("model_not_configured:supreme")["params"]["role"]["key"] == "role.supreme_leader"
    assert setup_message("hima_experts_not_configured:need_3_got_0")["params"] == {"required": 3, "actual": 0}
    assert setup_message("model_not_configured:unknown") == "model_not_configured:unknown"


def test_raw_identity_and_attention_are_preserved():
    identity = {"reason": "identity matches the current observation", "country_id": 0}
    assert identity_messages(identity)["reason"] == identity["reason"]
    assert "_messages" not in identity
    item = tagged({"kind": "war", "title": "At war", "detail": "Active war against Fixture."},
                  detail={"key": "platform.war_detail", "params": {"names": "Fixture"}})
    out = attention_messages(item)
    assert out["detail"] == item["detail"]
    assert out["_messages"]["detail"] == item["_messages"]["detail"]
    assert out["_messages"]["title"]["key"] == "platform.attention.war"


def test_startup_and_events_keep_truth_states_and_model_content():
    step = tagged({"id": "harness", "label": "Agent Harness", "state": "warning", "detail": "raw errors"},
                  detail={"key": "platform.setup_errors", "params": {"errors": [setup_message("model_not_configured:economy")]}})
    out = startup_messages(step)
    assert out["state"] == "warning"
    assert out["detail"] == "raw errors"
    assert out["_messages"]["detail"] == step["_messages"]["detail"]
    event = {"title": "Economy replied", "detail": "AI prose remains verbatim"}
    assert event_messages(event, {"role": "economy"}, "department_reply")["detail"] == event["detail"]
    execution = {"title": "Action accepted", "phase": "accepted", "verification_tier": "native_dispatch"}
    assert event_messages(execution, {}, "execution_finished")["_messages"]["title"]["params"]["state"]["key"] == "tier.accepted"
