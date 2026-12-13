from types import SimpleNamespace
from unittest.mock import patch

import pytest

from iag.stellaris.execution.native_domain import NativeDomainProvider


def _provider(semantic=True, batch=16):
    provider = object.__new__(NativeDomainProvider)
    provider.native_suspended = False
    provider._candidate_catalog = lambda: SimpleNamespace(
        native_candidate_commands=('add_buildable_to_queue_command',),
        semantic_validation_sources=('native_domain',) if semantic else (),
        semantic_validation_batch_limit=batch, native_candidate_limit=lambda _c: 10978)
    provider._state = lambda country: {'country_id': country}
    provider._candidate_service_page = lambda command, country, page, result: result
    return provider


def test_explicit_non_adjacent_indices_are_one_provider_frame(tmp_path):
    seen = []
    def page(_client, _catalog, _state, command, indices, _output):
        seen.append(indices)
        return [({'candidate_index': i, 'request_id': f'r{i}'},
                 SimpleNamespace(candidate_count=10978, native_is_valid=False, status='native_invalid',
                                 candidate_identity=f'c{i}', native_reason='', reason='rule')) for i in indices]
    provider = _provider()
    provider.client = None
    with patch('iag.stellaris.execution.native_domain.native_provider_page', side_effect=page):
        result = provider.command_candidate_page(command='add_buildable_to_queue_command', country_id=0,
            offset=3, budget=4, limit=16, output=tmp_path, indices=(925, 3, 47, 2203))
    assert seen == [(3, 47, 925, 2203)]
    assert [r['candidate_index'] for r in result['rejected']] == [3, 47, 925, 2203]
    assert result['evaluated'] == 4 and result['next_offset'] is None


@pytest.mark.parametrize('indices', [(), (1, 1), (-1,), tuple(range(17)), [1, 2]])
def test_invalid_explicit_indices_fail_before_native(tmp_path, indices):
    provider = _provider()
    with patch('iag.stellaris.execution.native_domain.native_provider_page') as page, pytest.raises(ValueError):
        provider.command_candidate_page(command='add_buildable_to_queue_command', country_id=0,
            offset=0, budget=1, limit=16, output=tmp_path, indices=indices)
    page.assert_not_called()


def test_explicit_indices_respect_provider_batch_and_domain(tmp_path):
    with patch('iag.stellaris.execution.native_domain.native_provider_page') as page:
        with pytest.raises(ValueError, match='batch or candidate domain'):
            _provider(batch=4).command_candidate_page(command='add_buildable_to_queue_command', country_id=0,
                offset=0, budget=5, limit=16, output=tmp_path, indices=(1, 2, 3, 4, 5))
        with pytest.raises(ValueError, match='batch or candidate domain'):
            _provider().command_candidate_page(command='add_buildable_to_queue_command', country_id=0,
                offset=0, budget=1, limit=16, output=tmp_path, indices=(10978,))
        # Without the semantic Provider page (Windows) explicit positions are validated one by
        # one (T-073; covered in tools/test_phase2_save_reconciliation.py); bounds still apply.
        with pytest.raises(ValueError, match='1-16 unique non-negative'):
            _provider(semantic=False).command_candidate_page(command='add_buildable_to_queue_command', country_id=0,
                offset=0, budget=1, limit=16, output=tmp_path, indices=tuple(range(17)))
    page.assert_not_called()
