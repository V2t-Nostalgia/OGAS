"""Prepared local-governance tests; run by the parent, not this worker."""
from copy import deepcopy
from types import SimpleNamespace as S

import pytest
from pydantic import ValidationError

from iag.stellaris.execution import governance_local_t378_actions as g
from iag.stellaris.execution.governance_local_t378_targets import target_data
from iag.stellaris.state.state_index import WorldStateIndex

A, B, D, SHIP, FLEET = 3221225472, 33, 55, 33554442, 16777220
TARGETS = {
    "set_colony_automation": {"colony_id": A, "enabled": True},
    "set_pending_colony_designation": {"ship_id": SHIP, "designation": "col_generator", "automation": True},
    "create_sector": {"colony_id": B},
    "add_planet_to_sector": {"colony_id": B, "sector_id": 1},
    "remove_planet_from_sector": {"colony_id": B, "sector_id": 0},
    "set_sector_auto_expand": {"sector_id": 0, "enabled": False},
    "move_sector_capital": {"sector_id": 0, "colony_id": B},
    "delete_sector": {"sector_id": 1},
    "move_capital": {"colony_id": B},
}


def world(*, enabled=False, pending=False, create=False, membership=0, auto=True,
          sector_capital=A, delete=False, capital=A, owner=0, sector_owner=0, unrelated=1):
    def saved_fields(entries, indent):
        lines = []
        for key, value in entries:
            if isinstance(value, list):
                head = "" if key == "__block__" else key + "="
                lines.extend((indent + head + "{", saved_fields(value, indent + "\t"), indent + "}"))
            else:
                if key == "ship_size":
                    value = '"' + value + '"'
                lines.append(indent + ("" if key == "__value__" else key + "=") + value)
        return "\n".join(lines)

    def collection(name, rows):
        return name+"=\n{\n"+"".join(
            f"\t{k}=\n\t{{\n{saved_fields(g.fields(v), chr(9) * 2)}\n\t}}\n"
            for k, v in rows.items())+"}\n"
    sectors = {0: f"owner=0 local_capital={sector_capital} auto_expand={'yes' if auto else 'no'} systems={{0 1}}",
               1: f"owner={0xFFFFFFFF if delete else sector_owner} local_capital={D} auto_expand=yes systems={{2}}"}
    if create:
        sectors[2] = f"owner=0 local_capital={B} auto_expand=yes systems={{1}}"
    owned_sectors = "0" + ("" if delete else " 1") + (" 2" if create else "")
    text = collection("country", {0: f"capital={capital} sectors={{owned={{{owned_sectors}}}}} fleets_manager={{owned_fleets={{fleet={FLEET}}}}} owned_planets={{{A} {B} {D}}} resources={{anything={unrelated}}}",
                                  1: "sectors={owned={}} fleets_manager={owned_fleets={}}"})
    text += "planets=\n{\n"+collection("planet", {
        100: f"owner={owner} colony={A} coordinate={{origin=0}}",
        101: f"owner=0 colony={B} coordinate={{origin=1}}",
        102: f"owner=0 colony={D} coordinate={{origin=2}}"})+"}\n"
    text += collection("colony", {
        A: f"carrier={{type=planet reference=100}} automation={{enabled={'yes' if enabled else 'no'}}}",
        B: "carrier={type=planet reference=101} automation={enabled=no}",
        D: "carrier={type=planet reference=102} automation={enabled=no}"})
    text += collection("galactic_object", {0: "sector=0", 1: f"sector={membership}", 2: "sector=1"})
    text += collection("sectors", sectors)
    text += collection("fleet", {FLEET: f"ships={{{SHIP}}} properties={{}}"})
    text += collection("ships", {SHIP: f"fleet={FLEET} original_owner=1 ship_design_implementation={{design=77 growth_stage=0}} "
        + ('colonization_data={species=9 designation="col_generator" automation=yes}' if pending else "")})
    text += collection("ship_design", {77: 'growth_stages={ {ship_size="colonizer"} }'})
    return text


def saved(text=None):
    return S(same_version=True, snapshot=S(index=WorldStateIndex(text or world())),
             visible={"country_id": 0, "game_date": "2250.01.01", "snapshot_id": "before"},
             governance_local_definitions=["col_generator"])


@pytest.mark.parametrize("action,target", TARGETS.items())
def test_each_slice_has_strict_targets_owned_candidates_and_typed_bindings(action, target):
    data = saved()
    assert target_data(action, target) == target
    rows = g.candidates(action, data, target=target)["candidates"]
    assert [row["parameters"] for row in rows] == [target]
    native = {row.field: row for row in g.bindings(action, target, 0, data.snapshot.index)}
    if action == "set_pending_colony_designation":
        assert native["ship"].value == SHIP
        assert native["designation"].storage_kind == "definition_pointer"
        assert native["designation"].text_value == "col_generator"
        assert "country" not in native
    else:
        assert native["country"].value == 0
    if action in ("add_planet_to_sector", "remove_planet_from_sector"):
        assert native["system"].value == 1
        assert native["system"].value not in (B, 101)
    if action == "set_colony_automation":
        from iag.stellaris.execution.governance_local_t378_profile import AUTOMATION_SINGLE_RANGE
        assert native["range"].value == AUTOMATION_SINGLE_RANGE
        assert native["colony"].value == A  # full generation-bearing reference


@pytest.mark.parametrize("action,change", [
    ("set_colony_automation", {"enabled": True}),
    ("set_pending_colony_designation", {"pending": True}),
    ("create_sector", {"create": True}),
    ("add_planet_to_sector", {"membership": 1}),
    ("remove_planet_from_sector", {"membership": 1}),
    ("set_sector_auto_expand", {"auto": False}),
    ("move_sector_capital", {"sector_capital": B}),
    ("delete_sector", {"delete": True}),
    ("move_capital", {"capital": B}),
])
def test_receipt_only_checks_the_declared_selected_effect(action, change):
    target = TARGETS[action]
    proof = g.basis(action, target, 0, saved())
    after = world(**change, unrelated=9999)
    evidence = g.read_effect(action, target, 0,
        {"name": "synthetic.sav", "sha256": "after", "date": "2250.01.01", "gamestate": after},
        {"game_date": "2250.01.01", "department_effect_basis": proof})
    assert evidence["verified"] is True


@pytest.mark.parametrize("action", TARGETS)
def test_unchanged_selected_effect_never_confirms(action):
    proof = g.basis(action, TARGETS[action], 0, saved())
    observed = g.read_effect(action, TARGETS[action], 0,
        {"name": "synthetic.sav", "sha256": "after", "date": "2250.01.01", "gamestate": world(unrelated=9999)},
        {"game_date": "2250.01.01", "department_effect_basis": proof})
    assert observed["verified"] is None


@pytest.mark.parametrize("action", TARGETS)
def test_strict_contract_refuses_transport_offsets_and_missing_generation_ref(action):
    target = dict(TARGETS[action], offset=32)
    with pytest.raises(ValidationError):
        target_data(action, target)
    target = deepcopy(TARGETS[action])
    field = next(k for k in target if k.endswith("_id"))
    target[field] = 0xFFFFFFFF
    with pytest.raises(ValidationError):
        target_data(action, target)
    target[field] = True
    with pytest.raises(ValidationError):
        target_data(action, target)


def test_foreign_colony_and_foreign_sector_are_not_owned_candidates():
    target = TARGETS["set_colony_automation"]
    assert g.candidates("set_colony_automation", saved(world(owner=1)), target=target)["candidates"] == []
    foreign = world(sector_owner=1)
    assert g.candidates("delete_sector", saved(foreign), target={"sector_id": 1})["candidates"] == []


def test_pending_uses_current_fleet_ownership_and_allows_engine_default_value_construction():
    data = saved()
    before = g.measure("set_pending_colony_designation", TARGETS["set_pending_colony_designation"], 0, data.snapshot.index)
    assert before["designation"] is None and before["automation"] is False
    assert g.candidates("set_pending_colony_designation", data)["candidates"]
    foreign = world().replace(f"fleet={FLEET}\n", "fleet=999\n", 1)
    assert g.ship(WorldStateIndex(foreign), 0, SHIP) is None


def test_create_requires_new_sector_identity_not_merely_capital_of_an_existing_sector():
    before = g.measure("create_sector", TARGETS["create_sector"], 0, saved().snapshot.index)
    after = {"known_sector_ids": [0,1], "sectors_with_capital": [0]}
    assert g.declared_match("create_sector", TARGETS["create_sector"], before, after) is None


def test_changed_target_or_action_does_not_reuse_another_effect_basis():
    action, target = "move_capital", TARGETS["move_capital"]
    proof = g.basis(action, target, 0, saved())
    proof["action"] = "create_sector"
    result = g.read_effect(action, target, 0,
        {"name": "synthetic.sav", "sha256": "after", "date": "2250.01.01", "gamestate": world(capital=B)},
        {"game_date": "2250.01.01", "department_effect_basis": proof})
    assert result["verified"] is None


def test_unknown_quotes_remain_unknown_and_no_time_is_invented():
    row = g.quote_data(S(native_cost_source="unknown", native_cost=None, native_cost_proof_sha256=None), "move_capital")
    assert row["time"] is None and row["time_status"] == "unknown"
    assert row["governance_local_quote"]["unavailable_reason"].endswith("move_capital")


def test_governance_expansion_uses_shared_service_and_typed_actor_domains(monkeypatch):
    calls = []
    original = g.relation_unknown_fallback
    def observe(domains, **kwargs):
        calls.append(domains)
        return original(domains, **kwargs)
    monkeypatch.setattr(g, "relation_unknown_fallback", observe)
    page = g.candidates("set_colony_automation", saved(world(owner=1)),
                        where={"colony_id": B, "enabled": True})
    assert [r["parameters"] for r in page["candidates"]] == [{"colony_id": B, "enabled": True}]
    assert len(calls) == 1 and calls[0] == (
        [(0, (("colony_id", B),))], [(0, (("enabled", True),))])
    assert not page["scan_truncated"]


def test_governance_filters_reach_owned_targets_past_scan_budget(monkeypatch):
    index = S(numeric_map=lambda name: dict.fromkeys(range(600)))
    data = S(same_version=True, snapshot=S(index=index),
             visible={"country_id": 7, "snapshot_id": "large", "game_date": "2250.01.01"})
    monkeypatch.setattr(g, "owned_sectors", lambda index, owner: {})
    monkeypatch.setattr(g, "colony", lambda index, owner, ref:
                        {"automation": False} if owner == 7 and ref % 2 == 0 else None)
    page = g.candidates("set_colony_automation", data,
                        where={"colony_id": 598, "enabled": True})
    assert [r["parameters"] for r in page["candidates"]] == [{"colony_id": 598, "enabled": True}]
    assert page["scan_rows"] == 1 and not page["scan_truncated"]
    assert not g.candidates("set_colony_automation", data,
                           where={"colony_id": 599, "enabled": True})["candidates"]
    limited = g.candidates("set_colony_automation", data, limit=64)
    assert len(limited["candidates"]) == 64 and limited["scan_truncated"]
