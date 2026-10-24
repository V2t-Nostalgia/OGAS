import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from iag.stellaris.execution.native_runtime import NativeRuntimeClient, NativeRuntimeError, NativeValidationNotStarted
from iag.stellaris.execution.tests.test_expanded_native_codec import bindings, catalog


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
