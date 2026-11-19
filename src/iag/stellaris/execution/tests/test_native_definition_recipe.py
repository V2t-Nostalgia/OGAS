from types import SimpleNamespace
from iag.stellaris.execution.native_candidates import (
    CandidateSnapshot, CommandRecipe, NativeCandidateService,
    compile_single_definition_recipe, native_candidate_bindings,
)
from iag.stellaris.execution.capability_provider import PhaseTwoCapabilityProvider
from iag.stellaris.execution.tests.test_native_candidates import fixture_graph


def inputs():
    graph = fixture_graph()
    schema = SimpleNamespace(build=graph.identity.build,sdk=graph.identity.sdk,
        sha256=graph.identity.schema_sha256,definitions=())
    command = {'token_name':'fixture_definition_command','fields':[
        {'name':'actor','kind':'ref','ref':'CCountry'},
        {'name':'definition','kind':'definition_pointer','definition_type':'CFixtureDefinition',
         'confidence':'direct_dataflow','evidence_rva':123,'definition_null_rva':456,'pointer_key_offset':32},
        {'name':'quantity','kind':'i32','scalar_candidates':[{'value':1}]}]}
    sdk = {'definition_databases':[{'class':'CFixtureDefinition','null_rva':456,'key_offset':32}]}
    previous = CommandRecipe(command=command['token_name'],build=schema.build,sdk=schema.sdk,
        relation_schema_sha256=schema.sha256,version=2,fields=(),
        unresolved=('field_source_unrecovered:definition:definition_pointer',))
    return graph,schema,command,sdk,previous


def test_definition_recipe_requires_exact_sdk_database_and_no_object_join():
    graph,schema,command,sdk,previous = inputs()
    recipe = compile_single_definition_recipe(sdk,command,schema,previous)
    assert recipe.version == 3 and not recipe.unresolved
    assert recipe.fields[1].source == 'native_enumerator'
    assert recipe.fields[1].native_type == 'CFixtureDefinition'
    assert recipe.fields[1].evidence
    assert compile_single_definition_recipe(sdk,command,schema,recipe) == recipe
    assert compile_single_definition_recipe({},command,schema,previous) == previous
    for extra in ({'name':'colony','kind':'ref','ref':'CColony'},command['fields'][1] | {'name':'other'}):
        assert compile_single_definition_recipe(sdk,dict(command,fields=command['fields']+[extra]),schema,previous) == previous
    for mutation in ({'definition_null_rva':999},{'pointer_key_offset':40},{'confidence':'guess'}):
        altered = dict(command,fields=[command['fields'][0],command['fields'][1] | mutation,command['fields'][2]])
        assert compile_single_definition_recipe(sdk,altered,schema,previous) == previous


def test_definition_snapshot_uses_current_keys_not_historical_values(monkeypatch):
    from iag.stellaris.execution import native_sdk, native_candidates
    graph,schema,command,sdk,previous = inputs()
    recipe = compile_single_definition_recipe(sdk,command,schema,previous)
    monkeypatch.setattr(native_sdk,'recovered_command_metadata',lambda *_:command)
    monkeypatch.setattr(native_candidates,'recipe_parameter_metadata',lambda *_:command)
    calls = []
    current = ['resource_a','resource_b']
    def definitions(kind):
        calls.append(kind)
        return dict.fromkeys(current,123)
    provider = SimpleNamespace(sdk=sdk,world=SimpleNamespace(
        definitions=definitions,reference_parameter_controls=lambda _:{}))
    snap = PhaseTwoCapabilityProvider.snapshot_for_recipe(provider,CandidateSnapshot(graph),recipe)
    assert snap.domains['definition'].values == ('resource_a','resource_b')
    service = NativeCandidateService(lambda _:recipe)
    page = service.candidates(recipe.command,graph.actor.reference,snap,budget=8)
    assert len(page.candidates) == 2
    assert {native_candidate_bindings(row,recipe,snap)[1].text_value for row in page.candidates} == set(current)
    current[:] = ['resource_c']
    newer = PhaseTwoCapabilityProvider.snapshot_for_recipe(provider,CandidateSnapshot(graph),recipe)
    assert newer.domains['definition'].values == ('resource_c',)
    assert newer.domains['definition'].evidence_sha256 != snap.domains['definition'].evidence_sha256
    assert calls == ['CFixtureDefinition','CFixtureDefinition']


def test_fleet_definition_uses_qualified_control_not_owned_or_historical_ids():
    from iag.stellaris.execution.native_fleet_roles import BUILD
    graph,schema,command,sdk,previous = inputs()
    schema.build = BUILD
    previous = previous.model_copy(update={'build': BUILD})
    command['fields'][0] = {'name':'fleet','kind':'ref','ref':'CFleet'}
    recipe = compile_single_definition_recipe(sdk,command,schema,previous)
    assert not recipe.unresolved
    assert (recipe.fields[0].source,recipe.fields[0].role,recipe.fields[0].native_type) == ('role','controlled','CFleet')
    assert recipe.fields[1].source == 'native_enumerator'
    assert recipe.fields[0].evidence
    schema.build = 'e'*40
    unknown = previous.model_copy(update={'build': schema.build})
    assert compile_single_definition_recipe(sdk,command,schema,unknown) is unknown
    schema.build = BUILD
    command['fields'][0]['ref'] = 'CColony'
    assert compile_single_definition_recipe(sdk,command,schema,previous) is previous


def test_known_scalar_definition_pages_continue_across_fresh_frames_without_claiming_exhaustiveness(monkeypatch):
    from dataclasses import replace

    import pytest

    from iag.stellaris.execution import native_candidates, native_sdk
    from iag.stellaris.execution.native_candidates import candidate_domain_fingerprint

    graph,schema,command,sdk,previous = inputs()
    recipe = compile_single_definition_recipe(sdk,command,schema,previous)
    monkeypatch.setattr(native_sdk,'recovered_command_metadata',lambda *_:command)
    monkeypatch.setattr(native_candidates,'recipe_parameter_metadata',lambda *_:command)
    keys = ['a','b','c','d','e']
    provider = SimpleNamespace(sdk=sdk,world=SimpleNamespace(
        definitions=lambda _:dict.fromkeys(keys,123),reference_parameter_controls=lambda _:{}))
    first = PhaseTwoCapabilityProvider.snapshot_for_recipe(provider,CandidateSnapshot(graph),recipe)
    assert first.domains['quantity'].complete is False
    digest = candidate_domain_fingerprint(recipe,graph.actor.reference,first)
    assert digest
    fresh = replace(graph,identity=replace(graph.identity,tick=graph.identity.tick+1,date=graph.identity.date+1))
    second = PhaseTwoCapabilityProvider.snapshot_for_recipe(provider,CandidateSnapshot(fresh),recipe)
    assert candidate_domain_fingerprint(recipe,graph.actor.reference,second) == digest
    service = NativeCandidateService(lambda _:recipe)
    cursor = service.continuation_cursor(recipe.command,graph.actor.reference,second,offset=4,domain_sha256=digest)
    page = service.candidates(recipe.command,graph.actor.reference,second,cursor=cursor,budget=4)
    assert [row.values['definition'] for row in page.candidates] == ['e']
    assert 'domain_incomplete:quantity' in page.gaps
    assert page.candidates[0].snapshot == fresh.identity
    keys.append('f')
    third = PhaseTwoCapabilityProvider.snapshot_for_recipe(provider,CandidateSnapshot(fresh),recipe)
    with pytest.raises(ValueError,match='domain changed'):
        service.continuation_cursor(recipe.command,graph.actor.reference,third,offset=4,domain_sha256=digest)
