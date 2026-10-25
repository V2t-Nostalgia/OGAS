import unittest
from capstone import Cs, CS_ARCH_X86, CS_MODE_64

from .relation_schema import HUB_CLASSES, REQUIRED_EDGES, _stack_wrappers, reference_writer


class RelationSchemaTests(unittest.TestCase):
    def test_type_and_cardinality_come_from_instantiated_writer(self):
        examples = {
            'void CWriter::Write<CCountry>(int, TPdxRef<CCountry> const&)':('CCountry','single'),
            'void CWriter::Write<CShip>(TPdxRef<CShip> const&)':('CShip','single'),
            'void CWriter::WriteUniformWithSpace<TPdxRef<CColony>>(int, TPdxRef<CColony> const*, int)':('CColony','list'),
            'void CWriter::WriteWithoutBrackets<TPdxRef<CZone>>(int, CArray<TPdxRef<CZone>> const&)':('CZone','list'),
            'void CWriter::WriteUniformWithSpace<unsigned int>(int, unsigned int const*, int)':None,
            'CWriter::Write(int, CPersistent&)':None,
            'GetFleet(TPdxRef<CShip> const&)':None,
            'void CWriter::WriteWithoutBrackets<std::pair<TPdxRef<CShip>, TPdxRef<CFleet>>>(int)':None,
        }
        for name,expected in examples.items():
            with self.subTest(name=name):
                self.assertEqual(reference_writer(name),expected)

    def test_wrapper_uses_explicit_local_vptr_not_an_object_offset(self):
        # lea r13,[rip+0x100]; lea r14,[rsp+8]; mov [rsp+8],r13;
        # mov rsi,r14; call CWriter::Write(CPersistent&).
        code=bytes.fromhex('4c8d2d000100004c8d7424084c896c24084c89f6e800010000')
        md=Cs(CS_ARCH_X86,CS_MODE_64)
        md.detail=True
        instructions=list(md.disasm(code,0x1000))
        vptr=0x1107
        call=instructions[-1]
        class Image:
            def target_name(self,address):
                if address==vptr-16:
                    return 'vtable for CRecoveredSerializer'
                if address==call.operands[0].imm:
                    return 'CWriter::Write(CPersistent&)'
                return ''
        self.assertEqual(_stack_wrappers(Image(),instructions),{call.address:vptr})
        # Remove the local vptr store. A stack address alone proves no type.
        self.assertFalse(_stack_wrappers(Image(),instructions[:2]+instructions[3:]))

    def test_all_architect_hubs_and_required_edge_searches_are_present(self):
        self.assertEqual(len(HUB_CLASSES),15)
        self.assertEqual(len(REQUIRED_EDGES),10)
        self.assertIn(('CSlaveMarketManager','CPopGroup'),REQUIRED_EDGES)
        self.assertTrue(all(owner in HUB_CLASSES for owner,_ in REQUIRED_EDGES))
