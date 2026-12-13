"""Current Native totals retain resource precision, true zero, and unknown."""
from dataclasses import replace
from types import SimpleNamespace as S
from unittest.mock import Mock
import pytest
from iag.stellaris.execution import windows_department as d
from iag.stellaris.execution.native_runtime import NativeProbeBinding
from iag.stellaris.execution.tests.test_windows_department import provider
from iag.stellaris.execution.tests.test_native_capabilities import validation

@pytest.mark.parametrize("cost,status,expected", [
    ({"minerals": 30000000, "unity": 1234567}, "current_engine", {"minerals":300.0,"unity":12.34567}),
    ({}, "current_engine", {}),
    (None, "unknown", None),
])
@pytest.mark.parametrize("action,target", [
    ("build_district", {"colony_id":0,"district_type":"district_generator"}),
    ("enable_edict", {"definition_key":"encourage_free_thought"}),
    ("disable_edict", {"definition_key":"encourage_free_thought"}),
    ("set_empire_policy", {"policy_group_key":"debris","policy_option_key":"scavenge_debris"}),
    ("activate_ascension_perk", {"definition_key":"ap_executive_vigor"}),
])
def test_offer_uses_only_current_native_resource_table(tmp_path, monkeypatch, cost, status, expected, action, target):
    offer,frame=quote_offer(tmp_path,monkeypatch,action,target,{"native_cost":cost})
    assert offer["price_status"]==status
    assert offer["price"]==expected
    assert offer["price_native_fixed"]==cost
    assert offer["price_scale"]==100000
    assert frame["post_invocations"]==0


def quote_offer(tmp_path,monkeypatch,action,target,native_fields):
    p=provider(tmp_path)
    frame={"world_identity":20,"instance_id":30,"country_id":0,"game_date":42,"paused":True,"post_invocations":0}
    saved=S(same_version=True,visible={"game_date":"2260.01.01","snapshot_id":"a"*64},snapshot=S(index=None))
    p.client=S(inspect_campaign_identity=lambda:{"date":"2260.01.01","player_country_id":0},
               describe_recovered_commands=lambda **kw:S(commands=tuple(d.COMMANDS.values())))
    service=S(provider=p,client=p.client,store=p.store,authority=S(actor_country_id=0),
              department_snapshot_source=lambda country:saved,_frame=lambda:frame)
    service._record_offer=Mock(side_effect=lambda action,candidate,frame,tool,source:source)
    original_hook=d.hook
    monkeypatch.setattr(d,"hook",lambda path: (
        (lambda *a,**kw:{"candidates":[{"parameters":target,"evidence":{"price":{"minerals":1},"price_status":"base_rule"}}],"truncated":False})
        if path==d.PRODUCT_ACTIONS[action].candidate_source else original_hook(path)))
    monkeypatch.setattr(d,"bindings_for",lambda *a,**kw:(NativeProbeBinding(
        field="country",storage_kind="ref",reference_type="CCountry",value=0),))
    def validate(**kwargs):
        cap=S(command_name=kwargs["command_name"],class_name="CAddBuildableToQueueCommand",
              context=p.store.context,candidate_id=kwargs["candidate_identity"],bindings=kwargs["bindings"])
        return validation(cap).model_copy(update=native_fields)
    p.client.validate_constraint_candidate=validate
    result={"instances":[],"rejected":[],"coverage":{"validation_attempts":0,"validated":0},"ranking":{"order_by":[]}}
    result=d.query(service,frame,{"action_type":action},target,{}, {},1,result)
    return result["instances"][0],frame


@pytest.mark.parametrize("action,target,native_cost", [
    ("upgrade_building", {"colony_id": 33, "building_object_id": 2, "zone_id": 4,
                          "target_building_id": "building_engineering_facility_2", "queue": 33},
     {"minerals": 60000000, "rare_crystals": 5000000}),
    ("upgrade_starbase", {"starbase_id": 0, "target_level": "starbase_level_starhold", "queue": 2},
     {"alloys": 100000000}),
    ("build_ship", {"shipyard_starbase_id": 0, "design_id": 3, "queue": 2}, {"alloys": 10000000}),
    ("build_colony_ship", {"shipyard_starbase_id": 0, "design_id": 9, "queue": 3, "species_id": 0},
     {"alloys": 20000000, "consumer_goods": 20000000, "food": 20000000}),
    ("enact_planet_decision", {"colony_id": 33, "definition_key": "decision_planet_luxuries_boost"},
     {"consumer_goods": 70000000}),
    ("build_outpost", {"fleet_id": 2, "system_id": 287}, {"alloys": 9000000, "influence": 7500000}),
    ("activate_tradition", {"definition_key": "tr_expansion_adopt"}, {"unity": 180000000}),
])
def test_recovered_action_cost_is_published_only_when_present(tmp_path, monkeypatch, action, target, native_cost):
    quote, frame = quote_offer(tmp_path, monkeypatch, action, target, {
        "native_cost": native_cost, "native_cost_source": "current_engine",
    })
    assert quote["price_status"] == "current_engine"
    assert quote["price_native_fixed"] == native_cost
    assert quote["price"] == {key: amount / 100000 for key, amount in native_cost.items()}
    unavailable, _ = quote_offer(tmp_path / "old-runtime", monkeypatch, action, target, {
        "native_cost": None, "native_cost_source": "unknown",
    })
    assert unavailable["price"] is None
    assert frame["post_invocations"] == 0

def test_completed_quote_qualification_keeps_reading_the_engine_price(tmp_path,monkeypatch):
    monkeypatch.setitem(d.PRODUCT_ACTIONS,"build_district",replace(d.PRODUCT_ACTIONS["build_district"],desktop_quote_totals_pending=False))
    offer,_=quote_offer(tmp_path,monkeypatch,"build_district",{"colony_id":0,"district_type":"district_generator"},
        {"native_cost":{"minerals":27000000},"native_cost_source":"current_engine"})
    assert offer["price"]=={"minerals":270.0}
    assert offer["price_status"]=="current_engine"


def test_edict_offer_separates_upfront_and_gross_monthly_without_subtracting_fund(tmp_path,monkeypatch):
    state={"edict_fund_fixed":6000000,"monthly_upkeep_sum_fixed":{},"fund_applied_to_quote":False}
    offer,frame=quote_offer(tmp_path,monkeypatch,"enable_edict",{"definition_key":"encourage_free_thought"},
        {"native_cost":{"unity":1080000},"native_monthly_upkeep":{"unity":972000},
         "native_cost_source":"current_engine","native_cost_state":state})
    assert offer["price"]=={"unity":10.8}
    assert offer["monthly_upkeep"]=={"unity":9.72}
    assert offer["monthly_upkeep_status"]=="current_engine"
    assert offer["monthly_upkeep_is_gross"] is True
    assert offer["edict_economy_state"]==state
    assert frame["post_invocations"]==0


@pytest.mark.parametrize("action,target",[
    ("disable_edict",{"definition_key":"encourage_free_thought"}),
    ("set_empire_policy",{"policy_group_key":"debris","policy_option_key":"scavenge_debris"}),
    ("activate_ascension_perk",{"definition_key":"ap_executive_vigor"}),
])
def test_proven_no_cost_retains_build_proof_and_unknown_is_not_zero(tmp_path,monkeypatch,action,target):
    offer,_=quote_offer(tmp_path,monkeypatch,action,target,
        {"native_cost":{},"native_cost_source":"engine_no_cost","native_cost_proof_sha256":"c"*64})
    assert offer["price"]=={}
    assert offer["price_status"]=="engine_no_cost"
    assert offer["price_source"]["static_proof_sha256"]=="c"*64

