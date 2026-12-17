"""Authenticated desktop conversation -> current offer -> durable receipt.

The imported installation/runtime are explicitly synthetic automation fixtures.
Chinese entity resolution from the user's real save has a separate regression.
"""
from iag.platform.tests.test_desktop_execution import (
    desktop_backend, install, launch, signed_in, grant, states, MOVE, bind_runtime, chat,
)
from iag.platform.tests.test_automatic_turn import advance


def test_chinese_order_crosses_the_desktop_chat_entry_and_persists_receipt(desktop_backend):
    f = desktop_backend
    launch(f)
    scope = signed_in(f)
    bind_runtime(f)
    f.call('tick', {'run_models': False})
    assert grant(f, scope, 'move_fleet')['granted_actions'] == ['move_fleet']
    f.runtime.paused = True
    f.call('tick', {'run_models': False})
    seen = []
    message = '现有舰队前进到盖尔多'
    result = chat(f,"military",message,seen=seen)
    assert seen and all(message in text for text in seen)
    import json
    assert json.loads(result[0]["result"])["instances"][0]["parameters"] == MOVE
    assert json.loads(result[1]["result"])["accepted"]
    assert f.runtime.posts == ['move_fleet']
    assert states(f)['move_fleet']['raw_state'] == 'provisional_pending_save'
    assert any(row.get('text') == message for row in f.service.chat_history(0,'military')['items'])
    # The unchanged fixture month does not establish arrival: retain its negative
    # evidence rather than promoting acceptance to success.
    f.runtime.paused, f.runtime.date = False, '2231.05.01'
    advance(f,0,name='autosave.sav')
    f.call('tick', {'run_models': False})
    assert states(f)['move_fleet']['raw_state'] == 'effect_refuted_by_save'
    assert f.runtime.posts == ['move_fleet']
    f.runtime.paused = True
    f.call('tick', {'run_models': False})
    grant(f, scope, None, False)
    denied = chat(f,"military",message)
    assert not denied[-1]["ok"] or "not_granted" in denied[-1]["result"]
    assert f.runtime.posts == ['move_fleet']
