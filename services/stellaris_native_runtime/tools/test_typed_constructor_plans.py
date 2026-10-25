import json
import copy
import hashlib
from pathlib import Path
import unittest

from sdk_recovery.typed_constructor_plans import (
    argument_class, constructor_signature, emit_header, parameter_writer_map,
)
from iag.stellaris.execution.native_runtime import (
    NativeProbeBinding, NativeRecoveredCommandCatalog, NativeRuntimeClient, NativeRuntimeError,
    NativeRuntimeOutcome, NativeRuntimeResponse, NativeTypedConstructorProbe,
)


class ConstructorPlanTests(unittest.TestCase):
    def test_mangled_ast_keeps_nested_types_and_rejects_base_object_ctor(self):
        self.assertEqual(constructor_signature('_ZN22CClearFleetFlagCommandC1E7TPdxRefI6CFleetERK7CString'),
                         ('CClearFleetFlagCommand', ['TPdxRef<CFleet>', 'CString const&']))
        self.assertIsNone(constructor_signature('_ZN22CClearFleetFlagCommandC2E7TPdxRefI6CFleetERK7CString'))
        self.assertIsNone(constructor_signature('_Z3foov'))

    def test_reference_value_reference_pointer_and_owned_values_are_distinct(self):
        types = {'CCountry', 'CFleet'}
        for parameter, kind, implemented in (
                ('TPdxRef<CCountry>', 'reference_value', True),
                ('TPdxRef<CCountry> const&', 'reference_const', True),
                ('CString const&', 'text_const', True),
                ('CCountry const*', 'object_const', True),
                ('CCountry const&', 'object_const', True),
                ('CFleetOrder*', 'composite_abi_unresolved', False),
                ('CEventScope const&', 'definition_or_composite_reference', False),
                ('float', 'composite_abi_unresolved', False),
                ('EShipClass', 'enum_underlying_abi_unresolved', False)):
            with self.subTest(parameter=parameter):
                actual = argument_class(parameter, types)
                self.assertEqual((actual['kind'], actual['binder_implemented']), (kind, implemented))

    def test_emitter_reuses_signature_thunk_and_does_not_emit_unresolved_constructor(self):
        base = dict(command='sample', **{'class':'CSample'}, constructor_rva=1,
            value_destructor_rva=2, signature='c3', signature_class='reference_value,text_const',
            arguments=[dict(kind='reference_value', native_type='CFleet', parameter_type='TPdxRef<CFleet>'),
                       dict(kind='text_const', native_type='', parameter_type='CString const&')],
            experimental_binder_supported=True)
        emitted = emit_header({'sdk_fingerprint':'a'*64, 'constructors':[base, dict(base, command='second'),
            dict(base, command='unsupported', experimental_binder_supported=False)]})
        self.assertEqual(emitted.count('inline void Invoke'), 1)
        self.assertIn('NativeReferenceValue, const void*', emitted)
        self.assertIn('a[0].reference, a[1].text', emitted)
        self.assertNotIn('unsupported', emitted)

    def test_raw_lifecycle_profile_does_not_require_factory_reset_qualification(self):
        plan = dict(command='unsafe_default', **{'class':'COwning'}, constructor_rva=1,
            value_destructor_rva=2, signature='c3', signature_class='reference_value',
            arguments=[dict(kind='reference_value', native_type='CFleet', parameter_type='TPdxRef<CFleet>')],
            experimental_binder_supported=False, raw_allocation_binder_supported=True)
        header = emit_header({'sdk_fingerprint':'a'*64, 'constructors':[plan]})
        self.assertIn('unsafe_default', header)
        self.assertNotIn('unsafe_default', emit_header({'sdk_fingerprint':'a'*64,
            'constructors':[dict(plan, raw_allocation_binder_supported=False)]}))

    def test_production_raw_ownership_lane_has_no_factory_or_layout_gate(self):
        runtime = Path(__file__).resolve().parents[1]
        source = (runtime/'command_builder.cpp').read_text()
        raw = source.split('NativeCommandBuilder::CreateFromConstructor(', 1)[1].split(
            'NativeCommandBuilder::~NativeCommandBuilder()', 1)[0]
        probe = (runtime/'typed_constructor.cpp').read_text()
        for forbidden in ('lifecycle_probe_safe', 'population_layout_complete', 'flat_layout_complete',
                          'ReconstructFromProducer', 'FunctionAt<FactoryFn>'):
            self.assertNotIn(forbidden, raw)
            self.assertNotIn(forbidden, probe)
        self.assertIn('CreateFromConstructor', probe)


class ConstructorParameterMapTests(unittest.TestCase):
    def setUp(self):
        self.profile = dict(command='sample', **{'class':'CSample'}, constructor_rva=99,
            raw_allocation_binder_supported=True, signature_class='reference_value,bool', arguments=[
                dict(index=0, kind='reference_value', native_type='CFleet', parameter_type='TPdxRef<CFleet>'),
                dict(index=1, kind='bool', native_type='', parameter_type='bool')])

    @staticmethod
    def digest(value):
        return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()

    @staticmethod
    def body(fleet, flag, *, nested=False):
        def t(value): return value.to_bytes(2,'little')
        member = t(1001)+t(1)+t(0x14)+fleet.to_bytes(4,'little')+t(1002)+t(1)+t(0x0e)+bytes([flag])
        if nested:
            member = t(1000)+t(1)+t(3)+member+t(4)
        return t(999)+t(1)+t(3)+t(0x1f3)+t(1)+t(3)+t(4)+t(0x41)+t(1)+t(3)+member+t(4)+t(4)

    def observation(self, fleet=1, flag=0, *, nested=False):
        bindings = [NativeProbeBinding(field='arg_0',storage_kind='ref',reference_type='CFleet',value=fleet),
                    NativeProbeBinding(field='arg_1',storage_kind='bool',reference_type='',value=flag)]
        values = [b.model_dump(mode='json') for b in bindings]
        body = self.body(fleet,flag,nested=nested).hex()
        return dict(build_id='a'*40,sdk_fingerprint='b'*64,instance_id=22,frozen_state_sha256='d'*64,
            profile_sha256=self.digest(self.profile),bindings=values,result=dict(
                status='typed_constructor_probe_complete',command_name='sample',class_name='CSample',
                construction_source='native_typed_constructor',constructor_rva=99,
                candidate_identity=self.digest(['sample',99,values]),world_identity=11,game_date=33,
                fixture_unchanged=True,native_is_valid=True,constructed=True,destroyed=True,
                allocation_strategy='native_operator_new',factory_invoked=False,
                serialization_comparison=dict(status='roundtrip_complete',decoded_type_matches=True,
                    destroyed=True,native_is_valid=True,native_writer_body_hex=body,reserialized_body_hex=body)))

    def mapping(self, pairs):
        return parameter_writer_map(self.profile,pairs,build_id='a'*40,sdk_fingerprint='b'*64)

    def test_complete_map_uses_writer_paths_not_argument_position_as_field(self):
        base=self.observation()
        result=self.mapping([dict(before=base,after=self.observation(fleet=2)),
                             dict(before=base,after=self.observation(flag=1))])
        self.assertTrue(result['complete'])
        self.assertFalse(result['grants_capability'])
        self.assertEqual([f['field'] for f in result['fields']],['writer_0041_03e9','writer_0041_03ea'])
        self.assertEqual([f['writer_paths'] for f in result['fields']],[[[65,1001]],[[65,1002]]])

    def test_invisible_or_unvaried_argument_remains_unresolved(self):
        before,after=self.observation(),self.observation(fleet=2)
        after['result']['serialization_comparison']=copy.deepcopy(before['result']['serialization_comparison'])
        result=self.mapping([dict(before=before,after=after)])
        self.assertFalse(result['complete'])
        self.assertEqual(result['fields'],[])
        self.assertIn('argument_has_no_observed_writer_field',[g['reason'] for g in result['unresolved']])

    def test_rejects_cross_context_false_lifecycle_and_unbound_native_results(self):
        before=self.observation()
        changes=[('instance_id',23),('build_id','e'*40),('sdk_fingerprint','e'*64),
                 ('profile_sha256','e'*64),('frozen_state_sha256','e'*64)]
        for name,value in changes:
            after=self.observation(fleet=2)
            after[name]=value
            with self.subTest(field=name),self.assertRaises(ValueError):
                self.mapping([dict(before=before,after=after)])
        for name,value in [('native_is_valid',False),('destroyed',False),('candidate_identity','e'*64),
                           ('factory_invoked',True),('fixture_unchanged',False),('game_date',34)]:
            after=self.observation(fleet=2)
            after['result'][name]=value
            with self.subTest(field=name),self.assertRaises(ValueError):
                self.mapping([dict(before=before,after=after)])

    def test_rejects_multiple_changed_inputs_and_duplicate_support(self):
        before=self.observation()
        with self.assertRaises(ValueError):
            self.mapping([dict(before=before,after=self.observation(fleet=2,flag=1))])
        pair=dict(before=before,after=self.observation(fleet=2))
        with self.assertRaisesRegex(ValueError,'Duplicate'):
            self.mapping([pair,pair])

    def test_reader_loss_and_shared_output_paths_are_not_a_complete_map(self):
        before=self.observation()
        after=self.observation(fleet=2)
        after['result']['serialization_comparison']['reserialized_body_hex']=self.body(3,0).hex()
        with self.assertRaisesRegex(ValueError,'survive'):
            self.mapping([dict(before=before,after=after)])
        before=self.observation(nested=True)
        result=self.mapping([dict(before=before,after=self.observation(fleet=2,nested=True)),
                             dict(before=before,after=self.observation(flag=1,nested=True))])
        # Both inputs change the containing value. Do not invent which native
        # owning input represents that aggregate without finer evidence.
        self.assertFalse(result['complete'])
        self.assertIn('overlapping_argument_writer_fields',[g['reason'] for g in result['unresolved']])

    def test_parser_retains_repeated_fields_and_never_scans_scalar_payload(self):
        from iag.stellaris.execution.serialized_scope import writer_member_fields
        fields=writer_member_fields(self.body(0x00040003,0,nested=True))
        self.assertEqual(set(fields),{(65,1000),(65,1000,1001),(65,1000,1002)})
        self.assertEqual(fields[(65,1000,1001)],(b'\x14\x00\x03\x00\x04\x00',))
        body=self.body(1,0)
        assignment=b'\xe9\x03\x01\x00\x14\x00\x01\x00\x00\x00'
        repeated=body.replace(assignment,assignment+assignment)
        self.assertEqual(len(writer_member_fields(repeated)[(65,1001)]),2)


class ConstructorClientTests(unittest.TestCase):
    def arguments(self):
        return dict(request_id='ctor-1', command_name='sample', expected_world=100, expected_date=25,
            candidate_identity='b'*64, country_id=7, bindings=(NativeProbeBinding(field='arg_0',
                storage_kind='ref', reference_type='CFleet', value=0x01000001),),
            catalog=NativeRecoveredCommandCatalog(schema_version='iag.recovered_command_catalog.v1',
                build_id='test-build', process_id=42, instance_id=99, commands=('sample',),
                probe_revision=18, sdk_fingerprint='a'*64, serialized_body_inspection=True,
                typed_constructor_experiments=('sample',), typed_constructor_profiles={'1001':'sample'}))

    def test_unadvertised_or_unordered_constructor_never_sends_wire(self):
        client = NativeRuntimeClient()
        client._request = lambda **kwargs: self.fail('not a mapped constructor experiment')
        args = self.arguments()
        for changed in ({'catalog':args['catalog'].model_copy(update={'probe_revision':17})},
                        {'catalog':args['catalog'].model_copy(update={'typed_constructor_experiments':()})},
                        {'constructor_rva':999},
                        {'catalog':args['catalog'].model_copy(update={'typed_constructor_profiles':{'1001':'sample','1002':'sample'}})},
                        {'bindings':(args['bindings'][0].model_copy(update={'field':'fleet'}),)}):
            with self.subTest(changed=changed), self.assertRaises(NativeRuntimeError):
                client.inspect_typed_constructor(**(args | changed))

    def test_same_strict_wire_uses_non_submitting_constructor_selector(self):
        client = NativeRuntimeClient()
        sent = []
        def request(**kwargs):
            sent.append(kwargs)
            return NativeRuntimeResponse(request_id='ctor-1', action='validate_recovered_command',
                build_id='test-build', country_id=7, outcome=NativeRuntimeOutcome.CONFIRMED,
                target_echo=json.dumps({'status':'construction_gap','reason':'fixture'}), detail='fixture')
        client._request = request
        result = client.inspect_typed_constructor(**self.arguments())
        self.assertEqual(result.status, 'construction_gap')
        self.assertEqual(sent[0]['action'], 'validate_recovered_command')
        self.assertEqual(sent[0]['target_fields'][3], 'typed_constructor_1001')
        self.assertEqual(sent[0]['target_fields'][-1], '99')

    def test_failed_probe_cannot_claim_validity_or_submission(self):
        for fields in ({'native_is_valid':True}, {'submitted':True}, {'effects_verified':True},
                       {'serialization_comparison':{'writer_invoked':True}}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                NativeTypedConstructorProbe(status='construction_gap', **fields)
        for fields in ({'allocation_strategy':'native_operator_new', 'factory_invoked':True},
                       {'allocation_strategy':'factory_reset', 'factory_invoked':False}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                NativeTypedConstructorProbe(status='construction_gap', **fields)
