from pathlib import Path
from unittest.mock import patch

import pytest

from iag.stellaris.execution.native_runtime import NativeRuntimeClient, NativeRuntimeError
from iag.stellaris.execution.native_object_state import NativeParameterSelectorProfile
from iag.stellaris.execution.tests.test_native_object_modes import call_object, modern


def selector(rva=44059440):
    response, _, args = modern()
    profile = NativeParameterSelectorProfile(receiver_type='CFleet', accessor='nearest_shipyard_queue_ref',
        result_type='CConstructionQueue', function_rva=rva, research_only=False)
    args.update(catalog=args['catalog'].model_copy(update={'probe_revision': 44,
                'native_parameter_selectors': (profile,)}),
                operation='accessor', accessor='nearest_shipyard_queue_ref', max_bytes=0)
    payload = dict(schema='ogas.native_object.v2', native_type='CFleet', reference=args['reference'],
        operation='accessor', accessor='nearest_shipyard_queue_ref', sdk_fingerprint='a'*64,
        world_identity=7, instance_id=6, game_date_before=8, game_date_after=8, tick=12,
        actor_country_id=9, frozen_date_required=True, authorization='research', resolved=True,
        submitted=False, elapsed_ns=20, value=0x12000001, value_type='CConstructionQueue_ref',
        function_rva=rva)
    return response, payload, args


@pytest.mark.parametrize('value', [0x12000001, 0xffffffff])
@pytest.mark.parametrize('rva', [44059440, 26102752])
def test_explicit_research_selector_preserves_full_reference_or_native_null(value, rva):
    response, payload, args = selector(rva)
    result, sent = call_object(payload | {'value': value}, args, response)
    assert result.value == value and result.value_type == 'CConstructionQueue_ref'
    assert sent['target_fields'][7:10] == ('accessor', 'nearest_shipyard_queue_ref', '0')
    assert not result.submitted


@pytest.mark.parametrize('expected,received', [(44059440,26102752),(26102752,44059440)])
def test_selector_rejects_cross_build_address(expected, received):
    response, payload, args = selector(expected)
    with pytest.raises(NativeRuntimeError, match='current Runtime profile'):
        call_object(payload | {'function_rva':received}, args, response)


@pytest.mark.parametrize('count', [0,2])
def test_selector_requires_unambiguous_current_profile_before_call(count):
    _, _, args = selector()
    profile = args['catalog'].native_parameter_selectors[0]
    args['catalog'] = args['catalog'].model_copy(update={'native_parameter_selectors':(profile,)*count})
    client = NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client, '_request') as call, pytest.raises(NativeRuntimeError):
        client.inspect_native_object(**args)
    call.assert_not_called()


@pytest.mark.parametrize('change', [
    {'authorization': 'read_only'}, {'frozen': False}, {'native_type': 'CColony'},
    {'old_runtime': True},
])
def test_unqualified_selector_does_not_reach_native(change):
    _, _, args = selector()
    if change.get('old_runtime'):
        change = {'catalog': args['catalog'].model_copy(update={'probe_revision': 43})}
    client = NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client, '_request') as call, pytest.raises(NativeRuntimeError):
        client.inspect_native_object(**(args | change))
    call.assert_not_called()


@pytest.mark.parametrize('change', [
    {'authorization': 'read_only'}, {'frozen_date_required': False}, {'function_rva': 1},
    {'value_type': 'CCountry_ref'}, {'native_type': 'CColony'}, {'value': 1 << 32},
])
def test_selector_response_cannot_claim_a_different_abi_or_authority(change):
    response, payload, args = selector()
    with pytest.raises(NativeRuntimeError):
        call_object(payload | change, args, response)


def test_selector_cannot_be_smuggled_into_ordinary_snapshot():
    response, payload, args = modern()
    accessor = dict(accessor='nearest_shipyard_queue_ref', value=1,
                    value_type='CConstructionQueue_ref', function_rva=44059440)
    with pytest.raises(NativeRuntimeError):
        call_object(payload | {'qualified_accessors': [accessor]}, args, response)
