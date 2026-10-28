import hashlib
import struct
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from capstone import CS_ARCH_X86, CS_MODE_64, Cs

from .relation_schema import (
    _local_constructor_vptr,
    _wrapper_installations,
    recover_relation_schema,
)


def fixture(*, middle=b'', bypass=False, loaded=False, writer='CWriter::Write(int, CPersistent const&)'):
    decoder = Cs(CS_ARCH_X86, CS_MODE_64)
    decoder.detail = True
    constructor = bytes.fromhex('488d05') + struct.pack('<i', 0x5010 - 0x2007)
    constructor += bytes.fromhex('4889074889770848897710c3')
    code = bytearray(bytes.fromhex('53488d5c2408'))
    code.extend(bytes.fromhex('488b3b' if loaded else '4889df'))
    if bypass:
        code.extend(bytes.fromhex('85c07405'))

    def call(target):
        address = 0x1000 + len(code)
        code.extend(b'\xe8' + struct.pack('<i', target - address - 5))
        return address

    constructor_call = call(0x2000)
    code.extend(middle)
    if not writer.startswith('CWriter::Write(int,'):
        code.extend(bytes.fromhex('4889de'))
    else:
        code.extend(bytes.fromhex('4889dabe3a330000'))
    writer_call = call(0x3000)
    code.extend(bytes.fromhex('5bc3'))
    child = bytes.fromhex('be9a330000') + b'\xe9' + struct.pack('<i', 0x6000 - 0x400a)
    data = {0x1000: bytes(code), 0x2000: constructor, 0x4000: child,
            0x5010: struct.pack('<QQQQ', 0, 0, 0x3010, 0x4000)}
    names = {0x1000: 'CCountry::WriteMembers(CWriter&)', 0x2000: 'Wrapper::{ctor}(CData&)',
             0x3000: writer, 0x3010: 'CPersistent::Write(CWriter&)',
             0x4000: 'Wrapper::WriteMembers(CWriter&)', 0x5000: 'vtable for Wrapper',
             0x6000: 'void CWriter::WriteUniformWithSpace<TPdxRef<CSector>>(int, TPdxRef<CSector> const*, int)'}
    symbols = [{'rva': at, 'size': len(data[at]), 'type': 'STT_FUNC',
                'raw': 'WriteMembersE' + str(at) if at in (0x1000, 0x4000) else str(at)}
               for at in (0x1000, 0x2000, 0x4000)]
    symbols.append({'rva': 0x5000, 'size': 48, 'type': 'STT_OBJECT', 'raw': '_ZTVWrapper'})
    image = SimpleNamespace(
        symbols=symbols, by_address={s['rva']: s for s in symbols}, build_id='fixture', data=b'fixture',
        name=lambda s: names.get(s['rva'], ''), target_name=lambda at: names.get(at, ''),
        read=lambda at, size: data[at][:size],
        instructions=lambda s: list(decoder.disasm(data[s['rva']], s['rva'])),
    )
    return image, data, names, constructor_call, writer_call


@pytest.mark.parametrize('writer', [
    'CWriter::Write(int, CPersistent const&)', 'CWriter::Write(int, CPersistent&)',
    'CWriter::Write(CPersistent const&)', 'CWriter::Write(CPersistent&)',
])
def test_native_constructor_dispatch_is_bound_to_local_receiver_and_cfg(writer):
    image, data, _, constructor_call, writer_call = fixture(writer=writer)
    proof = _wrapper_installations(image, image.instructions(image.by_address[0x1000]))[writer_call]
    assert proof['policy'] == 'all_reaching_cfg_paths_same_constructed_local_vptr'
    assert proof['vptr_rva'] == 0x5010
    assert proof['constructor']['call_rva'] == constructor_call
    assert proof['constructor']['constructor_sha256'] == hashlib.sha256(data[0x2000]).hexdigest()


def test_nested_constructed_serializer_retains_native_empty_list_evidence():
    image, data, names, _, _ = fixture()
    sdk = {'build_id': image.build_id, 'sha256': hashlib.sha256(image.data).hexdigest(), 'commands': []}
    writer = bytes.fromhex('85c97e05e8') + struct.pack('<i', 0x7000 - 0x6009) + b'\xc3'
    data[0x6000] = writer
    image.by_address[0x6000] = {'rva': 0x6000, 'size': len(writer)}
    names[0x7000] = 'CWriter::WriteLabel(int)'
    with (patch(__package__ + '.relation_schema.fleet_ship_witnesses', return_value=((), ())),
          patch(__package__ + '.emit_ogas.catalog_fingerprint', return_value='sdk')):
        report = recover_relation_schema(image, sdk)
    edge, = [e for e in report['entries'] if e['element_class'] == 'CSector']
    assert edge['token_path'] == [0x333a, 0x339a]
    assert edge['omission']['policy'] == 'unconditional_native_list_omits_nonpositive_count'
    assert edge['omission']['caller_rva'] == 0x4000
    assert edge['parent_calls'][0]['unconditional_call']['dominates_returns'] is True


@pytest.mark.parametrize('options', [
    {'bypass': True}, {'loaded': True}, {'middle': bytes.fromhex('c60300')},
    {'middle': bytes.fromhex('48832300')},  # Unknown modifying store, not just MOV.
    {'middle': bytes.fromhex('e800000000')},  # Another call invalidates escaped contents.
])
def test_no_dispatch_when_construction_or_preservation_is_not_proven(options):
    image, _, _, _, writer_call = fixture(**options)
    assert writer_call not in _wrapper_installations(image, image.instructions(image.by_address[0x1000]))


@pytest.mark.parametrize('body', [
    '85c0740b488d0503300000488907c3',  # Conditional construction.
    '488d0509300000488907c60700c3',  # Later partial-width vptr overwrite.
    '488d0509300000488907e800000000c3',  # Unknown call.
    '488d0509300000488907488906c3',  # Store through another pointer.
    '488d0509300000488907488b4708c3',  # Unknown load.
    '488d0509300000488907c3ff',  # Undecoded trailing bytes.
])
def test_constructor_qualification_rejects_unknown_flow_aliases_and_partial_writes(body):
    image, data, _, _, _ = fixture()
    data[0x2000] = bytes.fromhex(body)
    image.by_address[0x2000]['size'] = len(data[0x2000])
    assert _local_constructor_vptr(image, 0x2000) is None


def test_ctor_name_or_unrelated_vtable_is_not_enough():
    image, _, names, _, _ = fixture()
    names[0x5000] = 'vtable for Unrelated'
    assert _local_constructor_vptr(image, 0x2000) is None
    names[0x5000] = 'vtable for Wrapper'
    names[0x2000] = 'Wrapper::MaybeInitialize(CData&)'
    assert _local_constructor_vptr(image, 0x2000) is None


def test_base_constructor_alias_has_the_same_exact_instruction_requirements():
    image, data, names, _, writer_call = fixture()
    names[0x2000] = 'Wrapper::{base ctor}(CData&)'
    proof = _wrapper_installations(image, image.instructions(image.by_address[0x1000]))[writer_call]
    assert proof['constructor']['constructor_name'] == names[0x2000]
    # The alias does not waive full-width installation or preservation checks.
    data[0x2000] = data[0x2000].replace(bytes.fromhex('488907'), bytes.fromhex('668907'))
    assert _local_constructor_vptr(image, 0x2000) is None


def test_recovery_follows_constructed_serializer_into_native_typed_collection():
    image, _, _, _, writer_call = fixture()
    sdk = {'build_id': image.build_id, 'sha256': hashlib.sha256(image.data).hexdigest(), 'commands': []}

    def fields(_, symbol, __):
        return {'fields': [{'evidence_rva': writer_call, 'token': 0x333a}] if symbol['rva'] == 0x1000
                else [{'evidence_rva': 0x4005, 'token': 0x339a}]}

    with (patch(__package__ + '.relation_schema.extract_serializer', side_effect=fields),
          patch(__package__ + '.relation_schema.fleet_ship_witnesses', return_value=((), ())),
          patch(__package__ + '.emit_ogas.catalog_fingerprint', return_value='sdk')):
        report = recover_relation_schema(image, sdk)
    edges = [entry for entry in report['entries'] if entry['element_class'] == 'CSector']
    assert len(edges) == 1
    edge = edges[0]
    assert edge['owner_class'] == 'CCountry'
    assert edge['token_path'] == [0x333a, 0x339a]
    assert edge['cardinality'] == 'list'
    assert edge['parent_calls'][0]['dispatch'] == 'native_constructor_local_vtable'
    assert str(0x2000) in report['functions']
    assert report['runtime_graph_complete'] is False
