"""Automatic event role ownership belongs to the real, freshly resolved offer."""
from types import SimpleNamespace
import pytest
from iag.harness.contracts import SubmissionReceipt, SubmissionRequest
from iag.platform.automatic_turn import CURRENT_TURN
from iag.platform.session_policy import SessionWriteDenied
from iag.platform.tests.test_managed_automatic_turn import managed_backend, desktop_backend, install, MANAGED


@pytest.mark.parametrize("offer_role,allowed", [("economy", True), ("diplomacy", False)])
def test_automatic_event_checks_resolved_offer_department(managed_backend, monkeypatch, offer_role, allowed):
    service = managed_backend.service
    monkeypatch.setattr(service, "_in_diplomacy_dialogue", lambda country: False)
    monkeypatch.setattr(service, "autonomous_domain_allowed", lambda country, action: (True, ""))
    monkeypatch.setattr(service, "_require_automatic_pause", lambda permit: {"paused": True})
    monkeypatch.setattr(service.native_ports.adapters["event_choices"], "service", lambda *args: object())
    resolved, posted, role_checks = [], [], []
    def prepare(sid, country, request):
        resolved.append(request.arguments)
        return request.model_copy(update={"arguments": {"instance_id": "real-native-event-offer"}})
    def role_for_offer(service, handle):
        role_checks.append(handle)
        assert handle == "real-native-event-offer"
        return offer_role
    def post(request):
        posted.append(request.arguments)
        return SubmissionReceipt(accepted=False, error="fixture-no-post")
    monkeypatch.setattr(service.native_ports, "prepare_action", prepare)
    monkeypatch.setattr(service.native_ports, "submit", post)
    import iag.stellaris.execution.windows_player_events as events
    monkeypatch.setattr(events, "department_for_offer", role_for_offer)
    permit = SimpleNamespace(batches={"batch": SimpleNamespace(refill_for=None)}, rejected_targets={}, discarded=0)
    token = CURRENT_TURN.set(permit)
    request = SubmissionRequest(intent_id="intent", idempotency_key="key", session_id=service.session_id,
        country_id=str(MANAGED), application_id="event_choices", role="economy", plan_id="plan", node_id="node",
        action_type="select_event_option", arguments={"automatic_batch": "batch",
        "automatic_target": {"open_event_id": 638, "option_index": 0}})
    try:
        if allowed:
            service.submit(request)
            assert posted == [{"instance_id": "real-native-event-offer"}]
        else:
            with pytest.raises(SessionWriteDenied, match="department"):
                service.submit(request)
            assert posted == []
    finally:
        CURRENT_TURN.reset(token)
    assert resolved == [{"open_event_id": 638, "option_index": 0}]
    assert role_checks == ["real-native-event-offer"]
