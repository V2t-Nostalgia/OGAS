from types import SimpleNamespace as S
import pytest
from pydantic import ValidationError
from iag.stellaris.execution import science_next_actions_t378 as a
from iag.stellaris.execution.science_next_targets_t378 import TARGET_MODELS,ScienceNextArchive
from iag.stellaris.execution.science_next_profile_t378 import BINARY_SHA256,EXHIBIT_NATIVE_TYPE
from iag.stellaris.state.state_index import WorldStateIndex

BASE={"exhibit_id":9,"expected_specimen_key":"own_poster"}
TARGETS={key:{**BASE,**({"enabled":False} if key==a.TOGGLE else {})} for key in TARGET_MODELS}


def world(*,displayed=(9,),stored=(),state="locked",active=False,owner=0,
          records=None,unity="500",energy="600",archive=True):
    records=records if records is not None else {
        identity:("own_poster",state,active,owner) for identity in (*displayed,*stored)}
    rows="\n".join(f'''{identity}=
{{
owner={country}
exhibit_state={status}
{"activated=yes" if enabled else ""}
specimen={{
specimen="{key}"
origin="captured_source"
date_added="2209.09.02"
data={{1}}
types={{64}}
}}
}}''' for identity,(key,status,enabled,country) in records.items())
    module=f'''standard_grand_archive_module={{
	exhibits={{aesthetic_wonder={{{" ".join(str(x) for x in displayed)}}}}}
storage_slots={{{" ".join(str(x) for x in stored)}}}
}}''' if archive else ""
    return f'''country={{
0=
{{
modules={{
standard_economy_module={{resources={{
unity={unity}
energy={energy}
}}}}
{module}
}}
}}
1={{}}
}}
exhibits={{
{rows}
}}
'''


def saved(**kwargs):
    return S(same_version=True,snapshot=S(index=WorldStateIndex(world(**kwargs))),
             visible={"country_id":0,"snapshot_id":"before","game_date":"2220.10.01"})


def catalog(*,unlocked=False,active=False,rows=None):
    rows=rows if rows is not None else [{
        "exhibit_id":9,"owner":0,"location":"displayed","exhibition_index":6,"exhibit_index":2,
        "unlocked":unlocked,"active":active}]
    return S(build_id="sha256:"+BINARY_SHA256,science_next_archive={
        "schema_version":"ogas.science_next_archive.v1","owner":0,"rows":rows,"truncated":False})


def source_for(action):
    return saved(state="unlocked",active=True) if action==a.TOGGLE else (
        saved(displayed=(),stored=(9,)) if action==a.DISPLAY else saved())


def effect(action,after,*,before=None,target=None,proof=None,date="2220.10.01",**quotes):
    target=target or TARGETS[action]
    posted={"game_date":"2220.10.01","department_effect_basis":
            a.basis(action,target,0,before or source_for(action),**quotes) if proof is None else proof}
    return a.read_effect(action,target,0,{"gamestate":after,"name":"after.sav",
        "sha256":"after","date":date},posted)


@pytest.mark.parametrize("action",TARGETS)
def test_strict_registry_compatible_models(action):
    from iag.stellaris.execution.action_registry import SemanticTarget
    cls=type("ArchiveTarget",(TARGET_MODELS[action],SemanticTarget),{})
    assert cls.model_validate(TARGETS[action]).model_dump()==TARGETS[action]
    for bad in (True,-1,0xFFFFFFFF,"9"):
        with pytest.raises(ValidationError):
            cls.model_validate({**TARGETS[action],"exhibit_id":bad})
    with pytest.raises(ValidationError):
        cls.model_validate({**TARGETS[action],"country":1})


@pytest.mark.parametrize("action",TARGETS)
def test_current_own_candidates_and_version_mismatch(action):
    source=source_for(action)
    rows=a.candidates(action,source,target=TARGETS[action])["candidates"]
    assert rows[0]["parameters"]==TARGETS[action]
    assert rows[0]["evidence"]["eligibility"]=="requires_current_native_validation"
    source.same_version=False
    assert not a.candidates(action,source,target=TARGETS[action])["candidates"]


def test_index_values_come_from_native_container_not_saved_or_rule_order():
    index=saved().snapshot.index
    rows={v.field:v for v in a.bindings(a.UNLOCK,BASE,0,index,catalog=catalog())}
    assert rows["exhibition_index"].value==6 and rows["exhibit_index"].value==2
    assert rows["country"].reference_type=="CCountry"
    with pytest.raises(ValueError,match="producer unavailable"):
        a.bindings(a.UNLOCK,BASE,0,index)
    c=catalog();c.build_id="other"
    with pytest.raises(ValueError,match="exact-build"):
        a.bindings(a.UNLOCK,BASE,0,index,catalog=c)
    c=catalog();c.science_next_archive["owner"]=1
    with pytest.raises(ValueError,match="different actor"):
        a.bindings(a.UNLOCK,BASE,0,index,catalog=c)
    for rows in ([],catalog().science_next_archive["rows"]*2):
        with pytest.raises(ValueError,match="absent or ambiguous"):
            a.bindings(a.UNLOCK,BASE,0,index,catalog=catalog(rows=rows))


@pytest.mark.parametrize("action",(a.SELL,a.STORE,a.DISPLAY))
def test_specimens_use_current_generation_checked_sdk_object_type(action):
    assert EXHIBIT_NATIVE_TYPE == "CExhibit"
    rows=a.bindings(action,BASE,0,source_for(action).snapshot.index)
    assert [(r.field,r.storage_kind,r.reference_type,r.value) for r in rows]==[
        ("country","ref","CCountry",0),("exhibit","ref",EXHIBIT_NATIVE_TYPE,9)]


def test_toggle_requires_current_native_state_for_requested_boolean():
    source=source_for(a.TOGGLE)
    assert len(a.bindings(a.TOGGLE,TARGETS[a.TOGGLE],0,source.snapshot.index,
                          catalog=catalog(unlocked=True,active=True)))==3
    for c in (catalog(unlocked=False,active=True),catalog(unlocked=True,active=False)):
        with pytest.raises(ValueError,match="Native exhibit state"):
            a.bindings(a.TOGGLE,TARGETS[a.TOGGLE],0,source.snapshot.index,catalog=c)


@pytest.mark.parametrize("action",TARGETS)
def test_foreign_missing_replaced_targets_never_bind(action):
    source=source_for(action)
    for owner in (1,):
        assert not a.candidates(action,saved(owner=owner),target=TARGETS[action])["candidates"]
    for target in ({**TARGETS[action],"exhibit_id":3},
                   {**TARGETS[action],"expected_specimen_key":"changed"}):
        with pytest.raises(ValueError):
            a.bindings(action,target,0,source.snapshot.index,catalog=catalog())
    assert a.inventory(saved(archive=False).snapshot.index,0) is None


def test_saved_filters_and_native_eligibility_remain_distinct():
    assert not a.candidates(a.UNLOCK,saved(),definition_key="changed")["candidates"]
    assert not a.candidates(a.UNLOCK,saved(),where={"exhibit_id":10})["candidates"]
    assert not a.candidates(a.TOGGLE,saved())["candidates"]
    assert not a.candidates(a.DISPLAY,saved())["candidates"]
    with pytest.raises(ValueError):
        a.candidates(a.SELL,saved(),where={"actor":0})
    with pytest.raises(ValueError,match="engine evaluation"):
        a.candidates(a.UNLOCK,saved(),resource_key="unity")


@pytest.mark.parametrize("action,after",[
    (a.UNLOCK,world(state="unlocked",active=True)),
    (a.TOGGLE,world(state="unlocked",active=False)),
    (a.STORE,world(displayed=(),stored=(200,))),
    (a.DISPLAY,world(displayed=(300,),stored=())),
    (a.SELL,world(displayed=(),stored=())),
])
def test_declared_effects_allow_new_ids_and_ignore_unrelated_changes(action,after):
    assert effect(action,after)["verified"] is True
    assert effect(action,after.replace("energy=600","energy=9999")+"\nother_research={points=123}")["verified"] is True
    assert effect(action,after,proof={})["verified"] is None
    assert effect(action,after,date="2220.09.30")["verified"] is None
    assert effect(action,world(archive=False))["verified"] is None


def test_source_membership_and_new_selected_destination_member_are_declared():
    before=saved(displayed=(9,),stored=(10,))
    unchanged=world(displayed=(),stored=(10,))
    assert effect(a.STORE,unchanged,before=before)["verified"] is None
    assert effect(a.STORE,world(displayed=(9,),stored=(10,200)),before=before)["verified"] is None
    wrong=world(displayed=(),stored=(10,200),records={
        10:("own_poster","locked",False,0),200:("wrong_key","locked",False,0)})
    assert effect(a.STORE,wrong,before=before)["verified"] is None
    assert effect(a.STORE,world(displayed=(),stored=(10,200)),before=before)["verified"] is True
    assert effect(a.STORE,world(displayed=(),stored=(9,)))["verified"] is True


def test_unrelated_same_type_specimens_may_change_during_the_selected_effect():
    before=saved(displayed=(9,),stored=(10,))
    # An unrelated same-type destination is gone, while the selected payload
    # has moved to the new object. No total-count invariant is required.
    assert effect(a.STORE,world(displayed=(),stored=(200,)),before=before)["verified"] is True
    # Selling the selected object succeeds even if another same-type object
    # independently appears in the actor's inventory.
    assert effect(a.SELL,world(displayed=(300,)))["verified"] is True


def test_selected_payload_identity_survives_durable_json_basis():
    import json
    proof=json.loads(json.dumps(a.basis(a.STORE,BASE,0,saved())))
    assert effect(a.STORE,world(displayed=(),stored=(200,)),proof=proof)["verified"] is True


def test_empty_or_changed_slot_still_records_selected_specimen_removal():
    empty=world(records={9:("","unlocked",False,0)})
    assert effect(a.SELL,empty)["verified"] is True
    assert effect(a.SELL,world())["verified"] is None


def test_sale_credit_compares_only_engine_quoted_resources():
    quote={"unity":12500000}
    receipt=effect(a.SELL,world(displayed=(),unity="625",energy="99999"),
                   quoted_credit_native_fixed=quote)
    assert receipt["verified"] is True and receipt["observed"]["credit_check"]["exact_match"] is True
    mismatch=effect(a.SELL,world(displayed=(),unity="624"),quoted_credit_native_fixed=quote)
    assert mismatch["verified"] is True and mismatch["observed"]["credit_check"]["exact_match"] is False
    unknown=effect(a.SELL,world(displayed=()))
    assert "credit_check" not in unknown["observed"]
    q=a.quote_data(S(native_cost_state={"schema":"ogas.science_next_sale_credit.v1","credit_native_fixed":quote}))
    assert q["credit_status"]=="current_engine" and q["credit_native_fixed"]==quote
    assert a.quote_data(S(native_cost_state=None))["credit_status"]=="unknown"


def test_native_producer_json_is_strict_and_default_free():
    profile=ScienceNextArchive.model_validate_json(__import__("json").dumps(catalog().science_next_archive))
    assert profile.rows[0].exhibition_index==6
    invalid=catalog().science_next_archive
    invalid["rows"][0]["exhibit_id"]=True
    with pytest.raises(ValidationError):
        ScienceNextArchive.model_validate(invalid)


def test_composed_catalog_preserves_current_archive_indices():
    from iag.stellaris.execution.native_runtime import NativeRecoveredCommandCatalog
    directory = NativeRecoveredCommandCatalog.model_validate_json(__import__("json").dumps({
        "schema_version": "iag.recovered_command_catalog.v1",
        "build_id": "sha256:" + BINARY_SHA256, "process_id": 1, "instance_id": 2,
        "commands": ["unlock_exhibit"], "science_next_archive": catalog().science_next_archive,
    }))
    rows = {r.field: r for r in a.bindings(a.UNLOCK, BASE, 0, saved().snapshot.index, directory)}
    assert (rows["exhibition_index"].value, rows["exhibit_index"].value) == (6, 2)


def test_composed_save_basis_carries_only_quoted_sale_credit():
    from iag.stellaris.execution.native_play import NativePlayService
    source = saved()
    service = S(client=S(inspect_campaign_identity=lambda: {"date": "2220.10.01"}),
                department_snapshot_source=lambda owner: source if owner == 0 else None)
    candidate = S(tool=S(action_type=a.SELL), actor_country_id=0, target=BASE,
                  validation={"native_cost_state": {
                      "schema": "ogas.science_next_sale_credit.v1",
                      "credit_native_fixed": {"unity": 12500000},
                  }})
    posted = NativePlayService.windows_save_basis(service, candidate)
    assert posted["department_effect_basis"]["credit"] == {
        "quote": {"unity": 12500000}, "before": {"unity": "500"},
    }
    receipt = effect(a.SELL, world(displayed=(), unity="625", energy="99999"),
                     proof=posted["department_effect_basis"])
    assert receipt["verified"] is True
    assert receipt["observed"]["credit_check"]["exact_match"] is True
