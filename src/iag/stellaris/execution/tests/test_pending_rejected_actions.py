import pytest

from iag.stellaris.execution import managed_pending_product as pending
from iag.stellaris.state.state_index import WorldStateIndex


@pytest.mark.parametrize("tag", ["action_guarantee_independence", "action_invite_to_federation"])
def test_directional_guarantee_and_new_shared_federation_require_a_change(tag):
    from types import SimpleNamespace
    action = "respond_to_diplomatic_action"
    target = {"pending_action_id": 88, "accept": True}
    def world(opened, effect):
        invitation = tag + '={id=88 actor=8 recipient=0 type=propose federation_type="default_federation"}'
        inbox = "{{" + invitation + "}}" if opened else "{}"
        def party(other, flag):
            return "relations_manager={relation={country=" + str(other) + (" guarantee=yes" if flag else "") + "}}"
        countries = {0: "incoming_actions=" + inbox + "\n" + party(8, effect == "wrong"),
                     8: party(0, effect == "right" and tag == "action_guarantee_independence")}
        fed = {}
        if tag == "action_invite_to_federation" and effect:
            kind = "default_federation" if effect == "right" else "trade"
            fed[9] = 'members={0 8}\nfederation_progression={federation_type="' + kind + '"}'
        tables = {"country": countries, "federation": fed}
        return SimpleNamespace(text="", optional_numeric_map=lambda name: tables.get(name, {}))

    for prior, opened, effect, expected in [(None, False, "right", True), (None, True, "right", None),
                                           (None, False, "wrong", None), ("right", False, "right", None)]:
        before = pending.measure(action, target, 0, world(True, prior))
        posted = {"game_date": "2270.01.01", "department_effect_basis": {"before": before}}
        save = {"index": world(opened, effect), "name": "after", "sha256": "a"*64, "date": "2270.02.01"}
        assert pending.read_effect(action, target, 0, save, posted)["verified"] is expected


def test_responder_rejected_actions_is_a_decline_witness_not_a_future_response_date():
    target={"pending_action_id":1400159338496,"accept":False}
    incoming='{{action_embassy={id=1400159338496 actor=8 recipient=0 type=propose timeout="2262.03.23"}}}'
    def world(requests,rejected="",holder=0):
        from textwrap import indent
        countries=[]
        for country,other in ((0,8),(8,0)):
            extra=('incoming_actions='+requests+'\n' if country==0 else '')
            if country==holder:extra+='rejected_actions={'+rejected+'}\n'
            body=extra+f'relations_manager={{\nrelation={{\ncountry={other}\n}}\n}}\n'
            countries.append(f'\t{country}=\n\t{{\n'+indent(body,'\t\t')+'\t}')
        return 'country=\n{\n'+'\n'.join(countries)+'\n}'
    before=pending.measure('respond_to_diplomatic_action',target,0,WorldStateIndex(world(incoming)))
    record='{action_embassy={id=1400159338496 actor=8 recipient=0 type=decline timeout="2262.03.23"} date="2297.04.26"}'
    posted={'game_date':'2262.02.01','department_effect_basis':{'before':before}}
    save={'gamestate':world('{}',record),'name':'after.sav','sha256':'a'*64,'date':'2262.02.01'}
    result=pending.read_effect('respond_to_diplomatic_action',target,0,save,posted)
    assert result['verified'] is True
    row,=result['observed']['new_matching_messages']
    assert row['source']=='country_rejected_actions' and row['response']=='decline' and row['date'] is None
    assert row['retained_until']=='2297.04.26'
    for wrong in (world('{}',record,8),world('{}',record.replace('actor=8','actor=7'))):
        assert pending.read_effect('respond_to_diplomatic_action',target,0,{**save,'gamestate':wrong},posted)['verified'] is None


@pytest.mark.parametrize("recipient", [0, 9])
def test_federation_proposer_no_vote_outcome_is_consumption_only_after_first_auto_and_original_witness(recipient):
    target={"pending_action_id":1198295875584,"support":False}
    proposal='''proposed_actions={{action_vote_for_federation_law={id=1198295875584 actor=0 recipient=0
        law=fleet_contribution_low timeout="2255.08.01"} vote={{voter=0 vote=yes}{voter=9 vote=neutral}}}}'''
    proposal = proposal.replace("recipient=0", f"recipient={recipient}")
    def world(present,cohesion):
        return ('country=\n{\n0=\n{\n'+(proposal if present else '')+'\n}\n9=\n{\n}\n}\n'
            'federation=\n{\n0=\n{\nmembers={0 9}\nfederation_progression={\ncohesion='+str(cohesion)+
            '\nlaws={law_category_fleet_contribution=fleet_contribution_none}\n}\n}\n}')
    before=pending.measure('vote_on_diplomatic_action',target,0,WorldStateIndex(world(True,100)))
    posted={'game_date':'2255.02.01','department_effect_basis':{'before':before},
            'native_post':{'known_reply':True,'count':1,'request_id':'original'}}
    immediate={'gamestate':world(False,90),'name':'same-day.sav','sha256':'a'*64,'date':'2255.02.01'}
    witness=pending.read_effect('vote_on_diplomatic_action',target,0,immediate,posted)
    assert witness['verified'] is None and witness['federation_consumption_witness']['own_vote_verified'] is False
    monthly={**immediate,'gamestate':world(False,94),'name':'autosave.sav','sha256':'b'*64,'date':'2255.03.01'}
    evidence=pending.read_effect('vote_on_diplomatic_action',target,0,monthly,
        {**posted,'previous_save_effect':witness,'first_automatic_save_sha256':'b'*64})
    assert evidence['verified'] is True and evidence['settlement_tier']=='consumption_verified'
    assert evidence['own_vote_verified'] is False
    assert pending.read_effect('vote_on_diplomatic_action',target,0,monthly,posted)['verified'] is None
