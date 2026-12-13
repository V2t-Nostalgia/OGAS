from pathlib import Path
from contextlib import closing
import hashlib
import json
import sqlite3
import tempfile
import unittest

from iag.stellaris.execution.action_registry import (
    ActionRisk,
    BackendId,
    VerificationState,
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
from iag.stellaris.execution.native_capabilities import (
    CapabilityPhase,
    NativeCapabilityContext,
    NativeCapability,
    NativeCapabilityStore,
    generated_capability,
    operation_identity,
)
from iag.stellaris.execution.native_runtime import (
    NATIVE_RUNTIME_BUILD_ID,
    NativeCommandValidation,
    NativeProbeBinding as B,
    NativeRuntimeClient,
    NativeRuntimeManifest,
    NativeRecoveredCapabilityTransport,
    NativeRuntimeOutcome,
)


def context():
    return NativeCapabilityContext(
        build_id=NATIVE_RUNTIME_BUILD_ID,
        sdk_fingerprint="a" * 64,
        process_id=10,
        process_start_ticks="100",
        world_identity=20,
        instance_id=30,
        country_id=0,
    )

def test_science_site_actor_is_bound_to_its_exact_build_and_command():
    import pytest
    current = context().model_copy(update={
        "build_id": "sha256:acacab222b23eac42b350ce6f0eb951b036cde3c6f282625dee33b2b3e710f38"})
    bindings = (B(field="archaeological_site", storage_kind="ref",
                  reference_type="CArchaeologicalSite", value=0x02000003),)
    cap = generated_capability(
        current, "leave_archaeological_site_command", "CLeaveArchaeologicalSiteCommand",
        bindings, "object_country.archaeological_site", actor_country_id=0)
    assert cap.actor_country_id == 0
    with pytest.raises(ValueError, match="Derived actor"):
        generated_capability(context(), cap.command_name, cap.class_name, bindings,
                             cap.actor_field, actor_country_id=0)
    with pytest.raises(ValueError, match="Derived actor"):
        generated_capability(current, "other_site_command", cap.class_name, bindings,
                             cap.actor_field, actor_country_id=0)


def candidate(command="example_command", bindings=None, cls="CExampleCommand"):
    return generated_capability(
        context(),
        command,
        cls,
        bindings
        or (
            B(field="country", storage_kind="ref", reference_type="CCountry", value=0),
            B(
                field="coordinate",
                storage_kind="i64",
                reference_type="",
                value=-(1 << 63),
            ),
        ),
        "country",
    )


def validation(cap):
    return NativeCommandValidation(
        schema_version="iag.native_command_validation.v2",
        command_name=cap.command_name,
        class_name=cap.class_name,
        build_id=cap.context.build_id,
        sdk_fingerprint=cap.context.sdk_fingerprint,
        instance_id=cap.context.instance_id,
        status="native_valid",
        reason="native_rules_passed",
        country_id=0,
        world_identity=20,
        candidate_index=0,
        candidate_count=1,
        candidate_scan_truncated=False,
        candidate_source="constraint_plan",
        candidate_identity=cap.candidate_id,
        structure_checked=True,
        constructed_from_generated_metadata=True,
        native_is_valid=True,
        validator_kind="native_predicate",
        parameters_populated=True,
        factory_rva=100,
        vtable_rva=200,
        object_size=48,
        submitted=False,
        execution_verified=False,
        destroyed=True,
        run_game_update=False,
        fixture_paused=True,
        game_date_before=42,
        game_date_after=42,
        elapsed_us=4,
        create_us=1,
        populate_us=1,
        validate_us=1,
        destroy_us=1,
        bindings=cap.bindings,
    )


def receipt(cap):
    state = {"world_identity": 20, "instance_id": 30, "country_id": 0, "game_date": 42}
    payload = validation(cap).model_dump(mode="json")
    payload.update(post_invoked=True, ownership_transferred=True, destroyed=False)
    return {
        "command": cap.command_name,
        "submitted": True,
        "execution_dispatch_observed": True,
        "executed": True,
        "postcondition_verified": True,
        "effect_query": True,
        "capture_window_complete": True,
        "capture_correlation": {"kind": "unique_inline_clone"},
        "before": state,
        "after": state,
        "response": {"payload": payload},
    }


def manifest():
    return NativeRuntimeManifest(
        schema_version="iag.native_tool_manifest.v1",
        platform="linux-x86_64",
        game_version="4.5.2",
        build_id=NATIVE_RUNTIME_BUILD_ID,
        tools=(),
    )


class NativeCapabilityTests(unittest.TestCase):
    def test_strategy_label_migration_preserves_ids_grades_and_exact_receipts(self):
        cap = candidate()
        self.store.validated(cap,validation(cap))
        self.store.reserve('unresolved-before-migration',cap,0,cap.target)
        self.store.indeterminate('unresolved-before-migration',cap,'unknown original Post')
        variant = self.store.variant_identity(cap)
        with closing(sqlite3.connect(self.store.path)) as db, db:
            original = json.loads(db.execute('SELECT body FROM native_capability_candidates WHERE id=?',
                                            (cap.candidate_id,)).fetchone()[0])
            original['construction_source'] = 'constraint_plan'
            candidate_json = json.dumps(original,indent=2)
            db.execute('UPDATE native_capability_candidates SET body=? WHERE id=?',(candidate_json,cap.candidate_id))
            key, contract_json = db.execute('SELECT id,body FROM native_capability_contracts').fetchone()
            contract = json.loads(contract_json)
            contract['variants'][variant]['prototype']['construction_source'] = 'constraint_plan'
            contract_json = json.dumps(contract,indent=2)
            db.execute('UPDATE native_capability_contracts SET body=? WHERE id=?',(contract_json,key))
            events = db.execute('SELECT * FROM native_capability_events ORDER BY sequence').fetchall()
            requests = db.execute('SELECT * FROM native_capability_requests ORDER BY request_id').fetchall()
        reopened = NativeCapabilityStore(self.store.path,context())
        migrated = reopened.get(cap.candidate_id)
        self.assertEqual(migrated.construction_source,'layout_population')
        self.assertEqual(migrated.candidate_id,cap.candidate_id)
        self.assertEqual(migrated.phase,CapabilityPhase.INDETERMINATE)
        self.assertEqual(reopened.variant_identity(migrated),variant)
        self.assertEqual(reopened.contracts()[0][0],'native_valid')
        self.assertEqual(len(reopened.pending()),1)
        with closing(sqlite3.connect(self.store.path)) as db, db:
            archives = db.execute('SELECT sha256,body FROM native_construction_source_archive').fetchall()
            self.assertEqual({body for _,body in archives},{candidate_json,contract_json})
            self.assertTrue(all(sha == hashlib.sha256(body.encode()).hexdigest() for sha,body in archives))
            self.assertEqual(db.execute('SELECT * FROM native_capability_events ORDER BY sequence').fetchall(),events)
            self.assertEqual(db.execute('SELECT * FROM native_capability_requests ORDER BY request_id').fetchall(),requests)
        NativeCapabilityStore(self.store.path,context())
        with closing(sqlite3.connect(self.store.path)) as db, db:
            self.assertEqual(db.execute('SELECT count(*) FROM native_construction_source_archive').fetchone()[0],2)

    def test_legacy_strategy_parses_but_new_unattested_strategies_cannot_promote(self):
        cap = candidate()
        legacy = cap.model_dump(mode='json') | {'construction_source':'constraint_plan'}
        self.assertEqual(NativeCapability.model_validate_json(json.dumps(legacy)).construction_source,
                         'layout_population')
        for strategy in ('native_typed_constructor','captured_reader'):
            self.store = NativeCapabilityStore(Path(self.temp.name)/(strategy+'.sqlite'),context())
            current = cap.model_copy(update={'construction_source':strategy})
            with self.subTest(strategy=strategy), self.assertRaisesRegex(ValueError,'construction_complete'):
                self.store.validated(current,validation(current))

    def test_native_incident_fences_contract_across_worlds_without_deleting_positive_evidence(self):
        cap = candidate()
        self.store.validated(cap, validation(cap))
        self.store.reserve("unknown",cap,0,cap.target)
        unknown = self.store.indeterminate("unknown",cap,"session lost after Post")
        self.store.quarantine_execution(cap,reason="observed native crash",source="exception.txt",sha256="a"*64)
        tool = self.store.manifest(manifest()).tools[0]
        self.assertFalse(tool.execution_available)
        self.assertEqual(tool.verification_state,"native_valid")
        self.assertEqual(self.store.recorded_response("unknown",cap,0,cap.target),unknown)
        with self.assertRaisesRegex(ValueError,"quarantines"):
            self.store.reserve("must-not-replay",cap,0,cap.target)
        other_context = context().model_copy(update={"process_id":11,"world_identity":21})
        other = NativeCapabilityStore(self.store.path,other_context)
        self.assertEqual(set(other.execution_quarantines()),{self.store.variant_identity(cap)})
        self.assertFalse(other.manifest(manifest()).tools[0].execution_available)
        self.assertEqual(len(self.store.pending()),1)
        with self.assertRaisesRegex(ValueError,"evidence SHA"):
            self.store.quarantine_execution(cap,reason="no hash",source="x",sha256="")
    def test_execution_observed_is_terminal_without_claiming_an_effect_or_admission_gate(self):
        cap = candidate()
        self.store.validated(cap, validation(cap))
        self.store.reserve("observed", cap, cap.actor_country_id, cap.target)
        row = receipt(cap)
        row.update(postcondition_verified=False, effect_query=None)
        result = self.store.finish("observed", cap, row)
        self.assertEqual(result.outcome, NativeRuntimeOutcome.CONFIRMED)
        self.assertEqual(result.evidence["capability_phase"], "execution_observed")
        current = self.store.get(cap.candidate_id)
        self.assertEqual(current.phase, CapabilityPhase.EXECUTION_OBSERVED)
        self.assertFalse(current.effect_evidence)
        self.assertEqual(current.execution_evidence, row)
        self.assertFalse(self.store.pending())
        self.assertEqual(self.store.contracts()[0][0], "execution_observed")
        tool = self.store.manifest(manifest()).tools[0]
        self.assertTrue(tool.execution_observed)
        self.assertEqual(tool.verification_state, "native_valid")
        self.assertEqual(tool.candidate_ids, (cap.candidate_id,))
        self.assertEqual(self.store.statistics()["execution_observed_command_types"], 1)
        self.assertEqual(self.store.statistics()["live_verified_command_types"], 0)
        reopened = NativeCapabilityStore(self.store.path, context())
        self.assertEqual(reopened.reserve("observed", cap, 0, cap.target), result)
        self.assertIsNone(reopened.reserve("new-intent", current, 0, cap.target))

    def test_execution_observed_keeps_every_existing_capture_and_binding_guard(self):
        import copy

        cap = candidate()
        for key in ("submitted", "execution_dispatch_observed", "executed", "capture_window_complete"):
            row = receipt(cap)
            row[key] = False
            self.assertFalse(self.store._execution_observed(cap, row), key)
        for section, key, wrong in (
                (None, "command", "other"), ("capture_correlation", "kind", "ambiguous"),
                ("before", "world_identity", 21), ("after", "instance_id", 31),
                ("after", "country_id", 1)):
            row = copy.deepcopy(receipt(cap))
            (row if section is None else row[section])[key] = wrong
            self.assertFalse(self.store._execution_observed(cap, row), (section, key))
        for key, wrong in (("post_invoked", False), ("ownership_transferred", False),
                ("native_is_valid", False), ("structure_checked", False), ("parameters_populated", False),
                ("build_id", "wrong"), ("class_name", "Other"), ("world_identity", 21),
                ("country_id", 1), ("validator_kind", "context_free_constant"), ("bindings", [])):
            row = copy.deepcopy(receipt(cap))
            row["response"]["payload"][key] = wrong
            self.assertFalse(self.store._execution_observed(cap, row), key)

    def test_body_reader_identity_requires_independent_native_request_digest_and_old_guards(self):
        import copy

        cap = candidate()
        row = receipt(cap)
        row.update(postcondition_verified=False,effect_query=None)
        row["response"]["payload"]["submission_writer"] = {'available':True,
            'scope':'command_token_and_complete_0x41_block.v1','member_sha256':'b'*64}
        row["capture_correlation"] = {"kind":"body_reader_identity",
            "submitted_write_member_sha256":"b"*64,"creator_member_sha256":"b"*64,
            "scope":"command_token_and_complete_0x41_block.v1",
            "body_sdk_fingerprint":cap.context.sdk_fingerprint,
            "world_identity":cap.context.world_identity,"class_name":cap.class_name,
            "creator_return_allocation":"0x456","clone_input_allocation":"0x456",
            "clone_output_allocation":"0x789","execution_allocation":"0x789","post_window_ns":100,
            "chain_revision":"reader_update_clone_first_dispatch.v1","first_pass_after_clone":True,
            "no_reuse_inside_links":True,"dispatch_pass_id":1}
        for n,key in enumerate(("entry","body","reader","accepted","clone","pass_begin","execution")):
            row['capture_correlation'][key+'_sequence'] = n+1
            row['capture_correlation'][key+'_monotonic_ns'] = 100+(100*n//6)
        self.assertTrue(self.store._execution_observed(cap,row))
        for key,wrong in (("submitted_write_member_sha256","c"*64),("creator_member_sha256","c"*64),
                ("scope","whole_body"),
                ("body_sdk_fingerprint","c"*64),("world_identity",21),("class_name","Other"),
                ("execution_allocation","0x888"),("creator_return_allocation",None),
                ("clone_input_allocation","0x888"),("clone_output_allocation","0x888"),
                ("chain_revision",None),("first_pass_after_clone",False),("no_reuse_inside_links",False),
                ("dispatch_pass_id",True),("clone_sequence",1),("accepted_sequence",9),
                ("post_window_ns",30_000_000_001),("post_window_ns",True)):
            changed = copy.deepcopy(row)
            changed["capture_correlation"][key] = wrong
            self.assertFalse(self.store._execution_observed(cap,changed),key)
        changed = copy.deepcopy(row)
        del changed["response"]["payload"]["submission_writer"]
        self.assertFalse(self.store._execution_observed(cap,changed))
        for key, wrong in (("scope", "whole_body"), ("available", False),
                ("member_sha256", "c" * 64)):
            changed = copy.deepcopy(row)
            changed["response"]["payload"]["submission_writer"][key] = wrong
            self.assertFalse(self.store._execution_observed(cap, changed), key)
        for key,wrong in (("native_is_valid",False),("bindings",[]),("country_id",1)):
            changed = copy.deepcopy(row)
            changed["response"]["payload"][key] = wrong
            self.assertFalse(self.store._execution_observed(cap,changed),key)
        changed = copy.deepcopy(row)
        changed["capture_window_complete"] = False
        self.assertFalse(self.store._execution_observed(cap,changed))

    def test_revalidation_preserves_observed_contract_and_later_effect_can_upgrade_same_request(self):
        cap = candidate()
        self.store.validated(cap, validation(cap))
        self.store.reserve("observed", cap, 0, cap.target)
        row = receipt(cap)
        row.update(postcondition_verified=False, effect_query=False)
        self.store.finish("observed", cap, row)
        self.store.validated(cap, validation(cap))
        self.assertEqual(self.store.get(cap.candidate_id).phase, CapabilityPhase.EXECUTION_OBSERVED)
        self.assertEqual(self.store.contracts()[0][0], "execution_observed")
        self.store.finish("observed", cap, receipt(cap))
        self.assertEqual(self.store.get(cap.candidate_id).phase, CapabilityPhase.LIVE_VERIFIED)
        self.assertEqual(self.store.statistics()["automatic_effect_promotions"], 1)

    def test_late_effect_for_completed_request_does_not_clear_a_later_reservation(self):
        cap = candidate()
        self.store.validated(cap, validation(cap))
        self.store.reserve("first", cap, 0, cap.target)
        row = receipt(cap)
        row.update(postcondition_verified=False, effect_query=None)
        self.store.finish("first", cap, row)
        self.store.reserve("second", cap, 0, cap.target)
        self.store.finish("first", cap, receipt(cap))
        self.assertEqual(self.store.get(cap.candidate_id).phase, CapabilityPhase.EXECUTION_PENDING)
        self.assertEqual([r["request_id"] for r in self.store.pending()], ["second"])
        with self.assertRaisesRegex(ValueError, "execution-eligible"):
            self.store.reserve("third", cap, 0, cap.target)

    def test_autonomous_acceptance_coalesces_boolean_goals_not_targets_or_explicit_agent_intents(self):
        def make(ref,setting):
            return candidate(bindings=(B(field="country",storage_kind="ref",reference_type="CCountry",value=0),
                B(field="colony",storage_kind="ref",reference_type="CColony",value=ref),
                B(field="setting",storage_kind="bool",reference_type="",value=int(setting))))
        first,opposite,new_generation=make(0x01000001,False),make(0x01000001,True),make(0x02000001,False)
        self.assertNotEqual(operation_identity(first),operation_identity(opposite))
        self.assertEqual(operation_identity(first,coalesce_boolean_goals=True),
                         operation_identity(opposite,coalesce_boolean_goals=True))
        self.assertNotEqual(operation_identity(first,coalesce_boolean_goals=True),
                            operation_identity(new_generation,coalesce_boolean_goals=True))
    def test_request_history_keeps_current_execution_truth_not_other_world_promotions(self):
        cap = candidate()
        self.store.validated(cap,validation(cap))
        self.store.reserve("current",cap,cap.actor_country_id,cap.target)
        self.store.finish("current",cap,receipt(cap))
        history = self.store.request_history()
        self.assertEqual([(r["command_name"],r["phase"]) for r in history],[(cap.command_name,"live_verified")])
        other = NativeCapabilityStore(self.store.path,context().model_copy(update={"world_identity":999}))
        self.assertEqual(other.request_history(),())
        self.assertTrue(other.contracts())

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = NativeCapabilityStore(
            Path(self.temp.name) / "capabilities.sqlite3", context()
        )

    def test_derived_actor_is_invocation_input_not_a_country_specific_capability(self):
        bindings=(B(field="fleet",storage_kind="ref",reference_type="CFleet",value=0x02000003),)
        def make(actor, values=bindings):
            return generated_capability(context(),"fixture_command","CFixture",values,
                                        "fleet_controller.fleet",actor_country_id=actor)
        first, second=make(0x03000004),make(0x04000004)
        self.assertEqual(first.target,{"field_fleet":0x02000003})
        self.assertNotEqual(first.candidate_id,second.candidate_id)
        self.assertEqual(self.store.contract_identity(first),self.store.contract_identity(second))
        with self.assertRaisesRegex(ValueError,"candidate-bound"):
            self.store.validated(first,validation(first))
        self.store.validated(first,validation(first).model_copy(update={"country_id":first.actor_country_id}))
        self.assertFalse(self.store.manifest(manifest()).tools)
        transport=NativeRecoveredCapabilityTransport(sdk_fingerprint=context().sdk_fingerprint,
            command_count=1,validation_action="validate_recovered_command",
            submission_action="post_recovered_candidate",game_thread="CGameIdler",
            candidate_bound=True,single_player_only=True,actor_binding="command_parameter_or_fleet_controller")
        compiled=manifest().model_copy(update={"recovered_capabilities":transport})
        self.assertEqual(self.store.manifest(compiled).tools[0].verification_state,"native_valid")
        with self.assertRaisesRegex(ValueError,"Derived actor"):
            make(0x03000004,bindings+(bindings[0].model_copy(update={"field":"other"}),))
        with self.assertRaisesRegex(ValueError,"Derived actor"):
            make(None)

    def test_object_actor_is_generic_but_requires_the_loaded_transport(self):
        bindings=(B(field="leaders",storage_kind="reference_array",reference_type="CLeader",value=0,
                    reference_ids=(0x02000001,0x03000002)),)
        def make(actor):
            return generated_capability(context(),"fixture_command","CFixture",bindings,
                                        "object_country.leaders",actor_country_id=actor)
        first, second=make(0x04000003),make(0x05000003)
        self.assertNotEqual(first.candidate_id,second.candidate_id)
        self.assertEqual(self.store.contract_identity(first),self.store.contract_identity(second))
        self.store.validated(first,validation(first).model_copy(update={"country_id":first.actor_country_id}))
        for mode,count in (("command_parameter",0),("command_parameter_or_fleet_controller",0),
                           ("command_parameter_or_object_country",1)):
            transport=NativeRecoveredCapabilityTransport(sdk_fingerprint=context().sdk_fingerprint,
                command_count=1,validation_action="validate_recovered_command",submission_action="post_recovered_candidate",
                game_thread="CGameIdler",candidate_bound=True,single_player_only=True,actor_binding=mode)
            self.assertEqual(len(self.store.manifest(manifest().model_copy(update={"recovered_capabilities":transport})).tools),count)
        for invalid in ((),(0xffffffff,),(0x02000001,0x02000001)):
            with self.assertRaisesRegex(ValueError,"references"):
                generated_capability(context(),"fixture_command","CFixture",
                    (bindings[0].model_copy(update={"reference_ids":invalid}),),
                    "object_country.leaders",actor_country_id=0x04000003)
        with self.assertRaisesRegex(ValueError,"Derived actor"):
            generated_capability(context(),"fixture_command","CFixture",
                (B(field="site",storage_kind="ref",reference_type="CArchaeologicalSite",value=1),),
                "object_country.site",actor_country_id=0)

    def test_compiled_actor_type_list_gates_new_projections_without_erasing_evidence(self):
        from pydantic import ValidationError
        from iag.stellaris.execution.native_runtime import LEGACY_OBJECT_COUNTRY_TYPES

        transport = NativeRecoveredCapabilityTransport(sdk_fingerprint=context().sdk_fingerprint,
            command_count=1,validation_action="validate_recovered_command",submission_action="post_recovered_candidate",
            game_thread="CGameIdler",candidate_bound=True,single_player_only=True,
            actor_binding="command_parameter_or_object_country")
        self.assertEqual(transport.object_country_types, LEGACY_OBJECT_COUNTRY_TYPES)
        for kind in ("CColony", "CStarbase"):
            with self.subTest(kind=kind):
                cap = generated_capability(context(), "fixture_" + kind.lower(), "CFixture",
                    (B(field="target", storage_kind="ref", reference_type=kind, value=0x02000003),),
                    "object_country.target", actor_country_id=0x03000004)
                self.store.validated(cap, validation(cap).model_copy(update={"country_id": cap.actor_country_id}))
                compiled = manifest().model_copy(update={"recovered_capabilities": transport})
                with self.assertRaises(KeyError):
                    self.store.manifest(compiled).get(cap.tool.action_type)
                current = transport.model_copy(update={"object_country_types": (*LEGACY_OBJECT_COUNTRY_TYPES, kind)})
                tool = self.store.manifest(compiled.model_copy(update={"recovered_capabilities": current})).get(cap.tool.action_type)
                self.assertEqual(tool.verification_state, "native_valid")
                self.assertTrue(tool.execution_available)
                self.assertEqual(self.store.get(cap.candidate_id).phase, CapabilityPhase.NATIVE_VALID)
        for types in (("CColony", "CColony"), ("not-a-type",)):
            with self.assertRaises(ValidationError):
                NativeRecoveredCapabilityTransport.model_validate({
                    **transport.model_dump(), "object_country_types": types})


    def test_signed_generated_contract_and_candidate_stage(self):
        cap = candidate()
        self.store.generated(cap)
        self.assertEqual(cap.target, {"field_coordinate": -(1 << 63)})
        self.assertEqual(cap.tool.parameters[0].parameter_type, "int64")
        self.assertFalse(self.store.manifest(manifest()).tools)
        self.store.validated(cap, validation(cap))
        tool = self.store.manifest(manifest()).get(cap.tool.action_type)
        self.assertEqual(tool.verification_state, "native_valid")
        self.assertEqual(tool.candidate_ids, (cap.candidate_id,))

    def test_one_complete_effect_automatically_promotes(self):
        cap = candidate()
        self.store.validated(cap, validation(cap))
        self.store.reserve("first", cap, 0, cap.target)
        result = self.store.finish("first", cap, receipt(cap))
        self.assertEqual(result.outcome, NativeRuntimeOutcome.CONFIRMED)
        self.assertEqual(
            self.store.get(cap.candidate_id).phase, CapabilityPhase.LIVE_VERIFIED
        )
        self.assertEqual(
            self.store.manifest(manifest())
            .get(cap.tool.action_type)
            .verification_state,
            "live_verified",
        )
        self.assertEqual(self.store.statistics()["automatic_effect_promotions"], 1)
        self.store.finish("first", cap, receipt(cap))
        self.assertEqual(self.store.statistics()["automatic_effect_promotions"], 1)

    def test_observed_prepost_rejection_clears_only_its_own_reservation(self):
        cap = candidate()
        self.store.validated(cap, validation(cap))
        self.store.reserve("prepost", cap, 0, cap.target)
        rejected = self.store.reject_before_post(
            "prepost", cap, "Reference generation changed"
        )
        self.assertEqual(rejected.outcome, NativeRuntimeOutcome.REJECTED)
        self.assertFalse(self.store.pending())
        with self.assertRaises(ValueError):
            self.store.reserve("not-validated", cap, 0, cap.target)
        self.store.validated(cap, validation(cap))
        self.assertIsNone(self.store.reserve("fresh-validity", cap, 0, cap.target))

    def test_second_instance_does_not_count_as_new_type_promotion(self):
        first = candidate()
        self.store.validated(first, validation(first))
        self.store.reserve("first", first, 0, first.target)
        self.store.finish("first", first, receipt(first))
        second = candidate(
            bindings=(
                first.bindings[0],
                first.bindings[1].model_copy(update={"value": 99}),
            )
        )
        self.store.validated(second, validation(second))
        self.store.reserve("second", second, 0, second.target)
        self.store.finish("second", second, receipt(second))
        self.assertEqual(self.store.statistics()["automatic_effect_promotions"], 1)
        self.assertEqual(
            self.store.statistics()["request_phases"], {"live_verified": 2}
        )

    def test_historical_unresolved_post_does_not_grant_grade_or_allow_replay(self):
        cap = candidate()
        old = receipt(cap)
        old.update(executed=False, postcondition_verified=False)
        self.store.import_unresolved(cap, "legacy", old, "old/report.json", "b" * 64)
        self.store.import_unresolved(cap, "legacy", old, "old/report.json", "b" * 64)
        self.assertEqual(len(self.store.pending()), 1)
        self.assertFalse(self.store.contracts())
        with self.assertRaisesRegex(ValueError, "outstanding"):
            self.store.reserve("new-id", cap, 0, cap.target)
        with self.assertRaisesRegex(ValueError, "Pending execution"):
            self.store.validated(cap, validation(cap))

    def test_parameters_world_and_actor_cannot_reuse_prior_validity(self):
        cap = candidate()
        self.store.validated(cap, validation(cap))
        for country, target in [(1, cap.target), (0, {"field_coordinate": 0})]:
            with self.assertRaises(ValueError):
                self.store.reserve("bad", cap, country, target)
        changed = cap.model_copy(update={"target": {"field_coordinate": 0}})
        with self.assertRaisesRegex(ValueError, "contract changed"):
            self.store.reserve("bad", changed, 0, changed.target)
        with self.assertRaises(ValueError):
            self.store.validated(
                cap, validation(cap).model_copy(update={"world_identity": 21})
            )

    def test_constant_true_is_not_enough(self):
        cap = candidate()
        with self.assertRaisesRegex(ValueError, "predicate-backed"):
            self.store.validated(
                cap,
                validation(cap).model_copy(
                    update={"validator_kind": "context_free_constant"}
                ),
            )
        self.assertFalse(self.store.manifest(manifest()).tools)

    def test_unknown_result_blocks_new_ids_and_survives_restart(self):
        cap = candidate()
        self.store.validated(cap, validation(cap))
        self.store.reserve("uncertain", cap, 0, cap.target)
        self.store.indeterminate("uncertain", cap, "socket timeout after write")
        reopened = NativeCapabilityStore(self.store.path, context())
        result = reopened.reserve("uncertain", cap, 0, cap.target)
        self.assertEqual(result.evidence["capability_phase"], "indeterminate")
        with self.assertRaisesRegex(ValueError, "outstanding"):
            reopened.reserve("fresh-id", cap, 0, cap.target)
        tool = reopened.manifest(manifest()).get(cap.tool.action_type)
        self.assertNotIn(cap.candidate_id, tool.candidate_ids)
        self.assertTrue(tool.candidate_validation_required)

    def test_crash_after_reservation_cannot_replay(self):
        cap = candidate()
        self.store.validated(cap, validation(cap))
        self.store.reserve("reserved", cap, 0, cap.target)
        result = NativeCapabilityStore(self.store.path, context()).reserve(
            "reserved", cap, 0, cap.target
        )
        self.assertEqual(result.outcome, NativeRuntimeOutcome.PENDING)
        self.assertFalse(result.evidence["automatic_retry_permitted"])

    def test_acceptance_without_effect_does_not_promote(self):
        cap = candidate()
        self.store.validated(cap, validation(cap))
        self.store.reserve("accepted", cap, 0, cap.target)
        row = receipt(cap)
        row.update(executed=False, postcondition_verified=False, effect_query=False)
        result = self.store.finish("accepted", cap, row)
        self.assertEqual(result.evidence["capability_phase"], "accepted_unverified")
        self.assertEqual(
            self.store.manifest(manifest())
            .get(cap.tool.action_type)
            .verification_state,
            "native_valid",
        )

    def test_mismatched_binding_or_incomplete_capture_does_not_promote(self):
        cap = candidate()
        row = receipt(cap)
        row["response"]["payload"]["bindings"][1]["value"] = 0
        self.assertFalse(self.store._verified(cap, row))
        row = receipt(cap)
        row["capture_window_complete"] = False
        self.assertFalse(self.store._verified(cap, row))

    def test_native_valid_is_discovered_and_called_through_real_broker(self):
        cap = candidate()
        self.store.validated(cap, validation(cap))
        store = self.store

        class Provider:
            calls = 0

            def manifest(self, compiled):
                return store.manifest(compiled)

            def execute(
                self, *, request_id, action_type, country_id, target, candidate_id
            ):
                self.calls += 1
                current = store.get(candidate_id)
                cached = store.reserve(request_id, current, country_id, target)
                return cached or store.finish(request_id, current, receipt(current))

        provider = Provider()
        client = NativeRuntimeClient("unused")
        client._manifest = manifest()
        client.ensure_available = lambda: True
        client.available = lambda: True
        backend = NativeRuntimeBackend(
            {"native_runtime_enabled": True},
            client_factory=lambda *a, **k: client,
            capabilities=provider,
        )
        broker = ExecutionBroker(
            registry=builtin_action_registry(),
            backends=(backend,),
            application_action_types={"etc": frozenset()},
            snapshot_validator=lambda snapshot: None,
            candidate_validator=lambda action: None,
        )
        discovered = broker.capabilities()
        self.assertTrue(
            next(
                t for t in discovered.tools if t.action_type == cap.tool.action_type
            ).execution_ready
        )
        spec = broker.registry.get(cap.tool.action_type)
        self.assertEqual(spec.verification_state, VerificationState.NATIVE_VALID)
        target = spec.validate_target(cap.target)
        action = PreparedAction(
            request_id="broker-native-" + Path(self.temp.name).name,
            action_intent_id="intent",
            application_id="etc",
            action_type=cap.tool.action_type,
            target=target,
            candidate=CandidateIdentity.for_target(cap.candidate_id, target),
            source_snapshot=SourceSnapshot(
                campaign_id="test", revision=1, save_sha256="b" * 64
            ),
            authority=ExecutionAuthority(
                application_id="etc",
                execution_authorized=True,
                granted_action_types=(cap.tool.action_type,),
                allowed_risk_classes=(ActionRisk.IRREVERSIBLE_STATE_CHANGE,),
                actor_country_id=0,
            ),
        )
        self.assertEqual(broker.execute(action).status, "confirmed_by_packet")
        self.assertEqual(provider.calls, 1)
        self.assertEqual(broker.execute(action).status, "confirmed_by_packet")
        self.assertEqual(provider.calls, 1)
        broker.capabilities()
        self.assertEqual(
            broker.registry.get(cap.tool.action_type).verification_for(
                BackendId.NATIVE_RUNTIME
            ),
            VerificationState.LIVE_VERIFIED,
        )

    def test_semantic_aliases_preserve_verified_empty_template_contract(self):
        cap = generated_capability(
            context(),
            "create_new_fleet_template_command",
            "CCreateNewFleetTemplateCommand",
            (
                B(
                    field="country",
                    storage_kind="ref",
                    reference_type="CCountry",
                    value=0,
                ),
                B(
                    field="is_human_request",
                    storage_kind="bool",
                    reference_type="",
                    value=1,
                ),
            ),
            "country",
        )
        self.assertEqual(cap.tool.action_type, "create_fleet_template")
        self.assertEqual(cap.scope, "empty_owned_fleet_template")
        self.assertEqual(cap.target, {})
        self.assertEqual(cap.tool.risk_class, "state_change_requires_fresh_save")

    def test_command_contract_and_grade_are_not_country_or_world_identities(self):
        cap = candidate()
        self.store.validated(cap, validation(cap))
        other = generated_capability(
            context(),
            cap.command_name,
            cap.class_name,
            (cap.bindings[0].model_copy(update={"value": 0x01000002}), cap.bindings[1]),
            "country",
        )
        result = validation(other).model_copy(update={"country_id": 0x01000002})
        self.store.validated(other, result)
        self.assertNotEqual(other.candidate_id, cap.candidate_id)
        self.assertEqual(
            self.store.contract_identity(other), self.store.contract_identity(cap)
        )
        self.assertEqual(len(self.store.contracts()), 1)
        self.store.reserve("proof", cap, 0, cap.target)
        self.store.finish("proof", cap, receipt(cap))
        next_world = context().model_copy(
            update={"world_identity": 21, "instance_id": 31}
        )
        reopened = NativeCapabilityStore(self.store.path, next_world)
        self.assertFalse(reopened.candidates())
        self.assertEqual(
            reopened.manifest(manifest()).get(cap.tool.action_type).verification_state,
            "live_verified",
        )
        self.assertTrue(
            reopened.manifest(manifest())
            .get(cap.tool.action_type)
            .candidate_validation_required
        )


if __name__ == "__main__":
    unittest.main()
