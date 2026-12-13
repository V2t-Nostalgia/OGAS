"""T-073/T-075: the product write entry refuses research, construction and fleet moves when the
player has not granted execution (the default) and whenever the campaign binding is not "bound"
(affirmative gate, T-070: unverified and campaign_mismatch both refuse)."""
import time

import pytest

from iag.harness.contracts import SubmissionRequest
from iag.platform.session_policy import SessionWriteDenied
from iag.platform.tests.test_campaign_binding import BOUND, OTHER, launched, write_save  # noqa: F401 - fixture
from iag.platform.tests.test_launch import install  # noqa: F401 - fixture

ACTIONS = (("start_research", "economy"), ("build_building", "economy"), ("move_fleet", "military"))


class RecordingPorts:
    """Stands in for the native composition behind PlatformService.submit; records any pass-through."""

    def __init__(self, ports):
        self._ports, self.submitted = ports, []
        self.adapters, self.lock = ("native",), ports.lock

    def submit(self, request):
        self.submitted.append(request)
        return {"accepted": True}

    def __getattr__(self, name):
        return getattr(self._ports, name)


def managed(service):
    # The player's empire is managed in this session (registration itself is covered elsewhere).
    service.store.put("empires/" + service.session_id, "0", {"country_id": 0, "name": "Player", "enabled": True})


def request(service, action_type, role):
    key = f"t073-{action_type}-{time.time_ns()}"
    return SubmissionRequest(intent_id=key, idempotency_key=key, session_id=service.session_id, country_id="0",
                             application_id="economy_governance" if role == "economy" else "fleet_operations",
                             role=role, plan_id="p", node_id="n", action_type=action_type,
                             arguments={"instance_id": "0" * 32})


def test_without_a_player_grant_every_windows_write_is_refused(launched):
    service, _, _ = launched
    managed(service)
    ports = RecordingPorts(service.native_ports)
    service.native_ports = ports
    for action_type, role in ACTIONS:
        allowed, reason = service.autonomous_domain_allowed(0, action_type)
        assert allowed is False and reason
        with pytest.raises(SessionWriteDenied):
            service.submit(request(service, action_type, role))
    assert ports.submitted == []


def test_unverified_binding_refuses_every_windows_write_with_its_reason(launched):
    service, _, _ = launched
    service.tick(run_models=False)
    assert service.status()["session"]["campaign_binding"]["state"] == "unverified"
    managed(service)
    ports = RecordingPorts(service.native_ports)
    service.native_ports = ports
    for action_type, role in ACTIONS:
        allowed, reason = service.autonomous_domain_allowed(0, action_type)
        assert allowed is False and reason.startswith("campaign_unverified:")
        with pytest.raises(SessionWriteDenied, match="^campaign_unverified:"):
            service.submit(request(service, action_type, role))
    assert ports.submitted == []


def test_campaign_mismatch_refuses_every_windows_write_with_its_reason(launched):
    service, saves, started = launched
    write_save(saves, OTHER, "alpha_new.sav", empire="United Nations of Earth", date="2200.01.10",
               mods=("A", "Generated"), mtime=started + 5)
    service.tick(run_models=False)
    assert service.status()["session"]["campaign_binding"]["state"] == "campaign_mismatch"
    managed(service)
    ports = RecordingPorts(service.native_ports)
    service.native_ports = ports
    for action_type, role in ACTIONS:
        allowed, reason = service.autonomous_domain_allowed(0, action_type)
        assert allowed is False and reason.startswith("campaign_mismatch:")
        with pytest.raises(SessionWriteDenied, match="^campaign_mismatch:"):
            service.submit(request(service, action_type, role))
    assert ports.submitted == []
