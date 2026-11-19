from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from iag.stellaris.execution.native_candidates import (
    CommandRecipe, CandidateSnapshot, NativeCandidateService, native_candidate_bindings, sdk_value_domains,
)
from iag.stellaris.execution.native_fleet_roles import qualify_fleet_domains
from iag.stellaris.execution.native_coordinate_intent import (
    compile_coordinate_recipe, intent_snapshot,
)
from iag.stellaris.execution.native_runtime import NativeProbeBinding
from iag.stellaris.execution.tests.test_native_fleet_roles import fixture


def inputs():
    graph, scan = fixture()
    graph = qualify_fleet_domains(graph, scan, scan)
    schema = SimpleNamespace(build=graph.identity.build, sdk=graph.identity.sdk,
        sha256=graph.identity.schema_sha256, definitions=())
    members = {role: 'target.'+role for role in ('x', 'y', 'origin', 'visual_height', 'randomized')}
    fields = [{'name': 'fleet', 'kind': 'ref', 'ref': 'CFleet'}]
    for role, name in members.items():
        fields.append(dict(name=name, kind='ref' if role == 'origin' else 'bool' if role == 'randomized' else 'i64',
            ref='CGalacticObject' if role == 'origin' else None,
            native_coordinate_member=dict(role=role, fixed_scale=100000)))
    fields.append(dict(name='queue', kind='bool'))
    command = dict(token_name='fleet_fly_to_coordinates', fields=fields,
        native_value_regions=[dict(kind='nonowning_native_coordinate', layout_verified=True,
            fixed_scale=100000, members=members)])
    old = CommandRecipe(command=command['token_name'], build=schema.build, sdk=schema.sdk,
        relation_schema_sha256=schema.sha256, version=1, fields=(), unresolved=('coordinate_source_missing',))
    return graph, schema, command, old


def test_compile_preserves_controlled_fleet_and_native_point_sources():
    _, schema, command, old = inputs()
    recipe = compile_coordinate_recipe(command, schema, old)
    assert recipe.version == 2 and not recipe.unresolved
    assert recipe.fields[0].source == 'role' and recipe.fields[0].role == 'controlled'
    assert recipe.fields[-1].source == 'sdk_value'
    assert {f.source for f in recipe.fields[1:-1]} == {'native_enumerator'}
    assert next(f for f in recipe.fields if f.name == 'target.origin').role == 'external_target'
    assert compile_coordinate_recipe(command, schema, recipe) is recipe


@pytest.mark.parametrize('mutation', ['layout', 'scale', 'member', 'second_subject', 'extra_scalar', 'unknown_build'])
def test_unproven_layout_or_other_payload_not_promoted(mutation):
    _, schema, command, old = inputs()
    if mutation == 'layout':
        command['native_value_regions'][0]['layout_verified'] = False
    elif mutation == 'scale':
        command['native_value_regions'][0]['fixed_scale'] = 1000
    elif mutation == 'member':
        command['fields'][1]['native_coordinate_member']['role'] = 'y'
    elif mutation == 'second_subject':
        command['fields'].append(dict(name='other', kind='ref', ref='CFleet'))
    elif mutation == 'extra_scalar':
        command['fields'].append(dict(name='other', kind='i64'))
    else:
        schema.build = 'e'*40
        old = old.model_copy(update={'build': schema.build})
    assert compile_coordinate_recipe(command, schema, old) is old


@pytest.mark.parametrize('change', [None, 'coordinates', 'world', 'date', 'fleet', 'native_false', 'submitted'])
def test_execution_requeries_native_point_and_rejects_stale_or_changed_tuple(tmp_path, monkeypatch, change):
    from iag.stellaris.execution import native_sdk, native_domain

    graph, schema, command, old = inputs()
    recipe = compile_coordinate_recipe(command, schema, old)
    values = {'fleet': 0x2000002, 'target.x': 100, 'target.y': 200, 'target.origin': 42,
              'target.visual_height': 0, 'target.randomized': 0, 'queue': 0}
    candidate = SimpleNamespace(command_name=old.command, actor_country_id=0,
        bindings=tuple(NativeProbeBinding(field=f['name'], storage_kind=f['kind'],
            reference_type=f.get('ref') or '', value=values[f['name']]) for f in command['fields']))
    response = dict(submitted=False, native_is_valid=True,
        parameter_source='controlled_fleet_semantic_target_native_point', build_id=schema.build,
        sdk_fingerprint=schema.sdk, world_identity=graph.identity.world, instance_id=graph.identity.instance,
        game_date_before=graph.identity.date, game_date_after=graph.identity.date, candidate_identity='fixture-point')
    point = [0, values['fleet'], 41, 42, 100, 200, 0, 0]
    if change == 'coordinates': point[4] += 1
    elif change == 'fleet': point[1] += 1
    elif change == 'world': response['world_identity'] += 1
    elif change == 'date': response['game_date_after'] += 1
    elif change == 'native_false': response['native_is_valid'] = False
    elif change == 'submitted': response['submitted'] = True
    result = SimpleNamespace(**response, model_dump=lambda **_: response)
    client = SimpleNamespace(validate_recovered_command=Mock(return_value=result))
    provider = SimpleNamespace(sdk={}, client=client)
    monkeypatch.setattr(native_sdk, 'recovered_command_metadata', lambda *_: command)
    monkeypatch.setattr(native_domain.NativeDomainProvider, '_native_movement', lambda _: tuple(point))
    snapshot = CandidateSnapshot(graph, domains=sdk_value_domains(recipe, command, graph.identity))
    if change:
        with pytest.raises(ValueError, match='navigation point'):
            intent_snapshot(candidate, recipe, snapshot, provider, tmp_path)
    else:
        fresh = intent_snapshot(candidate, recipe, snapshot, provider, tmp_path)
        assert fresh.domains['target.x'].values == (100,)
        assert fresh.domains['target.origin'].values[0].reference == 42
        assert fresh.domains['target.randomized'].values == (False,)
        assert fresh.domains['target.x'].complete is False
        assert 'target.x' not in snapshot.domains
        witness = NativeCandidateService(lambda _: recipe).witness_for_bindings(
            recipe.command, 0, fresh, candidate.bindings)
        assert native_candidate_bindings(witness, recipe, fresh) == candidate.bindings
    client.validate_recovered_command.assert_called_once()
    assert client.validate_recovered_command.call_args.kwargs['movement_target'] == (values['fleet'], 42)
