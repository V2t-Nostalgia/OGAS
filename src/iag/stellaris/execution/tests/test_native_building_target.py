"""Offline regression for the exact player-selected building zone entry (T-231.11).

Covers the client wire encoding, catalog gating and response correlation, the
NativeDomainProvider prepare/register/execute-selection paths, and the unchanged
enumeration lane. Native in-process relationship checks (owned colony, complete
district/zone chain, definition library) are covered by the C++ fixture in
command_producers_test.cpp and await Sol's unified build; live validation is out
of scope for W6.
"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from iag.stellaris.execution.native_runtime import NativeCommandValidation, NativeRuntimeError
from iag.stellaris.execution.native_domain import NativeDomainProvider

COUNTRY, COLONY, ZONE, KEY = 0, 67108865, 201326594, 'building_alloy_foundry_1'
IDENTITY = (f'native_building.{COLONY}.{ZONE}.{KEY};country={COUNTRY};colony={COLONY};'
            f'zone={ZONE};building={KEY};mode=new')
LEGACY_IDENTITY = f'country={COUNTRY};colony={COLONY};zone={ZONE};building={KEY};mode=new'
TARGET = {'colony_id': COLONY, 'zone_id': ZONE, 'building_id': KEY}
SDK = 'ab' * 32


def _catalog(version=1):
    return SimpleNamespace(
        sdk_fingerprint=SDK, commands=('add_buildable_to_queue_command',), build_id='b',
        instance_id=7, process_id=9, probe_revision=47,
        native_candidate_commands=('add_buildable_to_queue_command',),
        semantic_validation_sources=('native_domain',), semantic_validation_batch_limit=16,
        native_candidate_limit=lambda _c: 16384 * 4096,
        native_movement_target_version=0, native_fleet_order_target_version=0,
        native_domain_identity=None, native_building_target_version=version)


def _validation(**overrides):
    base = dict(schema_version='iag.native_command_validation.v2',
        command_name='add_buildable_to_queue_command',
        class_name='CAddBuildableToQueueCommand', build_id='b', status='native_valid',
        reason='native_is_valid_true', structure_checked=True, constructed_from_generated_metadata=True,
        destroyed=True, parameters_populated=True, serialization_comparison=None, native_is_valid=True,
        native_reason='', validator_kind='native_predicate',
        validation_scope='native_predicate_for_exact_candidate', producer_relationship_proven=True,
        country_id=COUNTRY, world_identity=1, candidate_index=0, candidate_count=1,
        candidate_scan_truncated=False, candidate_source='native_domain',
        parameter_source='player_selected_exact_building_zone', candidate_identity=IDENTITY,
        domain_query_calls=0, native_rule_valid=None, scoped_lookup_calls=0, run_game_update=False,
        fixture_paused=True, game_date_before=100, game_date_after=100, elapsed_us=1,
        create_us=1, populate_us=1, validate_us=1, destroy_us=1, factory_rva=1, vtable_rva=1,
        object_size=48, submitted=False, execution_verified=False, bindings=())
    base.update(overrides)
    return NativeCommandValidation.model_validate(base)


def _client(catalog, validation):
    client = SimpleNamespace()
    client.describe_recovered_commands = Mock(return_value=catalog)
    captured = {}

    def fake_validate(**kwargs):
        captured.update(kwargs)
        return validation
    client.validate_recovered_command = fake_validate
    client.captured = captured
    return client


class _WireClient:
    """NativeRuntimeClient double: records target_fields instead of the pipe."""

    def __init__(self, catalog, validation):
        from iag.stellaris.execution.native_runtime import NativeRuntimeClient

        self.inner = object.__new__(NativeRuntimeClient)
        self.catalog = catalog
        self.validation = validation
        self.requests = []
        self.inner.describe_recovered_commands = Mock(return_value=catalog)

        def fake_request(*, request_id, action, country_id, target_fields, target_echo=None):
            self.requests.append((action, country_id, target_fields))
            return SimpleNamespace(outcome='confirmed', detail='', build_id='b',
                                   target_echo=validation.model_dump_json())
        self.inner._request = fake_request

    def validate(self, **kwargs):
        return self.inner.validate_recovered_command(**kwargs)


def test_exact_target_wire_and_correlation():
    validation = _validation()
    wire = _WireClient(_catalog(), validation)
    result = wire.validate(request_id='req-building', command_name='add_buildable_to_queue_command',
        country_id=COUNTRY, candidate_index=0, candidate_source='native_domain',
        building_target=(COLONY, ZONE, KEY))
    assert result.candidate_identity == IDENTITY
    assert len(wire.requests) == 1
    _, country, fields = wire.requests[0]
    assert country == COUNTRY
    assert fields == ('add_buildable_to_queue_command', 'auto', '0',
                      f'native_building.{COLONY}.{ZONE}.{KEY}')


def test_old_fingerprint_unchanged_without_exact_target():
    validation = _validation(candidate_identity=LEGACY_IDENTITY,
        parameter_source='owned_colony_native_building_slot', candidate_index=103)
    wire = _WireClient(_catalog(), validation)
    wire.validate(request_id='req-enum', command_name='add_buildable_to_queue_command',
        country_id=COUNTRY, candidate_index=103, candidate_source='native_domain')
    assert wire.requests[0][2] == ('add_buildable_to_queue_command', 'auto', '103', 'native_domain')


def test_catalog_without_feature_rejects_before_request():
    wire = _WireClient(_catalog(version=0), _validation())
    with pytest.raises(NativeRuntimeError, match='exact native building zone'):
        wire.validate(request_id='req-no-feature', command_name='add_buildable_to_queue_command',
            country_id=COUNTRY, candidate_index=0, candidate_source='native_domain',
            building_target=(COLONY, ZONE, KEY))
    assert wire.requests == []


@pytest.mark.parametrize('bad', [
    (COLONY, ZONE, 'bad-key.dot'), (COLONY, ZONE, ''), (COLONY, ZONE, 'key;injected'),
    (-1, ZONE, KEY), (COLONY, 0xFFFFFFFF, KEY), 'not-a-tuple'])
def test_invalid_exact_target_rejected_client_side(bad):
    wire = _WireClient(_catalog(), _validation())
    with pytest.raises(NativeRuntimeError, match='Invalid exact native building target'):
        wire.validate(request_id='req-shape', command_name='add_buildable_to_queue_command',
            country_id=COUNTRY, candidate_index=0, candidate_source='native_domain',
            building_target=bad)
    assert wire.requests == []


@pytest.mark.parametrize('override', [
    dict(command_name='research_technology_command'),
    dict(candidate_index=5),
    dict(country_id=None),
])
def test_exact_target_command_binding_enforced(override):
    wire = _WireClient(_catalog(), _validation())
    kwargs = dict(request_id='req-bind', candidate_source='native_domain',
                  building_target=(COLONY, ZONE, KEY), country_id=COUNTRY, candidate_index=0,
                  command_name='add_buildable_to_queue_command')
    kwargs.update(override)
    with pytest.raises(NativeRuntimeError, match='Invalid exact native building target'):
        wire.validate(**kwargs)
    assert wire.requests == []


def test_correlation_mismatch_on_changed_identity():
    wrong = _validation(candidate_identity=IDENTITY.replace(
        f'native_building.{COLONY}.{ZONE}.{KEY};', f'native_building.{COLONY}.{ZONE + 1}.{KEY};'))
    wire = _WireClient(_catalog(), wrong)
    with pytest.raises(NativeRuntimeError, match='correlation'):
        wire.validate(request_id='req-corr', command_name='add_buildable_to_queue_command',
            country_id=COUNTRY, candidate_index=0, candidate_source='native_domain',
            building_target=(COLONY, ZONE, KEY))


def test_correlation_mismatch_on_parameter_source():
    wrong = _validation(parameter_source='owned_colony_native_building_slot')
    wire = _WireClient(_catalog(), wrong)
    with pytest.raises(NativeRuntimeError, match='correlation'):
        wire.validate(request_id='req-corr2', command_name='add_buildable_to_queue_command',
            country_id=COUNTRY, candidate_index=0, candidate_source='native_domain',
            building_target=(COLONY, ZONE, KEY))


def _provider(catalog, client):
    provider = object.__new__(NativeDomainProvider)
    provider.client = client
    provider.native_suspended = False
    provider._candidate_catalog = lambda: catalog
    return provider


def test_provider_validate_building_target_passthrough():
    validation = _validation()
    client = _client(_catalog(), validation)
    provider = _provider(_catalog(), client)
    result = provider.validate_building_target(country_id=COUNTRY, target=dict(TARGET))
    assert result is validation
    assert client.captured['building_target'] == (COLONY, ZONE, KEY)
    assert client.captured['candidate_index'] == 0
    assert client.captured['candidate_source'] == 'native_domain'


def test_provider_validate_building_target_shape():
    client = _client(_catalog(), _validation())
    provider = _provider(_catalog(), client)
    for target in ({'colony_id': COLONY, 'zone_id': ZONE}, dict(TARGET, extra=1),
                   {'colony_id': COLONY, 'zone_id': ZONE, 'building_key': KEY}):
        with pytest.raises(ValueError, match='Exact native building'):
            provider.validate_building_target(country_id=COUNTRY, target=target)
    assert client.captured == {}


def test_prepare_exact_entry_skips_enumeration_scan():
    validation = _validation()
    client = _client(_catalog(), validation)
    provider = _provider(_catalog(), client)
    registered = object()
    provider.register = Mock(return_value=registered)
    scan = Mock(side_effect=AssertionError('enumeration scan must not run for an exact target'))
    provider._semantic_candidate_page = scan
    provider.store = SimpleNamespace(contracts=lambda: [], path='x')
    assert provider.prepare(action_type='build_building', country_id=COUNTRY, target=dict(TARGET)) is registered
    scan.assert_not_called()
    provider.register.assert_called_once_with(validation)


def test_prepare_native_rejection_is_not_hidden():
    rejected = _validation(native_is_valid=False, status='native_invalid', native_reason='no free slot')
    client = _client(_catalog(), rejected)
    provider = _provider(_catalog(), client)
    provider.register = Mock()
    provider.store = SimpleNamespace(contracts=lambda: [], path='x')
    with pytest.raises(ValueError, match='no free slot'):
        provider.prepare(action_type='build_building', country_id=COUNTRY, target=dict(TARGET))
    provider.register.assert_not_called()


def test_prepare_falls_back_to_enumeration_without_feature():
    catalog = _catalog(version=0)
    client = _client(catalog, None)
    provider = _provider(catalog, client)
    template = SimpleNamespace(construction_source='native_domain', command_name='add_buildable_to_queue_command',
        actor_country_id=COUNTRY, target=dict(TARGET), candidate_index=3, native_identity=LEGACY_IDENTITY,
        tool=SimpleNamespace(action_type='build_building'))
    provider.store = SimpleNamespace(path='x',
        contracts=lambda: [('c', template)], candidates=lambda: [template])
    current = SimpleNamespace(target=dict(TARGET))
    provider._semantic_candidate_page = Mock(
        return_value={'candidates': [current], 'rejected': []})
    assert provider.prepare(action_type='build_building', country_id=COUNTRY, target=dict(TARGET)) is current
    provider._semantic_candidate_page.assert_called()


def test_identity_prefix_roundtrip():
    assert NativeDomainProvider._native_building(IDENTITY) == (COUNTRY, COLONY, ZONE, KEY)
    assert NativeDomainProvider._native_building(LEGACY_IDENTITY) == (COUNTRY, COLONY, ZONE, KEY)


@pytest.mark.parametrize('identity,fragment', [
    (IDENTITY.replace(f'zone={ZONE};', f'zone={ZONE + 1};'), 'selector differs'),
    ('native_building.x.y.k;country=0;colony=1;zone=2;building=k;mode=new', 'semantic selector'),
    ('country=0;colony=1;zone=2;building=k;mode=replace', 'Unexpected native building'),
])
def test_identity_mismatch_rejected(identity, fragment):
    with pytest.raises(ValueError, match=fragment):
        NativeDomainProvider._native_building(identity)


def test_register_construction_source_consistency():
    provider = object.__new__(NativeDomainProvider)
    provider.store = SimpleNamespace(context=None, validated=Mock(), get=Mock())
    wrong = _validation(parameter_source='owned_colony_native_building_slot', candidate_index=4)
    with pytest.raises(ValueError, match='construction source mismatch'):
        provider.register(wrong)
    provider.store.validated.assert_not_called()


def test_exact_candidates_use_exact_revalidation_selection():
    provider = _provider(_catalog(), _client(_catalog(), None))
    exact = SimpleNamespace(scope='ordinary_new_building', native_identity=IDENTITY)
    enum = SimpleNamespace(scope='ordinary_new_building', native_identity=LEGACY_IDENTITY)
    other = SimpleNamespace(scope='controlled_fleet_semantic_target', native_identity='native_movement.1.2;x')
    assert provider._uses_exact_building_revalidation(exact) is True
    assert provider._uses_exact_building_revalidation(enum) is False
    assert provider._uses_exact_building_revalidation(other) is False
    provider._candidate_catalog = lambda: _catalog(version=0)
    assert provider._uses_exact_building_revalidation(exact) is False


def test_enum_lane_target_fields_unchanged():
    """Unprefixed (enum-registered) validation keeps the legacy index-based wire shape."""
    validation = _validation(candidate_identity=LEGACY_IDENTITY,
        parameter_source='owned_colony_native_building_slot', candidate_index=103)
    client = _client(_catalog(), validation)
    result = client.validate_recovered_command(request_id='r', command_name='add_buildable_to_queue_command',
        country_id=COUNTRY, candidate_index=103, candidate_source='native_domain')
    assert result is validation
    assert 'building_target' not in client.captured
    assert client.captured['candidate_index'] == 103
