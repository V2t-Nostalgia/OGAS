from copy import deepcopy

import pytest

from iag.platform.managed_empires import ManagedEmpireController
from iag.platform.store import PlatformStore
from iag.stellaris.execution.execution_scope import MANAGED_ACTIONS
from iag.stellaris.execution.product_actions import WINDOWS_460


class Client:
    def __init__(self):
        self.calls = []
        self.sequence = 0
        self.rows = {}
        self.bad_ack = False
        self.available = True

    def describe_managed_empire_control(self):
        return {"schema": "ogas.managed_empire_control.v1", "build_id": WINDOWS_460,
            "sdk_fingerprint": "a"*64, "available": self.available, "hooks_installed": True,
            "shape_verified": True, "reload_restore": True, "test_instance_only": True,
            "event_auto_answer_covered": False, "supported_actions": sorted(MANAGED_ACTIONS),
            "restore_blocked": False, "world_generation": 2,
            "control": self.control()}

    def control(self):
        return {"world_ptr": 111, "world_generation": 2, "campaign_uuid": "galaxy",
            "multiplayer_admission_open": True, "claimed": list(deepcopy(self.rows).values())}

    def managed_empire_control(self, *, context, country_id, operation):
        self.calls.append((country_id, operation))
        if operation == "claim" and country_id not in self.rows:
            self.sequence += 1
            self.rows[country_id] = {"country_id": country_id, "state": "active",
                "generation": 2, "claim_sequence": self.sequence}
        elif operation == "pause":
            self.rows[country_id]["state"] = "decision_paused"
        elif operation == "resume":
            self.rows[country_id]["state"] = "active"
        elif operation == "release":
            del self.rows[country_id]
        result = self.control()
        if self.bad_ack:
            result["world_ptr"] = 999
        return result


@pytest.fixture
def managed(tmp_path):
    store = PlatformStore(tmp_path / "platform.sqlite3")
    client = Client()
    controller = ManagedEmpireController(client=client, store=store, campaign_id="campaign",
        controller_context=lambda: {"pid": 123, "start_ticks": "456", "country_id": 0, "world_identity": 111, "build_id": WINDOWS_460,
            "sdk_fingerprint": "a"*64}, root=tmp_path / "managed")
    yield controller, client, store
    store.db.close()


@pytest.mark.parametrize("bound,context", [(False, {}), (True, None)])
def test_managed_readiness_is_false_until_controller_is_bound(managed, bound, context):
    from types import SimpleNamespace
    from iag.platform.service import PlatformService
    from iag.platform import campaign_binding
    _, _, store = managed
    service = SimpleNamespace(_session_launch={"test_instance": True}, store=store, session_id="campaign",
        _campaign_binding={"state": campaign_binding.BOUND if bound else "unbound"},
        _windows_native_session=context)
    store.put("managed_empires/campaign", "16777218", {"desired": True})
    assert PlatformService._managed_actor_ready(service, 16777218) is False


def test_claim_pause_release_only_become_stable_after_native_ack(managed):
    controller, client, store = managed
    assert controller.saved() == {}
    assert not controller.reload_environment()
    assert controller.change(16777218, "claim", galaxy_uuid="galaxy")["state"] == "active"
    assert controller.active_countries() == (16777218,)
    assert store.get("desktop_grants/campaign", "16777218", []) == []
    paused = controller.change(16777218, "pause", galaxy_uuid="galaxy")
    assert paused["desired"] and paused["state"] == "decision_paused"
    assert controller.active_countries() == ()
    controller.change(16777218, "resume", galaxy_uuid="galaxy")
    assert controller.active_countries() == (16777218,)
    released = controller.change(16777218, "release", galaxy_uuid="galaxy")
    assert released["state"] == "released" and not released["desired"]
    assert controller.active_countries() == ()
    assert not controller.reload_environment()


def test_explicit_claim_adopts_a_restored_paused_lease_without_resuming_it(managed):
    controller, client, store = managed
    client.rows[16777218] = {"country_id": 16777218, "state": "decision_paused",
        "generation": 2, "claim_sequence": 7}
    assert controller.saved() == {}
    adopted = controller.change(16777218, "claim", galaxy_uuid="galaxy")
    assert adopted["desired"] and adopted["state"] == "decision_paused"
    assert adopted["claim_sequence"] == 7 and controller.active_countries() == ()
    assert store.get("desktop_grants/campaign", "16777218", []) == []
    resumed = controller.change(16777218, "resume", galaxy_uuid="galaxy")
    assert resumed["state"] == "active" and resumed["claim_sequence"] == 7
    assert client.calls == [(16777218, "claim"), (16777218, "resume")]


def test_claim_intent_outlives_a_ui_controller_object(managed):
    controller, client, store = managed
    controller.change(16777218, "claim", galaxy_uuid="galaxy")
    reopened = ManagedEmpireController(client=client, store=store, campaign_id="campaign",
        controller_context=controller.controller_context, root=controller.root)
    assert reopened.active_countries() == (16777218,)
    assert client.calls == [(16777218, "claim")]
    assert reopened.reload_environment()["OGAS_MANAGED_EMPIRE_CLAIMS_FILE"] == str(reopened.reload_path)
    assert reopened.reload_path.read_bytes() == b"OGAS-MANAGED-CLAIMS-1\ngalaxy\n16777218\n"


def test_bad_ack_leaves_pending_intent_and_error_not_stable_active(managed):
    controller, client, _ = managed
    client.bad_ack = True
    with pytest.raises(ValueError, match="acknowledgement"):
        controller.change(16777218, "claim", galaxy_uuid="galaxy")
    row = controller.saved()["16777218"]
    assert row["state"] == "released"
    assert row["pending_operation"] == "claim" and row["error"]
    assert row["desired"]
    assert controller.active_countries() == ()


def test_missing_capability_and_human_claim_make_no_native_call(managed):
    controller, client, _ = managed
    client.available = False
    with pytest.raises(ValueError, match="handshake"):
        controller.change(16777218, "claim", galaxy_uuid="galaxy")
    client.available = True
    with pytest.raises(ValueError, match="Human"):
        controller.change(0, "claim", galaxy_uuid="galaxy")
    assert client.calls == [] and controller.saved() == {}


def test_cold_process_restart_cannot_reuse_a_prior_ledger_with_repeated_generation_numbers(managed):
    controller, _, _ = managed
    old = controller.session_path(16777218, 2, 1)
    original = controller.controller_context
    controller.controller_context = lambda: {**original(), "pid": 124, "start_ticks": "457"}
    assert controller.session_path(16777218, 2, 1) != old


def test_prelaunch_intents_only_restore_acknowledged_desktop_choices_outside_test_instances(managed):
    from types import SimpleNamespace
    from iag.platform.service import PlatformService
    controller, client, store = managed
    controller.change(16777218, "claim", galaxy_uuid="galaxy")
    platform = SimpleNamespace(store=store, session_id="campaign", data_dir=controller.root.parent)
    environment = PlatformService.managed_reload_environment(platform, test_instance=True)
    assert environment["OGAS_MANAGED_EMPIRE_CLAIMS_FILE"]
    assert client.calls == [(16777218, "claim")]
    assert PlatformService.managed_reload_environment(platform) == {}
    row = controller.saved()["16777218"]
    store.put(controller.namespace, "16777218", {**row, "desktop_selected": True})
    assert PlatformService.managed_reload_environment(platform) == environment
    store.put(controller.namespace, "16777218", {**row, "desktop_selected": True, "pending_operation": "release"})
    assert PlatformService.managed_reload_environment(platform) == {}


def test_platform_shutdown_pauses_claims_and_keeps_intent(managed):
    import threading
    from types import SimpleNamespace
    from iag.platform.service import PlatformService
    controller, client, store = managed
    controller.change(16777218, "claim", galaxy_uuid="galaxy")
    platform = SimpleNamespace(store=store, session_id="campaign", _stop=threading.Event(),
        _session_launch={"test_instance": True}, _managed_controller=lambda: controller,
        _observed_galaxy_uuid=lambda: "galaxy", automatic_turn=SimpleNamespace(shutdown=lambda _: True))
    assert PlatformService.prepare_shutdown(platform)["automatic_pause_cleanup_finished"]
    assert controller.saved()["16777218"]["state"] == "decision_paused"
    assert controller.saved()["16777218"]["desired"]
    assert client.calls[-1] == (16777218, "pause")


def test_paused_acknowledged_claim_can_bind_readonly_but_not_for_execution(managed, monkeypatch):
    controller, client, _ = managed
    controller.change(16777218, "claim", galaxy_uuid="galaxy")
    controller.change(16777218, "pause", galaxy_uuid="galaxy")
    calls = []
    def bind(native, host, *, country_id, path, read_only=False):
        assert read_only is True
        calls.append(country_id)
        return {"country_id": country_id}
    monkeypatch.setattr("iag.platform.managed_empires.bind_managed_session", bind)
    assert controller.bind(16777218, read_only=True)[0] == {"country_id": 16777218}
    with pytest.raises(ValueError, match="active acknowledged"):
        controller.bind(16777218)
    assert calls == [16777218]


@pytest.mark.parametrize("change", [{"pending_operation": "claim"}, {"desired": False},
    {"state": "active"}, {"world_generation": 99}, {"claim_sequence": 99}])
def test_readonly_binding_rejects_unconfirmed_or_stale_claim(managed, monkeypatch, change):
    controller, client, store = managed
    controller.change(16777218, "claim", galaxy_uuid="galaxy")
    controller.change(16777218, "pause", galaxy_uuid="galaxy")
    row = controller.saved()["16777218"]
    store.put("managed_empires/campaign", "16777218", {**row, **change})
    def forbidden(*args, **kwargs):
        pytest.fail("unconfirmed claim must never reach native binding")
    monkeypatch.setattr("iag.platform.managed_empires.bind_managed_session", forbidden)
    with pytest.raises(ValueError, match="matching acknowledged"):
        controller.bind(16777218, read_only=True)


def test_two_country_and_world_incarnations_have_separate_ledger_roots(managed):
    controller, _, _ = managed
    roots = {controller.session_path(country, generation, claim) for country, generation, claim in
        [(16777218, 2, 1), (16777222, 2, 1), (16777218, 3, 1), (16777218, 2, 2)]}
    assert len(roots) == 4
