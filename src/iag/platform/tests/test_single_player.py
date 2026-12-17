from pathlib import Path
from types import SimpleNamespace
import zipfile

import pytest

from iag.platform.tests.test_launch import FakeHost, SUCCESS, answer, install, platform, platform_api, wait_job

from iag.platform import single_player as sp


def test_manifest_and_setup():
    catalog = sp.catalog()
    dlcs = {d for r in catalog['settings'] for d in r['dlc_any']}
    assert len(sp.normalize({}, {}, dlcs)) == 52
    for size in next(r for r in catalog['settings'] if r['key'] == 'galaxy_size')['values']:
        assert 'template="' + size + '"' in sp.settings_text({'galaxy_size': size}, {}, dlcs)
    text = sp.settings_text({'difficulty': 'DIFFICULTY_CAPTAIN', 'crises': 25}, {'num_empires': True}, dlcs)
    assert 'difficulty=captain' in text and 'random_empires=yes' in text
    for invalid in ({'player_locations': 1}, {'crises': 6}, {'technology': False},
                    {'galaxy_size': 'tiny', 'galaxy_shape': 'spiral_6'},
                    {'num_advanced_empires': 5, 'num_empires': 1},
                    {'mid_game_start': 100, 'end_game_start': 100}):
        with pytest.raises(ValueError):
            sp.normalize(invalid, {}, dlcs)


def test_copy_preserves_player_and_backs_up(tmp_path):
    path = tmp_path / sp.USER_EMPIRE_DESIGNS_FILENAME
    initial = b'\xef\xbb\xbf"player"={ name="P" }\r\n'
    path.write_bytes(initial)
    key = 'ogas_demo'
    script = '{ name="Demo" species={ trait=first trait=second } authority=a }'
    def change(op, value=script):
        sp.edit_design(tmp_path, tmp_path/'ledger', op, key, value, list(sp.designs(tmp_path, tmp_path, set())))
    with pytest.raises(ValueError):
        change('create', script + ' other={}')
    change('create')
    assert next(tmp_path.glob('*.bak')).read_bytes() == initial
    change('edit', script.replace('Demo', 'Test'))
    assert path.read_bytes().startswith(initial)
    changed = path.read_bytes()
    path.write_bytes(changed.replace(b'Test', b'User'))
    with pytest.raises(ValueError):
        change('delete')
    path.write_bytes(changed)
    change('delete')
    assert path.read_bytes().strip() == initial.strip()


def test_file_publication_is_exclusive(tmp_path):
    path = tmp_path/'save games'/'abc'/'tmp.sav'
    path.parent.mkdir(parents=True)
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('meta', 'name="demo"')
        z.writestr('gamestate', 'galaxy={}')
    receipt = dict(path='save games/abc/tmp.sav', name='tmp')
    result = sp._publish(tmp_path, receipt, 'player')
    assert Path(tmp_path, result['path']).read_bytes() == path.read_bytes()
    with pytest.raises(FileExistsError):
        sp._publish(tmp_path, receipt, 'player')
    with pytest.raises(ValueError):
        sp.check_save(tmp_path, 'save games/../tmp.sav')


def test_action_grants_and_loss_confirmation():
    for body in ({'action':'setup'}, {'action':'speed', 'authorize':'pause'},
                 {'action':'menu','authorize':'menu'}, {'action':'load','authorize':'load'}):
        with pytest.raises(ValueError):
            sp.dispatch(SimpleNamespace(), body)


def test_launch_via_api(install, tmp_path, monkeypatch):
    import hashlib
    world, paths = install
    host = FakeHost(world, loader=answer(0, **SUCCESS))
    host.procs.append(dict(pid=91, name="stellaris.exe", exe=str(tmp_path/"other"/"stellaris.exe")))
    service = platform(tmp_path, install, host)
    monkeypatch.setattr(service, 'connect_game', lambda: {'runtime': 'ok'})
    monkeypatch.setitem(sp.catalog(), 'sha256', hashlib.sha256(paths.game_exe.read_bytes()).hexdigest())
    preset = paths.game_exe.parent/'prescripted_countries'
    preset.mkdir()
    (preset/'example.txt').write_text('demo={ name="Test" }')
    api = 'launch/single-player'
    with platform_api(service) as call:
        assert not call(api, dict(action='saves', authorize='saves'))['running']
        host.procs.append(dict(pid=92, name="stellaris.exe", exe=str(paths.game_exe)))
        # The lists can be read while the game runs; anything that changes the setup cannot.
        assert sp.dispatch(service, dict(action='setup', authorize='setup'))['running'] is True
        with pytest.raises(ValueError, match="Close the game"):
            sp.dispatch(service, dict(id='c'*32, action='new', authorize='new', confirm=True, empire='demo'))
        host.procs.pop()
        got = call(api, {'action':'setup', 'authorize':'setup'})
        assert len(got['settings']) == 52 and got['empires'][0]['key'] == 'demo'
        body = dict(id='d'*32, action='new', authorize='new', confirm=True, empire='demo',
                    values={'galaxy_size': 'tiny', 'crises': 10})
        outcome = wait_job(call, call(api, body))
        assert outcome['status'] == 'launched'
        assert '-empire=demo' in host.calls[0] and '-quick' in host.calls[0]
        config, = world.user.glob('ogas_*.txt')
        assert 'crises=10' in config.read_text()
        call(api, body, status=400)
        assert len(host.calls) == 1


def test_multiplayer_unavailable_before_campaign_io():
    guard = dict(session_server_type='multiplayer', write_allowed=False)
    service = SimpleNamespace(_desktop_native=True, read_only_planning=False,
                              bridge=SimpleNamespace(player_country_id=lambda: 0),
                              _require_own_runtime=lambda: guard,
                              gate=SimpleNamespace(observe_native_guard=lambda s: None))
    with pytest.raises(ValueError, match='Single-player control unavailable'):
        sp._live(service, 'status')


def test_operator_binding_world_change(tmp_path):
    import json
    service = SimpleNamespace(_session_launch={'process': {'pid': 10, 'process_creation_time': '12'}},
                              launcher=SimpleNamespace(work_dir=tmp_path))
    identity = dict(country_id=2, world_identity=1, world_generation=3)
    path, session = sp.launch_binding(service, identity)
    assert session is None
    path.write_text(json.dumps(dict(identity, pid=10, start_ticks='12',
                                    build_id='sha256:' + sp.catalog()['sha256'])))
    assert sp.launch_binding(service, identity)[1]
    assert not sp.launch_binding(service, dict(identity, world_generation=4))[1]


def test_main_menu_load_is_scoped_to_owned_frontend(tmp_path, monkeypatch):
    from iag.stellaris.execution import native_runtime
    from threading import Lock
    guard = dict(installed=True, sticky_locked=False, write_allowed=False, session_server_type='unknown')
    identity = dict(process_id=44, process_start_ticks='93', state='not_in_campaign',
                    in_campaign=False, game_started=False, main_menu_epoch=72)
    sent = []
    saved = {}

    def request(**kwargs):
        sent.append(kwargs)
        return SimpleNamespace(outcome='confirmed', detail='menu_load_paused',
                               target_echo='{"state":"loaded","paused":true}')

    client = SimpleNamespace(inspect_campaign_identity=lambda: identity, _request=request)
    monkeypatch.setattr(native_runtime, 'NativeRuntimeClient', lambda *a, **k: client)
    service = SimpleNamespace(
        bridge=SimpleNamespace(player_country_id=lambda: 0),
        _desktop_native=True, read_only_planning=False, _require_own_runtime=lambda: guard,
        _autonomy_revocation_reason=lambda: None, follow_loaded_save=lambda p: None,
        gate=SimpleNamespace(observe_native_guard=lambda s: None),
        _session_launch=dict(pipe='owned', process=dict(pid=44, process_creation_time='93'),
                             preflight=dict(edition_selection=dict(game_sha256=sp.catalog()['sha256']))),
        store=SimpleNamespace(get=lambda scope, key: saved.get(key),
                              put=lambda scope, key, val: saved.update({key: val})),
        launcher=SimpleNamespace(_lock=Lock(), host=SimpleNamespace(processes=lambda: [
            dict(pid=44, name="stellaris.exe", exe=str(tmp_path/'stellaris.exe'))])),
        _mod_environment=lambda: SimpleNamespace(user_dir=tmp_path),
        launch_paths=lambda: SimpleNamespace(game_exe=tmp_path/'stellaris.exe'))
    path = 'save games/b/Day Ten.sav'
    for c in ('a', 'b'):
        file = tmp_path/'save games'/c/'Day Ten.sav'
        file.parent.mkdir(parents=True)
        with zipfile.ZipFile(file, 'w') as z:
            z.writestr('meta', 'name="Test"')
            z.writestr('gamestate', 'foo')
    assert sp.dispatch(service, dict(action='saves', authorize='saves'))['main_menu']
    body = dict(action='load', authorize='load', confirm=True, id='a'*32, path=path)
    assert sp.dispatch(service, body)['result']['paused']
    assert sent == [dict(request_id='session_'+'a'*32, action='session_menu_load', country_id=0,
                         target_fields=('72', 'allow_session_load', path))]
    with pytest.raises(ValueError, match='already recorded'):
        sp.dispatch(service, body)
    for target, key, value in [(guard, 'sticky_locked', True), (guard, 'installed', False),
                               (guard, 'session_server_type', 'network_host'),
                               (identity, 'main_menu_epoch', 0), (identity, 'game_started', True),
                               (identity, 'process_start_ticks', '94')]:
        with monkeypatch.context() as patch:
            patch.setitem(target, key, value)
            with pytest.raises(ValueError, match='unavailable'):
                sp.dispatch(service, dict(body, id='b'*32))
    with pytest.raises(ValueError, match='unavailable'):
        sp._live(service, 'pause')
    assert len(sent) == 1


def test_load_routes_outside_menu(tmp_path):
    path = 'save games/x/one.sav'
    (tmp_path/path).parent.mkdir(parents=True)
    with zipfile.ZipFile(tmp_path/path, 'w') as z:
        z.writestr('meta', 'name="Test"')
        z.writestr('gamestate', 'foo')
    body = dict(action='load', path=path)
    sha = sp.catalog()['sha256']
    # The game's own default directory is not passed: Stellaris splits its
    # command line on '-', which truncates such a path and crashes at startup.
    assert '-' in str(tmp_path)
    assert sp.launch_args(tmp_path, tmp_path, body, 'test', sha, default_user_dir=tmp_path) == ()
    with pytest.raises(ValueError, match='contains "-"'):
        sp.launch_args(tmp_path, tmp_path, body, 'test', sha)
    with pytest.raises(ValueError, match='contains "-"'):
        sp.launch_args(tmp_path, tmp_path, body, 'test', sha, default_user_dir=tmp_path / 'elsewhere')
    # userdir.txt beside the game decides where it looks when nothing is passed.
    for text in ('.', str(tmp_path) + chr(10), ''):
        (tmp_path / 'userdir.txt').write_text(text, encoding='utf-8')
        assert sp.launch_args(tmp_path, tmp_path, body, 'test', sha, default_user_dir=tmp_path) == ()
    (tmp_path / 'userdir.txt').write_text(str(tmp_path / 'elsewhere'), encoding='utf-8')
    with pytest.raises(ValueError, match='contains "-"'):
        sp.launch_args(tmp_path, tmp_path, body, 'test', sha, default_user_dir=tmp_path)
    (tmp_path / 'userdir.txt').unlink()
    import shutil, tempfile
    plain = Path(tempfile.mkdtemp(prefix='ogas_userdir_'))
    try:
        if '-' not in str(plain.resolve()):
            shutil.copytree(tmp_path / 'save games', plain / 'save games')
            assert sp.launch_args(tmp_path, plain, body, 'test', sha, default_user_dir=tmp_path) == (
                '-userdir=' + str(plain.resolve()),)
    finally:
        shutil.rmtree(plain, ignore_errors=True)
    sent = []
    client = SimpleNamespace(_session_fields=lambda **kw: ('2', '3', 'key'),
                             _request=lambda **kw: sent.append(kw) or SimpleNamespace(
                                 outcome='confirmed', detail='ok', target_echo='{"state":"queued"}'))
    sp.operate(client, dict(country_id=1, world_identity=2, instance_id=3, token='key'), tmp_path, body, 'req')
    assert sent[0]['action'] == 'session_load'
    assert sent[0]['target_fields'] == ('2', '3', 'key', 'allow_session_load', path)


@pytest.mark.parametrize("other_install", [False, True])
def test_cold_load_waits_for_own_menu_and_submits_exact_file_once(tmp_path, monkeypatch, other_install):
    from threading import Lock
    import time
    from iag.stellaris.execution import native_runtime

    path = 'save games/earth_-15512622/New Dawn.sav'
    (tmp_path/path).parent.mkdir(parents=True)
    with zipfile.ZipFile(tmp_path/path, 'w') as archive:
        archive.writestr('meta', 'date="2200.01.01"')
        archive.writestr('gamestate', 'earth')
    process = dict(pid=31, process_creation_time='47')
    launch = dict(status='launched', pipe='own', process=process,
                  preflight=dict(edition_selection=dict(game_sha256=sp.catalog()['sha256'])))
    guard = dict(installed=True, sticky_locked=False, write_allowed=False, session_server_type='unknown')
    states = iter([0, 17, 17])
    sent = []
    client = SimpleNamespace(
        inspect_campaign_identity=lambda: dict(process_id=31, process_start_ticks='47',
            in_campaign=False, state='not_in_campaign', game_started=False, main_menu_epoch=next(states)),
        inspect_multiplayer_guard=lambda: guard,
        _request=lambda **kw: sent.append(kw) or SimpleNamespace(
            outcome='confirmed', detail='menu_load_paused', target_echo='{"state":"loaded","paused":true}'))
    monkeypatch.setattr(native_runtime, 'NativeRuntimeClient', lambda *a, **kw: client)
    monkeypatch.setattr(time, 'sleep', lambda s: None)
    service = SimpleNamespace(
        bridge=SimpleNamespace(player_country_id=lambda: 0),
        _desktop_native=True, read_only_planning=False, _require_own_runtime=lambda: guard,
        _autonomy_revocation_reason=lambda: None, follow_loaded_save=lambda p: None,
        gate=SimpleNamespace(observe_native_guard=lambda s: None), _session_launch=launch,
        _run_launch=lambda *args, **kw: launch, store=SimpleNamespace(put=lambda *args: None))
    followed = []
    service.follow_loaded_save = followed.append
    service.store.get = lambda *args: None
    service._mod_environment = lambda: SimpleNamespace(user_dir=tmp_path)
    service.launch_paths = lambda: SimpleNamespace(game_exe=tmp_path / 'stellaris.exe')
    foreign = dict(pid=88, name="stellaris.exe", exe=str(tmp_path / 'other' / 'stellaris.exe'))
    service.launcher = SimpleNamespace(_lock=Lock(), host=SimpleNamespace(
        processes=lambda: [foreign] if other_install else []))
    service.playsets = SimpleNamespace(store=SimpleNamespace(current_playset_id="current"))
    service.queue_job = lambda name, actor, fn: fn()
    body = dict(action='load', authorize='load', confirm=True, path=path, id='d'*32)
    result = sp.dispatch(service, body)['job']
    assert followed == [tmp_path / path]
    assert result['status'] == 'launched' and result['result']['paused']
    assert sent == [dict(request_id='session_'+body['id'], action='session_menu_load',
                         country_id=0, target_fields=('17', 'allow_session_load', path))]
    states = iter([17, 18])
    with pytest.raises(ValueError, match='Main menu changed'):
        sp._launch_single(service, None, None, tmp_path, body)
    states = iter([17])
    service._session_launch = dict(launch, process=dict(process, pid=32))
    with pytest.raises(ValueError, match='Game changed'):
        sp._launch_single(service, None, None, tmp_path, body)
    assert len(sent) == 1


@pytest.mark.parametrize("stopped,paused,expected", [
    (True, True, None), (False, True, "paused"), (False, False, "unconfirmed")])
def test_run_until_stop_failure_never_replays_advance(stopped, paused, expected):
    calls = []
    def send(**request):
        calls.append(request)
        if request["action"] == "session_run_until" and not stopped:
            return SimpleNamespace(outcome="pending", detail="run_until_stop_unconfirmed_no_retry", target_echo="")
        return SimpleNamespace(outcome="confirmed", detail="clock",
                               target_echo=json.dumps(dict(paused=paused, game_date="2204.01.02")))
    import json
    client = SimpleNamespace(_request=send, reconcile_request=lambda **kw: None, _session_fields=lambda **kw: ("bound",),
                             pause_control_status=lambda **kw: {"paused": False})
    session = dict(country_id=0, world_identity=3, instance_id=4, token="test")
    result = sp.operate(client, session, None, dict(action="run_until", date="2204.01.02", seconds=20), "advance")
    assert [c["action"] for c in calls] == ["session_run_until"] + ([] if stopped else ["session_pause"])
    assert result.get("emergency_pause") == expected
    if not stopped:
        assert calls[1]["target_fields"] == ("bound", "allow_session_pause", "0", "0")
        assert result["outcome"] == "pending"


@pytest.mark.parametrize("reason,posted,paused,stop", [
    ("date", True, True, None), ("run_until_target_overshot", True, True, "paused"),
    ("run_until_multiplayer_locked", False, False, "unconfirmed"),
    ("run_until_pause_locked", False, False, "unconfirmed"),
    ("run_until_authorization_expired", True, False, "unconfirmed"),
    ("run_until_pause_not_delivered", False, False, "paused"),
    ("run_until_terminal_pause_pending", True, False, "unconfirmed"),
])
def test_r31_reads_original_clock_ticket_once(reason, posted, paused, stop):
    import json
    calls = []
    payload = dict(terminal_pause_posted=posted, paused=paused, terminal_pause_pending=not paused,
                   target_overshot=reason.endswith("overshot"), stop_status=reason, target_day=793441,
                   observed_day=793441 + reason.endswith("overshot"), authorization_error="",
                   authorization_expired=reason.endswith("expired"), pause_delivery_error="")
    def send(**request):
        calls.append(request["action"])
        if request["action"] == "session_run_until":
            return SimpleNamespace(outcome="pending", detail="runtime_response_timeout", target_echo="")
        return SimpleNamespace(outcome="confirmed", target_echo='{"paused":true}')
    def inspect(**request):
        assert request == dict(request_id="advance", action="session_run_until", country_id=0)
        calls.append("inspect")
        return SimpleNamespace(outcome="confirmed" if reason == "date" else "pending",
                               detail=reason, target_echo=json.dumps(payload))
    client = SimpleNamespace(_request=send, reconcile_request=inspect, _session_fields=lambda **kw: ("bound",),
                             pause_control_status=lambda **kw: {"paused": False})
    result = sp.operate(client, dict(country_id=0, world_identity=3, instance_id=4, token="test"), None,
                        dict(action="run_until", date="2204.01.02", seconds=20), "advance")
    assert calls == ["session_run_until", "inspect"] + (["session_pause"] if reason.endswith("delivered") else [])
    assert result["result"] == payload and result["detail"] == reason and result.get("emergency_pause") == stop
    assert result["outcome"] == ("confirmed" if reason == "date" else "pending")


@pytest.mark.parametrize("transition,outcome,detail", [
    ("blocked", "rejected", "session_menu_blocked"), ("left", "confirmed", "session_left_campaign"),
    ("replacement", "pending", "session_menu_unconfirmed"), ("lost", "pending", "session_menu_unconfirmed"),
])
def test_menu_checks_owned_process_after_queued_call_once(tmp_path, monkeypatch, transition, outcome, detail):
    import time
    from threading import Lock
    from iag.stellaris.execution import native_runtime

    posts, recorded = [], {}
    session = dict(pid=44, start_ticks="93", country_id=0, world_identity=2, instance_id=3, token="test")
    monkeypatch.setattr(sp, "_live", lambda *args: ("owned", session))
    active = dict(process_id=44, process_start_ticks="93", state="in_campaign", in_campaign=True, game_started=True)
    frames = [active]
    if transition == "left":
        frames.append(dict(active, state="not_in_campaign", in_campaign=False, game_started=False, main_menu_epoch=12))
    elif transition == "replacement":
        frames.append(dict(active, process_start_ticks="100", state="not_in_campaign", in_campaign=False, game_started=False))
    def inspect():
        if transition == "lost":
            raise OSError("pipe closed")
        return frames.pop(0) if len(frames)>1 else frames[0]
    client = SimpleNamespace(inspect_campaign_identity=inspect, _session_fields=lambda **kw: ("bound",),
        _request=lambda **kw: posts.append(kw) or SimpleNamespace(outcome="confirmed",
            detail="session_transition_queued", target_echo='{"state":"queued"}'))
    monkeypatch.setattr(native_runtime, "NativeRuntimeClient", lambda *a, **kw: client)
    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda seconds: clock.__setitem__(0, clock[0]+seconds))
    service = SimpleNamespace(read_only_planning=False, _autonomy_revocation_reason=lambda: None,
        store=SimpleNamespace(get=lambda area, k: recorded.get(k),
                              put=lambda area, k, v: recorded.update({k:v})),
        launcher=SimpleNamespace(_lock=Lock(), host=SimpleNamespace(processes=lambda: [
            dict(pid=44, name="stellaris.exe", exe=str(tmp_path / "stellaris.exe"))])),
        _mod_environment=lambda: SimpleNamespace(user_dir=tmp_path),
        launch_paths=lambda: SimpleNamespace(game_exe=tmp_path / "stellaris.exe"))
    body = dict(action="menu", id="a"*32, confirm=True, authorize="menu")
    result = sp.dispatch(service, body)
    assert result == recorded[body["id"]]
    assert (result["outcome"], result["detail"]) == (outcome, detail)
    assert result["result"].get("state") != "queued"
    with pytest.raises(ValueError, match="already recorded"):
        sp.dispatch(service, body)
    assert [post["action"] for post in posts] == ["session_menu"]


@pytest.mark.parametrize("outcome,state", [("confirmed","main_menu"),("rejected","not_executed"),("pending","pending")])
def test_r32_menu_preserves_observed_effect_and_reads_original(outcome, state):
    import json
    calls=[]
    payload=dict(state=state, effect_confirmed=outcome=="confirmed", modal_state="unknown",
                 automatic_retry_permitted=False, return_call_attempted=True, guarded_call_returned=True)
    response=SimpleNamespace(outcome=outcome, detail="session_menu_effect_not_observed_no_retry",
                             target_echo=json.dumps(payload))
    client=SimpleNamespace(_session_fields=lambda **kw: ("bound",),
        _request=lambda **kw: calls.append("menu") or response,
        reconcile_request=lambda **kw: calls.append(kw) or response)
    result=sp.operate(client,dict(country_id=0,world_identity=2,instance_id=3,token="key"),None,
                       dict(action="menu"),"original")
    assert result["outcome"]==outcome and result["result"]==payload
    assert calls==["menu"]+([dict(request_id="original",action="session_menu",country_id=0)] if outcome=="pending" else [])


def test_r33_menu_preserves_blocked_modal_without_fallback():
    import json
    payload=dict(state="not_executed",effect_confirmed=False,return_call_attempted=False,
                 modal_state="blocked",modal_kind="start_screen",modal_window="start_screen_window",
                 automatic_retry_permitted=False)
    calls=[]
    client=SimpleNamespace(_session_fields=lambda **kw: ("bound",),
        _request=lambda **kw: calls.append(kw) or SimpleNamespace(outcome="rejected",
            detail="session_menu_modal_blocked",target_echo=json.dumps(payload)))
    result=sp.operate(client,dict(country_id=0,world_identity=2,instance_id=3,token="key"),None,
                      dict(action="menu"),"original")
    assert result["outcome"]=="rejected" and result["detail"]=="session_menu_modal_blocked"
    assert result["result"]==payload and len(calls)==1
