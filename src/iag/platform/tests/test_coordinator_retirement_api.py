"""Backend role retirement is visible at the HTTP boundary, before side effects."""

import json
import threading
import urllib.error
import urllib.request
from unittest.mock import patch

import pytest

from iag.platform.service import ROLES, PlatformService


@pytest.fixture
def service(tmp_path):
    value = PlatformService(tmp_path / "data")
    value.register_empire({"country_id": 0, "name": "Fixture"})
    yield value
    value.close()


@pytest.mark.parametrize(
    "role_config", [{}, None, {"model": {"api_key": "must-not-save"}}]
)
def test_reject_before_configuration_or_secret_changes(service, role_config):
    before = service.empire_config(0)
    with patch.object(service.secrets, "set") as save_secret:
        with pytest.raises(ValueError, match="Coordinator"):
            service.save_empire_config(0, {"roles": {"coordinator": role_config}})
        save_secret.assert_not_called()
    assert service.empire_config(0) == before


def test_role_routes_rejected_over_http_and_current_history_available(service):
    from apps.platform_backend.__main__ import make_server

    server, token = make_server(service)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        root = f"http://127.0.0.1:{server.server_port}/api/platform/empires/0/"
        headers = {
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
        }
        for route, body in [
            ("chat?role=coordinator", None),
            ("chat", {"role": "coordinator", "message": "Plan"}),
            ("config", {"roles": {"coordinator": None}}),
        ]:
            req = urllib.request.Request(
                root + route,
                headers=headers,
                data=json.dumps(body).encode() if body is not None else None,
            )
            with pytest.raises(urllib.error.HTTPError) as raised:
                urllib.request.urlopen(req, timeout=5)
            assert raised.value.code == 400
            assert raised.value.read()
        assert not service.jobs
        assert service.store.messages(service.session_id, 0) == []
        assert set(ROLES) == {"supreme_leader", "economy", "military", "diplomacy"}
        for role in ROLES:
            req = urllib.request.Request(root + "chat?role=" + role, headers=headers)
            with urllib.request.urlopen(req, timeout=5) as response:
                assert json.load(response) == {"messages": [], "jobs": []}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)
