from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from iag.harness.contracts import SubmissionRequest
from iag.platform.service import PlatformService
from iag.platform.session_policy import SessionWriteDenied
from iag.platform.tests._guard_fixture import install_guard_provider


@pytest.fixture
def service(tmp_path):
    service = PlatformService(tmp_path)
    value = install_guard_provider(service)
    # Each test owns a distinct process identity; global revocations never reset.
    value["multiplayer_guard"]["process_start_ticks"] = str(uuid4().int)
    service.gate.observe_native_guard(value["multiplayer_guard"])
    yield service, value
    service.close()


def latch(value):
    value["multiplayer_guard"].update(sticky_locked=True, write_allowed=False,
                                      reason="multiplayer_join_attempt")


def test_fresh_cached_permit_does_not_bypass_native_latch(service):
    platform, value = service
    assert platform.gate.autonomy_allowed()
    latch(value)
    assert not platform._current_autonomy_allowed()
    platform.executor.native_status.assert_called_once()
    assert platform.gate.process_revocation()
    assert not platform._current_autonomy_allowed()
    platform.executor.native_status.assert_called_once()


def test_provider_failure_denies_even_with_fresh_cache(service):
    platform, _ = service
    platform.executor.native_status.side_effect = TimeoutError("fixture")
    assert not platform._current_autonomy_allowed()
    assert not platform.gate.autonomy_allowed()


def test_domain_and_direct_mutations_require_fresh_check(service):
    platform, value = service
    platform.register_empire({"country_id": 0, "name": "Fixture"})
    platform.save_empire_config(0, {"execution_authorized": True, "allowed_actions": ["*"]})
    platform.diplomacy = Mock()
    platform.military = Mock()
    latch(value)
    assert not platform.autonomous_domain_allowed(0, "diplomacy_action")[0]
    with pytest.raises(SessionWriteDenied):
        platform.diplomacy_action(0, {"action": "mail_send"})
    with pytest.raises(SessionWriteDenied):
        platform.military_action(0, {"operation": "create_group"})
    platform.diplomacy.assert_not_called()
    platform.military.assert_not_called()


def test_queued_worker_rechecks_and_never_calls_callback(service):
    platform, value = service
    scheduled = []
    original_pool = platform.pool
    platform.pool = SimpleNamespace(submit=scheduled.append)
    callback = Mock()
    try:
        job = platform.queue_job("governance", 0, callback)
        latch(value)
        scheduled[0]()
        assert platform.jobs[job["job_id"]]["state"] == "cancelled"
        callback.assert_not_called()
        with pytest.raises(SessionWriteDenied):
            platform.queue_job("chat", 0, callback)
        assert len(scheduled) == 1
    finally:
        platform.pool = original_pool


def test_uncertain_mail_receipt_is_preserved_without_retry(service):
    platform, value = service
    platform.register_empire({"country_id": 0, "name": "Fixture"})
    request = SubmissionRequest(session_id="default", country_id="0", application_id="etc",
        role="diplomacy", plan_id="p", node_id="n", intent_id="i", idempotency_key="key",
        action_type="diplomacy_action", arguments={"action": "mail_send", "payload": {}})
    receipt = {"accepted": True, "verified": False, "run_id": "existing",
               "evidence": {"domain_result": {"mail_id": "existing-mail", "status": "uncertain"}}}
    platform.store.execution = Mock(return_value={"session_id": "default", "country_id": 0,
        "payload": {"action_type": request.action_type, "arguments": request.arguments},
        "state": "uncertain", "result": receipt})
    platform.store.finish_execution = Mock()
    platform.diplomacy = Mock()
    latch(value)
    assert platform.reconcile(request) is receipt
    platform.diplomacy.assert_not_called()
    platform.store.finish_execution.assert_not_called()


def test_trigger_poll_does_not_start_after_latch(service):
    platform, value = service
    platform._diplomacy = SimpleNamespace(model_invocations=Mock())
    latch(value)
    with pytest.raises(SessionWriteDenied):
        platform._run_diplomacy_triggers(0, Mock(), {})
    platform._diplomacy.model_invocations.assert_not_called()
    platform._diplomacy = None
