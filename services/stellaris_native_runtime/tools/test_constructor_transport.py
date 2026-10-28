"""Synthetic transport regressions, not native qualification evidence."""
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from phase2_capabilities import register_candidate
from sdk_recovery.typed_constructor_plans import emit_header, qualified_constructor_map

from iag.stellaris.execution.capability_provider import PhaseTwoCapabilityProvider
from iag.stellaris.execution.native_capabilities import (
    CapabilityPhase, NativeCapabilityStore, constructor_options, generated_capability,
    typed_constructor_transport,
)
from iag.stellaris.execution.native_runtime import (
    NativeCommandValidation, NativeProbeBinding, NativeRecoveredCommandCatalog,
    NativeRuntimeClient, NativeRuntimeError,
)
from iag.stellaris.execution.native_session import constraint_request
from iag.stellaris.execution.native_sdk import catalog_fingerprint
from iag.stellaris.execution.tests.test_native_capabilities import context, manifest, validation


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def fixture(kind='CCountry'):
    ctx = context().model_copy(update={'sdk_fingerprint':catalog_fingerprint(
        {'build_id':context().build_id,'platform':'linux-x86_64','commands':[]})})
    profile = {'command':'constructor_fixture','class':'CFixture','constructor_rva':1234,
        'value_destructor_rva':2345,'signature':'c3','raw_allocation_binder_supported':True,
        'experimental_binder_supported':False,'signature_class':'reference_value,bool',
        'arguments':[{'index':0,'kind':'reference_value','native_type':kind,'parameter_type':f'TPdxRef<{kind}>'},
                     {'index':1,'kind':'bool','native_type':'','parameter_type':'bool'}]}
    fields = []
    for i,arg in enumerate(profile['arguments']):
        path = [65,1001+i]
        fields.append({key:arg[key] for key in ('kind','native_type','parameter_type')} |
            {'argument_index':i,'field':f'writer_0041_{1001+i:04x}','writer_paths':[path],'support':1,
             'observations':[{'paths':[path],'pair_sha256':'a'*64,'before_sha256':'b'*64,'after_sha256':'c'*64}]})
    mapping = {'schema':'ogas.native_constructor_parameter_map.v1','build_id':ctx.build_id,
        'sdk_fingerprint':ctx.sdk_fingerprint,'command':profile['command'],'class':profile['class'],
        'constructor_rva':1234,'profile_sha256':digest(profile),'abi_family':profile['signature_class'],
        'fields':fields,'unresolved':[],'complete':True,'grants_capability':False}
    rule = {'kind':'fleet_controller' if kind=='CFleet' else 'country_parameter','field':fields[0]['field'],
        'evidence':[{'kind':'native_producer','sha256':'d'*64}]}
    evidence = {'profile':profile,'parameter_map':mapping,'actor_rule':rule}
    bindings = (NativeProbeBinding(field=fields[0]['field'],storage_kind='ref',reference_type=kind,value=0),
        NativeProbeBinding(field=fields[1]['field'],storage_kind='bool',reference_type='',value=0))
    transport = typed_constructor_transport(evidence,ctx,profile['command'],profile['class'])
    candidate = generated_capability(ctx,profile['command'],profile['class'],bindings,transport.actor_field,
        actor_country_id=0,construction_evidence=evidence)
    catalog = NativeRecoveredCommandCatalog(schema_version='iag.recovered_command_catalog.v1',
        build_id=ctx.build_id,process_id=10,instance_id=30,probe_revision=37,
        sdk_fingerprint=ctx.sdk_fingerprint,commands=(profile['command'],),
        semantic_validation_sources=('constraint_plan','native_typed_constructor'),
        qualified_typed_constructors=(transport,))
    return candidate,transport,catalog


def result(candidate):
    transport = constructor_options(candidate)['constructor']
    document = validation(candidate).model_dump(mode='json')
    document.update(candidate_source='native_typed_constructor',construction_source='native_typed_constructor',
        allocation_strategy='native_operator_new',factory_invoked=False,factory_rva=0,constructed=True,
        fixture_unchanged=True,constructor_rva=transport.constructor_rva,
        constructor_profile_sha256=transport.profile_sha256,parameter_map_sha256=transport.parameter_map_sha256,
        validated_object='typed_constructor_object',country_id=candidate.actor_country_id)
    return NativeCommandValidation.model_validate_json(json.dumps(document))


class ConstructorTransportTests(unittest.TestCase):
    def setUp(self):
        self.candidate,self.transport,self.catalog = fixture()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = NativeCapabilityStore(Path(self.temp.name)/'store.sqlite',self.candidate.context)

    def test_compiler_and_admission_consume_the_same_semantic_evidence(self):
        evidence = self.candidate.construction_evidence
        compiled = qualified_constructor_map(evidence['profile'],evidence['parameter_map'],
            build_id=self.candidate.context.build_id,sdk_fingerprint=self.candidate.context.sdk_fingerprint,
            actor_rule=evidence['actor_rule'])
        self.assertEqual(compiled['parameter_map_sha256'],self.transport.parameter_map_sha256)
        document = {'build_id':self.candidate.context.build_id,'sdk_fingerprint':self.candidate.context.sdk_fingerprint,
            'constructors':[evidence['profile']], 'qualified_parameter_maps':[{
                'parameter_map':evidence['parameter_map'],'actor_rule':evidence['actor_rule']}]}
        header = emit_header(document)
        self.assertIn(self.transport.parameters[0].field,header)
        self.assertIn(self.transport.parameter_map_sha256,header)
        self.assertIn(self.transport.actor_proof_sha256,header)
        self.assertNotIn('arg_0',header)

    def test_raw_or_incomplete_mapping_cannot_register(self):
        original = self.candidate.construction_evidence
        changes = (
            lambda e:e['parameter_map'].update(complete=False),
            lambda e:e['parameter_map'].update(profile_sha256='f'*64),
            lambda e:e['parameter_map']['fields'][0].update(field='arg_0'),
            lambda e:e['parameter_map']['fields'][0].update(observations=[]),
            lambda e:e['parameter_map']['fields'][0].update(writer_paths=[[99,1001]]),
            lambda e:e['parameter_map']['fields'][1].update(writer_paths=[[65,1001]]),
            lambda e:e['actor_rule'].update(evidence=[]),
            lambda e:e['actor_rule'].update(kind='fleet_controller'),
        )
        for change in changes:
            with self.subTest(change=change):
                evidence = copy.deepcopy(original)
                change(evidence)
                with self.assertRaises((ValueError,KeyError)):
                    typed_constructor_transport(evidence,self.candidate.context,'constructor_fixture','CFixture')
        self.assertEqual(self.store.contracts(),())

    def test_unsafe_factory_layout_does_not_block_qualified_constructor_admission(self):
        metadata = {'token_name':'constructor_fixture','class':'CFixture','factory':100,'vtable':200,'size':48,
            'lifecycle_probe_safe':False,'fields':[{'name':'owning_unrecovered','kind':'unknown'}]}
        row = {'command':'constructor_fixture','class':'CFixture','construction_source':'native_typed_constructor',
            'construction_evidence':self.candidate.construction_evidence,
            'bindings':[b.model_dump(mode='json') for b in self.candidate.bindings]}
        sdk = {'platform':'linux-x86_64','commands':[metadata]}
        admitted = register_candidate(self.store,sdk,row,result(self.candidate))
        self.assertEqual(admitted.phase,CapabilityPhase.NATIVE_VALID)
        self.assertEqual(len(self.store.contracts()),1)
        for field,value in (('constructor_rva',999),('parameter_map_sha256','e'*64),('factory_invoked',True),
                            ('fixture_unchanged',False),('country_id',1),('destroyed',False)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.store.validated(self.candidate,result(self.candidate).model_copy(update={field:value}))
        self.assertEqual(self.store.get(admitted.candidate_id).phase,CapabilityPhase.NATIVE_VALID)

    def test_strategy_variants_share_one_command_contract_but_not_quarantine_identity(self):
        self.store.validated(self.candidate,result(self.candidate))
        legacy = generated_capability(self.candidate.context,self.candidate.command_name,self.candidate.class_name,
            self.candidate.bindings,self.candidate.actor_field)
        self.store.validated(legacy,validation(legacy))
        self.assertEqual(self.store.contract_identity(legacy),self.store.contract_identity(self.candidate))
        self.assertNotEqual(self.store.variant_identity(legacy),self.store.variant_identity(self.candidate))
        self.assertNotEqual(legacy.candidate_id,self.candidate.candidate_id)
        self.assertEqual(len(self.store.manifest(manifest()).tools),1)

    def test_wire_rejects_unadvertised_map_before_sending(self):
        arguments = {'command_name':self.candidate.command_name,'expected_world':20,'expected_date':42,
            'candidate_identity':self.candidate.candidate_id,'bindings':self.candidate.bindings,'country_id':0,
            'constructor':self.transport}
        fields = NativeRuntimeClient._constraint_target_fields(catalog=self.catalog,**arguments)
        self.assertEqual(fields[3],self.transport.selector)
        self.assertNotIn('arg_0','|'.join(fields))
        for catalog in (self.catalog.model_copy(update={'probe_revision':36}),
                        self.catalog.model_copy(update={'qualified_typed_constructors':()})):
            with self.assertRaises(NativeRuntimeError):
                NativeRuntimeClient._constraint_target_fields(catalog=catalog,**arguments)
        changed = self.transport.model_copy(update={'parameter_map_sha256':'f'*64})
        with self.assertRaises(NativeRuntimeError):
            NativeRuntimeClient._constraint_target_fields(catalog=self.catalog,**dict(arguments,constructor=changed))

    def test_provider_rebinding_preserves_strategy_and_current_actor(self):
        self.store.validated(self.candidate,result(self.candidate))
        ctx = {'pid':10,'start_ticks':'100','world_identity':20,'instance_id':30,'country_id':0,
            'sdk_fingerprint':self.candidate.context.sdk_fingerprint}
        client = Mock()
        client.describe_recovered_commands.return_value = self.catalog
        provider = PhaseTwoCapabilityProvider(client,ctx,{'build_id':self.catalog.build_id,
            'platform':'linux-x86_64','commands':[]},self.store,
            Path(self.temp.name)/'requests',world=Mock())
        fresh = provider._bind_target(action_type=self.candidate.tool.action_type,country_id=0x03000002,
                                     target=self.candidate.target)
        self.assertEqual(fresh.construction_source,'native_typed_constructor')
        self.assertEqual(constructor_options(fresh)['constructor'],self.transport)
        self.assertEqual(fresh.actor_country_id,0x03000002)
        self.assertNotEqual(fresh.candidate_id,self.candidate.candidate_id)
        self.assertEqual(fresh.bindings[0].value,0x03000002)
        self.assertIsNone(provider.constraint_codec_gap(fresh))
        client.describe_recovered_commands.assert_called_once()

    def test_existing_session_journal_carries_exact_constructor_on_approve_and_post(self):
        ctx = {'pid':10,'start_ticks':'100','world_identity':20,'instance_id':30,'country_id':0,
            'game_date':42,'sdk_fingerprint':self.candidate.context.sdk_fingerprint,'token':'a'*64}
        review = {'kind':'source_effect_review','command_name':self.candidate.command_name,
            'build_id':self.catalog.build_id,'sdk_fingerprint':self.catalog.sdk_fingerprint,
            'actor_field':self.candidate.actor_field,'native_evidence':{'test_only':True},
            'parameter_sources':['synthetic_fixture'],'postcondition_query':'test_only',
            'postcondition_contract':'state_delta','constructor_transport':self.transport.model_dump(mode='json')}
        proof = Path(self.temp.name)/'proof.json'
        proof.write_text(json.dumps(review))
        client = SimpleNamespace(_constraint_target_fields=NativeRuntimeClient._constraint_target_fields)
        args = dict(catalog=self.catalog,command_name=self.candidate.command_name,
            candidate_identity=self.candidate.candidate_id,bindings=self.candidate.bindings,
            actor_field=self.candidate.actor_field,proof=proof,constructor=self.transport)
        with patch('iag.stellaris.execution.native_session.journaled_request') as journal:
            for post in (False,True):
                constraint_request(client,ctx,Path(self.temp.name),post=post,**args)
                self.assertEqual(journal.call_args.args[5][3],self.transport.selector)
            with self.assertRaises(ValueError):
                constraint_request(client,ctx,Path(self.temp.name),**dict(args,constructor=None))
            self.assertEqual(journal.call_count,2)
