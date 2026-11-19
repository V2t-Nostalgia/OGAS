"""Erased template bodies need unique labels as well as exact fingerprints."""
import copy
import struct
from types import SimpleNamespace

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
import pytest

from sdk_recovery.labelled_writers import labelled_calls, recover_labelled_writers


def code(base, target, token=17616, *, jump=False):
    return b'\xbe' + struct.pack('<I', token) + (b'\xe9' if jump else b'\xe8') + struct.pack('<i', target - base - 10) + b'\xc3'


def instructions(body, base):
    decoder = Cs(CS_ARCH_X86, CS_MODE_64)
    decoder.detail = True
    return list(decoder.disasm(body, base))


def setup(old_code=None, new_code=None):
    root = {'raw': 'writer', 'rva': 0x1000, 'size': 11}
    target = {'raw': 'writer', 'rva': 0x2000, 'source_rva': 0x1000, 'size': 11}
    helper = {'raw': 'district_helper', 'rva': 0x3000, 'size': 1}
    names = {'writer': 'CColony::WriteMembers(CWriter&)',
             'district_helper': 'void CWriter::WriteUniformWithSpace<TPdxRef<CDistrict>>(int, TPdxRef<CDistrict> const*, int)'}
    old = SimpleNamespace(by_address={0x1000: root, 0x3000: helper},
        name=lambda s: names[s['raw']],
        instructions=lambda s: instructions(old_code or code(0x1000, 0x3000), 0x1000),
        read=lambda rva, size: b'\xc3' * size)
    new = SimpleNamespace(by_address={0x2000: target},
        instructions=lambda s: instructions(new_code or code(0x2000, 0x4000), 0x2000),
        read=lambda rva, size: b'\xc3' * size)
    fingerprint = {'complete_disassembly': True, 'hash': 'h', 'size': 1, 'refs': []}
    return old, new, {0x3000: fingerprint}, {0x4000: copy.deepcopy(fingerprint)}, [target]


def test_exact_body_and_label_recovers_typed_identity_without_mutating_inputs():
    args = setup()
    before = copy.deepcopy(args[4])
    added, rejected = recover_labelled_writers(*args)
    assert not rejected and len(added) == 1
    assert added[0]['rva'] == 0x4000
    assert added[0]['raw'] == 'district_helper'
    witness = added[0]['evidence']['witnesses'][0]
    assert witness['token'] == 17616 and witness['source_caller_rva'] == 0x1000
    assert witness['source_sha256'] and witness['target_sha256']
    assert args[4] == before


@pytest.mark.parametrize('change', ['token', 'hash', 'incomplete', 'missing_source', 'known'])
def test_missing_or_conflicting_evidence_cannot_name_a_helper(change):
    args = setup(new_code=code(0x2000, 0x4000, 17617) if change == 'token' else None)
    if change == 'hash':
        args[3][0x4000]['hash'] = 'different'
    if change == 'incomplete':
        args[3][0x4000]['complete_disassembly'] = False
    if change == 'missing_source':
        args[2].clear()
    if change == 'known':
        args[4].append({'raw': 'district_helper', 'rva': 0x4000})
    assert recover_labelled_writers(*args) == ([], [])


def test_same_hash_two_target_calls_are_ambiguous():
    args = setup(new_code=code(0x2000, 0x4000)[:-1] + code(0x200a, 0x5000))
    args[3][0x5000] = copy.deepcopy(args[3][0x4000])
    assert recover_labelled_writers(*args) == ([], [])


def test_existing_other_identity_is_not_overwritten():
    args = setup()
    args[1].by_address[0x4000] = {'raw': 'another_type'}
    added, rejected = recover_labelled_writers(*args)
    assert not added and rejected[0]['reason'] == 'existing_target_identity'


def test_inconsistent_fingerprint_metadata_fails_fast():
    args = setup()
    args[3][0x4000]['size'] = 2
    with pytest.raises(ValueError, match='inconsistent function structure'):
        recover_labelled_writers(*args)


def test_tail_call_preserves_label_but_internal_join_does_not():
    assert labelled_calls(instructions(code(0x1000, 0x3000, jump=True), 0x1000))[0]['token'] == 17616
    # A conditional edge bypasses the assignment and joins at the call.
    body = b'\x74\x05' + code(0x1002, 0x3000)
    assert labelled_calls(instructions(body, 0x1000)) == []


def test_intervening_call_or_register_write_clears_label():
    first = code(0x1000, 0x3000)[:-1]
    second = b'\xe8' + struct.pack('<i', 0x4000 - 0x100a - 5) + b'\xc3'
    assert len(labelled_calls(instructions(first + second, 0x1000))) == 1
    body = b'\xbe\xd0\x44\x00\x00\x31\xf6' + second
    assert labelled_calls(instructions(body, 0x1000)) == []
