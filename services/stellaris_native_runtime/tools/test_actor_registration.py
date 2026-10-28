"""Production admission shares qualified role derivation; no native calls here."""
from dataclasses import replace
from unittest.mock import Mock

import pytest

from phase2_capabilities import register_candidate
from iag.stellaris.execution.native_capabilities import NativeCapabilityContext, NativeCapabilityStore
from iag.stellaris.execution.native_candidates import CandidateSnapshot
from iag.stellaris.execution.native_fleet_roles import qualify_fleet_domains
from iag.stellaris.execution.tests.test_actor_derivation import binding
from iag.stellaris.execution.tests.test_native_fleet_roles import fixture
from sdk_recovery.emit_ogas import catalog_fingerprint
from test_headless_frontier import command, field, result, sdk


def actor_fixture(tmp_path):
    graph, scan = fixture()
    document = sdk(command('dual_fixture', fields=[field('first', ref='CFleet'),
        field('second', offset=32, ref='CFleet')]))
    document['build_id'] = graph.identity.build
    identity = replace(graph.identity, sdk=catalog_fingerprint(document), world=99, instance=8, date=130)
    graph = replace(graph, identity=identity)
    scan = scan.model_copy(update={'sdk_fingerprint': identity.sdk, 'world_identity': 99,
        'instance_id': 8, 'game_date_before': 130, 'game_date_after': 130})
    current = CandidateSnapshot(qualify_fleet_domains(graph, scan, scan))
    context = NativeCapabilityContext(build_id=identity.build, sdk_fingerprint=identity.sdk,
        process_id=17, process_start_ticks='100', world_identity=99, instance_id=8, country_id=0)
    store = NativeCapabilityStore(tmp_path / 'store.sqlite', context)
    fields = [b.model_dump(mode='json') for b in (binding('first', 0x2000002), binding('second', 0x4000004))]
    row = dict(command='dual_fixture', **{'class': 'Cdual_fixture'}, bindings=fields)
    return store, document, row, current


def test_multi_subject_native_positive_registers_without_inventing_relationships(tmp_path):
    store, document, row, current = actor_fixture(tmp_path)
    world = Mock()
    native = result(document, 'dual_fixture', source='constraint_plan', status='native_valid', bindings=row['bindings'])
    candidate = register_candidate(store, document, row, native, world=world, actor_snapshot=current)
    assert candidate.actor_country_id == 0
    assert candidate.actor_field == 'object_roles.controlled.first:controlled.second'
    assert candidate.phase.value == 'native_valid' and len(store.contracts()) == 1
    assert store.recipe('dual_fixture') is None
    world.fleet_controller.assert_not_called()
    world.object_country.assert_not_called()


def test_actor_registration_rejects_conflict_and_cross_instance_graph(tmp_path):
    store, document, row, current = actor_fixture(tmp_path)
    other = dict(row, bindings=[row['bindings'][0], binding('second', 0x3000003).model_dump(mode='json')])
    with pytest.raises(ValueError, match='actor_unresolved'):
        register_candidate(store, document, other, actor_snapshot=current)
    stale = replace(current, graph=replace(current.graph, identity=replace(current.graph.identity, instance=9)))
    with pytest.raises(ValueError, match='current_graph_context_mismatch'):
        register_candidate(store, document, row, actor_snapshot=stale)
    assert not store.contracts()


def test_actor_graph_must_cover_native_validation_date(tmp_path):
    store, document, row, current = actor_fixture(tmp_path)
    native = result(document, 'dual_fixture', source='constraint_plan', status='native_valid', bindings=row['bindings'])
    native = native.model_copy(update={'game_date_before': 131, 'game_date_after': 131})
    with pytest.raises(ValueError, match='current_graph_context_mismatch'):
        register_candidate(store, document, row, native, actor_snapshot=current)
    assert not store.contracts()
