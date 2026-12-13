"""Construction target binding and declared save effects, without a game."""
from types import SimpleNamespace as S
import json
import os
from pathlib import Path

import pytest
from pydantic import ValidationError
from iag.stellaris.execution import construction_actions_t378 as actions
from iag.stellaris.execution.construction_targets_t378 import target_data
from iag.stellaris.execution.tests.test_building_removal_actions import world as building_world
from iag.stellaris.state.state_index import WorldStateIndex


def collection(name, records):
    return name + "=\n{\n" + "".join(
        "\t" + str(key) + "=\n\t{\n" + "\n".join("\t\t" + line for line in raw.splitlines()) +
        "\n\t}\n" for key, raw in records.items()) + "}\n"


def world(*, owner=9, queue_owner=9, payer=9, order=(45, 46, 47),
          item_exists=True, item_queue=30, disabled=False, level=3, building_type="building_research_lab_1"):
    base = building_world(owner=owner)
    base = base.replace("level=1", f"level={level}")
    base = base.replace('type="building_research_lab_1"', f'type="{building_type}"\ndisabled={"yes" if disabled else "no"}')
    queue = f"owner={queue_owner}\ntype=planet\nlocation={{id=100}}\nitems={{ {' '.join(map(str, order))} }}"
    records = {ref: f'queue={item_queue}\npaying_country={payer}\nprogress=5.00000\nresources={{ minerals=300.00000 }}\nbuildable_district={{planet=10 district="district_city"}}'
               for ref in (45, 46, 47) if ref != 45 or item_exists}
    return (base + "construction=\n{\nqueue_mgr=\n{\n" + collection("queues", {30: queue}) +
            "}\nitem_mgr=\n{\n" + collection("items", records) + "}\n}\n")


def saved(text=None, *, same_version=True, rules=None):
    return S(actor=9, same_version=same_version,
             visible={"country_id":9, "snapshot_id":"before", "game_date":"2255.01.01"},
             snapshot=S(index=WorldStateIndex(text or world())), rules=rules)


QUEUE = {"queue_id":30, "queue_item_id":45}
BUILDING = {"colony_id":10, "building_object_id":31}
DISTRICT = {"colony_id":10, "district_type":"district_city"}


def effect(action, target, after, *, before=None, proof_change=None):
    baseline = actions.basis(action, target, 9, before or saved())
    if proof_change:
        baseline.update(proof_change)
    return actions.read_effect(action, target, 9,
        {"name":"after.sav", "sha256":"after", "date":"2255.01.01", "gamestate":after},
        {"game_date":"2255.01.01", "department_effect_basis":baseline})


def test_current_owned_queue_item_binding_is_full_entity_ref():
    full_id = 0x0100002D
    text = world(order=(full_id, 46, 47)).replace("\t45=", f"\t{full_id}=")
    target = {"queue_id":30, "queue_item_id":full_id}
    values = {b.field:b for b in actions.bindings("cancel_construction", target, 9, saved(text).snapshot.index)}
    assert values["country"].reference_type == "CCountry"
    assert values["item"].reference_type == "CConstructionQueueItem"
    assert values["item"].value == full_id
    assert actions.candidates("cancel_construction", saved(text), target=target)["candidates"][0]["parameters"] == target


@pytest.mark.parametrize("changes", [
    {"queue_owner":0}, {"payer":0}, {"item_queue":31}, {"order":(46, 47)}, {"item_exists":False},
])
def test_queue_binding_refuses_an_unowned_or_unlinked_item(changes):
    source = saved(world(**changes))
    assert not actions.candidates("cancel_construction", source, target=QUEUE)["candidates"]
    with pytest.raises(ValueError):
        actions.bindings("cancel_construction", QUEUE, 9, source.snapshot.index)


def test_cancel_effect_only_checks_selected_item_removed_from_its_queue():
    assert effect("cancel_construction", QUEUE, world())["verified"] is None
    assert effect("cancel_construction", QUEUE, world(order=(46, 47), item_exists=False))["verified"] is True
    # Changes outside the selected construction effect do not add a failure.
    after = world(order=(47,), item_exists=False).replace("energy=12.34567", "energy=9999")
    assert effect("cancel_construction", QUEUE, after)["verified"] is True
    # Queue membership is the declared effect; retained item-manager storage
    # does not impose an additional object-lifecycle requirement.
    assert effect("cancel_construction", QUEUE, world(order=(46,47)))["verified"] is True


@pytest.mark.parametrize("priority,command,after", [
    ("raise_once","increase_once_buildable_priority_command",(46,45,47)),
    ("raise_max","increase_max_buildable_priority_command",(46,45,47)),
    ("lower_once","decrease_once_buildable_priority_command",(45,47,46)),
    ("lower_max","decrease_max_buildable_priority_command",(45,47,46)),
])
def test_reorder_selects_its_exact_command_and_declared_relation(priority, command, after):
    target = {"queue_id":30,"queue_item_id":46,"priority":priority}
    assert actions.command_for("reorder_construction",target) == command
    assert actions.bindings("reorder_construction",target,9,saved().snapshot.index)[1].value == 46
    assert effect("reorder_construction",target,world(order=after))["verified"] is True
    assert effect("reorder_construction",target,world())["verified"] is None


def test_reorder_does_not_claim_an_unrelated_completion_is_a_swap():
    target = {**QUEUE,"queue_item_id":46,"priority":"raise_once"}
    assert effect("reorder_construction",target,world(order=(46,47),item_exists=False))["verified"] is None


def test_noop_reorder_candidates_and_toggle_already_in_desired_state_are_skipped():
    rows = actions.candidates("reorder_construction",saved(),target={**QUEUE,"priority":"raise_once"})
    assert rows["candidates"] == []
    with pytest.raises(ValueError):
        actions.bindings("toggle_building_enabled",{**BUILDING,"enabled":True},9,saved().snapshot.index)


def test_building_toggle_binds_actor_colony_building_and_reads_exact_desired_boolean():
    target = {**BUILDING,"enabled":False}
    values = {b.field:b for b in actions.bindings("toggle_building_enabled",target,9,saved().snapshot.index)}
    assert {k:v.reference_type for k,v in values.items()} == {"country":"CCountry","colony":"CColony","building":"CBuilding"}
    assert effect("toggle_building_enabled",target,world(disabled=True))["verified"] is True
    assert effect("toggle_building_enabled",target,world())["verified"] is None
    assert effect("toggle_building_enabled",target,world(owner=0,disabled=True))["verified"] is None


def test_demolition_binds_a_definition_key_not_a_district_object_id():
    values = {b.field:b for b in actions.bindings("demolish_district",DISTRICT,9,saved().snapshot.index)}
    assert values["district"].storage_kind == "definition_pointer"
    assert values["district"].text_value == "district_city"
    assert values["colony"].value == 10
    assert effect("demolish_district",DISTRICT,world(level=2))["verified"] is True
    assert effect("demolish_district",DISTRICT,world(level=3))["verified"] is None


@pytest.mark.parametrize("mutation", [{"owner":0}, {"target":{}}, {"schema":"other"}])
def test_receipt_keeps_bound_actor_target_and_before_identity(mutation):
    assert effect("demolish_district",DISTRICT,world(level=2),proof_change=mutation)["verified"] is None


def test_candidate_filters_keep_strict_types_and_version_boundary():
    with pytest.raises(ValueError):
        actions.candidates("demolish_district",saved(),where={"colony_id":True})
    with pytest.raises(ValidationError):
        target_data("cancel_construction",{"queue_id":30,"queue_item_id":0xFFFFFFFF})
    assert actions.candidates("demolish_district",saved(same_version=False))["candidates"] == []
    assert actions.candidates("demolish_district",saved(),where={"colony_id":10})["candidates"][0]["parameters"] == DISTRICT


@pytest.mark.parametrize("upfront,refund,status", [
    ({},None,"unknown"), ({},{"minerals":30000000},"current_engine"), ({},{},"current_engine"),
    (None,None,"unknown"),
])
def test_cancel_refund_is_independent_of_known_zero_upfront(upfront,refund,status):
    validation = S(native_cost=upfront,native_cost_source="engine_no_cost" if upfront is not None else "unknown",
                   native_cost_proof_sha256="a"*64,build_id="exact462",
                   native_cost_state={"schema":"ogas.construction_quote.t378.v1","refund_native_fixed":refund})
    result=actions.quote_data(validation,action="cancel_construction")
    assert result["refund_status"] == status
    assert result["refund_native_fixed"] == refund
    assert result["price_native_fixed"] == upfront
    if refund is None:
        assert result["refund"] is None


def test_retained_462_save_candidates_have_real_owned_links():
    source = os.environ.get("OGAS_CONSTRUCTION_T378_SAVE")
    if not source:
        pytest.skip("Explicit retained 4.6.2 fixture path required")
    from iag.stellaris.state.planet_profiles import load_gamestate
    fixture = saved(load_gamestate(Path(source)))
    fixture.actor=0
    fixture.visible["country_id"]=0
    counts={}
    for action in ("cancel_construction","reorder_construction","toggle_building_enabled","demolish_district"):
        rows=actions.candidates(action,fixture)
        counts[action]=len(rows["candidates"])
        for row in rows["candidates"]:
            bindings=actions.bindings(action,row["parameters"],0,fixture.snapshot.index)
            assert bindings
    assert counts["toggle_building_enabled"]>0 and counts["demolish_district"]>0
    assert json.loads(json.dumps(counts)) == counts


def rules():
    from iag.rules.parser import Node
    families = {
        "buildings": [
            Node(key="building_research_lab_1", children=(Node(key="upgrades", children=(
                Node(key=None,value="building_research_lab_2"),)),)),
            Node(key="building_research_lab_2"),
            Node(key="building_test_replacement"),
        ],
        "starbase_levels": [
            Node(key="starbase_level_outpost", children=(
                Node(key="next_level",value="starbase_level_starport"),)),
            Node(key="starbase_level_starport"),
        ],
    }
    return S(index=S(effective_roots=lambda family: [
        ("own_fixture", node) for node in families.get(family, [])]))


def starbase_world(*, owner=9, level="starbase_level_starport",
                   module="shipyard", component_building="crew_quarters", exists=True):
    source=world().replace('name="Managed"', 'name="Managed"\nfleets_manager={owned_fleets={fleet=61}}' if owner==9 else 'name="Managed"')
    if owner==0:
        source=source.replace('name="Player"','name="Player"\nfleets_manager={owned_fleets={fleet=61}}')
    return (source + collection("fleet",{61:"ships={62}"}) +
            collection("ships",{62:"fleet=61\ncoordinate={origin=63}"}) +
            collection("galactic_object",{63:"starbases={60}"}) +
            "starbase_mgr=\n{\n" + collection("starbases",{
                60:f'level="{level}"\nstation=62\nmodules={{0={module}}}\nbuildings={{0={component_building}}}'
            } if exists else {}) + "}\n")


def test_downgrade_building_uses_engine_selected_predecessor_and_exact_saved_slot():
    before=saved(world(building_type="building_research_lab_2"),rules=rules())
    assert actions.candidates("downgrade_building",before)["candidates"][0]["parameters"]==BUILDING
    fields={b.field:b for b in actions.bindings("downgrade_building",BUILDING,9,before.snapshot.index)}
    assert fields["building_owner"].value==9 and fields["building"].value==31
    assert effect("downgrade_building",BUILDING,world(),before=before)["verified"] is True
    assert effect("downgrade_building",BUILDING,world(building_type="building_test_replacement"),before=before)["verified"] is None
    # Ambiguous/absent saved predecessor does not invent an expected type.
    assert effect("downgrade_building",BUILDING,world(),
                  before=saved(world(building_type="building_research_lab_2")))["verified"] is None
    assert actions.candidates("downgrade_building",saved())["candidates"]

def test_multiple_rule_predecessors_accept_exact_slot_selected_by_engine():
    from iag.rules.parser import Node
    shared = rules()
    base = shared.index.effective_roots
    alternate = Node(key="building_other_predecessor", children=(
        Node(key="upgrades", children=(Node(key=None, value="building_research_lab_2"),)),))
    shared.index.effective_roots = lambda family: [
        *base(family), *(([("own_fixture", alternate)]) if family == "buildings" else [])]
    before = saved(world(building_type="building_research_lab_2"), rules=shared)
    proof = actions.basis("downgrade_building", BUILDING, 9, before)
    assert proof["declared_downgrade_type"] is None
    assert proof["declared_downgrade_types"] == ["building_other_predecessor", "building_research_lab_1"]
    assert effect("downgrade_building", BUILDING, world(), before=before)["verified"] is True
    assert effect("downgrade_building", BUILDING, world(building_type="building_test_replacement"),
                  before=before)["verified"] is None


@pytest.mark.parametrize("action",["dismantle_starbase","downgrade_starbase"])
def test_starbase_binding_requires_current_station_ship_fleet_country_chain(action):
    target={"starbase_id":60}
    before=saved(starbase_world(),rules=rules())
    fields={b.field:b for b in actions.bindings(action,target,9,before.snapshot.index)}
    assert fields["starbase"].reference_type=="CStarbase" and fields["starbase"].value==60
    assert fields["actor"].value==9
    assert actions.candidates(action,before,target=target)["candidates"]
    assert actions.candidates(action,saved(starbase_world()),target=target)["candidates"]
    with pytest.raises(ValueError):
        actions.bindings(action,target,9,saved(starbase_world(owner=0)).snapshot.index)
    after=starbase_world(exists=False) if action=="dismantle_starbase" else starbase_world(level="starbase_level_outpost")
    assert effect(action,target,after,before=before)["verified"] is True
    assert effect(action,target,starbase_world(),before=before)["verified"] is None


@pytest.mark.parametrize("kind,expected", [("module",9),("building",10)])
def test_component_bindings_use_current_pe_enum_and_selected_slot_effect(kind,expected):
    from iag.stellaris.execution.construction_bindings_profile_t378 import BUILD_ID
    target={"starbase_id":60,"component_type":kind,"slot_index":0}
    before=saved(starbase_world())
    fields={b.field:b for b in actions.bindings("dismantle_starbase_component",target,9,
                                              before.snapshot.index,catalog=S(build_id=BUILD_ID))}
    assert fields["type"].value==expected and fields["slot"].value==0
    after=starbase_world(module="none") if kind=="module" else starbase_world(component_building="none")
    assert effect("dismantle_starbase_component",target,after,before=before)["verified"] is True
    other=starbase_world(component_building="none") if kind=="module" else starbase_world(module="none")
    assert effect("dismantle_starbase_component",target,other,before=before)["verified"] is None
    with pytest.raises(ValueError,match="matching catalog"):
        actions.bindings("dismantle_starbase_component",target,9,before.snapshot.index,catalog=S(build_id="other"))


def test_replacement_selects_definition_source_object_and_exact_completed_location():
    target={**BUILDING,"building_type":"building_test_replacement"}
    before=saved(rules=rules())
    rows=actions.candidates("replace_building",before,target=target)
    assert rows["candidates"][0]["parameters"]==target
    bindings=actions.bindings("replace_building",target,9,before.snapshot.index)
    producer=next(b for b in bindings if b.field=="buildable")
    assert producer.storage_kind=="buildable_producer"
    assert producer.text_value=="building_replace.10.21.31.building_test_replacement"
    assert effect("replace_building",target,world(building_type="building_test_replacement"),before=before)["verified"] is True
    assert effect("replace_building",target,world(building_type="building_test_replacement").replace("position=0","position=1"),before=before)["verified"] is None
    # Pending queue serialization is deliberately not guessed from an upgrade
    # token. Only the recovered saved location's completed replacement counts.
    assert effect("replace_building",target,world(),before=before)["verified"] is None


def test_all_nine_descriptors_and_parameter_contracts_are_reviewable_without_registration():
    from iag.stellaris.execution.product_actions import ProductAction
    from iag.stellaris.execution.construction_targets_t378 import target_models
    models=target_models()
    rows=list(actions.descriptor_rows())
    assert set(row["action_type"]for row in rows)==set(actions.COMMANDS)==set(models)
    for row in rows:
        descriptor=ProductAction(**row)
        assert descriptor.semantic_model==models[row["action_type"]].__name__
        assert descriptor.default_enabled is False
        parameters=actions.parameters(row["action_type"])
        assert {p.name for p in parameters}==set(models[row["action_type"]].model_fields)
    reorder=next(row for row in rows if row["action_type"]=="reorder_construction")
    assert set(reorder["native_commands"])==set(actions.PRIORITY_COMMANDS.values())
    actors={row["action_type"]:row["actor_field"] for row in rows}
    assert actors["demolish_district"]=="object_country.colony"
    assert actors["dismantle_starbase_component"]=="object_country.starbase"


def test_baseline_keeps_exact_decimal_resources_without_comparing_unquoted_changes():
    result=effect("demolish_district",DISTRICT,
                  world(level=2).replace("energy=12.34567","energy=9999"))
    assert result["verified"] is True
    assert result["observed"]["resources_before"]["energy"]=="12.34567"
    assert result["observed"]["resources_after"]["energy"]=="9999"


def test_retained_462_starbase_owned_candidates_bind_current_component_types():
    source=os.environ.get("OGAS_CONSTRUCTION_T378_SAVE")
    if not source:
        pytest.skip("Explicit retained 4.6.2 fixture path required")
    from iag.stellaris.state.planet_profiles import load_gamestate
    from iag.stellaris.execution.construction_bindings_profile_t378 import BUILD_ID
    before=saved(load_gamestate(Path(source)))
    before.actor=0
    before.visible["country_id"]=0
    for action in ("dismantle_starbase","dismantle_starbase_component"):
        rows=actions.candidates(action,before)
        assert rows["candidates"]
        for row in rows["candidates"]:
            assert actions.bindings(action,row["parameters"],0,before.snapshot.index,catalog=S(build_id=BUILD_ID))


@pytest.mark.parametrize("entry", ["action_registry", "construction_actions_t378"])
def test_parent_first_four_integration_snippets_import_in_both_orders(entry):
    """Apply proposed shared edits in memory, never writing parent-owned files."""
    import subprocess
    import sys
    source = r'''
import importlib.abc, importlib.util, importlib, sys
from pathlib import Path
root=Path(sys.argv[1]);sys.path.insert(0,str(root/"src"))
selected={"cancel_construction","reorder_construction","toggle_building_enabled","demolish_district"}
class Loader(importlib.abc.Loader):
    def create_module(self,spec):return None
    def exec_module(self,module):
        path=Path(module.__spec__.origin);text=path.read_text(encoding="utf8")
        if module.__name__.endswith("product_actions"):
            code="\nfrom .construction_targets_t378 import descriptor_rows\nPRODUCT_ACTIONS.update({row['action_type']: ProductAction(**row) for row in descriptor_rows() if row['action_type'] in "+repr(selected)+"})\n"
            text=text.replace("\n\ndef department_actions():",code+"\n\ndef department_actions():")
        else:
            code="\nfrom .construction_targets_t378 import target_models as construction_target_models\nglobals().update({model.__name__: model for action,model in construction_target_models(SemanticTarget).items() if action in "+repr(selected)+"})\n"
            text=text.replace("\nBUILTIN_ACTION_SPECS:",code+"\nBUILTIN_ACTION_SPECS:")
        exec(compile(text,str(path),"exec"),module.__dict__)
class Finder(importlib.abc.MetaPathFinder):
    def find_spec(self,name,path=None,target=None):
        if name in {"iag.stellaris.execution.action_registry","iag.stellaris.execution.product_actions"}:
            path=root/"src"/Path(*name.split(".")).with_suffix(".py")
            return importlib.util.spec_from_file_location(name,path,loader=Loader())
sys.meta_path.insert(0,Finder())
importlib.import_module("iag.stellaris.execution."+sys.argv[2])
from iag.stellaris.execution.action_registry import builtin_action_registry
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
registry=builtin_action_registry()
for action in selected:
    model=registry.get(action).target_model
    assert model.__name__==PRODUCT_ACTIONS[action].semantic_model
    assert PRODUCT_ACTIONS[action].default_enabled is False
assert "target_building_id" in registry.get("replace_building").target_model.model_fields
print("parent first-four integration imports passed")
'''
    root=Path(__file__).resolve().parents[5]
    result=subprocess.run([sys.executable,"-B","-X","utf8","-c",source,str(root),entry],
                          capture_output=True,text=True,
                          creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
    assert result.returncode==0,result.stdout+result.stderr
    assert "parent first-four integration imports passed" in result.stdout
