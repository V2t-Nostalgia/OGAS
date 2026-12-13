from types import SimpleNamespace as S

import pytest
from pydantic import ValidationError

from iag.rules.parser import Node
from iag.stellaris.execution import megastructure_actions_t378 as m
from iag.stellaris.execution.megastructure_targets_t378 import TARGET_MODELS
from iag.stellaris.state.state_index import WorldStateIndex

BUILD = {"fleet_id": 9, "system_id": 0, "planet_id": 12,
         "structure_key": "test_0", "x": 125000, "y": -250000}
TARGETS = {
    m.BUILD: BUILD, m.UPGRADE: {"megastructure_id": 7, "structure_key": "test_1"},
    m.DISMANTLE: {"megastructure_id": 7}, m.ABORT: {"megastructure_id": 7},
    m.MODULE: {"megastructure_id": 7, "slot_index": 1, "module_key": "test_module"},
    m.REMOVE_MODULE: {"megastructure_id": 7, "slot_index": 0, "expected_module_key": "old_module"},
    m.OVERCLOCK: {"megastructure_id": 7, "overclock_key": "test_clock"},
    m.TERRAFORM_FLEET: {"fleet_id":9,"planet_id":12},
}


def world(*, owner=0, extra="", fleet_owner=0, order="", modules='{type="old_module" is_active=yes} {}'):
    return f'''country={{
0={{fleets_manager={{owned_fleets={{fleet=9}}}}}}
}}
planets={{planet={{
12={{owner=0 coordinate={{x=1.25 y=-2.5 origin=0}}}}
}}}}
galactic_object={{
0={{planet=12}}
}}
fleet={{
9={{owner={fleet_owner} controller={fleet_owner} {order}}}
}}
megastructures={{
7={{owner={owner} type="test_0" modules={{{modules}}} {extra}}}
}}
'''


def definitions(family):
    return [(family, node) for node in {
        "megastructures": [Node("test_0"), Node("test_1", children=(
            Node("upgrade_from", children=(Node(None,value="test_0"),)),))],
        "megastructure_modules": [Node("test_module")],
        "megastructure_overclock_types": [Node("test_clock")],
    }.get(family, [])]


def saved(**kwargs):
    return S(same_version=True, snapshot=S(index=WorldStateIndex(world(**kwargs))),
             rules=S(index=S(effective_roots=definitions)),
             visible={"country_id": 0, "snapshot_id": "before", "game_date": "2400.01.01"})


@pytest.fixture(autouse=True)
def owned_system(monkeypatch):
    # Isolate the new family; the existing starbase identity join is not changed.
    monkeypatch.setattr(WorldStateIndex, "starbase_identities",
                        lambda self: {20: {"system_id": 0, "owner_country_id": 0}})


def effect(action, after, *, before=None, target=None, proof=None, date="2400.01.01"):
    target = target or TARGETS[action]
    before = before or saved()
    posted = {"game_date": "2400.01.01", "department_effect_basis":
              m.basis(action, target, 0, before) if proof is None else proof}
    return m.read_effect(action,target,0,{"name":"after.sav","sha256":"after",
        "date":date,"gamestate":after},posted)


@pytest.mark.parametrize("action", TARGETS)
def test_models_are_strict_and_registry_wrappers_remain_compatible(action):
    from iag.stellaris.execution.action_registry import SemanticTarget
    cls = type("RegistryTarget", (TARGET_MODELS[action], SemanticTarget), {})
    assert cls.model_validate(TARGETS[action]).model_dump() == TARGETS[action]
    with pytest.raises(ValidationError):
        cls.model_validate({**TARGETS[action], "actor": 1})
    key = "fleet_id" if action in {m.BUILD,m.TERRAFORM_FLEET} else "megastructure_id"
    for invalid in (True,-1,0xFFFFFFFF):
        with pytest.raises(ValidationError):
            cls.model_validate({**TARGETS[action],key:invalid})


@pytest.mark.parametrize("action", TARGETS)
def test_saved_candidates_never_claim_native_eligibility(action):
    source = saved(extra="is_dismantling=yes" if action==m.ABORT else "")
    result = m.candidates(action,source,target=TARGETS[action])
    assert result["candidates"][0]["parameters"] == TARGETS[action]
    assert result["candidates"][0]["evidence"]["eligibility"] == "requires_current_native_validation"
    source.same_version=False
    assert not m.candidates(action,source,target=TARGETS[action])["candidates"]


def test_definitions_targets_slots_and_exact_filters():
    for action in (m.BUILD,m.UPGRADE,m.MODULE,m.OVERCLOCK):
        rows=m.candidates(action,saved())["candidates"]
        assert rows and rows[0]["parameters"] == TARGETS[action]
    assert not m.candidates(m.UPGRADE,saved(),definition_key="other")["candidates"]
    assert not m.candidates(m.MODULE,saved(),where={"slot_index":0})["candidates"]
    with pytest.raises(ValueError):
        m.candidates(m.BUILD,saved(),where={"country":1})
    with pytest.raises(ValueError,match="engine evaluation"):
        m.candidates(m.UPGRADE,saved(),resource_key="energy")


@pytest.mark.parametrize("action", TARGETS)
def test_foreign_or_changed_objects_are_not_bound(action):
    source = saved(owner=1,fleet_owner=1)
    assert not m.candidates(action,source,target=TARGETS[action])["candidates"]
    with pytest.raises(ValueError,match="absent, foreign or changed"):
        m.bindings(action,TARGETS[action],0,source.snapshot.index,native_game_date=100)


def test_build_binds_complete_coordinate_and_uses_native_queue_default():
    rows={v.field:v for v in m.bindings(m.BUILD,BUILD,0,saved().snapshot.index)}
    assert set(rows)=={"fleet","type","planet","queue","coordinate_x","coordinate_y",
                       "coordinate_height","coordinate_origin","coordinate_randomized"}
    assert rows["queue"].value==2
    assert rows["coordinate_x"].value==125000
    assert rows["coordinate_origin"].reference_type=="CGalacticObject"
    assert rows["coordinate_height"].value==0 and rows["coordinate_randomized"].value==0
    free={**BUILD,"planet_id":m.NULL_REF}
    assert next(v.value for v in m.bindings(m.BUILD,free,0,saved().snapshot.index) if v.field=="planet")==m.NULL_REF
    index=saved().snapshot.index
    index.starbase_identities=lambda:{}
    with pytest.raises(ValueError):
        m.bindings(m.BUILD,free,0,index)


def test_module_date_is_native_frame_value_and_slot_is_not_a_saved_id():
    index=saved().snapshot.index
    with pytest.raises(ValueError,match="current Native game date"):
        m.bindings(m.MODULE,TARGETS[m.MODULE],0,index)
    rows={v.field:v for v in m.bindings(m.MODULE,TARGETS[m.MODULE],0,index,native_game_date=900)}
    assert rows["construction_date"].storage_kind=="game_date32" and rows["construction_date"].value==900
    assert rows["slot"].value==1 and rows["megastructure"].reference_type=="CMegaStructure"
    assert rows["module"].reference_type==""  # definition metadata supplies the class
    assert rows["module"].value==0 and rows["module"].text_value=="test_module"
    with pytest.raises(ValueError):
        m.bindings(m.REMOVE_MODULE,{**TARGETS[m.REMOVE_MODULE],"expected_module_key":"replacement"},0,index)


ORDER='current_order={build_megastructure_fleet_order={type="test_0" coordinate={x=1.25 y=-2.5 origin=0 randomized=no} planet=12 progress=0 in_progress=no}}'


def test_build_receipt_observes_new_exact_order_without_waiting_for_completion():
    after=world(order=ORDER)
    assert effect(m.BUILD,after)["verified"] is True
    assert effect(m.BUILD,after+"\nunrelated={energy=1 research=999}")["verified"] is True
    assert effect(m.BUILD,after,before=saved(order=ORDER))["verified"] is None
    for wrong in (ORDER.replace("origin=0","origin=2"),ORDER.replace("planet=12","planet=13"),
                  ORDER.replace("test_0","wrong"),ORDER.replace("x=1.25","x=1.26")):
        assert effect(m.BUILD,world(order=wrong))["verified"] is None


@pytest.mark.parametrize("action,extra", [
    (m.UPGRADE,'upgrade={upgrade_to="test_1" progress=0 halted=0}'),
    (m.DISMANTLE,'is_dismantling=yes dismantle_progress=0'),
    (m.OVERCLOCK,'overclock_type="test_clock"'),
])
def test_exact_declared_fields_confirm_effect(action,extra):
    assert effect(action,world(extra=extra))["verified"] is True
    assert effect(action,world())["verified"] is None
    assert effect(action,world(extra=extra),proof={})["verified"] is None
    assert effect(action,world(extra=extra),date="2399.12.30")["verified"] is None
    assert effect(action,world(extra=extra,owner=1))["verified"] is None


def test_abort_clears_only_declared_dismantle_state_and_never_quotes_refund():
    before=saved(extra="is_dismantling=yes dismantle_progress=5")
    evidence=effect(m.ABORT,world(),before=before)
    assert evidence["verified"] is True and "refund" not in evidence["observed"]
    assert effect(m.ABORT,world())["verified"] is None


def test_module_receipts_keep_slot_ordinal_and_do_not_confuse_same_type():
    modules='{type="old_module"} {type="test_module" construction_date="2400.01.01" is_active=no}'
    assert effect(m.MODULE,world(modules=modules))["verified"] is True
    assert effect(m.MODULE,world(modules=modules.replace('construction_date="2400.01.01"',"")))["verified"] is None
    assert effect(m.REMOVE_MODULE,world(modules='{} {}'))["verified"] is True
    assert effect(m.REMOVE_MODULE,world(modules='{type="replacement"} {}'))["verified"] is None


def test_anonymous_empty_module_slot_does_not_shift_ordinals():
    current=m._mega(saved(modules='{} {type="old_module"}').snapshot.index,0,7)
    assert current["modules"]==[{},{"type":"old_module"}]
    rows=m.candidates(m.REMOVE_MODULE,saved(modules='{} {type="old_module"}'))["candidates"]
    assert rows[0]["parameters"]["slot_index"]==1


def test_terraform_fleet_uses_own_order_writer_planet_progress_not_planet_class():
    order='current_order={terraform_fleet_order={planet=12 progress=0 switch_from_terraform_to_boost=no}}'
    assert effect(m.TERRAFORM_FLEET,world(order=order))["verified"] is True
    assert effect(m.TERRAFORM_FLEET,world(order=order.replace("planet=12","planet=13")))["verified"] is None
    assert effect(m.TERRAFORM_FLEET,world(order=order),before=saved(order=order))["verified"] is None
    rows={v.field:v for v in m.bindings(m.TERRAFORM_FLEET,TARGETS[m.TERRAFORM_FLEET],0,saved().snapshot.index)}
    assert set(rows)=={"fleet","planet","queue"} and rows["queue"].value==2


@pytest.mark.parametrize("progress",["nan","-1","unknown"])
def test_declared_progress_must_be_an_actual_saved_nonnegative_number(progress):
    upgrade='upgrade={upgrade_to="test_1" progress=%s}' % progress
    order='current_order={terraform_fleet_order={planet=12 progress=%s}}' % progress
    assert effect(m.UPGRADE,world(extra=upgrade))["verified"] is None
    assert effect(m.TERRAFORM_FLEET,world(order=order))["verified"] is None


def test_candidate_scan_is_bounded_and_exact_later_target_stays_accessible():
    source=saved()
    source.rules.index.effective_roots=lambda family:[("test",Node(f"type_{i}")) for i in range(70)]
    result=m.candidates(m.BUILD,source,limit=2)
    assert len(result["candidates"])==2 and result["scan_rows"]==64 and result["scan_truncated"]
    exact={**BUILD,"structure_key":"type_69"}
    assert m.candidates(m.BUILD,source,target=exact)["candidates"][0]["parameters"]==exact


def test_module_refund_checks_only_engine_quoted_credits():
    target=TARGETS[m.REMOVE_MODULE]
    def stock_world(alloys,energy,modules):
        return world(modules=modules).replace('fleets_manager={',
            'modules={standard_economy_module={resources={alloys=%s energy=%s}}} fleets_manager={' % (alloys,energy))
    before=S(snapshot=S(index=WorldStateIndex(stock_world(10,100,'{type="old_module"} {}'))))
    proof=m.basis(m.REMOVE_MODULE,target,0,before,quoted_refund_native_fixed={"alloys":200000})
    result=effect(m.REMOVE_MODULE,stock_world(12,1,'{} {}'),proof=proof)
    assert result["verified"] is True
    assert result["observed"]["refund_check"]["exact_match"] is True
    wrong=effect(m.REMOVE_MODULE,stock_world(11,1,'{} {}'),proof=proof)
    assert wrong["observed"]["refund_check"]["exact_match"] is False
    assert m.quote_data(S(native_cost_state=None))["refund_status"]=="unknown"
    state={"schema":"ogas.megastructure_refund.v1","refund_native_fixed":{"alloys":200000}}
    assert m.quote_data(S(native_cost_state=state))["refund_native_fixed"]=={"alloys":200000}


def test_registered_megastructure_parameters_preserve_signed_coordinates():
    from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, hook
    from iag.stellaris.execution.action_registry import builtin_action_registry
    for action in TARGET_MODELS:
        entry=PRODUCT_ACTIONS[action]
        assert entry.default_enabled is False and entry.managed_migrated is False
        assert builtin_action_registry().get(action).target_model is not None
        parameters=hook(entry.parameters)(action)
        assert len(parameters)==len(TARGET_MODELS[action].model_fields)
    parameters={p.name:p for p in m.parameters(m.BUILD)}
    assert parameters['x'].parameter_type=='int64'
    assert parameters['y'].encode(-250000)=='-250000'


def test_public_coordinates_do_not_expose_native_transport_fields():
    from iag.stellaris.execution.action_registry import builtin_action_registry
    from iag.stellaris.execution.native_runtime import NativeRuntimeParameter
    from pydantic import ValidationError
    forbidden={"x_fixed","y_fixed","system_origin","command_serial","wire_family"}
    assert forbidden.isdisjoint(builtin_action_registry().get(m.BUILD).target_model.model_fields)
    with pytest.raises(ValidationError):
        TARGET_MODELS[m.BUILD].model_validate({**BUILD,"x_fixed":125000})
    with pytest.raises(ValidationError):
        NativeRuntimeParameter(name="z",description="unsupported short name",type="int64")
