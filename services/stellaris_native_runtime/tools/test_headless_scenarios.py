"""Offline scenario selection tests; no Stellaris process or remote operations."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
from headless_scenarios import (
    FixtureInventory,
    Gap,
    NativeObservation,
    ObjectInventory,
    Provenance,
    SceneBudget,
    ScenePlanner,
    fixture_differences,
    inspect_fixture,
    main,
)
from sdk_recovery.emit_ogas import catalog_fingerprint


def sdk_field(name="object", kind="ref", **kwargs):
    return {"name": name, "kind": kind, "ref": "CFleet" if kind == "ref" else None,
        "linux_off": 28, "confidence": "direct_dataflow", "evidence_rva": 4096,
        "writer": "CWriter::Write", **kwargs}


def command(name="unrelated_name", fields=None, **kwargs):
    fields = [sdk_field()] if fields is None else fields
    return {"class": "CExample", "token_name": name, "fields": fields, "population_fields": fields,
        "size": 32, "factory": 100, "is_valid": 200, "vtable": 300,
        "deleting_destructor": 400, "lifecycle_probe_safe": True,
        "factory_evidence": {"writes": []}, **kwargs}


def catalog(*commands):
    return {"platform": "linux-x86_64", "build_id": "exact", "sha256": "binary",
        "commands": list(commands or [command()]),
        "object_databases": [{"class": "CFleet"}, {"class": "CCountry"}, {"class": "CWar"}],
        "definition_databases": []}


def fixture(digest="current", objects=None, path=None):
    evidence = Provenance("test_save", "/fixture.sav", digest)
    objects = objects if objects is not None else {"CFleet": ("present", (0x1000007,))}
    return FixtureInventory(path or str(Path(digest + ".sav").resolve()), digest, "2200.01.01", "4.5.2",
        tuple(ObjectInventory(typ, state, len(refs) if state != "unknown" else None,
            refs, False, evidence) for typ, (state, refs) in objects.items()), evidence)


def policy(steps=(30, 180, 180), saves=()):
    return SimpleNamespace(steps=list(steps), saves=list(saves), prerequisite=lambda name, reason:
        "research_technology_command" if (name, reason) ==
        ("cancel_research_technology_command", "no_country_research_candidate") else None)


def observation(sdk, reason, **kwargs):
    return NativeObservation(sdk["commands"][0]["token_name"], reason,
        catalog_fingerprint(sdk), "current", Provenance("native_response", "response.json"), **kwargs)


def artifact(sdk, rows):
    return {"build_id": sdk["build_id"], "elf_sha256": sdk["sha256"],
        "sdk_fingerprint": catalog_fingerprint(sdk), "commands": rows}


def codes(plan, category=None):
    return {c.code for c in plan.conditions if category is None or c.category == category}


class FixtureTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "real-source.sav"

    def save(self, text):
        with zipfile.ZipFile(self.path, "w") as archive:
            archive.writestr("meta", 'version="Cygnus v4.5.2"\ndate="2200.01.01"\n')
            archive.writestr("gamestate", text)
        return self.path

    def test_existing_index_preserves_full_generation_ids_and_bounded_samples(self):
        self.save("fleet={\n16777223={ owner=0 }\n33554440={ owner=0 }\n}\n")
        result = inspect_fixture(self.path, catalog(), per_type=1)
        fleets = result.object("CFleet")
        self.assertEqual(fleets.state, "present")
        self.assertEqual(fleets.available, 2)
        self.assertEqual(fleets.references, (16777223,))
        self.assertTrue(fleets.truncated)
        self.assertEqual(result.date, "2200.01.01")
        self.assertEqual(len(result.sha256), 64)

    def test_empty_table_absent_but_missing_table_unknown(self):
        result = inspect_fixture(self.save("fleet={\n}\n"), catalog())
        self.assertEqual(result.object("CFleet").state, "absent")
        self.assertEqual(result.object("CWar").state, "unknown")

    def test_unmapped_manager_is_not_an_empty_world(self):
        result = inspect_fixture(self.save("war={\nunknown_manager={\n9={ a=1 }\n}\n}\n"), catalog())
        self.assertEqual(result.object("CWar").state, "unknown")
        self.assertIsNone(result.object("CWar").available)

    def test_partial_numeric_parse_cannot_prove_absence(self):
        result = inspect_fixture(self.save("fleet={\n7=\nnone\nunsupported_payload=yes\n}\n"), catalog())
        self.assertEqual(result.object("CFleet").state, "unknown")

    def test_exact_sdk_collection_binding_reuses_save_parser(self):
        sdk = catalog()
        sdk["save_collection_bindings"] = [{"native_type": "CAstralRift", "collection_key": "rifts"}]
        result = inspect_fixture(self.save("astral_rifts={\nrifts={\n33554441={ a=1 }\n}\n}\n"), sdk)
        self.assertEqual(result.object("CAstralRift").references, (33554441,))
        self.assertEqual(result.object("CAstralRift").provenance.details["schema_resolution"],
                         "sdk_native_collection_binding")

    def test_existing_nested_construction_schema(self):
        result = inspect_fixture(self.save("construction={\nqueue_mgr={\nqueues={\n7={ owner=0 }\n}\n}\n}\n"), catalog())
        self.assertEqual(result.object("CConstructionQueue").references, (7,))
        self.assertEqual(result.object("CConstructionQueueItem").state, "unknown")

    def test_changed_save_cannot_publish_inventory(self):
        self.save("fleet={\n}\n")
        with patch("headless_scenarios._sha", side_effect=["before", "after"]), self.assertRaisesRegex(ValueError, "changed"):
            inspect_fixture(self.path, catalog())

    def test_output_exclusive_and_offline(self):
        self.save("fleet={\n16777223={ owner=0 }\n}\n")
        sdk_path = Path(self.directory.name) / "sdk.json"
        sdk_path.write_text(json.dumps(catalog()), encoding="utf-8")
        out = Path(self.directory.name) / "inventory.json"
        args = ["--sdk", str(sdk_path), "--save", str(self.path), "--output", str(out)]
        main(args)
        report = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(report["native_calls"], 0)
        self.assertEqual(report["executions"], 0)
        self.assertEqual(report["catalog_commands"], 1)
        with self.assertRaises(FileExistsError):
            main(args)


class SceneTests(unittest.TestCase):
    def test_all351_inventory_covers_fields_without_command_name_rules(self):
        sdk = catalog(*(command("arbitrary_" + str(i), [sdk_field(ref="CWar")]) for i in range(351)))
        report = ScenePlanner(sdk).inventory(fixture(objects={"CWar": ("absent", ())}))
        self.assertEqual(report["catalog_commands"], 351)
        self.assertEqual(report["field_count"], 351)
        self.assertTrue(all(r["fields"][0]["native_type"] == "CWar" for r in report["commands"]))
        self.assertEqual(report["independent_conditions_not_additive"][Gap.SCENE.value], 351)
        self.assertEqual(report["native_calls"], 0)

    def test_word_war_does_not_create_war_requirement(self):
        sdk = catalog(command("create_war_event_command"))
        plan = ScenePlanner(sdk).plan("create_war_event_command", fixture())
        self.assertEqual({p.native_type for p in plan.fields}, {"CFleet"})
        self.assertFalse(any(c.category == Gap.SCENE for c in plan.conditions))

    def test_missing_table_is_unknown_not_absence_or_abi(self):
        plan = ScenePlanner(catalog()).plan("unrelated_name", fixture(objects={}))
        self.assertIn("save_collection_not_proven", codes(plan, Gap.UNKNOWN))
        self.assertFalse(codes(plan, Gap.SCENE))
        self.assertFalse(codes(plan, Gap.STRUCTURAL))

    def text_catalog(self, **kwargs):
        f = sdk_field("label", "native_text_value", native_type="CPersistentName", native_size=88,
            linux_off=32, assignment_rva=900, native_copy_parameter_evidence=[{"constructor_rva": 1000}])
        return catalog(command(fields=[f], size=120,
            factory_evidence={"writes": [{"offset": 28, "width": 4}]}, **kwargs))

    def test_explicit_research_text_satisfies_only_caller_requirement(self):
        planner = ScenePlanner(self.text_catalog(), scenario_planner=policy())
        missing = planner.plan("unrelated_name", fixture())
        self.assertIn("caller_text_required", codes(missing, Gap.CALLER))
        self.assertFalse(missing.alternatives)
        supplied = planner.plan("unrelated_name", fixture(), caller_inputs={"label": "OGAS offline research"})
        self.assertFalse(codes(supplied, Gap.CALLER))
        self.assertTrue(supplied.fields[0].caller_supplied)
        self.assertIn("business_effect_query_required_before_automatic_submission", codes(supplied))

    def test_bad_caller_text_and_abi_failure_remain_distinct(self):
        planner = ScenePlanner(self.text_catalog(lifecycle_probe_safe=False))
        plan = planner.plan("unrelated_name", fixture(), caller_inputs={"label": 0})
        self.assertIn("caller_input_invalid", codes(plan, Gap.CALLER))
        self.assertIn("lifecycle_effects", codes(plan, Gap.STRUCTURAL))
        self.assertFalse(codes(plan, Gap.SCENE))

    def test_unproven_name_field_is_binding_unknown_not_free_text(self):
        f = sdk_field("name", "string", native_type="CString", native_size=48, assignment_rva=900)
        plan = ScenePlanner(catalog(command(fields=[f], size=80))).plan("unrelated_name", fixture())
        self.assertEqual(plan.fields[0].source, "parameter_binding_not_yet_recovered")
        self.assertFalse(codes(plan, Gap.CALLER))

    def test_definition_gap_is_not_absent_native_object(self):
        f = sdk_field("technology", "string", indirect=True, definition_type="CTechnology", linux_off=32)
        plan = ScenePlanner(catalog(command(fields=[f], size=40,
            factory_evidence={"writes": [{"offset": 28, "width": 4}]}))).plan("unrelated_name", fixture())
        self.assertIn("effective_definition_database_or_content_mapping_required", codes(plan, Gap.UNKNOWN))
        self.assertFalse(codes(plan, Gap.SCENE))

    def test_all_structural_gaps_prevent_futile_advancement(self):
        sdk = catalog(command(factory=0, lifecycle_probe_safe=False))
        plan = ScenePlanner(sdk, scenario_planner=policy()).plan("unrelated_name", fixture())
        self.assertIn("missing_native_factory", codes(plan, Gap.STRUCTURAL))
        self.assertIn("lifecycle_effects", codes(plan, Gap.STRUCTURAL))
        self.assertFalse(any(c.kind == "advance" for c in plan.alternatives))

    def test_fixture_selection_uses_objects_not_filename(self):
        current = fixture(objects={"CFleet": ("absent", ())})
        bad = fixture("has-many-wars", {"CFleet": ("unknown", ())})
        good = fixture("plain", {"CFleet": ("present", (0x2000007,))})
        planner = ScenePlanner(catalog(), [bad, good], budget=SceneBudget(max_alternatives=1))
        plan = planner.plan("unrelated_name", current)
        self.assertEqual(plan.alternatives[0].fixture_sha256, "plain")
        self.assertEqual(plan.alternatives[0].differences[0]["native_type"], "CFleet")
        self.assertTrue(plan.alternatives_truncated)
        self.assertIn("verify_fixture_sha256_before_load_and_rebind_new_session",
            {v.check for v in plan.alternatives[0].verification})

    def test_existing_schedule_is_read_without_consuming(self):
        alternate = fixture("alternate", {"CFleet": ("present", (7, 8))})
        p = policy(saves=[alternate.path])
        sdk = catalog()
        planner = ScenePlanner(sdk, [alternate], scenario_planner=p)
        plan = planner.plan("unrelated_name", fixture(), observations=[
            observation(sdk, "native_is_valid_false_unclassified", native_is_valid=False)])
        self.assertEqual([c.kind for c in plan.alternatives], ["load", "advance"])
        self.assertEqual(p.steps, [30, 180, 180])
        exhausted = planner.plan("unrelated_name", fixture(), advanced_days=390,
            advanced_steps=3, tried_fixtures=[alternate.sha256])
        self.assertFalse(exhausted.alternatives)

    def test_scene_differences_do_not_claim_legality(self):
        result = fixture_differences(fixture(), fixture("after", {"CFleet": ("present", (7, 8))}))
        self.assertEqual(result[0]["native_legality"], "unknown")
        self.assertTrue(result[0]["reference_sample_changed"])

    def test_bounded_native_failure_never_proves_universal_absence(self):
        sdk = catalog()
        failures = [observation(sdk, reason, truncated=True, native_is_valid=False) for reason in (
            "no_owned_colony_with_bounded_zone_lists", "no_native_building_slot_in_bounded_search",
            "candidate_index_exhausted", "native_is_valid_false_unclassified")]
        plan = ScenePlanner(sdk).plan("unrelated_name", fixture(), observations=failures)
        self.assertFalse(codes(plan, Gap.SCENE))
        self.assertFalse(codes(plan, Gap.PRECONDITION))
        self.assertIn("native_is_valid_false_unclassified", codes(plan, Gap.UNKNOWN))

    def test_proven_native_rule_false_is_independent_precondition(self):
        sdk = catalog(command(**{"class": "CResearchTechnologyCommand"}))
        plan = ScenePlanner(sdk).plan("unrelated_name", fixture(), observations=[observation(sdk,
            "native_rule_false", producer_source="country_research_alternatives", native_rule_valid=False)])
        self.assertIn("native_rule_false", codes(plan, Gap.PRECONDITION))

    def test_known_start_before_cancel_requires_current_evidence_and_capability(self):
        sdk = catalog(command("cancel_research_technology_command", **{"class": "CCancelResearchTechnologyCommand"}))
        planner = ScenePlanner(sdk, scenario_planner=policy(steps=()))
        obs = observation(sdk, "no_country_research_candidate", producer_source="country_current_research", truncated=False)
        args = {"observations": [obs], "available_capabilities": ["research_technology_command"]}
        plan = planner.plan("cancel_research_technology_command", fixture(), **args)
        self.assertEqual(plan.alternatives[0].kind, "prerequisite")
        self.assertEqual(plan.alternatives[0].command_name, "research_technology_command")
        self.assertIn("prerequisite_effect_confirmed_for_same_actor_before_retry",
                      {v.check for v in plan.alternatives[0].verification})
        historical = planner.plan("cancel_research_technology_command", fixture("new-world"), **args)
        self.assertFalse(historical.alternatives)
        self.assertIn("historical_native_observation_not_current_fixture", codes(historical, Gap.UNKNOWN))
        unavailable = planner.plan("cancel_research_technology_command", fixture(), observations=[obs])
        self.assertFalse(unavailable.alternatives)
        self.assertIn("proven_prerequisite_capability_unavailable", codes(unavailable))

    def test_truncated_or_wrong_source_cannot_trigger_prerequisite(self):
        sdk = catalog(command("cancel_research_technology_command", **{"class": "CCancelResearchTechnologyCommand"}))
        planner = ScenePlanner(sdk, scenario_planner=policy(steps=()))
        for source, truncated in (("country_current_research", True), ("other", False)):
            plan = planner.plan("cancel_research_technology_command", fixture(), observations=[observation(
                sdk, "no_country_research_candidate", producer_source=source, truncated=truncated)],
                available_capabilities=["research_technology_command"])
            self.assertFalse(plan.alternatives)

    def test_uses_existing_headless_scenario_planner_directly(self):
        from headless_validation import ScenarioPlanner

        sdk = catalog(command("cancel_research_technology_command", **{"class": "CCancelResearchTechnologyCommand"}))
        policy_instance = ScenarioPlanner(steps=(), saves=())
        planner = ScenePlanner(sdk, scenario_planner=policy_instance)
        obs = observation(sdk, "no_country_research_candidate", producer_source="country_current_research", truncated=False)
        plan = planner.plan("cancel_research_technology_command", fixture(), observations=[obs],
            available_capabilities=["research_technology_command"])
        self.assertEqual(plan.alternatives[0].command_name,
            policy_instance.prerequisite("cancel_research_technology_command", obs.reason))

    def test_artifact_requires_exact_sdk_metadata_not_just_build(self):
        sdk = catalog()
        stale = artifact(sdk, [])
        stale["sdk_fingerprint"] = "stale"
        with self.assertRaisesRegex(ValueError, "identity"):
            ScenePlanner(sdk, constraint_report=stale)
        with self.assertRaisesRegex(ValueError, "binary"):
            ScenePlanner(sdk, semantic_audit={**stale, "elf_sha256": "other"})

    def test_reuse_existing_guard_evaluator_only_proven_guard_blocks(self):
        sdk = catalog(command(fields=[sdk_field("value", "i32")]))
        guard = {"left": ["field", "value"], "right": ["constant", 1],
            "required_operator": "==", "bit_width": 32, "necessity": "proven_rejection_guard"}
        report = artifact(sdk, [{"command_name": "unrelated_name", "native_constraints": {"guards": [guard]}}])
        planner = ScenePlanner(sdk, constraint_report=report)
        failed = planner.plan("unrelated_name", fixture(), caller_inputs={"value": 0})
        self.assertIn("native_rejection_guard", codes(failed, Gap.PRECONDITION))
        unknown = planner.plan("unrelated_name", fixture())
        self.assertIn("native_rejection_guard", codes(unknown, Gap.UNKNOWN))
        guard["necessity"] = "UNKNOWN"
        advisory = ScenePlanner(sdk, constraint_report=report).plan("unrelated_name", fixture(), caller_inputs={"value": 0})
        self.assertFalse(codes(advisory, Gap.PRECONDITION))

    def test_script_scope_hints_remain_unknown(self):
        sdk = catalog()
        report = artifact(sdk, [{"command_name": "unrelated_name", "scope_hints": [{"rule": "is_legal"}]}])
        plan = ScenePlanner(sdk, constraint_report=report).plan("unrelated_name", fixture())
        self.assertIn("script_rule_scope_necessity_or_fact_requires_verification", codes(plan, Gap.UNKNOWN))
        self.assertFalse(codes(plan, Gap.PRECONDITION))

    def test_budgets_duplicate_fixtures_and_input_typo_fail_closed(self):
        with self.assertRaises(ValueError):
            SceneBudget(max_days=True)
        with self.assertRaises(ValueError):
            ScenePlanner(catalog(), [fixture(), fixture()])
        with self.assertRaises(ValueError):
            ScenePlanner(catalog()).plan("unrelated_name", fixture(), caller_inputs={"typo": 2})
        with self.assertRaises(ValueError):
            ScenePlanner(catalog()).plan("unrelated_name", fixture(), advanced_days=-1)

    def test_native_validation_adapter_uses_actual_parameter_source_and_truncation(self):
        evidence = Provenance("native_response", "response.json")
        row = {"command_name": "unrelated_name", "reason": "no_country_research_candidate",
            "parameter_source": "country_current_research", "native_is_valid": None,
            "native_rule_valid": None, "candidate_scan_truncated": False, "status": "missing_parameters"}
        result = NativeObservation.from_validation(row, sdk_fingerprint="sdk", fixture_sha256="save", provenance=evidence)
        self.assertEqual(result.producer_source, "country_current_research")
        self.assertIs(result.truncated, False)
        self.assertEqual(result.provenance, evidence)

    def test_wrong_producer_class_cannot_prove_business_precondition(self):
        sdk = catalog()
        plan = ScenePlanner(sdk).plan("unrelated_name", fixture(), observations=[observation(sdk,
            "native_rule_false", producer_source="country_research_alternatives", native_rule_valid=False)])
        self.assertFalse(codes(plan, Gap.PRECONDITION))

    def test_scalar_binding_gap_alone_does_not_suggest_natural_time(self):
        sdk = catalog(command(fields=[sdk_field("value", "i32")]))
        plan = ScenePlanner(sdk, scenario_planner=policy()).plan("unrelated_name", fixture())
        self.assertFalse(plan.alternatives)

    def test_ordered_reference_input_and_absence_are_independent(self):
        f = sdk_field("fleets", "reference_array", ref="CFleet", native_size=24, assignment_rva=900,
            linux_off=32)
        sdk = catalog(command(fields=[f], size=56, factory_evidence={"writes": [{"offset": 28, "width": 4}]}))
        plan = ScenePlanner(sdk).plan("unrelated_name", fixture(objects={"CFleet": ("absent", ())}))
        self.assertIn("caller_selects_nonempty_ordered_reference_list", codes(plan, Gap.CALLER))
        self.assertIn("object_absent_in_frozen_fixture", codes(plan, Gap.SCENE))
        supplied = ScenePlanner(sdk).plan("unrelated_name", fixture(), caller_inputs={"fleets": [0x1000007]})
        self.assertTrue(supplied.fields[0].caller_supplied)
        self.assertFalse(codes(supplied, Gap.CALLER))


if __name__ == "__main__":
    unittest.main()
