"""Prepared narrow tests; execution belongs to the parent, not this worker."""
from types import SimpleNamespace
import pytest
from pydantic import ValidationError
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.execution import navigation_actions_t378 as nav
from iag.stellaris.execution.navigation_actions_t378_targets import target_data, COMMANDS, command_for


def world(order="", properties="mobile=yes", extra="", planet_extra=""):
    # Synthetic full generation refs for unit assertions only, never live groups.
    text = """
country={0={fleets_manager={owned_fleets={{fleet=100663299}}}
 terra_incognita={systems={134217733}} sensor_range_fleets={100663299 117440516}}}
fleet={
 100663299={owner=0 controller=0 coordinate={x=1 y=-2 origin=134217733}
  properties={PROPERTIES} ORDER}
 117440516={owner=1 controller=1 coordinate={x=0 y=0 origin=134217733}}
}
galactic_object={134217733={discovery={0} bypasses={201}}}
planets={planet={PLANET_EXTRA
150994950={coordinate={x=0 y=0 origin=134217733} colony=167772167}}}
colony={167772167={planet=150994950}}
bypasses={201={linked_to=202 connections={202}} 202={linked_to=201}}
EXTRA
""".replace("PLANET_EXTRA", planet_extra).replace("PROPERTIES", properties).replace("ORDER", order).replace("EXTRA", extra)
    return WorldStateIndex(text.replace("{", "\n{\n").replace("}", "\n}\n"))


def test_navigation_scope_follows_snapshot_country_and_target_kind(monkeypatch):
    index = world()
    scans = []
    planets = index.planets

    def read_planets():
        scans.append(1)
        return planets()

    monkeypatch.setattr(index, "planets", read_planets)
    target = {"fleet_id": 100663299, "target_fleet_id": 117440516, "queue": "replace"}
    assert nav.measure("follow_fleet", target, 0, index)
    assert not scans
    limited = nav.visible_targets(index, 0, planet_limit=0)
    assert limited["bypasses"] == {201}
    assert not limited["planets"]
    assert nav.visible_targets(index, 0)["planets"] == {150994950}
    assert nav.visible_targets(index, 0)["colonies"] == {167772167}
    assert len(scans) == 1
    assert not nav.visible_targets(index, 1)["planets"]
    changed = WorldStateIndex(index.text.replace("150994950", "150994951"))
    assert nav.visible_targets(changed, 0)["planets"] == {150994951}
    nav.observe(index, 0)["bypasses"][0]["linked_destination_ids"].clear()
    assert nav.observe(index, 0)["bypasses"][0]["linked_destination_ids"] == [202]


def test_full_refs_strict_and_public_coordinates():
    for bad in (True, "100663299", -1, 0xFFFFFFFF):
        with pytest.raises(ValidationError):
            target_data("activate_cloaking", {"fleet_id": bad})
    target = {"fleet_id": 100663299, "system_id": 134217733,
              "x": 1.25, "y": -2.5, "queue": "last"}
    assert target_data("move_fleet_to_coordinate", target) == target
    for bad in (float("nan"), float("inf"), True):
        with pytest.raises(ValidationError):
            target_data("move_fleet_to_coordinate", dict(target, x=bad))
    with pytest.raises(ValidationError):
        target_data("move_fleet_to_coordinate", dict(target, native_x=125000))
    rows = {r.field: r for r in nav.bindings("move_fleet_to_coordinate", target, 0, world())}
    assert rows["target"].text_value == "134217733,1.25,-2.5"
    assert (rows["queue"].value, rows["queue_to_front"].value) == (1, 0)


@pytest.mark.parametrize("queue,expected", [("replace", (0, 0)), ("first", (1, 1)), ("last", (1, 0))])
def test_boolean_queue_shapes(queue, expected):
    target = {"fleet_id": 100663299, "planet_id": 150994950, "queue": queue}
    rows = {r.field: r for r in nav.bindings("orbit_planet", target, 0, world())}
    assert rows["orbitable"].text_value == "150994950"  # Planet, not colony 167772167
    assert (rows["queue"].value, rows["queue_to_front"].value) == expected


@pytest.mark.parametrize("queue", ["replace", "first", "last"])
def test_current_enum_queue_and_distinct_colony_type(queue):
    target = {"fleet_id": 100663299, "bypass_id": 201, "destination_bypass_id": 202, "queue": queue}
    rows = {r.field: r for r in nav.bindings("use_bypass", target, 0, world())}
    assert rows["bypass"].reference_type == rows["destination"].reference_type == "CBypass"
    assert rows["queue"].value == nav.QUEUE_MODES["use_bypass_command"]["clear" if queue == "replace" else queue]
    land = nav.bindings("land_armies", {"fleet_id": 100663299, "colony_id": 167772167, "queue": queue}, 0, world())
    assert next(r for r in land if r.field == "colony").reference_type == "CColony"


def test_cancel_variants_and_mia_keep_full_array_ids():
    all_target = {"fleet_id": 100663299, "order_id": None}
    one_target = {"fleet_id": 100663299, "order_id": 19}
    assert command_for("cancel_fleet_orders", all_target) == "fleet_cancel_orders"
    assert command_for("cancel_fleet_orders", one_target) == "fleet_cancel_order"
    rows = nav.bindings("cancel_fleet_orders", all_target, 0, world())
    assert rows[1].reference_ids == (100663299,)
    rows = nav.bindings("fleet_mia", {"fleet_id": 100663299, "mode": "ordinary"}, 0, world())
    assert rows[0].reference_ids == (100663299,)
    emergency = {"fleet_id": 100663299, "mode": "combat_emergency"}
    assert command_for("fleet_mia", emergency) == "fleet_combat_emergency_ftl_command"
    assert nav.bindings("fleet_mia", emergency, 0, world())[0].value == 100663299


def test_visibility_and_actor_source_are_not_global_host_collections():
    target = {"fleet_id": 117440516}
    assert nav.measure("activate_cloaking", target, 0, world()) is None
    visible = nav.visible_targets(world(), 0)
    assert visible["planets"] == {150994950} and visible["colonies"] == {167772167}
    assert visible["bypass_destinations"][201] == [202]
    index = world(planet_extra="234881027={coordinate={origin=134217734}}")
    assert 234881027 in index.planets()
    assert 234881027 not in nav.visible_targets(index, 0)["planets"]


@pytest.mark.parametrize("action,target,content", [
    ("move_fleet_to_coordinate", {"fleet_id": 100663299, "system_id": 134217733, "x": 1.0, "y": -2.0, "queue": "replace"},
     "move_to_system_point_order={order_id=20 coordinate={x=1.00000 y=-2.00000 origin=134217733}}"),
    ("follow_fleet", {"fleet_id": 100663299, "target_fleet_id": 117440516, "attack": True, "queue": "last"},
     "follow_order={order_id=20 fleet=117440516 attack_when_in_range=yes}"),
    ("active_reconnaissance", {"fleet_id": 100663299, "planet_id": 150994950, "queue": "replace"},
     "active_reconnaissance_order={order_id=20 target_planet=150994950}"),
    ("land_armies", {"fleet_id": 100663299, "colony_id": 167772167, "queue": "replace"},
     "land_armies_order={order_id=20 colony=167772167}"),
])
def test_declared_order_only_new_serial_and_exact_target(action, target, content):
    before = nav.measure(action, target, 0, world())
    after = nav.measure(action, target, 0, world("current_order={"+content+"}"))
    assert nav.declared_match(action, target, before, after) is True
    assert nav.declared_match(action, target, after, after) is None
    changed = content.replace("order_id=20", "order_id=21").replace("167772167", "184549383").replace("117440516", "134217732").replace("150994950", "167772166").replace("x=1.00000", "x=9.00000")
    wrong = nav.measure(action, target, 0, world("current_order={"+changed+"}"))
    assert nav.declared_match(action, target, before, wrong) is None


def test_cancel_declares_only_selected_order_not_whole_fleet_state():
    target = {"fleet_id": 100663299, "order_id": 19}
    before = nav.measure("cancel_fleet_orders", target, 0, world("order={follow_order={order_id=19 fleet=117440516}}"))
    after = nav.measure("cancel_fleet_orders", target, 0, world("order={follow_order={order_id=23 fleet=117440516}}"))
    assert nav.declared_match("cancel_fleet_orders", target, before, after) is True


def test_read_effect_binds_target_and_ignores_unquoted_world_changes():
    action, target = "set_force_evasive_pathfinding", {"fleet_id": 100663299, "enabled": True}
    saved = SimpleNamespace(visible={"game_date": "2215.01.01"}, snapshot=SimpleNamespace(index=world()))
    proof = nav.basis(action, target, 0, saved)
    posted = {"game_date": "2215.01.01", "department_effect_basis": proof}
    after = world(properties="mobile=yes force_evasive_pathfinding=yes", extra="unrelated={alloys=7}")
    save = {"gamestate": after.text, "date": "2215.01.01", "name": "synthetic.sav", "sha256": "fixture"}
    assert nav.read_effect(action, target, 0, save, posted)["verified"] is True
    posted["department_effect_basis"] = dict(proof, owner=1)
    assert nav.read_effect(action, target, 0, save, posted)["verified"] is not True


def test_unknown_price_and_mission_effect_stay_unknown():
    validation = SimpleNamespace(native_cost=None, native_cost_source="unknown")
    assert nav.quote_data(validation)["price"] is None
    target = {"fleet_id": 100663299, "mission": "synthetic_mission"}
    before = nav.measure("switch_fleet_mission", target, 0, world())
    assert nav.declared_match("switch_fleet_mission", target, before, before) is None
    assert len(COMMANDS) == 18


def test_clear_automation_set_and_transport_envelope():
    assert target_data("set_fleet_automation", {"automation_group": 1, "keys": []})["keys"] == []
    with pytest.raises(ValidationError):
        target_data("set_fleet_automation", {"automation_group": 1, "keys": ["x"*160]*16})
