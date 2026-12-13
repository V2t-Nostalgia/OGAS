import hashlib
import json
import threading
from types import SimpleNamespace as S
from unittest.mock import Mock
from urllib.request import Request, urlopen

import pytest

from apps.platform_backend.__main__ import make_server
from iag.platform.game_diplomacy import GameDiplomacy
from iag.platform.service import PlatformService
from iag.platform.session_policy import SessionWriteDenied
from iag.rules.parser import Node
from iag.rules.service import RuleService
from iag.stellaris.execution.action_registry import builtin_action_registry
from iag.stellaris.execution.product_actions import WINDOWS_462
from iag.stellaris.state.state_index import WorldStateIndex


STATE = """country=
{
0=
{
type=default
relations_manager={
relation={ country=1 contact=yes communications=yes }
relation={ country=2 contact=yes communications=yes }
relation={ country=3 contact=yes }
relation={ country=4 contact=yes communications=yes }
relation={ country=5 contact=yes communications=yes }
}
}
1=
{
type=default
}
2=
{
type=default
}
3=
{
type=default
}
4=
{
type=primitive
}
5=
{
type=default
}
}
federation=
{
8=
{
leader=2
members={ 2 5 }
}
9=
{
leader=3
members={ 3 }
}
10=
{
leader=5
members={ 4 }
}
}
galactic_community=
{
members={ 0 2 }
}
"""
CREATE = "create_federation"
JOIN = "join_federation"
RESOLVE = "propose_galactic_resolution"
DEFINITION = "resolution_greatergood_workers_rights"
ROWS = [
    Node(DEFINITION, children=(Node("target", value="no"),)),
    Node("resolution_country", children=(Node("target", value="yes"), Node("valid_target", children=()))),
    Node("resolution_council_ideology_denouncement", children=(
        Node("target", value="yes"), Node("is_target_ideology", value="yes"), Node("valid_target", children=()))),
    Node("resolution_bad_ideology", children=(Node("target", value="no"), Node("valid_ideology_target", children=()))),
    Node("resolution_ambiguous", children=(Node("target", value="no"), Node("target", value="yes"))),
    Node("resolution_no_flag", children=(Node("effect", children=(Node("target", value="no"),)),)),
]


def make_workspace(monkeypatch, state=STATE, *, reason=None, rules_ready=True, rules_version="4.6.2"):
    snapshot = S(identity=S(sha256=hashlib.sha256(state.encode()).hexdigest()), index=WorldStateIndex(state))
    rules = RuleService.__new__(RuleService)
    index = S(package=S(status="ready" if rules_ready else "failed", game_version=rules_version),
              effective_roots=Mock(return_value=[(None, row) for row in ROWS]))
    rules._index = index
    service = S(session_id="fixture-session", _windows_native_session={"build_id": WINDOWS_462, "country_id": 0},
                _rules=rules, _lock=threading.RLock(),
                observations=S(snapshot=snapshot,
                               display_name=Mock(side_effect={DEFINITION: "Workers’ Rights"}.get),
                               visible=Mock(return_value={"snapshot_id": snapshot.identity.sha256}),
                               countries=Mock(return_value=[{"country_id": i, "name": name, "normal": i != 4}
                                                           for i, name in enumerate(("Player", "Open Contact",
                                                               "President", "No Comms", "Pre-FTL", "Member"))])),
                desktop_execution=Mock(return_value={"reason": reason, "paused": True, "actions": []}),
                store=S(executions=Mock(return_value=[])), submit=Mock())
    service.diplomacy_resolution_definitions = lambda: PlatformService.diplomacy_resolution_definitions(service)
    service.diplomacy_targeted_definitions = lambda: {}
    bridge = S(service=service, identity=lambda: {"verified": True, "session_id": service.session_id, "country_id": 0},
               _player_events=lambda *_: {"items": []})
    game = GameDiplomacy(bridge)
    monkeypatch.setattr(game, "_proactive", lambda *_: ())
    monkeypatch.setattr(game, "_pending", lambda *_: ([], {"available": False, "items": []}))
    return game, service, index


def test_three_selector_shapes_with_single_snapshot_and_no_write(monkeypatch):
    game, service, rule_index = make_workspace(monkeypatch)
    payload = json.loads(json.dumps(game.view()))
    create, join, resolution = payload["actions"]
    assert {row["action_type"] for row in payload["actions"]} == {CREATE, JOIN, RESOLVE}
    assert all(row["authorization"] == "unavailable" for row in payload["actions"])
    assert all(row["candidate_available"] for row in payload["actions"])
    assert all(row["candidate_source"] == {"session_id": service.session_id,
                                           "snapshot_id": service.observations.snapshot.identity.sha256}
               for row in payload["actions"])
    assert create["target"] == {"federation_type": "default_federation"}
    assert create["inputs"][0]["options"] == [
        {"value": 1, "label": "Open Contact"},
        {"value": 2, "label": "President", "disabled": True, "reason_code": "recipient_already_federated"},
        {"value": 5, "label": "Member", "disabled": True, "reason_code": "recipient_already_federated"},
    ]
    assert join["id"] == "join_federation/8"
    assert join["target"] == {"federation_id": 8}
    assert join["inputs"][0]["options"] == [{"value": 2, "label": "President"}]
    assert resolution["target"] == {"target": None}
    assert resolution["inputs"][0]["options"] == [{"value": DEFINITION, "label": "Workers’ Rights"}]
    for operation in payload["actions"]:
        target = operation["target"] | {field["name"]: field["options"][0]["value"] for field in operation["inputs"]}
        builtin_action_registry().get(operation["action_type"]).validate_target(target)
    rule_index.effective_roots.assert_called_once_with("resolutions")
    service.submit.assert_not_called()


def selector_http_reply(service):
    with make_server(service, token="selector-fixture")[0] as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            request = Request(f"http://127.0.0.1:{server.server_port}/api/platform/bridge/game-diplomacy",
                              headers={"Authorization": "Bearer selector-fixture"})
            with urlopen(request, timeout=5) as reply:
                return json.load(reply)
        finally:
            server.shutdown()
            worker.join()


def test_authenticated_get_serializes_selectors_alongside_existing_operations(monkeypatch):
    game, service, _ = make_workspace(monkeypatch)
    service.bridge = game.bridge
    service._require_own_runtime = Mock(side_effect=SessionWriteDenied("offline_fixture"))
    payload = selector_http_reply(service)
    assert payload["schema"] == "ogas.desktop.game_diplomacy.v1"
    selectors = [row for row in payload["actions"] if "candidate_source" in row]
    assert [row["id"] for row in selectors] == [CREATE, JOIN + "/8", RESOLVE]
    assert any(row["action_type"] == "propose_diplomatic_action" for row in payload["actions"])
    service.submit.assert_not_called()


def test_targeted_resolutions_only_project_the_current_players_permitted_choices(monkeypatch):
    game, service, _ = make_workspace(monkeypatch)
    service.diplomacy_targeted_definitions = lambda: PlatformService.diplomacy_targeted_definitions(service)
    service.observations.visible.return_value["domains"] = {"economy": {"ideology": {"willpower": {
        "local_ideologies": [{"ideology_id": 0, "type": "xenophile", "adopted_here": True},
                             {"ideology_id": 16777218, "type": "xenophile", "adopted_here": False}],
    }}}}
    rows = {row["id"]: row for row in game.view()["actions"]}
    country = rows[RESOLVE + "/country"]
    ideology = rows[RESOLVE + "/ideology"]
    assert country["picker_field"] == "definition"
    definition = "resolution_council_ideology_denouncement"
    assert [row["value"] for row in country["inputs"][0]["options"]] == ["resolution_country"]
    assert [row["value"] for row in ideology["inputs"][0]["options"]] == [definition]
    assert [row["value"]["id"] for row in country["inputs"][1]["options"]] == [1, 2, 5]
    assert ideology["inputs"][1]["options"] == [
        {"value": {"kind": "ideology", "id": 0}, "label": None, "adopted_here": True},
        {"value": {"kind": "ideology", "id": 16777218}, "label": None, "adopted_here": False}]
    service.autonomous_domain_allowed = Mock(return_value=(True, None))
    with pytest.raises(ValueError, match="outside the current resolution candidates"):
        game.quote({"session_id": "fixture-session", "country_id": 0, "operation_id": ideology["id"],
                    "target": {"definition": definition, "target": {"kind": "ideology", "id": 1}}})
    service.submit.assert_not_called()


@pytest.mark.parametrize(("old", "new", "reasons"), [
    ("members={ 2 5 }", "members={ 0 2 5 }", ["player_already_federated", "player_already_federated", None]),
    ("members={ 0 2 }", "members={ 2 }", [None, None, "player_not_community_member"]),
    ("leader=2", "leader=5", [None, None, None]),
])
def test_selectors_explain_exclusions_using_same_snapshot(monkeypatch, old, new, reasons):
    game, _, _ = make_workspace(monkeypatch, STATE.replace(old, new))
    rows = game.view()["actions"]
    assert [row.get("reason_code") for row in rows
            if row["action_type"] in (CREATE, JOIN, RESOLVE)] == reasons
    if new == "members={ 0 2 5 }":
        selectors = {row["id"]: row for row in rows}
        invite = selectors["invite_to_federation"]
        kick = selectors["kick_from_federation"]
        assert invite["picker_field"] == "recipient_country_id"
        assert invite["inputs"][0]["options"] == [{"value": 1, "label": "Open Contact"}]
        assert kick["picker_field"] == "target_country_id"
        assert kick["target"] == {"federation_id": 8}
        assert [option["value"] for option in kick["inputs"][0]["options"]] == [2, 5]
    if old == "leader=2":
        assert rows[1]["inputs"][0]["options"][0]["value"] == 5


@pytest.mark.parametrize("rules", [{"rules_ready": False}, {"rules_version": "4.6.1"}])
def test_unavailable_rules_do_not_block_federation_or_load_rules_synchronously(monkeypatch, rules):
    game, _, index = make_workspace(monkeypatch, **rules)
    create, join, resolution = game.view()["actions"]
    assert create["candidate_available"] and join["candidate_available"]
    assert resolution["reason_code"] == "resolution_rules_unavailable"
    assert not resolution["candidate_available"]
    assert resolution["inputs"][0]["options"] == []
    index.effective_roots.assert_not_called()


def test_selector_target_uses_existing_admission_and_fixed_federation(monkeypatch):
    game, service, _ = make_workspace(monkeypatch)
    service.autonomous_domain_allowed = Mock(return_value=(False, "edition_action_unavailable"))
    native = Mock()
    monkeypatch.setattr("iag.platform.game_diplomacy.query_native_actions", native)
    payload = {"session_id": service.session_id, "country_id": 0, "operation_id": "join_federation/8",
               "target": {"federation_id": 8, "recipient_country_id": 2}}
    with pytest.raises(SessionWriteDenied, match="edition_action_unavailable"):
        game.quote(payload)
    service.autonomous_domain_allowed.return_value = (True, None)
    with pytest.raises(ValueError, match="target does not match"):
        game.quote({**payload, "target": {"federation_id": 9, "recipient_country_id": 2}})
    native.assert_not_called()
    service.submit.assert_not_called()


@pytest.mark.parametrize("change", ["build", "reason", "country", "digest", "snapshot", "session"])
def test_selectors_not_projected_outside_exact_current_session_snapshot(monkeypatch, change):
    game, service, _ = make_workspace(monkeypatch)
    if change == "build":
        service._windows_native_session["build_id"] = "unknown"
    elif change == "reason":
        service.desktop_execution.return_value["reason"] = "multiplayer_locked"
    elif change == "country":
        service._windows_native_session["country_id"] = 3
    elif change == "digest":
        service.observations.visible.return_value["snapshot_id"] = "earlier"
    elif change == "snapshot":
        service.observations.countries.side_effect = lambda: revoke_snapshot(service)
    elif change == "session":
        service.diplomacy_resolution_definitions = lambda: revoke_session(service)
    assert game.view()["actions"] == []


def revoke_snapshot(service):
    service.observations.snapshot = S()
    return service.observations.countries.return_value


def revoke_session(service):
    service.session_id = "replacement"
    return (DEFINITION,)


def test_resolution_with_saved_timer_uses_live_cooldown_reason(monkeypatch):
    snapshot_text = STATE.replace("members={ 0 2 }", f"members={{ 0 2 }} type_timers={{ {DEFINITION}=2262.02.14 }}")
    game, service, _ = make_workspace(monkeypatch, snapshot_text)
    service.observations.game_date = "2262.02.14"
    service._require_own_runtime = Mock()
    reason = "\x13trigger_no\x13 This Resolution cannot be proposed for another \x11Y5040\x11! days"
    client = S(inspect_campaign_identity=Mock(return_value={"date": "2262.02.14", "player_country_id": 0}),
               describe_recovered_commands=Mock(return_value=S(build_id=WINDOWS_462,
                   commands={"propose_resolution_command": {}})),
               validate_constraint_candidate=Mock(return_value=S(native_is_valid=False, native_reason=reason)))
    service.executor = S(native_client=Mock(return_value=client))
    check_frame = Mock(return_value={"paused": True, "authorized": True, "world_identity": 22, "game_date": 66})
    monkeypatch.setattr("iag.platform.game_diplomacy.current_session_status", check_frame)
    operation = next(row for row in game.view()["actions"] if row["action_type"] == RESOLVE)
    assert operation["inputs"][0]["options"] == [{"value": DEFINITION, "label": "Workers’ Rights",
        "disabled": True, "reason_code": "resolution_native_unavailable", "reason_text": reason}]
    assert not operation["candidate_available"]
    assert operation["reason_code"] == "no_available_resolution_definitions"
    check_frame.assert_called_once_with(client, service._windows_native_session)
    assert client.validate_constraint_candidate.call_args.kwargs["expected_date"] == 66
    service.submit.assert_not_called()

    client.validate_constraint_candidate.return_value = S(native_is_valid=True, native_reason="")
    operation = next(row for row in game.view()["actions"] if row["action_type"] == RESOLVE)
    assert operation["candidate_available"]
    assert "disabled" not in operation["inputs"][0]["options"][0]
