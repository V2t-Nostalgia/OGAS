import threading
import time
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from iag.stellaris.execution.native_runtime import NativeRuntimeClient, NativeRuntimeError, NativeValidationNotStarted
from iag.stellaris.execution.tests.test_expanded_native_codec import bindings, catalog
from iag.stellaris.execution.tests.test_native_capabilities import candidate, validation


def requests(count):
    return tuple(dict(request_id=f'pipeline-{i}', command_name='expanded_fixture', expected_world=20,
        expected_date=42, candidate_identity=f'{i:064x}', bindings=bindings(), country_id=3) for i in range(count))


def test_bounded_pipeline_correlates_and_finishes_every_admitted_request():
    client = NativeRuntimeClient()
    active = peak = 0
    lock = threading.Lock()
    barrier = threading.Barrier(4)

    def validate(**request):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        barrier.wait(timeout=5)
        time.sleep(.005)
        with lock:
            active -= 1
        return SimpleNamespace(status='native_valid', request_id=request['request_id'])

    mapped = catalog().model_copy(update={'request_pipeline_limit': 4, 'request_lane_capacity': 64})
    with patch.object(client, 'validate_constraint_candidate', side_effect=validate):
        result = client.validate_constraint_candidates(catalog=mapped, requests=requests(8))
    assert peak == 4 and active == 0
    assert [r.request_id for r in result] == [r['request_id'] for r in requests(8)]


def test_preflight_rejects_entire_wave_and_never_accepts_post_fields():
    client = NativeRuntimeClient()
    for bad in (requests(1) * 2, (dict(requests(1)[0], operation='post'),),
                (dict(requests(1)[0], expected_world=0),)):
        with patch.object(client, '_exchange') as wire, pytest.raises(NativeValidationNotStarted):
            client.validate_constraint_candidates(catalog=catalog(), requests=bad)
        wire.assert_not_called()


def test_legacy_advertisement_stays_serial_and_uncertainty_stops_new_waves():
    client = NativeRuntimeClient()
    with patch.object(client, 'validate_constraint_candidate', side_effect=NativeRuntimeError('timeout')) as call:
        result = client.validate_constraint_candidates(catalog=catalog(), requests=requests(4))
    assert call.call_count == 1
    assert len(result) == 4 and all(isinstance(r, NativeRuntimeError) for r in result)
    assert not isinstance(result[0], NativeValidationNotStarted)
    assert all(isinstance(r, NativeValidationNotStarted) for r in result[1:])


def test_executor_admission_failure_still_drains_already_admitted_work():
    client = NativeRuntimeClient()
    mapped = catalog().model_copy(update={'request_pipeline_limit': 2, 'request_lane_capacity': 64})
    from concurrent.futures import ThreadPoolExecutor
    submit = ThreadPoolExecutor.submit
    def fail_second(pool, fn, **request):
        if request['request_id'] == 'pipeline-1':
            raise RuntimeError('executor stopped')
        return submit(pool, fn, **request)
    with patch.object(ThreadPoolExecutor, 'submit', fail_second), patch.object(
            client, 'validate_constraint_candidate', return_value=SimpleNamespace(status='native_valid')) as call:
        result = client.validate_constraint_candidates(catalog=mapped, requests=requests(4))
    assert call.call_count == 1 and result[0].status == 'native_valid'
    assert all(isinstance(r, NativeValidationNotStarted) for r in result[1:])


def semantic_catalog():
    return catalog().model_copy(update={'probe_revision':22, 'request_pipeline_limit':8,
        'request_lane_capacity':64, 'semantic_validation_batch_limit':16})


def semantic_wire(rows, change=None, mapped=None):
    mapped = mapped or semantic_catalog()
    def exchange(raw):
        fields = raw.decode().rstrip('\n').split('\t')
        assert fields[2:4] == ['validate_constraint_candidates', '0']
        items = []
        for i, row in enumerate(rows):
            expected = NativeRuntimeClient()._validation_target_fields(catalog=mapped, row=row)
            assert fields[4+12*i:16+12*i] == [row['request_id'],str(row['country_id']),*expected]
            result = validation(candidate('expanded_fixture', bindings=bindings())).model_copy(update={
                'candidate_identity':row.get('candidate_identity', 'country=3;technology=fixture'),
                'country_id':row['country_id'], 'candidate_source':row.get('candidate_source','constraint_plan'),
                'candidate_index':row.get('candidate_index',0)})
            line = '\t'.join(['IAG1',row['request_id'],'validate_recovered_command','confirmed',
                catalog().build_id,str(row['country_id']),result.model_dump_json(),'native_validation_only_no_submission'])+'\n'
            items.append(dict(request_id=row['request_id'], generation=i+1, idle_sequence=15,
                world_identity=20, game_date=42, frame_stable=True, response_hex=line.encode().hex()))
        envelope = dict(batch_id=hashlib.sha256(raw.rstrip(b'\n')).hexdigest(), results=items)
        if change:
            change(envelope)
        return '\t'.join(['IAG1',fields[1],fields[2],'confirmed',catalog().build_id,'0',
                          json.dumps(envelope),'semantic_validation_batch'])
    return exchange


def test_semantic_page_is_one_wire_with_individual_identity_and_physical_tick():
    client = NativeRuntimeClient()
    rows = requests(4)
    with patch.object(client,'_exchange',side_effect=semantic_wire(rows)) as wire:
        result = client.validate_constraint_candidates(catalog=semantic_catalog(),requests=rows)
    assert wire.call_count == 1
    assert {r.decision_frame.idle_sequence for r in result} == {15}
    assert [r.decision_frame.request_id for r in result] == [r['request_id'] for r in rows]
    assert len({r.decision_frame.generation for r in result}) == 4
    assert all(r.native_is_valid and r.decision_frame.frame_stable for r in result)


@pytest.mark.parametrize('change',[
    lambda e: e.update(batch_id='0'*64),
    lambda e: e['results'][1].update(idle_sequence=16),
    lambda e: e['results'][1].update(world_identity=21),
    lambda e: e['results'][1].update(game_date=43),
    lambda e: e['results'][1].update(frame_stable=False),
    lambda e: e['results'][1].update(generation=0),
    lambda e: e['results'].reverse(),
])
def test_semantic_page_never_accepts_mixed_or_uncorrelated_frames(change):
    client = NativeRuntimeClient()
    with patch.object(client,'_exchange',side_effect=semantic_wire(requests(2),change)), pytest.raises(NativeRuntimeError):
        client.validate_constraint_candidates(catalog=semantic_catalog(),requests=requests(2))


def test_native_budget_rejection_is_sent_but_not_executed_not_gameplay_false():
    def budget(envelope):
        item = envelope['results'][1]
        line = '\t'.join(['IAG1',item['request_id'],'validate_recovered_command','rejected',catalog().build_id,
            '3','expanded_fixture:constraint_plan','semantic_batch_budget_not_started'])+'\n'
        item['response_hex'] = line.encode().hex()
    client = NativeRuntimeClient()
    with patch.object(client,'_exchange',side_effect=semantic_wire(requests(2),budget)) as wire:
        result = client.validate_constraint_candidates(catalog=semantic_catalog(),requests=requests(2))
    assert result[0].native_is_valid
    assert isinstance(result[1],NativeValidationNotStarted) and result[1].request_sent
    assert result[1].evidence['idle_sequence'] == 15
    assert wire.call_count == 1


def test_semantic_page_bounds_and_mixed_date_fail_before_send():
    client = NativeRuntimeClient()
    for bad in (requests(17), (requests(1)[0],dict(requests(2)[1],expected_world=21))):
        with patch.object(client,'_exchange') as wire,pytest.raises(NativeValidationNotStarted):
            client.validate_constraint_candidates(catalog=semantic_catalog(),requests=bad)
        wire.assert_not_called()


def test_batch_response_budget_is_not_unbounded_or_applied_to_single_responses():
    raw = b'a'*65536+b'\n'
    with pytest.raises(NativeRuntimeError):
        NativeRuntimeClient._decode_line(raw)
    assert len(NativeRuntimeClient._decode_line(raw,1024*1024)) == 65536
    with pytest.raises(NativeRuntimeError):
        NativeRuntimeClient._decode_line(b'a'*(1024*1024)+b'\n',1024*1024)


def test_full_semantic_page_accepts_large_bounded_envelope_and_keeps_child_reasons():
    rows = requests(16)
    reason = 'Native precondition detail ' * 50
    def rejected(envelope):
        for item in envelope['results']:
            fields = bytes.fromhex(item['response_hex']).decode().split('\t')
            result = json.loads(fields[6])
            result.update(status='native_invalid', native_is_valid=False, native_reason=reason)
            fields[6] = json.dumps(result)
            item['response_hex'] = '\t'.join(fields).encode().hex()
        assert len(json.dumps(envelope).encode()) > 60000
    client = NativeRuntimeClient()
    with patch.object(client, '_exchange', side_effect=semantic_wire(rows, rejected)) as wire:
        result = client.validate_constraint_candidates(catalog=semantic_catalog(), requests=rows)
    assert wire.call_count == 1
    assert len(result) == 16
    assert all(r.native_is_valid is False and r.native_reason == reason for r in result)
    assert len({r.decision_frame.idle_sequence for r in result}) == 1


@pytest.mark.parametrize('action,maximum', [
    ('validate_recovered_command', 60000),
    ('validate_constraint_candidates', 1024*1024-1024),
    ('inspect_request_result', 1024*1024-1024),
])
def test_model_response_budget_counts_utf8_bytes_and_remains_action_scoped(action, maximum):
    client = NativeRuntimeClient()
    def parse(payload):
        return client._parse_response('\t'.join(('IAG1','budget-check',action,'confirmed',
            catalog().build_id,'3',payload,'bounded')), request_id='budget-check', action=action, country_id=3)
    assert parse('x'*maximum).target_echo == 'x'*maximum
    with pytest.raises(NativeRuntimeError, match='payload budget'):
        parse('x'*(maximum+1))
    with pytest.raises(NativeRuntimeError, match='payload budget'):
        parse('\u00e9'*(maximum//2+1))


def test_malformed_batch_reply_reconciles_original_members_without_replay():
    client = NativeRuntimeClient()
    rows = requests(2)
    def malformed(raw):
        fields = raw.decode().rstrip('\n').split('\t')
        return '\t'.join(('IAG1', fields[1], fields[2], 'not_an_outcome', catalog().build_id,
                          '0', '{}', 'malformed'))
    with patch.object(client, '_exchange', side_effect=malformed) as wire, patch.object(
            client, 'reconcile_request', return_value=None) as inspect:
        result = client.validate_constraint_candidates(catalog=semantic_catalog(), requests=rows)
    assert wire.call_count == 1
    assert [call.kwargs['request_id'] for call in inspect.call_args_list] == [row['request_id'] for row in rows]
    assert all(isinstance(r, NativeRuntimeError) and not isinstance(r, NativeValidationNotStarted) for r in result)


def native_requests(count):
    return tuple(dict(request_id=f'native-page-{i}', command_name='expanded_fixture', country_id=3,
        candidate_index=i, candidate_source='native_domain', expected_world=20, expected_date=42) for i in range(count))


def native_catalog():
    return semantic_catalog().model_copy(update=dict(probe_revision=25,
        semantic_validation_sources=('constraint_plan','native_domain'), native_candidate_commands=('expanded_fixture',)))


def test_native_domain_page_uses_one_frame_without_per_member_catalog_roundtrips():
    client = NativeRuntimeClient()
    rows = native_requests(4)
    with patch.object(client,'_exchange',side_effect=semantic_wire(rows,mapped=native_catalog())) as wire:
        result = client.validate_native_candidates(catalog=native_catalog(),requests=rows)
    assert wire.call_count == 1
    assert [r.candidate_index for r in result] == list(range(4))
    assert {r.decision_frame.idle_sequence for r in result} == {15}
    assert all(r.sdk_fingerprint == native_catalog().sdk_fingerprint and r.instance_id == native_catalog().instance_id for r in result)


@pytest.mark.parametrize('change',[
    dict(candidate_index=16), dict(candidate_index=True), dict(country_id=0xffffffff), dict(country_id=True),
    dict(expected_world=0), dict(expected_date=-1), dict(expected_world=2**64), dict(operation='post'),
    dict(candidate_source='legacy_bounded'), dict(command_name='unknown'),
])
def test_native_domain_batch_preflight_rejects_before_any_send(change):
    client = NativeRuntimeClient()
    with patch.object(client,'_exchange') as wire, pytest.raises(NativeValidationNotStarted):
        client.validate_native_candidates(catalog=native_catalog(),requests=(native_requests(1)[0]|change,))
    wire.assert_not_called()


def test_native_page_requires_new_mapped_capability_and_unique_request_ids():
    client = NativeRuntimeClient()
    for mapped,rows in ((semantic_catalog(),native_requests(1)),
                        (native_catalog(),native_requests(1)*2),
                        (native_catalog(),native_requests(2)[:1]+(native_requests(2)[1]|dict(expected_date=43),))):
        with patch.object(client,'_exchange') as wire, pytest.raises(NativeValidationNotStarted):
            client.validate_native_candidates(catalog=mapped,requests=rows)
        wire.assert_not_called()


def test_native_page_mismatched_result_never_becomes_current_legality():
    def wrong_actor(envelope):
        item = envelope['results'][0]
        fields = bytes.fromhex(item['response_hex']).decode().split('\t')
        result = json.loads(fields[6]);result['country_id']=4
        fields[6] = json.dumps(result)
        item['response_hex'] = '\t'.join(fields).encode().hex()
    client = NativeRuntimeClient()
    with patch.object(client,'_exchange',side_effect=semantic_wire(native_requests(1),wrong_actor,native_catalog())), pytest.raises(NativeRuntimeError):
        client.validate_native_candidates(catalog=native_catalog(),requests=native_requests(1))
