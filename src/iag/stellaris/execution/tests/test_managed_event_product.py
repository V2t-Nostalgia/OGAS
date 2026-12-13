from types import SimpleNamespace as S
import json
from unittest.mock import Mock
import pytest
from iag.applications.native_discovery import query_native_actions
from iag.platform.tests.test_player_event_windows import choices, option, option_wire, pause
from iag.stellaris.execution.tests.test_managed_pending_product import rig as pending_rig
from iag.stellaris.execution.broker import ExecutionAuthority
from iag.stellaris.execution.native_play import NativePlayService
from iag.stellaris.execution.native_runtime import NativeRuntimeClient, NativeRuntimeResponse, NativeRuntimeOutcome, NativeRuntimeError
from iag.stellaris.execution.action_registry import ActionRisk
from iag.stellaris.execution.event_save_effects import measure_event_choice, event_choice_transition
from iag.stellaris.state.state_index import WorldStateIndex

def rig(tmp_path):
    r=pending_rig(tmp_path)
    r.provider=r.service.provider
    state=pause()
    options=option_wire(option(0,"safe"),option(4,"uncertain"))
    options["country_id"]=9
    state.update(open_events=options,event_epoch=None,managed_event_digest="snapshot-digest")
    grants=["colony"]
    window={"state":state,"session":{k:r.provider.context[k] for k in ("country_id","world_identity","instance_id","token")},
        "country":9,"rules":choices(),"locale":"en","categories":grants}
    quote={"schema":"ogas.player_event_quote.v1","country_id":9,"world_identity":20,"instance_id":30,
        "open_event_id":17,"option_index":0,"event_key":"colony.5","option_key":"colony.5.option.safe",
        "human":-1,"managed_empire":True,"game_date":"2200.01.02","native_is_valid":True,"native_reason":"",
        "sdk_fingerprint":r.provider.context["sdk_fingerprint"],"post_invoked":False}
    r.client.validate_player_event_option.side_effect=lambda **kw:dict(quote)
    r.client.select_player_event_option.return_value=NativeRuntimeResponse(
        request_id="post",action="select_player_event_option",country_id=9,build_id=r.provider.context["build_id"],
        target_echo="{}",outcome=NativeRuntimeOutcome.CONFIRMED,detail="native_postcondition_open_event_consumed")
    authority=ExecutionAuthority(application_id="event_choices",execution_authorized=True,
        granted_action_types=("select_event_option",),actor_country_id=9,allowed_risk_classes=tuple(ActionRisk))
    service=NativePlayService(r.provider,authority,campaign_id="pending-test")
    service.event_window_source=lambda country:window
    service.event_categories_source=lambda country:tuple(grants)
    service.windows_save_basis=lambda candidate:{"posted_save_game_date":"2200.01.02","department_effect_basis":{"fixture":True}}
    return S(service=service,client=r.client,window=window,grants=grants)

def test_managed_event_keeps_actor_category_and_signed_human(tmp_path):
    r=rig(tmp_path)
    offer,=query_native_actions(r.service,action_type="select_event_option",limit=1)["instances"]
    receipt=r.service.execute_instance(offer["instance_id"])
    assert receipt.outcome_tier=="accepted_unverified"
    assert r.client.select_player_event_option.call_args.kwargs["country_id"]==9
    assert r.client.select_player_event_option.call_args.kwargs["expected_binding"]["human"]==-1

def test_other_category_cannot_authorize_managed_event(tmp_path):
    r=rig(tmp_path);offer,=query_native_actions(r.service,action_type="select_event_option",limit=1)["instances"]
    r.grants[:]=["leader"]
    receipt=r.service.execute_instance(offer["instance_id"])
    assert receipt.outcome_tier=="rejected_before_post" and not r.client.select_player_event_option.called


@pytest.mark.parametrize("negative", ["disabled", "foreign"])
def test_nonselectable_event_has_no_quote_and_blocks_a_previous_offer_before_send(tmp_path, negative):
    r = rig(tmp_path)
    target = {"open_event_id": 17, "option_index": 0}
    offer, = query_native_actions(r.service, action_type="select_event_option", target=target)["instances"]
    r.client.validate_player_event_option.reset_mock()
    row, = r.window["state"]["open_events"]["events"]
    reason = "First line from game\n" * 12 + "Alloys stockpile (121.45) must be greater than or equal to 500.00"
    if negative == "disabled":
        row["options"][0].update(visible=True, allowed=False,
                                 reason_code="player_event_option_not_allowed_by_game", reason_text=reason)
    else:
        row["country_id"] = 8

    unavailable = query_native_actions(r.service, action_type="select_event_option", target=target)
    assert not unavailable["instances"]
    assert unavailable["reason"] == (reason if negative == "disabled" else "no_authorized_open_event_option")
    receipt = r.service.execute_instance(offer["instance_id"])
    assert receipt.outcome_tier == "rejected_before_post"
    if negative == "disabled":
        assert receipt.evidence["backend_evidence"]["event_option_unavailable"]["reason_text"] == reason
    r.client.validate_player_event_option.assert_not_called()
    r.client.select_player_event_option.assert_not_called()


def test_runtime_rejection_preserves_original_text_after_prepost_recheck(tmp_path):
    r = rig(tmp_path)
    offer, = query_native_actions(r.service, action_type="select_event_option", limit=1)["instances"]
    raw = "§RRequirement§!\nOriginal line 2"
    r.client.select_player_event_option.return_value = NativeRuntimeResponse(
        request_id="post", action="select_player_event_option", country_id=9, build_id=r.service.provider.context["build_id"],
        target_echo=json.dumps({"schema": "ogas.player_event_unavailable.v1", "reason_text": raw}),
        outcome=NativeRuntimeOutcome.REJECTED, detail="player_event_option_not_allowed_by_game")
    receipt = r.service.execute_instance(offer["instance_id"])
    assert receipt.outcome_tier == "rejected_before_post"
    assert receipt.evidence["backend_evidence"]["event_option_unavailable"]["reason_text"] == raw


def test_event_that_becomes_disabled_during_native_quote_keeps_its_reason(tmp_path):
    r = rig(tmp_path)
    original = r.client.validate_player_event_option.side_effect
    code = "player_event_option_not_allowed_by_game"
    raw = "§RRequirement§!\nOriginal line 2"
    r.client.validate_player_event_option.side_effect = lambda **kw: {
        **original(**kw), "native_is_valid": False, "native_reason": raw, "reason_code": code}
    rejected = query_native_actions(r.service, action_type="select_event_option",
                                   target={"open_event_id": 17, "option_index": 0})
    assert rejected["instances"] == [] and rejected["reason"] == raw
    assert rejected["rejected"][0]["reason_code"] == code
    r.client.select_player_event_option.assert_not_called()

def test_unknown_managed_effect_may_be_quoted_without_posting(tmp_path):
    r=rig(tmp_path)
    original = r.client.validate_player_event_option.side_effect
    r.client.validate_player_event_option.side_effect = lambda **kw: {
        **original(**kw), "option_index": 4, "option_key": "colony.5.option.uncertain"}
    result=query_native_actions(r.service,action_type="select_event_option",target={"open_event_id":17,"option_index":4})
    assert result["instances"]
    assert r.client.validate_player_event_option.called and not r.client.select_player_event_option.called

@pytest.mark.parametrize("managed",[False,True])
def test_signed_human_only_accepted_with_managed_native_binding(managed):
    client=NativeRuntimeClient("unused")
    body={"schema":"ogas.player_event_quote.v1","country_id":9,"world_identity":20,"instance_id":30,
        "open_event_id":17,"option_index":0,"event_key":"colony.5","option_key":"colony.5.option.safe",
        "human":-1,"managed_empire":managed,"game_date":"2200.01.02","native_is_valid":True,"native_reason":"",
        "sdk_fingerprint":"a"*64,"post_invoked":False}
    client._request=Mock(return_value=NativeRuntimeResponse(request_id="test",action="validate_player_event_option",
        country_id=9,build_id="test-windows",target_echo=json.dumps(body),outcome=NativeRuntimeOutcome.CONFIRMED,detail="valid"))
    args=dict(request_id="test",country_id=9,world_identity=20,instance_id=30,token="f"*64,open_event_id=17,option_index=0)
    if managed:assert client.validate_player_event_option(**args)["human"]==-1
    else:
        with pytest.raises(NativeRuntimeError):client.validate_player_event_option(**args)

def test_ai_event_selection_requires_origin_and_visible_effect():
    # Canonical save repeats player_event at the top level on its own line.
    before=WorldStateIndex('country={9={name="x"}}\nplayer_event={id=17 event="colony.5" country=9 scope={type=country id=9}}')
    after=WorldStateIndex('country={9={timed_modifier={items={{modifier="bonus" days=10}}}}}\nopen_player_event_selection_history={selected={{player_event=17 human=-1 option=0}}}')
    target={"open_event_id":17,"option_index":0}
    proof={"event_key":"colony.5","human_id":-1,"managed_empire":True,"country_modifiers":["bonus"]}
    left=measure_event_choice(target,9,before,before.numeric_map("country")[9],proof)
    right=measure_event_choice(target,9,after,after.numeric_map("country")[9],proof)
    assert event_choice_transition(target,left,right,proof) is True
    right["declared_country_modifiers"]=[]
    assert event_choice_transition(target,left,right,proof) is None
