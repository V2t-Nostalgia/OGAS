"""Explicit system instructions do not become player chat in a BYOA review."""

from iag.platform.tests.test_byoa_participants import (
    external,
    prepare_delegate,
    wait_offer,
)
from iag.platform.tests.test_desktop_execution import (
    desktop_backend as desktop_backend,  # noqa: PLC0414
)
from iag.platform.tests.test_launch import install as install  # noqa: PLC0414


def test_external_system_planning_keeps_its_public_contract(desktop_backend, monkeypatch):
    f = desktop_backend
    prepare_delegate(f, monkeypatch)
    economy, _, _ = external(f, mode="department_delegate", department="economy")
    harness = f.service.harness(0)
    delegate = harness._department_delegate
    seen = []

    def capture(**kwargs):
        seen.append(kwargs)
        return delegate(**kwargs)

    monkeypatch.setattr(harness, "_department_delegate", capture)
    assert f.service.tick()["state"] == "automatic_planning"
    offer = wait_offer(economy)
    try:
        assert len(seen) == 1
        assert seen[0]["user_message"] == ""
        assert "system_instruction" not in seen[0]
        assert offer["player_message"] == ""
        assert "prepare_plan_task" not in str(offer)
        assert "publish each independent task" not in str(offer)
        assert "Economy alone owns all technology routes" in offer["department_instructions"]
        assert not f.runtime.posts
    finally:
        economy(f"reviews/{offer['review_id']}/result", {
            "request_id": "planning-source-no-change",
            "snapshot_id": offer["snapshot_id"], "outcome": "no_change",
        })
