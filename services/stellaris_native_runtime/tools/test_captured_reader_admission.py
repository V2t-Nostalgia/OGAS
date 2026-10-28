"""The Reader strategy uses the same six conditions, not Factory layout gates."""
import copy
import hashlib
import json
from unittest.mock import patch

import pytest
from headless_frontier import validation_provenance
from phase2_capabilities import register_candidate

from iag.stellaris.execution.capability_provider import PhaseTwoCapabilityProvider
from iag.stellaris.execution.native_capabilities import (
    NativeCapabilityStore,
    admit_native_valid,
)
from iag.stellaris.execution.native_reader import (
    captured_reader_capability,
    reader_origin,
)
from iag.stellaris.execution.native_runtime import (
    NativeBodyInspection,
    NativeSerializationComparison,
)
from iag.stellaris.execution.tests.test_native_capabilities import (
    candidate,
    manifest,
    validation,
)


def reader_fixture():
    source = candidate()
    body = '17000304'
    receipt = validation(source).model_copy(update={'serialization_comparison':
        NativeSerializationComparison(status='roundtrip_complete', native_writer_body_hex=body,
            reserialized_body_hex=body, bytes_equal=True, decoded_type_matches=True,
            destroyed=True, native_is_valid=True)})
    current = captured_reader_capability(source, receipt)
    result = NativeBodyInspection(status='reader_probe_complete', validated_object='native_reader',
        input_body_hex=body, reserialized_body_hex=body, bytes_equal=True, body_token=23,
        native_is_valid=True, destroyed=True, world_identity=20, instance_id=30,
        game_date_before=42, game_date_after=42, body_sha256=hashlib.sha256(bytes.fromhex(body)).hexdigest(),
        body_provenance='captured_native_writer', provenance_sha256=hashlib.sha256(bytes.fromhex(body)).hexdigest(),
        writer_invoked=True, construction_attestation_revision=1, construction_source='captured_reader',
        command_name=current.command_name, class_name=current.class_name, build_id=current.context.build_id,
        sdk_fingerprint=current.context.sdk_fingerprint, country_id=current.actor_country_id,
        vtable_rva=200, object_size=48, deleting_destructor_rva=300,
        structure_checked=True, constructed=True, is_valid_first=True, validator_kind='native_predicate')
    return source, receipt, current, result


def metadata(current):
    # Deliberately no writable layout or safe Factory lifecycle. The original
    # Writer invocation and new Reader identity are independent evidence.
    return {'platform': 'linux-x86_64', 'commands': [{'token': 23, 'token_name': current.command_name,
        'class': current.class_name, 'factory': 100, 'vtable': 200, 'size': 48, 'deleting_destructor': 300,
        'lifecycle_probe_safe': False, 'fields': [{'name': 'opaque', 'kind': 'unknown'}]}]}


def test_reader_all_routes_share_admission_without_layout_or_effect_gates(tmp_path):
    _, _, current, result = reader_fixture()
    context = current.context.model_dump(mode='json')
    expected = admit_native_valid(current, result, {'context':context}).as_dict()
    assert expected['admitted'] and len(expected['conditions']) == 6
    frontier = validation_provenance({'construction_metadata':metadata(current)['commands'][0]}, result,
        item={'admission_candidate':current, 'admission_context':context})
    assert frontier['admission'] == expected
    for route in ('store', 'watch', 'natural_capture', 'provider'):
        store = NativeCapabilityStore(tmp_path/(route+'.sqlite'), current.context)
        with patch('phase2_capabilities.population_layout_complete', side_effect=AssertionError('layout gate')):
            if route == 'store':
                store.validated(current, result)
            elif route == 'provider':
                provider = PhaseTwoCapabilityProvider.__new__(PhaseTwoCapabilityProvider)
                provider.store, provider.native_suspended = store, False
                provider._accept_preparation(current, result)
            else:
                row = dict(command=current.command_name, **{'class':current.class_name},
                    bindings=[b.model_dump(mode='json') for b in current.bindings],
                    construction_source='captured_reader', construction_evidence=current.construction_evidence)
                assert register_candidate(store, metadata(current), row, result).validation == result.model_dump(mode='json')
        with store._connect() as db:
            recorded = json.loads(db.execute("SELECT evidence FROM native_capability_events "
                "WHERE event='native_admission' ORDER BY sequence DESC LIMIT 1").fetchone()[0])
        assert recorded == expected
        assert store.contracts()[0][0] == 'native_valid'
        assert not store.contracts()[0][1].tool.execution_available
        assert not store.manifest(manifest()).tools[0].execution_available
        provider = PhaseTwoCapabilityProvider.__new__(PhaseTwoCapabilityProvider)
        assert 'no production transport' in provider.constraint_codec_gap(current)


@pytest.mark.parametrize('change', [
    {'native_is_valid':False}, {'validator_kind':'context_free_constant'}, {'destroyed':False},
    {'is_valid_first':False}, {'construction_attestation_revision':None}, {'constructed':False},
    {'input_body_hex':'17000305'}, {'body_sha256':'b'*64}, {'provenance_sha256':'b'*64},
    {'body_provenance':'untrusted'}, {'country_id':1}, {'world_identity':21}, {'instance_id':31},
    {'sdk_fingerprint':'b'*64}, {'class_name':'COther'}, {'vtable_rva':201}, {'body_token':24},
    {'deleting_destructor_rva':0}, {'game_date_after':43},
])
def test_reader_incomplete_or_changed_native_evidence_cannot_promote(tmp_path, change):
    _, _, current, result = reader_fixture()
    result = result.model_copy(update=change)
    decision = admit_native_valid(current, result, {'context':current.context.model_dump(mode='json')})
    assert not decision.admitted
    store = NativeCapabilityStore(tmp_path/'ledger.sqlite', current.context)
    with pytest.raises(ValueError):
        store.validated(current, result)
    assert not store.command_contracts()


def test_writer_receipt_hash_is_not_substituted_by_an_untrusted_body_hash():
    _, _, current, _ = reader_fixture()
    evidence = copy.deepcopy(current.construction_evidence)
    evidence['writer_receipt']['serialization_comparison']['native_writer_body_hex'] = '17000305'
    evidence['body_sha256'] = hashlib.sha256(bytes.fromhex('17000305')).hexdigest()
    with pytest.raises(ValueError, match='Writer origin'):
        reader_origin(evidence)


def test_reader_cannot_rebind_semantic_fields_or_actor():
    _, _, current, result = reader_fixture()
    for change in ({'bindings':current.bindings[:-1]}, {'actor_field':'other'}, {'actor_country_id':7},
                   {'target':{}}, {'candidate_id':'b'*64}):
        changed = current.model_copy(update=change)
        decision = admit_native_valid(changed, result, {'context':current.context.model_dump(mode='json')})
        assert not decision.admitted


def test_reader_does_not_turn_an_unresolved_source_post_into_a_new_admission(tmp_path):
    source, receipt, current, result = reader_fixture()
    store = NativeCapabilityStore(tmp_path/'ledger.sqlite', current.context)
    store.validated(source, receipt)
    store.reserve('original-pending', source, source.actor_country_id, source.target)
    store.indeterminate('original-pending', source, 'original Post is unknown')
    with pytest.raises(ValueError, match='no_unresolved_request'):
        store.validated(current, result)
    assert len(store.pending()) == 1
    assert store.contracts()[0][1].construction_source == 'layout_population'


def test_origin_old_native_false_does_not_override_fresh_reader_true(tmp_path):
    source, receipt, _, result = reader_fixture()
    receipt = receipt.model_copy(update={'status':'native_invalid', 'native_is_valid':False})
    current = captured_reader_capability(source, receipt)
    store = NativeCapabilityStore(tmp_path/'ledger.sqlite', current.context)
    store.validated(current, result)
    assert store.contracts()[0][0] == 'native_valid'


def test_reader_is_a_variant_not_a_second_command_contract(tmp_path):
    source, receipt, current, result = reader_fixture()
    store = NativeCapabilityStore(tmp_path/'ledger.sqlite', current.context)
    store.validated(source, receipt)
    store.validated(current, result)
    assert len(store.command_contracts()) == 1
    assert len(store.contracts()) == 2
    assert store.variant_identity(source) != store.variant_identity(current)
    assert store.manifest(manifest()).tools[0].execution_available
