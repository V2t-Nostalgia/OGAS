"""Definition discovery remains read-only, scoped, and distinct from legality."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_headless_frontier import catalog, command, field, sdk

from iag.stellaris.execution.capability_provider import PhaseTwoCapabilityProvider
from iag.stellaris.execution.native_candidates import (
    NativeCandidateService,
    NativeValueDomain,
)
from iag.stellaris.execution.tests.test_native_candidates import (
    fixture_graph,
    research_domain,
)


def fixture(kind='CJobType'):
    identity = fixture_graph().identity
    metadata = {'token_name':'definition_research', 'fields':[
        {'name':'country', 'kind':'ref', 'ref':'CCountry'},
        {'name':'definition', 'kind':'definition_pointer', 'ref':kind}]}
    definitions = NativeValueDomain(identity, ('known_a', 'known_b'), True,
        'current_native_definition_database', 'b'*64)
    return identity, metadata, {'CCountry':research_domain(identity, 'CCountry', (0,)), kind:definitions}


@pytest.mark.parametrize('kind', ['CJobType', 'CBombardmentStance'])
@pytest.mark.parametrize('source_type_field', ['ref', 'definition_type'])
def test_definition_keys_are_candidates_not_relationship_or_legality_proofs(kind, source_type_field):
    identity, metadata, domains = fixture(kind)
    definition = metadata['fields'][1]
    definition[source_type_field] = definition.pop('ref')
    page = NativeCandidateService(lambda _:None).research_candidates(
        metadata, 0, identity, domains, templated_exhausted=True, budget=1)
    assert page['tuples'] == ({'country':0, 'definition':'known_a'},)
    assert page['sources']['definition']['native_type'] == kind
    assert page['sources']['definition']['source'] == 'current_native_definition'
    assert page['sources']['definition']['complete'] is True
    assert page['search_truncated'] is True
    assert page['relation_status'] == 'relation_unknown'
    assert page['domain_complete'] is False
    assert not page['gaps']


@pytest.mark.parametrize('change', ['world', 'instance', 'date', 'sdk', 'source', 'null', 'empty', 'oversize'])
def test_definition_domain_rejects_stale_or_invalid_evidence(change):
    identity, metadata, domains = fixture()
    domain = domains['CJobType']
    if change in ('world', 'instance', 'date'):
        domain = replace(domain, snapshot=replace(identity, **{change:getattr(identity, change)+1}))
    elif change == 'sdk':
        domain = replace(domain, snapshot=replace(identity, sdk='a'*64))
    elif change == 'source':
        domain = replace(domain, source='historical_definition_list')
    else:
        domain = replace(domain, values=({'null':'a\0b', 'empty':'', 'oversize':'x'*513}[change],))
    domains['CJobType'] = domain
    with pytest.raises(ValueError, match='frozen invocation'):
        NativeCandidateService(lambda _:None).research_candidates(
            metadata, 0, identity, domains, templated_exhausted=True)


def test_missing_definition_domain_never_guesses_a_key_or_accepts_caller_text():
    identity, metadata, domains = fixture()
    del domains['CJobType']
    service = NativeCandidateService(lambda _:None)
    page = service.research_candidates(metadata, 0, identity, domains, templated_exhausted=True)
    assert not page['tuples']
    assert page['gaps'] == ('native_definition_domain_unavailable:definition:CJobType',)
    with pytest.raises(ValueError, match='native text provenance'):
        service.research_candidates(metadata, 0, identity, domains, templated_exhausted=True,
            caller_values={'definition':'guessed_job'})


def test_provider_reads_current_definitions_and_preserves_frame_checks(tmp_path):
    identity, _, _ = fixture()
    metadata = command('definition_research', fields=[field('country'),
        field('definition', 'string', 40, indirect=True, definition_type='CJobType', pointer_key_offset=16)])
    document = sdk(metadata)
    document['build_id'] = identity.build
    document['definition_databases'] = [{'class':'CJobType', 'database_rva':123}]
    provider = PhaseTwoCapabilityProvider.__new__(PhaseTwoCapabilityProvider)
    provider.sdk, provider.output = document, tmp_path
    provider.context = {'sdk_fingerprint':identity.sdk}
    provider.store = Mock()
    provider.store.recipe.return_value = None
    provider.store.relation_schema.return_value = SimpleNamespace(sha256=identity.schema_sha256)
    provider.world = Mock()
    provider.world.definitions.return_value = {'known_b':456, 'known_a':123}
    provider.world.reference_parameter_controls.return_value = {}
    provider._read_grant = Mock(return_value='read-grant')
    provider.client = Mock()
    provider.client.enumerate_native_references.return_value = research_domain(identity, 'CCountry', (0,))
    frame = {'world_identity':identity.world, 'instance_id':identity.instance, 'game_date':identity.date,
        'post_invocations':0, 'paused':True, 'pause_owned':True}
    operator = SimpleNamespace(catalog=SimpleNamespace(native_reference_query_types=('CCountry',)),
        status=Mock(return_value=frame))
    current, domains, controls, scoped = provider.research_parameter_sources(
        'definition_research', 0, operator, frame)
    assert current == identity
    assert domains['CJobType'].values == ('known_a', 'known_b')
    assert domains['CJobType'].snapshot == identity
    provider.world.definitions.assert_called_once_with('CJobType')
    assert not controls and not scoped
    assert len(list(tmp_path.glob('*/CJobType-definitions-completed.json'))) == 1
    assert provider.client.method_calls[0][0] == 'enumerate_native_references'
    assert len(provider.client.method_calls) == 1
    operator.status.return_value = dict(frame, post_invocations=1)
    with pytest.raises(ValueError, match='frozen world/date/Post boundary'):
        provider.research_parameter_sources('definition_research', 0, operator, frame)


def test_factory_definition_domain_reaches_the_existing_plan_binding_contract():
    import json

    from headless_frontier import CatalogFrontier, plan_research_constraints
    from script_candidates.pipeline import native_bindings
    from script_candidates.planner import Candidate

    from iag.stellaris.execution.native_sdk import catalog_fingerprint

    metadata = command('definition_research', fields=[field('country'),
        field('definition', 'string', 40, indirect=True, definition_type='CJobType', pointer_key_offset=16)])
    document = sdk(metadata)
    document['definition_databases'] = [{'class':'CJobType', 'database_rva':123, 'data_offset':80,
        'count_offset':92, 'key_offset':16, 'null_rva':456}]
    identity = replace(fixture_graph().identity, build=document['build_id'], sdk=catalog_fingerprint(document))
    domains = {'CCountry':research_domain(identity, 'CCountry', (0,)),
        'CJobType':NativeValueDomain(identity, ('known_a', 'known_b'), True,
            'current_native_definition_database', 'b'*64)}
    service = NativeCandidateService(lambda _:None)
    frontier = CatalogFrontier(document, catalog(document, revision=38))
    context = {'pid':17, 'instance_id':identity.instance, 'world_identity':identity.world,
        'game_date':identity.date, 'country_id':0}
    plan = plan_research_constraints(frontier, 'definition_research', {'fixture_sha256':'a'*64}, context,
        service=service, sources=lambda:(identity, domains, {}, {}), candidate_limit=2)
    assert len(plan['candidates']) == 2
    assert plan['relation_status'] == 'relation_unknown' and plan['domain_complete'] is False
    for index, value in enumerate(plan['candidates']):
        candidate = Candidate.model_validate_json(json.dumps(value))
        definition = next(b for b in candidate.bindings if b.field == 'definition')
        assert definition.source == 'current_native_definition' and definition.reference_type == 'CJobType'
        binding = next(b for b in native_bindings(candidate) if b.field == 'definition')
        # The Builder resolves the definition type from the pinned SDK, not a caller pointer type.
        assert binding.storage_kind == 'definition_pointer' and binding.reference_type == ''
        assert binding.text_value in ('known_a', 'known_b')
        assert plan['parameter_proofs'][str(index)]['native_revalidation_required'] is True
