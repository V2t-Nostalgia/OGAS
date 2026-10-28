"""Shared actor rules use qualified current domains, not invocation defaults."""
from dataclasses import replace

import pytest

from iag.stellaris.execution.native_candidates import (
    CandidateSnapshot, RecipeEvidence, RecipeField, derive_binding_actor,
)
from iag.stellaris.execution.native_capabilities import (
    NativeCapabilityContext, actor_role_fields, actor_transport_supports, generated_capability,
)
from iag.stellaris.execution.native_fleet_roles import qualify_fleet_domains
from iag.stellaris.execution.native_runtime import NativeProbeBinding, NativeRecoveredCapabilityTransport
from iag.stellaris.execution.tests.test_native_fleet_roles import fixture, recipe


def binding(name, ref, kind='CFleet'):
    return NativeProbeBinding(field=name, storage_kind='ref', reference_type=kind, value=ref)


def snapshot():
    graph, scan = fixture()
    return CandidateSnapshot(qualify_fleet_domains(graph, scan, scan))


def test_fallback_same_controller_multiple_objects_uses_every_subject():
    current = snapshot()
    fields = (binding('first', 0x2000002), binding('second', 0x4000004))
    result = derive_binding_actor(fields, current)
    assert result.country == 0 and result.subjects == (('first', 'controlled'), ('second', 'controlled'))
    assert result.field == 'object_roles.controlled.first:controlled.second'
    assert derive_binding_actor(tuple(reversed(fields)), current) == result
    conflicting = (fields[0], binding('second', 0x3000003))
    assert derive_binding_actor(conflicting, current).country is None
    assert derive_binding_actor((binding('first', 0x5000002),), current).country is None


def test_full_ship_array_requires_each_current_controller():
    current = snapshot()
    ships = NativeProbeBinding(field='ships', storage_kind='reference_array', reference_type='CShip',
                               reference_ids=(0x200000c, 0x400000e), value=0)
    assert derive_binding_actor((ships,), current).country == 0
    assert derive_binding_actor((ships.model_copy(update={'reference_ids': ()}),), current).country is None
    assert derive_binding_actor((ships.model_copy(update={'reference_ids': (0x200000c, 0x300000d)}),), current).country is None


def test_qualified_external_country_does_not_steal_fleet_actor():
    current = snapshot()
    proof = RecipeEvidence(source='producer_attestation', references=('fixture:external',))
    spec = recipe().model_copy(update={'fields': (*recipe().fields, RecipeField(
        name='target', storage_kind='ref', native_type='CCountry', role='external_target',
        source='native_enumerator', evidence=(proof,)))})
    fields = (binding('fleet', 0x4000004), binding('target', 0x1000001, 'CCountry'))
    result = derive_binding_actor(fields, current, recipe=spec)
    assert result.country == 0 and result.subjects == (('fleet', 'controlled'),)
    changed = spec.model_copy(update={'relation_schema_sha256': 'f' * 64})
    assert derive_binding_actor(fields, current, recipe=changed).country is None


def test_multiple_country_fields_need_explicit_actor_evidence():
    current = snapshot()
    fields = (binding('from', 0, 'CCountry'), binding('to', 0x1000001, 'CCountry'))
    assert derive_binding_actor(fields, current).reason == 'actor_unresolved:multiple_country_fields'
    proof = RecipeEvidence(source='producer_attestation', references=('fixture:producer:self',))
    spec = recipe().model_copy(update={'fields': (
        RecipeField(name='from', storage_kind='ref', native_type='CCountry', source='actor', role='actor'),
        RecipeField(name='to', storage_kind='ref', native_type='CCountry', source='native_enumerator',
                    role='unconstrained', evidence=(proof,)))})
    result = derive_binding_actor(fields, current, recipe=spec)
    assert result.country == 0 and result.field == 'from'


def test_owned_is_not_a_fallback_for_an_incomplete_control_domain():
    current = snapshot()
    domains = dict(current.graph.role_domains)
    domains['CFleet', 'controlled'] = replace(domains['CFleet', 'controlled'], complete=False,
                                             gaps=('fixture_incomplete',))
    partial = replace(current, graph=replace(current.graph, role_domains=domains))
    fields = (binding('fleet', 0x2000002),)
    assert derive_binding_actor(fields, partial).country is None
    proof = RecipeEvidence(source='producer_attestation', references=('fixture:ownership_operation',))
    owned = recipe().model_copy(update={'fields': (recipe().fields[0].model_copy(
        update={'role': 'owned', 'evidence': (proof,)}),)})
    assert derive_binding_actor((binding('fleet', 0x3000003),), current, recipe=owned).country == 0
    assert derive_binding_actor((binding('fleet', 0x4000004),), current, recipe=owned).country is None


def test_unknown_global_subject_never_inherits_current_player():
    current = snapshot()
    result = derive_binding_actor((binding('resolution', 0, 'CResolution'),), current)
    assert result.country is None and result.field is None


def test_new_role_contract_is_not_callable_on_legacy_transport():
    current = snapshot()
    fields = (binding('first', 0x2000002), binding('second', 0x4000004))
    actor = derive_binding_actor(fields, current)
    identity = current.graph.identity
    context = NativeCapabilityContext(build_id=identity.build, sdk_fingerprint=identity.sdk, process_id=17,
        process_start_ticks='100', world_identity=identity.world, instance_id=identity.instance, country_id=0)
    candidate = generated_capability(context, 'fixture', 'CFixture', fields, actor.field, actor_country_id=actor.country)
    old = NativeRecoveredCapabilityTransport(sdk_fingerprint=identity.sdk, command_count=1,
        validation_action='validate_recovered_command', submission_action='post_recovered_candidate',
        game_thread='CGameIdler', candidate_bound=True, single_player_only=True,
        actor_binding='command_parameter_or_object_country')
    assert not actor_transport_supports(candidate, old)
    assert actor_transport_supports(candidate, old.model_copy(update={'object_role_types': ('CFleet.controlled',)}))
    assert not actor_transport_supports(candidate, old.model_copy(update={'object_role_types': ('CFleet.owned',)}))


@pytest.mark.parametrize('selector', [
    'object_roles.', 'object_roles.host.fleet', 'object_roles.owned.',
    'object_roles.controlled.fleet:owned.fleet', 'object_roles.controlled.z:controlled.a',
    'object_roles.controlled.fleet:', 'object_roles.controlled.fleet|x',
])
def test_actor_selectors_reject_ambiguous_or_unbounded_inputs(selector):
    with pytest.raises(ValueError):
        actor_role_fields(selector)
