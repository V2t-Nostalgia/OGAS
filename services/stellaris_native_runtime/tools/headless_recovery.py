"""Exact-save continuation and incident fences for the existing Watch runner.

This projects suppression and search hints, never executable bindings or old
native requests. Original receipts, step journals and failed worlds stay intact.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import ctypes
import hashlib
import json
import os
from pathlib import Path
import time
import struct
import uuid

from headless_watch import read_watch_history
from iag.stellaris.execution.native_process import write_new


def file_sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def select_boundary(output, context, checkpoint, *, confirmed_tick):
    """Choose the newest exact save at/after the last confirmed logical Step."""
    output, checkpoint = Path(output), Path(checkpoint)
    base_record = json.loads((checkpoint/'continuation-save.json').read_text())
    base_history = read_watch_history(checkpoint/'intent-history.json', base_record['sha256'])
    choices = [(checkpoint/'continuation-save.json', base_record)]
    for path in (output/'test-checkpoints').glob('*.json'):
        choices.append((path, json.loads(path.read_text())))
    eligible = []
    for path, row in choices:
        identity = row.get('session_identity', {})
        if identity != {k:context[k] for k in ('pid','start_ticks','world_identity','instance_id')}:
            continue
        if (type(row.get('logical_tick')) is not int or row['logical_tick'] != confirmed_tick
                or type(row.get('post_counter')) is not int or row['post_counter'] < 0):
            continue
        if file_sha(row['path']) != row['sha256']:
            raise RuntimeError('Native continuation save changed; original evidence retained')
        eligible.append((row['logical_tick'], row['post_counter'], row['recorded_ns'], path, row))
    if not eligible:
        raise RuntimeError('No exact native save after the last confirmed Step; no rollback or replay')
    _, _, _, path, saved = max(eligible, key=lambda item:item[:3])
    return saved, base_history, path


def suppress_after_boundary(history, saved, requests, dispatch_intents=()):
    result = deepcopy(history)
    known = set(saved.get('observed_request_ids', ()))
    indexed = {(r['command_name'], r.get('intent_key','')):r for r in result['intents']}
    added = []
    for row in (*requests, *dispatch_intents):
        request_id = row['request_id']
        if row.get('phase') == 'rejected_before_post':
            continue
        key = row['command_name'], row.get('acceptance_intent_key', row.get('intent_key',''))
        phase = 'completed' if request_id in known and row.get('phase') in {'execution_observed','live_verified'} else 'pending'
        item = indexed.setdefault(key, dict(command_name=key[0], intent_key=key[1], phase=phase, request_ids=[]))
        if phase == 'pending':
            item['phase'] = phase
        if request_id not in item['request_ids']:
            item['request_ids'].append(request_id)
            if request_id not in known:
                added.append(dict(request_id=request_id, command_name=key[0], old_phase=row.get('phase'),
                    new_intent_phase='pending', effect_present_in_restored_save_claimed=False))
    result.update(save_sha256=saved['sha256'], next_tick=saved['logical_tick'],
                  intents=sorted(indexed.values(),key=lambda row:(row['command_name'],row['intent_key'])))
    return result, added


def incident_history(root, *, build_id, sdk_fingerprint, require_continuation=True):
    """A previous safety stop is durable, not a window that expires on restart."""
    prior = []
    for path in Path(root).glob('incident-*.json'):
        record = json.loads(path.read_text())
        if (record['build_id'],record['sdk_fingerprint']) != (build_id,sdk_fingerprint):
            raise RuntimeError('Incident history Build/SDK changed; cannot silently clear fences')
        if require_continuation and not record['continuation_allowed']:
            raise RuntimeError('Automatic continuation previously stopped: '+record['stop_reason'])
        prior.append(record)
    return prior


def record_incident(root, *, build_id, sdk_fingerprint, context, diagnostics, failure, now=None):
    """Append-only loss history. Limits survive segments and parent handoffs."""
    now = time.time() if now is None else now
    root = Path(root)
    prior = incident_history(root, build_id=build_id, sdk_fingerprint=sdk_fingerprint,
                             require_continuation=False)
    # Only actual uncertain/native-exception requests establish type fences.
    names = sorted({r['command_name'] for r in diagnostics if r.get('command_name') and
        r.get('classification') not in {'not_started','returned_response_lost','response_written'}})
    repeated = Counter(name for row in prior for name in row['command_names'])
    recent = [row for row in prior if now-86400 <= row['unix_time'] <= now]
    previous_stop = next((row['stop_reason'] for row in prior if not row['continuation_allowed']), None)
    limit = (previous_stop or ('same_type_second_incident' if any(repeated[n] for n in names) else
             'three_engine_losses_in_24_hours' if len(recent) >= 2 else None))
    record = dict(schema='ogas.headless_incident.v1', build_id=build_id, sdk_fingerprint=sdk_fingerprint,
        unix_time=now, command_names=names, diagnostics=diagnostics, failure=failure,
        old_identity={k:context[k] for k in ('pid','start_ticks','world_identity','instance_id')},
        replay_allowed=False, classification='technical_native_incident_not_gameplay_false',
        continuation_allowed=limit is None, stop_reason=limit)
    path = root/('incident-'+uuid.uuid4().hex+'.json')
    write_new(path,record)
    fences = {name:row for row in [*prior,record] for name in row['command_names']}
    return record, fences, path


def sample_owned_stack(identity, directory):
    """The qualified RenderShip incident sampler: registers/raw stack, no writes."""
    pid = identity['pid']
    process, directory = Path('/proc')/str(pid), Path(directory)
    stat = (process/'stat').read_text().rsplit(')',1)[1].split()
    if str(identity['start_ticks']) != stat[19] or int(stat[1]) != os.getpid() or stat[0] not in {'R','S'}:
        raise RuntimeError('Register sampling requires the unchanged running direct child')
    directory.mkdir(mode=0o700)
    maps = (process/'maps').read_text()
    with (directory/'maps.txt').open('x') as stream:
        stream.write(maps)
    regions = []
    for line in maps.splitlines():
        fields = line.split()
        lo, hi = (int(value,16) for value in fields[0].split('-'))
        regions.append((lo, hi, fields[1], int(fields[2],16), fields[-1]))
    libc = ctypes.CDLL(None,use_errno=True)
    libc.ptrace.argtypes = [ctypes.c_uint,ctypes.c_int,ctypes.c_void_p,ctypes.c_void_p]
    libc.ptrace.restype = ctypes.c_long
    if libc.ptrace(16,pid,None,None) == -1:
        raise OSError(ctypes.get_errno(),'Owned-child PTRACE_ATTACH refused; no security changes')
    report = dict(pid=pid,start_ticks=stat[19],process_memory_writes=0,security_settings_changed=False)
    try:
        deadline = time.monotonic()+3
        while time.monotonic() < deadline:
            waited, status = os.waitpid(pid,os.WUNTRACED|os.WNOHANG)
            if waited == pid and os.WIFSTOPPED(status):
                break
            time.sleep(.005)
        else:
            raise TimeoutError('Owned child did not stop for bounded register sample')
        regs = (ctypes.c_ulonglong*27)()
        if libc.ptrace(12,pid,None,ctypes.cast(ctypes.byref(regs),ctypes.c_void_p)) == -1:
            raise OSError(ctypes.get_errno(),'PTRACE_GETREGS failed')
        report['register_words'] = list(regs)
        rip, rsp, rbp = int(regs[16]), int(regs[19]), int(regs[4])
        report['registers'] = dict(rip=hex(rip),rsp=hex(rsp),rbp=hex(rbp))
        region = next((r for r in regions if r[2].startswith('r') and r[0] <= rsp < r[1]),None)
        if region:
            with (process/'mem').open('rb',buffering=0) as stream:
                stream.seek(rsp)
                raw = stream.read(min(16384,region[1]-rsp))
            with (directory/'stack.bin').open('xb') as stream:
                stream.write(raw)
            report['stack_sha256'] = hashlib.sha256(raw).hexdigest()
            report['possible_return_addresses'] = []
            for offset, (address,) in enumerate(struct.iter_unpack('<Q',raw[:len(raw)//8*8])):
                text = next((r for r in regions if 'x' in r[2] and r[0] <= address < r[1]),None)
                if text:
                    report['possible_return_addresses'].append(dict(stack_offset=offset*8,address=address,
                        module=text[4],rva=address-text[0]+text[3]))
            report['interpretation'] = 'Text-address candidates, not an unwound call stack'
    finally:
        report['detached'] = libc.ptrace(17,pid,None,None) == 0
        report['detach_errno'] = 0 if report['detached'] else ctypes.get_errno()
        write_new(directory/'sample.json',report)
        if not report['detached']:
            raise RuntimeError('Owned trace could not detach; no further native calls')
    return report
