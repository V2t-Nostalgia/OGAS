import hashlib
import struct
from unittest.mock import patch

import pytest

from .native_object_profiles import emit_profile_header, recover_object_profiles


class Image:
    data = b'exact image'
    build_id = 'build'
    symbols = [dict(raw='_ZN6CFleet12WriteMembersER7CWriter', type='STT_FUNC', rva=100, size=40),
               dict(raw='_ZTV6CFleet', type='STT_OBJECT', rva=200, size=32)]
    def name(self, symbol):
        return 'vtable for CFleet' if symbol['rva'] == 200 else 'CFleet::WriteMembers(CWriter&)'

    def read(self, rva, size):
        return (bytes(range(40)) if rva == 100 else struct.pack('<qQQQ', 0, 300, 400, 500))[:size]


def sdk():
    return dict(build_id='build', sha256=hashlib.sha256(Image.data).hexdigest(), platform='linux-x86_64',
                object_databases=[dict(**{'class':'CFleet'}, database_rva=600, null_rva=700, id_offset=8)])


def recover(image=None, metadata=None, classes=('CFleet',)):
    with patch('sdk_recovery.native_object_profiles.catalog_fingerprint', return_value='a'*64):
        return recover_object_profiles(image or Image(), metadata or sdk(), classes)


def test_profile_retains_exact_symbols_and_database_but_not_live_qualification():
    row = recover()['profiles'][0]
    assert row['static_profile_complete'] and not row['production_qualified']
    assert row['vtable']['address_point'] == 216
    assert row['writer']['prefix_hex'] == bytes(range(32)).hex()
    assert row['database'] == sdk()['object_databases'][0]


def test_global_manager_without_typed_database_is_not_a_fake_reference():
    result = recover(classes=('CFleet', 'CSlaveMarketManager'))
    assert result['profiles'][0]['static_profile_complete']
    manager = result['profiles'][1]
    assert not manager['static_profile_complete'] and 'database' not in manager
    assert 'typed_generation_database_missing_or_ambiguous' in manager['gaps']


@pytest.mark.parametrize('field,value', [('build_id','other'), ('sha256','0'*64), ('platform','windows-x86_64')])
def test_profile_refuses_mismatched_binary_or_sdk(field, value):
    with pytest.raises(ValueError, match='identity'):
        recover(metadata=sdk() | {field:value})


def test_duplicate_database_and_nonprimary_vtable_do_not_silently_select_first():
    metadata = sdk()
    metadata['object_databases'] *= 2
    image = Image()
    image.read = lambda rva, size: bytes(range(40))[:size] if rva == 100 else struct.pack('<qQQQ', -16, 300, 400, 500)
    row = recover(image, metadata)['profiles'][0]
    assert not row['static_profile_complete']
    assert set(row['gaps']) == {'typed_generation_database_missing_or_ambiguous', 'primary_itanium_address_point_unproven'}


def test_ambiguous_writer_and_truncated_bytes_remain_gaps():
    image = Image()
    image.symbols = [*image.symbols, dict(raw='_ZN6CFleet12WriteMembersE_duplicate', type='STT_FUNC', rva=101, size=40)]
    assert 'unique_non_thunk_writer_missing' in recover(image)['profiles'][0]['gaps']
    image.symbols = Image.symbols
    image.read = lambda *_: b'\0'
    assert 'writer_instruction_bytes_incomplete' in recover(image)['profiles'][0]['gaps']


@pytest.mark.parametrize('classes', [(), ('CFleet','CFleet'), ('fleet',), ('C<Unknown>',), tuple('C'+str(i) for i in range(65))])
def test_profile_scope_is_bounded_and_not_an_arbitrary_function_entry(classes):
    with pytest.raises(ValueError, match='bounded'):
        recover(classes=classes)


def test_header_only_compiles_exact_profiles_with_explicit_ceilings():
    report = recover(classes=('CFleet', 'CSlaveMarketManager'))
    report['build_id'] = 'b'*40
    header = emit_profile_header(report, {'CFleet':1048576})
    assert '"CFleet", 216U, 100U' in header
    assert 'CSlaveMarketManager' not in header
    for ceilings in ({}, {'CFleet':0}, {'CFleet':True}, {'CFleet':16*1024*1024+1}, {'CFleet':1,'Unknown':1}):
        with pytest.raises(ValueError, match='ceiling'):
            emit_profile_header(report, ceilings)
