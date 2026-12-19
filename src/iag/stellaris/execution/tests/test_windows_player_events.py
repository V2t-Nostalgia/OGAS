"""One event action, category-bound Broker admission and unknown/no-replay behavior."""
from types import SimpleNamespace as S
from unittest.mock import Mock
import json

import pytest

from iag.applications.native_discovery import query_native_actions
from iag.platform.player_event_windows import paired_event_state
from iag.platform.tests.test_player_event_windows import choices, option, option_wire, pause
from iag.stellaris.execution import windows_player_events as event
from iag.stellaris.execution.action_registry import ActionRisk
from iag.stellaris.execution.broker import ExecutionAuthority
from iag.stellaris.execution.native_capabilities import NativeCapabilityStore
from iag.stellaris.execution.native_play import NativePlayProvider, NativePlayService
from iag.stellaris.execution.native_runtime import NativeRuntimeResponse, NativeRuntimeOutcome
from iag.stellaris.execution.native_windows import windows_sdk
from iag.stellaris.execution.tests.test_native_capabilities import context, manifest


def rig(tmp_path):
    ctx = context().model_copy(update={"build_id": event.WINDOWS_460})
    store = NativeCapabilityStore(tmp_path/"store.sqlite", ctx)
    frame = {"world_identity":20,"instance_id":30,"country_id":0,"game_date":42,
             "paused":True,"post_invocations":0,"authorized":True,"single_player":True}
    state = paired_event_state(pause(), option_wire(option(0,"safe"),option(4,"uncertain")), pause())
    grants = ["colony"]
    window = {"state":state,"session":{"country_id":0,"world_identity":20,"instance_id":30,"token":"f"*64},
              "country":0,"rules":choices(),"locale":"en","categories":grants}
    native = {"schema":"ogas.player_event_quote.v1","country_id":0,"world_identity":20,"instance_id":30,
              "open_event_id":17,"option_index":0,"event_key":"colony.5","option_key":"colony.5.option.safe",
              "human":1,"game_date":"2200.01.02","native_is_valid":True,"native_reason":"",
              "sdk_fingerprint":ctx.sdk_fingerprint,"post_invoked":False}
    client = Mock()
    client.inspect_campaign_identity.return_value = {"date":"2200.01.02","player_country_id":0}
    client.validate_player_event_option.side_effect = lambda **kw: dict(native)
    client.select_player_event_option.return_value = NativeRuntimeResponse(
        request_id="posted",action="select_player_event_option",country_id=0,target_echo="{}",
        outcome=NativeRuntimeOutcome.CONFIRMED,detail="native_postcondition_open_event_consumed",
        build_id=ctx.build_id)
    world = S(context={"game_date":"2200.01.02"},invalidate_observations=lambda:None)
    session = {**ctx.model_dump(mode="json"),"platform":"windows-x64","pid":ctx.process_id,
               "start_ticks":ctx.process_start_ticks}
    provider = NativePlayProvider(client,session,windows_sdk(ctx.build_id),store,tmp_path/"native",world=world)
    compiled = manifest().model_copy(update={"build_id":ctx.build_id,"tools":()})
    client.describe_tools.side_effect = lambda **kw:provider.manifest(compiled)
    authority = ExecutionAuthority(application_id=event.APPLICATION,execution_authorized=True,
        granted_action_types=(event.ACTION,),actor_country_id=0,allowed_risk_classes=tuple(ActionRisk))
    service = NativePlayService(provider,authority,campaign_id="event-test")
    provider._operator = S(status=lambda:frame)
    service.event_window_source = lambda country:window
    service.event_categories_source = lambda country:tuple(grants)
    service.windows_save_basis = lambda candidate:{"posted_save_game_date":"2200.01.02",
                                                  "department_effect_basis":{"fixture":True}}
    return S(service=service,provider=provider,store=store,client=client,native=native,
             frame=frame,window=window,grants=grants)


def quote(r):
    return query_native_actions(r.service,action_type=event.ACTION,limit=1)


def test_product_quote_is_bound_and_post_stays_pending_until_a_save(tmp_path):
    r=rig(tmp_path)
    result=quote(r)
    offer,=result["instances"]
    assert offer["application_id"]=="event_choices"
    assert offer["parameter_sources"]["category"]=="colony"
    assert offer["parameter_sources"]["department"]=="economy"
    assert not r.client.select_player_event_option.called
    repeated=quote(r)
    assert len(repeated["instances"])==1
    assert repeated["instances"][0]["candidate_id"]==offer["candidate_id"]
    receipt=r.service.execute_instance(offer["instance_id"])
    assert receipt.outcome_tier=="accepted_unverified"
    assert r.client.select_player_event_option.call_count==1
    assert r.client.select_player_event_option.call_args.kwargs["expected_binding"]["human"]==1
    again=r.service.execute_instance(offer["instance_id"])
    assert again.run_id==receipt.run_id and r.client.select_player_event_option.call_count==1


@pytest.mark.parametrize("grants", [[],["first_contact"],["security"]])
def test_broker_checks_the_frozen_category_not_any_category_grant(tmp_path,grants):
    r=rig(tmp_path);offer=quote(r)["instances"][0]
    r.grants[:]=grants
    receipt=r.service.execute_instance(offer["instance_id"])
    assert receipt.outcome_tier=="rejected_before_post"
    assert "category grant" in receipt.evidence["error"]
    assert not r.client.select_player_event_option.called


@pytest.mark.parametrize("change",["human","date","key","epoch","effect"])
def test_submit_revalidates_the_same_binding_and_effect_rules(tmp_path,change):
    r=rig(tmp_path);offer=quote(r)["instances"][0]
    if change=="human":r.native["human"]=2
    if change=="date":r.native["game_date"]="2200.01.03"
    if change=="key":r.native["option_key"]="colony.5.option.uncertain"
    if change=="epoch":r.window["state"]["event_epoch"]+=1
    if change=="effect":
        previous=r.window["rules"].event
        r.window["rules"].event=lambda *a: {**previous(*a), "effective_ast_sha256": "changed-effect-ast"}
    receipt=r.service.execute_instance(offer["instance_id"])
    assert receipt.outcome_tier=="rejected_before_post"
    assert not r.client.select_player_event_option.called


def test_unknown_effect_gets_an_exact_native_quote_without_post(tmp_path):
    r=rig(tmp_path)
    r.native.update(option_index=4, option_key="colony.5.option.uncertain")
    result=query_native_actions(r.service,action_type=event.ACTION,
                               target={"open_event_id":17,"option_index":4},limit=1)
    assert result["instances"]
    assert r.client.validate_player_event_option.called
    assert not r.client.select_player_event_option.called


def test_missing_new_runtime_binding_fields_cannot_be_promoted(tmp_path):
    r=rig(tmp_path);r.native.pop("option_key")
    result=quote(r)
    assert result["status"]=="capability_gap"
    assert "bound prepare-only" in result["reason"]
    assert not r.client.select_player_event_option.called


def test_plan_application_uses_the_frozen_event_department(tmp_path):
    from iag.platform.service import PlatformService
    from iag.harness.contracts import AgentRole
    r=rig(tmp_path);offer=quote(r)["instances"][0]
    platform=S(require_scope=lambda *a:None,_in_diplomacy_dialogue=lambda _:False,native_ports=S(
        adapters={"event_choices":S(service=lambda *a:r.service)},owner=lambda *a:"event_choices"))
    resolve=lambda role:PlatformService.resolve_application(platform,"event-test","0","select_event_option",
        role,{"instance_id":offer["instance_id"]})
    assert resolve(AgentRole.ECONOMY)=="event_choices"
    with pytest.raises(ValueError,match="planning department"):
        resolve(AgentRole.DIPLOMACY)
    assert not r.client.select_player_event_option.called


def test_lost_post_reply_is_unknown_and_never_replayed(tmp_path):
    r=rig(tmp_path);offer=quote(r)["instances"][0]
    r.client.select_player_event_option.side_effect=TimeoutError("lost Post reply")
    first=r.service.execute_instance(offer["instance_id"])
    second=r.service.execute_instance(offer["instance_id"])
    assert first.outcome_tier==second.outcome_tier=="indeterminate"
    assert r.client.select_player_event_option.call_count==1


@pytest.mark.parametrize("change", [
    {"post_invoked":True}, {"native_is_valid":False}, {"sdk_fingerprint":"b"*64},
    {"country_id":1}, {"world_identity":21}, {"instance_id":31},
    {"game_date":"2200.01.03"}, {"open_event_id":18}, {"option_index":1},
    {"event_key":"colony.6"}, {"option_key":"colony.5.option.uncertain"}])
def test_specialized_contract_promotion_requires_the_exact_no_post_native_quote(tmp_path,change):
    r=rig(tmp_path);r.native.update(change)
    result=quote(r)
    assert not result["instances"]
    assert not r.store.contracts()
    assert not r.client.select_player_event_option.called


def test_event_catalog_and_quotation_are_scoped_to_current_category_departments(tmp_path):
    from iag.harness.native import NativeHarnessAdapter, EVENT_QUERY_DEPARTMENT
    from iag.harness.tools import LazyToolRegistry
    from iag.harness.contracts import AgentRole
    r=rig(tmp_path)
    adapter=NativeHarnessAdapter({("event-test","0","event_choices"):r.service}, application_id="event_choices",domain="general")
    catalog=adapter.catalog(session_id="event-test",country_id="0")
    assert catalog and all(LazyToolRegistry._allowed(AgentRole.ECONOMY,t) for t in catalog)
    assert all(not LazyToolRegistry._allowed(AgentRole.DIPLOMACY,t) for t in catalog)
    assert all(not LazyToolRegistry._allowed(AgentRole.SUPREME,t) for t in catalog)
    token=EVENT_QUERY_DEPARTMENT.set("diplomacy")
    try:
        assert not quote(r)["instances"]
        assert not r.client.validate_player_event_option.called
    finally:
        EVENT_QUERY_DEPARTMENT.reset(token)
    token=EVENT_QUERY_DEPARTMENT.set("economy")
    try:
        assert len(quote(r)["instances"])==1
    finally:
        EVENT_QUERY_DEPARTMENT.reset(token)

def test_only_category_grant_keeps_irreversible_choice_out_of_broker(tmp_path):
    from iag.rules.event_effects import option_facts, permanent_effects
    from iag.rules.parser import Node

    r = rig(tmp_path)
    rules = r.window["rules"]
    previous = rules.event_presentation
    nodes = (Node("if", children=(Node("limit", children=(Node("has_owner", value="yes"),)),
                                  Node("destroy_colony", value="yes"))),)
    rules.event_presentation = lambda *args: {
        **previous(*args), "options": {**previous(*args)["options"], 0: {
            **option_facts(nodes, rules, "en"), "permanent_effects": permanent_effects(nodes, "planet_event")}}}
    r.window["irreversible_granted"] = False
    r.service.event_irreversible_source = lambda country: r.window["irreversible_granted"]
    assert not query_native_actions(r.service, action_type=event.ACTION,
                                    target={"option_index": 0, "open_event_id": 17})["instances"]
    r.client.validate_player_event_option.assert_not_called()
    r.client.select_player_event_option.assert_not_called()

    r.window["irreversible_granted"] = True
    offer, = quote(r)["instances"]
    proof = offer["parameter_sources"]
    assert proof["requires_irreversible_authorization"] is True
    effect, = proof["effect_disclosure"]["conditional_effects"]
    assert effect["unevaluated_conditions"] == ["limit = { has_owner = yes }"]
    r.window["irreversible_granted"] = False
    receipt = r.service.execute_instance(offer["instance_id"])
    assert receipt.outcome_tier == "rejected_before_post"
    assert "Irreversible event grant" in receipt.evidence["error"]
    r.client.select_player_event_option.assert_not_called()


def test_unknown_effect_submits_with_only_category_grant(tmp_path):
    r = rig(tmp_path)
    r.window["irreversible_granted"] = False
    r.native.update(option_index=4, option_key="colony.5.option.uncertain")
    rules = r.window["rules"]
    previous = rules.event_presentation

    def presentation(*args):
        data = previous(*args)
        data["options"][4]["effect_audit"] = [
            {"reason": "unknown_effect", "script": "unresolved_effect = yes", "path": []}]
        return data

    rules.event_presentation = presentation
    result = query_native_actions(r.service, action_type=event.ACTION,
                                  target={"open_event_id": 17, "option_index": 4}, limit=1)
    offer, = result["instances"]
    proof = offer["parameter_sources"]
    assert [row["script"] for row in proof["effect_disclosure"]["hidden_or_unparsed"]] == ["unresolved_effect = yes"]
    assert "requires_irreversible_authorization" not in proof
    assert r.service.execute_instance(offer["instance_id"]).outcome_tier == "accepted_unverified"
    r.client.select_player_event_option.assert_called_once()


def test_advancing_clock_inside_pause_requires_a_matching_later_window(tmp_path):
    from copy import deepcopy
    r = rig(tmp_path)
    offer, = quote(r)["instances"]
    after = deepcopy(r.window)
    after["state"]["game_date"] = "2200.01.04"
    windows = iter((r.window, after))
    r.service.event_window_source = lambda country: next(windows)
    r.native["game_date"] = "2200.01.03"
    r.service.execute_instance(offer["instance_id"])
    assert r.client.select_player_event_option.call_count == 1
