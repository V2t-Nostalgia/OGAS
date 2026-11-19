"""Generic coordinate payloads sourced from the existing Native navigation point."""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import replace

from .native_capabilities import canonical
from .native_process import write_new


def coordinate_contract(command):
    regions = command.get('native_value_regions', ())
    if len(regions) != 1:
        return None
    region = regions[0]
    if (region.get('kind') != 'nonowning_native_coordinate'
            or region.get('layout_verified') is not True or region.get('fixed_scale') != 100000):
        return None
    fields = command.get('population_fields', command['fields'])
    members = region.get('members', {})
    expected = {'x': ('i64', None), 'y': ('i64', None),
                'origin': ('ref', 'CGalacticObject'), 'visual_height': ('i64', None),
                'randomized': ('bool', None)}
    if set(members) != set(expected) or len(set(members.values())) != len(expected):
        return None
    by_name = {field['name']: field for field in fields}
    if len(by_name) != len(fields):
        return None
    for role, name in members.items():
        field = by_name.get(name)
        if (field is None or (field['kind'], field.get('ref')) != expected[role]
                or field.get('native_coordinate_member', {}).get('role') != role
                or field['native_coordinate_member'].get('fixed_scale') != 100000):
            return None
    others = [field for field in fields if field['name'] not in members.values()]
    subjects = [field for field in others if field['kind'] == 'ref' and field.get('ref') == 'CFleet']
    if len(subjects) != 1 or any(field is not subjects[0] and field['kind'] != 'bool' for field in others):
        return None
    return subjects[0], members


def compile_coordinate_recipe(command, schema, previous):
    from .native_candidates import CommandRecipe, RecipeEvidence, RecipeField, compile_reference_recipe
    from .native_fleet_roles import fleet_role_profile

    profile = fleet_role_profile(schema.build)
    contract = coordinate_contract(command)
    if (contract is None or profile is None or not previous.unresolved
            or previous.construction_evidence is not None or previous.native_tuple_source
            or (previous.build, previous.sdk, previous.command) != (schema.build, schema.sdk, command['token_name'])):
        return previous
    subject, members = contract
    evidence = (RecipeEvidence(source='producer_attestation', references=(
        'sdk-native-coordinate:'+schema.sdk+':'+hashlib.sha256(canonical(command).encode()).hexdigest(),
        'native_point:controlled_fleet_semantic_target_native_point')),)
    role_evidence = (RecipeEvidence(source='oracle_table', references=(
        profile.ruling_reference, *profile.qualification_references)),)
    metadata = command.get('population_fields', command['fields'])
    reduced = dict(command, population_fields=[f for f in metadata if f['name'] not in members.values()])
    base = compile_reference_recipe(reduced, schema, actor_field=None, relations={},
        role_domains={subject['name']: ('controlled', role_evidence)}, version=previous.version+1)
    if base.unresolved:
        return previous
    projected = {field.name: field for field in base.fields}
    for field in metadata:
        if field['name'] in members.values():
            projected[field['name']] = RecipeField(name=field['name'], storage_kind=field['kind'],
                native_type=field.get('ref'), source='native_enumerator',
                role='external_target' if field['kind'] == 'ref' else 'unconstrained', evidence=evidence)
    return CommandRecipe(command=previous.command, build=schema.build, sdk=schema.sdk,
        relation_schema_sha256=schema.sha256, version=previous.version+1,
        fields=tuple(projected[field['name']] for field in metadata),
        # The destination is not a Fleet-owned object. The exact Fleet/target
        # computational relationship is rechecked by the Native point query.
        mutually_unconstrained=((subject['name'], members['origin'], evidence[0]),))


def intent_snapshot(candidate, recipe, snapshot, provider, directory):
    from .native_candidates import NativeValueDomain
    from .native_domain import NativeDomainProvider
    from .native_relation_graph import NativeNode
    from .native_sdk import recovered_command_metadata

    if not any('native_point:controlled_fleet_semantic_target_native_point' in evidence.references
               for field in recipe.fields for evidence in field.evidence):
        return snapshot
    command = recovered_command_metadata(provider.sdk, candidate.command_name)
    contract = coordinate_contract(command)
    if contract is None:
        return snapshot
    subject, members = contract
    fields = {field.name: field for field in recipe.fields}
    if any(fields[name].source != 'native_enumerator' for name in members.values()):
        raise ValueError('Coordinate recipe does not use current Native point evidence')
    bindings = {binding.field: binding for binding in candidate.bindings}
    fleet = bindings[subject['name']].value
    destination = bindings[members['origin']].value
    request = dict(request_id='coordinate-point-'+uuid.uuid4().hex,
        command_name='fleet_fly_to_coordinates', country_id=candidate.actor_country_id,
        candidate_source='native_domain', movement_target=(fleet, destination))
    write_new(directory/'coordinate-point-started.json', request)
    result = provider.client.validate_recovered_command(**request)
    write_new(directory/'coordinate-point-completed.json', result.model_dump(mode='json'))
    identity = snapshot.graph.identity
    if (result.submitted or result.native_is_valid is not True
            or result.parameter_source != 'controlled_fleet_semantic_target_native_point'
            or (result.build_id, result.sdk_fingerprint, result.world_identity, result.instance_id,
                result.game_date_before, result.game_date_after) !=
               (identity.build, identity.sdk, identity.world, identity.instance, identity.date, identity.date)):
        raise ValueError('Current Native navigation point is unavailable or changed identity')
    country, current_fleet, _, target, x, y, height, randomized = NativeDomainProvider._native_movement(result.candidate_identity)
    if (country, current_fleet, target) != (candidate.actor_country_id, fleet, destination):
        raise ValueError('Current Native navigation point targets differ')
    values = dict(x=x, y=y, origin=target, visual_height=height, randomized=randomized)
    if any(bindings[name].value != values[role] for role, name in members.items()):
        raise ValueError('Coordinate payload differs from the current Native navigation point')
    digest = hashlib.sha256(canonical(result.model_dump(mode='json')).encode()).hexdigest()
    domains = dict(snapshot.domains)
    for role, name in members.items():
        value = NativeNode('CGalacticObject', target) if role == 'origin' else (
            bool(randomized) if role == 'randomized' else values[role])
        domains[name] = NativeValueDomain(identity, (value,), False, 'current_native_navigation_point', digest)
    return replace(snapshot, domains=domains)
