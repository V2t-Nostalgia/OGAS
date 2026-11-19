from types import SimpleNamespace
from unittest.mock import patch

import pytest

from iag.harness.native import NativeHarnessAdapter
from iag.platform.native_ports import NativePorts


def fixture():
    service = SimpleNamespace(
        campaign_id="campaign", authority=SimpleNamespace(actor_country_id=7, application_id="economy"),
        capabilities=lambda: [{"action_type": "native_example", "description": "Current command"}],
        available_instances=lambda **kw: {"instances": [{"instance_id": "current-offer"}], "scope": kw},
    )
    adapter = NativeHarnessAdapter({("campaign", "7", "economy"): service},
                                   application_id="economy", domain="economy")
    return service, adapter


def test_mainline_adapter_queries_keep_current_offers_and_scope():
    service, adapter = fixture()
    ports = NativePorts([adapter])
    catalog = ports.catalog("campaign", "7")
    assert ports.owner("campaign", "7", "native_example") == "economy"
    action = next(row for row in catalog if row["name"] == "native_example")
    assert action["parameters"]["required"] == ["instance_id"]
    with patch('iag.applications.native_discovery.query_native_actions', return_value={
            'instances': [{'instance_id': 'current-offer'}]}) as query:
        result = ports.invoke("campaign", "7", "economy__inspect_native_instances", {"action_type": "native_example"})
    query.assert_called_once_with(service, action_type='native_example')
    assert result["instances"][0]["instance_id"] == "current-offer"
    assert ports.catalog("campaign", "8") == []
    service.authority.actor_country_id = 8
    with pytest.raises(ValueError, match="scope differs"):
        ports.catalog("campaign", "7")


def test_duplicate_application_is_rejected():
    _, adapter = fixture()
    with pytest.raises(ValueError, match="duplicate"):
        NativePorts([adapter, adapter])
