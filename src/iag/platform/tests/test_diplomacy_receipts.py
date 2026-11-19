from unittest.mock import patch

from iag.harness.contracts import SubmissionRequest
from iag.platform.service import PlatformService
from iag.platform.session_policy import SessionEvidenceProducer
from iag.platform.tests._guard_fixture import install_guard_provider


def test_uncertain_political_receipt_uses_delivery_reconciliation_not_native(tmp_path):
    service = PlatformService(tmp_path / "platform")
    install_guard_provider(service)
    SessionEvidenceProducer(service.gate, native_status_provider=lambda: {
        "single_player": True, "authorized": True, "authorized_country_ids": [0, 1],
        "multiplayer_guard": {"schema": "ogas.multiplayer_guard.v1", "process_id": 67892,
            "process_start_ticks": "67892", "installed": True, "sticky_locked": False,
            "write_allowed": True, "reason": "synthetic_fixture"},
    }).poll({})
    try:
        for country in (0, 1):
            service.register_empire({"country_id": country, "name": str(country)})
        service.modules.loaded["galaxy_meeting"] = {"version": "fixture"}
        service.save_settings({"diplomacy": {"transport_mode": "local", "start_date": "2200.01.01",
            "countries": [{"country_id": str(i), "display_name": str(i), "mxid": f"@c{i}:test", "control": "llm"} for i in (0, 1)]}})
        service.save_empire_config(0, {"execution_authorized": True, "allowed_actions": ["diplomacy_action"]})
        service.observations.game_date = "2200.01.01"
        adapter = service.diplomacy()
        request = SubmissionRequest(session_id="default", country_id="0", application_id="etc", role="diplomacy",
            plan_id="p", node_id="n", intent_id="i", idempotency_key="key", action_type="diplomacy_action",
            arguments={"action": "mail_send", "payload": {"recipients": ["1"], "content": "Discuss"}})
        original = service.diplomacy_action
        def uncertain(*args, **kwargs):
            return {**original(*args, **kwargs), "status": "uncertain"}
        with patch.object(service, "diplomacy_action", side_effect=uncertain):
            first = service.submit(request)
        assert first["accepted"] and not first["verified"]
        with patch.object(service.native_ports, "reconcile", side_effect=AssertionError("Political mail is not a Native operation")):
            recovered = service.reconcile(request)
            assert recovered["verified"] and not recovered["evidence"]["native_effect_verified"]
            assert service.verify(request, first)["state"] == "verified"
            assert service.submit(request) == recovered
        assert len(adapter._service.outbox) == 1
        assert len(service.async_runtime.run(adapter.model_invocations("1"))) == 1
        assert service.store.execution(recovered["run_id"])["state"] == "confirmed_domain_state"
    finally:
        service.close()
