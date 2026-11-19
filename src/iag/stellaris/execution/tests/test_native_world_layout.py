"""Versioned legacy readers retain exact identity, byte and relation checks."""
from unittest.mock import Mock

import pytest

from iag.stellaris.execution.native_world import (
    COLONY_CARRIER_QUERY,
    DEFINITION_CONTEXT_QUERIES,
    OBJECT_COUNTRY_QUERIES,
    REFERENCE_MEMBERSHIP_DEFINITIONS,
    REFERENCE_MEMBERSHIP_QUERIES,
    REFERENCE_PARAMETER_CONTROLS,
    REFERENCE_ROLE_QUERIES,
    SCALAR_EFFECTS,
    ReadOnlyWorld,
)
from iag.stellaris.execution.native_world_layout import (
    LAYOUT_452,
    LAYOUT_454,
    live_state_layout,
)


@pytest.mark.parametrize('layout', [LAYOUT_452, LAYOUT_454])
def test_exact_identity_selects_profile(layout):
    assert live_state_layout(layout.build_id, layout.binary_sha256) is layout


@pytest.mark.parametrize('build,sha', [
    (LAYOUT_452.build_id, LAYOUT_454.binary_sha256),
    (LAYOUT_454.build_id, LAYOUT_452.binary_sha256),
    ('unknown', LAYOUT_454.binary_sha256),
])
def test_mixed_or_unknown_identity_rejected_before_process_access(build, sha):
    with pytest.raises(ValueError, match='Unreviewed live-state layout'):
        ReadOnlyWorld({'binary_sha256':sha}, {'build_id':build})


def signatures(value):
    if isinstance(value, dict):
        if 'rva' in value and ('signature' in value or 'hex' in value):
            yield value['rva'], bytes.fromhex(value.get('signature', value.get('hex')))
        for stem in ('visitor', 'owner'):
            if stem+'_signature' in value:
                yield value[stem+'_rva'], bytes.fromhex(value[stem+'_signature'])
        for child in value.values():
            yield from signatures(child)
    elif isinstance(value, (tuple,list)):
        for child in value:
            yield from signatures(child)


@pytest.mark.parametrize('table', [OBJECT_COUNTRY_QUERIES, REFERENCE_MEMBERSHIP_QUERIES,
    REFERENCE_MEMBERSHIP_DEFINITIONS, DEFINITION_CONTEXT_QUERIES, REFERENCE_ROLE_QUERIES,
    REFERENCE_PARAMETER_CONTROLS, COLONY_CARRIER_QUERY, SCALAR_EFFECTS])
def test_every_existing_table_signature_has_an_explicit_reviewed_counterpart(table):
    for anchor, original in signatures(table):
        assert LAYOUT_452.signature(anchor, original) == (anchor, original)
        rva, current = LAYOUT_454.signature(anchor, original)
        assert rva != anchor and len(current) >= len(original)
        assert rva == LAYOUT_454.address(anchor)


def test_unreviewed_anchor_or_changed_original_proof_cannot_translate():
    with pytest.raises(KeyError):
        LAYOUT_454.address(0x12345678)
    with pytest.raises(KeyError):
        LAYOUT_454.signature(0x12345678, b'\x90')
    with pytest.raises(ValueError, match='Unreviewed live-state signature'):
        LAYOUT_454.signature(0x2586640, b'\x90')


@pytest.mark.parametrize('layout', [LAYOUT_452, LAYOUT_454])
def test_live_code_is_still_verified_at_the_current_address(layout):
    world = object.__new__(ReadOnlyWorld)
    world.layout, world.base = layout, 0x100000000
    old = bytes.fromhex(OBJECT_COUNTRY_QUERIES['CPopJob']['signature'])
    rva, expected = layout.signature(0x2586640, old)
    world.read = Mock(return_value=expected)
    assert world._code_matches(0x2586640,old)
    world.read.assert_called_once_with(world.base+rva,len(expected))
    world.read.return_value = b'\0'*len(expected)
    assert not world._code_matches(0x2586640,old)


@pytest.mark.parametrize('layout,offset', [(LAYOUT_452,0x1b0),(LAYOUT_454,0x218)])
def test_pop_job_backlink_uses_versioned_colony_not_stale_field(layout, offset):
    world = object.__new__(ReadOnlyWorld)
    world.layout = layout
    world.refresh = Mock()
    world._code_matches = Mock(return_value=True)
    world.object = Mock(side_effect=lambda kind,ref: {('CPopJob',7):1000,
        ('CColony',16777220):2000,('CCountry',3):3000}[kind,ref])
    world.u32 = Mock(side_effect=lambda address: {1000+offset:16777220}[address])
    world.colony_owner = Mock(return_value=3)
    assert world.object_country('CPopJob',7) == 3
    world.colony_owner.assert_called_once_with(16777220)
    assert all(call.args == (1000+offset,) for call in world.u32.call_args_list)


def test_faction_folded_setter_is_proved_by_current_initialize_not_guessed_address():
    old = bytes.fromhex(OBJECT_COUNTRY_QUERIES['CPopFaction']['signature'])
    rva, current = LAYOUT_454.signature(0x1e8e810,old)
    assert rva == 14059456 and len(current) == 48
    assert b'\x89\x47\x20' in current or b'\x89\x43\x20' in current


@pytest.mark.parametrize('layout', [LAYOUT_452,LAYOUT_454])
def test_current_sdk_validation_bypass_field_still_forced_false(layout):
    world = object.__new__(ReadOnlyWorld)
    world.layout = layout
    world._code_matches = Mock(return_value=True)
    query = REFERENCE_PARAMETER_CONTROLS[0]
    command = {'is_valid':layout.address(query['validator_rva']),
        'fields':[{'name':'bypass','linux_off':40,'kind':'bool'}]}
    controls = world.reference_parameter_controls(command)
    assert controls['bypass']['value'] == 0
    assert controls['bypass']['rva'] == layout.address(query['rva'])
    world._code_matches.return_value = False
    with pytest.raises(ValueError,match='validation-control branch'):
        world.reference_parameter_controls(command)
