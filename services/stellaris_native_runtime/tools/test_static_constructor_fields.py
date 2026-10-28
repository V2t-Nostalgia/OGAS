import copy
import hashlib
import unittest

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from sdk_recovery.typed_constructor_plans import (
    compare_static_parameter_map,
    static_parameter_field_map,
)


class Image:
    build_id = 'a'*40

    def __init__(self, code, raw='_ZN7CSampleC1E7TPdxRefI6CFleetEb'):
        self.code = bytes.fromhex(code)
        self.symbols = [dict(raw=raw,rva=0x1000,size=len(self.code),type='STT_FUNC')]
        self.by_address = {0x1000:self.symbols[0]}
        self.md = Cs(CS_ARCH_X86,CS_MODE_64)
        self.md.detail = True

    def read(self,address,size):
        return self.code[address-0x1000:address-0x1000+size]

    def instructions(self,symbol,limit=16384):
        return list(self.md.disasm(self.read(symbol['rva'],min(limit,symbol['size'])),symbol['rva']))

    def target_name(self,address):
        return ''


class StaticConstructorFieldTests(unittest.TestCase):
    def fixture(self,code='89771c885720c3'):
        image = Image(code)
        profile = dict(command='sample',**{'class':'CSample'},constructor_rva=0x1000,
            constructor_symbol=image.symbols[0]['raw'],signature=image.code.hex(),
            constructor_sha256=hashlib.sha256(image.code).hexdigest(),arguments=[
                dict(index=0,kind='reference_value',native_type='CFleet',parameter_type='TPdxRef<CFleet>'),
                dict(index=1,kind='bool',native_type='',parameter_type='bool')])
        command = dict(**{'class':'CSample'},fields=[
            dict(name='fleet',kind='ref',ref='CFleet',linux_off=28,width=4,token=1001),
            dict(name='setting',kind='bool',linux_off=32,width=1,token=1002)])
        return image,command,profile

    def mapping(self,*args):
        return static_parameter_field_map(*args,sdk_fingerprint='b'*64,object_databases=[
            dict(**{'class':'CCountry'},database_rva=100,null_rva=200,id_offset=32)])

    def test_direct_full_reference_and_bool_join_writer_fields(self):
        result = self.mapping(*self.fixture())
        self.assertTrue(result['complete'])
        self.assertEqual([f['writer_paths'] for f in result['fields']],[[[65,1001]],[[65,1002]]])
        self.assertFalse(result['grants_capability'])
        self.assertFalse(result['standalone_qualified'])

    def test_branches_never_reuse_linear_scalar_origins(self):
        result = self.mapping(*self.fixture('85f6740389771c885720c3'))
        self.assertFalse(result['complete'])
        self.assertEqual([f['argument_index'] for f in result['fields']],[1])

    def test_same_store_after_unknown_branch_survives_cfg_merge(self):
        result = self.mapping(*self.fixture('85f674019089771c885720c3'))
        self.assertTrue(result['complete'])
        self.assertTrue(all(s['policy']=='identical_value_at_every_reachable_normal_return'
                            for f in result['fields'] for s in f['stores']))

    def test_null_guard_uses_actual_nonnull_object_binder_precondition(self):
        image,command,profile = self.fixture('b8ffffffff4885f674038b462089471c885720c3')
        raw = '_ZN7CSampleC1EPK8CCountryb'
        image.symbols[0]['raw'] = raw
        profile['constructor_symbol'] = raw
        profile['arguments'][0].update(kind='object_const',native_type='CCountry',parameter_type='CCountry const*')
        command['fields'][0]['ref'] = 'CCountry'
        result = self.mapping(image,command,profile)
        self.assertTrue(result['complete'])
        self.assertEqual(result['fields'][0]['stores'][0]['source_offset'],32)
        self.assertTrue(result['fields'][0]['stores'][0]['nonnull_argument_precondition'])

    def test_second_condition_invalidates_previous_nonnull_flags(self):
        image,command,profile = self.fixture('4885f685d2740389771c885720c3')
        result = self.mapping(image,command,profile)
        self.assertFalse(result['complete'])
        self.assertEqual([f['argument_index'] for f in result['fields']],[1])

    def test_object_pointer_load_must_match_exact_typed_database_identity(self):
        image,command,profile = self.fixture('8b462489471c885720c3')
        raw = '_ZN7CSampleC1EPK8CCountryb'
        image.symbols[0]['raw'] = profile['constructor_symbol'] = raw
        profile['arguments'][0].update(kind='object_const',native_type='CCountry',parameter_type='CCountry const*')
        command['fields'][0]['ref'] = 'CCountry'
        result = self.mapping(image,command,profile)
        self.assertFalse(result['complete'])
        self.assertIn('object_identity_load_unproven',[r['reason'] for r in result['unresolved']])

    def test_conditional_bool_writer_uses_proven_byte_offset(self):
        image,command,profile = self.fixture()
        command['fields'][1].update(width=None,conditional_bool=dict(offset=32,evidence_rva=2000,end=2020))
        self.assertTrue(self.mapping(image,command,profile)['complete'])
        command['fields'][1]['conditional_bool']['offset'] = 33
        self.assertFalse(self.mapping(image,command,profile)['complete'])

    def test_argument_native_type_cannot_alias_another_sdk_reference_type(self):
        image,command,profile = self.fixture()
        command['fields'][0]['ref'] = 'CCountry'
        self.assertFalse(self.mapping(image,command,profile)['complete'])

    def test_overwriting_or_conditionally_overwriting_argument_is_unresolved(self):
        for code in ('89771cc7471c00000000885720c3',
                     '89771c85d27407c7471c00000000885720c3',
                     '89771c85d27403885720c3c3'):
            with self.subTest(code=code):
                self.assertFalse(self.mapping(*self.fixture(code))['complete'])

    def test_unanalysed_call_receiving_this_invalidates_saved_fields(self):
        result = self.mapping(*self.fixture('89771c885720e800000000c3'))
        self.assertFalse(result['complete'])
        self.assertEqual(result['fields'],[])

    def test_arithmetic_and_unknown_alias_writes_invalidate_previous_fields(self):
        for code in ('89771c88572083471c01c3',
                     '89771c885720c60000c3',
                     '89771c885720fe4720c3'):
            with self.subTest(code=code):
                self.assertFalse(self.mapping(*self.fixture(code))['complete'])

    def test_disjoint_member_write_retains_unmodified_fields(self):
        self.assertTrue(self.mapping(*self.fixture('89771c885720c7474000000000c3'))['complete'])

    def test_composite_prefix_is_not_complete_nested_writer_evidence(self):
        image,command,profile = self.fixture()
        command['fields'][0].update(kind='persistent',width=None)
        result = self.mapping(image,command,profile)
        self.assertFalse(result['complete'])
        self.assertEqual(result['fields'][0]['writer_path_prefix'],[65,1001])
        self.assertEqual(result['fields'][0]['writer_paths'],[])

    def test_ambiguous_sdk_offsets_and_overlapping_writer_fields_rejected(self):
        image,command,profile = self.fixture()
        command['fields'].append(dict(command['fields'][0],name='duplicate',token=1003))
        self.assertFalse(self.mapping(image,command,profile)['complete'])
        image,command,profile = self.fixture()
        command['fields'][1]['token'] = 1001
        result = self.mapping(image,command,profile)
        self.assertIn('overlapping_argument_writer_fields',[r['reason'] for r in result['unresolved']])

    def test_profile_signature_and_full_disassembly_required(self):
        image,command,profile = self.fixture()
        profile['signature'] += '90'
        with self.assertRaisesRegex(ValueError,'bytes differ'):
            self.mapping(image,command,profile)
        image,command,profile = self.fixture('89771c885720c30f')
        with self.assertRaisesRegex(ValueError,'disassembly is incomplete'):
            self.mapping(image,command,profile)

    def test_differential_comparison_requires_exact_identity_and_paths(self):
        result = self.mapping(*self.fixture())
        native = copy.deepcopy(result)
        self.assertTrue(compare_static_parameter_map(result,native)['equal'])
        native['fields'][0]['writer_paths'].append([65,1001,1009])
        self.assertFalse(compare_static_parameter_map(result,native)['equal'])
        native['constructor_rva'] += 1
        with self.assertRaisesRegex(ValueError,'profile identity'):
            compare_static_parameter_map(result,native)

    def string_fixture(self):
        # Complete exact-ELF functions; tests alter the instructions below to
        # ensure the intrinsic recognizer rejects superficially similar code.
        constructor = bytes.fromhex(
            '4157415641545350b8ffffffff48894708c747100000ffff66c747140000c6471600c7471800000000'
            '488d052836f40248890789771c4c8b72104c8d6740c747200000000048c74728000000004c896730'
            '4d85f6746e4889fb4c89f7e87ff453ff4989c74883f810721f4d85ff7861488d7b20498d7701'
            '31d2e8d290f5014989c4488943304c897b404d85ff741d4983ff017509418a0641880424eb0e'
            '4c89e74c89f64c89fae8f5fb53ff4c897b38488b433042c60438004883c4085b415c415e415fc3'
            '488d3d27322d02e890fb53ff488d3d03322d02e884e153ff')
        anchor = bytes.fromhex(
            '41574156415453504c8d6720c7070000000048c74708000000004c8967104885f6746f4989f64989ff'
            '4889f7e88f765dfd4889c34883f810721e4885db785f488d73014c89ff31d2e8e312ffff4989c4'
            '4989471049895f204885db741d4883fb017509418a0641880424eb0e4c89e74c89f64889dae8067e5dfd'
            '49895f18498b4710c60418004883c4085b415c415e415fc3488d3d39b43600e8a27d5dfd'
            '488d3d15b43600e896635dfd')
        raw = '_ZN22CClearFleetFlagCommandC1E7TPdxRefI6CFleetERK7CString'
        image = Image('')
        image.regions = {36594176:constructor,69525536:anchor}
        image.symbols = [dict(raw=raw,rva=36594176,size=len(constructor),type='STT_FUNC'),
                         dict(raw='_ZN7CStringC1EPKc',rva=69525536,size=len(anchor),type='STT_FUNC')]
        image.read = lambda address,size: next(data[address-start:address-start+size] for start,data in image.regions.items()
                                             if start<=address<start+len(data))
        image.target_name = lambda address:{0x18256e0:'strlen',0x1825ea0:'memcpy',
            0x423f350:'CPdxCommonStringAllocator::allocate(unsigned long, void const*)',
            0x1824460:'std::__throw_length_error(char const*)',
            0x1825e60:'std::__throw_logic_error(char const*)'}.get(address,'')
        profile = dict(command='clear_fleet_flag_command',**{'class':'CClearFleetFlagCommand'},constructor_rva=36594176,
            constructor_symbol=raw,signature=constructor.hex(),constructor_sha256=hashlib.sha256(constructor).hexdigest(),
            arguments=[dict(index=0,kind='reference_value',native_type='CFleet',parameter_type='TPdxRef<CFleet>'),
                       dict(index=1,kind='text_const',native_type='',parameter_type='CString const&')])
        command = dict(**{'class':profile['class']},fields=[
            dict(name='fleet',kind='ref',ref='CFleet',linux_off=28,width=4,token=0x2c56),
            dict(name='flag',kind='string',linux_off=32,width=48,token=0x384)])
        return image,command,profile

    def test_inline_string_requires_complete_native_branch_and_copy_match(self):
        result = self.mapping(*self.string_fixture())
        self.assertTrue(result['complete'],result)
        self.assertEqual(result['fields'][1]['writer_paths'],[[65,0x384]])
        self.assertEqual(result['fields'][1]['stores'][0]['shape'],'native_inline_cstring_copy')
        self.assertFalse(result['standalone_qualified'])

    def test_inline_string_mutations_do_not_become_static_parameter_evidence(self):
        for before,after in [('4883f810','4883f820'),('4983ff01','4983ff02'),
                             ('4c89f6','4c89ee'),('741d','741e'),('4c897b38','4c897b39'),
                             ('4c896730','4c896731'),('4c8b7210','4c8b7218')]:
            with self.subTest(before=before):
                image,command,profile = self.string_fixture()
                code=bytes.fromhex(profile['signature'].replace(before,after,1))
                image.regions[profile['constructor_rva']]=code
                profile.update(signature=code.hex(),constructor_sha256=hashlib.sha256(code).hexdigest())
                result=self.mapping(image,command,profile)
                self.assertFalse(result['complete'])
                self.assertNotIn(1,[f['argument_index'] for f in result['fields']])

    def test_missing_or_different_native_string_anchor_fails_closed(self):
        image,command,profile=self.string_fixture()
        image.symbols.pop()
        self.assertFalse(self.mapping(image,command,profile)['complete'])
        image,command,profile=self.string_fixture()
        image.regions[69525536]=image.regions[69525536].replace(bytes.fromhex('4883fb01'),bytes.fromhex('4883fb02'))
        self.assertFalse(self.mapping(image,command,profile)['complete'])
