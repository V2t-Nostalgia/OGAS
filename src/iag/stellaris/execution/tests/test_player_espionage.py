from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from iag.stellaris.execution import player_espionage as spy
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, WINDOWS_462
from iag.stellaris.state.state_index import WorldStateIndex


def state(*, assigned=True, operation=None, owner=0, other=1, operation_target=1, auto=False):
    switch = "" if auto else "auto_accept=no"
    leader = "leader=13" if assigned else ""
    location = "location={ type=spy_network id=267 assignment=spy_network position=0 }" if assigned else ""
    record = (f"{operation}=\n{{\n spy_network=267\n type=operation_gather_information\n"
              f" {switch}\n target={{ type=country id={operation_target} }}\n}}" if operation is not None else "")
    return WorldStateIndex(f"""
country={{
0={{ type=default }}
1={{ type=default }}
2={{ type=default }}
}}
leaders={{
13=
{{
 country=0
 class=envoy
 {location}
}}
}}
spy_networks={{
267=
{{
 owner={owner}
 target={other}
 {leader}
}}
}}
espionage_operations={{
 operations={{
 {record}
 }}
}}
""")


@pytest.mark.parametrize(("action", "target", "before", "after", "selector"), [
    (spy.ASSIGN, {"spy_network_id": 267, "leader_id": 13}, state(assigned=False), state(),
     "spy_network.13.267"),
    (spy.START, {"spy_network_id": 267, "operation_type_key": spy.GATHER}, state(), state(operation=7),
     "operation_gather_information.267.1"),
    (spy.CANCEL, {"spy_network_id": 267, "operation_id": 7}, state(operation=7), state(),
     "cancel_operation.267.7"),
    (spy.AUTO, {"spy_network_id": 267, "operation_id": 7, "enabled": True},
     state(operation=7), state(operation=7, auto=True), "auto_on.267.7"),
    (spy.AUTO, {"spy_network_id": 267, "operation_id": 7, "enabled": False},
     state(operation=7, auto=True), state(operation=7), "auto_off.267.7"),
])
def test_scoped_network_operation(action, target, before, after, selector):
    entry = PRODUCT_ACTIONS[action]
    assert entry.builds == (WINDOWS_462,) and not entry.presets and not entry.default_enabled
    assert entry.spec.validate_target(target).model_dump(mode="json") == target
    saved = SimpleNamespace(actor=0, snapshot=SimpleNamespace(index=before))
    assert spy.candidates(action, saved, limit=2)["candidates"][0]["parameters"] == target
    assert spy.bindings(action, target, 0, before)[0].text_value == selector
    with pytest.raises(ValueError):
        spy.bindings(action, target, 2, before)
    basis = spy.effect_basis(action, target, 0, saved)
    posted = {"game_date": "2262.02.14", "department_effect_basis": basis}
    for index, expected in [(after, True), (before, None), (state(owner=2), None), (state(other=2), None)]:
        record = {"gamestate": index.text, "name": "test", "date": "2262.02.14", "sha256": "synthetic"}
        assert spy.read_effect(action, target, 0, record, posted)["verified"] is expected


def test_only_gather_information_and_the_selected_network_are_supported():
    with pytest.raises(ValidationError):
        PRODUCT_ACTIONS[spy.START].spec.validate_target(
            {"spy_network_id": 267, "operation_type_key": "operation_unknown"})
    with pytest.raises(ValueError):
        spy.bindings(spy.CANCEL, {"spy_network_id": 267, "operation_id": 8}, 0, state(operation=7))
    with pytest.raises(ValueError):
        spy.bindings(spy.START, {"spy_network_id": 267, "operation_type_key": spy.GATHER},
                     0, state(operation=7))


@pytest.mark.parametrize("kind", ["enclave", "marauder_raiders", "guardian_horror", "primitive"])
def test_generated_network_is_not_permission_to_assign(kind):
    raw = state(assigned=False).text.replace("1={ type=default }", f'1={{ type="{kind}" }}')
    index = WorldStateIndex(raw)
    assert spy._networks(index, 0)[267] == (1, None)
    assert spy.network_exclusion(index, 0, 1)
    assert not list(spy._targets(spy.ASSIGN, index, 0))
    with pytest.raises(ValueError):
        spy.bindings(spy.ASSIGN, {"spy_network_id": 267, "leader_id": 13}, 0, index)


def test_pre_ftl_assignment_needs_permission_and_our_station(monkeypatch):
    raw = state(assigned=False).text.replace("1={ type=default }", "1={ type=primitive }")
    monkeypatch.setattr(spy, "_observing", lambda index, actor, other: other == 1)
    assert len(list(spy._targets(spy.ASSIGN, WorldStateIndex(raw), 0))) == 1
    denied = raw.replace("0={ type=default }", '0={ type=default policy_flags={ "interference_not_allowed" } }')
    assert spy.network_exclusion(WorldStateIndex(denied), 0, 1) == "pre_ftl_interference_forbidden"
