"""Single-player setup. Only catalog values can reach the game's text format."""
from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
import json
import os
from pathlib import Path
import re

from iag.stellaris.empires.user_designs import _fields, USER_EMPIRE_DESIGNS_FILENAME


@lru_cache(maxsize=1)
def catalog():
    return json.loads(Path(__file__).with_name('NEW_GAME_SETTINGS_462.json').read_text(encoding='utf-8'))


def active_dlc(root: Path, user_dir: Path):
    load = user_dir / 'dlc_load.json'
    disabled = json.loads(load.read_text(encoding='utf-8-sig')).get('disabled_dlcs', []) if load.exists() else []
    disabled = {name.replace('\\', '/').lower() for name in disabled}
    names = set()
    for p in (root / 'dlc').glob('*/*.dlc'):
        if p.relative_to(root).as_posix().lower() in disabled:
            continue
        text = p.read_text(encoding='utf-8-sig')
        name = re.search(r'(?m)^\s*name\s*=\s*"([^"]+)"', text)
        if name:
            names.add(name[1])
    return names


def available(row, dlcs):
    return not row['dlc_any'] or bool(dlcs.intersection(row['dlc_any']))


def normalize(values, randomize, dlcs):
    rows = {r['key']: r for r in catalog()['settings']}
    if not isinstance(values, dict) or values.keys() - rows.keys():
        raise ValueError('Unknown single-player setting')
    if not isinstance(randomize, dict) or any(type(v) is not bool or k not in rows or
            'randomize_key' not in rows[k]['storage'] for k, v in randomize.items()):
        raise ValueError('Invalid randomized empire count')
    size = values.get('galaxy_size', rows['galaxy_size']['default'])
    if size not in rows['galaxy_size']['values']:
        raise ValueError('galaxy_size')
    actual = {}
    for k, row in rows.items():
        if not available(row, dlcs):
            if k in values or k in randomize:
                raise ValueError(f'{k} requires {" / ".join(row["dlc_any"])}')
            continue
        spec = row.get('by_size', {}).get(size, row)
        v = values.get(k, spec['default'])
        if row['type'] == 'boolean':
            ok = type(v) is bool
        elif row['type'] in ('enum', 'set'):
            choices = [v] if row['type'] == 'enum' else v
            ok = (isinstance(choices, list) and all(isinstance(x, str) and x in spec['values'] and
                  (not (requires := row.get('dlc_by_value', {}).get(x)) or dlcs.intersection(requires))
                  for x in choices) and len(set(choices)) == len(choices))
        else:
            ok = (type(v) in (int, float) and (v in spec.get('extra', ()) or
                  (spec['min'] <= v <= spec['max'] and
                   (Decimal(str(v)) - Decimal(str(spec['min']))) % Decimal(str(spec['step'])) == 0)))
            if ok and row['type'] == 'integer':
                v = int(v)
        if not ok:
            raise ValueError(f'Invalid value for {k}')
        actual[k] = v
    for k, v in actual.items():
        row = rows[k]
        if 'after' in row and v <= actual[row['after']]:
            raise ValueError(f'{k} must be after {row["after"]}')
        if 'max_key' in row and v > actual[row['max_key']]:
            raise ValueError(f'{k} exceeds {row["max_key"]}')
    return actual


def settings_text(values, randomize, dlcs):
    actual = normalize(values, randomize, dlcs)
    group, global_values = [], []
    for row in catalog()['settings']:
        key, storage = row['key'], row['storage']
        if key not in actual:
            continue
        v = actual[key]
        if 'wire_values' in row:
            v = row['wire_values'][row['values'].index(v)]
        elif isinstance(v, bool):
            v = 'yes' if v else 'no'
        elif isinstance(v, str):
            v = f'"{v}"'
        elif isinstance(v, list):
            v = '{ ' + ' '.join(f'"{x}"' for x in v) + ' }'
        target = group if storage['section'] else global_values
        target.append(f'{storage["key"]}={v}')
        if 'randomize_key' in storage:
            flag = 'yes' if randomize.get(key) else 'no'
            group.append(f'{storage["randomize_key"]}={flag}')
    return '\n'.join([*global_values, 'galaxy_config_sp={', *group, '}', ''])


def _triggers(root, dlcs):
    """Evaluate the vanilla prescripted empire DLC predicates. Unknown scripts stay unresolved."""
    triggers = {}
    for p in (root / 'common/scripted_triggers').glob('*.txt'):
        source = re.sub(r'#[^\n]*', '', p.read_text(encoding='utf-8-sig'))
        source = re.sub(r'NOT\s*=\s*\{\s*host_has_dlc\s*=\s*("[^"]+")\s*\}', r'lacks_dlc = \1', source)
        for name, body in re.findall(r'(?m)^(\w+)\s*=\s*\{([^{}]+)\}', source):
            triggers[name] = body.replace('optimize_memory', '').strip()

    def check(name, seen=()):
        if name is None:
            return True
        if name in seen or name not in triggers:
            return None
        body = triggers[name]
        parts = []
        for line in body.splitlines():
            if not line.strip():
                continue
            found = re.fullmatch(r'\s*(\w+)\s*=\s*("[^"]+"|yes|no)\s*', line)
            if not found:
                return None
            key, value = found.groups()
            if key == 'host_has_dlc':
                parts.append(value.strip('"') in dlcs)
            elif key == 'lacks_dlc':
                parts.append(value.strip('"') not in dlcs)
            elif key == 'always':
                parts.append(value == 'yes')
            else:
                ok = check(key, seen + (name,))
                if ok is None:
                    return None
                parts.append(ok == (value == 'yes'))
        return all(parts) if parts else None
    return check


def fields(script):
    # Keep duplicate fields such as ethics and traits, and the original nested text.
    if not script.startswith('{') or not script.endswith('}'):
        raise ValueError('Expected one empire block')
    return [{'name': k, 'script': script[i:j]} for k, i, j in _fields(script, 1, len(script)-1)]


def designs(root, user, dlcs):
    can_play = _triggers(root, dlcs)
    sources = sorted((root / 'prescripted_countries').glob('*.txt'))
    custom = user / USER_EMPIRE_DESIGNS_FILENAME
    if custom.is_file():
        sources.append(custom)
    for p in sources:
        text = p.read_bytes().decode('utf-8-sig')
        for key, i, j in _fields(text, 0, len(text)):
            script = text[i:j]
            entries = fields(script)
            trigger = next((x['script'] for x in entries if x['name'] == 'playable'), None)
            yield dict(key=key, custom=p == custom, trigger=trigger,
                       playable=can_play(trigger) if p != custom else None,
                       fields=entries, script=script)


def edit_design(user, work, action, key, script, existing):
    """Create a copy or change an unchanged OGAS-owned copy. Preserve all unrelated bytes."""
    import hashlib
    import uuid
    from iag.stellaris.mods.store import atomic_write_bytes
    path = user / USER_EMPIRE_DESIGNS_FILENAME
    if path.is_symlink() or not re.fullmatch(r'ogas_[a-z0-9_]{1,48}', key):
        raise ValueError('Use ogas_ followed by lowercase letters, digits or underscores')
    work.mkdir(parents=True, exist_ok=True)
    owner = hashlib.sha256(str(path.resolve()).encode()).hexdigest()
    ledger = work / f'{owner}-{key}.sha256'
    raw = path.read_bytes() if path.exists() else b''
    text = raw.decode('utf-8')
    rows = [(i, j) for k, i, j in _fields(text, int(text.startswith('\ufeff')), len(text)) if k == key]
    if action == 'create':
        if any(d['key'].casefold() == key for d in existing) or rows:
            raise ValueError('Empire design already exists')
        left = right = len(text)
    else:
        if len(rows) != 1 or not ledger.is_file():
            raise ValueError('Only an OGAS copy can be changed')
        left, right = rows[0]
        if hashlib.sha256(text[left:right].encode()).hexdigest() != ledger.read_text(encoding='ascii'):
            raise ValueError('This copy changed outside OGAS')
    if action == 'delete':
        match = re.search(r'(?:"' + key + r'"|' + key + r')\s*=\s*$', text[:left])
        if not match:
            raise ValueError('Empire header changed')
        updated = text[:match.start()] + text[right:]
    else:
        body = script.strip()
        entries = fields(body)
        if not {'species', 'name', 'authority'} <= {e['name'] for e in entries}:
            raise ValueError('Incomplete empire design')
        # Never allow a second top-level design, even through nested input.
        header = f'"{key}"='
        parsed = list(_fields(header + body, 0, len(header + body)))
        if parsed != [(key, len(header), len(header + body))]:
            raise ValueError('Unexpected content after empire')
        ids = [(i, j) for k, i, j in _fields(body, 1, len(body)-1) if k == 'key']
        if len(ids) > 1:
            raise ValueError('Duplicate empire key')
        if ids:
            a, b = ids[0]
            body = body[:a] + f'"{key}"' + body[b:]
        else:
            body = '{\n\tkey="' + key + '"\n' + body[1:]
        updated = text[:left] + ('\n' + header if action == 'create' else '') + body + text[right:]
    if raw:
        backup = path.with_name(path.name + '.' + uuid.uuid4().hex + '.ogas.bak')
        with backup.open('xb') as out:
            out.write(raw)
    if (path.read_bytes() if path.exists() else b'') != raw:
        raise ValueError('Design file changed while editing')
    atomic_write_bytes(path, updated.encode('utf-8'))
    if action == 'delete':
        ledger.unlink()
    else:
        atomic_write_bytes(ledger, hashlib.sha256(body.encode()).hexdigest().encode())
    return dict(key=key, state='deleted' if action == 'delete' else 'pending_game_validation')


CONFIG_ACTIONS = {'configs', 'config_save', 'config_delete'}


def _game_names(service, root, locale):
    from .game_names import game_names, name_sources
    return game_names(name_sources(root.resolve(), service.settings(), ()), locale)


def saved_configs(service):
    return service.store.get('new_game', 'configs', [])


def change_configs(service, body, dlcs):
    """Named new-game setups. A config keeps only catalog values, like a launch does."""
    import time
    import uuid
    configs = [dict(c) for c in saved_configs(service)]
    if body['action'] == 'config_delete':
        configs = [c for c in configs if c['id'] != body.get('config_id')]
    elif body['action'] == 'config_save':
        config = body.get('config') or {}
        name = str(config.get('name') or '').strip()
        empire = config.get('empire')
        if not name or len(name) > 60 or not isinstance(empire, str) or not re.fullmatch(r'[\w. -]{1,120}', empire):
            raise ValueError('A config needs a name and an empire')
        randomize = config.get('randomize') or {}
        values = normalize(config.get('values') or {}, randomize, dlcs)
        ident = config.get('id') if any(c['id'] == config.get('id') for c in configs) else uuid.uuid4().hex
        row = dict(id=ident, name=name, empire=empire, empire_label=str(config.get('empire_label') or empire)[:120],
                   values=values, randomize=randomize, updated_at=time.time(),
                   last_used_at=next((c.get('last_used_at') for c in configs if c['id'] == ident), None))
        configs = [c for c in configs if c['id'] != ident and c['name'] != name] + [row]
    service.store.put('new_game', 'configs', configs)
    return {'configs': configs}


def remember_launch(service, body, dlcs):
    """Keep what the player just started with, so the next game is one click."""
    import time
    configs = [dict(c) for c in saved_configs(service)]
    now = time.time()
    used = next((c for c in configs if c['id'] == body.get('config_id')), None)
    if used:
        used['last_used_at'] = now
    else:
        last = dict(id='last', name='', empire=body['empire'],
                    empire_label=str(body.get('empire_label') or body['empire'])[:120],
                    values=normalize(body.get('values', {}), body.get('randomize', {}), dlcs),
                    randomize=body.get('randomize', {}), updated_at=now, last_used_at=now, automatic=True)
        configs = [c for c in configs if c['id'] != 'last'] + [last]
    service.store.put('new_game', 'configs', configs)


def _new_key(name, existing):
    import uuid
    slug = re.sub(r'[^a-z0-9]+', '_', str(name).lower()).strip('_')[:24] or 'empire'
    taken = {d['key'].casefold() for d in existing}
    while True:
        key = f'ogas_{slug}_{uuid.uuid4().hex[:6]}'
        if key not in taken:
            return key


def structured_design(service, root, dlcs, items, body):
    """Turn the editor's fields into the script the existing writer validates and stores."""
    from . import empire_catalog
    names = _game_names(service, root, body.get('locale'))
    template, = [d for d in items if d['key'] == body['template']]
    script = empire_catalog.write_design(template['script'], body['draft'], names,
                                         empire_catalog._raw(root, frozenset(dlcs)))
    if not template['custom']:
        # A prescripted empire's own availability rule does not belong in the player's copy.
        script = empire_catalog.without_fields(script, ('playable',))
    baseline = empire_catalog.read_design(template['script'], names)
    report = empire_catalog.check(root, dlcs, empire_catalog.read_design(script, names), baseline)
    return template, script, report


def list_saves(user):
    root = user / 'save games'
    if not root.is_dir():
        return []
    return [p.relative_to(user).as_posix() for p in sorted(
        (p for p in root.glob('*/*.sav') if p.is_file() and p.resolve().is_relative_to(root.resolve())),
        key=lambda p: p.stat().st_mtime_ns, reverse=True)]


def check_save(user, path):
    import zipfile
    if path not in list_saves(user) or not re.fullmatch(r'save games/[\w. -]+/[\w. -]+\.sav', path):
        raise ValueError('Choose an existing local save')
    with zipfile.ZipFile(user / path) as archive:
        archive.read('meta')
        archive.getinfo('gamestate')
    return path


def _load_path(user, path):
    path = check_save(user, path)
    if not path.isascii() or '..' in path or len(path) > 160:
        raise ValueError('Unsupported in-game save path')
    return path


def launch_args(root, user, payload, launch_id, game_hash, default_user_dir=None):
    if game_hash != catalog()['sha256']:
        raise ValueError('Single player requires the Windows 4.6.2 build')
    # Stellaris splits its whole command line on '-' and ignores quotes, so a
    # '-' inside an argument value truncates it (a truncated -userdir leaves the
    # game without a write directory and it crashes before the main menu).
    resolved = user.resolve()
    # Without -userdir the game uses userdir.txt beside the executable, or
    # else its default Documents directory; neither goes through that split.
    implicit = None
    redirect = root / 'userdir.txt'
    text = redirect.read_text(encoding='utf-8-sig', errors='replace') if redirect.is_file() else ''
    line = (text.strip().splitlines() or [''])[0].strip()
    if line.startswith('.'):
        implicit = (root / line).resolve()
    elif line:
        implicit = Path(line).resolve() if Path(line).is_absolute() else None
    elif default_user_dir is not None:
        implicit = Path(default_user_dir).resolve()
    if implicit is not None and os.path.normcase(str(resolved)) == os.path.normcase(str(implicit)):
        common = ()
    elif '-' in str(resolved):
        raise ValueError('Stellaris cannot start with a custom user directory whose path contains "-": '
                         + str(resolved))
    else:
        common = ('-userdir=' + str(resolved),)
    if payload['action'] == 'load':
        _load_path(user, payload['path'])
        return common
    dlcs = active_dlc(root, user)
    key = payload['empire']
    found = [d for d in designs(root, user, dlcs) if d['key'] == key]
    if (len(found) != 1 or found[0]['playable'] is False or
            not re.fullmatch(r'[\w. -]{1,120}', key)):
        raise ValueError('Choose one available empire')
    if '-' in key:
        raise ValueError('Stellaris cannot start an empire whose design key contains "-"; rename the design')
    config = settings_text(payload.get('values', {}), payload.get('randomize', {}), dlcs)
    # Keep graphics, audio, language etc. in the per-launch copy.
    original = user / 'settings.txt'
    if original.is_file():
        text = original.read_text(encoding='utf-8-sig')
        omit = {r['storage']['section'] or r['storage']['key'] for r in catalog()['settings']}
        config = ''.join(f'{k}={text[a:b]}\n' for k,a,b in _fields(text,0,len(text)) if k not in omit) + config
    filename = 'ogas_' + launch_id + '.txt'
    with (user / filename).open('x', encoding='utf-8') as out:
        out.write(config)
    return common + ('-quick', '-empire=' + key, '-settings=' + filename)


def launch_binding(service, identity):
    """Reusable only for the same owned launch, country and world generation."""
    launch = service._session_launch
    process = launch['process']
    path = service.launcher.work_dir / f"operator-{process['pid']}-{process['process_creation_time']}.json"
    if path.is_file():
        candidate = json.loads(path.read_text(encoding='utf-8'))
        if (candidate['pid'] == process['pid'] and candidate['start_ticks'] == process['process_creation_time']
                and candidate['build_id'] == 'sha256:' + catalog()['sha256']
                and all(candidate.get(k) == identity.get(k) for k in
                        ('country_id', 'world_identity', 'world_generation'))):
            return path, candidate
    return path, None


def _check_revocation(service, action):
    from .session_policy import SessionWriteDenied
    if action not in {'setup', 'design', 'saves', 'status', 'validate'} and service._autonomy_revocation_reason():
        raise SessionWriteDenied('multiplayer_locked')


def _live(service, action):
    _check_revocation(service, action)
    from .session_policy import native_player
    from iag.stellaris.execution.native_runtime import NativeRuntimeClient
    from iag.stellaris.execution.native_windows import bind_session
    import uuid

    if not service._desktop_native or service.read_only_planning:
        raise ValueError('An owned Windows single-player campaign is required')
    guard = service._require_own_runtime()
    service.gate.observe_native_guard(guard)
    live = native_player(guard, service.bridge.player_country_id()) and service.gate._native_authority()
    if not live and not (action in ('saves', 'load') and guard.get('installed') is True
                         and guard.get('sticky_locked') is False and guard.get('write_allowed') is False
                         and guard.get('session_server_type', 'unknown') == 'unknown'):
        raise ValueError('Single-player control unavailable')
    launch = service._session_launch
    pipe = launch['pipe']
    client = NativeRuntimeClient(pipe)
    process = launch['process']
    if launch['preflight']['edition_selection']['game_sha256'] != catalog()['sha256']:
        raise ValueError('Game build changed')
    if not live:
        # A menu epoch grants only a local load. Never bind a country or
        # change the application's hold while outside a campaign.
        current = client.inspect_campaign_identity()
        epoch = current.get('main_menu_epoch')
        if (type(epoch) is not int or epoch <= 0 or current.get('state') != 'not_in_campaign'
                or current.get('in_campaign') is not False or current.get('game_started') is not False
                or current.get('process_id') != process['pid']
                or current.get('process_start_ticks') != process['process_creation_time']):
            raise ValueError('Single-player main menu unavailable')
        return pipe, {'main_menu_epoch': epoch}
    # Manual first-day controls require live native authority.
    identity = client.session_identity(request_id='session-' + uuid.uuid4().hex)
    if identity['country_id'] != guard['live_player_country_id'] or identity['process_id'] != process['pid']:
        raise ValueError('Player changed')
    if action == 'saves':
        return pipe, None
    session = service._windows_native_session
    if session and all(identity.get(k) == session.get(k) for k in ('country_id','world_identity','world_generation')):
        context = service.automatic_turn.context(session['country_id'], operator=True, read_only=action in {'status', 'validate'})
        if not context:
            raise ValueError('Session ownership changed')
        return context
    # A first-day save precedes campaign selection. This local grant never selects
    # a managed actor or enables an application. Normal binding can adopt it later.
    path, session = launch_binding(service, identity)
    if session is None:
        if not identity['paused']:
            raise ValueError('Pause once in game to bind this campaign')
        path.parent.mkdir(parents=True, exist_ok=True)
        session = bind_session(client, country_id=identity['country_id'], start_ticks=process['process_creation_time'],
                               game_root=service.launch_paths().game_exe.parent, path=path,
                               expected_pid=process['pid'], expected_build_id='sha256:' + catalog()['sha256'])
    return pipe, session


def _publish(user, response, name):
    import zipfile
    import shutil
    path = check_save(user, response['path'].replace('\\', '/'))
    source = user / path
    if source.name != response['name'] + '.sav':
        raise ValueError('Save path mismatch')
    with zipfile.ZipFile(source) as z:
        if z.testzip() is not None:
            raise ValueError('Unreadable save')
    target = source.with_name(name + '.sav')
    # Exclusive publication. Leave the unique engine save intact if the name was taken.
    with source.open('rb') as src, target.open('xb') as out:
        shutil.copyfileobj(src, out)
    return {**response, 'name': name, 'path': target.relative_to(user).as_posix()}


def _stop_after_advance(client, selector, fields, request_id):
    """Stop the same clock once. Never submit the advance a second time."""
    try:
        state = client.pause_control_status(request_id=request_id + '_check', **selector)
        if state.get('paused') is True:
            return 'paused'
        pause = client._request(request_id=request_id + '_stop', action='session_pause',
                                country_id=selector['country_id'],
                                target_fields=(*fields, 'allow_session_pause', '0', '0'))
        if pause.outcome == 'confirmed' and json.loads(pause.target_echo).get('paused') is True:
            return 'paused'
    except (OSError, RuntimeError, ValueError):
        pass
    return 'unconfirmed'


def _advance_result(client, selector, fields, request_id, target, response):
    # A terminal pause can outlive the pipe waiter. Inspect the same ticket once.
    if response.outcome == 'pending':
        latest = client.reconcile_request(request_id=request_id, action='session_run_until',
                                          country_id=selector['country_id'])
        if latest is not None:
            response = latest
    result = dict(request_id=request_id, outcome=str(response.outcome), detail=response.detail)
    try:
        payload = json.loads(response.target_echo or '{}')
    except (ValueError, TypeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    result['result'] = payload
    if response.outcome == 'rejected':
        return result
    status = payload.get('stop_status') or response.detail
    missed = (payload.get('target_overshot') is True or status == 'run_until_target_overshot'
              or (payload.get('game_date') or '') > target)
    if missed:
        result['detail'] = 'run_until_target_overshot'
    paused = payload.get('paused') is True
    if response.outcome == 'confirmed' and paused and not missed:
        return result
    result['outcome'] = 'pending'
    if paused:
        result['emergency_pause'] = 'paused'
    elif (payload.get('terminal_pause_posted') or payload.get('authorization_expired')
          or status in {'run_until_multiplayer_locked', 'run_until_pause_locked',
                        'run_until_authorization_expired', 'clock_session_changed_no_retry'}):
        # Never duplicate an already posted stop, or act with a lost admission.
        result['emergency_pause'] = 'unconfirmed'
    else:
        result['emergency_pause'] = _stop_after_advance(client, selector, fields, request_id)
    return result


def operate(client, session, user, body, request_id):
    action = body['action']
    menu = 'main_menu_epoch' in session
    if menu:
        if action != 'load':
            raise ValueError('Only load is available from the main menu')
        country, fields = 0, (str(session['main_menu_epoch']),)
    else:
        country = session['country_id']
        selector = {k: session[k] for k in ('country_id', 'world_identity', 'instance_id', 'token')}
    if action == 'status':
        return client.pause_control_status(request_id=request_id, **selector)
    op = 'session_' + action
    if action == 'validate':
        if not re.fullmatch(r'[\w. -]{1,120}', body['key']) or not body['key'].isascii():
            raise ValueError('Invalid design key')
        args = (body['key'],)
    elif action == 'load':
        args = (_load_path(user, body['path']),)
    elif action == 'save':
        name = body['name']
        if not re.fullmatch(r'[\w -]{1,64}', name) or name.strip() != name or Path(name).is_reserved():
            raise ValueError('Invalid save name')
        if any(Path(path).stem.casefold() == name.casefold() for path in list_saves(user)):
            raise ValueError('Save name already exists')
        args = ('confirm',)
    elif action == 'menu':
        args = ('confirm',)
    elif action == 'run_until':
        match = re.fullmatch(r'(\d{4})\.(\d\d)\.(\d\d)', body['date'])
        if not match:
            raise ValueError('YYYY.MM.DD')
        y, m, d = map(int, match.groups())
        secs = body['seconds']
        if not (1 <= m <= 12 and 1 <= d <= 30 and type(secs) is int and 1 <= secs <= 40):
            raise ValueError('Invalid date or timeout')
        args = (str(y*360 + (m-1)*30 + d-1), str(secs))
    elif action == 'speed':
        speed = body['speed']
        if type(speed) is not int or not 0 <= speed <= 4:
            raise ValueError('Invalid speed')
        args = (str(speed), '0')
    elif action in ('pause', 'resume'):
        args = ('0', '0')
    else:
        raise ValueError('Unknown session action')
    if not menu:
        fields = client._session_fields(**selector)
    try:
        response = client._request(request_id=request_id, action='session_menu_load' if menu else op,
                                   country_id=country, target_fields=(*fields, 'allow_' + op, *args))
    except (OSError, RuntimeError, ValueError) as error:
        if action != 'run_until':
            raise
        return dict(request_id=request_id, outcome='pending', detail=str(error),
                    emergency_pause=_stop_after_advance(client, selector, fields, request_id))
    if action == 'menu' and response.outcome == 'pending':
        observed = client.reconcile_request(request_id=request_id, action='session_menu',
                                            country_id=country)
        if observed is not None:
            response = observed
    if action == 'run_until':
        return _advance_result(client, selector, fields, request_id, body['date'], response)
    result = dict(outcome=str(response.outcome), detail=response.detail, request_id=request_id)
    if action == 'menu' and response.target_echo:
        payload = json.loads(response.target_echo)
        if payload.get('state') in {'main_menu', 'not_executed', 'pending'}:
            return {**result, 'result': payload}
    if response.outcome == 'confirmed':
        payload = json.loads(response.target_echo)
        if action == 'save':
            if payload['name'] != 'ogas_' + request_id:
                raise ValueError('Unexpected save receipt')
            payload = _publish(user, payload, name)
        result['result'] = payload
    return result


def _menu_transition(client, session, result):
    """r31 confirms the void engine call, not the transition. Observe; never repost."""
    import time

    deadline = time.monotonic() + 1.5
    while True:
        try:
            identity = client.inspect_campaign_identity()
        except (OSError, RuntimeError, ValueError):
            break
        if (identity.get('process_id'), identity.get('process_start_ticks')) != (session['pid'], session['start_ticks']):
            break
        if (identity.get('state') == 'not_in_campaign' and identity.get('in_campaign') is False
                and identity.get('game_started') is False):
            state = 'atMenu' if identity.get('main_menu_epoch') else 'leftCampaign'
            return dict(result, outcome='confirmed', detail='session_left_campaign', result={'state': state})
        if time.monotonic() >= deadline:
            if identity.get('state') == 'in_campaign' and identity.get('in_campaign') is True:
                return dict(result, outcome='rejected', detail='session_menu_blocked', result={'state': 'in_campaign'})
            break
        time.sleep(0.15)
    return dict(result, outcome='pending', detail='session_menu_unconfirmed', result={})


def _record_result(service, user, body, result):
    # Record the native outcome before refreshing so a read failure cannot replay a load.
    service.store.put('single_player', body['id'], result)
    if body['action'] == 'load' and result.get('outcome') == 'confirmed':
        service.follow_loaded_save(user / body['path'])
    elif body['action'] == 'save' and result.get('outcome') == 'confirmed':
        service.confirm_save(user / result['result']['path'])


def _launch_single(service, paths, selected, user, body):
    import time
    from iag.stellaris.execution.native_runtime import NativeRuntimeClient

    _check_revocation(service, body["action"])
    launch = service._run_launch(paths, selected, False, (), single=(user, body))
    if body['action'] != 'load' or launch['status'] != 'launched':
        return launch

    # Clausewitz splits -quick at a hyphen, including a negative campaign
    # suffix, and can silently load the latest file. Use the exact menu path.
    process = launch['process']
    client = NativeRuntimeClient(launch['pipe'], timeout_seconds=60)
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        state = client.inspect_campaign_identity()
        if (state['process_id'] != process['pid'] or state['process_start_ticks'] != process['process_creation_time']
                or state['in_campaign'] or (service._session_launch or {}).get('process') != process):
            raise ValueError('Game changed before loading the selected save')
        if state.get('main_menu_epoch'):
            pipe, session = _live(service, 'load')
            if pipe != launch['pipe'] or session.get('main_menu_epoch') != state['main_menu_epoch']:
                raise ValueError('Main menu changed before loading the selected save')
            result = operate(client, session, user, body, 'session_' + body['id'])
            _record_result(service, user, body, result)
            return {**launch, **result}
        if client.inspect_multiplayer_guard().get('sticky_locked') is not False:
            raise ValueError('Single-player control unavailable')
        time.sleep(0.5)
    raise TimeoutError('Main menu unavailable. No save was requested.')


def dispatch(service, body):
    from .launch import configured_games
    from iag.stellaris.execution.native_runtime import NativeRuntimeClient

    action = body.get('action')
    if action not in ('setup', 'design', 'create', 'edit', 'delete', 'new', 'saves', 'load',
                      'menu', 'save', 'validate', 'pause', 'resume', 'status', 'speed', 'run_until',
                      'catalog', 'design_check', *CONFIG_ACTIONS) or body.get('authorize') != action:
        raise ValueError('Explicit single-action authorization required')
    if action in {'load', 'menu', 'delete', 'edit', 'new'} and body.get('confirm') is not True:
        raise ValueError('Confirm the operation first')
    _check_revocation(service, action)
    if service.read_only_planning and action not in {'setup', 'design', 'saves', 'status', 'catalog', 'design_check',
                                                      *CONFIG_ACTIONS}:
        raise ValueError('Read-only planning')
    user = service._mod_environment().user_dir
    paths = service.launch_paths()
    root = paths.game_exe.parent
    launcher = service.launcher
    if action in CONFIG_ACTIONS:
        dlcs = active_dlc(root, user)
        return {'configs': saved_configs(service)} if action == 'configs' else change_configs(service, body, dlcs)
    if action in {'catalog', 'design_check'}:
        # Reading the game's lists and checking a draft never touch a file, so the game may be running.
        from . import empire_catalog
        dlcs = active_dlc(root, user)
        if action == 'catalog':
            return empire_catalog.catalog(root, dlcs, _game_names(service, root, body.get('locale')))
        _, script, report = structured_design(service, root, dlcs, list(designs(root, user, dlcs)), body)
        return {**report, 'script': script}
    with launcher._lock:
        running = bool(configured_games(launcher.host.processes(), paths.game_exe))
        if action in {'setup', 'design', 'create', 'edit', 'delete', 'new'}:
            if running and action not in {'setup', 'design'}:
                raise ValueError('Close the game before changing setup')
            dlcs = active_dlc(root, user)
            items = list(designs(root, user, dlcs))
            if action == 'setup':
                from .game_names import game_names, name_sources
                names = game_names(name_sources(root.resolve(), service.settings(), ()), body.get('locale'))
                for item in items:
                    if not item['custom']:
                        name = next((x['script'].strip('"') for x in item['fields'] if x['name'] == 'name'), '')
                        label = names.get(name)
                        if label:
                            item['label'] = label
                    else:
                        from iag.stellaris.state.saved_names import name_projection, saved_object_name
                        text = next((x['script'] for x in item['fields'] if x['name'] == 'name'), '')
                        shown = saved_object_name('name=' + text) if text.startswith('{') else None
                        item['label'] = (name_projection(shown, names, '')['name'] if shown else '') or item['key']
                    item['owned'] = item['custom'] and bool(re.fullmatch(r'ogas_[a-z0-9_]{1,48}', item['key']))
                return dict(settings=catalog()['settings'], dlcs=sorted(dlcs), running=running,
                            configs=saved_configs(service),
                            empires=[{k: v for k, v in d.items() if k not in ('fields', 'script')} for d in items])
            if action == 'design':
                from . import empire_catalog
                item, = [d for d in items if d['key'] == body['key']]
                draft = empire_catalog.read_design(item['script'], _game_names(service, root, body.get('locale')))
                return {**item, 'draft': draft, 'check': empire_catalog.check(root, dlcs, draft, draft)}
        if action == 'saves':
            session = _live(service, action)[1] if running else None
            return {'saves': list_saves(user), 'running': running,
                    'main_menu': 'main_menu_epoch' in (session or {})}
        ident = body.get('id', '')
        if not isinstance(ident, str) or not re.fullmatch('[a-f0-9]{32}', ident):
            raise ValueError('A unique request ID is required')
        if running:
            pipe, session = _live(service, action)
        elif action not in {'new', 'load', 'create', 'edit', 'delete'}:
            raise ValueError('No running campaign')
        if action == 'status':
            return operate(NativeRuntimeClient(pipe), session, user, body, 'session_' + ident)
        if service.store.get('single_player', ident):
            raise ValueError('Request already recorded. Check its outcome before continuing.')
        service.store.put('single_player', ident, {'action': action, 'state': 'submitted'})
        if action in {'create', 'edit', 'delete'}:
            key, script = body.get('key'), body.get('script', '')
            if action != 'delete' and 'draft' in body:
                # The visual editor: fields in, validated script out. Refuse what the game's rules refuse.
                _, script, report = structured_design(service, root, dlcs, items, body)
                if report['problems']:
                    raise ValueError('Empire design is not valid yet: ' + ', '.join(
                        sorted({p['field'] + ':' + p['code'] for p in report['problems']})))
                key = key or _new_key(body['draft'].get('name'), items)
            return edit_design(user, launcher.work_dir / 'designs', action, key, script, items)
    if not running:
        if action == 'new':
            remember_launch(service, body, active_dlc(root, user))
        selected = service.playsets.store.current_playset_id
        if selected is None:
            vanilla = '原版' if body.get('locale') == 'zh-CN' else 'Vanilla'
            selected = service.playsets.create(dict(name=vanilla, mods=[], make_current=True))['playset_id']
        return {'job': service.queue_job('launch_game', None,
                lambda: _launch_single(service, paths, selected, user, body))}
    result = operate(NativeRuntimeClient(pipe, timeout_seconds=60), session, user, body, 'session_' + ident)
    if action == 'menu' and result.get('result', {}).get('state') == 'queued':
        result = _menu_transition(NativeRuntimeClient(pipe, timeout_seconds=1), session, result)
    _record_result(service, user, body, result)
    return result
