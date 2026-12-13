"""Authenticated desktop conversation -> current offer -> durable receipt.

The imported installation/runtime are explicitly synthetic automation fixtures.
Chinese entity resolution from the user's real save has a separate regression.
"""
from iag.platform.tests.test_desktop_execution import (
    desktop_backend, install, launch, signed_in, grant, states, MOVE, save,
)
from iag.platform.tests.test_read_only_planning import wait_job


def test_chinese_order_crosses_the_desktop_chat_entry_and_persists_receipt(desktop_backend):
    f = desktop_backend
    launch(f)
    scope = signed_in(f)
    f.call('tick', {'run_models': False})
    assert grant(f, scope, 'move_fleet')['granted_actions'] == ['move_fleet']
    f.runtime.paused = True
    f.call('tick', {'run_models': False})
    seen = []
    completion = f.service.completion_fn

    def record(endpoint, messages, **kwargs):
        seen.append('\n'.join(str(row.get('content', '')) for row in messages))
        return completion(endpoint, messages, **kwargs)

    f.service.completion_fn = record
    message = '现有舰队前进到盖尔多'
    result = wait_job(f.call, f.call('empires/0/chat', {'role': 'military', 'message': message}))
    assert not result['errors']
    assert seen and all(message in text for text in seen)
    assert result['query_results'][0]['instances'][0]['parameters'] == MOVE
    plans = f.call('empires/0/plans')
    assert plans['plans'][0]['plan_id']
    assert f.runtime.posts == ['move_fleet']
    assert states(f)['move_fleet']['raw_state'] == 'provisional_pending_save'
    assert any(row['text'] == message for row in f.call('empires/0/chat')['messages'])
    # The unchanged fixture month does not establish arrival: retain its negative
    # evidence rather than promoting acceptance to success.
    f.runtime.paused, f.runtime.date = False, '2231.05.01'
    save(f.root, 'autosave.sav', f.runtime.date)
    f.call('tick', {'run_models': False})
    assert states(f)['move_fleet']['raw_state'] == 'effect_refuted_by_save'
    assert f.runtime.posts == ['move_fleet']
    f.runtime.paused = True
    f.call('tick', {'run_models': False})
    grant(f, scope, None, False)
    result = wait_job(f.call, f.call('empires/0/chat', {'role': 'military', 'message': message}))
    assert result['deferred']
    assert f.runtime.posts == ['move_fleet']
