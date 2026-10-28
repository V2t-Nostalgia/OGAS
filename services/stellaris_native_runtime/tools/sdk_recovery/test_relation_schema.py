import unittest
import struct
from types import SimpleNamespace
from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_IMM

from .relation_schema import (
    HUB_CLASSES, REQUIRED_EDGES, _embedded_wrappers, _persistent_value_array, _stack_wrappers,
    _wrapper_installations, _writer_call_contexts, list_omission_evidence, reference_writer,
    typed_wrapper_reference, persistent_record_context,
)


class RelationSchemaTests(unittest.TestCase):
    def test_wrapper_reference_requires_same_vtable_full_width_and_typed_reader(self):
        md=Cs(CS_ARCH_X86,CS_MODE_64);md.detail=True
        def jump(at,target):return b'\xe9'+struct.pack('<i',target-at-5)
        write=bytes.fromhex('4889f0488b4f108b314889c7')+jump(0x100c,0x3000)
        read=bytes.fromhex('4889f0488b77084889c7')+jump(0x200a,0x4000)
        data={0x1000:write,0x2000:read,0x5010:struct.pack('<QQQQ',0,0,0x1000,0x2000)}
        symbols=[dict(rva=at,size=len(data[at]),raw=str(at)) for at in (0x1000,0x2000)]
        table=dict(rva=0x5000,size=48,raw='_ZTVWrapper')
        names={0x1000:'Wrapper::Write(CWriter&)',0x2000:'Wrapper::Read(CReader&)',
               0x3000:'CWriter::Write(unsigned int)',0x4000:'void CReader::Read<CPopGroup>(TPdxRef<CPopGroup>&)'}
        image=SimpleNamespace(symbols=[*symbols,table],by_address={s['rva']:s for s in symbols},
            target_name=lambda rva:names.get(rva,''),read=lambda rva,size:data[rva][:size],
            instructions=lambda s:list(md.disasm(data[s['rva']],s['rva'])))
        proof=typed_wrapper_reference(image,0x5010)
        self.assertEqual(proof['element_class'],'CPopGroup')
        self.assertEqual(proof['write']['data_pointer_offset'],16)
        self.assertEqual(proof['read']['data_pointer_offset'],8)
        # Never infer a type from a class name or relabel a partial-width write.
        for replacement in ('void CReader::Read<int>(int&)',
                            'void CReader::Read<CPopGroup>(TPdxRef<CPlanet>&)'):
            names[0x4000]=replacement
            self.assertIsNone(typed_wrapper_reference(image,0x5010))
        names[0x4000]='void CReader::Read<CPopGroup>(TPdxRef<CPopGroup>&)'
        names[0x2000]='OtherWrapper::Read(CReader&)'
        self.assertIsNone(typed_wrapper_reference(image,0x5010))
        names[0x2000]='Wrapper::Read(CReader&)'
        data[0x1000]=write.replace(bytes.fromhex('8b31'),bytes.fromhex('668b31'))
        self.assertIsNone(typed_wrapper_reference(image,0x5010))
        data[0x1000]=write.replace(bytes.fromhex('488b4f10'),bytes.fromhex('488d4f10'))
        self.assertIsNone(typed_wrapper_reference(image,0x5010))

    def test_wrapper_installation_must_dominate_the_actual_persistent_call(self):
        md=Cs(CS_ARCH_X86,CS_MODE_64);md.detail=True
        # vptr installed on the stack, passed as the CPersistent argument.
        def program(branch):
            code=bytearray(bytes.fromhex(branch))
            code+=bytes.fromhex('488d05')+struct.pack('<i',0x5010-(0x1000+len(code)+7))
            code+=bytes.fromhex('488904244889e2')
            call_at=0x1000+len(code)
            code+=b'\xe8'+struct.pack('<i',0x3000-call_at-5)+b'\xc3'
            return bytes(code),call_at
        image=SimpleNamespace(target_name=lambda rva:{0x5000:'vtable for Wrapper',
            0x3000:'CWriter::Write(int, CPersistent&)'}.get(rva,''))
        code,call_at=program('')
        proof=_wrapper_installations(image,list(md.disasm(code,0x1000)))
        self.assertEqual(proof[call_at]['vptr_rva'],0x5010)
        # A branch bypasses only the vptr store, but still sets the argument.
        code,call_at=program('85c0740b')
        self.assertFalse(_wrapper_installations(image,list(md.disasm(code,0x1000))))
        # A different call can mutate an escaped wrapper; no unproved reuse.
        code,call_at=program('')
        extra=b'\xe8'+struct.pack('<i',0x3000-call_at-5)
        code=code[:14]+extra+bytes.fromhex('4889e2')+b'\xe8'+struct.pack('<i',0x3000-(call_at+8)-5)+b'\xc3'
        proof=_wrapper_installations(image,list(md.disasm(code,0x1000)))
        self.assertIn(call_at,proof)
        self.assertNotIn(call_at+8,proof)

    def test_rsp_address_survives_returning_calls_but_wrapper_contents_do_not(self):
        md=Cs(CS_ARCH_X86,CS_MODE_64);md.detail=True
        code=bytearray(bytes.fromhex('4883ec20'))
        def call(target):
            at=0x1000+len(code)
            code.extend(b'\xe8'+struct.pack('<i',target-at-5))
            return at
        call(0x3010)  # WriteLabel before the local serializer is installed.
        code.extend(bytes.fromhex('488d05')+struct.pack('<i',0x5010-(0x1000+len(code)+7)))
        code.extend(bytes.fromhex('4889442408488d742408'))
        first=call(0x3000)
        code.extend(bytes.fromhex('488d742408'))
        reused=call(0x3000)
        code.extend(bytes.fromhex('4883c420c3'))
        image=SimpleNamespace(target_name=lambda rva:{0x5000:'vtable for Wrapper',
            0x3000:'CWriter::Write(CPersistent&)',0x3010:'CWriter::WriteLabel(int)'}.get(rva,''))
        proof=_wrapper_installations(image,list(md.disasm(code,0x1000)))
        self.assertEqual(proof[first]['vptr_rva'],0x5010)
        self.assertNotIn(reused,proof)

    def test_persistent_value_array_requires_exact_element_and_argument_origin(self):
        md=Cs(CS_ARCH_X86,CS_MODE_64)
        md.detail=True
        def call(at,target):
            return b'\xe8'+struct.pack('<i',target-at-5)
        # Save the typed array argument, open a list, then serialize each value.
        code=bytes.fromhex('4889d3')+call(0x1003,0x2000)
        code+=bytes.fromhex('4889de')+call(0x100b,0x2010)
        code+=bytes.fromhex('4883c32075f2')+call(0x1016,0x2020)+b'\xc3'
        symbol=dict(rva=0x1000,size=len(code),raw='writer')
        table=dict(rva=0x3000,size=64,raw='_ZTVEntry')
        names={0x1000:'void CWriter::WriteUniformWithSpace<CManager::SEntry>(int, CManager::SEntry const*, int)',
               0x2000:'CWriter::WriteStartList()',0x2010:'CWriter::Write(CPersistent const&)',
               0x2020:'CWriter::WriteEndList()',0x3000:'vtable for CManager::SEntry'}
        image=SimpleNamespace(symbols=[symbol,table],name=lambda s:names[s['rva']],
            target_name=lambda rva:names.get(rva,''),read=lambda rva,size:code[:size],
            instructions=lambda s:list(md.disasm(code,s['rva'])))
        proof=_persistent_value_array(image,symbol)
        self.assertEqual(proof['vptr_rva'],0x3010)
        self.assertEqual(proof['persistent_calls'][0]['call_rva'],0x100b)
        self.assertTrue(proof['list_context'])
        # Neither a pointer loaded from an element nor another argument proves
        # the CPersistent object is the type named in the array instantiation.
        original=code
        for instruction in ('488b33','4889fe'):
            code=original[:8]+bytes.fromhex(instruction)+original[11:]
            self.assertIsNone(_persistent_value_array(image,symbol))
        code=original
        names[0x1000]='void CWriter::WriteUniformWithSpace<unsigned int>(int, unsigned int const*, int)'
        self.assertIsNone(_persistent_value_array(image,symbol))

    def test_embedded_writer_dispatch_uses_native_constructor_not_guessed_member_type(self):
        md=Cs(CS_ARCH_X86,CS_MODE_64)
        md.detail=True
        def call(at,target):
            return b'\xe8'+struct.pack('<i',target-at-5)
        outer=bytes.fromhex('534889fb488d7b20')+call(0x1008,0x2000)+bytes.fromhex('5bc3')
        inner=bytes.fromhex('488d05')+struct.pack('<i',0x5010-0x2007)+bytes.fromhex('488907c3')
        symbols=[dict(raw='_ZN6COuterC1Ev',rva=0x1000,size=len(outer)),
                 dict(raw='_ZN6CInnerC1Ev',rva=0x2000,size=len(inner))]
        data={0x1000:outer,0x2000:inner}
        names={0x1000:'COuter::{ctor}()',0x2000:'CInner::{ctor}()',
               0x3000:'CWriter::Write(int, CPersistent&)',0x5000:'vtable for CInner'}
        image=SimpleNamespace(symbols=symbols,by_address={s['rva']:s for s in symbols},
            name=lambda s:names.get(s['rva'],''),target_name=lambda rva:names.get(rva,''),
            read=lambda rva,size:data[rva][:size],
            instructions=lambda s:list(md.disasm(data[s['rva']],s['rva'])))
        writer=bytes.fromhex('488d5720')+call(0x4004,0x3000)+b'\xc3'
        result=_embedded_wrappers(image,'COuter',list(md.disasm(writer,0x4000)))
        self.assertEqual(result[0x4004]['vptr_rva'],0x5010)
        self.assertEqual(result[0x4004]['member_offset'],0x20)
        self.assertEqual(result[0x4004]['parent_call_rva'],0x1008)
        self.assertEqual(result[0x4004]['constructor_rva'],0x2000)
        # A pointer loaded from the field is not the embedded object itself.
        loaded=bytes.fromhex('488b5720')+writer[4:]
        self.assertFalse(_embedded_wrappers(image,'COuter',list(md.disasm(loaded,0x4000))))
        # A CFG join with different member addresses must lose the origin.
        ambiguous=bytes.fromhex('85c07406488d5720eb04488d5730')+call(0x400e,0x3000)+b'\xc3'
        self.assertFalse(_embedded_wrappers(image,'COuter',list(md.disasm(ambiguous,0x4000))))
        # The constructor must initialize the type on every normal return path.
        data[0x1000]=bytes.fromhex('85c0740e')+outer[:8]+call(0x100c,0x2000)+outer[13:]
        symbols[0]['size']=len(data[0x1000])
        self.assertFalse(_embedded_wrappers(image,'COuter',list(md.disasm(writer,0x4000))))

    def test_empty_omission_requires_unconditional_typed_count_guard(self):
        md = Cs(CS_ARCH_X86,CS_MODE_64)
        md.detail = True
        def call(at,target):
            return b'\xe8'+struct.pack('<i',target-at-5)
        def recover(*, conditional=False, scalar=False, modified_count=False, writing_exit=False,
                    persistent_array=False):
            caller_code = (bytes.fromhex('85c97405') if conditional else b'')
            caller_code += call(0x1000+len(caller_code),0x2000)+b'\xc3'
            prologue = bytes.fromhex('31c9') if modified_count else b''
            # Positive count falls through to WriteLabel; nonpositive exits.
            code = prologue+bytes.fromhex('85c97e05')
            code += call(0x2000+len(code),0x3000)
            if writing_exit:
                code += call(0x2000+len(code),0x3000)
            code += b'\xc3'
            caller = {'rva':0x1000,'size':len(caller_code)}
            callee = {'rva':0x2000,'size':len(code)}
            data = {0x1000:caller_code,0x2000:code}
            names = {0x2000:('void CWriter::WriteUniformWithSpace<CCountryFleetsManager::SOwnedFleetEntry>(int)' if persistent_array else
                'void CWriter::WriteUniformWithSpace<unsigned int>(int)' if scalar else
                'void CWriter::WriteUniformWithSpace<TPdxRef<CBuilding>>(int, TPdxRef<CBuilding> const*, int)'),
                0x3000:'CWriter::WriteLabel(int)'}
            image = SimpleNamespace(by_address={0x2000:callee},
                target_name=lambda rva:names.get(rva,''),read=lambda rva,size:data[rva][:size],
                instructions=lambda symbol:list(md.disasm(data[symbol['rva']],symbol['rva'])))
            instructions = image.instructions(caller)
            return list_omission_evidence(image,caller,instructions,
                next(i for i in instructions if i.mnemonic=='call'),persistent_array=persistent_array)
        proof = recover()
        self.assertEqual(proof['policy'],'unconditional_native_list_omits_nonpositive_count')
        self.assertEqual(proof['guard_bytes'],'85c97e05')
        self.assertEqual(recover(conditional=True)['policy'],
                         'native_list_omits_nonpositive_count_with_caller_zero_guard')
        for option in ('scalar','modified_count','writing_exit'):
            with self.subTest(option=option):
                self.assertIsNone(recover(**{option:True}))
        self.assertEqual(recover(persistent_array=True)['policy'],proof['policy'])
        self.assertEqual(recover(persistent_array=True,conditional=True)['caller_guard']['count_argument'],'ecx')
        for option in ('modified_count','writing_exit'):
            with self.subTest(persistent_array=True,option=option):
                self.assertIsNone(recover(persistent_array=True,**{option:True}))

    def test_explicit_record_list_requires_cfg_wrapper_and_zero_guard_for_omission(self):
        md=Cs(CS_ARCH_X86,CS_MODE_64);md.detail=True
        def call(at,target):return b'\xe8'+struct.pack('<i',target-at-5)
        code=bytearray(bytes.fromhex('837f04007400be64000000'))
        label=0x1000+len(code);code+=call(label,0x2000)
        code+=call(0x1000+len(code),0x2010)
        persistent=0x1000+len(code);code+=call(persistent,0x2020)
        code+=call(0x1000+len(code),0x2030)
        code[5]=len(code)-6
        code+=b'\xc3'
        symbol=dict(rva=0x1000,size=len(code))
        child=dict(rva=0x3000,size=1)
        names={0x2000:'CWriter::WriteLabel(int)',0x2010:'CWriter::WriteStartList()',
               0x2020:'CWriter::Write(CPersistent&)',0x2030:'CWriter::WriteEndList()'}
        image=SimpleNamespace(target_name=lambda at:names.get(at,''),
            read=lambda at,size:bytes(code) if at==0x1000 else b'\xc3')
        installation=dict(policy='all_reaching_cfg_paths_same_explicit_local_vptr',vptr_rva=0x5000)
        def recover():
            instructions=list(md.disasm(bytes(code),0x1000))
            return persistent_record_context(image,symbol,instructions,
                next(i for i in instructions if i.address==persistent),{label:{'token':100}},
                (100,),child,installation)
        proof=recover()
        self.assertEqual(proof['omission']['policy'],'native_record_list_omits_zero_count')
        self.assertEqual(proof['token_path'],[100])
        code[3]=1  # Nonzero sentinels are not evidence of an empty collection.
        self.assertNotIn('omission',recover())
        code[3]=0
        installation['policy']='linear_guess'
        self.assertIsNone(recover())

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

    def test_cfg_loop_does_not_invent_nested_repeated_labels(self):
        names = {100:'CWriter::WriteLabel(int)', 101:'CWriter::WriteStartList()',
                 102:'CWriter::WriteEndList()', 103:'void CWriter::Write<CShip>(TPdxRef<CShip> const&)'}
        image = SimpleNamespace(target_name=lambda rva:names.get(rva,''))
        def ins(index,mnemonic,target=None):
            return SimpleNamespace(address=index,mnemonic=mnemonic,
                operands=[] if target is None else [SimpleNamespace(type=X86_OP_IMM,imm=target)])
        instructions=[ins(0,'call',100),ins(1,'call',101),ins(2,'test'),ins(3,'je',8),
                      ins(4,'call',103),ins(5,'call',102),ins(6,'jmp',0),ins(8,'call',102),ins(9,'ret')]
        contexts,gaps=_writer_call_contexts(image,instructions,{0:{'token':200}})
        self.assertEqual(contexts[4],(((200,),1),))
        self.assertEqual(gaps,[])

    def test_cfg_join_retains_alternative_paths_and_pending_scalar_label(self):
        names={100:'CWriter::WriteLabel(int)',101:'CWriter::WriteStartList()',
               102:'CWriter::WriteEndList()',103:'void CWriter::Write<CShip>(TPdxRef<CShip> const&)'}
        image=SimpleNamespace(target_name=lambda rva:names.get(rva,''))
        def ins(index,mnemonic,target=None):
            return SimpleNamespace(address=index,mnemonic=mnemonic,
                operands=[] if target is None else [SimpleNamespace(type=X86_OP_IMM,imm=target)])
        instructions=[ins(0,'je',4),ins(1,'call',100),ins(2,'jmp',5),ins(4,'call',100),
                      ins(5,'call',103),ins(6,'ret')]
        contexts,gaps=_writer_call_contexts(image,instructions,{1:{'token':200},4:{'token':201}})
        self.assertEqual(set(contexts[5]),{((200,),0),((201,),0)})
        self.assertEqual(gaps,[])
        contexts,gaps=_writer_call_contexts(image,instructions,{1:{'token':200}})
        self.assertIn(((-1,),0),contexts[5])
        self.assertIn('writer_label_value_unresolved',gaps)

    def test_cfg_unbalanced_loop_has_explicit_bound_not_infinite_nested_schema(self):
        names={100:'CWriter::WriteStartList()'}
        image=SimpleNamespace(target_name=lambda rva:names.get(rva,''))
        instructions=[SimpleNamespace(address=0,mnemonic='call',operands=[SimpleNamespace(type=X86_OP_IMM,imm=100)]),
                      SimpleNamespace(address=1,mnemonic='jmp',operands=[SimpleNamespace(type=X86_OP_IMM,imm=0)])]
        _,gaps=_writer_call_contexts(image,instructions,{},state_budget=8)
        self.assertIn('writer_cfg_state_budget',gaps)

    def test_lazy_scope_open_uses_copied_call_boolean_and_low_byte_flag(self):
        # Mirrors the ELF pattern: IsEmpty result in AL is copied to EBX; BPL
        # records whether the common list has been opened by any earlier block.
        code, labels, relocations = bytearray(), {}, []
        start = 0x1000
        names = {0x2000:'predicate', 0x2010:'CWriter::WriteLabel(int)',
                 0x2020:'CWriter::WriteStartList()', 0x2030:'CWriter::WriteEndList()',
                 0x2040:'void CWriter::Write<CShip>(TPdxRef<CShip> const&)',
                 0x2050:'void CWriter::Write<CCountry>(int, TPdxRef<CCountry> const&)'}
        label_calls = []
        def emit(raw):
            code.extend(bytes.fromhex(raw))
        def call(target):
            at = start+len(code)
            code.extend(b'\xe8'+struct.pack('<i',target-at-5))
            return at
        def jump(op,target):
            code.extend(bytes.fromhex(op))
            relocations.append((len(code),target))
            code.extend(bytes(4))
        emit('40b501')  # mov bpl,1
        call(0x2000)
        emit('89c384c0')  # mov ebx,eax; test al,al
        jump('0f84','second')
        label_calls.append(call(0x2010));call(0x2020)
        emit('31ed')  # xor ebp,ebp
        labels['second']=len(code)
        call(0x2000)
        emit('84c0')
        jump('0f84','close')
        emit('84db')  # test bl,bl
        jump('0f85','write')
        label_calls.append(call(0x2010));call(0x2020)
        emit('31ed')
        labels['write']=len(code)
        member=call(0x2040)
        labels['close']=len(code)
        emit('4084ed')  # test bpl,bpl
        jump('0f85','final')
        call(0x2030)
        labels['final']=len(code)
        final=call(0x2050)
        emit('c3')
        for at,target in relocations:
            struct.pack_into('<i',code,at,labels[target]-at-4)
        md=Cs(CS_ARCH_X86,CS_MODE_64);md.detail=True
        contexts,gaps=_writer_call_contexts(SimpleNamespace(target_name=lambda a:names.get(a,'')),
            list(md.disasm(code,start)),{**{at:{'token':200} for at in label_calls}, final:{'token':300}})
        self.assertEqual(contexts[member],(((200,),1),))
        self.assertEqual(contexts[final],(((),0),))
        self.assertEqual(gaps,[])
