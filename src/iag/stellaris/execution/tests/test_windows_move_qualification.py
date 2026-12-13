"""Fresh move quotes qualify their exact candidate, never a build-wide grant."""
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from contextlib import nullcontext
import threading
from unittest.mock import patch

from iag.stellaris.execution.native_capabilities import (
    CapabilityPhase, NativeCapability, NativeCapabilityContext, NativeCapabilityStore,
)
from iag.stellaris.execution.native_runtime import (
    NativeRuntimeManifest, NativeRuntimeParameter, NativeRuntimeResponse, NativeRuntimeTool, NativeRuntimeOutcome,
    WINDOWS_462_NATIVE_RUNTIME_BUILD_ID,
)


class WindowsMoveQualificationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.context = NativeCapabilityContext(build_id=WINDOWS_462_NATIVE_RUNTIME_BUILD_ID,
            sdk_fingerprint='a'*64, process_id=10, process_start_ticks='100',
            world_identity=20, instance_id=30, country_id=0)
        self.store = NativeCapabilityStore(Path(self.tmp.name)/'ledger.sqlite', self.context)
        self.tool = NativeRuntimeTool(action_type='move_fleet', action_version=1,
            application_id='fleet_operations', description='Move one owned fleet.', risk_class='state_change',
            verification_state='build_validation_pending', parameters=tuple(
                NativeRuntimeParameter(name=n, parameter_type='uint32', required=True,
                    description=n, minimum=0, maximum=0xffffffff)
                for n in ('fleet_id','destination_system_id')))
        self.manifest = NativeRuntimeManifest(schema_version='iag.native_tool_manifest.v1',
            platform='windows-x64', game_version='4.6.2', build_id=self.context.build_id, tools=(self.tool,))
        self.candidate = NativeCapability(candidate_id='b'*64, context=self.context, tool=self.tool,
            command_name='move_fleet', class_name='CMoveFleetCommand', actor_field='country_id',
            actor_country_id=0, construction_source='windows_compiled_move', bindings=(),
            target=dict(fleet_id=1,destination_system_id=25), scope='save_hyperlane_neighbor',
            validation=dict(native_is_valid=True,submitted=False))
        self.response = NativeRuntimeResponse(request_id='quote-only', action='validate_move_fleet',
            outcome=NativeRuntimeOutcome.CONFIRMED, build_id=self.context.build_id, country_id=0, target_echo='1:25',
            detail='move_fleet_native_valid_not_submitted')

    def test_fresh_quote_projects_native_valid_without_a_generic_sdk_contract(self):
        from iag.stellaris.execution.action_registry import builtin_action_registry
        from iag.stellaris.execution.broker import NativeRuntimeBackend
        backend=NativeRuntimeBackend({'native_runtime_enabled':True},
            client_factory=lambda *a,**kw:SimpleNamespace(available=lambda:True))
        spec=builtin_action_registry().get('move_fleet',1)
        self.assertFalse(backend.supports(spec,manifest=self.store.manifest(self.manifest)))
        self.assertEqual(self.store.manifest(self.manifest).get('move_fleet').verification_state,
                         'build_validation_pending')
        candidate = self.store.register_windows_move(self.candidate,self.response)
        tool = self.store.manifest(self.manifest).get('move_fleet')
        self.assertEqual(candidate.phase,CapabilityPhase.NATIVE_VALID)
        self.assertEqual(tool.verification_state,'native_valid')
        self.assertEqual(tool.candidate_ids,(candidate.candidate_id,))
        self.assertTrue(tool.candidate_validation_required)
        self.assertFalse(tool.execution_observed)
        self.assertEqual(candidate.execution_evidence,{})
        self.assertEqual(candidate.effect_evidence,{})
        self.assertEqual(self.manifest.get('move_fleet').verification_state,'build_validation_pending')
        self.assertTrue(backend.supports(spec,manifest=self.store.manifest(self.manifest)))
        self.assertEqual(self.store.contracts(),())
        # Exercise the real path that rejected the first implementation: the
        # SDK gap ledger must never receive the compiled semantic action name.
        from iag.stellaris.execution.native_play import NativePlayService
        from iag.stellaris.execution.native_windows import windows_sdk
        service=SimpleNamespace(store=self.store,
            provider=SimpleNamespace(sdk=windows_sdk(self.context.build_id),
                world=SimpleNamespace(context={'game_date':42})),
            authority=SimpleNamespace(actor_country_id=0,application_id='fleet_operations'),
            campaign_id='test',evidence_enricher=None)
        result={'status':'native_valid','instances':[{'candidate_id':candidate.candidate_id}]}
        self.assertEqual(NativePlayService._instance_result(service,'move_fleet',result),result)

    def test_mismatched_quote_never_records_a_contract(self):
        for changes in (dict(country_id=1),dict(target_echo='1:26'),dict(action='move_fleet'),
                        dict(outcome=NativeRuntimeOutcome.REJECTED),dict(detail='not_validated'),dict(build_id='b'*64)):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                self.store.register_windows_move(self.candidate,self.response.model_copy(update=changes))
            self.assertEqual(self.store.contracts(),())

    def test_old_world_candidate_never_records_a_contract(self):
        old=self.candidate.model_copy(update={'context':self.context.model_copy(update={'world_identity':19})})
        with self.assertRaisesRegex(ValueError,'context mismatch'):
            self.store.register_windows_move(old,self.response)
        self.assertEqual(self.store.contracts(),())

    def test_pending_build_can_query_windows_move_without_gaining_execution_grade(self):
        from iag.applications.native_discovery import query_native_actions
        from iag.stellaris.execution.action_registry import builtin_action_registry
        frame=dict(world_identity=20,instance_id=30,country_id=0,game_date=42,post_invocations=0,paused=True)
        tool={**self.tool.model_dump(mode='json'),'execution_ready':False}
        provider=SimpleNamespace(context={'platform':'windows-x64'},native_domain_provider=None,native_suspended=False)
        service=SimpleNamespace(_lock=threading.RLock(),capabilities=lambda:[tool],provider=provider,
            broker=SimpleNamespace(registry=builtin_action_registry()),store=self.store,
            _frame=lambda:frame,_instance_result=lambda _a,r:r)
        for platform,expected in [('windows-x64',True),('linux-x86_64',False)]:
            with self.subTest(platform=platform):
                provider.context['platform']=platform
                with patch('iag.stellaris.execution.windows_department.supported',return_value=False), \
                     patch('iag.stellaris.execution.windows_player_events.supported',return_value=False), \
                     patch('iag.stellaris.execution.managed_pending_product.supported',return_value=False), \
                     patch('iag.applications.native_discovery._window',return_value=nullcontext((None,frame))), \
                     patch('iag.stellaris.execution.windows_fleet.query_moves',side_effect=lambda *a:{**a[-1],'status':'rule_not_satisfied'}) as quote:
                    result=query_native_actions(service,action_type='move_fleet',target=self.candidate.target,limit=1)
                self.assertEqual(quote.called,expected)
                self.assertEqual(result['status'],'rule_not_satisfied' if expected else 'capability_gap')
                self.assertEqual(self.store.contracts(),())
                self.assertEqual(self.store.manifest(self.manifest).get('move_fleet').verification_state,
                                 'build_validation_pending')


if __name__=='__main__':
    unittest.main()
