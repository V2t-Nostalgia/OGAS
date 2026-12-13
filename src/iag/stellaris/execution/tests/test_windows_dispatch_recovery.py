import hashlib
import json
from types import SimpleNamespace as S
from unittest.mock import Mock

import pytest

from iag.stellaris.execution.native_runtime import NativeRuntimeResponse,NativeRuntimeOutcome
from iag.stellaris.execution.windows_dispatch_recovery import recover


@pytest.mark.parametrize("state",["known","unknown","different_world","wrong_candidate"])
def test_original_ticket_query_only_and_uncertain_dispatch_never_replayed(tmp_path,state):
    candidate=S(candidate_id="candidate",actor_country_id=18,command_name="buy_resource_command",class_name="CBuyResourceCommand",
                context=S(world_identity=100,instance_id=7,process_id=10,build_id="build-demo",sdk_fingerprint="sdk"))
    action=S(request_id="play-offer",candidate=S(candidate_id="candidate"))
    directory=tmp_path/('department-submit-'+hashlib.sha256(action.request_id.encode()).hexdigest())
    journal=directory/'requests/post-original';journal.mkdir(parents=True)
    proof=directory/'source-effect-review.json'
    proof.write_text(json.dumps({'build_id':'build-demo','sdk_fingerprint':'sdk','effect_basis':{'posted_save_game_date':'2255.01.01'}}))
    row={'action':'post_recovered_candidate','operation':'post_candidate','request_id':'post-original',
         'context':{'country_id':18,'world_identity':100,'instance_id':7,'game_date':42},
         'selector':{'candidate_identity':'candidate','command':'buy_resource_command',
                     'review_sha256':hashlib.sha256(proof.read_bytes()).hexdigest()}}
    (journal/'started.json').write_text(json.dumps(row))
    payload={'status':'post_invoked','post_invoked':True,'ownership_transferred':True,'native_is_valid':True,
        'candidate_identity':'other' if state=='wrong_candidate' else 'candidate',
        'command_name':candidate.command_name,'class_name':candidate.class_name,'build_id':'build-demo',
        'country_id':18,'world_identity':100,'game_date_before':42,'game_date_after':42}
    response=NativeRuntimeResponse(request_id='post-original',action='post_recovered_candidate',
        country_id=18,build_id='build-demo',outcome=NativeRuntimeOutcome.PENDING,target_echo=json.dumps(payload),detail='post')
    store=S(pending=lambda:[{'request_id':action.request_id,'result':None}],get=lambda key:candidate,
        finish=Mock(),finish_broker=Mock())
    client=S(session_identity=Mock(return_value={'world_identity':200 if state=='different_world' else 100,'process_id':10}),
        describe_recovered_commands=Mock(return_value=S(instance_id=7,process_id=10,build_id='build-demo',sdk_fingerprint='sdk')),
        reconcile_request=Mock(return_value=None if state=='unknown' else response))
    result=Mock();result.model_copy.return_value.model_dump.return_value={'recovered':True}
    service=S(store=store,client=client,provider=S(output=tmp_path),
        broker=S(_native_receipt=Mock(return_value=result),_execution_fingerprint=lambda action:'fingerprint'))
    assert recover(service,action,None) is (state=='known')
    assert store.finish.call_count==store.finish_broker.call_count==int(state=='known')
    assert client.reconcile_request.call_count==int(state!='different_world')
    if state=='known':
        assert store.finish.call_args.args[2]['replayed'] is False
        assert store.finish.call_args.args[2]['correlated_post'] is True
        assert (journal/'completed.json').is_file()
