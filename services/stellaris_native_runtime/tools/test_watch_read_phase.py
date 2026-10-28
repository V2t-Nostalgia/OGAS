import json
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
import uuid

import pytest

import headless_validation
from headless_validation import HeadlessDayOperator, PlannedWatch, Validator, WatchValidationAttempts
from iag.stellaris.execution.capability_provider import PhaseTwoCapabilityProvider
from iag.stellaris.execution.native_runtime import NativeValidationNotStarted
from script_candidates.constraints import World
from test_headless_frontier import command, sdk


def read_fixture():
    v = Validator.__new__(Validator)
    v.sdk = sdk(command('first'),command('second'))
    v.args = SimpleNamespace(country=0,candidates=4)
    v.context = dict(pid=1,start_ticks='2',instance_id=3,sdk_fingerprint='a'*64,world_identity=4,game_date=5)
    v.watch_search,v.watch_domains,v.watch_cache,v.watch_facts = {},{},{},World()
    v.watch_revision = 0
    v.watch_frontier = SimpleNamespace(rows={name:dict(routes=dict(constraint_plan=dict(available=True)))
                                          for name in ('first','second')})
    v.catalog = SimpleNamespace(request_pipeline_limit=8,semantic_validation_batch_limit=16)
    v.store = Mock();v.store.recipe.return_value = None
    v.provider = Mock();v.provider.native_suspended = False
    v.provider.world.query_metrics = {}
    v.provider.world.discovery_window = MagicMock()
    v.provider._frozen_frame = PhaseTwoCapabilityProvider._frozen_frame
    v.provider._capture_revision.return_value = (1,10,20)
    v.watch_operator = Mock()
    v.watch_operator.frozen_read_window = MagicMock()
    v.watch_operator.owns_frozen_fixture.return_value = True
    frame = dict(world_identity=4,instance_id=3,game_date=5,post_invocations=0,paused=True)
    v.watch_operator.status.return_value = frame
    v.client = Mock(request_diagnostics=[])
    def native(*,catalog,requests):
        return tuple(SimpleNamespace(status='native_invalid') for _ in requests)
    v.client.validate_constraint_candidates.side_effect = native
    v.plan_inputs = []
    def plan(watch,directory,tick,*,inputs):
        name = watch['command_name']
        v.plan_inputs.append((name,v.watch_search.get(name,0),inputs))
        v.watch_search[name] = v.watch_search.get(name,0)+1
        requests = tuple(dict(request_id=name+'-'+uuid.uuid4().hex,command_name=name) for _ in range(4))
        def finish():
            answers = yield requests
            if any(isinstance(answer,Exception) and not isinstance(answer,NativeValidationNotStarted) for answer in answers):
                raise RuntimeError('uncertain')
            return {'assessment':dict(status='parameter_resolvable',native_is_valid_calls=len(answers))}
        continuation = finish()
        next(continuation)
        return PlannedWatch(name,continuation,requests)
    v.plan_watch = plan
    return v,frame,[{'command_name':name} for name in ('first','second')]


def test_read_phase_uses_two_statuses_one_graph_and_one_mixed_type_batch(tmp_path):
    v,frame,watches = read_fixture()
    result = v.resolve_watch_day(watches,tmp_path,0)
    assert len(result)==2
    assert v.watch_operator.status.call_count==2
    assert v.provider.day_candidate_snapshot.call_count==1
    assert v.client.validate_constraint_candidates.call_count==1
    rows = v.client.validate_constraint_candidates.call_args.kwargs['requests']
    assert [r['command_name'] for r in rows]==['first']*4+['second']*4
    assert all(r['assessment']['decision_frame']['frame']==frame for r in result)
    assert all(not c.kwargs['recheck_frame'] for c in v.provider.research_parameter_sources.call_args_list)
    assert all(row[2]['learning_snapshot'] is v.provider.day_candidate_snapshot.return_value for row in v.plan_inputs)
    proof = json.loads((tmp_path/'read-phase-0/frame-check.json').read_text())
    assert proof['stable'] and proof['posts']==0 and proof['prepared_requests']==8
    v.client.submit_recovered_command.assert_not_called()


def scoped_read_fixture():
    from iag.stellaris.execution.tests.test_native_record_query import recipe
    v,frame,watches = read_fixture()
    external = recipe().model_copy(update={'command':'second'})
    local = external.model_copy(update={'command':'first','fields':external.fields[:1]})
    v.store.recipe.side_effect = lambda name: {'first':local,'second':external}[name]
    v.provider.snapshot_for_recipe.side_effect = lambda snapshot,recipe: snapshot
    local_snapshot, external_snapshot = object(),object()
    v.provider.day_candidate_snapshot.side_effect = [local_snapshot,external_snapshot]
    return v,frame,watches,local,external,local_snapshot,external_snapshot


def test_global_record_query_keeps_its_snapshot_separate_from_local_relations(tmp_path):
    v,_,watches,local,external,first,second = scoped_read_fixture()
    assert len(v.resolve_watch_day(watches,tmp_path,0))==2
    calls=v.provider.day_candidate_snapshot.call_args_list
    assert [c.args[3] for c in calls]==[(local,),(external,)]
    assert calls[1].kwargs['inference_types']==()
    assert [row[2]['snapshot'] for row in v.plan_inputs]==[first,second]
    assert [row[2]['learning_snapshot'] for row in v.plan_inputs]==[first,second]
    assert v.watch_operator.status.call_count==2
    assert v.client.validate_constraint_candidates.call_count==1
    v.client.submit_recovered_command.assert_not_called()


@pytest.mark.parametrize('failed_global',[True,False])
def test_one_scope_failure_does_not_close_or_hide_other_scope(tmp_path,failed_global):
    v,_,watches,_,_,first,second = scoped_read_fixture()
    v.provider.day_candidate_snapshot.side_effect = ([first,ValueError('global incomplete')] if failed_global
        else [ValueError('local incomplete'),second])
    result=v.resolve_watch_day(watches,tmp_path,0)
    assert len(result)==2
    assert [r['assessment']['status'] for r in result]==(
        ['parameter_resolvable','resolver_gap'] if failed_global else ['resolver_gap','parameter_resolvable'])
    assert len(v.plan_inputs)==1 and v.plan_inputs[0][0]==('first' if failed_global else 'second')
    v.client.submit_recovered_command.assert_not_called()


def test_equal_global_record_queries_share_one_scope_without_command_names():
    from iag.stellaris.execution.tests.test_native_record_query import recipe
    a=recipe().model_copy(update={'command':'a'})
    b=a.model_copy(update={'command':'b'})
    assert headless_validation.watch_graph_recipe_groups((a,b))==((False,()),(True,(a,b)))


@pytest.mark.parametrize('twice',[False,True])
def test_changed_read_frame_retries_once_restoring_cursors_without_replay(tmp_path,twice):
    v,frame,watches = read_fixture()
    changed = dict(frame,post_invocations=1)
    v.watch_operator.status.side_effect = [frame,changed,changed,dict(changed,post_invocations=2) if twice else changed]
    if twice:
        with pytest.raises(RuntimeError,match='changed twice'):
            v.resolve_watch_day(watches,tmp_path,0)
        assert not v.watch_search
    else:
        result = v.resolve_watch_day(watches,tmp_path,0)
        assert all(r['assessment']['decision_frame']['frame']==changed for r in result)
        assert v.watch_search=={'first':1,'second':1}
    assert [row[1] for row in v.plan_inputs]==[0,0,0,0]
    ids = [r['request_id'] for c in v.client.validate_constraint_candidates.call_args_list for r in c.kwargs['requests']]
    assert len(ids)==len(set(ids))
    assert not json.loads((tmp_path/'read-phase-0/frame-check.json').read_text())['stable']
    v.client.submit_recovered_command.assert_not_called()


def test_capture_growth_alone_discards_first_day_decisions(tmp_path):
    v,_,watches = read_fixture()
    v.provider._capture_revision.side_effect = [(1,10,20),(1,11,21),(1,11,21),(1,11,21)]
    assert len(v.resolve_watch_day(watches,tmp_path,0))==2
    assert v.client.validate_constraint_candidates.call_count==2


def test_native_fault_isolates_and_marks_all_later_chunks_unstarted():
    v,_,_ = read_fixture()
    v.catalog.semantic_validation_batch_limit = 2
    v.client.validate_constraint_candidates.side_effect = [(SimpleNamespace(status='native_invalid'),RuntimeError('fault'))]
    rows = tuple(dict(request_id=str(i),command_name='command'+str(i)) for i in range(6))
    answers,measurements = v.validate_across_types(rows)
    assert len(answers)==6 and isinstance(answers[1],RuntimeError)
    assert all(isinstance(answer,NativeValidationNotStarted) for answer in answers[2:])
    assert v.provider.native_suspended and len(measurements)==1
    assert v.client.validate_constraint_candidates.call_count==1


def test_known_not_started_budget_tail_does_not_become_unknown_or_replay():
    v,_,_ = read_fixture()
    v.catalog.semantic_validation_batch_limit = 1
    v.client.validate_constraint_candidates.side_effect = [(NativeValidationNotStarted('budget'),),
                                                          (SimpleNamespace(status='native_invalid'),)]
    rows = tuple(dict(request_id=str(i),command_name='different'+str(i)) for i in range(2))
    answers,_ = v.validate_across_types(rows)
    assert isinstance(answers[0],NativeValidationNotStarted) and answers[1].status=='native_invalid'
    assert not v.provider.native_suspended and v.client.validate_constraint_candidates.call_count==2


def cancelled_budget(row, **changes):
    proof=dict(request_id=row['request_id'],world_identity=row['expected_world'],game_date=row['expected_date'],
        frame_stable=True,generation=1,idle_sequence=2,response_hex='aa')
    proof.update(changes)
    return NativeValidationNotStarted('semantic_batch_budget_not_started',request_sent=True,evidence=proof)


def journal_inputs(root, rows):
    for row in rows:
        directory=root/row['command_name'];directory.mkdir(exist_ok=True)
        headless_validation.write_new(directory/(row['request_id']+'-started.json'),
            {'bindings':[],'proof':{'bound':'exact'},'context':{'world_identity':4}})


def test_only_proved_unstarted_tail_gets_new_ids_and_preserved_attempt_evidence(tmp_path):
    v,_,_=read_fixture()
    rows=tuple(dict(request_id=str(i),command_name='command'+str(i),expected_world=4,expected_date=5,
                    candidate_identity=str(i),bindings=()) for i in range(8))
    journal_inputs(tmp_path,rows)
    calls=[]
    def native(*,catalog,requests):
        calls.append(requests)
        for row in requests:
            start=json.loads((tmp_path/row['command_name']/(row['request_id']+'-started.json')).read_text())
            if 'deferred_from' in start:
                assert (tmp_path/row['command_name']/(start['deferred_from']+'-completed.json')).exists()
        return tuple(SimpleNamespace(status='native_invalid') if len(calls)>1 or i<5 else cancelled_budget(row)
                     for i,row in enumerate(requests))
    v.client.validate_constraint_candidates.side_effect=native
    results,metrics=v.validate_across_types(rows,evidence_directory=tmp_path)
    assert [len(chunk) for chunk in calls]==[8,3]
    assert len({r['request_id'] for chunk in calls for r in chunk})==11
    assert metrics[1]['logical_request_ids']==['5','6','7']
    assert all(not isinstance(r,WatchValidationAttempts) for r in results[:5])
    original={'bindings':[],'proof':{'bound':'exact'},'context':{'world_identity':4}}
    directory=tmp_path/'command5'
    request,result=v.verify_validation_attempts(directory,'5',results[5])
    assert result.status=='native_invalid' and request!='5'
    before=json.loads((directory/'5-completed.json').read_text())
    assert before['status']=='not_started' and before['native_non_execution_evidence']==results[5].attempts[0][1].evidence
    after=json.loads((directory/(request+'-started.json')).read_text())
    assert after['logical_request_id']==after['deferred_from']=='5'
    assert all(after[k]==value for k,value in original.items())
    assert json.loads((directory/'5-started.json').read_text())==original
    assert not v.provider.native_suspended
    (directory/(request+'-started.json')).unlink()
    with pytest.raises(FileNotFoundError):
        v.verify_validation_attempts(directory,'5',results[5])


@pytest.mark.parametrize('change',[{'world_identity':9},{'game_date':9},{'frame_stable':False},
    {'request_id':'other'},{'generation':0},{'idle_sequence':None},{'response_hex':''}])
def test_incomplete_or_wrong_frame_cancellation_is_not_rescheduled(change,tmp_path):
    v,_,_=read_fixture()
    rows=tuple(dict(request_id=str(i),command_name='test',expected_world=4,expected_date=5) for i in range(2))
    v.client.validate_constraint_candidates.side_effect=lambda **kw:tuple(cancelled_budget(row,**change) for row in kw['requests'])
    journal_inputs(tmp_path,rows)
    results,_=v.validate_across_types(rows,evidence_directory=tmp_path)
    assert all(isinstance(r,NativeValidationNotStarted) for r in results)
    assert v.client.validate_constraint_candidates.call_count==1


def test_repeated_explicit_budget_cancellation_is_bounded_and_never_reuses_id(tmp_path):
    v,_,_=read_fixture()
    rows=tuple(dict(request_id=str(i),command_name='test',expected_world=4,expected_date=5) for i in range(16))
    v.client.validate_constraint_candidates.side_effect=lambda **kw:tuple(cancelled_budget(row) for row in kw['requests'])
    journal_inputs(tmp_path,rows)
    results,metrics=v.validate_across_types(rows,evidence_directory=tmp_path)
    assert len(metrics)==31
    assert all(len(r.attempts)==5 and isinstance(r.result,NativeValidationNotStarted) for r in results)
    ids=[row['request_id'] for call in v.client.validate_constraint_candidates.call_args_list for row in call.kwargs['requests']]
    assert len(ids)==len(set(ids))==80
    assert not v.provider.native_suspended


def test_uncertainty_during_tail_rescheduling_isolates_remaining_work(tmp_path):
    v,_,_=read_fixture()
    v.catalog.semantic_validation_batch_limit=4
    rows=tuple(dict(request_id=str(i),command_name='test',expected_world=4,expected_date=5) for i in range(8))
    v.client.validate_constraint_candidates.side_effect=[tuple(cancelled_budget(row) for row in rows[:4]),
        (RuntimeError('unknown'),SimpleNamespace(status='native_invalid'))]
    journal_inputs(tmp_path,rows)
    results,metrics=v.validate_across_types(rows,evidence_directory=tmp_path)
    assert v.provider.native_suspended and len(metrics)==2
    assert isinstance(results[0].result,RuntimeError)
    assert all(isinstance(r,NativeValidationNotStarted) for r in results[2:])


def test_missing_deferral_journal_never_sends_a_second_validation():
    v,_,_=read_fixture()
    rows=tuple(dict(request_id=str(i),command_name='test',expected_world=4,expected_date=5) for i in range(2))
    v.client.validate_constraint_candidates.side_effect=lambda **kw:tuple(cancelled_budget(row) for row in kw['requests'])
    results,metrics=v.validate_across_types(rows)
    assert len(metrics)==1 and all(isinstance(r,NativeValidationNotStarted) for r in results)


def test_budget_feedback_changes_later_batch_width_without_dropping_or_replaying_started_work(tmp_path):
    v,_,_=read_fixture()
    rows=tuple(dict(request_id=str(i),command_name='test',expected_world=4,expected_date=5) for i in range(60))
    journal_inputs(tmp_path,rows)
    def native(*,catalog,requests):
        return tuple(SimpleNamespace(status='native_invalid') if i<8 else cancelled_budget(row)
                     for i,row in enumerate(requests))
    v.client.validate_constraint_candidates.side_effect=native
    results,metrics=v.validate_across_types(rows,evidence_directory=tmp_path)
    assert len(results)==len(rows)
    assert all((r.result if isinstance(r,WatchValidationAttempts) else r).status=='native_invalid' for r in results)
    assert metrics[0]['next_batch_width']==8
    top=[m for m in metrics if 'next_batch_width' in m]
    assert top[2]['next_batch_width']==10  # Two full batches cautiously increase width.
    assert top[3]['authenticated_budget_cancellations']==2 and top[3]['next_batch_width']==5
    assert [id for m in top for id in m['logical_request_ids']]==[r['request_id'] for r in rows]
    ids=[id for m in metrics for id in m['request_ids']]
    assert len(ids)==len(set(ids))
    for row,result in zip(rows,results,strict=True):
        v.verify_validation_attempts(tmp_path/'test',row['request_id'],result)


def test_failed_deferral_journal_stops_before_new_native_request(tmp_path,monkeypatch):
    v,_,_=read_fixture()
    rows=tuple(dict(request_id=str(i),command_name='test',expected_world=4,expected_date=5) for i in range(2))
    journal_inputs(tmp_path,rows)
    v.client.validate_constraint_candidates.side_effect=lambda **kw:tuple(cancelled_budget(row) for row in kw['requests'])
    def failed(*args,**kwargs):raise OSError('disk unavailable')
    monkeypatch.setattr(headless_validation,'write_new',failed)
    with pytest.raises(OSError,match='disk unavailable'):
        v.validate_across_types(rows,evidence_directory=tmp_path)
    assert v.client.validate_constraint_candidates.call_count==1


def test_uncertain_completion_is_not_frame_retry(tmp_path):
    v,_,watches = read_fixture()
    v.client.validate_constraint_candidates.side_effect = TimeoutError('unknown')
    with pytest.raises(RuntimeError,match='isolate'):
        v.resolve_watch_day(watches,tmp_path,0)
    assert v.client.validate_constraint_candidates.call_count==1
    assert not (tmp_path/'read-phase-1').exists()
    assert (tmp_path/'read-phase-0/native-isolation.json').exists()


def test_headless_read_scope_reuses_clock_only_inside_one_read_window(monkeypatch):
    monkeypatch.setattr(headless_validation,'check_process',lambda context:None)
    operator=HeadlessDayOperator.__new__(HeadlessDayOperator)
    operator.context=dict(pid=1,start_ticks='2',world_identity=3,instance_id=4)
    engine=SimpleNamespace(manifest={'game':{'pid':1,'start_ticks':2}},control=Mock(
        return_value={'screen':'game','clock':{'paused':True}}))
    operator.validator=SimpleNamespace(args=SimpleNamespace(launch_game='owned-game'),engine=engine)
    frame=dict(world_identity=3,instance_id=4,game_date=5,post_invocations=0,paused=True,
               single_player=True,authorized=True)
    with operator.frozen_read_window(frame):
        for _ in range(351):assert operator.owns_frozen_fixture(frame)
        assert engine.control.call_count==1
        for change in ({'post_invocations':1},{'game_date':6},{'world_identity':8},{'instance_id':9},
                       {'paused':False},{'authorized':False}):
            assert not operator.owns_frozen_fixture(frame|change)
        with pytest.raises(RuntimeError,match='Nested'):
            with operator.frozen_read_window(frame):pass
        v=Validator.__new__(Validator);v.watch_operator=operator
        with pytest.raises(RuntimeError,match='cannot submit'):
            v.dispatch_watch(None,'forbidden')
    assert operator._frozen_read_scope is None
    assert operator.owns_frozen_fixture(frame) and engine.control.call_count==2
    with pytest.raises(ValueError):
        with operator.frozen_read_window(frame):raise ValueError('abort')
    assert operator._frozen_read_scope is None
    engine.control.return_value={'screen':'game','clock':{'paused':False}}
    assert not operator.owns_frozen_fixture(frame)


def test_headless_clock_change_at_r5_retries_then_stops_without_releasing_decisions(tmp_path):
    v,_,watches=read_fixture()
    v.watch_operator.owns_frozen_fixture.side_effect=[True,False,True,False]
    with pytest.raises(RuntimeError,match='changed twice'):
        v.resolve_watch_day(watches,tmp_path,0)
    assert not v.watch_search
    assert v.watch_operator.frozen_read_window.call_count==2
    assert not json.loads((tmp_path/'read-phase-1/frame-check.json').read_text())['stable']
