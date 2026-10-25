"""Offline frontier integration tests; no runtime socket or game process opened."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from headless_frontier import (
    CatalogFrontier, bindings_fingerprint, classify_catalog, generic_coverage, main, plan_constraints,
    probe_frontier_round, read_search_history, scenario_fingerprint, validate_worker_isolation, validation_provenance as raw_provenance, worker_for,
)
from sdk_recovery.emit_ogas import catalog_fingerprint, recovered_command_name
from iag.stellaris.execution.native_runtime import NativeCommandValidation, NativeRecoveredCommandCatalog

ROOT = Path(__file__).resolve().parents[3]
SDK = ROOT / ".runtime-evidence/coordinate-reuse-4.5.2-20261020-01/pass-02/recovered_linux_sdk.json"
BUILD = "fixture-exact-build"
SCENARIO = {"fixture_sha256": "a" * 64, "actor_country_id": 0, "facts": {"colonies": [17]}}
CONTEXT = {"pid": 17, "instance_id": 8, "world_identity": 99, "game_date": 130, "country_id": 0}


def validation_provenance(row, value, *, item=None):
    result = value.model_dump(mode='json') if hasattr(value, 'model_dump') else value
    return raw_provenance(row, result, item={**(item or {}), 'admission_context':{
        'build_id':BUILD, 'sdk_fingerprint':result['sdk_fingerprint'],
        'world_identity':CONTEXT['world_identity'], 'instance_id':CONTEXT['instance_id']}})


def field(name="country", kind="ref", offset=28, ref="CCountry", **extra):
    return {"name": name, "kind": kind, "linux_off": offset, "confidence": "direct_dataflow",
            "ref": ref if kind in {"ref", "reference_array"} else None, **extra}


def command(name="alpha_command", fields=None, **extra):
    values = [field()] if fields is None else fields
    widths = {"ref": 4, "bool": 1, "i32": 4, "u32": 4, "i64": 8, "definition_pointer": 8,
              "native_text_value": 32, "string": 32, "reference_array": 24}
    end = max([28] + [(f.get("linux_off") or 28) + widths.get(f["kind"], 4) for f in values])
    return {"class": "C" + name, "token_name": name, "factory": 32, "vtable": 64,
            "size": ((end + 7) // 8) * 8, "is_valid": 96, "deleting_destructor": 128,
            "fields": values, "population_fields": values, "lifecycle_probe_safe": True,
            "context_free_validator": False, **extra}


def sdk(*commands):
    return {"build_id": BUILD, "sha256": "b" * 64, "platform": "linux-x86_64",
            "object_databases": [{"class": typ, "database_rva": i + 100, "resolver_rva": 0}
                                 for i, typ in enumerate(("CCountry", "CShip", "CPlanet", "CColony"))],
            "commands": list(commands or [command()])}


def catalog(document, *, native=(), revision=7):
    return NativeRecoveredCommandCatalog.model_validate_json(json.dumps({
        "schema_version": "iag.recovered_command_catalog.v1", "build_id": document["build_id"],
        "process_id": CONTEXT["pid"], "instance_id": CONTEXT["instance_id"], "probe_revision": revision,
        "sdk_fingerprint": catalog_fingerprint(document),
        "commands": [recovered_command_name(c, i) for i, c in enumerate(document["commands"])],
        "native_candidate_commands": list(native),
    }))


def result(document, name="alpha_command", *, source="legacy_bounded", status="native_invalid",
           index=0, count=4, reason="fixture_rejection", bindings=None, **extra):
    meta = next(c for c in document["commands"] if c["token_name"] == name)
    called = status in {"native_valid", "native_invalid"}
    if bindings is None:
        bindings = [{"field": "country", "storage_kind": "ref", "reference_type": "CCountry", "value": 0}]
    return NativeCommandValidation.model_validate_json(json.dumps({
        "schema_version": "iag.native_command_validation.v2", "command_name": name,
        "class_name": meta["class"], "build_id": document["build_id"], "status": status, "reason": reason,
        "sdk_fingerprint":catalog_fingerprint(document), "instance_id":CONTEXT['instance_id'],
        "country_id": 0, "world_identity": 99, "candidate_index": index, "candidate_count": count,
        "candidate_scan_truncated": False, "candidate_source": source,
        "parameter_source": "legacy_independent_pools" if source == "legacy_bounded" else "external_constraint_plan",
        "candidate_identity": "c" * 64 if source != "legacy_bounded" else "", "structure_checked": True,
        "constructed_from_generated_metadata": True, "parameters_populated": called,
        "native_is_valid": status == "native_valid" if called else None,
        "validator_kind": "native_predicate", "factory_rva": 32, "vtable_rva": 64,
        "object_size": meta["size"], "submitted": False, "execution_verified": False, "destroyed": True,
        "run_game_update": False, "fixture_paused": True if source != "legacy_bounded" else None,
        "game_date_before": 130, "game_date_after": 130, "elapsed_us": 1, "create_us": 1,
        "populate_us": 1, "validate_us": 1, "destroy_us": 1, "bindings": bindings, **extra,
    }))


def generic(document, name="alpha_command", grade="native_valid", **context):
    meta = next(c for c in document["commands"] if c["token_name"] == name)
    return grade, {"command_name": name, "class_name": meta["class"], "context": {
        "build_id": document["build_id"], "sdk_fingerprint": catalog_fingerprint(document),
        "country_id": 456, "world_identity": 987, "process_id": 777, **context,
    }}


class CatalogTests(unittest.TestCase):
    def test_execution_observed_contract_exits_structure_search_without_claiming_effect(self):
        document = sdk(command())
        contracts = [generic(document, grade='execution_observed')]
        frontier = CatalogFrontier(document, catalog(document), contracts=contracts)
        self.assertEqual(generic_coverage(contracts, document), {'alpha_command': 'execution_observed'})
        self.assertFalse(frontier.select(SCENARIO))
        self.assertEqual(frontier.covered['alpha_command'], 'execution_observed')
        frontier.refresh_coverage([generic(document, grade='live_verified')])
        self.assertEqual(frontier.covered['alpha_command'], 'live_verified')

    def test_all_rows_survive_layout_lifecycle_and_unknown_parameter_gaps(self):
        document = sdk(command(), command("layout", [field("unknown", "other")]),
                       command("lifecycle", lifecycle_probe_safe=False),
                       command("unknown", [field(), field("amount", "i32", 32)]))
        frontier = CatalogFrontier(document, catalog(document))
        rows = frontier.rows
        self.assertEqual(len(rows), 4)
        self.assertFalse(rows["layout"]["population_layout_complete"])
        self.assertEqual(rows["layout"]["parameters"][0]["source"], "parameter_binding_not_yet_recovered")
        self.assertTrue(rows["layout"]["routes"]["legacy_bounded"]["available"])
        self.assertFalse(rows["lifecycle"]["routes"]["legacy_bounded"]["available"])
        self.assertIn("semantic_mapping_required:amount:i32", rows["unknown"]["routes"]["legacy_bounded"]["resolver_gaps"])

    def test_legacy_ref_resolver_uses_metadata_even_when_resolver_rva_zero(self):
        document = sdk(command("ship", [field("ship", "ref", 28, "CShip")]))
        row = classify_catalog(document, catalog(document))["commands"][0]
        self.assertTrue(row["routes"]["legacy_bounded"]["parameter_resolver_supported"])
        self.assertIn("existing_native_object_database", row["parameters"][0]["resolver_sources"])

    def test_static_layout_diagnostic_is_not_repeated_for_new_world_conditions(self):
        document = sdk(command('layout', [field('unknown', 'other')]))
        frontier = CatalogFrontier(document, catalog(document))
        item = frontier.select(SCENARIO)[0]
        value = result(document, 'layout', status='not_tested', count=0,
                       reason='incomplete_or_nonflat_serializer_layout', bindings=[])
        frontier.record_result(item, value)
        new_scene = {**SCENARIO, 'facts': {'colonies': [18]}}
        self.assertFalse(frontier.select(new_scene))
        self.assertIn('static_sdk_layout_gap_already_recorded', frontier.decisions['layout'])
        self.assertFalse(frontier.report()['commands'][0]['primary_search_excluded'])
        restored = CatalogFrontier(document, catalog(document, native=['layout']), state=frontier.checkpoint())
        self.assertEqual(restored.select(new_scene)[0]['source'], 'native_domain')

    def test_static_layout_skip_needs_matching_constructed_evidence_not_a_guess(self):
        document = sdk(command('layout', [field('unknown', 'other')]))
        for reason, changed in (('missing_current_object', {}),
                                ('incomplete_or_nonflat_serializer_layout', {'factory_rva': 33})):
            frontier = CatalogFrontier(document, catalog(document))
            item = frontier.select(SCENARIO)[0]
            frontier.record_result(item, result(document, 'layout', status='not_tested', count=0,
                reason=reason, bindings=[], **changed))
            self.assertTrue(frontier.select({**SCENARIO, 'facts': {'colonies': [18]}}))

    def test_routes_follow_loaded_native_advertisement_and_probe_revision(self):
        document = sdk(command("native"), command("research_technology_command"))
        frontier = CatalogFrontier(document, catalog(document, native=["native"]))
        items = frontier.select(SCENARIO)
        self.assertEqual({i["command_name"]: i["source"] for i in items},
                         {"native": "native_domain", "research_technology_command": "legacy_bounded"})
        older = CatalogFrontier(document, catalog(document, native=["native"], revision=2))
        self.assertEqual(older.select(SCENARIO)[0]["source"], "legacy_bounded")

    def test_runtime_requires_exact_full_catalog_and_sdk_fingerprint(self):
        document = sdk(command(), command("beta"))
        valid = catalog(document).model_dump(mode="json")
        for change in ({"commands": ["alpha_command"]}, {"sdk_fingerprint": "f" * 64}, {"build_id": "other"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                CatalogFrontier(document, dict(valid, **change))

    def test_generic_coverage_excludes_across_countries_worlds_and_processes(self):
        document = sdk(command(), command("beta"))
        contracts = [generic(document), generic(document, grade="live_verified"),
                     generic(document, "beta", sdk_fingerprint="f" * 64)]
        self.assertEqual(generic_coverage(contracts, document), {"alpha_command": "live_verified"})
        frontier = CatalogFrontier(document, catalog(document), contracts=contracts)
        self.assertEqual([i["command_name"] for i in frontier.select(SCENARIO)], ["beta"])
        self.assertEqual(frontier.report()["summary"]["catalog_commands"], 2)
        frontier.refresh_coverage([generic(document, "beta")])
        self.assertEqual(frontier.select(SCENARIO), [])

    def test_shards_are_deterministic_disjoint_and_coverage_independent(self):
        document = sdk(*(command("type_" + str(i)) for i in range(37)))
        fingerprints = catalog_fingerprint(document)
        owners = {n: worker_for(n, fingerprints, 4) for n in catalog(document).commands}
        seen = []
        for worker in range(4):
            frontier = CatalogFrontier(document, catalog(document), worker_index=worker, worker_count=4)
            names = [i["command_name"] for i in frontier.select(SCENARIO, command_limit=351, candidate_limit=1, call_budget=351)]
            self.assertTrue(all(owners[name] == worker for name in names))
            seen.extend(names)
        self.assertEqual(sorted(seen), sorted(owners))
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual(owners, {n: worker_for(n, fingerprints, 4) for n in reversed(list(owners))})

    def test_worker_resources_must_be_isolated(self):
        with tempfile.TemporaryDirectory() as folder:
            workers = [{"worker_index": i, "process_id": i + 1, "instance_id": 1,
                        "run_dir": str(Path(folder) / str(i)), "endpoint": str(Path(folder) / str(i) / "runtime.sock"),
                        "output_dir": str(Path(folder) / str(i) / "evidence")} for i in range(2)]
            self.assertEqual(len(validate_worker_isolation(workers)), 2)
            for key in ("process_id", "run_dir", "endpoint", "output_dir"):
                changed = copy.deepcopy(workers)
                changed[1][key] = changed[0][key]
                with self.subTest(key=key), self.assertRaises(ValueError):
                    validate_worker_isolation(changed)

    @unittest.skipUnless(SDK.exists(), "exact recovered SDK is a local evidence artifact")
    def test_actual_351_catalog_counts_and_all_parameter_sources(self):
        document = json.loads(SDK.read_text())
        frontier = CatalogFrontier(document)
        report = frontier.report()
        summary = report["summary"]
        self.assertEqual(summary["catalog_commands"], 351)
        self.assertEqual(summary["construction_recovered"], 351)
        self.assertEqual(summary["population_layout_complete"], 267)
        self.assertEqual(summary["lifecycle_probe_safe"], 312)
        self.assertEqual(summary["layout_and_lifecycle"], 260)
        self.assertEqual(summary["legacy_parameter_resolver_supported"], 198)
        self.assertEqual(summary["constraint_codec_eligible"], 247)
        self.assertEqual(summary["historically_populated_in_sdk"], 154)
        self.assertEqual(sum(summary["parameter_sources"].values()), 1198)
        self.assertEqual(len({r["class_name"] for r in report["commands"]}), 351)
        self.assertEqual(summary["route_available_types"], {"native_domain": 0, "legacy_bounded": 0, "constraint_plan": 0})


class SearchHistoryTests(unittest.TestCase):
    def observed(self, *, status="native_invalid", reason="fixture_rejection", count=4):
        document = sdk()
        frontier = CatalogFrontier(document, catalog(document, revision=10), backoff_seconds=10)
        item = frontier.select(SCENARIO, candidate_limit=1, now=100)[0]
        frontier.record_result(item, result(document, status=status, reason=reason, count=count), now=100)
        return document, frontier

    def test_projection_carries_selection_not_requests_refs_or_native_permission(self):
        document, old = self.observed(status="native_valid")
        self.assertEqual(old.report()["summary"]["native_true_observed_types"], 1)
        history = old.search_history()
        encoded = json.dumps(history)
        for forbidden in ("bindings", "world_identity", "process_id", "instance_id", "source_offsets",
                          "request_id", "actor_country_id", "candidate_identity", "coverage", "native_is_valid"):
            self.assertNotIn('"' + forbidden + '"', encoded)
        new_catalog = catalog(document, revision=10).model_copy(update={"process_id": 333, "instance_id": 444})
        restored = CatalogFrontier(document, new_catalog, history=history)
        row = restored.report()["commands"][0]
        self.assertFalse(row["primary_search_excluded"])
        self.assertEqual(restored.report()["summary"]["native_true_observed_types"], 0)
        self.assertEqual(restored.report()["summary"]["historical_search_observations"], 1)
        self.assertNotIn("coverage", restored.state["types"]["alpha_command"])
        from pydantic import ValidationError
        compact = next(iter(restored.state["types"]["alpha_command"]["scenarios"].values()))["legacy_bounded"]["attempts"][0]
        with self.assertRaises(ValidationError):
            NativeCommandValidation.model_validate(compact["result"])
        admitted = CatalogFrontier(document, new_catalog, history=history, contracts=[generic(document)])
        self.assertTrue(admitted.report()["commands"][0]["primary_search_excluded"])

    def test_same_policy_keeps_backoff_indices_without_mutating_input(self):
        document, old = self.observed()
        history = old.search_history()
        original = copy.deepcopy(history)
        restored = CatalogFrontier(document, catalog(document, revision=10), history=history)
        self.assertFalse(restored.select(SCENARIO, now=109))
        self.assertEqual(restored.select(SCENARIO, now=110)[0]["candidate_indices"], [1, 2, 3])
        self.assertEqual(history, original)

    def test_cursor_survives_engine_identity_change(self):
        document = sdk(command("first"), command("second"), command("third"))
        old = CatalogFrontier(document, catalog(document))
        old.select(SCENARIO, command_limit=1)
        history = old.search_history()
        new = CatalogFrontier(document, catalog(document).model_copy(update={"process_id": 100}), history=history)
        self.assertEqual(new.state["cursor"], old.state["cursor"])
        self.assertEqual(new.select(SCENARIO)[0]["command_name"], "second")

    def test_changed_codec_or_query_policy_reopens_candidates_not_rolling_budget(self):
        document, old = self.observed(status="missing_parameters", count=0)
        history = old.search_history()
        for revision, changed in ((11, {}), (10, {"search_policy_sha256": "f" * 64})):
            with self.subTest(revision=revision, changed=changed):
                new = CatalogFrontier(document, catalog(document, revision=revision),
                    history={**history, **changed}, max_scenarios=1)
                self.assertEqual(new.select(SCENARIO, now=100)[0]["candidate_indices"], [0, 1, 2, 3])
                self.assertTrue(new.state["history_import"]["route_limits_reopened_for_changed_codec_or_policy"])
                other = {**SCENARIO, "facts": {"colonies": [18]}}
                self.assertFalse(new.select(other, now=110))
                self.assertTrue(new.select(other, now=1901))

    def test_static_sdk_layout_evidence_remains_useful_across_codec_change(self):
        document = sdk(command("layout", [field("unknown", "other")]))
        old = CatalogFrontier(document, catalog(document, revision=10))
        item = old.select(SCENARIO, now=100)[0]
        old.record_result(item, result(document, "layout", status="not_tested", count=0,
            reason="incomplete_or_nonflat_serializer_layout", bindings=[]), now=100)
        new = CatalogFrontier(document, catalog(document, revision=11), history=old.search_history())
        self.assertFalse(new.select({**SCENARIO, "facts": {"colonies": [18]}}))
        self.assertIn("static_sdk_layout_gap_already_recorded", new.decisions["layout"])
        self.assertFalse(new.report()["commands"][0]["primary_search_excluded"])

    def test_reexport_keeps_old_budget_start_and_latest_index_hint(self):
        document, old = self.observed()
        new = CatalogFrontier(document, catalog(document, revision=11), history=old.search_history(), backoff_seconds=10)
        item = new.select(SCENARIO, candidate_limit=1, now=110)[0]
        new.record_result(item, result(document, index=0), now=110)
        history = new.search_history()
        route = next(iter(history["types"]["alpha_command"].values()))["legacy_bounded"]
        self.assertEqual(route["first_at"], 100)
        self.assertEqual(len(route["attempts"]), 1)
        again = CatalogFrontier(document, catalog(document, revision=11), history=history)
        self.assertFalse(again.select(SCENARIO, now=120))
        self.assertEqual(again.select(SCENARIO, now=140)[0]["candidate_indices"], [1, 2, 3])

    def test_suspended_or_exception_work_cannot_be_exported_or_imported(self):
        document, old = self.observed()
        old.state["suspended"] = {"reason": "uncertain_request", "request_id": "never-copy"}
        with self.assertRaisesRegex(ValueError, "suspended"):
            old.search_history()
        old.state["suspended"] = None
        scenario = next(iter(old.state["types"]["alpha_command"]["scenarios"].values()))
        scenario["legacy_bounded"]["attempts"][0]["result"]["status"] = "call_exception"
        with self.assertRaisesRegex(ValueError, "exception"):
            old.search_history()
        _, healthy = self.observed()
        history = healthy.search_history()
        attempt = next(iter(history["types"]["alpha_command"].values()))["legacy_bounded"]["attempts"][0]
        attempt["status"] = "call_exception"
        with self.assertRaises(ValueError):
            CatalogFrontier(document, catalog(document), history=history)

    def test_forbidden_fields_unknown_sdk_shard_and_bad_values_are_rejected(self):
        document, old = self.observed()
        history = old.search_history()
        changes = [{"sdk_fingerprint": "f" * 64}, {"build_id": "other"}, {"worker_count": 2},
            {"worker_index": False}, {"cursor": -1}, {"probe_revision": True}, {"source_offsets": {}},
            {"pending": []}, {"types": {"unknown": {}}}, {"search_only": False}]
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError):
                CatalogFrontier(document, catalog(document), history={**history, **change})
        for target, key, value in (("route", "bindings", []), ("route", "retry_after", None),
                ("attempt", "request_id", "old"), ("attempt", "at", float("nan")),
                ("attempt", "index", 16), ("attempt", "layout_gap_proven", True)):
            copied = copy.deepcopy(history)
            route = next(iter(copied["types"]["alpha_command"].values()))["legacy_bounded"]
            (route if target == "route" else route["attempts"][0])[key] = value
            with self.subTest(target=target, key=key), self.assertRaises(ValueError):
                CatalogFrontier(document, catalog(document), history=copied)
        with self.assertRaisesRegex(ValueError, "mutually exclusive"):
            CatalogFrontier(document, catalog(document), state=old.checkpoint(), history=history)

    def test_history_file_has_bounded_read(self):
        import io
        from unittest.mock import patch
        with patch.object(Path, "open", return_value=io.BytesIO(b"x" * (16 * 1024**2 + 1))):
            with self.assertRaisesRegex(ValueError, "16 MiB"):
                read_search_history("unused")


class BoundedStateTests(unittest.TestCase):
    def setUp(self):
        self.document = sdk()
        self.frontier = CatalogFrontier(self.document, catalog(self.document), backoff_seconds=10)

    def test_date_pointer_and_poll_changes_do_not_reset_scenario(self):
        self.assertEqual(scenario_fingerprint(SCENARIO), scenario_fingerprint(dict(SCENARIO, game_date=999, pid=987, world_identity=123, round=8)))
        with self.assertRaises(ValueError):
            scenario_fingerprint({"game_date": 130, "world_identity": 99})
        self.assertNotEqual(scenario_fingerprint(SCENARIO), scenario_fingerprint(dict(SCENARIO, facts={"colonies": [17, 18]})))

    def test_backoff_candidate_exhaustion_and_real_new_scenario(self):
        item = self.frontier.select(SCENARIO, candidate_limit=1, now=100)[0]
        self.frontier.record_result(item, result(self.document, count=2), now=100)
        self.assertEqual(self.frontier.select(SCENARIO, now=109), [])
        second = self.frontier.select(SCENARIO, now=110)[0]
        self.assertEqual(second["candidate_indices"], [1])
        self.frontier.record_result(second, result(self.document, index=1, count=2), now=110)
        self.assertEqual(self.frontier.select(SCENARIO, now=1000), [])
        self.assertEqual(self.frontier.select(dict(SCENARIO, facts={"colonies": [18]}), now=1000)[0]["candidate_indices"], [0, 1, 2, 3])

    def test_missing_parameters_closes_only_the_substantive_scenario(self):
        item = self.frontier.select(SCENARIO, now=100)[0]
        self.frontier.record_result(item, result(self.document, status="missing_parameters", count=0,
                                               reason="no_live_candidate:CColony"), now=100)
        self.assertEqual(self.frontier.select(dict(SCENARIO, game_date=999), now=10000), [])
        changed = dict(SCENARIO, facts={"colonies": [19]})
        self.assertTrue(self.frontier.select(changed, now=10000))
        self.assertEqual(self.frontier.report()["commands"][0]["observation"]["last_result"]["reason"], "no_live_candidate:CColony")

    def test_resume_retains_attempts_and_rejects_another_sdk_or_shard(self):
        item = self.frontier.select(SCENARIO, now=100)[0]
        self.frontier.record_result(item, result(self.document), now=100)
        resumed = CatalogFrontier(self.document, catalog(self.document), state=self.frontier.checkpoint())
        self.assertEqual(resumed.select(SCENARIO, now=10000)[0]["candidate_indices"], [1, 2, 3])
        with self.assertRaises(ValueError):
            CatalogFrontier(self.document, catalog(self.document), state=self.frontier.checkpoint(), worker_count=2)
        document = copy.deepcopy(self.document)
        document["sha256"] = "f" * 64
        with self.assertRaises(ValueError):
            CatalogFrontier(document, catalog(document), state=self.frontier.checkpoint())

    def test_total_budget_is_apportioned_across_types(self):
        document = sdk(*(command("type_" + str(i)) for i in range(8)))
        frontier = CatalogFrontier(document, catalog(document))
        items = frontier.select(SCENARIO, command_limit=5, candidate_limit=3, call_budget=7)
        self.assertEqual([len(i["candidate_indices"]) for i in items], [3, 3, 1])
        self.assertEqual(len({i["command_name"] for i in items}), 3)
        with self.assertRaises(ValueError):
            frontier.select(SCENARIO, candidate_limit=17)

    def test_scenario_budget_caps_ever_changing_fixtures(self):
        frontier = CatalogFrontier(self.document, catalog(self.document), max_scenarios=1)
        item = frontier.select(SCENARIO)[0]
        frontier.record_result(item, result(self.document, status="missing_parameters"))
        self.assertEqual(frontier.select(dict(SCENARIO, facts={"colonies": [44]})), [])
        self.assertEqual(frontier.decisions["alpha_command"], "per_type_scenario_budget_exhausted")


class ProvenanceAndRunnerTests(unittest.TestCase):
    def test_context_definition_domains_join_before_candidate_budget_and_bind_each_proof(self):
        fields = [field('actor'), field('arbitrary_context', 'ref', 32, 'CColony'),
                  field('arbitrary_key', 'definition_pointer', 40, definition_type='CJobType')]
        document = sdk(command('unrelated_fixture', fields=fields))
        document['definition_databases'] = [{'class': 'CJobType', 'database_rva': 111}]
        frontier = CatalogFrontier(document, catalog(document, revision=12))
        actor, first, second = 0x03000005, 0x02000006, 0x04000007
        world = Mock()
        world.country_colonies.return_value = (first, second)
        members = {first: {'first_job': {'context_reference': first, 'member_reference': 0x06000008}},
                   second: {'second_job': {'context_reference': second, 'member_reference': 0x07000009}}}
        world.definition_context_candidates.side_effect = lambda typ, ref: members[ref]
        cache = {}
        plans = [plan_constraints(frontier, 'unrelated_fixture', SCENARIO,
                    {**CONTEXT, 'country_id': actor}, world=world, candidate_limit=2, domain_cache=cache)
                 for _ in range(2)]
        for plan in plans:
            self.assertEqual(len(plan['candidates']), 2)
            pairs = {(c['bindings'][1]['value'], c['bindings'][2]['value']) for c in plan['candidates']}
            self.assertEqual(pairs, {(first, 'first_job'), (second, 'second_job')})
            self.assertEqual(set(plan['parameter_proofs']), {'0', '1'})
            self.assertNotEqual(plan['parameter_proofs']['0']['bindings_sha256'],
                                plan['parameter_proofs']['1']['bindings_sha256'])
            self.assertGreater(plan['current_relation_pruned'], 0)
        self.assertEqual(world.definition_context_candidates.call_count, 2)
        world.definitions.assert_not_called()
        self.assertEqual(plans[0], plans[1])

    def test_broken_context_query_cannot_fall_back_to_an_independent_definition_pool(self):
        fields = [field(), field('host', 'ref', 32, 'CColony'),
                  field('key', 'definition_pointer', 40, definition_type='CJobType')]
        document = sdk(command(fields=fields))
        frontier = CatalogFrontier(document, catalog(document, revision=12))
        world = Mock()
        world.country_colonies.return_value = (0x02000003,)
        world.definition_context_candidates.side_effect = ValueError('native collection changed')
        plan = plan_constraints(frontier, 'alpha_command', SCENARIO, CONTEXT, world=world)
        self.assertFalse(plan['candidates'])
        self.assertFalse(plan['parameter_proofs'])
        self.assertEqual(plan['query_gaps'][0]['reason'], 'native collection changed')
        world.definitions.assert_not_called()
        # Other definition types retain UNKNOWN relationships, not this proof.
        document['commands'][0]['fields'][2]['definition_type'] = 'CUnrecoveredDefinition'
        frontier = CatalogFrontier(document, catalog(document, revision=12))
        world.definitions.return_value = {'independent': 100}
        plan = plan_constraints(frontier, 'alpha_command', SCENARIO, CONTEXT, world=world)
        self.assertTrue(plan['candidates'])
        self.assertFalse(plan['parameter_proofs'])

    def test_recovered_object_country_domains_are_correlated_not_global_pools(self):
        for typ in ('CLeader','CArmy','CShip','CPopFaction','CPlanet','CPopJob','CPopGroup','CStarbase'):
            with self.subTest(typ=typ):
                document=sdk(command(fields=[field(),field('object','ref',32,typ),field('enabled','bool',36)]))
                frontier=CatalogFrontier(document,catalog(document,revision=10))
                actor=0x03000005
                world=Mock();world.references.return_value=(0x01000001,0x02000002)
                world.object_country.side_effect=lambda kind,ref:actor if ref==0x02000002 else 0
                plan=plan_constraints(frontier,'alpha_command',SCENARIO,{**CONTEXT,'country_id':actor},world=world)
                self.assertEqual(len(plan['candidates']),2)
                self.assertTrue(plan['parameter_proofs'])
                self.assertTrue(all(c['bindings'][1]['value']==0x02000002 for c in plan['candidates']))
                self.assertEqual(world.object_country.call_count,2)

    def test_colony_domain_keeps_existing_owned_list_query_not_global_carrier_scan(self):
        document = sdk(command(fields=[field(), field('colony', 'ref', 32, 'CColony'),
                                       field('enabled', 'bool', 36)]))
        frontier = CatalogFrontier(document, catalog(document, revision=10))
        world = Mock()
        world.country_colonies.return_value = (0x02000003,)
        plan = plan_constraints(frontier, 'alpha_command', SCENARIO, CONTEXT, world=world)
        self.assertEqual(len(plan['candidates']), 2)
        self.assertTrue(plan['parameter_proofs'])
        world.country_colonies.assert_called_once_with(CONTEXT['country_id'])
        world.references.assert_not_called()
        world.object_country.assert_not_called()

    def test_text_inputs_require_recovered_caller_semantics_not_field_name(self):
        text=field('name','native_text_value',32,assignment_rva=144,native_size=32)
        document=sdk(command(fields=[field(),text]))
        frontier=CatalogFrontier(document,catalog(document,revision=8))
        blocked=plan_constraints(frontier,'alpha_command',SCENARIO,CONTEXT,world=Mock(),caller_text='Research')
        self.assertFalse(blocked['candidates'])
        document['commands'][0]['observed_text_input_fields']=['name']
        frontier=CatalogFrontier(document,catalog(document,revision=8))
        supplied=plan_constraints(frontier,'alpha_command',SCENARIO,CONTEXT,world=Mock(),caller_text='Research')
        self.assertTrue(supplied['parameter_proofs'])
        self.assertEqual(supplied['candidates'][0]['bindings'][1]['source'],'caller_input')
        self.assertEqual(supplied['candidates'][0]['bindings'][1]['value'],'Research')

    def test_owned_fleet_constraints_join_full_actor_refs_and_bind_each_proof(self):
        document=sdk(command(fields=[field(),field("fleet","ref",32,"CFleet"),field("enabled","bool",36)]))
        frontier=CatalogFrontier(document,catalog(document))
        actor=0x03000004;context={**CONTEXT,"country_id":actor}
        scenario={**SCENARIO,"actor_country_id":actor}
        world=Mock();world.references.return_value=(0x02000001,0x04000002)
        world.fleet_controller.side_effect=lambda ref: actor if ref==0x04000002 else 0
        plan=plan_constraints(frontier,"alpha_command",scenario,context,world=world)
        self.assertEqual(len(plan["candidates"]),2)
        self.assertEqual(plan["candidates"][0]["bindings"][1]["value"],0x04000002)
        self.assertEqual(set(plan["parameter_proofs"]),{"0","1"})
        self.assertNotEqual(plan["parameter_proofs"]["0"]["bindings_sha256"],
                            plan["parameter_proofs"]["1"]["bindings_sha256"])
        from script_candidates.planner import Candidate
        from script_candidates.pipeline import native_bindings
        from iag.stellaris.execution.native_capabilities import canonical
        value=Candidate.model_validate_json(canonical(plan["candidates"][1]))
        response=result(document,status="native_valid",source="constraint_plan",country_id=actor,bindings=[
            b.model_dump(mode="json") for b in native_bindings(value)])
        item=frontier.select(scenario,constraint_plans={"alpha_command":plan})[0]
        item['parameter_proof']=plan['parameter_proofs']['1']
        self.assertTrue(validation_provenance(frontier.rows['alpha_command'],response,item=item)['can_register'])
        item['parameter_proof']=plan['parameter_proofs']['0']
        provenance = validation_provenance(frontier.rows['alpha_command'],response,item=item)
        self.assertTrue(provenance['can_register'])
        self.assertFalse(provenance['parameter_relationships_understood'])

    def test_owned_reference_array_domain_is_typed_cached_and_bounded(self):
        fields=[field(),field("fleets","reference_array",32,"CFleet",assignment_rva=144,native_size=24)]
        document=sdk(command(fields=fields))
        payload=catalog(document,revision=8).model_dump(mode="json")
        payload.update(constraint_codec_version=2,constraint_storage_kinds=['reference_array'])
        frontier=CatalogFrontier(document,NativeRecoveredCommandCatalog.model_validate_json(json.dumps(payload)))
        world=Mock();world.references.return_value=(0x01000001,0x02000002)
        world.fleet_controller.return_value=0
        cache={}
        first=plan_constraints(frontier,'alpha_command',SCENARIO,CONTEXT,world=world,domain_cache=cache)
        second=plan_constraints(frontier,'alpha_command',SCENARIO,CONTEXT,world=world,domain_cache=cache)
        self.assertTrue(first['parameter_proofs'])
        self.assertEqual(first['candidates'],second['candidates'])
        self.assertEqual(world.references.call_count,1)
        values=[c['bindings'][1]['value'] for c in first['candidates']]
        self.assertIn((0x01000001,0x02000002),[tuple(v) for v in values])
        self.assertTrue(all(len(v)<=16 for v in values))

    def test_legacy_scenario_budget_cannot_exhaust_a_new_constraint_route(self):
        document=sdk()
        frontier=CatalogFrontier(document,catalog(document),max_scenarios=1)
        frontier.record_result(frontier.select(SCENARIO)[0],result(document,status='missing_parameters'))
        changed={**SCENARIO,'facts':{'colonies':[44]}}
        self.assertEqual(frontier.select(changed),[])
        cursor=frontier.state['cursor']
        self.assertEqual(frontier.constraint_plan_names(changed),['alpha_command'])
        self.assertEqual(frontier.state['cursor'],cursor)
        plan=plan_constraints(frontier,'alpha_command',changed,CONTEXT,world=Mock())
        self.assertEqual(frontier.select(changed,constraint_plans={'alpha_command':plan})[0]['source'],'constraint_plan')

    def test_scenario_budget_decays_for_new_evidence_not_date_only_or_same_tuple(self):
        document = sdk()
        frontier = CatalogFrontier(document, catalog(document), max_scenarios=1,
                                   scenario_window_seconds=60)
        item = frontier.select(SCENARIO, now=100)[0]
        frontier.record_result(item, result(document, status='missing_parameters'), now=100)
        checkpoint = frontier.checkpoint()
        changed = {**SCENARIO, 'facts': {'colonies': [44]}}
        self.assertEqual(frontier.select(changed, now=159), [])
        self.assertTrue(frontier.select(changed, now=161))
        self.assertEqual(frontier.select(SCENARIO, now=1000), [])
        self.assertEqual(frontier.select({**SCENARIO, 'game_date': 99999}, now=1000), [])
        restored = CatalogFrontier(document, catalog(document), state=checkpoint,
            max_scenarios=1, scenario_window_seconds=60)
        self.assertTrue(restored.select(changed, now=161))
        self.assertEqual(checkpoint['types']['alpha_command']['scenarios'],
                         restored.checkpoint()['types']['alpha_command']['scenarios'])

    def test_constraint_route_uses_same_rolling_budget_and_preserves_closed_states(self):
        document = sdk()
        frontier = CatalogFrontier(document, catalog(document), max_scenarios=1,
                                   scenario_window_seconds=60)
        plan = plan_constraints(frontier, 'alpha_command', SCENARIO, CONTEXT, world=Mock())
        item = frontier.select(SCENARIO, constraint_plans={'alpha_command': plan}, now=100)[0]
        frontier.record_result(item, result(document, source='constraint_plan', status='native_invalid'), now=100)
        changed = {**SCENARIO, 'facts': {'colonies': [44]}}
        self.assertEqual(frontier.constraint_plan_names(changed, now=159), [])
        frontier.state['types']['alpha_command']['scenarios'][scenario_fingerprint(changed)] = {
            'legacy_bounded': {'attempts': [{'at': 155}]}}
        self.assertEqual(frontier.constraint_plan_names(changed, now=159), [])
        self.assertEqual(frontier.constraint_plan_names(changed, now=161), ['alpha_command'])
        changed_plan = plan_constraints(frontier, 'alpha_command', changed, CONTEXT, world=Mock())
        selected = frontier.select(changed, constraint_plans={'alpha_command': changed_plan}, now=161)
        self.assertEqual(selected[0]['source'], 'constraint_plan')
        # Unknown old timestamps are retained conservatively, not fabricated as old.
        source = frontier.state['types']['alpha_command']['scenarios'][item['scenario_key']]['constraint_plan']
        source['attempts'][0].pop('at')
        self.assertEqual(frontier.constraint_plan_names(changed, now=1000), [])
        source['attempts'][0]['at'] = 100
        frontier.covered['alpha_command'] = 'native_valid'
        self.assertEqual(frontier.select(changed, constraint_plans={'alpha_command': changed_plan}, now=1000), [])
        self.assertEqual(frontier.constraint_plan_names(changed, now=1000), [])
        for bad in (0, 86401, True, 1.5):
            with self.assertRaises(ValueError):
                CatalogFrontier(document, catalog(document), scenario_window_seconds=bad)

    def test_external_relationship_proof_is_bound_to_values_sdk_and_scenario(self):
        document = sdk(command(fields=[field(), field("planet", "ref", 32, "CPlanet")]))
        frontier = CatalogFrontier(document, catalog(document))
        bindings = [
            {"field": "country", "storage_kind": "ref", "reference_type": "CCountry", "value": 0},
            {"field": "planet", "storage_kind": "ref", "reference_type": "CPlanet", "value": 4},
        ]
        value = result(document, status="native_valid", bindings=bindings)
        item = frontier.select(SCENARIO)[0]
        proof = {"command_name": "alpha_command", "sdk_fingerprint": frontier.fingerprint,
                 "scenario_key": item["scenario_key"], "bindings_sha256": bindings_fingerprint(value.bindings),
                 "fields": {name: {"source": "observed_native_owner_query", "evidence": [{"native_id": identity}]}
                            for name, identity in (("country", 0), ("planet", 4))},
                 "relationships": {"status": "proven", "evidence": [{"query": "planet.owner", "observed": 0}]}}
        item["parameter_proof"] = proof
        row = frontier.rows["alpha_command"]
        self.assertTrue(validation_provenance(row, value, item=item)["can_register"])
        for key in ("sdk_fingerprint", "scenario_key", "bindings_sha256"):
            changed = copy.deepcopy(item)
            changed["parameter_proof"][key] = "f" * 64
            with self.subTest(key=key):
                provenance = validation_provenance(row, value, item=changed)
                self.assertFalse(provenance["parameter_relationships_understood"])
                self.assertTrue(provenance["can_register"])

    def test_constructed_object_must_match_sdk_before_registration(self):
        document = sdk()
        frontier = CatalogFrontier(document, catalog(document))
        value = result(document, status="native_valid", factory_rva=33)
        self.assertFalse(validation_provenance(frontier.rows["alpha_command"], value)["can_register"])

    def test_simple_nonconstant_typed_candidate_can_register_without_execution(self):
        document = sdk()
        frontier = CatalogFrontier(document, catalog(document))
        item = frontier.select(SCENARIO)[0]
        item['admission_context'] = {'build_id':BUILD,'sdk_fingerprint':catalog_fingerprint(document),
                                    'world_identity':99,'instance_id':8}
        value = result(document, status="native_valid")
        frontier.record_result(item, value)
        proof = frontier.report()["commands"][0]["observation"]["last_result"]["provenance"]
        self.assertTrue(proof["can_register"])
        self.assertFalse(proof["execution_verified"])
        self.assertEqual(frontier.select(dict(SCENARIO, actor_country_id=888)), [])

    def test_native_valid_independent_pools_can_register_but_constant_predicate_cannot(self):
        fields = [field(), field("planet", "ref", 32, "CPlanet")]
        document = sdk(command(fields=fields))
        frontier = CatalogFrontier(document, catalog(document))
        value = result(document, status="native_valid", bindings=[
            {"field": "country", "storage_kind": "ref", "reference_type": "CCountry", "value": 0},
            {"field": "planet", "storage_kind": "ref", "reference_type": "CPlanet", "value": 4}])
        item = frontier.select(SCENARIO)[0]
        item['admission_context'] = {'build_id':BUILD,'sdk_fingerprint':catalog_fingerprint(document),
                                    'world_identity':99,'instance_id':8}
        frontier.record_result(item, value)
        row = frontier.report()["commands"][0]
        self.assertTrue(row["primary_search_excluded"])
        provenance = row["observation"]["last_result"]["provenance"]
        self.assertTrue(provenance["can_register"])
        self.assertFalse(provenance["parameter_relationships_understood"])
        self.assertIn("independent_parameter_pools_or_unknown_relationships", row["observation"]["last_result"]["provenance"]["gaps"])
        constant = result(document, status="native_valid", validator_kind="context_free_constant")
        self.assertFalse(validation_provenance(row, constant)["can_register"])

    def test_native_true_array_tuple_registers_without_separate_relationship_proof(self):
        fields = [field(), field('ships', 'reference_array', 32, 'CShip', assignment_rva=144, native_size=24)]
        document = sdk(command(fields=fields))
        frontier = CatalogFrontier(document, catalog(document))
        bindings = [
            {'field': 'country', 'storage_kind': 'ref', 'reference_type': 'CCountry', 'value': 0},
            {'field': 'ships', 'storage_kind': 'reference_array', 'reference_type': 'CShip',
             'reference_ids': [16777219], 'value': 0},
        ]
        value = result(document, status='native_valid', bindings=bindings)
        provenance = validation_provenance(frontier.rows['alpha_command'], value)
        self.assertTrue(provenance['can_register'])
        self.assertFalse(provenance['parameter_relationships_understood'])
        for invalid in (value.model_copy(update={'native_is_valid': False}),
                        value.model_copy(update={'destroyed': False}),
                        value.model_copy(update={'object_size': 999}),
                        value.model_copy(update={'bindings': value.bindings[:1]})):
            with self.subTest(invalid=invalid):
                self.assertFalse(validation_provenance(frontier.rows['alpha_command'], invalid)['can_register'])

    def test_native_provider_provenance_requires_advertised_correlated_source(self):
        document = sdk()
        frontier = CatalogFrontier(document, catalog(document, native=["alpha_command"]))
        value = result(document, source="native_domain", status="native_valid", bindings=[], parameter_source="owned_colony_native_building_slot")
        self.assertTrue(validation_provenance(frontier.rows["alpha_command"], value)["can_register"])
        bad = value.model_copy(update={"parameter_source": "unknown_pool"})
        # A one-reference contract remains intrinsically complete, but a multi-
        # object producer cannot use a fabricated source as relationship proof.
        row = copy.deepcopy(frontier.rows["alpha_command"])
        row["parameters"].append(dict(row["parameters"][0], field="target"))
        self.assertFalse(validation_provenance(row, bad)["can_register"])

    def test_planner_reuses_all_recovered_reference_domains(self):
        document = sdk(command("ship", [field(), field("ship", "ref", 32, "CShip")]))
        frontier = CatalogFrontier(document, catalog(document))
        world = Mock()
        world.references.return_value = (51, 52)
        world.object_country.return_value = CONTEXT['country_id']
        plan = plan_constraints(frontier, "ship", SCENARIO, CONTEXT, world=world)
        world.references.assert_called_once_with("CShip", limit=256)
        self.assertTrue(plan['parameter_proofs'])
        self.assertTrue(plan["candidates"])
        self.assertEqual(plan["candidates"][0]["bindings"][1]["value"], 51)
        item = frontier.select(SCENARIO, constraint_plans={"ship": plan})[0]
        self.assertEqual(item["source"], "constraint_plan")
        self.assertFalse(plan["blockers"])

    def test_query_only_owner_types_supply_typed_parameters_without_new_actor_support(self):
        from iag.stellaris.execution.native_capabilities import OBJECT_COUNTRY_TYPES
        for kind in ('CSector','CSituation','CConstructionQueue','CConstructionQueueItem'):
            with self.subTest(kind=kind):
                self.assertNotIn(kind,OBJECT_COUNTRY_TYPES)
                document=sdk(command(fields=[field(),field('target','ref',32,kind)]))
                frontier=CatalogFrontier(document,catalog(document))
                actor=0x03000004
                world=Mock();world.references.return_value=(0x02000001,0x04000002)
                world.object_country.side_effect=lambda typ,ref:actor if ref==0x04000002 else 0
                context={**CONTEXT,'country_id':actor}
                plan=plan_constraints(frontier,'alpha_command',SCENARIO,context,world=world)
                self.assertEqual(len(plan['candidates']),1)
                self.assertEqual(plan['candidates'][0]['bindings'][1]['value'],0x04000002)
                self.assertTrue(plan['parameter_proofs'])
                self.assertEqual(plan['parameter_proofs']['0']['relationships']['evidence'][1]['country'],actor)

    def test_no_scalar_guess_when_existing_planner_lacks_domain(self):
        document = sdk(command(fields=[field(), field("amount", "i32", 32)]))
        frontier = CatalogFrontier(document, catalog(document))
        plan = plan_constraints(frontier, "alpha_command", SCENARIO, CONTEXT, world=Mock())
        self.assertEqual(plan["candidates"], [])
        self.assertIn("candidate_domain_missing:amount:i32", plan["blockers"])

    def test_reference_role_domains_keep_original_actor_and_prove_each_tuple(self):
        for kind in ('CMission', 'CResolution'):
            with self.subTest(kind=kind):
                document = sdk(command(fields=[field(), field('target', 'ref', 32, kind)]))
                frontier = CatalogFrontier(document, catalog(document))
                actor = 0x03000004
                world = Mock()
                world.reference_parameter_controls.return_value = {}
                world.references.return_value = (0x01000001, 0x02000002)
                def role(typ, ref, country):
                    self.assertEqual((typ, country), (kind, actor))
                    if ref == 0x01000001:
                        raise ValueError('not eligible')
                    return {'role': 'fixture_native_role', 'country': country, 'reference': ref}
                world.reference_role.side_effect = role
                context = {**CONTEXT, 'country_id': actor}
                cache = {}
                plan = plan_constraints(frontier, 'alpha_command', SCENARIO, context, world=world, domain_cache=cache)
                self.assertEqual(len(plan['candidates']), 1)
                self.assertEqual(plan['candidates'][0]['bindings'][1]['value'], 0x02000002)
                proof = plan['parameter_proofs']['0']['relationships']['evidence'][1]
                self.assertEqual(proof['kind'], 'current_native_participation_role')
                self.assertEqual(proof['country'], actor)
                self.assertEqual(proof['roles'][0]['reference'], 0x02000002)
                self.assertEqual(world.reference_role.call_count, 2)
                world.object_country.assert_not_called()
                again = plan_constraints(frontier, 'alpha_command', SCENARIO, context, world=world, domain_cache=cache)
                self.assertEqual(again['parameter_proofs'], plan['parameter_proofs'])
                self.assertEqual(world.reference_role.call_count, 2)

    def test_member_domains_join_parent_context_before_spending_native_candidate_budget(self):
        document = sdk(command(fields=[field(), field('host', 'ref', 32, 'CColony'),
                                        field('target', 'ref', 36, 'CBuilding')]))
        frontier = CatalogFrontier(document, catalog(document))
        actor = 0x03000004
        world = Mock()
        world.reference_parameter_controls.return_value = {}
        world.country_colonies.return_value = (31, 32)
        world.reference_role_candidates.return_value = {
            13: {'role': 'owned_colony_zone_building', 'country': actor, 'reference': 13, 'colony': 32},
            14: {'role': 'owned_colony_zone_building', 'country': actor, 'reference': 14, 'colony': 31}}
        context = {**CONTEXT, 'country_id': actor}
        cache = {}
        plan = plan_constraints(frontier, 'alpha_command', SCENARIO, context, world=world,
                                candidate_limit=1, domain_cache=cache)
        self.assertEqual(len(plan['candidates']), 1)
        values = {b['field']: b['value'] for b in plan['candidates'][0]['bindings']}
        self.assertEqual((values['host'], values['target']), (31, 14))
        self.assertEqual(plan['current_relation_pruned'], 1)
        self.assertTrue(plan['parameter_proofs']['0'])
        self.assertEqual(plan['parameter_proofs']['0']['relationships']['evidence'][-1]['roles'][0]['colony'], 31)
        world.reference_role_candidates.assert_called_once_with('CBuilding', actor)
        world.references.assert_not_called()
        again = plan_constraints(frontier, 'alpha_command', SCENARIO, context, world=world,
                                 candidate_limit=1, domain_cache=cache)
        self.assertEqual(again['parameter_proofs'], plan['parameter_proofs'])
        world.reference_role_candidates.assert_called_once()

    def test_design_membership_domain_does_not_need_a_country_owner_field_or_global_pool(self):
        document = sdk(command(fields=[field(), field('target', 'ref', 32, 'CShipDesign')]))
        frontier = CatalogFrontier(document, catalog(document))
        world = Mock()
        world.reference_parameter_controls.return_value = {}
        world.reference_role_candidates.return_value = {
            0x02000003: {'role': 'country_design_collection_member', 'country': CONTEXT['country_id'],
                         'reference': 0x02000003, 'owner_type': 0}}
        plan = plan_constraints(frontier, 'alpha_command', SCENARIO, CONTEXT, world=world)
        self.assertEqual(plan['candidates'][0]['bindings'][1]['value'], 0x02000003)
        self.assertTrue(plan['parameter_proofs']['0'])
        world.object_country.assert_not_called()
        world.references.assert_not_called()

    def test_native_role_control_constraint_precedes_external_scalar_domains(self):
        fields = [field(), field('target', 'ref', 32, 'CResolution'),
                  field('choice', 'i32', 36, scalar_candidates=[{'value': 0}]),
                  field('neutral_control', 'bool', 40)]
        document = sdk(command(fields=fields))
        frontier = CatalogFrontier(document, catalog(document))
        world = Mock()
        world.references.return_value = (0x02000002,)
        world.reference_role.return_value = {'role': 'community_member', 'country': 0}
        world.reference_parameter_controls.return_value = {'neutral_control': {
            'kind': 'bool', 'value': 0, 'source': 'native_validation_bypass_disabled', 'rva': 400}}
        plan = plan_constraints(frontier, 'alpha_command', SCENARIO, CONTEXT, world=world)
        self.assertTrue(plan['parameter_proofs'])
        self.assertTrue(all(c['bindings'][3]['value'] is False for c in plan['candidates']))
        proof = plan['parameter_proofs']['0']['fields']['neutral_control']['evidence'][0]
        self.assertEqual(proof['native_control_constraint']['value'], 0)
        world.reference_parameter_controls.return_value['neutral_control']['kind'] = 'u32'
        with self.assertRaisesRegex(ValueError, 'storage differs'):
            plan_constraints(frontier, 'alpha_command', SCENARIO, CONTEXT, world=world)

    def test_runner_reuses_native_legacy_calls_and_stops_on_first_valid(self):
        document = sdk()
        cat = catalog(document)
        frontier = CatalogFrontier(document, cat)
        client = Mock()
        client.describe_recovered_commands.return_value = cat
        client.validate_recovered_command.side_effect = [result(document), result(document, index=1, status="native_valid")]
        callback = Mock()
        report = probe_frontier_round(frontier, client, CONTEXT, SCENARIO, on_result=callback)
        self.assertIsNone(report["aborted"])
        self.assertEqual(report["requests_completed"], 2)
        self.assertTrue(callback.call_args.args[0]["provenance"]["can_register"])
        self.assertEqual(client.validate_recovered_command.call_args.kwargs["candidate_source"], "legacy_bounded")
        client.validate_constraint_candidate.assert_not_called()
        client.submit_recovered_command.assert_not_called()

    def test_runner_uses_existing_constraint_client_and_propagates_actor(self):
        document = sdk()
        cat = catalog(document)
        frontier = CatalogFrontier(document, cat)
        plan = plan_constraints(frontier, "alpha_command", SCENARIO, CONTEXT, world=Mock())
        client = Mock()
        client.describe_recovered_commands.return_value = cat
        client.validate_constraint_candidate.return_value = result(document, status="native_valid", source="constraint_plan", count=1)
        report = probe_frontier_round(frontier, client, CONTEXT, SCENARIO, constraint_plans={"alpha_command": plan})
        self.assertIsNone(report["aborted"])
        client.validate_recovered_command.assert_not_called()
        args = client.validate_constraint_candidate.call_args.kwargs
        self.assertEqual(args["country_id"], 0)
        self.assertEqual(args["expected_world"], 99)
        self.assertEqual(args["expected_date"], 130)
        self.assertEqual(args["bindings"][0].value, 0)

    def test_constraint_plan_cannot_cross_runtime_invocations(self):
        document = sdk()
        cat = catalog(document)
        frontier = CatalogFrontier(document, cat)
        plan = plan_constraints(frontier, "alpha_command", SCENARIO, CONTEXT, world=Mock())
        plan["invocation"]["world_identity"] = 999
        client = Mock()
        client.describe_recovered_commands.return_value = cat
        report = probe_frontier_round(frontier, client, CONTEXT, SCENARIO, constraint_plans={"alpha_command": plan})
        self.assertIn("another invocation", report["aborted"])
        client.validate_constraint_candidate.assert_not_called()

    def test_runner_never_retries_uncertain_completion(self):
        document = sdk()
        cat = catalog(document)
        frontier = CatalogFrontier(document, cat)
        client = Mock()
        client.describe_recovered_commands.return_value = cat
        client.validate_recovered_command.side_effect = TimeoutError("lost reply")
        report = probe_frontier_round(frontier, client, CONTEXT, SCENARIO)
        self.assertIn("uncertain", report["aborted"])
        self.assertTrue(report["checkpoint"]["suspended"])
        self.assertTrue(report["checkpoint"]["suspended"]["request_id"].startswith("frontier-"))
        self.assertEqual(frontier.select(dict(SCENARIO, facts={"changed": True})), [])
        client.validate_recovered_command.assert_called_once()

    def test_lost_request_identity_survives_final_health_failure(self):
        document = sdk()
        cat = catalog(document)
        frontier = CatalogFrontier(document, cat)
        client = Mock()
        client.describe_recovered_commands.side_effect = [cat, TimeoutError("health lost")]
        client.validate_recovered_command.side_effect = KeyboardInterrupt()
        report = probe_frontier_round(frontier, client, CONTEXT, SCENARIO)
        self.assertIn("KeyboardInterrupt", report["aborted"])
        self.assertTrue(report["checkpoint"]["suspended"]["request_id"].startswith("frontier-"))

    def test_runner_rejects_changed_fixture_before_recording_valid_coverage(self):
        document = sdk()
        cat = catalog(document)
        frontier = CatalogFrontier(document, cat)
        client = Mock()
        client.describe_recovered_commands.return_value = cat
        client.validate_recovered_command.return_value = result(document, status="native_valid", game_date_after=131)
        report = probe_frontier_round(frontier, client, CONTEXT, SCENARIO)
        self.assertIn("fixture/world/date", report["aborted"])
        self.assertEqual(report["frontier"]["summary"]["primary_search_excluded"], 0)

    def test_offline_cli_keeps_complete_report_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "sdk.json"
            target = Path(folder) / "frontier.json"
            source.write_text(json.dumps(sdk()), encoding="utf-8")
            self.assertEqual(main(["--sdk", str(source), "--output", str(target)]), 0)
            self.assertEqual(json.loads(target.read_text())["summary"]["catalog_commands"], 1)
            with self.assertRaises(FileExistsError):
                main(["--sdk", str(source), "--output", str(target)])


if __name__ == "__main__":
    unittest.main()
