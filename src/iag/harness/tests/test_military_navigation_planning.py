import json

import pytest

from iag.harness.runtime import AgentHarness
from iag.harness.tests._fixtures import full_config, observation
from iag.harness.contracts import AgentRole, HarnessAction, PlanTask, StructuredPlan, SubmissionReceipt
from iag.harness.context import ContextAssembler, normalize_observation


@pytest.mark.parametrize('role', ['military', 'economy', 'diplomacy'])
def test_navigation_guidance_is_department_scoped_across_entire_hima(tmp_path, role):
    seen = []

    def completion(endpoint, messages, **kwargs):
        text = '\n'.join(str(m.get('content','')) for m in messages)
        seen.append(text)
        if 'independent HIMA proposer' in text:
            result = dict(expert_id=endpoint.model_id, assessment='Known facts only', objectives=[],
                          actions=[], reasoning_summary='No justified movement')
        elif 'You are the responsible department.' in text:
            result = dict(title='Wait', objective='Retain readiness', strategy_summary='Evidence insufficient', tasks=[])
        else:
            result = dict(domain=role, brief='Retain readiness', priorities=[], constraints=[])
        if role == 'diplomacy':
            result['evidence_basis'] = []
        return {'content':json.dumps(result)}

    harness = AgentHarness(tmp_path/'harness.sqlite', full_config(),
                           completion_fn=completion)
    result = harness.tick('s','c',observation(), event={'event_id':'role-message', 'event_chain_id':'one',
        'kind':'player_message', 'payload':{'role':role,'message':'Review current readiness'}}, run_models=True)
    assert not result.errors
    assert len(seen) == 1  # Department independently plans without an expert grant.
    for text in seen:
        assert ('Military movement implementation:' in text) == (role == 'military')
        if role == 'military':
            assert 'Dispatch is not arrival' in text
            assert 'depends_on' in text and 'Unknown risk' in text
            assert 'hyperlane-only' in text and 'up to eight controlled fleets' in text
    assert not harness.inspect_empire('s','c')['intents']


def test_arrival_feedback_is_role_scoped_and_keeps_raw_proof_out_of_prompt(tmp_path):
    harness = AgentHarness(tmp_path/'harness.sqlite', full_config(),
        submit_callback=lambda request: SubmissionReceipt(accepted=True,
            evidence={'outcome_tier':'dispatched','sha256':'a'*64}))
    plan = StructuredPlan(plan_id='rendezvous',title='Rendezvous',objective='Group readiness',role=AgentRole.MILITARY,
        tasks=[PlanTask(node_id='move',title='Move',objective='Arrive',due='immediate',
                        action=HarnessAction(action_type='move_fleet',arguments={'instance_id':'b'*32}))])
    harness.plan_book.persist('s','c',plan,current_date='2200.01.01')
    harness.tick('s','c',observation(),run_models=False)
    pending = harness.store.movement_feedback('s','c')
    assert pending['actions'][0]['state'] == 'accepted'
    assert pending['actions'][0]['arrival'] == {}
    intent = harness.store.intents('s','c')[0]
    original_receipt = intent['receipt']
    raw = {'outcome_tier':'effect_verified','movement':{'fleet_id':7,'actual_system_id':20,
        'requested_destination_system_id':20,'requested_destination_reached':True,'mode':'jump',
        'reason':'installed_order_completed_at_native_destination','evidence':{'sha256':'a'*64,'world_identity':12345678}}}
    harness.store.record_verification(intent['intent_id'],verified=True,evidence=raw)
    assert harness.store.intents('s','c')[0]['receipt'] == original_receipt
    assert any(a['payload'].get('evidence') == raw for a in harness.store.recent_audit('s','c'))
    for i in range(140):
        harness.store.audit('s', 'c', 'verification_recorded', {'intent_id':f'economy-{i}',
            'role':'economy','verified':True,'evidence':{}})
    assert harness.store.movement_feedback('s','c')['actions'][0]['arrival']['actual_system_id'] == 20
    obs = normalize_observation(observation(),session_id='s',country_id='c')
    baseline = harness.contexts.observe(obs)
    for role in (AgentRole.MILITARY, AgentRole.ECONOMY, AgentRole.DIPLOMACY):
        context = ContextAssembler().build(role=role,system_prompt='',observation=obs,baseline=baseline,
            directive='',compressed_history='',tools=[],movement_feedback=harness.store.movement_feedback('s','c'))
        wire = json.dumps(context.messages)
        assert ('movement_execution_feedback' in wire) == (role == AgentRole.MILITARY)
        assert 'a'*64 not in wire and 'b'*32 not in wire and '12345678' not in wire
        if role == AgentRole.MILITARY:
            assert 'installed_order_completed_at_native_destination' in wire
            assert 'actual_system_id' in wire
    assert harness.store.movement_feedback('another','c')['actions'] == []
