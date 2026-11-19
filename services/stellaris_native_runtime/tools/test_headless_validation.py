import unittest
import json
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch
from types import SimpleNamespace

from headless_validation import BUILD, CANCEL, START, Engine, HeadlessDayOperator, ScenarioPlanner, Validator, building_effect, main, recoverable_watch_read_failure, provider_candidate_window, headless
import test_phase2_capture_candidates as capture_tests


class ScenarioTests(unittest.TestCase):
    def test_capture_sdk_identity_is_checked_before_native_probe_or_authorization(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            catalog = SimpleNamespace(build_id="exact-build", sdk_fingerprint="a" * 64)
            header = dict(schema="iag.stellaris.command_probe.v4", kind="probe_started",
                pid=123, build_id=catalog.build_id, sdk_fingerprint=catalog.sdk_fingerprint,
                serialized_body_capture_enabled=True, update_clone_capture_enabled=True)
            validator = Validator.__new__(Validator)
            validator.engine = SimpleNamespace(run=root, manifest=dict(game=dict(pid=123),
                environment=dict(IAG_COMMAND_PROBE_CAPTURE_BODIES="1")))
            validator.log = root / "commands.jsonl"
            validator.metrics = Mock()
            validator.probe = Mock()
            validator.status = Mock()
            validator.catalog = catalog
            validator.log.write_text(json.dumps(header) + "\n")
            validator.verify_capture_identity()
            changes = ({"sdk_fingerprint": "b" * 64}, {"build_id": "other-build"},
                {"pid": 124}, {"kind": "command"}, {"schema": "old"},
                {"serialized_body_capture_enabled": False}, {"update_clone_capture_enabled": False})
            for change in changes:
                with self.subTest(change=change):
                    validator.log.write_text(json.dumps({**header, **change}) + "\n")
                    with patch("headless_validation.MeasuredClient") as client:
                        client.return_value.describe_recovered_commands.return_value = catalog
                        with self.assertRaisesRegex(ValueError, "before authorization"):
                            validator.bind()
                    validator.probe.assert_not_called()
                    validator.status.assert_not_called()

    def test_capture_preflight_does_not_require_probe_in_non_capture_mode(self):
        validator = Validator.__new__(Validator)
        validator.engine = SimpleNamespace(manifest=dict(environment={}))
        validator.verify_capture_identity()

    def test_watch_shares_only_proven_frozen_inputs_and_never_reuses_native_validity(self):
        from script_candidates.constraints import World
        with tempfile.TemporaryDirectory() as folder:
            capture=Path(folder)/'commands.jsonl';capture.write_text('{}\n')
            v=Validator.__new__(Validator)
            v.context=dict(pid=1,start_ticks=2,instance_id=3,sdk_fingerprint='sdk',world_identity=4,
                game_date=5,command_log=str(capture))
            v.watch_frontier=SimpleNamespace(rows={'command':{'routes':{'constraint_plan':{'available':True}}}})
            v.provider=Mock();v.provider.world.query_metrics={};v.provider.world.discovery_window=MagicMock()
            v.watch_revision=0;v.watch_cache={};v.watch_facts=World()
            frame=dict(instance_id=3,world_identity=4,game_date=5,post_invocations=0,paused=True)
            expensive_read=Mock(return_value=object());native_validate=Mock()
            def resolve(*args):
                v.watch_input_frame(frame)
                if 'input' not in v.watch_cache:
                    v.watch_cache['input']=expensive_read()
                native_validate()
                return {'assessment':{'status':'parameter_resolvable'},'execute':True}
            v._resolve_watch=resolve
            def tick():
                return v.resolve_watch({'command_name':'command'},Path(folder),0)
            tick();tick()
            self.assertEqual(expensive_read.call_count,1)
            self.assertEqual(native_validate.call_count,2)
            frame['post_invocations']+=1
            tick()
            self.assertEqual(expensive_read.call_count,2)
            capture.write_text('{}\n{}\n')
            tick()
            self.assertEqual(expensive_read.call_count,3)
            frame['game_date']+=24;v.context['game_date']=frame['game_date']
            tick()
            self.assertEqual(expensive_read.call_count,4)
            frame['instance_id']+=1;v.context['instance_id']=frame['instance_id']
            tick()
            self.assertEqual(expensive_read.call_count,5)
            capture.unlink()
            self.assertFalse(tick()['execute'])
            self.assertFalse(tick()['execute'])
            self.assertEqual(expensive_read.call_count,7)
            self.assertEqual(native_validate.call_count,8)

    def test_generic_execution_consumes_shared_pages_and_discards_snapshot_after_post(self):
        from iag.stellaris.execution.native_instances import InstanceSourceGap

        for missing in (False, True):
            with self.subTest(recipe_missing=missing), tempfile.TemporaryDirectory() as folder:
                v = Validator.__new__(Validator)
                v.args = SimpleNamespace(generic_rounds=1, catalog_rounds=0)
                v.output = Path(folder)
                (v.output/'executions').mkdir()
                v.sdk = {}; v.context = {'game_date':10}
                v.store = Mock(); v.provider = Mock(); v.engine = Mock(); v.broker = Mock()
                v.client = Mock()
                v.domain_provider = Mock()
                v.domain_provider.actor_control.return_value = {'country_id': 0, 'active': True}
                v.metrics = MagicMock(); v.results = []; v.gaps = []
                v.provider.native_suspended = False
                v.provider.submission_actor_domain.return_value = (0,)
                prototype = SimpleNamespace(command_name='command', construction_source='layout_population',
                    tool=SimpleNamespace(action_type='native_command'))
                v.store.contracts.return_value = [('native_valid',prototype)]
                v.store.variant_identity.return_value = 'variant'
                v.store.pending.return_value = ()
                v.store.candidates.side_effect = AssertionError('Historical candidates are not current domains')
                current = SimpleNamespace(command_name='command',candidate_id='current',actor_country_id=0,
                    phase=SimpleNamespace(value='execution_observed'))
                v.store.get.return_value = current
                v.provider.prepare.return_value = current
                v.discover_generic = lambda operator, directory: directory.mkdir()
                state = {'paused':True,'pause_owned':True,'game_date':10}
                operator = Mock(); operator.status.return_value = state
                snapshot = object()
                v.provider.candidate_snapshot.return_value = snapshot
                if missing:
                    v.provider.candidate_snapshot.side_effect = InstanceSourceGap('instantiation_gap:recipe_missing')
                page = {'targets':[{'object':7},{'object':8}], 'next_cursor':None,
                    'next_offset':None,'continuation_domain':'a'*64,'domain_status':'parameter_resolvable',
                    'variant_gaps':[]}
                result = SimpleNamespace(run_id='one-post',model_dump=lambda **_: {'status':'execution_observed'})
                with patch('headless_validation.PhaseTwoOperator',return_value=operator), \
                        patch('iag.stellaris.execution.native_instances.current_variant_targets',return_value=page) as pages, \
                        patch('headless_validation.ownership_and_snapshot',return_value={}), \
                        patch('headless_validation.effect_already_satisfied',return_value=False), \
                        patch('headless_validation.dispatch_via_broker',return_value=result) as dispatch:
                    v.generic_capabilities()
                if missing:
                    pages.assert_not_called(); dispatch.assert_not_called()
                    v.domain_provider.actor_control.assert_not_called()
                    self.assertEqual(v.gaps[0]['reason'],'instantiation_gap:recipe_missing')
                else:
                    self.assertIs(pages.call_args.args[1],snapshot)
                    v.provider.prepare.assert_called_once_with(action_type='native_command',country_id=0,
                        target={'object':7},operator=operator)
                    dispatch.assert_called_once()
                    v.domain_provider.actor_control.assert_called_once_with(0, operation='actor_claim')
                    self.assertEqual(len(v.results),1)
                v.store.candidates.assert_not_called()
                v.provider.world.references.assert_not_called()
                operator.resume.assert_called_once()

    def test_native_provider_watch_page_keeps_budget_tail_and_consumes_all_completed_results(self):
        validator=Validator.__new__(Validator)
        validator.watch_frontier=SimpleNamespace(rows={START:{'routes':{'native_domain':{'available':True}}}})
        validator.watch_search={};validator.args=SimpleNamespace(candidates=4,country=0)
        validator.watch_operator=Mock();validator.domain_provider=Mock();validator.watch_runner=Mock()
        validator.watch_operator.catalog=SimpleNamespace(semantic_validation_sources=('native_domain',))
        validator.watch_runner.intent_allowed.side_effect=[False,True,True]
        candidates=[SimpleNamespace(candidate_id=str(i),phase=SimpleNamespace(value='native_valid'),
            target={'technology_id':str(i)},construction_source='native_domain',
            model_dump=lambda **_: {'construction_source':'native_domain'}) for i in range(3)]
        validator.domain_provider.command_candidate_page.return_value = dict(candidates=candidates,
            sources=[{'candidate_service':'NativeCandidateService'}]*3, evaluated=3,
            next_offset=3, candidate_count=8, domain_complete=False, domain_status='parameter_resolvable',
            rejected=[dict(candidate_index=3,status='not_started',reason='native budget')])
        with tempfile.TemporaryDirectory() as folder:
            result=validator._resolve_watch({'command_name':START},Path(folder),0)
        self.assertEqual(result['assessment']['native_is_valid_calls'],3)
        validator.domain_provider.register.assert_not_called()
        self.assertEqual(validator.domain_provider.command_candidate_page.call_args.kwargs['command'],START)
        self.assertEqual(validator.domain_provider.command_candidate_page.call_args.kwargs['budget'],4)
        self.assertEqual(validator.watch_search[START]['provider_offset'],3)
        self.assertEqual(validator.watch_search[START]['provider_count'],8)
        self.assertIs(result['candidate'],candidates[1])
        self.assertTrue(result['execute'])
        validator.watch_operator.probe_provider.assert_not_called()
        validator.watch_operator.probe_provider_candidates.assert_not_called()

    def test_gap_budget_deferral_records_unknown_without_stopping_other_work(self):
        from iag.stellaris.execution.capability_gaps import ObservationBudgetExceeded
        validator = Validator.__new__(Validator)
        validator.catalog = SimpleNamespace(sdk_fingerprint='exact-sdk')
        validator.gap_ledger = Mock()
        validator.gap_ledger.ingest.side_effect = [ObservationBudgetExceeded(65, 64), 2]
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)/'large-report.json'
            source.write_bytes(b'original evidence')
            self.assertEqual(validator.ingest_gap_observation(source), 0)
            evidence = json.loads(source.with_name(source.name+'.gap-ingestion-deferred.json').read_text())
            self.assertFalse(evidence['source_sdk_verified'])
            self.assertFalse(evidence['native_request_outcome_inferred'])
            self.assertIsNone(evidence['source_sha256'])
            self.assertTrue(evidence['prior_observations_retained'])
            self.assertEqual(source.read_bytes(), b'original evidence')
            self.assertEqual(validator.ingest_gap_observation(Path(folder)/'next.json'), 2)

    def test_gap_budget_policy_does_not_swallow_identity_json_or_native_errors(self):
        validator = Validator.__new__(Validator)
        validator.catalog = SimpleNamespace(sdk_fingerprint='exact-sdk')
        validator.gap_ledger = Mock()
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)/'refused.json'
            for error in (ValueError('Observation Build/SDK differs'),
                    json.JSONDecodeError('incomplete', '{', 0), RuntimeError('native outcome unknown')):
                with self.subTest(error=str(error)):
                    validator.gap_ledger.ingest.side_effect = error
                    with self.assertRaises(type(error)):
                        validator.ingest_gap_observation(source)
            self.assertFalse(source.with_name(source.name+'.gap-ingestion-deferred.json').exists())

    def test_frozen_non_gameplay_watch_is_logically_evaluated_without_native_calls(self):
        v = Validator.__new__(Validator)
        result = v.resolve_watch({'command_name': 'chat_message', 'operation_domain': 'session'}, None, 1)
        self.assertEqual(result['assessment']['status'], 'not_gameplay')
        self.assertEqual(result['assessment']['native_is_valid_calls'], 0)

    def test_daily_discovery_reuses_watch_operator_and_never_applies_scene(self):
        state = dict(world_identity=1, instance_id=2, game_date=3, country_id=4, paused=True)
        v = Validator.__new__(Validator)
        v.args = SimpleNamespace(daily_discovery=True)
        v.context = dict(pid=5, world_identity=1, instance_id=2)
        v.catalog = SimpleNamespace(sdk_fingerprint="exact-sdk")
        v.discovery_state = {"types": {}}
        v.watch_operator = Mock()
        v.watch_operator.status.return_value = state
        v.discover_catalog, v.discover_generic = Mock(), Mock()
        v.frontier = None
        with tempfile.TemporaryDirectory() as folder:
            v.output = Path(folder)
            v.discover_watch_day(state, 7)
            v.discover_catalog.assert_called_once_with(v.watch_operator,
                Path(folder)/"daily-discovery/day-000007/catalog")
            v.discover_generic.assert_called_once_with(v.watch_operator,
                Path(folder)/"daily-discovery/day-000007/natural", include_sdk=False)
            self.assertFalse(json.loads((Path(folder)/"daily-discovery/day-000007/completed.json").read_text())["scenario_suggestion_applied"])
            v.watch_operator.status.return_value = dict(state, game_date=4)
            with self.assertRaisesRegex(RuntimeError, "world/date boundary"):
                v.discover_watch_day(state, 8)
            self.assertFalse((Path(folder)/"daily-discovery/day-000008/completed.json").exists())

    def test_continuous_requires_daily_playable_mode_before_launch(self):
        for flag in ("--continuous", "--daily-discovery"):
            with patch("sys.argv", ["headless_validation", "--run-dir", "unused", "--output", "unused",
                    "--sdk", "unused.json", flag]), patch("headless_validation.headless.start") as start:
                with self.assertRaises(SystemExit):
                    main()
                start.assert_not_called()

    def test_body_research_cli_cannot_arm_an_existing_process(self):
        for option in ("--capture-command-bodies", "--serialized-body-research"):
            with self.subTest(option=option), patch("sys.argv", ["headless_validation", "--run-dir", "unused",
                    "--output", "unused", "--sdk", "unused.json", option]), patch("headless_validation.headless.start") as start:
                with self.assertRaises(SystemExit):
                    main()
                start.assert_not_called()

    def test_provider_bound_is_checked_before_a_candidate_can_be_consumed(self):
        for count in (-1, 17):
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, "candidate bound"):
                next(provider_candidate_window(lambda _:SimpleNamespace(candidate_count=count, native_is_valid=True), 0, 4))

    def test_provider_domain_shrink_wraps_in_the_same_day_without_raising_call_budget(self):
        calls = []
        def probe(index):
            calls.append(index)
            return SimpleNamespace(candidate_count=2, native_is_valid=index==0)
        rows = []
        for index, result in provider_candidate_window(probe,14,4):
            rows.append(index)
            if result.native_is_valid:
                break
        self.assertEqual(rows,[14,0])
        self.assertEqual(calls,[14,0])
        calls.clear()
        self.assertEqual([index for index,_ in provider_candidate_window(probe,14,1)],[14])
        self.assertEqual(len(calls),1)

    def test_provider_wrap_visits_new_candidate_once_and_never_duplicates_small_domains(self):
        def probe(index):
            return SimpleNamespace(candidate_count=3,native_is_valid=index==2)
        self.assertEqual([i for i,_ in provider_candidate_window(probe,14,4)],[14,0,1,2])
        self.assertEqual([i for i,_ in provider_candidate_window(lambda _:SimpleNamespace(candidate_count=1),0,4)],[0])
        self.assertEqual([i for i,_ in provider_candidate_window(lambda _:SimpleNamespace(candidate_count=0),14,4)],[14])
    def test_destructive_headless_test_checkpoints_exact_world_before_post(self):
        from iag.stellaris.execution.tests.test_native_capabilities import candidate
        validator = Validator.__new__(Validator)
        before = {'world_identity':20,'instance_id':30,'country_id':0,'game_date':42,'paused':True}
        validator.status = Mock(return_value=before)
        with tempfile.TemporaryDirectory() as folder:
            validator.output = Path(folder)
            save = Path(folder)/'actual.sav'
            save.write_bytes(b'actual native save fixture')
            validator.engine = SimpleNamespace(snapshot=Mock(return_value=save))
            validator.checkpoint_test_intent(candidate(),'unique-request')
            row = json.loads((Path(folder)/'test-checkpoints/unique-request.json').read_text())
            self.assertEqual(row['sha256'],__import__('hashlib').sha256(save.read_bytes()).hexdigest())
            self.assertFalse(row['post_invoked'])
            validator.status = Mock(side_effect=[before,dict(before,game_date=43)])
            with self.assertRaisesRegex(RuntimeError,'World/date changed'):
                validator.checkpoint_test_intent(candidate(),'refused')
            self.assertFalse((Path(folder)/'test-checkpoints/refused.json').exists())
    def test_new_research_area_uses_current_native_state_or_verified_content_not_initial_save_only(self):
        from script_candidates.content import Content
        from script_candidates.syntax import Node
        validator=Validator.__new__(Validator);validator.areas={};validator.knowledge=None
        for index,area in enumerate(("physics","society","engineering")):
            technology=f"new_{index}"
            self.assertEqual(validator.area_for(technology,"native_valid",{
                "game_date":42,"research_state":[{"area":index,"technology":technology}]}),area)
            self.assertEqual(validator.area_evidence[technology][0]["source"],"current_native_research_state")
        content=Content(entries={("technology","rolled_later"):Node("rolled_later",children=(Node("area",value="society"),))})
        content.freeze();validator.knowledge=SimpleNamespace(content=content)
        self.assertEqual(validator.area_for("rolled_later","native_valid",{}),"society")
        self.assertEqual(validator.area_evidence["rolled_later"][0]["content_fingerprint"],content.fingerprint)
        for state in ({},{"research_state":[{"area":True,"technology":"missing"}]},
                      {"research_state":[{"area":3,"technology":"missing"}]}):
            with self.subTest(state=state),self.assertRaises(ValueError):validator.area_for("missing","native_valid",state)
        self.assertEqual(validator.area_for("rolled_later","\x13trigger_yes\x13 \x13physics|1 Scientific Method",{}),"society")
        self.assertNotIn("native_candidate_reason", {r["source"] for r in validator.area_evidence["rolled_later"]})
        with self.assertRaisesRegex(ValueError,"No observed research area"):
            validator.area_for("missing","\x13trigger_yes\x13 \x13physics|1 Scientific Method",{})
        validator.areas['rolled_later']='engineering'
        with self.assertRaisesRegex(ValueError,"disagree"):
            validator.area_for("rolled_later","",{})
        with self.assertRaisesRegex(ValueError,"disagree"):
            validator.area_for("new_0","native_valid",{"research_state":[{"area":1,"technology":"new_0"}]})
    def test_native_valid_with_unresolved_semantics_does_not_abort_other_provider_candidates(self):
        for all_missing in (False,True):
            with self.subTest(all_missing=all_missing),tempfile.TemporaryDirectory() as folder:
                validator=Validator.__new__(Validator)
                validator.watch_frontier=SimpleNamespace(rows={START:{"routes":{"native_domain":{"available":True}}}})
                validator.watch_search={};validator.args=SimpleNamespace(candidates=4,country=0)
                validator.watch_operator=Mock();validator.domain_provider=Mock();validator.watch_runner=Mock()
                validator.watch_runner.intent_allowed.return_value=True
                candidate=SimpleNamespace(candidate_id="ok",phase=SimpleNamespace(value="native_valid"),
                    target={"technology_id":"known"},construction_source="native_domain",
                    model_dump=lambda **_: {'construction_source':'native_domain'})
                validator.domain_provider.command_candidate_page.return_value = dict(
                    candidates=[] if all_missing else [candidate], sources=[], evaluated=2, next_offset=None,
                    candidate_count=2, domain_status='instantiation_gap:domain_incomplete', domain_complete=False,
                    service_gap='semantic_source_unresolved',
                    rejected=[dict(candidate_index=0,status='resolver_gap',reason='Missing semantic source')])
                result=validator._resolve_watch({"command_name":START},Path(folder),0)
                self.assertEqual(result["assessment"]["native_is_valid_calls"],2)
                self.assertEqual((Path(folder)/START/"current-provider-page.json").is_file(),True)
                if all_missing:
                    self.assertEqual(result["assessment"]["status"],"resolver_gap")
                    self.assertNotIn("candidate",result)
                else:
                    self.assertIs(result["candidate"],candidate)
                    self.assertTrue(result["execute"])
                self.assertEqual(validator.watch_search[START]["provider_offset"],0)
    def test_galaxy_view_setup_uses_existing_control_without_advancing_time_or_speed(self):
        before={"view":"system 125","days":20,"date":"2200.01.01","clock":{"paused":True,"speed":3}}
        after=dict(before,view="galaxy")
        with tempfile.TemporaryDirectory() as folder:
            engine=Engine.__new__(Engine);engine.output=Path(folder);engine.manifest={"game":{"pid":42}}
            engine.control=Mock(side_effect=["ok view galaxy",after])
            self.assertEqual(engine.establish_galaxy_view(before),after)
            self.assertEqual([call.args[0] for call in engine.control.call_args_list],["view galaxy","state"])
            engine.control.reset_mock()
            self.assertEqual(engine.establish_galaxy_view(after),after)
            engine.control.assert_not_called()
        for altered in (dict(after,days=21),dict(after,clock={"paused":False,"speed":3}),dict(after,view="unknown")):
            with tempfile.TemporaryDirectory() as folder:
                engine.output=Path(folder);engine.control=Mock(side_effect=["ok",altered])
                with self.assertRaisesRegex(RuntimeError,"clock changes"):engine.establish_galaxy_view(before)
                self.assertEqual(engine.control.call_count,2)
        with self.assertRaisesRegex(RuntimeError,"known frozen"):engine.establish_galaxy_view(dict(before,view="unknown"))
    def test_unconfirmed_native_camera_change_has_no_external_input_fallback(self):
        before={"view":"system 133","days":20,"ticks":200,"date":"2200.01.01",
            "clock":{"paused":True,"speed":3},"input":{"keys":[],"buttons":[]}}
        with tempfile.TemporaryDirectory() as folder:
            engine=Engine.__new__(Engine);engine.output=Path(folder);engine.manifest={"game":{"pid":42}}
            engine.control=Mock(side_effect=["ok view system 133",before])
            with self.assertRaisesRegex(RuntimeError,"clock changes"):
                engine.establish_galaxy_view(before)
            self.assertEqual([c.args[0] for c in engine.control.call_args_list],
                ["view galaxy","state"])
    def test_headless_pause_uses_one_native_post_then_checks_state(self):
        engine=Engine.__new__(Engine)
        for paused in (True,False):
            after={"screen":"game","clock":{"paused":paused}}
            engine.control=Mock(side_effect=["ok pause post_returned_verify_state","ok tick",after])
            self.assertEqual(engine.set_paused(paused),after)
            self.assertEqual([c.args[0] for c in engine.control.call_args_list],
                ["pause on" if paused else "pause off","tick 2","state"])
        for reply in ("error pause denied","error pause outcome_unknown",TimeoutError("lost reply")):
            engine.control=Mock(side_effect=[reply])
            with self.assertRaises((RuntimeError,TimeoutError)):
                engine.set_paused(True)
            self.assertEqual(engine.control.call_count,1)
        engine.control=Mock(side_effect=["ok pause post_returned_verify_state","ok tick",
            {"screen":"game","clock":{"paused":False}}])
        with self.assertRaisesRegex(RuntimeError,"not confirmed; no retry"):
            engine.set_paused(True)
        self.assertEqual(engine.control.call_count,3)
    def test_recovery_classifies_only_read_confirmation_failures_not_unknown_native_operations(self):
        for detail in ("runtime_response_timeout","runtime_request_active"):
            self.assertTrue(recoverable_watch_read_failure(RuntimeError(
                "No current single-player research status: "+detail)))
        for detail in ("runtime_request_active","Post runtime_response_timeout", "Native Watch validation exception; isolate engine"):
            self.assertFalse(recoverable_watch_read_failure(RuntimeError(detail)))
    def test_unobserved_parameter_variant_does_not_hide_a_later_executable_scope(self):
        import test_headless_frontier as fixtures
        from headless_frontier import CatalogFrontier
        document=fixtures.sdk(fixtures.command(fields=[fixtures.field(),fixtures.field("setting","bool",32)]))
        frontier=CatalogFrontier(document,fixtures.catalog(document))
        world=Mock();plan=fixtures.service_plan(frontier,"alpha_command",fixtures.SCENARIO,fixtures.CONTEXT,world=world,candidate_limit=2)
        with tempfile.TemporaryDirectory() as folder:
            v=Validator.__new__(Validator);v.context=dict(fixtures.CONTEXT);v.sdk=document;v.catalog=fixtures.catalog(document)
            v.watch_frontier=frontier;v.watch_cache={};v.watch_facts=Mock();v.knowledge=Mock();v.watch_search={};v.watch_domains={}
            v.watch_runner=Mock();v.watch_runner.intent_allowed.return_value=True
            v.args=SimpleNamespace(country=0,candidates=2);v.provider=Mock(world=world);v.provider.actor_types.return_value=()
            v.watch_operator=Mock()
            v.provider.submission_gap.return_value=None;v.store=Mock();v.client=Mock()
            v.store.recipe.return_value=None
            from iag.stellaris.execution.tests.test_native_capabilities import context
            v.store.context=context()
            result=v.client.validate_constraint_candidate.return_value
            result.status="native_valid";result.native_is_valid=True;result.model_dump.return_value={"native_is_valid":True}
            v.provider.learn_candidate_recipe.return_value={'status':'recipe_recovered','version':1}
            candidates=[SimpleNamespace(candidate_id="unobserved",command_name='alpha_command',actor_country_id=0,construction_source="layout_population",phase=SimpleNamespace(value="candidate_generated")),
                SimpleNamespace(candidate_id="observed",command_name='alpha_command',actor_country_id=0,construction_source="layout_population",phase=SimpleNamespace(value="native_valid"))]
            with patch("headless_validation.register_candidate",side_effect=[candidates[0],candidates[1],candidates[0],candidates[1]]), \
                    patch("headless_frontier.plan_constraints",return_value=plan), \
                    patch("headless_validation.has_effect_query",side_effect=lambda c:c.candidate_id=="observed"), \
                    patch("headless_validation.ownership_and_snapshot",return_value={}), \
                    patch("headless_validation.effect_already_satisfied",return_value=False):
                ready=v._resolve_watch({"command_name":"alpha_command"},Path(folder),0)
            self.assertEqual(ready["candidate"].candidate_id,"observed")
            self.assertTrue(ready["execute"])
            self.assertEqual(v.client.validate_constraint_candidate.call_count, 2)
            self.assertEqual(v.provider.learn_candidate_recipe.call_count,2)
            self.assertEqual(len(list(Path(folder).rglob('*-relation-learning.json'))),2)
    def test_completed_prerequisite_is_not_a_watch_intent_but_unknown_other_callers_still_fence(self):
        validator=Validator.__new__(Validator);validator.store=Mock()
        rows=[{"request_id":"scenario-setup-known","phase":"live_verified"},
              {"request_id":"watch-known","phase":"live_verified"},
              {"request_id":"ordinary-app-unknown","phase":"indeterminate"}]
        validator.store.request_history.return_value=rows
        self.assertEqual(validator.watch_request_history(),tuple(rows[1:]))
        self.assertEqual(validator.store.request_history.return_value,rows)
    def test_positive_recipe_learning_is_evidence_not_an_admission_gate_and_keeps_transport_faults_visible(self):
        validator=Validator.__new__(Validator);validator.store=Mock();validator.provider=Mock()
        candidate=SimpleNamespace(candidate_id='exact',command_name='alpha_command',phase='native_valid')
        validation=SimpleNamespace(native_is_valid=True)
        operator=object()
        with tempfile.TemporaryDirectory() as folder:
            first=Path(folder)/'first-completed.json'
            validator.provider.learn_candidate_recipe.return_value={'status':'recipe_recovered','version':2}
            result=validator.learn_validated_recipe(candidate,validation,operator,first)
            self.assertEqual(result['version'],2)
            validator.provider.learn_candidate_recipe.assert_called_once_with(candidate,validation,operator,first,cache=None)
            validator.watch_operator=operator;validator.watch_cache={}
            validator.learn_validated_recipe(candidate,validation,operator,Path(folder)/'watch-completed.json')
            self.assertIs(validator.provider.learn_candidate_recipe.call_args.kwargs['cache'],validator.watch_cache)
            validator.learn_validated_recipe(candidate,validation,object(),Path(folder)/'other-completed.json')
            self.assertIsNone(validator.provider.learn_candidate_recipe.call_args.kwargs['cache'])
            saved=json.loads((Path(folder)/'first-relation-learning.json').read_text())
            self.assertEqual(saved['validation_evidence'],str(first))
            self.assertEqual(saved['candidate_id'],'exact')
            validator.provider.learn_candidate_recipe.side_effect=ValueError('snapshot relation incomplete')
            gap=validator.learn_validated_recipe(candidate,validation,operator,Path(folder)/'gap-completed.json')
            self.assertEqual(gap,{'status':'recipe_unresolved','reason':'snapshot relation incomplete'})
            self.assertEqual(candidate.phase,'native_valid')
            validator.provider.learn_candidate_recipe.side_effect=RuntimeError('native timeout, outcome uncertain')
            with self.assertRaisesRegex(RuntimeError,'outcome uncertain'):
                validator.learn_validated_recipe(candidate,validation,operator,Path(folder)/'fault-completed.json')
            self.assertFalse((Path(folder)/'fault-relation-learning.json').exists())
            with self.assertRaisesRegex(ValueError,'native-positive'):
                validator.learn_validated_recipe(candidate,SimpleNamespace(native_is_valid=False),operator,first)
            validator.store.relation_schema.return_value=None
            self.assertEqual(validator.learn_validated_recipe(candidate,validation,operator,first)['status'],'recipe_missing')
    def test_forced_retirement_requires_exact_checkpoint_and_unchanged_owned_pid(self):
        for digest,expected in ((None,None),("wrong",None),("exact",9)):
            with self.subTest(digest=digest),tempfile.TemporaryDirectory() as folder:
                engine=Engine.__new__(Engine)
                engine.run=Path(folder)/"run";engine.output=Path(folder);engine.reload_count=0
                engine.manifest={"game":{"pid":17,"exe":"/game/stellaris"},
                    "game_sha256":headless.EXACT_BUILDS["4.5.2"][0],
                    "build_id":headless.EXACT_BUILDS["4.5.2"][1],
                    "libraries":["/lib/headless.so","/lib/ogas.so","/lib/command-probe.so"]}
                engine.metrics=MagicMock();engine.refresh=Mock();engine.ready=Mock()
                sequence=[None,None,FileNotFoundError()] if expected else [None]
                with patch("headless_validation.headless.check_process",side_effect=sequence), \
                        patch("headless_validation.headless.stop"),patch("headless_validation.headless.start") as launch, \
                        patch("headless_validation.headless.sha256",return_value="exact"), \
                        patch("headless_validation.time.monotonic",side_effect=[0,31,32,33]), \
                        patch("headless_validation.signal.SIGKILL",9,create=True),patch("headless_validation.os.kill") as kill:
                    if expected:
                        engine.reload(Path(folder)/"save.sav",continuation_sha256=digest)
                        kill.assert_called_once_with(17,9)
                        launch.assert_called_once()
                    else:
                        with self.assertRaisesRegex(RuntimeError,"no verified continuation"):
                            engine.reload(Path(folder)/"save.sav",continuation_sha256=digest)
                        kill.assert_not_called();launch.assert_not_called()
    def test_lost_step_receipt_is_reconciled_by_date_never_second_step(self):
        engine=Engine.__new__(Engine)
        engine.control=Mock(side_effect=[{"days":10},TimeoutError("lost reply"),
            {"days":11,"clock":{"paused":True}}])
        engine.metrics=MagicMock();engine.snapshot=Mock();engine.manifest={"game":{"pid":17}}
        with tempfile.TemporaryDirectory() as folder:
            engine.output=Path(folder)
            result=engine.advance(1,persist=False)
            self.assertTrue(result["confirmation_recovered"])
            self.assertEqual(sum(c.args==("step 1",) for c in engine.control.call_args_list),1)
            record=json.loads(next(Path(folder).glob("step-*/completed.json")).read_text())
            self.assertFalse(record["step_replayed"])

    def test_unresponsive_or_unchanged_step_is_unknown_not_retried(self):
        for observations in ([TimeoutError("offline")]*3,[{"days":10,"clock":{"paused":True}}]):
            engine=Engine.__new__(Engine)
            engine.control=Mock(side_effect=[{"days":10},TimeoutError("lost reply"),*observations])
            engine.metrics=MagicMock();engine.manifest={"game":{"pid":17}}
            with tempfile.TemporaryDirectory() as folder:
                engine.output=Path(folder)
                with self.assertRaisesRegex(RuntimeError,"no automatic step replay"):
                    engine.advance(1,persist=False)
                self.assertEqual(sum(c.args==("step 1",) for c in engine.control.call_args_list),1)
                record=json.loads(next(Path(folder).glob("step-*/uncertain.json")).read_text())
                self.assertIn(record["classification"],{"runtime_unresponsive","step_not_observed_no_retry"})

    def test_read_timeout_can_restore_exact_save_with_pending_intent_suppression(self):
        import hashlib
        from headless_watch import HISTORY_SCHEMA
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);checkpoint=root/"checkpoint";checkpoint.mkdir()
            save=root/"native.sav";save.write_bytes(b"exact saved fixture")
            digest=hashlib.sha256(save.read_bytes()).hexdigest()
            history={"schema":HISTORY_SCHEMA,"save_sha256":digest,"next_tick":4,"source_evidence":"old",
                "build_id":"b","sdk_fingerprint":"s","effective_content_identity":"c","actor_country_id":0,
                "search_cursors":{},"intents":[]}
            (checkpoint/"intent-history.json").write_text(json.dumps(history))
            identity = dict(pid=17,start_ticks='19',world_identity=11,instance_id=23)
            (checkpoint/"continuation-save.json").write_text(json.dumps({"path":str(save),"sha256":digest,
                "session_identity":identity,"logical_tick":4,"post_counter":9,"recorded_ns":12}))
            validator=Validator.__new__(Validator)
            validator.output=root;validator.args=SimpleNamespace(watch_days=10,watch_intent_history=None)
            validator.watch_runner=SimpleNamespace(last_checkpoint=checkpoint,first_tick=0,total_days=4)
            validator.context=identity;validator.engine=Mock();validator.watch_operator=Mock()
            validator.catalog=SimpleNamespace(build_id='b',sdk_fingerprint='s')
            validator.native_incidents={};validator.recovery_root=root/'incident-recovery'
            validator.engine.run=root/"recovered-engine"
            validator.store=Mock();validator.store.request_history.return_value=[{
                "command_name":"op","request_id":"unconfirmed","phase":"indeterminate",
                "acceptance_intent_key":"b"*64}]
            validator._run_playable_once=Mock(side_effect=[RuntimeError(
                "No current single-player research status: runtime_request_active"),{"done":True}])
            validator.bind=Mock(side_effect=lambda:setattr(validator,"context",{"world_identity":22}))
            validator.load_rule_knowledge=Mock()
            self.assertEqual(validator.run_playable(),{"done":True})
            validator.engine.reload.assert_called_once_with(save,continuation_sha256=digest)
            self.assertEqual(validator.args.watch_days,6)
            pending=validator.args.watch_intent_history["intents"]
            self.assertEqual(pending,[{"command_name":"op","phase":"pending","intent_key":"b"*64,
                "request_ids":["unconfirmed"]}])
            record=json.loads((root/"recovery-1/completed.json").read_text())
            self.assertEqual(record["old_context"]["world_identity"],11)
            self.assertEqual(record["new_context"]["world_identity"],22)
            self.assertFalse(record["step_or_post_replayed"])

    def test_unconfirmed_step_cannot_trigger_old_save_reload_even_if_native_is_isolated(self):
        from headless_validation import UncertainHeadlessStep
        with tempfile.TemporaryDirectory() as folder:
            validator=Validator.__new__(Validator)
            validator.output=Path(folder)
            validator.args=SimpleNamespace(watch_days=3,watch_intent_history=None)
            validator.engine=Mock()
            validator.provider=Mock(native_suspended=True)
            validator.client=Mock(request_diagnostics=[{'classification':'in_native_call'}])
            validator._run_playable_once=Mock(side_effect=UncertainHeadlessStep('unconfirmed Step'))
            with self.assertRaisesRegex(UncertainHeadlessStep,'unconfirmed Step'):
                validator.run_playable()
            validator.engine.reload.assert_not_called()
            self.assertFalse(recoverable_watch_read_failure(UncertainHeadlessStep('unconfirmed Step')))

    def test_unknown_native_watch_completion_isolated_without_another_probe(self):
        import test_headless_frontier as fixtures
        from headless_frontier import CatalogFrontier
        document=fixtures.sdk()
        frontier=CatalogFrontier(document,fixtures.catalog(document))
        world=Mock()
        plan=fixtures.service_plan(frontier,"alpha_command",fixtures.SCENARIO,fixtures.CONTEXT,world=world,candidate_limit=1)
        with tempfile.TemporaryDirectory() as folder:
            validator=Validator.__new__(Validator)
            validator.context=dict(fixtures.CONTEXT);validator.sdk=document;validator.catalog=fixtures.catalog(document)
            validator.watch_frontier=frontier;validator.watch_cache={};validator.watch_facts=Mock();validator.knowledge=Mock()
            validator.watch_search={};validator.watch_domains={};validator.watch_runner=Mock();validator.watch_runner.intent_allowed.return_value=True
            validator.args=SimpleNamespace(country=0,candidates=2);validator.provider=Mock(world=world)
            validator.watch_operator=Mock()
            validator.provider.actor_types.return_value=();validator.store=Mock();validator.client=Mock()
            from iag.stellaris.execution.tests.test_native_capabilities import context
            validator.store.context=context()
            validator.client.validate_constraint_candidate.side_effect=TimeoutError("reply lost")
            candidate=SimpleNamespace(candidate_id="fresh",actor_country_id=0,construction_source="layout_population")
            with patch("headless_validation.register_candidate",return_value=candidate), patch(
                    "headless_frontier.plan_constraints",return_value=plan), patch(
                    "headless_validation.has_effect_query",return_value=True), patch(
                    "headless_validation.ownership_and_snapshot",return_value={}), patch(
                    "headless_validation.effect_already_satisfied",return_value=False),self.assertRaisesRegex(RuntimeError,"completion uncertain"):
                validator._resolve_watch({"command_name":"alpha_command"},Path(folder),0)
            validator.client.validate_constraint_candidate.assert_called_once()
            self.assertTrue(validator.provider.native_suspended)
            self.assertEqual(len(list(Path(folder).glob("*/*-started.json"))),1)
            self.assertEqual(len(list(Path(folder).glob("*/*-uncertain.json"))),1)
            self.assertFalse(list(Path(folder).glob("*/*-completed.json")))

    def test_every_complete_proofless_tuple_reaches_native_before_registration(self):
        import test_headless_frontier as fixtures
        from headless_frontier import CatalogFrontier
        from iag.stellaris.execution.tests.test_native_capabilities import context
        document=fixtures.sdk(fixtures.command(fields=[fixtures.field(),fixtures.field('setting','bool',32)]))
        frontier=CatalogFrontier(document,fixtures.catalog(document))
        world=Mock()
        plan=fixtures.service_plan(frontier,'alpha_command',fixtures.SCENARIO,fixtures.CONTEXT,world=world,candidate_limit=2)
        plan['parameter_proofs']={}
        with tempfile.TemporaryDirectory() as folder:
            v=Validator.__new__(Validator);v.context=dict(fixtures.CONTEXT);v.sdk=document;v.catalog=fixtures.catalog(document)
            v.watch_frontier=frontier;v.watch_cache={};v.watch_facts=Mock();v.knowledge=Mock();v.watch_search={};v.watch_domains={}
            v.watch_runner=Mock();v.args=SimpleNamespace(country=0,candidates=2);v.provider=Mock(world=world)
            v.watch_operator=Mock()
            v.provider.actor_types.return_value=();v.store=Mock(context=context());v.client=Mock()
            v.client.validate_constraint_candidate.return_value=fixtures.result(document,source='constraint_plan')
            with patch('headless_frontier.plan_constraints',return_value=plan), patch('headless_validation.register_candidate') as register:
                result=v._resolve_watch({'command_name':'alpha_command'},Path(folder),0)
            self.assertEqual(v.client.validate_constraint_candidate.call_count,2)
            self.assertEqual(result['assessment']['native_is_valid_calls'],2)
            register.assert_not_called()
            v.watch_runner.intent_allowed.assert_not_called()
            for path in Path(folder).glob('*/*-started.json'):
                evidence=json.loads(path.read_text())
                self.assertIsNone(evidence['proof'])
                self.assertFalse(evidence['parameter_relationships_understood'])

    def test_missing_recipe_watch_uses_real_service_fallback_and_native_validation(self):
        import test_headless_frontier as fixtures
        from headless_frontier import CatalogFrontier
        from iag.stellaris.execution.native_relation_graph import GraphIdentity
        from iag.stellaris.execution.tests.test_native_candidates import research_domain
        from iag.stellaris.execution.tests.test_native_capabilities import context
        document=fixtures.sdk(fixtures.command(fields=[fixtures.field(),fixtures.field('setting','bool',32)]))
        frontier=CatalogFrontier(document,fixtures.catalog(document))
        identity=GraphIdentity(fixtures.CONTEXT['world_identity'],fixtures.CONTEXT['instance_id'],
            fixtures.CONTEXT['game_date'],1,document['build_id'],frontier.fingerprint,'a'*64)
        countries=research_domain(identity,'CCountry',(0,))
        with tempfile.TemporaryDirectory() as folder:
            v=Validator.__new__(Validator)
            v.context=dict(fixtures.CONTEXT);v.sdk=document;v.catalog=fixtures.catalog(document)
            v.watch_frontier=frontier;v.watch_cache={};v.watch_facts=None;v.knowledge=None
            v.watch_search={};v.watch_domains={};v.watch_runner=Mock()
            v.args=SimpleNamespace(country=0,candidates=2);v.provider=Mock();v.watch_operator=Mock()
            v.provider.actor_types.return_value=();v.store=Mock(context=context());v.store.recipe.return_value=None
            v.provider.research_parameter_sources.return_value=(identity,{'CCountry':countries},{},{})
            v.client=Mock()
            v.client.validate_constraint_candidate.return_value=fixtures.result(document,source='constraint_plan')
            with patch('headless_validation.register_candidate') as register:
                outcome=v._resolve_watch({'command_name':'alpha_command'},Path(folder),0)
            self.assertEqual(v.client.validate_constraint_candidate.call_count,2)
            self.assertEqual(outcome['assessment']['native_is_valid_calls'],2)
            self.assertEqual(outcome['assessment']['status'],'parameter_resolvable')
            self.assertFalse(outcome['assessment']['domain_complete'])
            v.provider.candidate_snapshot.assert_not_called()
            register.assert_not_called()
            plans=json.loads((Path(folder)/'alpha_command/current-plan.json').read_text())
            self.assertEqual(plans['relation_status'],'relation_unknown')
            self.assertEqual(len(plans['parameter_proofs']),2)
            for path in Path(folder).glob('*/*-started.json'):
                evidence=json.loads(path.read_text())
                self.assertFalse(evidence['parameter_relationships_understood'])
                self.assertEqual(evidence['proof']['relationships']['status'],'relation_unknown')

    def test_watch_tries_next_proven_tuple_when_first_valid_setting_already_present(self):
        import test_headless_frontier as fixtures
        from headless_frontier import CatalogFrontier
        document=fixtures.sdk(fixtures.command(fields=[fixtures.field(),fixtures.field("setting","bool",32)]))
        frontier=CatalogFrontier(document,fixtures.catalog(document))
        world=Mock()
        plan=fixtures.service_plan(frontier,"alpha_command",fixtures.SCENARIO,fixtures.CONTEXT,world=world,candidate_limit=2)
        self.assertEqual(len(plan["parameter_proofs"]),2)
        with tempfile.TemporaryDirectory() as folder:
            validator=Validator.__new__(Validator)
            validator.context=dict(fixtures.CONTEXT);validator.sdk=document;validator.catalog=fixtures.catalog(document)
            validator.watch_frontier=frontier;validator.watch_cache={};validator.watch_facts=Mock();validator.knowledge=Mock()
            validator.watch_search={};validator.watch_domains={};validator.watch_runner=Mock();validator.watch_runner.intent_allowed.return_value=True
            validator.args=SimpleNamespace(country=0,candidates=2);validator.provider=Mock(world=world)
            validator.watch_operator=Mock()
            validator.provider.actor_types.return_value=();validator.provider.submission_gap.return_value=None
            validator.store=Mock();validator.client=Mock()
            validator.store.recipe.return_value=None
            from iag.stellaris.execution.tests.test_native_capabilities import context
            validator.store.context=context()
            response=validator.client.validate_constraint_candidate.return_value
            response.status="native_valid";response.native_is_valid=True;response.model_dump.return_value={"native_is_valid":True}
            validator.provider.learn_candidate_recipe.side_effect=ValueError('current relation path not recovered')
            candidates=[SimpleNamespace(candidate_id="false",command_name='alpha_command',actor_country_id=0,construction_source="layout_population",phase=SimpleNamespace(value="native_valid")),
                        SimpleNamespace(candidate_id="true",command_name='alpha_command',actor_country_id=0,construction_source="layout_population",phase=SimpleNamespace(value="native_valid"))]
            with patch("headless_validation.register_candidate",side_effect=[candidates[0],candidates[0],candidates[1],candidates[1]]), patch(
                    "headless_frontier.plan_constraints",return_value=plan), patch("headless_validation.has_effect_query",return_value=True), patch(
                    "headless_validation.ownership_and_snapshot",return_value={}), patch(
                    "headless_validation.effect_already_satisfied",side_effect=[True,False,False,False]):
                ready=validator._resolve_watch({"command_name":"alpha_command"},Path(folder),0)
            self.assertIn("candidate",ready,repr(ready))
            self.assertEqual(ready["candidate"].candidate_id,"true")
            self.assertTrue(ready["execute"])
            self.assertEqual(validator.client.validate_constraint_candidate.call_count,2)

    def test_daily_fixture_does_not_adopt_unowned_launch_or_changed_identity(self):
        operator=HeadlessDayOperator.__new__(HeadlessDayOperator)
        operator.context={"pid":17,"start_ticks":"10","world_identity":99,"instance_id":8}
        validator=SimpleNamespace(args=SimpleNamespace(launch_game=Path("owned-game")),
            engine=Mock(manifest={"game":{"pid":17,"start_ticks":10}}))
        validator.engine.control.return_value={"screen":"game","clock":{"paused":True}}
        operator.validator=validator
        state={"world_identity":99,"instance_id":8,"paused":True,"single_player":True}
        with patch("headless_validation.check_process"):
            self.assertTrue(operator.owns_frozen_fixture(state))
            self.assertFalse(operator.owns_frozen_fixture({**state,"instance_id":9}))
            self.assertFalse(operator.owns_frozen_fixture({**state,"single_player":False}))
            validator.args.launch_game=None
            self.assertFalse(operator.owns_frozen_fixture(state))
        self.assertTrue(all(call.args==("state",) for call in validator.engine.control.call_args_list))

    def test_daily_step_has_no_implicit_save_or_second_time_control(self):
        engine=Engine.__new__(Engine)
        engine.control=Mock(side_effect=[{"days":10},{"reply":"step"},{"days":11,"clock":{"paused":True}}])
        engine.metrics=MagicMock()
        engine.snapshot=Mock()
        with tempfile.TemporaryDirectory() as folder:
            engine.output=Path(folder);engine.manifest={"game":{"pid":17,"start_ticks":"10"}}
            engine.advance(1,persist=False)
        self.assertEqual([call.args for call in engine.control.call_args_list],[("state",),("step 1",),("state",)])
        engine.snapshot.assert_not_called()

    def checkpoint_fixture(self, folder):
        import test_headless_frontier as fixtures
        from headless_frontier import CatalogFrontier
        validator = Validator.__new__(Validator)
        validator.output = Path(folder)
        validator.context = {"pid": 17, "world_identity": 99, "instance_id": 8}
        validator.catalog = fixtures.catalog(fixtures.sdk())
        validator.discovery_state = {"source_offsets": {"old-log": 123}, "attempts": {"old-request": "done"}}
        validator.frontier = CatalogFrontier(fixtures.sdk(), validator.catalog)
        validator.provider = SimpleNamespace(native_suspended=False)
        validator.store = Mock()
        validator.store.pending.return_value = ()
        return validator

    def test_checkpoint_exports_search_only_projection_alongside_unchanged_full_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            validator = self.checkpoint_fixture(folder)
            result = validator.checkpoint_discovery()
            self.assertTrue(result["available"])
            self.assertTrue(result["search_only"])
            full = json.loads((Path(folder) / "discovery-checkpoint.json").read_text())
            self.assertEqual((full["process_id"], full["world_identity"], full["instance_id"]), (17, 99, 8))
            self.assertEqual(full["discovery"], validator.discovery_state)
            history = json.loads(Path(result["path"]).read_text())
            self.assertTrue(history["search_only"])
            self.assertNotIn("discovery", history)
            self.assertNotIn("source_offsets", history)
            self.assertNotIn("process_id", history)
            with self.assertRaises(FileExistsError):
                validator.checkpoint_discovery()

    def test_pending_or_suspended_work_retains_full_checkpoint_without_portable_export(self):
        for state in ("pending", "provider", "frontier"):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as folder:
                validator = self.checkpoint_fixture(folder)
                if state == "pending":
                    validator.store.pending.return_value = ({"request_id": "uncertain", "phase": "indeterminate"},)
                elif state == "provider":
                    validator.provider.native_suspended = True
                else:
                    validator.frontier.state["suspended"] = {"reason": "native exception"}
                result = validator.checkpoint_discovery()
                self.assertFalse(result["available"])
                self.assertEqual(result["reason"], "native_work_suspended_or_effect_pending")
                self.assertTrue((Path(folder) / "discovery-checkpoint.json").exists())
                self.assertFalse((Path(folder) / "frontier-search-history.json").exists())

    def test_oversize_history_does_not_discard_full_checkpoint_or_stop_research(self):
        with tempfile.TemporaryDirectory() as folder:
            validator = self.checkpoint_fixture(folder)
            validator.frontier = Mock(state={"suspended": None})
            validator.frontier.search_history.return_value = {"fixture": "x" * (16 * 1024**2)}
            result = validator.checkpoint_discovery()
            self.assertFalse(result["available"])
            self.assertEqual(result["reason"], "search_history_exceeds_bounded_input_size")
            self.assertTrue((Path(folder) / "discovery-checkpoint.json").exists())
            self.assertFalse((Path(folder) / "frontier-search-history.json").exists())

    def test_history_and_full_checkpoint_cannot_be_combined_before_engine_access(self):
        args = SimpleNamespace(discovery_checkpoint=Path("old-full.json"), frontier_history=Path("hints.json"))
        with patch("headless_validation.Engine") as engine, self.assertRaisesRegex(ValueError, "mutually exclusive"):
            Validator(args)
        engine.assert_not_called()

    def test_cli_rejects_full_checkpoint_as_history_before_owned_launch(self):
        import test_headless_frontier as fixtures
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "sdk.json").write_text(json.dumps(fixtures.sdk()))
            (root / "history.json").write_text(json.dumps({"process_id": 12, "source_offsets": {}}))
            argv = ["headless_validation.py", "--sdk", str(root / "sdk.json"), "--run-dir", str(root / "run"),
                "--output", str(root / "output"), "--frontier-history", str(root / "history.json"),
                "--launch-game", "game", "--input-save", "save", "--headless-library", "headless", "--runtime-library", "runtime"]
            with patch("sys.argv", argv), patch("sys.stderr"), patch("headless_validation.headless.start") as start, self.assertRaises(SystemExit):
                main()
            start.assert_not_called()

    def test_search_history_is_used_only_on_first_cycle_then_same_engine_checkpoint(self):
        import test_headless_frontier as fixtures
        from headless_frontier import CatalogFrontier
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            document = fixtures.sdk()
            (root / "sdk.json").write_text(json.dumps(document))
            history = root / "history.json"
            history.write_text(json.dumps(CatalogFrontier(document, fixtures.catalog(document)).search_history()))
            argv = ["headless_validation.py", "--sdk", str(root / "sdk.json"), "--run-dir", str(root / "run"),
                "--output", str(root / "output"), "--frontier-history", str(history), "--cycles", "2"]
            observed = []
            def make(args):
                observed.append((args.frontier_history, args.discovery_checkpoint))
                return SimpleNamespace(engine=Mock(run=root / "run"), session_path=root / "session.json", run=Mock())
            with patch("sys.argv", argv), patch("headless_validation.Validator", side_effect=make):
                main()
            self.assertEqual(observed[0], (history, None))
            self.assertEqual(observed[1], (None, root / "output/cycle-0000/discovery-checkpoint.json"))

    def test_full_checkpoint_engine_identity_checks_are_unchanged(self):
        import test_headless_frontier as fixtures
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            document = fixtures.sdk()
            (root / "sdk.json").write_text(json.dumps(document))
            for index, changed in enumerate(({"process_id": 999}, {"world_identity": 100},
                    {"instance_id": 9}, {"sdk_fingerprint": "f" * 64})):
                checkpoint = root / (str(index) + ".json")
                checkpoint.write_text(json.dumps({"process_id": 17, "world_identity": 99, "instance_id": 8,
                    "sdk_fingerprint": fixtures.catalog(document).sdk_fingerprint, "discovery": {}, **changed}))
                args = SimpleNamespace(output=root / ("output-" + str(index)), run_dir=root / "run", sdk=root / "sdk.json",
                    step_days=[], scenario_save=[], restore_save=None, session=None, discovery_checkpoint=checkpoint)
                def bind(validator, context):
                    validator.context = {"pid": 17, "world_identity": 99, "instance_id": 8}
                    validator.catalog = fixtures.catalog(document)
                with self.subTest(changed=changed), patch("headless_validation.Engine"), patch.object(
                        Validator, "bind", autospec=True, side_effect=bind), self.assertRaisesRegex(ValueError, "another engine"):
                    Validator(args)

    def test_catalog_consumes_only_projected_history_not_old_requests(self):
        import test_headless_frontier as fixtures
        from headless_frontier import CatalogFrontier
        document = fixtures.sdk()
        catalog = fixtures.catalog(document)
        old = CatalogFrontier(document, catalog)
        old.record_result(old.select(fixtures.SCENARIO, now=100)[0], fixtures.result(document), now=100)
        with tempfile.TemporaryDirectory() as folder:
            validator = Validator.__new__(Validator)
            validator.sdk = document; validator.catalog = catalog; validator.frontier = None
            validator.search_history = old.search_history()
            validator.store = Mock(); validator.store.contracts.return_value = []
            validator.store.path = Path(folder) / 'capabilities.sqlite'
            from iag.stellaris.execution.capability_gaps import CapabilityGapLedger
            validator.gap_ledger = CapabilityGapLedger(Path(folder)/'gaps.sqlite', document)
            validator.gap_versions = {'complete': False}
            validator.engine = Mock(); validator.provider = Mock()
            validator.provider.candidate_snapshot.side_effect = ValueError('instantiation_gap:recipe_missing')
            validator.store.recipe.return_value = None
            validator.provider.research_parameter_sources.side_effect = ValueError('native_domain_unavailable')
            validator.provider.submission_actor_domain.return_value = (0,)
            validator.provider.world.resources.return_value = {}
            validator.args = SimpleNamespace(candidates=4)
            validator.context = dict(fixtures.CONTEXT)
            validator.discovery_state = {}; validator.planner = SimpleNamespace(saves=[])
            validator.client = Mock(); validator.discover_generic = Mock()
            report = {"aborted": None, "selected": ["alpha_command"],
                "observations": [{"result": {"native_is_valid": True, "status": "native_valid"}}]}
            fixture = SimpleNamespace(sha256="a" * 64, objects=[])
            with patch("headless_scenarios.inspect_fixture", return_value=fixture), patch(
                    "headless_frontier.probe_frontier_round", return_value=report):
                validator.discover_catalog(SimpleNamespace(catalog=catalog,status=Mock()), Path(folder))
            self.assertIsNone(validator.search_history)
            self.assertIn("history_import", validator.frontier.state)
            self.assertNotIn("source_offsets", validator.discovery_state)
            validator.client.validate_constraint_candidate.assert_not_called()

    def test_catalog_loop_connects_existing_constraint_planner_to_native_runner(self):
        import test_headless_frontier as fixtures
        from headless_frontier import CatalogFrontier
        document=fixtures.sdk();document['build_id']='a'*40;catalog=fixtures.catalog(document)
        with tempfile.TemporaryDirectory() as folder:
            validator=Validator.__new__(Validator)
            validator.sdk=document;validator.catalog=catalog;validator.frontier=CatalogFrontier(document,catalog)
            validator.store=Mock();validator.store.contracts.return_value=[]
            validator.store.path = Path(folder) / 'capabilities.sqlite'
            from iag.stellaris.execution.capability_gaps import CapabilityGapLedger
            validator.gap_ledger = CapabilityGapLedger(Path(folder)/'gaps.sqlite', document)
            validator.gap_versions = {'complete': False}
            validator.engine=Mock();validator.provider=Mock();validator.provider.submission_actor_domain.return_value=(0,)
            from iag.stellaris.execution.native_candidates import CandidateSnapshot, CommandRecipe, RecipeField
            from iag.stellaris.execution.native_relation_graph import GraphIdentity, NativeNode, NativeRelationGraph
            identity=GraphIdentity(99,8,130,1,document['build_id'],catalog.sdk_fingerprint,'f'*64)
            actor=NativeNode('CCountry',0)
            graph=NativeRelationGraph(identity,actor,{actor:'e'*64},{},(),())
            recipe=CommandRecipe(command='alpha_command',build=identity.build,sdk=identity.sdk,
                relation_schema_sha256=identity.schema_sha256,version=1,fields=(
                    RecipeField(name='country',native_type='CCountry',storage_kind='ref',role='actor',source='actor'),))
            validator.store.recipe.return_value=recipe
            validator.provider.candidate_snapshot.return_value=CandidateSnapshot(graph)
            validator.provider.world.resources.return_value={}
            validator.args=SimpleNamespace(candidates=4)
            validator.context=dict(fixtures.CONTEXT)
            validator.discovery_state={};validator.planner=SimpleNamespace(saves=[])
            validator.client=Mock();validator.discover_generic=Mock()
            report={'aborted':None,'selected':['alpha_command'],
                    'observations':[{'result':{'native_is_valid':True,'status':'native_valid'}}]}
            fixture=SimpleNamespace(sha256='a'*64,objects=[])
            with patch('headless_scenarios.inspect_fixture',return_value=fixture),patch(
                    'headless_frontier.probe_frontier_round',return_value=report) as runner:
                validator.discover_catalog(SimpleNamespace(catalog=catalog,status=Mock()),Path(folder))
            plan=runner.call_args.kwargs['constraint_plans']['alpha_command']
            self.assertTrue(plan['candidates'])
            self.assertTrue(plan['parameter_proofs'])
            self.assertEqual(plan['candidate_snapshot']['tick'],1)
            validator.provider.world.references.assert_not_called()
            self.assertTrue((Path(folder)/'constraint-plans.json').exists())
            validator.discover_generic.assert_called_once()

    def test_natural_ai_sample_reaches_validation_without_player_rebinding(self):
        self.check_natural_sample_incident_exclusion(excluded=False)

    def test_native_incident_excludes_natural_sample_without_granting_coverage(self):
        self.check_natural_sample_incident_exclusion(excluded=True)

    def check_natural_sample_incident_exclusion(self, *, excluded):
        sdk,event=capture_tests.CaptureCandidateTests().fixture(
            {'name':'setting','kind':'bool','linux_off':32,'confidence':'direct_dataflow'})
        raw=bytearray(40);raw[28:32]=(0x02000007).to_bytes(4,'little');raw[32]=1
        event['known_command_hex']=raw.hex()
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);output=root/'results';output.mkdir()
            validator=Validator.__new__(Validator)
            validator.sdk=sdk;validator.log=root/'commands.jsonl'
            validator.log.write_text(json.dumps(event)+'\n')
            validator.provider=SimpleNamespace(world=Mock(),actor_binding=lambda:"command_parameter",actor_types=lambda:())
            validator.store=Mock();validator.store.contracts.return_value=[]
            validator.store.recipe.return_value=None
            validator.context={'world_identity':99,'country_id':0,'game_date':123}
            validator.catalog=SimpleNamespace(sdk_fingerprint='a'*64)
            validator.discovery_state={'sdk_position':0,'source_offsets':{},'attempts':{}}
            candidate=SimpleNamespace(candidate_id='fixture',actor_country_id=0x02000007,
                                      validation={},effect_evidence={},bindings=('typed-binding',))
            validator.client=Mock()
            result=validator.client.validate_constraint_candidate.return_value
            result.status='native_invalid';result.native_is_valid=False;result.reason='rules rejected'
            result.model_dump.return_value={'status':'native_invalid','native_is_valid':False}
            name = sdk['commands'][0]['token_name']
            with patch('headless_validation.register_candidate',return_value=candidate) as register:
                validator.discover_generic(SimpleNamespace(catalog='exact-sdk'),output,include_sdk=False,
                    excluded_commands=(name,) if excluded else ())
            if excluded:
                register.assert_not_called()
                validator.client.validate_constraint_candidate.assert_not_called()
                self.assertEqual(validator.discovery_state['attempts'], {})
                self.assertEqual(json.loads((output/'discovery.json').read_text())[
                    'excluded_native_incident_commands'], [name])
                validator.store.contracts.assert_called_once()
                self.assertNotEqual(validator.discovery_state['source_offsets'], {})
                return
            self.assertEqual(register.call_args.args[2]['bindings'][0]['value'],0x02000007)
            self.assertEqual(validator.client.validate_constraint_candidate.call_args.kwargs['country_id'],0x02000007)
            self.assertEqual(validator.context['country_id'],0)

    def test_enabled_human_ai_never_toggles_again(self):
        with tempfile.TemporaryDirectory() as folder:
            validator=Validator.__new__(Validator)
            world=Mock();world.human_ai_state.return_value={'enabled':True,'forced':True}
            validator.provider=SimpleNamespace(world=world)
            validator.output=Path(folder);validator.engine=Mock();validator.gaps=[]
            validator.ensure_human_ai()
            validator.engine.control.assert_not_called()
            self.assertEqual(len(list(Path(folder).glob('human-ai-*/result.json'))),1)

    def test_missing_human_ai_read_does_not_stop_other_empire_research(self):
        with tempfile.TemporaryDirectory() as folder:
            validator=Validator.__new__(Validator)
            world=Mock();world.human_ai_state.side_effect=OSError('read unavailable')
            validator.provider=SimpleNamespace(world=world)
            validator.output=Path(folder);validator.engine=Mock();validator.gaps=[]
            validator.ensure_human_ai()
            validator.engine.control.assert_not_called()
            self.assertEqual(validator.gaps[0]['reason'],'human_ai_state_unavailable')

    def test_uncertain_human_ai_intent_is_not_replayed(self):
        with tempfile.TemporaryDirectory() as folder:
            validator=Validator.__new__(Validator)
            world=Mock();world.human_ai_state.return_value={'enabled':False,'forced':False}
            validator.provider=SimpleNamespace(world=world)
            validator.output=Path(folder);validator.engine=Mock(run=Path(folder));validator.gaps=[]
            (Path(folder)/'human-ai-activation.json').write_text('{"automatic_replay":false}')
            validator.ensure_human_ai()
            validator.engine.control.assert_not_called()
            self.assertEqual(validator.gaps[0]['reason'],'existing_human_ai_intent_unconfirmed_no_replay')

    def test_disabled_human_ai_uses_existing_console_and_reads_result(self):
        with tempfile.TemporaryDirectory() as folder:
            validator=Validator.__new__(Validator)
            world=Mock();world.human_ai_state.side_effect=[
                {'enabled':False,'forced':False},{'enabled':True,'forced':True}]
            validator.provider=SimpleNamespace(world=world)
            validator.output=Path(folder);validator.engine=Mock(run=Path(folder));validator.gaps=[]
            validator.context={'world_identity':99,'game_date':123}
            validator.client=Mock();validator.sdk={}
            validator.engine.control.side_effect=[{'clock':{'paused':True}},'ok console','ok tick']
            with patch('headless_validation.PhaseTwoOperator') as operator:
                validator.ensure_human_ai()
            self.assertEqual([c.args[0] for c in validator.engine.control.call_args_list],
                             ['state','console ToggleHumanAI','tick 2'])
            operator.return_value.close.assert_called_once()
            intent=json.loads((Path(folder)/'human-ai-activation.json').read_text())
            self.assertFalse(intent['automatic_replay'])
            result=json.loads(next(Path(folder).glob('human-ai-*/result.json')).read_text())
            self.assertTrue(result['enabled_verified'])
            self.assertFalse(result['behavior_verified'])

    def test_catalog_worker_arguments_preserve_shared_store_and_isolation(self):
        with tempfile.TemporaryDirectory() as directory:
            argv=['headless_validation.py','--run-dir',directory+'/worker-1','--sdk',directory+'/sdk.json',
                  '--output',directory+'/evidence-1','--catalog-rounds','32',
                  '--worker-index','1','--worker-count','2','--capability-ledger',directory+'/shared.sqlite']
            with patch('sys.argv',argv),patch('headless_validation.Validator') as validator:
                main()
            args=validator.call_args.args[0]
            self.assertEqual((args.worker_index,args.worker_count,args.catalog_rounds),(1,2,32))
            self.assertEqual(args.capability_ledger,Path(directory+'/shared.sqlite'))

    def test_invalid_catalog_shard_never_starts_an_engine(self):
        argv=['headless_validation.py','--run-dir','unused','--sdk','unused','--output','unused',
              '--worker-index','2','--worker-count','2']
        with patch('sys.argv',argv),patch('headless_validation.headless.start') as start, self.assertRaises(SystemExit):
            main()
        start.assert_not_called()

    def test_owned_launch_and_validation_share_one_python_parent(self):
        with tempfile.TemporaryDirectory() as directory:
            argv=['headless_validation.py','--run-dir',directory+'/run','--sdk',directory+'/sdk.json',
                  '--output',directory+'/evidence','--launch-game',directory+'/game',
                  '--headless-library',directory+'/headless.so','--runtime-library',directory+'/runtime.so',
                  '--input-save',directory+'/input.sav','--generic-rounds','0']
            with patch('sys.argv',argv),patch('headless_validation.headless.start') as start,patch(
                    'headless_validation.Validator') as validator:
                main()
                start.assert_called_once()
                validator.assert_called_once()
                validator.return_value.run.assert_called_once()
                self.assertEqual(start.call_args.args[0].run_dir,Path(directory+'/run'))

    def test_new_process_can_precede_log_creation(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/"session.json").write_text(json.dumps({"game":{"pid":42}}))
            engine=Engine(root,root,None)
            state={"screen":"game","view":"galaxy","clock":{"paused":True}}
            with patch("headless_validation.headless.check_process"), patch.object(engine,"control",return_value=state), patch(
                "headless_validation.time.sleep",side_effect=lambda _: (root/"headless.log").write_text("view: in game")) as sleep:
                self.assertEqual(engine.ready(),state)
                sleep.assert_called_once()

    def test_new_scenario_uses_fresh_control_port_after_old_pid_exits(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            engine=Engine.__new__(Engine)
            engine.run=root/'old';engine.reload_count=0;engine.metrics=MagicMock()
            engine.manifest={'game':{'pid':42,'exe':str(root/'game/stellaris')},
                'game_sha256':headless.EXACT_BUILDS['4.5.4'][0],
                'build_id':headless.EXACT_BUILDS['4.5.4'][1],
                'libraries':{str(root/name):'sha' for name in ('headless.so','ogas.so','command-probe.so')},
                'environment':{'IAG_COMMAND_PROBE_CAPTURE_BODIES':'1','IAG_NATIVE_RUNTIME_BODY_RESEARCH':'1'},
                'port':18823}
            listener=Mock();listener.getsockname.return_value=('127.0.0.1',39001)
            with patch('headless_validation.headless.check_process',side_effect=[None,FileNotFoundError]),patch(
                    'headless_validation.headless.stop') as stop,patch(
                    'headless_validation.headless.start') as start,patch(
                    'headless_validation.socket.socket') as connection,patch.object(engine,'refresh'),patch.object(engine,'ready'):
                connection.return_value.__enter__.return_value=listener
                engine.reload(root/'alternate.sav')
            stop.assert_called_once()
            listener.bind.assert_called_once_with(('127.0.0.1',0))
            self.assertEqual(start.call_args.args[0].port,39001)
            self.assertTrue(start.call_args.args[0].capture_command_bodies)
            self.assertTrue(start.call_args.args[0].serialized_body_research)
            self.assertEqual(start.call_args.kwargs['game_version'],'4.5.4')
            self.assertEqual(engine.run,root/'old-s1')

    def test_inspected_scene_path_roundtrip_rebinds_before_more_validation(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            validator=Validator.__new__(Validator)
            fixture=root/'alternate.sav'
            fixture.write_bytes(b'inspected fixture')
            validator.planner=ScenarioPlanner([], [fixture])
            validator.engine=Mock(run=root/'new-world')
            validator.frontier=object();validator.bind=Mock()
            validator.discovery_state={}
            validator.apply_scene(('load',str(fixture)))
            validator.engine.reload.assert_called_once_with(fixture)
            self.assertEqual(validator.planner.saves,[])
            self.assertEqual(validator.log,root/'new-world/commands.jsonl')
            self.assertIsNone(validator.frontier)
            validator.bind.assert_called_once_with()
            self.assertEqual(len(validator.discovery_state['scene']['tried_fixtures']),1)

    def test_unplanned_fixture_does_not_stop_existing_engine(self):
        validator=Validator.__new__(Validator)
        validator.planner=ScenarioPlanner([], [])
        validator.engine=Mock()
        with self.assertRaisesRegex(ValueError,'pending inspected'):
            validator.apply_scene(('load','unplanned.sav'))
        validator.engine.reload.assert_not_called()

    def test_next_cycle_uses_current_engine_and_exact_session_not_uuid_sort(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            argv=['headless_validation.py','--run-dir',str(root/'old-world'),'--sdk',str(root/'sdk.json'),
                  '--output',str(root/'evidence'),'--cycles','2','--generic-rounds','0']
            instances=[]
            def create(args):
                instances.append({'run':args.run_dir,'session':args.session,'checkpoint':args.discovery_checkpoint})
                validator=Mock()
                validator.engine.run=root/'new-world'
                validator.session_path=root/'evidence/cycle-0000/session-000-current.json'
                return validator
            with patch('sys.argv',argv),patch('headless_validation.Validator',side_effect=create):
                main()
            self.assertEqual(instances[1]['run'],root/'new-world')
            self.assertEqual(instances[1]['session'],root/'evidence/cycle-0000/session-000-current.json')
            self.assertEqual(instances[1]['checkpoint'],root/'evidence/cycle-0000/discovery-checkpoint.json')

    def test_cancellation_constructs_only_known_prerequisite(self):
        self.assertEqual(ScenarioPlanner.prerequisite(CANCEL,"no_country_research_candidate"),START)
        self.assertIsNone(ScenarioPlanner.prerequisite(BUILD,"no_owned_colony_with_bounded_zone_lists"))
        self.assertIsNone(ScenarioPlanner.prerequisite(CANCEL,"native_is_valid_false_unclassified"))

    def test_unavailable_parameters_select_another_bounded_scenario(self):
        planner=ScenarioPlanner([30], ["midgame.sav","colony.sav"])
        self.assertEqual(planner.next_scenario(),("advance",30))
        self.assertEqual(planner.next_scenario(),("load","midgame.sav"))
        self.assertEqual(planner.next_scenario(),("load","colony.sav"))
        self.assertIsNone(planner.next_scenario())

    def test_building_effect_requires_new_item_and_exact_target_in_queue(self):
        target={"colony_id":0,"zone_id":1,"building_id":"building_research_lab_1"}
        row={"item_id":7,**target,"queued":True}
        before={"items":[]}; after={"items":[row]}
        self.assertTrue(building_effect(before,after,target))
        self.assertFalse(building_effect(after,after,target))
        self.assertFalse(building_effect(before,{"items":[dict(row,zone_id=2)]},target))
        self.assertFalse(building_effect(before,{"items":[dict(row,queued=False)]},target))
        self.assertFalse(building_effect(before,{"items":[row,dict(row,item_id=8)]},target))


if __name__=="__main__": unittest.main()
