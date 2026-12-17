from types import SimpleNamespace as S
from unittest.mock import Mock
import json
import pytest
from iag.applications.native_discovery import query_native_actions
from iag.stellaris.execution import managed_pending_product as pending
from iag.stellaris.execution.action_registry import ActionRisk
from iag.stellaris.execution.broker import ExecutionAuthority
from iag.stellaris.execution.native_capabilities import NativeCapabilityStore
from iag.stellaris.execution.native_play import NativePlayProvider, NativePlayService
from iag.stellaris.execution.native_runtime import NativeRuntimeResponse, NativeRuntimeOutcome
from iag.stellaris.execution.native_windows import windows_sdk
from iag.stellaris.execution.tests.test_native_capabilities import context, manifest
from iag.stellaris.state.state_index import WorldStateIndex

def rig(tmp_path, *, local_player=False, queued=False):
    from iag.stellaris.execution.product_actions import QUEUED_GALACTIC_STANCE, WINDOWS_461

    ctx = context().model_copy(update={"build_id": WINDOWS_461 if queued else pending.WINDOWS_460, "country_id":9})
    store = NativeCapabilityStore(tmp_path/"store.sqlite", ctx)
    frame = {"world_identity":20,"instance_id":30,"country_id":9,"game_date":42,
             "paused":True,"post_invocations":0,"authorized":True,"single_player":True}
    state = {"schema_version":"iag.galactic_community_vote_state.v1","country_id":9,
        "is_member":True,"is_council":False,"member_count":2,"vote_length":720,
        "days_elapsed":3,"cooldown":0,"abstain_is_default":True,"truncated":False,
        "voting_resolution":{"resolution_id":11,"resolution_type_key":"resolution_test",
            "proposer_country_id":0,"target_country_id":4294967295,"supporting_count":1,
            "opposing_count":0,"country_stance":"support","abstain_is_default":True},
        "proposed_resolutions":[]}
    if queued:
        state["proposed_resolutions"] = [{**state["voting_resolution"], "resolution_id": 12}]
    caps = {"schema":"ogas.managed_empire_control.v1","build_id":ctx.build_id,
        "sdk_fingerprint":ctx.sdk_fingerprint,"available":True,"hooks_installed":True,
        "shape_verified":True,"reload_restore":True,"test_instance_only":True,
        "event_auto_answer_covered":False,"world_generation":1,
        "supported_actions":sorted(action for action, row in pending.PRODUCT_ACTIONS.items()
                                   if row.managed_migrated and row.managed_capability_group is None),
        "event_control":{"hook_installed":True,"shape_verified":True},
        "pending_diplomacy_control":{"enum_supported":True},
        "voting_control":{"federation_enum_supported":True,"galactic_community_enum_supported":True},
        "control":{"process_id":ctx.process_id,"world_ptr":20,"claimed":[
            {"country_id":9,"generation":1,"claim_sequence":1,"state":"active"}]}}
    client = Mock();client.describe_managed_empire_control.return_value=caps
    client.inspect_campaign_identity.return_value={"date":"2200.01.02","player_country_id":9 if local_player else 0}
    posts=[]
    role = "player" if local_player else "managed"

    def request(**kw):
        command = "oppose_proposed_resolution_command" if queued else "cast_vote_command"
        echo = "12:oppose_proposed" if queued else "11:oppose"
        if kw["action"]=="inspect_galactic_community_votes":payload=state;detail="current"
        elif kw["action"]==f"validate_{role}_galactic_vote":
            payload={"schema":"ogas.managed_command_quote.v1","command":command,
                "country_id":9,"target":echo,"native_is_valid":True,"native_reason":"","post_invoked":False}
            detail="native_quote_without_post"
        elif kw["action"]==f"cast_{role}_galactic_vote":
            posts.append(kw)
            payload={"schema":"ogas.managed_command_post.v1","command":command,
                "country_id":9,"target":echo,"posted":True};detail="native_posted_awaiting_save_verification"
        else:raise AssertionError(kw)
        return NativeRuntimeResponse(request_id=kw["request_id"],action=kw["action"],country_id=9,
            target_echo=json.dumps(payload),outcome=NativeRuntimeOutcome.CONFIRMED,detail=detail,build_id=ctx.build_id)
    client._request.side_effect=request
    session={**ctx.model_dump(mode="json"),"platform":"windows-x64","pid":ctx.process_id,
        "start_ticks":ctx.process_start_ticks,"country_id":9,"controller_country_id":0,"token":"f"*64,
        "execution_scope":{"schema_version":"ogas.execution_scope.v1","kind":"managed_empire",
            "world_generation":1,"claim_sequence":1}}
    if local_player:
        session.pop("execution_scope")
        session.pop("controller_country_id")
    world=S(context={"game_date":"2200.01.02"},invalidate_observations=lambda:None)
    provider=NativePlayProvider(client,session,windows_sdk(ctx.build_id),store,tmp_path/"native",world=world)
    compiled=manifest().model_copy(update={"build_id":ctx.build_id,"tools":()})
    client.describe_tools.side_effect=lambda **kw:provider.manifest(compiled)
    authority=ExecutionAuthority(application_id="etc",execution_authorized=True,
        granted_action_types=(QUEUED_GALACTIC_STANCE if queued else "cast_galactic_vote",),
        actor_country_id=9,allowed_risk_classes=tuple(ActionRisk))
    service=NativePlayService(provider,authority,campaign_id="pending-test")
    provider._operator=S(status=lambda:frame)
    raw='resolution={ 11={ type="resolution_test" supporters={ 9 } } }'
    if queued:
        raw = 'resolution={ 12={ type="resolution_test" supporters={ 9 } } }\ngalactic_community={ members={ 9 } proposed={ 12 } }'
    saved=S(same_version=True,visible={"game_date":"2200.01.02","snapshot_id":"a"*64},
            snapshot=S(index=WorldStateIndex(raw)))
    service.department_snapshot_source=lambda country:saved
    return S(service=service,client=client,state=state,caps=caps,frame=frame,posts=posts,store=store)

def quote(r):
    return query_native_actions(r.service,action_type="cast_galactic_vote",
        target={"resolution_id":11,"stance":"oppose"},limit=1)

def test_galcom_offer_broker_post_and_idempotency(tmp_path):
    r=rig(tmp_path);offer,=quote(r)["instances"]
    assert not r.posts
    result=r.service.execute_instance(offer["instance_id"])
    assert result.outcome_tier=="accepted_unverified"
    assert len(r.posts)==1
    again=r.service.execute_instance(offer["instance_id"])
    assert again.run_id==result.run_id and len(r.posts)==1


@pytest.mark.parametrize("local_player", [True, False])
def test_queued_stance_uses_bound_empire_queue_command_and_replay(tmp_path, local_player):
    from iag.stellaris.execution.product_actions import QUEUED_GALACTIC_STANCE

    r = rig(tmp_path, local_player=local_player, queued=True)
    target = {"resolution_id": 12, "stance": "oppose"}
    result = query_native_actions(r.service, action_type=QUEUED_GALACTIC_STANCE, target=target, limit=1)
    offer, = result["instances"]
    assert r.store.get(offer["candidate_id"]).command_name == "oppose_proposed_resolution_command"
    assert not r.posts
    posted = r.service.execute_instance(offer["instance_id"])
    assert posted.outcome_tier == "accepted_unverified"
    assert len(r.posts) == 1 and r.posts[0]["target_fields"][-2:] == ("12", "oppose_proposed")
    assert r.service.execute_instance(offer["instance_id"]).run_id == posted.run_id
    assert len(r.posts) == 1


def test_queued_stance_cannot_use_a_resolution_that_moved_to_the_floor(tmp_path):
    from iag.stellaris.execution.product_actions import QUEUED_GALACTIC_STANCE

    r = rig(tmp_path, local_player=True, queued=True)
    target = {"resolution_id": 12, "stance": "oppose"}
    offer, = query_native_actions(r.service, action_type=QUEUED_GALACTIC_STANCE, target=target, limit=1)["instances"]
    r.state["voting_resolution"] = r.state["proposed_resolutions"].pop()
    assert r.service.execute_instance(offer["instance_id"]).outcome_tier == "rejected_before_post"
    assert not r.posts


def test_withdrawal_requires_same_day_owner_witness():
    from iag.stellaris.execution.queued_galactic_stance import withdrawal, read_withdrawal
    from iag.stellaris.execution.product_actions import WITHDRAW_GALACTIC_PROPOSAL

    target = {"resolution_id": 12}
    before_text = 'resolution={12={type=resolution_test country=9}}\ngalactic_community={members={9 10} proposed={12} voting=1}'
    before = withdrawal(target, 9, WorldStateIndex(before_text))
    assert before and before["queued"]
    assert withdrawal(target, 10, WorldStateIndex(before_text)) is None
    posted = {"department_effect_basis": {"owner": 9, "target": target, "before": before}, "game_date": "2200.01.02"}
    after = before_text.replace("proposed={12}", "proposed={}")
    save = {"gamestate": after, "name": "after.sav", "date": "2200.01.02", "sha256": "b" * 64}
    assert read_withdrawal(WITHDRAW_GALACTIC_PROPOSAL, target, 9, save, posted)["verified"] is True
    assert read_withdrawal(WITHDRAW_GALACTIC_PROPOSAL, target, 9, {**save, "date": "2200.02.01"}, posted)["verified"] is None
    save["gamestate"] = after.replace("voting=1", "voting=12")
    assert read_withdrawal(WITHDRAW_GALACTIC_PROPOSAL, target, 9, save, posted)["verified"] is None


def test_queued_stance_readback_uses_queue_membership_and_a_real_stance_change():
    from iag.stellaris.execution.queued_galactic_stance import queued_stance, read_effect
    from iag.stellaris.execution.product_actions import QUEUED_GALACTIC_STANCE

    target = {"resolution_id": 12, "stance": "oppose"}
    before_text = 'resolution={12={type=resolution_test supporters={9}}}\ngalactic_community={members={9} proposed={12}}'
    before = queued_stance(target, 9, WorldStateIndex(before_text))
    assert before["stance"] == "support"
    posted = {"department_effect_basis": {"before": before}, "game_date": "2200.01.02"}
    after = before_text.replace("supporters", "opponents")
    save = {"gamestate": after, "name": "after.sav", "date": "2200.02.01", "sha256": "b" * 64}
    assert read_effect(QUEUED_GALACTIC_STANCE, target, 9, save, posted)["verified"] is True
    save["gamestate"] = after.replace("proposed={12}", "proposed={}")
    assert read_effect(QUEUED_GALACTIC_STANCE, target, 9, save, posted)["verified"] is None


def test_queued_stance_uses_resolution_identity_when_order_changes(tmp_path):
    from iag.stellaris.execution.product_actions import QUEUED_GALACTIC_STANCE
    from iag.stellaris.execution.queued_galactic_stance import queued_stance, read_effect

    r = rig(tmp_path, local_player=True, queued=True)
    proposed = r.state["proposed_resolutions"]
    proposed.append({**proposed[0], "resolution_id": 7})
    target = {"resolution_id": 12, "stance": "oppose"}
    offer, = query_native_actions(r.service, action_type=QUEUED_GALACTIC_STANCE, target=target, limit=1)["instances"]
    proposed.reverse()
    assert r.service.execute_instance(offer["instance_id"]).outcome_tier == "accepted_unverified"
    post, = r.posts
    assert post["target_fields"][-2:] == ("12", "oppose_proposed")

    before_text = 'resolution={12={type=target supporters={9}} 7={type=distractor opponents={9}}}'
    before_text += '\ngalactic_community={members={9} proposed={12 7}}'
    before = queued_stance(target, 9, WorldStateIndex(before_text))
    reordered = before_text.replace("proposed={12 7}", "proposed={7 12}")
    save = {"gamestate": reordered, "name": "after.sav", "date": "2200.01.02", "sha256": "b" * 64}
    posted = {"department_effect_basis": {"before": before}, "game_date": "2200.01.02"}
    assert before["stance"] == "support"
    assert read_effect(QUEUED_GALACTIC_STANCE, target, 9, save, posted)["verified"] is None
    save["gamestate"] = reordered.replace("type=target supporters", "type=target opponents")
    assert read_effect(QUEUED_GALACTIC_STANCE, target, 9, save, posted)["verified"] is True


def test_native_binding_accepts_paused_claim_only_with_readonly_option(tmp_path):
    from iag.stellaris.execution.native_windows import bind_managed_session
    r = rig(tmp_path)
    actor = r.caps["control"]["claimed"][0]
    actor["state"] = "decision_paused"
    host = {**r.service.provider.context, "country_id": 0}
    r.client.session_identity.return_value = {"process_id": host["pid"], "world_identity": 20,
        "country_id": 0, "game_date": 42}
    r.client.managed_empire_control.return_value = {"claimed": [actor]}
    r.client.research_session.return_value = S(outcome=S(value="confirmed"), detail="bound")
    with pytest.raises(ValueError, match="active acknowledged"):
        bind_managed_session(r.client, host, country_id=9, path=tmp_path/"denied.json")
    r.client.research_session.assert_not_called()
    bound = bind_managed_session(r.client, host, country_id=9, path=tmp_path/"read.json", read_only=True)
    assert bound["country_id"] == 9 and bound["execution_scope"]["claim_sequence"] == 1
    assert r.client.research_session.call_args.kwargs["operation"] == "bind"


def test_repeated_quote_keeps_contract_identity_after_first_validation(tmp_path):
    r = rig(tmp_path)
    first, = quote(r)["instances"]
    second, = quote(r)["instances"]
    assert first["candidate_id"] == second["candidate_id"]
    assert not r.posts


def test_expired_floor_never_posts(tmp_path):
    r=rig(tmp_path);offer,=quote(r)["instances"]
    r.state["voting_resolution"]=None
    result=r.service.execute_instance(offer["instance_id"])
    assert result.outcome_tier=="rejected_before_post" and not r.posts

def test_released_claim_never_posts(tmp_path):
    r=rig(tmp_path);offer,=quote(r)["instances"]
    r.caps["control"]["claimed"]=[]
    with pytest.raises(ValueError, match="claim identity changed"):
        r.service.execute_instance(offer["instance_id"])
    assert not r.posts

def test_unknown_post_reply_is_not_retried(tmp_path):
    r=rig(tmp_path);offer,=quote(r)["instances"]
    original=r.client._request.side_effect
    def lose_reply(**kw):
        result=original(**kw)
        if kw["action"]=="cast_managed_galactic_vote":
            raise TimeoutError("lost after native Post")
        return result
    r.client._request.side_effect=lose_reply
    first=r.service.execute_instance(offer["instance_id"])
    again=r.service.execute_instance(offer["instance_id"])
    assert first.outcome_tier==again.outcome_tier=="indeterminate"
    assert len(r.posts)==1

def test_resolution_save_effect_uses_actor_membership_not_player():
    index=WorldStateIndex('resolution={ 11={ type="x" supporters={ 0 } opponents={ 9 } } }')
    result=pending.measure("cast_galactic_vote",{"resolution_id":11,"stance":"oppose"},9,index)
    assert result["stance"]=="oppose"
    assert result["supporters"]==[0] and result["opponents"]==[9]


@pytest.mark.parametrize("tag,flag", [
    ("action_form_research_agreement", "research_agreement"),
    ("action_form_commercial_pact", "commercial_pact"),
    ("action_form_migration_pact", "migration_access"),
    ("action_form_non_aggression_pact", "non_aggression_pledge"),
    ("action_form_defensive_pact", "defensive_pact"),
    ("action_embassy", "embassy"),
])
def test_pact_settlement_requires_consumed_exact_incoming_and_both_relations(tag, flag):
    target={"pending_action_id": 1194017685497, "accept": True}
    def world(pending_action, ours, theirs):
        from textwrap import indent
        def country(other, agreement, incoming=""):
            return ("incoming_actions={\n" + indent(incoming, "\t") + "\n}\n"
                    "relations_manager={\n\trelation={\n\t\tcountry=" + str(other) +
                    "\n\t\t" + flag + "=" + agreement + "\n\t}\n}\n")
        return ("country=\n{\n\t9=\n\t{\n" + indent(country(0, ours, pending_action), "\t\t") +
                "\t}\n\t0=\n\t{\n" + indent(country(9, theirs), "\t\t") + "\t}\n}")
    incoming='{\n'+tag+'={\nid=1194017685497\nactor=0\nrecipient=9\ntype=propose\n}\n}'
    left=world(incoming,"no","no")
    before=pending.measure("respond_to_diplomatic_action",target,9,WorldStateIndex(left))
    assert before["origin"]["tag"]==tag
    for right, expected in [(world("", "yes", "yes"),True),
                             (world("", "yes", "no"),None),
                             (world(incoming, "yes", "yes"),None),
                             (world("", "no", "no"),None)]:
        save={"gamestate":right,"name":"after.sav","sha256":"a"*64,"date":"2255.02.01"}
        posted={"game_date":"2255.02.01","department_effect_basis":{"before":before}}
        assert pending.read_effect("respond_to_diplomatic_action",target,9,save,posted)["verified"] is expected
    other={"pending_action_id":1194017685498,"accept":True}
    assert pending.measure("respond_to_diplomatic_action",other,9,WorldStateIndex(left)) is None


def test_federation_vote_reader_joins_proposer_nonce_to_scoped_voter():
    target={"pending_action_id":1198295875584,"support":True}
    country="""proposed_actions={
        {
            action_vote_for_federation_law={id=1198295875584 actor=0 recipient=0 law=fleet_contribution_low}
            vote={ {voter=0 vote=yes} {voter=9 vote=neutral} }
        }
    }"""
    federation="""members={0 9}
    federation_progression={laws={law_category_fleet_contribution=fleet_contribution_none}}"""
    class Index:
        text = ""
        def optional_numeric_map(self, name):
            return {"country":{0:country},"federation":{0:federation}}.get(name,{})
    left=pending.measure("vote_on_diplomatic_action",target,9,Index())
    assert left["own_vote"]=="neutral" and left["origin"]["law"]=="fleet_contribution_low"
    assert pending.measure("vote_on_diplomatic_action",target,8,Index()) is None
    country=country.replace("voter=9 vote=neutral","voter=9 vote=yes")
    assert pending.measure("vote_on_diplomatic_action",target,9,Index(),left)["own_vote"]=="yes"
    country=""
    federation=federation.replace("fleet_contribution_none","fleet_contribution_low")
    after=pending.measure("vote_on_diplomatic_action",target,9,Index(),left)
    assert after["proposal_present"] is False and after["origin"]==left["origin"]
    assert "fleet_contribution_low" in after["laws"].values()


@pytest.mark.parametrize(("tag", "recipient", "members_after"), [
    ("action_invite_to_federation", 8, "0 8 9 37"),
    ("action_kick_from_federation", 37, "0 9"),
])
def test_federation_members_vote_on_exact_invite_or_kick(tag, recipient, members_after):
    target = {"pending_action_id": 1198295875584, "support": True}
    country = (f"proposed_actions={{ {{ {tag}={{id=1198295875584 actor=0 recipient={recipient} "
               "waiting_for_vote=yes} vote={{voter=0 vote=yes} {voter=9 vote=neutral} {voter=37 vote=yes}} } }")
    index = S(optional_numeric_map=lambda name: {"country": {0: country},
                                                "federation": {0: "members={0 9 37}"}}.get(name, {}), text="")
    before = pending.measure("vote_on_diplomatic_action", target, 9, index)
    assert before["own_vote"] == "neutral"
    assert pending.measure("vote_on_diplomatic_action", target, 8, index) is None
    after = S(optional_numeric_map=lambda name: {"country": {0: ""},
                                                "federation": {0: f"members={{ {members_after} }}"}}.get(name, {}), text="")
    result = pending.measure("vote_on_diplomatic_action", target, 9, after, before)
    assert result["federation_id"] == before["federation_id"] and result["own_vote"] is None


def test_local_player_pending_uses_local_wire_commands_and_existing_broker(tmp_path):
    r = rig(tmp_path, local_player=True)
    offer, = quote(r)["instances"]
    assert not r.posts
    result = r.service.execute_instance(offer["instance_id"])
    assert result.outcome_tier == "accepted_unverified"
    assert len(r.posts) == 1 and r.posts[0]["action"] == "cast_player_galactic_vote"
    assert r.service.execute_instance(offer["instance_id"]).run_id == result.run_id
    r.client.describe_managed_empire_control.assert_not_called()


def test_local_player_expired_vote_never_posts(tmp_path):
    r = rig(tmp_path, local_player=True)
    offer, = quote(r)["instances"]
    r.state["voting_resolution"] = None
    assert r.service.execute_instance(offer["instance_id"]).outcome_tier == "rejected_before_post"
    assert not r.posts


def test_native_player_route_rejects_managed_context(tmp_path):
    from iag.stellaris.execution.windows_managed_pending import PendingRoute

    r = rig(tmp_path)
    with pytest.raises(ValueError, match="local-player"):
        PendingRoute(r.client, r.service.provider.context, local_player=True)
    r.client._request.assert_not_called()

@pytest.mark.parametrize("local_player", [False, True])
def test_player_inbox_quote_exposes_native_proposal_context(tmp_path, local_player):
    r = rig(tmp_path, local_player=local_player)
    action = "respond_to_diplomatic_action"
    pending_id = (17 << 32) | 9
    target = {"pending_action_id": pending_id, "accept": True}
    r.service.authority = r.service.authority.model_copy(update={"granted_action_types": (action,)})
    proposal = {"pending_action_id": pending_id, "action_tag": "action_embassy",
                "actor_country_id": 8, "recipient_country_id": 9,
                "can_accept": True, "can_reject": True, "expire_date_raw": 1234}

    def request(**kw):
        if kw["action"] == "inspect_pending_diplomatic_actions":
            payload = {"schema_version": "iag.pending_diplomatic_action_state.v1", "country_id": 9,
                       "truncated": False, "actions": [proposal]}
        else:
            actor = "player" if local_player else "managed"
            assert kw["action"] == f"validate_{actor}_diplomatic_action"
            payload = {"schema": "ogas.managed_command_quote.v1", "command": "diplo_action_respond_command",
                       "country_id": 9, "target": f"{pending_id}:1",
                       "native_is_valid": True, "native_reason": "", "post_invoked": False}
        return NativeRuntimeResponse(request_id=kw["request_id"], action=kw["action"], country_id=9,
                                     target_echo=json.dumps(payload), detail="native_quote_without_post",
                                     outcome=NativeRuntimeOutcome.CONFIRMED, build_id=r.store.context.build_id)

    r.client._request.side_effect = request
    result = query_native_actions(r.service, action_type=action, target=target, limit=1)
    assert result["instances"], json.dumps(result)
    offer, = result["instances"]
    expected = proposal if local_player else None
    assert offer.get("pending_proposal") == expected

    from iag.harness.semantic_presentation import SemanticPresentation
    from iag.platform.automatic_planning import PlanningBatch, SavedTargets

    batch = PlanningBatch("batch", "campaign", "session", 9, {}, None, 0, (), ())
    saved = SavedTargets(batch, frozenset({action}), quote_query=lambda *_: result)
    tool = next(row["name"] for row in saved.catalog() if row["read_only"])
    offer_page = saved.read(tool, {"action_type": action})
    for page in (result, offer_page):
        scope = SemanticPresentation(scope={"country_id": "9", "role": "diplomacy"}, actions={action})
        model_offer, = scope.project(page)["instances"]
        assert model_offer.get("pending_proposal") == expected
        assert "parameter_sources" not in model_offer
    assert not r.posts


def test_archive_catalog_is_for_the_bound_empire_only():
    from types import SimpleNamespace
    from iag.stellaris.execution.windows_department import _catalog

    context = {"execution_scope": {"kind": "managed_empire"}, "country_id": 7, "controller_country_id": 0}
    service = SimpleNamespace(provider=SimpleNamespace(context=context),
                              authority=SimpleNamespace(actor_country_id=7),
                              client=SimpleNamespace(describe_recovered_commands=lambda **kw: kw))
    for action in ("activate_accord", "unlock_exhibit", "toggle_exhibit"):
        assert _catalog(service, action)["managed_country"] == 7
    assert "managed_country" not in _catalog(service, "start_research")
    context.clear()
    service.authority.actor_country_id = 0
    assert "managed_country" not in _catalog(service, "unlock_exhibit")
