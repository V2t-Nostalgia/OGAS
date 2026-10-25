from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import hashlib
import json

from phase2_capabilities import ResearchNativeDomainProvider

from iag.stellaris.execution.native_capabilities import (
    CapabilityPhase,
    NativeCapabilityContext,
    NativeCapabilityStore,
)
from iag.stellaris.execution.action_registry import (
    ActionRisk,
    ResearchTarget,
    builtin_action_registry,
)
from iag.stellaris.execution.broker import (
    CandidateIdentity,
    ExecutionAuthority,
    ExecutionBroker,
    NativeRuntimeBackend,
    PreparedAction,
    SourceSnapshot,
)
from iag.stellaris.execution.native_runtime import (
    NativeCommandValidation,
    NativeDomainSubmission,
    NativeRuntimeManifest,
    NativeRuntimeOutcome,
    NativeRuntimeParameter,
    NativeRuntimeResponse,
    NativeRuntimeTool,
    NativeValidationFrame,
)


BUILD_ID = "121ecb516cbc5f1d39917fbcc36620534384e2c2"
TECH = "tech_shields_2"


def session_state(*, active: bool, paused: bool = True) -> dict:
    return {
        "schema": "ogas.phase2.session.v1",
        "world_identity": 20,
        "instance_id": 30,
        "country_id": 0,
        "game_date": 42,
        "initial_date": 42,
        "single_player": True,
        "paused": paused,
        "authorized": True,
        "pause_owned": True,
        "research_state": (
            [{"area": 0, "technology": TECH}] if active else []
        ),
        "post_invocations": 0,
        "submitted": False,
    }


def validation(*, status: str = "native_valid", valid: bool | None = True,
               identity: str = f"country=0;technology={TECH}",
               post_invoked: bool = False,
               command_identity: int = 0,
               command_name: str = "research_technology_command",
               class_name: str = "CResearchTechnologyCommand") -> NativeCommandValidation:
    return NativeCommandValidation(
        schema_version="iag.native_command_validation.v2",
        command_name=command_name,
        class_name=class_name,
        build_id=BUILD_ID,
        sdk_fingerprint="a" * 64,
        instance_id=30,
        status=status,
        reason="fixture",
        country_id=0,
        world_identity=20,
        candidate_index=0,
        candidate_count=1,
        candidate_scan_truncated=False,
        candidate_source="native_domain",
        candidate_identity=identity,
        structure_checked=True,
        constructed_from_generated_metadata=True,
        native_is_valid=valid,
        validator_kind="native_predicate",
        parameters_populated=True,
        factory_rva=1,
        vtable_rva=2,
        object_size=48,
        submitted=False,
        execution_verified=False,
        post_invoked=post_invoked,
        ownership_transferred=post_invoked,
        command_identity=command_identity,
        destroyed=not post_invoked,
        run_game_update=False,
        fixture_paused=True,
        game_date_before=42,
        game_date_after=42,
        elapsed_us=1,
        create_us=1,
        populate_us=1,
        validate_us=1,
        destroy_us=1,
        bindings=(),
    )


class Capture:
    def __init__(self, *, complete: bool = True,
                 phases=("session_post", "session_accepted", "execute_sync")) -> None:
        self.complete = complete
        self.phases = tuple(phases)
        self.correlation = {"kind": "allocation"}
        self.sources = ("command-probe",)
        self.calls = 0

    def finish(self, _identity, _class_name, **_kwargs):
        self.calls += 1
        return [{"phase": phase} for phase in self.phases], self.complete


class Operator:
    platform = "linux-x86_64"
    sdk = {"commands": [{"class": "CResearchTechnologyCommand", "name": "research_technology_command"}]}

    def __init__(self) -> None:
        self.state = session_state(active=False)
        self.capture = Capture()

    def status(self):
        return dict(self.state)

    def capture_window(self, _world_identity):
        return self.capture


class Client:
    def __init__(self) -> None:
        self.operator = Operator()
        self.validate_calls = 0
        self.submit_calls = 0
        self.validate_result = validation()
        self.submit_error = None
        self.after_submit = session_state(active=True)
        self.effect_queue = []
        self.capabilities = None
        self._manifest = NativeRuntimeManifest(
            schema_version="iag.native_tool_manifest.v1", platform="linux-x86_64",
            game_version="4.5.2", build_id=BUILD_ID, tools=()
        )

    def ensure_available(self):
        return True

    def describe_recovered_commands(self, **_kwargs):
        from types import SimpleNamespace
        return SimpleNamespace(semantic_validation_sources=(),native_candidate_commands=(
            'research_technology_command','cancel_research_technology_command','add_buildable_to_queue_command'))

    def configure_capabilities(self, provider):
        self.capabilities = provider

    def describe_tools(self, *, refresh=False):
        del refresh
        return self.capabilities.manifest(self._manifest)

    def execute_recovered(self, *, request_id, action_type, country_id, target, candidate_id):
        return self.capabilities.execute(request_id=request_id, action_type=action_type,
            country_id=country_id, target=target, candidate_id=candidate_id)

    def validate_recovered_command(self, **_kwargs):
        self.validate_calls += 1
        return self.validate_result

    def submit_native_domain_candidate(self, **kwargs):
        self.submit_calls += 1
        if self.submit_error:
            raise self.submit_error
        self.operator.state = self.after_submit
        if kwargs["command_name"] == "add_buildable_to_queue_command":
            self.effect_queue.append("building_foundry_1")
        payload = validation(
            status="post_invoked",
            post_invoked=True,
            command_identity=123,
            command_name=kwargs["command_name"],
            identity=kwargs["candidate_identity"],
            class_name=("CCancelResearchTechnologyCommand"
                        if kwargs["command_name"] == "cancel_research_technology_command"
                        else "CAddBuildableToQueueCommand"
                        if kwargs["command_name"] == "add_buildable_to_queue_command"
                        else "CResearchTechnologyCommand"),
        )
        response = NativeRuntimeResponse(
            request_id=kwargs["request_id"],
            action="start_research",
            outcome=NativeRuntimeOutcome.PENDING,
            build_id=BUILD_ID,
            country_id=0,
            target_echo='{"fixture":true}',
            detail="post_returned_acceptance_not_yet_proven",
        )
        return NativeDomainSubmission(response=response, validation=payload)


class ResearchNativeDomainProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.context = NativeCapabilityContext(
            build_id=BUILD_ID,
            sdk_fingerprint="a" * 64,
            process_id=10,
            process_start_ticks="100",
            world_identity=20,
            instance_id=30,
            country_id=0,
        )
        self.store = NativeCapabilityStore(
            Path(self.temp.name) / "capabilities.sqlite3", self.context
        )
        from iag.stellaris.execution.tests.test_native_relation_graph import schema
        relation = schema()
        relation.update(build_id=BUILD_ID, sdk_fingerprint=self.context.sdk_fingerprint)
        relation.pop('schema_sha256')
        relation['schema_sha256'] = hashlib.sha256(json.dumps(relation,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        self.store.put_relation_schema(relation)
        self.client = Client()
        self.provider = ResearchNativeDomainProvider(
            self.client,
            self.store,
            operator=self.client.operator,
            token="b" * 64,
            area_for=lambda *_args: "physics",
            effect_timeout_seconds=0.2,
        )
        self.candidate = self.provider.register(validation())

    def execute_candidate(self, request_id="request-1", target=None, candidate=None):
        candidate = candidate or self.candidate
        return self.provider.execute(
            request_id=request_id,
            action_type=candidate.tool.action_type,
            country_id=0,
            target=target or candidate.target,
            candidate_id=candidate.candidate_id,
        )

    def test_one_complete_native_effect_promotes_through_capture(self) -> None:
        self.client.operator.state["capture"] = {"records": 10, "dropped": 0}
        self.client.after_submit["capture"] = {"records": 17, "dropped": 0}
        self.client.after_submit["post_invocations"] = 1
        result = self.execute_candidate()
        self.assertEqual(result.outcome, NativeRuntimeOutcome.CONFIRMED)
        self.assertEqual(self.store.get(self.candidate.candidate_id).phase, CapabilityPhase.LIVE_VERIFIED)
        self.assertEqual(self.client.validate_calls, 1)
        self.assertEqual(self.client.submit_calls, 1)

    def test_native_page_cursor_passes_invalid_slots_without_losing_later_candidates(self):
        def result(**kwargs):
            index=kwargs['candidate_index']
            return validation(valid=index!=0,status='native_valid' if index else 'native_invalid').model_copy(
                update={'candidate_index':index,'candidate_count':3})
        with patch.object(self.client,'validate_recovered_command',side_effect=result) as call:
            first=self.provider.candidate_page(action_type='start_research',country_id=0,
                offset=0,budget=2,limit=1,output=Path(self.temp.name)/'pages')
            self.assertEqual(first['evaluated'],2)
            self.assertEqual(first['next_offset'],2)
            self.assertEqual(len(first['candidates']),1)
            second=self.provider.candidate_page(action_type='start_research',country_id=0,
                offset=first['next_offset'],budget=2,limit=1,output=Path(self.temp.name)/'pages')
            self.assertIsNone(second['next_offset'])
            self.assertEqual([c.kwargs['candidate_index'] for c in call.call_args_list],[0,1,2])
        self.assertEqual(self.client.submit_calls,0)
        self.assertEqual(len(list((Path(self.temp.name)/'pages').glob('*/completed.json'))),3)

    def test_native_page_unknown_validation_is_not_reissued(self):
        with patch.object(self.client,'validate_recovered_command',side_effect=OSError('lost response')) as call:
            with self.assertRaises(OSError):
                self.provider.candidate_page(action_type='start_research',country_id=0,
                    offset=0,budget=2,limit=1,output=Path(self.temp.name)/'pages')
            self.assertTrue(self.provider.native_suspended)
            with self.assertRaisesRegex(ValueError,'isolated'):
                self.provider.candidate_page(action_type='start_research',country_id=0,
                    offset=0,budget=2,limit=1,output=Path(self.temp.name)/'pages')
        self.assertEqual(call.call_count,1)
        self.assertEqual(self.client.submit_calls,0)

    def test_semantic_provider_page_keeps_unreturned_and_budget_deferred_candidates_on_cursor(self):
        from types import SimpleNamespace
        from iag.stellaris.execution.native_runtime import NativeValidationNotStarted
        catalog=SimpleNamespace(semantic_validation_sources=('native_domain',),semantic_validation_batch_limit=16,
            native_candidate_commands=('research_technology_command',))
        rows=[]
        for index in range(3):
            value=validation(valid=index!=0,status='native_valid' if index else 'native_invalid').model_copy(
                update={'candidate_index':index,'candidate_count':8,
                    'decision_frame':NativeValidationFrame(batch_id='f'*64,request_id=f'page-{index}',
                        generation=index+8,idle_sequence=42,world_identity=20,game_date=42,frame_stable=True)})
            rows.append(({'candidate_index':index,'request_id':f'page-{index}'},value))
        rows.append(({'candidate_index':3,'request_id':'page-3'},NativeValidationNotStarted('budget',request_sent=True)))
        with patch.object(self.provider,'_candidate_catalog',return_value=catalog), patch(
                'phase2_capabilities.native_provider_page',return_value=tuple(rows)) as call:
            result=self.provider.candidate_page(action_type='start_research',country_id=0,
                offset=0,budget=4,limit=1,output=Path(self.temp.name)/'semantic-pages')
        self.assertEqual(call.call_count,1)
        self.assertEqual(call.call_args.args[4],(0,1,2,3))
        self.assertEqual(result['evaluated'],3)
        self.assertEqual(len(result['candidates']),1)
        self.assertEqual(result['next_offset'],2)
        self.assertEqual(self.client.validate_calls,0)
        self.assertEqual(self.client.submit_calls,0)
        self.assertFalse(result['domain_complete'])
        self.assertEqual(result['sources'][0]['candidate_service'],'NativeCandidateService')
        witness=result['sources'][0]['candidate_witness']
        self.assertEqual(witness['snapshot']['tick'],42)
        self.assertEqual(witness['values']['technology'],TECH)
        self.assertEqual(len({entry['tuple_sha256'] for entry in witness['witnesses'].values()}),1)
        self.assertIsNotNone(self.store.recipe('research_technology_command').native_tuple_source)

    def test_native_service_keeps_building_rows_and_reuses_only_recipe_not_old_parameters(self):
        from types import SimpleNamespace
        from iag.stellaris.execution.native_candidates import NativeCandidateService
        catalog=SimpleNamespace(semantic_validation_sources=('native_domain',),semantic_validation_batch_limit=16,
            native_candidate_commands=('add_buildable_to_queue_command',))
        rows=[]
        for index,(colony,zone,building) in enumerate(((0xaa000001,0xbb000002,'building_a'),
                                                      (0xcc000003,0xdd000004,'building_b'))):
            value=validation(command_name='add_buildable_to_queue_command',class_name='CAddBuildableToQueueCommand',
                identity=f'country=0;colony={colony};zone={zone};building={building};mode=new').model_copy(update={
                    'candidate_index':index,'candidate_count':2,
                    'decision_frame':NativeValidationFrame(batch_id='f'*64,request_id=f'page-{index}',
                        generation=index+8,idle_sequence=42,world_identity=20,game_date=42,frame_stable=True)})
            rows.append(({'candidate_index':index,'request_id':f'page-{index}'},value))
        self.provider.register(rows[0][1])
        original=NativeCandidateService.candidates
        calls=[]
        def observe(service,*args,**kwargs):
            calls.append((args,kwargs))
            return original(service,*args,**kwargs)
        with patch.object(self.provider,'_candidate_catalog',return_value=catalog), patch(
                'phase2_capabilities.native_provider_page',return_value=tuple(rows)), patch.object(
                NativeCandidateService,'candidates',observe):
            result=self.provider.candidate_page(action_type='build_building',country_id=0,
                offset=0,budget=2,limit=2,output=Path(self.temp.name)/'building-page')
            again=self.provider.candidate_page(action_type='build_building',country_id=0,
                offset=0,budget=2,limit=2,output=Path(self.temp.name)/'building-again')
        self.assertEqual(len(calls),2)
        self.assertTrue(result['domain_complete'])
        self.assertEqual([(c.target['colony_id'],c.target['zone_id'],c.target['building_id']) for c in result['candidates']],
                         [(0xaa000001,0xbb000002,'building_a'),(0xcc000003,0xdd000004,'building_b')])
        self.assertEqual([s['recipe_sha256'] for s in result['sources']], [s['recipe_sha256'] for s in again['sources']])
        self.assertEqual(self.store.recipe('add_buildable_to_queue_command').version,1)
        self.assertEqual([s['decision_frame']['generation'] for s in result['sources']], [8,9])
        self.assertEqual(self.client.submit_calls,0)
        for key,value in (('idle_sequence',43), ('batch_id','e'*64), ('world_identity',21),
                          ('game_date',43), ('request_id','other-request')):
            with self.subTest(changed_frame_field=key):
                changed=rows[1][1].model_copy(update={
                    'decision_frame':rows[1][1].decision_frame.model_copy(update={key:value})})
                with patch.object(self.provider,'_candidate_catalog',return_value=catalog), patch(
                        'phase2_capabilities.native_provider_page',return_value=(rows[0],(rows[1][0],changed))):
                    with self.assertRaisesRegex(ValueError,'crossed their exact invocation frame'):
                        self.provider.candidate_page(action_type='build_building',country_id=0,
                            offset=0,budget=2,limit=2,output=Path(self.temp.name)/('crossed-frame-'+key))

    def test_watch_command_page_retains_semantic_gaps_and_processes_later_native_results(self):
        from types import SimpleNamespace
        catalog=SimpleNamespace(semantic_validation_sources=('native_domain',),semantic_validation_batch_limit=16,
            native_candidate_commands=('research_technology_command',))
        rows=[]
        for index in range(2):
            value=validation().model_copy(update={'candidate_index':index,'candidate_count':2,
                'decision_frame':NativeValidationFrame(batch_id='f'*64,request_id=f'watch-{index}',
                    generation=index+8,idle_sequence=42,world_identity=20,game_date=42,frame_stable=True)})
            rows.append(({'candidate_index':index,'request_id':f'watch-{index}'},value))
        original=self.provider.register
        def register(value):
            if value.candidate_index == 0:
                raise ValueError('semantic source missing')
            return original(value)
        with patch.object(self.provider,'_candidate_catalog',return_value=catalog), patch(
                'phase2_capabilities.native_provider_page',return_value=tuple(rows)), patch.object(
                self.provider,'register',side_effect=register):
            output=Path(self.temp.name)/'watch-page'
            result=self.provider.command_candidate_page(command='research_technology_command',country_id=0,
                offset=0,budget=2,limit=2,output=output)
        self.assertEqual(result['evaluated'],2)
        self.assertEqual(len(result['candidates']),1)
        self.assertEqual(result['sources'][0]['candidate_service'],'NativeCandidateService')
        self.assertFalse(result['domain_complete'])
        self.assertEqual(result['rejected'][0]['status'],'resolver_gap')
        self.assertTrue((output/'watch-0-registration-gap.json').is_file())
        self.assertEqual(self.client.submit_calls,0)

    def test_research_reuses_status_frames_on_opposite_sides_of_post(self) -> None:
        def redundant_reader(_candidate):
            self.fail("Research must use the already observed native status frame")
        self.provider.effect_reader=redundant_reader
        result=self.execute_candidate()
        receipt=result.evidence["execution_receipt"]
        self.assertEqual(result.outcome, NativeRuntimeOutcome.CONFIRMED)
        self.assertEqual(receipt["effect_state_before"]["research_state"], [])
        self.assertEqual(receipt["effect_state_after"]["research_state"][0]["technology"], TECH)
        self.assertEqual(self.execute_candidate().outcome, NativeRuntimeOutcome.CONFIRMED)
        self.assertEqual(self.client.submit_calls, 1)

    def test_current_native_state_can_invalidate_candidate_before_post(self) -> None:
        self.client.validate_result = validation(
            status="native_invalid", valid=False, identity="country=0;technology=tech_other"
        )
        result = self.execute_candidate()
        self.assertEqual(result.outcome, NativeRuntimeOutcome.REJECTED)
        self.assertEqual(self.client.submit_calls, 0)
        self.assertEqual(self.store.get(self.candidate.candidate_id).phase, CapabilityPhase.CANDIDATE_GENERATED)

    def test_unknown_result_blocks_new_request(self) -> None:
        self.client.submit_error = OSError("timeout after write")
        self.assertEqual(self.execute_candidate().outcome, NativeRuntimeOutcome.PENDING)
        self.assertEqual(self.execute_candidate("request-2").outcome, NativeRuntimeOutcome.REJECTED)
        self.assertEqual(self.client.submit_calls, 1)
        reopened = NativeCapabilityStore(self.store.path, self.context)
        self.assertEqual(len(reopened.pending()), 1)
        target = ResearchTarget(area="physics", technology_id=TECH)
        action = PreparedAction(
            request_id="request-3", action_intent_id=self.candidate.candidate_id,
            application_id="research_strategy", action_type="start_research",
            target=target,
            candidate=CandidateIdentity.for_target(self.candidate.candidate_id, target),
            source_snapshot=SourceSnapshot(campaign_id="test", revision=1, save_sha256="c" * 64),
            authority=ExecutionAuthority(application_id="research_strategy", execution_authorized=True,
                granted_action_types=("start_research",), allowed_risk_classes=(ActionRisk.STATE_CHANGE,),
                actor_country_id=0),
        )
        with self.assertRaisesRegex(ValueError, "unresolved execution outcome"):
            self.provider.validate_action(action)

    def test_missing_dispatch_capture_does_not_promote(self) -> None:
        self.client.operator.capture.complete = False
        result = self.execute_candidate()
        self.assertEqual(result.evidence["capability_phase"], "accepted_unverified")
        self.assertEqual(self.store.get(self.candidate.candidate_id).phase, CapabilityPhase.ACCEPTED_UNVERIFIED)

    def test_session_acceptance_without_execute_sync_does_not_promote(self) -> None:
        self.client.operator.capture.phases = ("session_post", "session_accepted")
        result = self.execute_candidate()
        receipt = result.evidence["execution_receipt"]
        self.assertTrue(receipt["submitted"])
        self.assertFalse(receipt["execution_dispatch_observed"])
        self.assertEqual(self.store.get(self.candidate.candidate_id).phase, CapabilityPhase.ACCEPTED_UNVERIFIED)

    def test_execute_sync_without_session_acceptance_does_not_promote(self) -> None:
        self.client.operator.capture.phases = ("session_post", "execute_sync")
        result = self.execute_candidate()
        self.assertFalse(result.evidence["execution_receipt"]["submitted"])
        self.assertEqual(self.store.get(self.candidate.candidate_id).phase, CapabilityPhase.INDETERMINATE)

    def test_live_manifest_is_native_valid_before_effect_and_live_after(self) -> None:
        manifest = NativeRuntimeManifest(
            schema_version="iag.native_tool_manifest.v1",
            platform="linux-x86_64",
            game_version="4.5.2",
            build_id=BUILD_ID,
            tools=(),
        )
        before = self.provider.manifest(manifest).get("start_research")
        self.assertEqual(before.verification_state, "native_valid")
        self.assertEqual(before.candidate_ids, (self.candidate.candidate_id,))
        self.execute_candidate()
        after = self.provider.manifest(manifest).get("start_research")
        self.assertEqual(after.verification_state, "live_verified")

    def test_start_then_independently_observed_cancel(self) -> None:
        self.client.operator.state = session_state(active=True)
        cancel_validation = validation(
            command_name="cancel_research_technology_command",
            class_name="CCancelResearchTechnologyCommand",
        )
        self.client.validate_result = cancel_validation
        self.client.after_submit = session_state(active=False)
        cancel = self.provider.register(cancel_validation, area="physics")
        result = self.execute_candidate(candidate=cancel)
        self.assertEqual(result.outcome, NativeRuntimeOutcome.CONFIRMED)
        self.assertEqual(self.store.get(cancel.candidate_id).phase, CapabilityPhase.LIVE_VERIFIED)

    def test_exact_legacy_cancel_contract_is_replaced_not_relaxed(self) -> None:
        self.client.operator.state = session_state(active=True)
        cancel_validation = validation(
            command_name="cancel_research_technology_command",
            class_name="CCancelResearchTechnologyCommand",
        )
        self.provider.register(cancel_validation, area="physics")
        compiled = NativeRuntimeTool(
            action_type="stop_research", action_version=1,
            application_id="research_strategy", description="legacy cancel",
            risk_class="destructive_state_change",
            verification_state="build_validation_pending",
            parameters=(NativeRuntimeParameter(name="technology_id", parameter_type="string",
                required=True, description="technology", maximum_length=160),),
        )
        manifest = NativeRuntimeManifest(
            schema_version="iag.native_tool_manifest.v1", platform="linux-x86_64",
            game_version="4.5.2", build_id=BUILD_ID, tools=(compiled,),
        )
        resolved = self.provider.manifest(manifest).get("stop_research")
        self.assertEqual({p.name for p in resolved.parameters}, {"area", "technology_id"})
        self.assertEqual(resolved.verification_state, "native_valid")
        conflict = compiled.model_copy(update={"parameters": (*compiled.parameters,
            NativeRuntimeParameter(name="unexpected", parameter_type="string", required=True,
                description="conflict", maximum_length=8))})
        with self.assertRaisesRegex(ValueError, "conflicts with compiled action"):
            self.provider.manifest(manifest.model_copy(update={"tools": (conflict,)}))

    def test_broker_executes_start_then_cancel(self) -> None:
        backend = NativeRuntimeBackend(
            {"native_runtime_enabled": True},
            client_factory=lambda *_args, **_kwargs: self.client,
            capabilities=self.provider,
        )
        broker = ExecutionBroker(
            registry=builtin_action_registry(),
            backends=(backend,),
            application_action_types={
                "research_strategy": frozenset({"start_research", "stop_research"})
            },
            snapshot_validator=lambda _snapshot: None,
            candidate_validator=self.provider.validate_action,
        )

        def prepared(candidate, suffix):
            target = ResearchTarget(**candidate.target)
            return PreparedAction(
                request_id=f"broker-{suffix}",
                action_intent_id=candidate.candidate_id,
                application_id="research_strategy",
                action_type=candidate.tool.action_type,
                target=target,
                candidate=CandidateIdentity.for_target(candidate.candidate_id, target),
                source_snapshot=SourceSnapshot(
                    campaign_id="research-broker-test", revision=42,
                    save_sha256="d" * 64, game_date="42",
                ),
                authority=ExecutionAuthority(
                    application_id="research_strategy", execution_authorized=True,
                    granted_action_types=(candidate.tool.action_type,),
                    allowed_risk_classes=(ActionRisk(candidate.tool.risk_class),),
                    actor_country_id=0,
                ),
            )

        self.assertEqual(broker.execute(prepared(self.candidate, "start")).status, "confirmed_by_packet")
        self.client.operator.state = session_state(active=True)
        cancel_validation = validation(
            command_name="cancel_research_technology_command",
            class_name="CCancelResearchTechnologyCommand",
        )
        self.client.validate_result = cancel_validation
        self.client.after_submit = session_state(active=False)
        cancel = self.provider.register(cancel_validation, area="physics")
        self.assertEqual(broker.execute(prepared(cancel, "cancel")).status, "confirmed_by_packet")
        self.assertEqual(self.store.get(self.candidate.candidate_id).phase, CapabilityPhase.LIVE_VERIFIED)
        self.assertEqual(self.store.get(cancel.candidate_id).phase, CapabilityPhase.LIVE_VERIFIED)

    def test_ai_instance_registers_the_same_generic_contract_without_live_gate(self):
        original = self.candidate
        proof = validation(identity=f"country=16777219;technology={TECH}").model_copy(
            update={"country_id":16777219})
        foreign = self.provider.register(proof,area="physics")
        self.assertEqual(foreign.actor_country_id,16777219)
        self.assertEqual(self.store.contract_identity(original),self.store.contract_identity(foreign))
        self.assertEqual(foreign.phase,CapabilityPhase.NATIVE_VALID)
        tool=self.provider.manifest(self.client._manifest).get('start_research')
        self.assertTrue(tool.execution_available)
        self.assertEqual(tool.verification_state,'native_valid')
        self.assertEqual(self.client.submit_calls,0)

    def test_native_identity_cannot_validate_different_semantic_parameters(self):
        from iag.stellaris.execution.native_runtime import NativeProbeBinding
        forged=self.candidate.model_copy(update={
            'candidate_id':'e'*64,
            'bindings':(self.candidate.bindings[0],NativeProbeBinding(
                field='technology',storage_kind='definition_pointer',
                reference_type='CTechnology',value=0,text_value='different_technology'))})
        with self.assertRaisesRegex(ValueError,'candidate-bound'):
            self.store.validated(forged,validation())

    def test_building_candidate_uses_injected_effect_reader_and_checker(self) -> None:
        building_validation = validation(
            command_name="add_buildable_to_queue_command",
            class_name="CAddBuildableToQueueCommand",
            identity="country=0;colony=5;zone=6;building=building_foundry_1;mode=new",
        )
        self.client.validate_result = building_validation
        self.client.after_submit = session_state(active=False)
        self.client.operator.capture.correlation = {"kind": "unique_semantic_clone"}
        provider = ResearchNativeDomainProvider(
            self.client, self.store, operator=self.client.operator, token="b" * 64,
            effect_reader=lambda _candidate: list(self.client.effect_queue),
            effect_checker=lambda _candidate, before, after: after != before,
            effect_timeout_seconds=0.2,
        )
        candidate = provider.register(building_validation)
        result = provider.execute(
            request_id="building-1", action_type="build_building", country_id=0,
            target=candidate.target, candidate_id=candidate.candidate_id,
        )
        self.assertEqual(result.outcome, NativeRuntimeOutcome.CONFIRMED)
        self.assertEqual(result.evidence["execution_receipt"]["effect_observation_source"],
                         "building_native_save")
        self.assertEqual(self.store.get(candidate.candidate_id).phase, CapabilityPhase.LIVE_VERIFIED)

    def test_custom_runtime_reader_keeps_research_effect_source(self) -> None:
        provider = ResearchNativeDomainProvider(
            self.client, self.store, operator=self.client.operator, token="b" * 64,
            effect_reader=lambda _candidate: self.client.operator.status(),
            effect_checker=self.provider.effect_matches,
            effect_timeout_seconds=0.2,
        )
        result = provider.execute(
            request_id="runtime-reader-research", action_type="start_research",
            country_id=0, target=self.candidate.target,
            candidate_id=self.candidate.candidate_id,
        )
        self.assertEqual(result.outcome, NativeRuntimeOutcome.CONFIRMED)
        self.assertEqual(result.evidence["execution_receipt"]["effect_observation_source"],
                         "runtime_status")

    def test_unique_semantic_clone_does_not_promote_research(self) -> None:
        self.client.operator.capture.correlation = {"kind": "unique_semantic_clone"}
        result = self.execute_candidate()
        self.assertEqual(result.evidence["capability_phase"], "accepted_unverified")
        self.assertEqual(self.store.get(self.candidate.candidate_id).phase,
                         CapabilityPhase.ACCEPTED_UNVERIFIED)


if __name__ == "__main__":
    unittest.main()
