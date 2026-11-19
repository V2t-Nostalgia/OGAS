"""Profile rejection tests; real ELF acceptance is recorded separately."""
import struct
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from capstone import CS_ARCH_X86, CS_MODE_64, Cs

from .fleet_relation_profiles import ADDRESSES_454, BLOCKS_454, BUILD_454
from .relation_schema import fleet_ship_witnesses


def fixture():
    functions = (
        (25146256, 2456, '_ZN6CFleet12WriteMembersER7CWriter'),
        (25148736, 3399, '_ZN6CFleet10ReadMemberER7CReaderi'),
        (25217904, 1796, '_ZN6CFleet7AddShipEP5CShip14CSimpleBitMaskI22EAddShipParameterFlagsS3_ENS_11EQuestionerE'),
        (26730752, 62, '_ZNK5CShip8GetFleetEv'),
        (26723856, 2986, '_ZN5CShip12WriteMembersER7CWriter'),
    )
    memory = {}
    symbols = []
    for address, size, raw in functions:
        symbols.append({'rva': address, 'size': size, 'raw': raw})
        memory.update({address+i: 0x90 for i in range(size)})
    for old, value in BLOCKS_454.items():
        memory.update({ADDRESSES_454[old]+i: b for i, b in enumerate(bytes.fromhex(value))})
    # The real serializer is checked independently against both real ELFs.
    call = 26723986
    memory.update({call+i: b for i, b in enumerate(b'\xe8'+struct.pack('<i', 1000-call-5))})
    names = {11347056: 'void CWriter::WriteUniformWithSpace<unsigned int>(int, unsigned int const*, int)',
             11383840: 'CPdxArray<TPdxRef<CShip>, int>::InsertAtEmplace<TPdxRef<CShip>>',
             73466616: 'TPdxRef<CFleet>::_pDatabase', 1000: 'CWriter::Write(int, unsigned int)'}
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    image = SimpleNamespace(build_id=BUILD_454, symbols=symbols,
        by_address={s['rva']: s for s in symbols}, target_name=lambda address: names.get(address, ''),
        name=lambda symbol: symbol['raw'])
    image.read = lambda address, size: bytes(memory[address+i] for i in range(size))
    image.instructions = lambda s: list(md.disasm(image.read(s['rva'], s['size']), s['rva']))
    field = {'evidence_rva': 26723986, 'token': 0x2c56, 'linux_off': 0x9c0, 'kind': 'u32'}
    return image, memory, names, field


def recover(image, field):
    with patch(__package__+'.relation_schema.extract_serializer', return_value={'fields': [field]}):
        return fleet_ship_witnesses(image)


def test_454_preserves_typed_bidirectional_runtime_requirements():
    image, _, _, field = fixture()
    edges, functions = recover(image, field)
    assert len(functions) == 5
    assert [(e['owner_class'], e['element_class'], e['cardinality']) for e in edges] == [
        ('CFleet', 'CShip', 'list'), ('CShip', 'CFleet', 'single')]
    assert edges[0]['typed_witness']['runtime_requirement'] == 'same_snapshot_typed_resolution_and_reciprocal_reference'
    assert edges[1]['typed_witness']['runtime_requirement'] == 'every_non_null_reference_resolves_in_same_typed_snapshot'
    assert edges[0]['call_rva'] == 25146909
    assert edges[1]['call_rva'] == 26723986


@pytest.mark.parametrize('old', list(BLOCKS_454))
def test_every_instruction_witness_is_required(old):
    image, memory, _, field = fixture()
    memory[ADDRESSES_454[old]] ^= 1
    with pytest.raises(ValueError, match='instruction_witness_changed'):
        recover(image, field)


@pytest.mark.parametrize('target', [11347056, 11383840, 73466616])
def test_numeric_id_or_wrong_destination_type_does_not_qualify(target):
    image, _, names, field = fixture()
    names[target] = 'untyped integer'
    with pytest.raises(ValueError, match='typed_destination_changed'):
        recover(image, field)


@pytest.mark.parametrize('key,value', [('token', 1), ('linux_off', 0x9c4), ('kind', 'i32')])
def test_writer_must_agree_with_actual_getter_member(key, value):
    image, _, _, field = fixture()
    field[key] = value
    with pytest.raises(ValueError, match='writer_getter_member_mismatch'):
        recover(image, field)


def test_other_build_or_missing_writer_never_uses_454_addresses():
    image, _, _, field = fixture()
    image.build_id = 'unqualified'
    assert recover(image, field) == ((), ())
    image.build_id = BUILD_454
    image.symbols = image.symbols[:-1]
    with pytest.raises(ValueError, match='ship_writer_ambiguous'):
        recover(image, field)
