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


def test_display_revocation_survives_new_game_without_changing_the_new_guard(service):
    from iag.harness import AgentHarness

    platform, value = service
    harness = platform._harness = AgentHarness(platform.data_dir / "harness.sqlite3")
    harness.revoke_autonomy("previous", "multiplayer_host_attempt")
    guard = dict(value["multiplayer_guard"], process_start_ticks=str(uuid4().int))
    platform.gate.observe_native_guard(guard)
    for view in [platform.launch_status(), platform.status()["session"]]:
        assert view["multiplayer_guard"]["write_allowed"] is True
        assert view["autonomy_revocation_reason"] == "multiplayer_host_attempt"
    with pytest.raises(RuntimeError, match="multiplayer_autonomy_revoked"):
        harness._check_autonomy()
    for lang, expected in [
        ("zh-CN", "多人保护已锁定（尝试主持多人游戏）。本次运行期间不会恢复。请关闭并重新启动 OGAS。"),
        ("en", "Multiplayer protection is locked (attempted to host a multiplayer game). It will stay locked for this run. Close and restart OGAS."),
    ]:
        platform.store.put("settings", "global", {"player_language": lang})
        for failure in [{"errors": ["multiplayer_autonomy_revoked: multiplayer_host_attempt"]},
                        {"errors": ["multiplayer_host_attempt"]},
                        {"state": "autonomy_blocked", "reason": "multiplayer_locked"}]:
            assert platform._chat_response_text(failure, "military") == expected


def test_display_reads_only_this_sessions_unresolved_revocation_without_harness_start(service):
    from iag.harness.storage import HarnessStore

    platform, _ = service
    store = HarnessStore(platform.data_dir / "harness.sqlite3")
    with store.connect(immediate=True) as db:
        db.execute("INSERT INTO intents VALUES ('i', 'k', ?, '0', 'military', 'p', 'n', 'submitting', "
                   "'{}', NULL, NULL, 'now', 'now')", (platform.session_id,))
    store.revoke_session_autonomy(platform.session_id, reason="multiplayer_join_attempt")
    assert platform.launch_status()["autonomy_revocation_reason"] == "multiplayer_join_attempt"
    assert platform.status()["session"]["autonomy_revocation_reason"] == "multiplayer_join_attempt"
    assert platform._harness is None
    assert store.pending_multiplayer_revocation(store.path, "another") is None
    with store.connect(immediate=True) as db:
        db.execute("UPDATE intents SET state = 'confirmed'")
    assert platform.launch_status()["autonomy_revocation_reason"] is None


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
