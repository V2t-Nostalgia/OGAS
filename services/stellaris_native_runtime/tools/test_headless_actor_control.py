"""The disposable driver claims its actual actor before Broker submission."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import headless_validation as validation


def test_claim_records_existing_provider_confirmation(tmp_path):
    control = {"country_id": 16777218, "active": True, "submitted": False}
    v = SimpleNamespace(output=tmp_path, domain_provider=Mock())
    v.domain_provider.actor_control.return_value = control
    assert validation.Validator.claim_execution_actor(v, 16777218) == control
    v.domain_provider.actor_control.assert_called_once_with(16777218, operation="actor_claim")
    files = list((tmp_path / "actor-control").glob("*.json"))
    assert len(files) == 1 and json.loads(files[0].read_text()) == control


def test_watch_claim_failure_never_reaches_broker(monkeypatch):
    dispatch = Mock()
    monkeypatch.setattr(validation, "dispatch_via_broker", dispatch)
    v = SimpleNamespace(watch_operator=SimpleNamespace(_frozen_read_scope=None),
        claim_execution_actor=Mock(side_effect=ValueError("actor_control_native_queue_not_empty")))
    with pytest.raises(ValueError, match="native_queue"):
        validation.Validator.dispatch_watch(v, SimpleNamespace(actor_country_id=16777218), "new-request")
    v.claim_execution_actor.assert_called_once_with(16777218)
    dispatch.assert_not_called()
