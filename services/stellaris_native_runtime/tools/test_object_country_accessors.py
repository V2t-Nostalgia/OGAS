import unittest
from types import SimpleNamespace

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from sdk_recovery.object_country_accessors import direct_ref_getter, member_name


class DirectRefGetterTests(unittest.TestCase):
    def test_existing_demangler_const_spelling_is_normalized_not_dropped(self):
        self.assertEqual(member_name('CLeader::GetOwnerRef const()'), 'CLeader::GetOwnerRef() const')
        self.assertEqual(member_name('CLeader::WriteMembers const(CWriter&)'),
                         'CLeader::WriteMembers(CWriter&) const')
        self.assertEqual(member_name('CLeader::WriteMembers(CWriter&) const'),
                         'CLeader::WriteMembers(CWriter&) const')
        self.assertEqual(member_name('CLeader::CSerializer::{ctor}(CLeader const&)'),
                         'CLeader::CSerializer::{ctor}(CLeader const&)')

    def image(self, data):
        disassembler = Cs(CS_ARCH_X86, CS_MODE_64)
        disassembler.detail = True
        return SimpleNamespace(instructions=lambda symbol, limit: list(disassembler.disasm(data[:limit], symbol['rva'])),
            read=lambda rva, size: data[:size]), {'rva': 0x1000, 'size': len(data)}

    def test_complete_direct_u32_getter_preserves_exact_signature(self):
        data = bytes.fromhex('8b87d8000000c3')
        image, symbol = self.image(data)
        value = direct_ref_getter(image, symbol)
        self.assertEqual(value['offset'], 0xd8)
        self.assertEqual(value['signature'], data.hex())

    def test_pointer_return_mutator_call_index_and_partial_decode_are_not_ref_getters(self):
        for hex_value in ('488b87d8000000c3', '897720c3', 'e800000000c3', '8b0437c3', '8b87d8000000c3ff'):
            image, symbol = self.image(bytes.fromhex(hex_value))
            with self.subTest(hex_value=hex_value):
                self.assertIsNone(direct_ref_getter(image, symbol))
