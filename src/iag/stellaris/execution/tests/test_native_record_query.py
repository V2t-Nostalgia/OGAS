from dataclasses import replace
import json

import pytest

from iag.stellaris.execution.native_candidates import (
    CandidateSnapshot, CommandRecipe, NativeCandidateService, RecipeEvidence, RecipeField,
    RecipeHop, RecipeRecordQuery, record_query_domain, verify_candidate_witness,
)
from iag.stellaris.execution.native_relation_graph import (
    GraphIdentity, NativeCollection, NativeNode, NativeRelationGraph, NativeSerializedRecord,
    RelationEdge, qualify_country_domain,
)
from iag.stellaris.execution.tests.test_native_fleet_roles import domain

COUNTRIES = (0, 0x1000001)
COLONIES = (0x1234,)
RECORD = (0x3a84,)
ACTOR = (*RECORD, 0x3a8c)
TAG = (*RECORD, 0x3a8a)
EVIDENCE = RecipeEvidence(source='isvalid_static', references=('exact-binary-proof',))


def fixture(actor=0, entries=((0x77, 0x1000001), (0x3805, 0))):
    countries = tuple(NativeNode('CCountry', ref) for ref in COUNTRIES)
    colony = NativeNode('CColony', 0x2000005)
    objects = {node: 'c'*64 for node in (*countries, colony)}
    members = {}
    for country in countries:
        edges = () if country == countries[0] else (
            RelationEdge(country, colony, COLONIES, 0, (1, 10), 'c'*64, (99,)),)
        members[country, COLONIES] = NativeCollection(country, COLONIES, 'CColony', 'list', edges, True, ())
    records, edges = [], []
    for ordinal, (tag, owner) in enumerate(entries):
        values = [dict(key=dict(kind='token', token=TAG[-1]), value=dict(kind='token', token=tag)),
                  dict(key=dict(kind='token', token=ACTOR[-1]),
                       value=dict(kind='integer_bits', width=32, value_uint=owner))]
        records.append(NativeSerializedRecord(colony, RECORD, ordinal, (10+ordinal*30, 40+ordinal*30),
                                              'c'*64, json.dumps(values)))
        edges.append(RelationEdge(colony, NativeNode('CCountry', owner), ACTOR, ordinal,
                                  records[-1].byte_range, 'c'*64, (100,), ordinal))
    members[colony, ACTOR] = NativeCollection(colony, ACTOR, 'CCountry', 'list', tuple(edges), True, ())
    graph = NativeRelationGraph(GraphIdentity(9, 10, 11, 3, 'a'*40, 'b'*64, 'd'*64),
        NativeNode('CCountry', actor), objects, members, (), (), records={(colony, RECORD): tuple(records)})
    scan = domain(actor_country_id=actor)
    return qualify_country_domain(graph, scan, scan), colony


def recipe():
    query = RecipeRecordQuery(hops=(RecipeHop(owner_class='CCountry', token_path=COLONIES,
                                             element_class='CColony'),), record_path=RECORD,
        actor_path=ACTOR, tag_path=TAG, tag_value=0x3805, evidence=(EVIDENCE,))
    return CommandRecipe(command='test', build='a'*40, sdk='b'*64, relation_schema_sha256='d'*64, version=1,
        fields=(RecipeField(name='country', native_type='CCountry', storage_kind='ref', source='actor', role='actor'),
                RecipeField(name='target', native_type='CColony', storage_kind='ref', source='native_enumerator',
                            role='external_target', evidence=(EVIDENCE,), record_query=query)))


def test_external_target_comes_from_other_country_and_same_record():
    graph, colony = fixture()
    spec = recipe()
    result, proof = record_query_domain(spec.fields[1].record_query, graph)
    assert result.complete and result.values == (colony,) and proof['gaps'] == []
    snapshot = CandidateSnapshot(graph, domains={'target': result})
    page = NativeCandidateService(lambda _: spec).candidates('test', 0, snapshot)
    assert len(page.candidates) == 1
    assert verify_candidate_witness(page.candidates[0], spec, snapshot)
    assert page.candidates[0].values['target'] == colony
    foreign, _ = fixture(actor=COUNTRIES[1])
    assert record_query_domain(spec.fields[1].record_query, foreign)[0].values == ()


def test_attributes_from_different_records_cannot_form_a_target():
    graph, _ = fixture(entries=((0x77, 0), (0x3805, COUNTRIES[1])))
    result, _ = record_query_domain(recipe().fields[1].record_query, graph)
    assert result.complete and result.values == ()


@pytest.mark.parametrize('change', ['missing-country', 'missing-colony', 'stale-actor', 'truncated',
                                  'missing-record', 'record-hash', 'ambiguous-tag', 'changed-generation'])
def test_incomplete_or_conflicting_graph_is_not_an_empty_gameplay_result(change):
    graph, colony = fixture()
    if change == 'missing-country':
        graph = replace(graph, country_domain=None)
    elif change == 'changed-generation':
        graph = qualify_country_domain(graph, domain(), domain((0, 0x2000001)))
    elif change in {'missing-colony', 'stale-actor'}:
        missing = colony if change == 'missing-colony' else graph.actor
        graph = replace(graph, objects={node: sha for node, sha in graph.objects.items() if node != missing})
    elif change == 'truncated':
        members = dict(graph.members)
        members[colony, ACTOR] = replace(members[colony, ACTOR], complete=False, gaps=('truncated',))
        graph = replace(graph, members=members)
    else:
        records = dict(graph.records)
        if change == 'missing-record':
            del records[colony, RECORD]
        else:
            first, last = records[colony, RECORD]
            values = last.members()
            values.append(values[0])
            records[colony, RECORD] = (first, replace(last, **({'object_sha256': 'e'*64}
                if change == 'record-hash' else {'members_json': json.dumps(values)})))
        graph = replace(graph, records=records)
    result, proof = record_query_domain(recipe().fields[1].record_query, graph)
    assert not result.complete and not result.values and proof['gaps']


def test_forged_or_previous_record_domain_is_rejected_by_common_service_and_witness():
    graph, _ = fixture()
    spec = recipe()
    result, _ = record_query_domain(spec.fields[1].record_query, graph)
    snapshot = CandidateSnapshot(graph, domains={'target': result})
    service = NativeCandidateService(lambda _: spec)
    candidate, = service.candidates('test', 0, snapshot).candidates
    other, _ = fixture(entries=((0x77, 0), (0x3805, COUNTRIES[1])))
    stale = CandidateSnapshot(other, domains={'target': result})
    assert not service.candidates('test', 0, stale).candidates
    assert not verify_candidate_witness(candidate, spec, stale)


def test_record_query_does_not_change_old_recipe_identity_or_accept_untyped_parameters():
    spec = recipe()
    assert 'record_query' not in spec.fields[0].model_dump(mode='json')
    bad = spec.model_dump(mode='python')
    bad['fields'][1]['storage_kind'] = 'u32'
    with pytest.raises(ValueError, match='typed external-target'):
        CommandRecipe.model_validate(bad)
    query = spec.fields[1].record_query.model_dump(mode='python')
    query['tag_path'] = (0x7777,)
    with pytest.raises(ValueError, match='persistent record'):
        RecipeRecordQuery.model_validate(query)


def test_country_scan_rejects_cross_world_and_marks_missing_roots_incomplete():
    graph, _ = fixture()
    with pytest.raises(ValueError, match='frame_changed'):
        qualify_country_domain(graph, domain(), domain(world_identity=99))
    graph = replace(graph, objects={n: v for n, v in graph.objects.items() if n.reference != COUNTRIES[1]})
    assert qualify_country_domain(graph, domain(), domain()).country_domain is None


def test_path_only_learning_preserves_correlated_record_query_and_every_sample(tmp_path):
    from iag.stellaris.execution.native_candidates import RelationExample, project_relation_example
    from iag.stellaris.execution.native_relation_graph import RelationSchema
    from iag.stellaris.execution.tests.test_native_relation_graph import schema
    from iag.stellaris.execution.tests.test_recipe_inference import observation_store

    recovered = RelationSchema.from_evidence(schema(
        ('CCountry', list(COLONIES), 'CColony', 'list'),
        ('CColony', list(ACTOR), 'CCountry', 'list')))
    graph, colony = fixture()
    graph = replace(graph, identity=replace(graph.identity, build=recovered.build,
        sdk=recovered.sdk, schema_sha256=recovered.sha256))
    spec = recipe().model_copy(update={'build':recovered.build, 'sdk':recovered.sdk,
        'relation_schema_sha256':recovered.sha256})
    metadata = dict(token_name='test', fields=[
        dict(name='country', kind='ref', ref='CCountry'),
        dict(name='target', kind='ref', ref='CColony')])
    store = observation_store(tmp_path, graph)
    store.put_recipe(spec)
    for suffix in ('first', 'second'):
        sample = RelationExample(command='test', graph=graph, observation_snapshot=graph.identity,
            values={'country': graph.actor, 'target': colony}, evidence_reference='fixture:'+suffix,
            evidence_sha256='a'*64, source='native_true')
        observation = project_relation_example(metadata, recovered, sample, actor_field='country')
        assert store.record_recipe_observation(observation, metadata, recovered) == spec
        assert store.record_recipe_observation(observation, metadata, recovered) == spec
    assert len(store.recipe_observations('test', recovered.sha256)) == 2
    assert store.recipe('test') == spec and store.recipe('test').version == 1
    # The preserved query still selects the foreign colony only for its real
    # record owner, not for its territorial owner or an unrelated path sample.
    expected, _ = record_query_domain(spec.fields[1].record_query, graph)
    assert expected.complete and expected.values == (colony,)
    foreign, _ = fixture(actor=COUNTRIES[1])
    assert record_query_domain(spec.fields[1].record_query, foreign)[0].values == ()
