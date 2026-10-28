from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock
import pytest

from iag.stellaris.execution.capability_provider import PhaseTwoCapabilityProvider
from iag.stellaris.execution.native_candidates import RecipeConstraint,RecipeEvidence,RecipeHop,NativeCandidateService
from iag.stellaris.execution.native_relation_graph import RelationSchema
from iag.stellaris.execution.tests.test_native_candidates import fixture_graph,recipe_for_graph
from iag.stellaris.execution.tests.test_native_relation_graph import schema


@pytest.mark.parametrize('statuses',[
    ('snapshot_captured',),
    ('snapshot_response_budget','snapshot_captured'),
    ('snapshot_time_budget','snapshot_time_budget'),
])
def test_day_snapshot_union_does_not_expand_each_recipe_and_issues_no_trailing_status(tmp_path,monkeypatch,statuses):
    from iag.stellaris.execution import native_relation_graph
    from iag.stellaris.execution import native_candidates
    g = fixture_graph()
    recovered = RelationSchema.from_evidence(schema())
    first = recipe_for_graph(g)
    # Both types keep their individual traversal, although the day graph
    # contains the union of requested paths.
    second = first.model_copy(update={'command':'another_command','fields':tuple(
        f.model_copy(update={'constraints':(RecipeConstraint(anchor='$actor',hops=(
            RecipeHop(owner_class='CCountry',token_path=(100,),element_class='CColony'),),
            evidence=(RecipeEvidence(source='isvalid_static',references=('fixture',)),)),)})
        if f.name=='colony' else f for f in first.fields)})
    provider = PhaseTwoCapabilityProvider.__new__(PhaseTwoCapabilityProvider)
    provider.store = Mock();provider.store.relation_schema.return_value = recovered
    provider.context = dict(world_identity=g.identity.world,instance_id=g.identity.instance,country_id=0,
        pid=7,start_ticks='8',sdk_fingerprint=g.identity.sdk)
    capture = tmp_path/'capture.jsonl';capture.write_text('unchanged')
    provider.context['command_log'] = str(capture)
    provider.sdk = {'build_id':g.identity.build,'commands':[]}
    provider.world = Mock();provider.world.reference_parameter_controls.return_value = {}
    provider.client = Mock();provider._read_grant = Mock(return_value='fixture-token');provider.output = tmp_path
    frame = dict(world_identity=g.identity.world,instance_id=g.identity.instance,game_date=g.identity.date,
                 post_invocations=0,paused=True,pause_owned=True)
    operator = SimpleNamespace(catalog=SimpleNamespace(native_object_query_types=('CCountry',)),
        status=Mock(side_effect=AssertionError('No trailing RPC')))
    prior = replace(g,identity=replace(g.identity,tick=g.identity.tick-1))
    captures = [SimpleNamespace(graph=prior if len(statuses)>1 and index==0 else g,
        status=status,requests=(str(index),),unresolved_nodes=()) for index,status in enumerate(statuses)]
    capture_graph = Mock(side_effect=captures)
    monkeypatch.setattr(native_relation_graph,'capture_native_relation_graph',capture_graph)
    monkeypatch.setattr(native_candidates,'recipe_inference_paths',lambda *args:{'CCountry':((999,),)})
    day = provider.day_candidate_snapshot(0,operator,frame,(first,second),
        inference_types=('CFleet',) if len(statuses)>1 else ())
    assert capture_graph.call_count==len(statuses) and not operator.status.called
    assert day.graph is g
    paths = capture_graph.call_args.kwargs['paths_by_type']
    assert paths['CCountry']==((100,),) and paths['CColony']==((101,),)
    if len(statuses)>1:
        assert capture_graph.call_args_list[0].kwargs['paths_by_type']['CCountry']==((100,),(999,))
        import json
        evidence = json.loads(next(tmp_path.glob('candidate-snapshot-*/snapshot.json')).read_text())
        assert evidence['status']==statuses[-1] and evidence['requests']==['1']
        assert not evidence['partial_graphs_merged']
        assert len(evidence['acquisition_attempts'])==2
    assert day.frozen_frame==provider._frozen_frame(frame) and day.capture_revision==provider._capture_revision()
    # Calling the service on the shared graph cannot use a path absent from a recipe.
    service = NativeCandidateService(lambda name:first if name==first.command else second)
    for recipe in (first,second):
        page = service.candidates(recipe.command,0,day)
        assert len(page.candidates)==2
        assert all(c.recipe_sha256==recipe.sha256 for c in page.candidates)
    assert replace(day,domains={}).graph is g


@pytest.mark.parametrize('optional_inference', [False, True])
def test_actor_role_snapshot_keeps_only_complete_required_closure(tmp_path,monkeypatch,optional_inference):
    from iag.stellaris.execution import native_candidates,native_relation_graph
    from iag.stellaris.execution.native_fleet_roles import FLEETS,SHIPS,SHIP_FLEET
    g=fixture_graph()
    provider=PhaseTwoCapabilityProvider.__new__(PhaseTwoCapabilityProvider)
    provider.store=Mock();provider.store.relation_schema.return_value=RelationSchema.from_evidence(schema())
    provider.context={}
    provider.sdk={'build_id':g.identity.build,'commands':[]}
    provider.client=Mock();provider._read_grant=Mock(return_value='fixture-token');provider.output=tmp_path
    frame=dict(world_identity=g.identity.world,instance_id=g.identity.instance,game_date=g.identity.date,
               post_invocations=0,paused=True,pause_owned=True)
    operator=SimpleNamespace(catalog=SimpleNamespace(native_object_query_types=('CCountry','CFleet','CShip')),
                             status=Mock(side_effect=AssertionError('No trailing RPC')))
    captures=[SimpleNamespace(graph=g,status='snapshot_captured',requests=('complete',),unresolved_nodes=())]
    if optional_inference:
        captures.insert(0,SimpleNamespace(graph=replace(g,identity=replace(g.identity,tick=1)),
            status='snapshot_response_budget',requests=('partial',),unresolved_nodes=()))
    capture=Mock(side_effect=captures)
    monkeypatch.setattr(native_relation_graph,'capture_native_relation_graph',capture)
    inference=Mock(return_value={'CCountry':((999,),)})
    monkeypatch.setattr(native_candidates,'recipe_inference_paths',inference)
    snapshot=provider.day_candidate_snapshot(0,operator,frame,(),role_types=('CFleet','CShip'),
        inference_types=('CFleet',) if optional_inference else ())
    assert snapshot.graph is g
    assert capture.call_args.kwargs['paths_by_type']=={
        'CCountry':(FLEETS,),'CFleet':(SHIPS,),'CShip':(SHIP_FLEET,)}
    assert inference.call_count==int(optional_inference)
    assert capture.call_count==1+int(optional_inference)
    import json
    evidence=json.loads(next(tmp_path.glob('candidate-snapshot-*/snapshot.json')).read_text())
    assert evidence['required_role_types']==['CFleet','CShip'] and not evidence['partial_graphs_merged']
    assert evidence['status']=='snapshot_captured'
