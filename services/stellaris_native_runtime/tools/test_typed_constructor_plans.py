import json
import unittest

from sdk_recovery.typed_constructor_plans import argument_class, constructor_signature, emit_header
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
