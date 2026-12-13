"""W13-02: storage failures, process restart and shared-instance concurrency."""
import copy
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Barrier, Event, Lock

import pytest

from iag.finance import minimal_market as market


@pytest.fixture
def rig(tmp_path):
    before = market.Checkpoint('journal-offline', 0, 1, 0, 1, Decimal(100),
        {1: 0, 2: 0, 3: 0}, {1: 10, 2: 20, 3: 30}, treasury=1000,
        system_enabled=True, trading_enabled=True)
    context = market.Context(authorized=True, campaign=before.campaign, country=0)
    call = market.order_call(before, context, 1, 'buy', 1, 10, 1)
    after = replace(before, sequence=1, cash=Decimal(90),
                    positions={1: 1, 2: 0, 3: 0}, treasury=1010)
    return market.Journal(tmp_path / 'store' / 'journal.json'), before, call, after


def operation(rig, name):
    journal, before, call, after = rig
    if name != 'prepare':
        journal.prepare('order', before, call)
    if name == 'rewind':
        journal.confirm('order', after, 'a' * 64)
    return {
        'prepare': lambda: journal.prepare('order', before, call),
        'confirm': lambda: journal.confirm('order', after, 'a' * 64),
        'mark_unknown': lambda: journal.mark_unknown('order'),
        'rewind': lambda: journal.rewind(before),
    }[name]


def view(journal):
    return journal.get('order'), journal.active()


def inject(monkeypatch, stage):
    def fail(*args, **kwargs):
        raise OSError('injected ' + stage)
    if stage == 'mkdir':
        monkeypatch.setattr(Path, 'mkdir', fail)
    elif stage == 'mkstemp':
        monkeypatch.setattr(market.tempfile, 'mkstemp', fail)
    elif stage == 'write':
        monkeypatch.setattr(market.json, 'dump', fail)
    elif stage == 'partial_write':
        def partial(data, handle, **kwargs):
            handle.write('{"version":1,"active":')
            handle.flush()
            fail()
        monkeypatch.setattr(market.json, 'dump', partial)
    elif stage == 'fsync':
        monkeypatch.setattr(market.os, 'fsync', fail)
    elif stage == 'replace':
        monkeypatch.setattr(market.os, 'replace', fail)
    else:
        raise AssertionError(stage)


@pytest.mark.parametrize('name', ['prepare', 'confirm', 'mark_unknown', 'rewind'])
@pytest.mark.parametrize('stage', ['mkdir', 'mkstemp', 'write', 'partial_write', 'fsync', 'replace'])
def test_failed_write_keeps_committed_view_and_retry_really_persists(rig, monkeypatch, name, stage):
    journal, before, call, after = rig
    invoke = operation(rig, name)
    prior = copy.deepcopy(view(journal))
    disk = journal.path.read_bytes() if journal.path.exists() else None
    with monkeypatch.context() as fault:
        inject(fault, stage)
        for _ in range(2):
            with pytest.raises(OSError, match='injected ' + stage):
                invoke()
            assert view(journal) == prior
            assert (journal.path.read_bytes() if journal.path.exists() else None) == disk
            assert view(market.Journal(journal.path)) == prior
    assert not list(journal.path.parent.glob('*.tmp'))
    result = invoke()
    assert view(market.Journal(journal.path)) == view(journal)
    if name == 'rewind':
        assert result.branch == before.branch + 1  # failed rewinds consume no branch
    else:
        assert result['status'] == {'prepare': 'prepared', 'confirm': 'confirmed_by_save',
                                    'mark_unknown': 'unknown'}[name]


@pytest.mark.parametrize('name', ['prepare', 'confirm'])
def test_process_exit_during_partial_temp_write_leaves_committed_file_readable(rig, name):
    journal, before, call, after = rig
    if name == 'confirm':
        journal.prepare('order', before, call)
    prior, disk = view(journal), journal.path.read_bytes() if journal.path.exists() else None
    program = '''
from dataclasses import replace
from decimal import Decimal
import os,sys
from iag.finance import minimal_market as m
b=m.Checkpoint('journal-offline',0,1,0,1,Decimal(100),{1:0,2:0,3:0},{1:10,2:20,3:30},treasury=1000,system_enabled=True,trading_enabled=True)
c=m.order_call(b,m.Context(authorized=True,campaign=b.campaign,country=0),1,'buy',1,10,1)
a=replace(b,sequence=1,cash=Decimal(90),positions={1:1,2:0,3:0},treasury=1010)
def interrupted(data,handle,**kwargs):
    handle.write('{"version":1,"active":')
    handle.flush()
    os._exit(23)
m.json.dump=interrupted
j=m.Journal(sys.argv[1])
j.prepare('order',b,c) if sys.argv[2]=='prepare' else j.confirm('order',a,'a'*64)
'''
    env = dict(os.environ, PYTHONPATH=str(Path(market.__file__).resolve().parents[2]))
    run = subprocess.run([sys.executable, '-B', '-c', program, str(journal.path), name],
        env=env, capture_output=True, text=True, timeout=20,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert run.returncode == 23, run.stderr
    assert (journal.path.read_bytes() if journal.path.exists() else None) == disk
    recovered = market.Journal(journal.path)
    assert view(recovered) == prior
    assert list(journal.path.parent.glob('*.tmp'))  # real interrupted process orphan
    recovered.prepare('order', before, call)
    recovered.confirm('order', after, 'a' * 64)
    assert market.Journal(journal.path).get('order')['status'] == 'confirmed_by_save'


def concurrent(functions):
    barrier = Barrier(len(functions))
    def invoke(fn):
        barrier.wait(timeout=5)
        try:
            return fn()
        except ValueError as error:
            return str(error)
    with ThreadPoolExecutor(max_workers=len(functions)) as pool:
        return list(pool.map(invoke, functions))


@pytest.mark.parametrize('name', ['prepare', 'confirm'])
def test_simultaneous_same_operation_is_one_durable_commit(rig, monkeypatch, name):
    journal, before, call, after = rig
    invoke = operation(rig, name)
    original, attempts, lock = market.os.replace, [], Lock()
    def counted(*args):
        with lock:
            attempts.append(1)
        return original(*args)
    monkeypatch.setattr(market.os, 'replace', counted)
    results = concurrent([invoke] * 8)
    assert all(result == results[0] for result in results)
    assert len(attempts) == 1
    assert view(market.Journal(journal.path)) == view(journal)


def test_competing_orders_keep_exactly_one_pending_record(rig):
    journal, before, call, _ = rig
    results = concurrent([lambda key=key: journal.prepare(key, before, call)
                          for key in ('a', 'b', 'c', 'd', 'e', 'f', 'g', 'h')])
    winners = [row for row in results if isinstance(row, dict)]
    assert len(winners) == 1
    assert [r for r in results if isinstance(r, str)] == ['pending_unknown'] * 7
    disk = json.loads(journal.path.read_text('utf-8'))
    assert set(disk['records']) == {winners[0]['key']}
    assert market.Journal(journal.path).get(winners[0]['key']) == winners[0]


@pytest.mark.parametrize('name', ['prepare', 'confirm'])
def test_failed_writer_then_concurrent_same_key_retry_cannot_get_phantom_success(rig, monkeypatch, name):
    journal, before, call, after = rig
    invoke = operation(rig, name)
    entered, release, attempts = Event(), Event(), []
    original = market.os.replace
    def first_fails(*args):
        attempts.append(1)
        if len(attempts) == 1:
            entered.set()
            assert release.wait(timeout=5)
            raise OSError('injected first writer')
        return original(*args)
    monkeypatch.setattr(market.os, 'replace', first_fails)
    with ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(invoke)
        assert entered.wait(timeout=5)
        second = pool.submit(invoke)
        reader = pool.submit(journal.get, 'order')
        release.set()
        with pytest.raises(OSError, match='first writer'):
            first.result(timeout=5)
        assert second.result(timeout=5)['status'] == ('prepared' if name=='prepare' else 'confirmed_by_save')
        observed = reader.result(timeout=5)
        assert observed is None or observed['status'] in {'prepared', 'confirmed_by_save'}
    assert len(attempts) == 2
    assert view(market.Journal(journal.path)) == view(journal)


def test_concurrent_rewinds_allocate_distinct_persisted_branches(rig):
    journal, before, _, _ = rig
    invoke = operation(rig, 'rewind')
    results = concurrent([invoke] * 8)
    assert sorted(r.branch for r in results) == list(range(before.branch+1, before.branch+9))
    assert journal.active().branch == before.branch + 8
    assert market.Journal(journal.path).active() == journal.active()


def test_unknown_and_confirm_race_ends_at_save_confirmed(rig):
    journal, _, _, after = rig
    operation(rig, 'confirm')
    results = concurrent([lambda: journal.mark_unknown('order'),
                          lambda: journal.confirm('order', after, 'a' * 64)])
    assert any(isinstance(r, dict) and r['status']=='confirmed_by_save' for r in results)
    assert journal.get('order')['status'] == 'confirmed_by_save'
    assert view(market.Journal(journal.path)) == view(journal)
